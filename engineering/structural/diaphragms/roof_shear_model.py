"""Linear rectangular pure-shear panels, axial bars and point springs."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.structural.diaphragms.diaphragm import _signed_number
from engineering.structural.steel_beams.beam_checks import _integer


def solve_roof_shear_model(data: object) -> dict[str, Any]:
    """Solve explicitly supplied equal-strip shear panels on a rectangular grid."""
    data = mapping(data, "input")
    keys = {"evidence", "nx", "ny", "dx_ft", "dy_ft", "panels", "bars", "springs",
            "regularization_k_kip_per_in", "load_cases"}
    optional = {"element_formulation", "openings", "opening_tolerance_ft", "framing_nodes", "framing_bars"}
    check_keys(data, keys, keys | optional, "input")
    evidence = text(data["evidence"], "evidence")
    nx, ny = _integer(data["nx"], "nx"), _integer(data["ny"], "ny")
    if nx < 1 or ny < 1 or nx * ny > 10000 or (nx + 1) * (ny + 1) > 20000:
        raise InputError("grid dimensions must be positive and within the supported size")
    dx, dy = number(data["dx_ft"], "dx_ft"), number(data["dy_ft"], "dy_ft")
    reg = number(data["regularization_k_kip_per_in"], "regularization_k_kip_per_in")
    formulation = text(data.get("element_formulation", "constant_shear"), "element_formulation")
    if formulation not in ("constant_shear", "integrated_shear"):
        raise InputError("element_formulation must be constant_shear or integrated_shear")
    if not all(math.isfinite(x) and x > 0 for x in (nx * dx, ny * dy, dx * dy, 0.5 / dx, 0.5 / dy)):
        raise InputError("grid dimensions exceed the supported numeric range")
    openings = []
    opening_ids: set[str] = set()
    raw_openings = sequence(data.get("openings", []), "openings")
    if "openings" in data and not raw_openings:
        raise InputError("openings must be nonempty when supplied")
    if "opening_tolerance_ft" in data and not raw_openings:
        raise InputError("opening_tolerance_ft requires openings")
    opening_tolerance = number(data.get("opening_tolerance_ft", 0), "opening_tolerance_ft", allow_zero=True)
    if len(raw_openings) > 200:
        raise InputError("openings exceeds 200 entries")
    for index, item in enumerate(raw_openings):
        label = f"openings[{index}]"
        row = mapping(item, label)
        fields = {"id", "bounds_ft", "evidence"}
        check_keys(row, fields, fields, label)
        ident = text(row["id"], f"{label}.id")
        if ident in opening_ids:
            raise InputError(f"duplicate opening id {ident!r}")
        opening_ids.add(ident)
        raw_bounds = sequence(row["bounds_ft"], f"{label}.bounds_ft")
        if len(raw_bounds) != 4:
            raise InputError(f"{label}.bounds_ft must contain xmin, ymin, xmax, ymax")
        x0, y0, x1, y1 = (_signed_number(v, f"{label}.bounds_ft") for v in raw_bounds)
        if not (0 <= x0 < x1 <= nx * dx and 0 <= y0 < y1 <= ny * dy):
            raise InputError(f"{label}.bounds_ft must have positive area within the roof")
        if 2 * opening_tolerance >= min(x1 - x0, y1 - y0):
            raise InputError(f"{label}: opening tolerance is too large for its dimensions")
        openings.append({"id": ident, "bounds_ft": [x0, y0, x1, y1],
                         "evidence": text(row["evidence"], f"{label}.evidence")})
    nodes = [(i, j) for j in range(ny + 1) for i in range(nx + 1)]
    node_index = {node: index for index, node in enumerate(nodes)}
    framing_nodes = []
    framing_index = {}
    positions = set()
    raw_framing_nodes = sequence(data.get("framing_nodes", []), "framing_nodes")
    raw_framing_bars = sequence(data.get("framing_bars", []), "framing_bars")
    if ("framing_nodes" in data or "framing_bars" in data) and (
        not raw_framing_nodes or not raw_framing_bars
    ):
        raise InputError("framing_nodes and framing_bars must both be supplied and nonempty")
    if len(raw_framing_nodes) > 2000 or len(nodes) + len(raw_framing_nodes) > 20000:
        raise InputError("framing_nodes exceed the supported model size")
    for index, item in enumerate(raw_framing_nodes):
        label = f"framing_nodes[{index}]"
        row = mapping(item, label)
        fields = {"id", "position_ft", "evidence"}
        check_keys(row, fields, fields, label)
        ident = text(row["id"], f"{label}.id")
        raw_position = sequence(row["position_ft"], f"{label}.position_ft")
        if len(raw_position) != 2:
            raise InputError(f"{label}.position_ft must contain x and y")
        x, y = (_signed_number(v, f"{label}.position_ft") for v in raw_position)
        if not (0 <= x <= nx * dx and 0 <= y <= ny * dy):
            raise InputError(f"{label}.position_ft is outside the roof")
        if ident in framing_index or (x, y) in positions:
            raise InputError(f"{label} duplicates a framing node ID or position")
        if (math.isclose(x / dx, round(x / dx), abs_tol=1e-9, rel_tol=0)
                and math.isclose(y / dy, round(y / dy), abs_tol=1e-9, rel_tol=0)):
            raise InputError(f"{label} coincides with a grid node; use the grid node instead")
        positions.add((x, y))
        framing_index[ident] = len(nodes) + len(framing_nodes)
        framing_nodes.append({"id": ident, "position_ft": [x, y],
                              "evidence": text(row["evidence"], f"{label}.evidence")})
    coordinates = [(i * dx, j * dy) for i, j in nodes] + [tuple(n["position_ft"]) for n in framing_nodes]
    ndof = 2 * len(coordinates)

    def point(value: object, label: str, *, panel: bool = False) -> tuple[int, int]:
        values = sequence(value, label)
        if len(values) != 2:
            raise InputError(f"{label} must contain two integer indices")
        i, j = (_integer(v, label) for v in values)
        if i < 0 or j < 0 or i > nx - int(panel) or j > ny - int(panel):
            raise InputError(f"{label} is outside the grid")
        return i, j

    rows: list[int] = []
    cols: list[int] = []
    values: list[float] = []
    physical_diagonal = np.zeros(ndof)

    def add(dofs: list[int], matrix: np.ndarray) -> None:
        for i, a in enumerate(dofs):
            physical_diagonal[a] += matrix[i, i]
            for j, b in enumerate(dofs):
                rows.append(a)
                cols.append(b)
                values.append(float(matrix[i, j]))

    panels = []
    seen_panels = set()
    def shear_b(xi: float, eta: float) -> np.ndarray:
        return np.array([-(1 - xi) * 0.5 / dy, -(1 - eta) * 0.5 / dx,
                         -(1 + xi) * 0.5 / dy, (1 - eta) * 0.5 / dx,
                         (1 + xi) * 0.5 / dy, (1 + eta) * 0.5 / dx,
                         (1 - xi) * 0.5 / dy, -(1 + eta) * 0.5 / dx])

    b = shear_b(0, 0)
    corners_b = np.array([shear_b(xi, eta) for xi in (-1, 1) for eta in (-1, 1)])
    if formulation == "constant_shear":
        panel_stiffness = np.outer(b, b) * (dx * dy)
    else:
        gauss = (-1 / math.sqrt(3), 1 / math.sqrt(3))
        panel_stiffness = sum((np.outer(shear_b(xi, eta), shear_b(xi, eta)) * (dx * dy / 4)
                               for xi in gauss for eta in gauss), start=np.zeros((8, 8)))
    for index, item in enumerate(sequence(data["panels"], "panels")):
        label = f"panels[{index}]"
        row = mapping(item, label)
        fields = {"grid", "strip_g_prime_kip_per_in"}
        check_keys(row, fields, fields, label)
        grid = point(row["grid"], f"{label}.grid", panel=True)
        if grid in seen_panels:
            raise InputError(f"duplicate panel {grid}")
        seen_panels.add(grid)
        strips = sequence(row["strip_g_prime_kip_per_in"], f"{label}.strip_g_prime_kip_per_in")
        if not strips or len(strips) > 1000:
            raise InputError(f"{label} must have 1 to 1000 equal-depth strips")
        stiffnesses = [number(s, f"{label}.strip_g_prime_kip_per_in", allow_zero=True) for s in strips]
        minimum = min(stiffnesses)
        effective = (0.0 if minimum == 0 else
                     minimum / (math.fsum(minimum / s for s in stiffnesses) / len(stiffnesses)))
        i, j = grid
        corners = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
        dofs = [d for p in corners for d in (2 * node_index[p], 2 * node_index[p] + 1)]
        if effective:
            add(dofs, 12 * effective * panel_stiffness)
        panels.append({"grid": grid, "g_prime": effective, "dofs": dofs})
    if len(seen_panels) != nx * ny:
        raise InputError("panels must specify every rectangular grid panel, including open panels")
    panel_tolerance = 1e-9 * max(dx, dy, 1)
    for node in framing_nodes:
        x, y = node["position_ft"]
        for panel in panels:
            if not panel["g_prime"]:
                continue
            i, j = panel["grid"]
            if (i * dx - panel_tolerance <= x <= (i + 1) * dx + panel_tolerance
                    and j * dy - panel_tolerance <= y <= (j + 1) * dy + panel_tolerance):
                raise InputError(
                    f"framing node {node['id']!r} touches an active shear panel; "
                    "intermediate panel-to-frame compatibility is not implemented"
                )
    active_weights = np.zeros(len(nodes))
    for panel in panels:
        if panel["g_prime"]:
            for dof in panel["dofs"][::2]:
                active_weights[dof // 2] += 0.25
    active_count = sum(bool(panel["g_prime"]) for panel in panels)
    if active_count:
        active_weights /= active_count

    bars = []
    ids: set[str] = set()
    for index, item in enumerate(sequence(data["bars"], "bars")):
        label = f"bars[{index}]"
        row = mapping(item, label)
        fields = {"id", "start", "end", "ea_kip"}
        check_keys(row, fields, fields, label)
        ident = text(row["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"duplicate bar id {ident!r}")
        ids.add(ident)
        start, end = point(row["start"], f"{label}.start"), point(row["end"], f"{label}.end")
        di, dj = end[0] - start[0], end[1] - start[1]
        if abs(di) + abs(dj) != 1:
            raise InputError(f"{label} must connect adjacent grid nodes")
        axis = 0 if di else 1
        length = dx if di else dy
        ea = number(row["ea_kip"], f"{label}.ea_kip")
        dofs = [2 * node_index[start] + axis, 2 * node_index[end] + axis]
        add(dofs, ea / length * np.array([[1., -1.], [-1., 1.]]))
        bars.append({"id": ident, "start": start, "end": end, "axis": axis,
                     "start_ft": coordinates[node_index[start]], "end_ft": coordinates[node_index[end]],
                     "direction": di or dj, "ea": ea, "length": length, "dofs": dofs})

    def framing_endpoint(value: object, label: str) -> int:
        ref = mapping(value, label)
        if set(ref) == {"grid"}:
            return node_index[point(ref["grid"], f"{label}.grid")]
        if set(ref) == {"framing_node"}:
            ident = text(ref["framing_node"], f"{label}.framing_node")
            if ident not in framing_index:
                raise InputError(f"{label} names an unknown framing node")
            return framing_index[ident]
        raise InputError(f"{label} must specify either grid or framing_node")

    used_framing_nodes = set()
    for index, item in enumerate(raw_framing_bars):
        label = f"framing_bars[{index}]"
        row = mapping(item, label)
        fields = {"id", "start", "end", "ea_kip", "evidence"}
        check_keys(row, fields, fields, label)
        ident = text(row["id"], f"{label}.id")
        text(row["evidence"], f"{label}.evidence")
        if ident in ids:
            raise InputError(f"duplicate bar id {ident!r}")
        ids.add(ident)
        start = framing_endpoint(row["start"], f"{label}.start")
        end = framing_endpoint(row["end"], f"{label}.end")
        for endpoint in (start, end):
            if endpoint >= len(nodes):
                used_framing_nodes.add(endpoint)
        x0, y0 = coordinates[start]
        x1, y1 = coordinates[end]
        if (x0 == x1) == (y0 == y1):
            raise InputError(f"{label} must have nonzero length and be aligned with x or y")
        axis = 0 if y0 == y1 else 1
        delta = (x1 - x0) if axis == 0 else (y1 - y0)
        length = abs(delta)
        ea = number(row["ea_kip"], f"{label}.ea_kip")
        if not math.isfinite(ea / length):
            raise InputError(f"{label} stiffness exceeds the supported numeric range")
        dofs = [2 * start + axis, 2 * end + axis]
        add(dofs, ea / length * np.array([[1., -1.], [-1., 1.]]))
        bars.append({"id": ident, "start_ft": coordinates[start], "end_ft": coordinates[end],
                     "axis": axis, "direction": 1 if delta > 0 else -1, "ea": ea,
                     "length": length, "dofs": dofs})
    if used_framing_nodes != set(framing_index.values()):
        raise InputError("every framing node must be connected to a framing bar")

    springs = []
    ids.clear()
    for index, item in enumerate(sequence(data["springs"], "springs")):
        label = f"springs[{index}]"
        row = mapping(item, label)
        fields = {"id", "node", "axis", "k_kip_per_in"}
        check_keys(row, fields, fields, label)
        ident = text(row["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"duplicate spring id {ident!r}")
        ids.add(ident)
        node = point(row["node"], f"{label}.node")
        axis = text(row["axis"], f"{label}.axis")
        if axis not in ("x", "y"):
            raise InputError(f"{label}.axis must be x or y")
        k = number(row["k_kip_per_in"], f"{label}.k_kip_per_in")
        dof = 2 * node_index[node] + (axis == "y")
        add([dof], np.array([[12 * k]]))
        springs.append({"id": ident, "node": node, "axis": axis, "k": k, "dof": dof})
    if not springs:
        raise InputError("springs must not be empty")
    opening_conflicts = []
    for opening in openings:
        x0, y0, x1, y1 = opening["bounds_ft"]
        for panel in panels:
            if not panel["g_prime"]:
                continue
            i, j = panel["grid"]
            x_overlap = max(0., min((i + 1) * dx, x1) - max(i * dx, x0))
            y_overlap = max(0., min((j + 1) * dy, y1) - max(j * dy, y0))
            if x_overlap > opening_tolerance and y_overlap > opening_tolerance:
                opening_conflicts.append({"opening_id": opening["id"], "kind": "active_panel",
                                          "grid": panel["grid"],
                                          "overlap_area_sqft": x_overlap * y_overlap})
        for bar in bars:
            bx0, by0 = bar["start_ft"]
            bx1, by1 = bar["end_ft"]
            if bar["axis"] == 0:
                overlap = max(0., min(max(bx0, bx1), x1) - max(min(bx0, bx1), x0))
                crossing = y0 + opening_tolerance < by0 < y1 - opening_tolerance and overlap > opening_tolerance
            else:
                overlap = max(0., min(max(by0, by1), y1) - max(min(by0, by1), y0))
                crossing = x0 + opening_tolerance < bx0 < x1 - opening_tolerance and overlap > opening_tolerance
            if crossing:
                opening_conflicts.append({"opening_id": opening["id"], "kind": "bar_crossing",
                                          "bar_id": bar["id"], "interior_length_ft": overlap})
        for spring in springs:
            i, j = spring["node"]
            if (x0 + opening_tolerance < i * dx < x1 - opening_tolerance
                    and y0 + opening_tolerance < j * dy < y1 - opening_tolerance):
                opening_conflicts.append({"opening_id": opening["id"], "kind": "spring_inside",
                                          "spring_id": spring["id"], "node": spring["node"]})
    for dof in range(ndof):
        rows.append(dof)
        cols.append(dof)
        values.append(12 * reg)
    if not all(math.isfinite(v) for v in values):
        raise InputError("stiffness matrix exceeds the supported numeric range")
    stiffness = coo_matrix((values, (rows, cols)), shape=(ndof, ndof)).tocsc()
    try:
        factor = splu(stiffness)
    except RuntimeError as exc:
        raise InputError("stiffness matrix could not be factored") from exc

    cases = sequence(data["load_cases"], "load_cases")
    if not cases or len(cases) > 100:
        raise InputError("load_cases must contain 1 to 100 cases")
    reports = []
    ids.clear()
    for index, item in enumerate(cases):
        label = f"load_cases[{index}]"
        row = mapping(item, label)
        fields = {"name", "evidence", "direction", "distribution", "force_kip", "eccentricity_ft"}
        check_keys(row, fields, fields | {"point_loads", "area_basis"}, label)
        name = text(row["name"], f"{label}.name")
        if name in ids:
            raise InputError(f"duplicate load case {name!r}")
        ids.add(name)
        case_evidence = text(row["evidence"], f"{label}.evidence")
        direction = text(row["direction"], f"{label}.direction")
        distribution = text(row["distribution"], f"{label}.distribution")
        if direction not in ("x", "y") or distribution not in ("area", "opposite_edges"):
            raise InputError(f"{label} needs direction x/y and distribution area/opposite_edges")
        area_basis = text(row.get("area_basis", "whole_roof"), f"{label}.area_basis")
        if area_basis not in ("whole_roof", "active_panels"):
            raise InputError(f"{label}.area_basis must be whole_roof or active_panels")
        if "area_basis" in row and distribution != "area":
            raise InputError(f"{label}.area_basis applies only to area distribution")
        if area_basis == "active_panels" and not active_count:
            raise InputError(f"{label} cannot distribute area loads without active panels")
        distributed = number(row["force_kip"], f"{label}.force_kip")
        eccentricity = _signed_number(row["eccentricity_ft"], f"{label}.eccentricity_ft")
        points = []
        point_ids: set[str] = set()
        raw_points = sequence(row.get("point_loads", []), f"{label}.point_loads")
        if len(raw_points) > 10000:
            raise InputError(f"{label}.point_loads exceeds 10000 entries")
        for k, item in enumerate(raw_points):
            point_label = f"{label}.point_loads[{k}]"
            point_row = mapping(item, point_label)
            point_fields = {"id", "position_ft", "force_kip", "evidence"}
            check_keys(point_row, point_fields, point_fields, point_label)
            point_id = text(point_row["id"], f"{point_label}.id")
            if point_id in point_ids:
                raise InputError(f"duplicate point load id {point_id!r}")
            point_ids.add(point_id)
            position = sequence(point_row["position_ft"], f"{point_label}.position_ft")
            if len(position) != 2:
                raise InputError(f"{point_label}.position_ft must contain x and y")
            x, y = (_signed_number(v, f"{point_label}.position_ft") for v in position)
            if not (0 <= x <= nx * dx and 0 <= y <= ny * dy):
                raise InputError(f"{point_label}.position_ft is outside the roof")
            points.append({"id": point_id, "position_ft": [x, y],
                           "force_kip": number(point_row["force_kip"], f"{point_label}.force_kip"),
                           "evidence": text(point_row["evidence"], f"{point_label}.evidence")})
        try:
            total = number(math.fsum([distributed, *(p["force_kip"] for p in points)]),
                           f"{label} total force")
        except OverflowError as exc:
            raise InputError(f"{label} total force exceeds the supported numeric range") from exc
        load = np.zeros(ndof)
        axis = 0 if direction == "x" else 1
        inherent_distributed_moment = 0.0
        for i, j in nodes:
            wx = (0.5 if i in (0, nx) else 1.0) / nx
            wy = (0.5 if j in (0, ny) else 1.0) / ny
            if distribution == "area":
                fraction = (wx * wy if area_basis == "whole_roof" else
                            active_weights[node_index[(i, j)]])
            elif direction == "x":
                fraction = 0.5 * wy if i in (0, nx) else 0.0
            else:
                fraction = 0.5 * wx if j in (0, ny) else 0.0
            inherent_distributed_moment += distributed * fraction * (
                -(j * dy - ny * dy / 2) if direction == "x" else i * dx - nx * dx / 2)
            if direction == "x":
                couple = total * eccentricity / (ny * dy) * wx * ((j == 0) - (j == ny))
            else:
                couple = total * eccentricity / (nx * dx) * wy * ((i == nx) - (i == 0))
            load[2 * node_index[(i, j)] + axis] += distributed * fraction + couple
        inherent_moment = 0.0
        for point_load in points:
            x, y = point_load["position_ft"]
            gx, gy = min(x / dx, nx), min(y / dy, ny)
            i, j = min(math.floor(gx), nx - 1), min(math.floor(gy), ny - 1)
            ux, uy = gx - i, gy - j
            for di, dj, fraction in ((0, 0, (1 - ux) * (1 - uy)), (1, 0, ux * (1 - uy)),
                                     (1, 1, ux * uy), (0, 1, (1 - ux) * uy)):
                load[2 * node_index[(i + di, j + dj)] + axis] += point_load["force_kip"] * fraction
            inherent_moment += point_load["force_kip"] * (
                -(y - ny * dy / 2) if direction == "x" else x - nx * dx / 2)
        if not np.all(np.isfinite(load)):
            raise InputError(f"{label} loads exceed the supported numeric range")
        unsupported = [
            {"node": (nodes[dof // 2] if dof // 2 < len(nodes)
                      else framing_nodes[dof // 2 - len(nodes)]["id"]),
             "axis": "x" if dof % 2 == 0 else "y",
             "applied_force_kip": float(load[dof])}
            for dof in range(ndof) if physical_diagonal[dof] == 0 and load[dof] != 0
        ]
        displacement = factor.solve(load)
        residual = stiffness @ displacement - load
        if not np.all(np.isfinite(displacement)) or np.max(np.abs(residual)) > 1e-7 * max(total, 1):
            raise InputError(f"{label} solution is non-finite or has an excessive equation residual")
        panel_results = []
        for p in panels:
            centre = (float(12000 * p["g_prime"] * (b @ displacement[p["dofs"]]))
                      if p["g_prime"] else None)
            maximum = (float(12000 * p["g_prime"] *
                             np.max(np.abs(corners_b @ displacement[p["dofs"]])))
                       if p["g_prime"] and formulation == "integrated_shear" else
                       abs(centre) if centre is not None else None)
            panel_results.append({"grid": p["grid"], "effective_g_prime_kip_per_in": p["g_prime"],
                                  "unit_shear_plf": centre, "max_abs_shear_plf": maximum})
        bar_results = [{"id": a["id"], "axial_force_kip": float(
            a["direction"] * a["ea"] / a["length"] * (displacement[a["dofs"][1]] - displacement[a["dofs"][0]]))}
                       for a in bars]
        spring_results = [{"id": s["id"], "node": s["node"], "axis": s["axis"],
                           "reaction_kip": float(-12 * s["k"] * displacement[s["dof"]])}
                          for s in springs]
        regularization = (-12 * reg * displacement).reshape((-1, 2))
        reg_fraction = float(np.sum(np.linalg.norm(regularization, axis=1)) / total)
        reaction = np.zeros(ndof)
        for spring, result in zip(springs, spring_results):
            reaction[spring["dof"]] += result["reaction_kip"]
        reaction += regularization.reshape(-1)
        net = (load + reaction).reshape((-1, 2))
        moment = sum((x - nx * dx / 2) * net[k, 1] -
                     (y - ny * dy / 2) * net[k, 0] for k, (x, y) in enumerate(coordinates))
        displacements = [{"node": node, "x_in": float(12 * displacement[2 * k]),
                          "y_in": float(12 * displacement[2 * k + 1])}
                         for k, node in enumerate(nodes)]
        framing_displacements = [
            {"id": node["id"], "position_ft": node["position_ft"],
             "x_in": float(12 * displacement[2 * (len(nodes) + k)]),
             "y_in": float(12 * displacement[2 * (len(nodes) + k) + 1])}
            for k, node in enumerate(framing_nodes)
        ]
        if not all(math.isfinite(v) for v in (
            reg_fraction, moment, total * eccentricity, inherent_moment, inherent_distributed_moment,
            total * eccentricity + inherent_moment + inherent_distributed_moment, *net.sum(axis=0),
            *(p["unit_shear_plf"] for p in panel_results if p["unit_shear_plf"] is not None),
            *(p["max_abs_shear_plf"] for p in panel_results if p["max_abs_shear_plf"] is not None),
            *(a["axial_force_kip"] for a in bar_results),
            *(s["reaction_kip"] for s in spring_results),
            *(v for n in displacements for v in (n["x_in"], n["y_in"])),
            *(v for n in framing_displacements for v in (n["x_in"], n["y_in"])),
        )):
            raise InputError(f"{label} results exceed the supported numeric range")
        reports.append({
            "name": name, "evidence": case_evidence, "direction": direction,
            "distribution": distribution, "area_basis": area_basis if distribution == "area" else None,
            "force_kip": total, "distributed_force_kip": distributed,
            "point_loads": points, "eccentricity_ft": eccentricity,
            "inherent_point_moment_kip_ft": inherent_moment,
            "inherent_distributed_moment_kip_ft": inherent_distributed_moment,
            "applied_moment_kip_ft": total * eccentricity + inherent_moment + inherent_distributed_moment,
            "nodal_displacements": displacements, "framing_node_displacements": framing_displacements,
            "panel_unit_shears": panel_results,
            "bar_axial_forces": bar_results, "spring_reactions": spring_results,
            "regularization_reaction_magnitude_sum_kip": reg_fraction * total,
            "regularization_fraction_of_applied_force": reg_fraction,
            "unsupported_loaded_dofs": unsupported,
            "load_path_status": "review_required" if reg_fraction > 0.02 or unsupported
                                else "within_2_percent_screen",
            "force_equilibrium_residual_kip": [float(x) for x in net.sum(axis=0)],
            "moment_equilibrium_residual_kip_ft": float(moment),
            "max_equation_residual_kip": float(np.max(np.abs(residual))),
        })
    return {
        "status": "partial", "evidence": evidence, "nx": nx, "ny": ny, "element_formulation": formulation,
        "dx_ft": dx, "dy_ft": dy, "regularization_k_kip_per_in": reg,
        "opening_review": {
            "status": ("not_checked" if not openings else
                       "review_required" if opening_conflicts else "no_conflicts_detected"),
            "tolerance_ft": opening_tolerance, "openings": openings, "conflicts": opening_conflicts,
        },
        "load_cases": reports,
        "limitations": (
            "Linear rectangular shear panels with equal-depth series strips, axial grid-edge "
            "bars, point springs, and positive-direction area or opposite-edge loads with optional "
            "additional point loads. A zero-stiffness "
            "strip disconnects its entire series panel. A zero shear panel is not a designed opening. "
            "The supplied frame, opening representation, stiffnesses, force magnitudes, torsion, "
            "boundary conditions and strip layout require independent verification. "
            "Optional opening checks flag active panels, axial bars crossing opening interiors, "
            "and springs inside openings. A flagged member could be a separately justified spanning "
            "element; the check does not verify its intent or capacity. "
            "Additional framing nodes cannot touch active shear panels; intermediate panel-to-frame "
            "compatibility is not implemented. "
            "Constant-shear elements have zero-energy modes that require adequate framing and restraint; integrated-shear "
            "elements have nonuniform shear and are not the same as the constant-shear model. Regularization "
            "reaction screening is not proof of structural stability or convergence. This model does "
            "not design deck, opening framing, chords, collectors, connections or foundations; "
            "does not establish diaphragm classification or code compliance."
        ),
    }
