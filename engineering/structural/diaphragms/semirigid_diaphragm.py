"""Linear membrane, bar and spring diaphragm analysis on a square grid."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _integer, _mapping, _nonempty_text, _positive_number, _sequence,
)
from engineering.structural.diaphragms.diaphragm import _signed_number


def _grid_point(value: object, label: str) -> tuple[int, int]:
    point = _sequence(value, label)
    if len(point) != 2:
        raise InputError(f"{label} must contain two grid indices")
    i, j = (_integer(v, label) for v in point)
    if i < 0 or j < 0:
        raise InputError(f"{label} indices must be non-negative")
    return i, j


def _b_matrix(xi: float, eta: float, h: float) -> np.ndarray:
    dx = np.array([-(1 - eta), 1 - eta, 1 + eta, -(1 + eta)]) / (2 * h)
    dy = np.array([-(1 - xi), -(1 + xi), 1 + xi, 1 - xi]) / (2 * h)
    b = np.zeros((3, 8))
    b[0, 0::2] = dx
    b[1, 1::2] = dy
    b[2, 0::2] = dy
    b[2, 1::2] = dx
    return b


def solve_semirigid_diaphragm(data: object) -> dict[str, Any]:
    """Solve explicitly supplied cells, bars, springs and nodal load cases."""
    data = _mapping(data, "input")
    keys = {"evidence", "mesh_size_ft", "ea_x_kip_per_ft", "ea_y_kip_per_ft",
            "cells", "bars", "springs", "load_cases"}
    _check_keys(data, keys, keys, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    h = _positive_number(data["mesh_size_ft"], "mesh_size_ft")
    ea_x = _positive_number(data["ea_x_kip_per_ft"], "ea_x_kip_per_ft")
    ea_y = _positive_number(data["ea_y_kip_per_ft"], "ea_y_kip_per_ft")
    cells = []
    cell_ids: set[tuple[int, int]] = set()
    nodes_set: set[tuple[int, int]] = set()
    raw_cells = _sequence(data["cells"], "cells")
    if not raw_cells or len(raw_cells) > 20000:
        raise InputError("cells must contain 1 to 20000 cells")
    for n, raw in enumerate(raw_cells):
        label = f"cells[{n}]"
        row = _mapping(raw, label)
        _check_keys(row, {"grid", "g_prime_kip_per_in"}, {"grid", "g_prime_kip_per_in"}, label)
        i, j = point = _grid_point(row["grid"], f"{label}.grid")
        if point in cell_ids:
            raise InputError(f"duplicate cell {point}")
        cell_ids.add(point)
        g = _positive_number(row["g_prime_kip_per_in"], f"{label}.g_prime_kip_per_in")
        corners = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
        nodes_set.update(corners)
        cells.append({"grid": point, "g_prime": g, "corners": corners})
    nodes = sorted(nodes_set)
    node_index = {point: n for n, point in enumerate(nodes)}

    def node(value: object, label: str) -> tuple[int, int]:
        point = _grid_point(value, label)
        if point not in node_index:
            raise InputError(f"{label} is not a mesh node")
        return point

    bars = []
    bar_ids = set()
    for n, raw in enumerate(_sequence(data["bars"], "bars")):
        label = f"bars[{n}]"
        row = _mapping(raw, label)
        _check_keys(row, {"id", "start", "end", "area_in2", "elastic_modulus_ksi"},
                    {"id", "start", "end", "area_in2", "elastic_modulus_ksi"}, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        if ident in bar_ids:
            raise InputError(f"duplicate bar id {ident!r}")
        bar_ids.add(ident)
        start, end = node(row["start"], f"{label}.start"), node(row["end"], f"{label}.end")
        di, dj = end[0] - start[0], end[1] - start[1]
        if abs(di) + abs(dj) != 1:
            raise InputError(f"{label} must span exactly one horizontal or vertical mesh interval")
        area = _positive_number(row["area_in2"], f"{label}.area_in2")
        modulus = _positive_number(row["elastic_modulus_ksi"], f"{label}.elastic_modulus_ksi")
        bars.append({"id": ident, "start": start, "end": end, "axis": 0 if di else 1, "direction": di or dj,
                     "ea": area * modulus})

    springs = []
    spring_ids = set()
    for n, raw in enumerate(_sequence(data["springs"], "springs")):
        label = f"springs[{n}]"
        row = _mapping(raw, label)
        _check_keys(row, {"id", "node", "axis", "k_kip_per_in"}, {"id", "node", "axis", "k_kip_per_in"}, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        if ident in spring_ids:
            raise InputError(f"duplicate spring id {ident!r}")
        spring_ids.add(ident)
        axis = _nonempty_text(row["axis"], f"{label}.axis")
        if axis not in ("x", "y"):
            raise InputError(f"{label}.axis must be x or y")
        springs.append({"id": ident, "node": node(row["node"], f"{label}.node"), "axis": axis,
                        "k": _positive_number(row["k_kip_per_in"], f"{label}.k_kip_per_in")})
    if not springs:
        raise InputError("springs must not be empty")

    ndof = 2 * len(nodes)
    parent = list(range(len(nodes)))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def connect(points: list[tuple[int, int]]) -> None:
        first = root(node_index[points[0]])
        for point in points[1:]:
            parent[root(node_index[point])] = first

    for cell in cells:
        connect(cell["corners"])
    for bar in bars:
        connect([bar["start"], bar["end"]])
    groups: dict[int, list[tuple[int, int]]] = {}
    for point in nodes:
        groups.setdefault(root(node_index[point]), []).append(point)
    for group, points in groups.items():
        origin = points[0]
        constraints = []
        for spring in springs:
            if root(node_index[spring["node"]]) == group:
                i, j = spring["node"]
                constraints.append([1, 0, -(j - origin[1])] if spring["axis"] == "x"
                                   else [0, 1, i - origin[0]])
        if len(constraints) < 3 or np.linalg.matrix_rank(np.asarray(constraints, dtype=float)) < 3:
            raise InputError("each mesh component must restrain both translations and in-plane rotation")

    row_indices: list[int] = []
    col_indices: list[int] = []
    entries: list[float] = []

    def add(dofs: list[int], matrix: np.ndarray) -> None:
        for i, di in enumerate(dofs):
            for j, dj in enumerate(dofs):
                row_indices.append(di)
                col_indices.append(dj)
                entries.append(float(matrix[i, j]))

    quad = (-1 / math.sqrt(3), 1 / math.sqrt(3))
    for cell in cells:
        dofs = [d for point in cell["corners"] for d in (2 * node_index[point], 2 * node_index[point] + 1)]
        constitutive = np.diag([ea_x, ea_y, 12 * cell["g_prime"]])
        matrix = np.zeros((8, 8))
        for xi in quad:
            for eta in quad:
                b = _b_matrix(xi, eta, h)
                matrix += (b.T @ constitutive @ b) * (h * h / 4)
        add(dofs, matrix)
        cell["dofs"] = dofs
    for bar in bars:
        a = 2 * node_index[bar["start"]] + bar["axis"]
        b = 2 * node_index[bar["end"]] + bar["axis"]
        add([a, b], (bar["ea"] / h) * np.array([[1., -1.], [-1., 1.]]))
    for spring in springs:
        dof = 2 * node_index[spring["node"]] + (spring["axis"] == "y")
        add([dof], np.array([[spring["k"] * 12]]))
    if not all(math.isfinite(value) for value in entries):
        raise InputError("stiffness matrix exceeds the supported numeric range")
    stiffness = coo_matrix((entries, (row_indices, col_indices)), shape=(ndof, ndof)).tocsc()
    try:
        factor = splu(stiffness)
    except RuntimeError as exc:
        raise InputError("stiffness matrix could not be factored; check supports and mesh connectivity") from exc
    pivots = np.abs(factor.U.diagonal())
    if not np.all(np.isfinite(pivots)) or np.min(pivots) <= 1e-12 * np.max(pivots):
        raise InputError("stiffness matrix has very small factorization pivots; check supports and stiffness scales")

    cases = _sequence(data["load_cases"], "load_cases")
    if not cases:
        raise InputError("load_cases must not be empty")
    reports = []
    case_ids = set()
    for n, raw in enumerate(cases):
        label = f"load_cases[{n}]"
        row = _mapping(raw, label)
        _check_keys(row, {"name", "evidence", "nodal_loads"}, {"name", "evidence", "nodal_loads"}, label)
        name = _nonempty_text(row["name"], f"{label}.name")
        if name in case_ids:
            raise InputError(f"duplicate load case {name!r}")
        case_ids.add(name)
        case_evidence = _nonempty_text(row["evidence"], f"{label}.evidence")
        loads = _sequence(row["nodal_loads"], f"{label}.nodal_loads")
        if not loads:
            raise InputError(f"{label}.nodal_loads must not be empty")
        force = np.zeros(ndof)
        for k, raw_load in enumerate(loads):
            load_label = f"{label}.nodal_loads[{k}]"
            load = _mapping(raw_load, load_label)
            _check_keys(load, {"node", "x_kips", "y_kips"}, {"node", "x_kips", "y_kips"}, load_label)
            index = node_index[node(load["node"], f"{load_label}.node")]
            force[2 * index] += _signed_number(load["x_kips"], f"{load_label}.x_kips")
            force[2 * index + 1] += _signed_number(load["y_kips"], f"{load_label}.y_kips")
        if not np.all(np.isfinite(force)):
            raise InputError(f"{label} nodal forces exceed the supported numeric range")
        displacement = factor.solve(force)
        residual = stiffness @ displacement - force
        scale = max(float(np.max(np.abs(force))), 1.0)
        if not np.all(np.isfinite(displacement)) or float(np.max(np.abs(residual))) > 1e-7 * scale:
            raise InputError(f"{label} solution is non-finite or has an excessive equation residual")
        cell_results = [{"grid": cell["grid"],
                         "unit_shear_plf": float(12 * cell["g_prime"] * (_b_matrix(0, 0, h) @ displacement[cell["dofs"]])[2] * 1000)}
                        for cell in cells]
        bar_results = [{"id": bar["id"], "axial_force_kips": float(
            bar["direction"] * bar["ea"] / h * (displacement[2 * node_index[bar["end"]] + bar["axis"]]
                               - displacement[2 * node_index[bar["start"]] + bar["axis"]]))}
                       for bar in bars]
        spring_results = [{"id": spring["id"], "node": spring["node"], "axis": spring["axis"],
                           "reaction_kips": float(-spring["k"] * 12 * displacement[
                               2 * node_index[spring["node"]] + (spring["axis"] == "y")])}
                          for spring in springs]
        node_results = [{"node": point, "x_in": float(displacement[2 * index] * 12),
                         "y_in": float(displacement[2 * index + 1] * 12)}
                        for index, point in enumerate(nodes)]
        if not all(math.isfinite(value) for value in (
            *(c["unit_shear_plf"] for c in cell_results),
            *(b["axial_force_kips"] for b in bar_results),
            *(s["reaction_kips"] for s in spring_results),
            *(v for result in node_results for v in (result["x_in"], result["y_in"])),
        )):
            raise InputError(f"{label} results exceed the supported numeric range")
        reports.append({"name": name, "evidence": case_evidence, "nodal_displacements": node_results,
                        "cell_unit_shears": cell_results, "bar_axial_forces": bar_results,
                        "spring_reactions": spring_results, "max_equation_residual_kips": float(np.max(np.abs(residual)))})
    return {"status": "partial", "evidence": evidence, "mesh_size_ft": h,
            "element_count": len(cells), "node_count": len(nodes), "load_cases": reports,
            "limitations": "Linear small-displacement membrane model with explicit grid cells, axial bars, "
                           "springs and nodal loads. Input geometry, properties, supports, loads and code "
                           "applicability are not independently verified. Does not construct a model from "
                           "IFC, apply distributed or torsional loads, report specified wall stations, perform "
                           "design or capacity checks, or establish mesh convergence. Not an approval."}
