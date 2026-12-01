"""Build candidate diaphragm springs from explicitly supplied panel legs."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)
from engineering.structural.diaphragms.semirigid_diaphragm import _grid_point


def build_pier_springs(data: object, mesh_bytes: bytes) -> dict[str, Any]:
    """Calculate cantilever leg stiffnesses and locate nearest mesh nodes."""
    data = _mapping(data, "input")
    keys = {"evidence", "mesh_path", "deck_height_ft", "elastic_modulus_ksi",
            "shear_modulus_ksi", "min_leg_width_ft", "walls", "panels"}
    _check_keys(data, keys, keys | {"node_choices"}, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    mesh_path = _nonempty_text(data["mesh_path"], "mesh_path")
    deck = _positive_number(data["deck_height_ft"], "deck_height_ft")
    elastic = _positive_number(data["elastic_modulus_ksi"], "elastic_modulus_ksi")
    shear = _positive_number(data["shear_modulus_ksi"], "shear_modulus_ksi")
    minimum = _positive_number(data["min_leg_width_ft"], "min_leg_width_ft")
    if not isinstance(mesh_bytes, bytes):
        raise InputError("mesh report bytes were not supplied")
    try:
        mesh = _mapping(json.loads(mesh_bytes), "mesh report")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"mesh report must be valid JSON: {exc}") from exc
    h = _positive_number(mesh.get("mesh_size_ft"), "mesh report.mesh_size_ft")
    cells = _sequence(mesh.get("cells"), "mesh report.cells")
    if not 0 < len(cells) <= 20000:
        raise InputError("mesh report.cells must contain 1 to 20000 cells")
    nodes: set[tuple[int, int]] = set()
    seen_cells = set()
    for n, raw in enumerate(cells):
        row = _mapping(raw, f"mesh.cells[{n}]")
        _positive_number(row.get("g_prime_kip_per_in"), f"mesh.cells[{n}].g_prime_kip_per_in")
        i, j = point = _grid_point(row.get("grid"), f"mesh.cells[{n}].grid")
        if point in seen_cells or i > 10000000 or j > 10000000:
            raise InputError("duplicate or out-of-range mesh cell")
        seen_cells.add(point)
        nodes.update(((i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)))

    walls: dict[str, dict[str, Any]] = {}
    for n, raw in enumerate(_sequence(data["walls"], "walls")):
        label = f"walls[{n}]"
        row = _mapping(raw, label)
        fields = {"id", "axis", "fixed_ft", "start_ft", "end_ft", "evidence"}
        _check_keys(row, fields, fields, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        axis = _nonempty_text(row["axis"], f"{label}.axis")
        fixed = _positive_number(row["fixed_ft"], f"{label}.fixed_ft", allow_zero=True)
        start = _positive_number(row["start_ft"], f"{label}.start_ft", allow_zero=True)
        end = _positive_number(row["end_ft"], f"{label}.end_ft")
        if ident in walls or axis not in ("x", "y") or start >= end:
            raise InputError(f"{label} has a duplicate id, invalid axis or invalid extent")
        walls[ident] = {"axis": axis, "fixed": fixed, "start": start, "end": end,
                        "evidence": _nonempty_text(row["evidence"], f"{label}.evidence")}
    if not walls:
        raise InputError("walls must not be empty")

    choices = _mapping(data.get("node_choices", {}), "node_choices")
    chosen_ids: set[str] = set()
    panels = []
    panel_ids = set()
    for n, raw in enumerate(_sequence(data["panels"], "panels")):
        label = f"panels[{n}]"
        row = _mapping(raw, label)
        fields = {"id", "wall_id", "start_ft", "end_ft", "thickness_in", "openings", "evidence"}
        _check_keys(row, fields, fields, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        wall_id = _nonempty_text(row["wall_id"], f"{label}.wall_id")
        if ident in panel_ids or wall_id not in walls:
            raise InputError(f"{label} has a duplicate id or unknown wall")
        panel_ids.add(ident)
        wall = walls[wall_id]
        start = _positive_number(row["start_ft"], f"{label}.start_ft", allow_zero=True)
        end = _positive_number(row["end_ft"], f"{label}.end_ft")
        thickness = _positive_number(row["thickness_in"], f"{label}.thickness_in")
        if not wall["start"] <= start < end <= wall["end"]:
            raise InputError(f"{label} must have increasing extents within its wall")
        openings = []
        for index, item in enumerate(_sequence(row["openings"], f"{label}.openings")):
            opening_label = f"{label}.openings[{index}]"
            opening = _mapping(item, opening_label)
            _check_keys(opening, {"start_ft", "end_ft"}, {"start_ft", "end_ft"}, opening_label)
            lo = _positive_number(opening["start_ft"], f"{opening_label}.start_ft", allow_zero=True)
            hi = _positive_number(opening["end_ft"], f"{opening_label}.end_ft")
            if not start <= lo < hi <= end:
                raise InputError(f"{opening_label} must lie within the panel")
            openings.append((lo, hi))
        openings.sort()
        if any(a[1] > b[0] for a, b in zip(openings, openings[1:])):
            raise InputError(f"{label} opening intervals overlap")
        panels.append({"id": ident, "wall_id": wall_id, "start": start, "end": end,
                       "thickness": thickness, "openings": openings,
                       "evidence": _nonempty_text(row["evidence"], f"{label}.evidence")})
    if not panels:
        raise InputError("panels must not be empty")
    for wall_id in walls:
        spans = sorted((p["start"], p["end"]) for p in panels if p["wall_id"] == wall_id)
        if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
            raise InputError(f"panels overlap on wall {wall_id!r}")

    legs = []
    springs = []
    unresolved = []
    for panel in panels:
        wall = walls[panel["wall_id"]]
        cursor = panel["start"]
        intervals = []
        for lo, hi in panel["openings"]:
            if lo > cursor:
                intervals.append((cursor, lo))
            cursor = hi
        if cursor < panel["end"]:
            intervals.append((cursor, panel["end"]))
        for index, (start, end) in enumerate(intervals, 1):
            ident = f"{panel['id']}/leg-{index}"
            width = end - start
            leg: dict[str, Any] = {"id": ident, "panel": panel["id"], "wall": panel["wall_id"],
                                   "s0_ft": start, "s1_ft": end, "width_ft": width,
                                   "thickness_in": panel["thickness"], "evidence": panel["evidence"],
                                   "wall_evidence": wall["evidence"]}
            if width < minimum:
                leg["status"] = "neglected_below_minimum_width"
                legs.append(leg)
                continue
            try:
                length_in = width * 12
                height_in = deck * 12
                area = panel["thickness"] * length_in
                inertia = panel["thickness"] * length_in ** 3 / 12
                compliance = height_in ** 3 / (3 * elastic * inertia) + 1.2 * height_in / (shear * area)
                stiffness = 1 / compliance
            except (OverflowError, ZeroDivisionError) as exc:
                raise InputError(f"{ident} stiffness is outside the supported numeric range") from exc
            if not math.isfinite(stiffness) or stiffness <= 0:
                raise InputError(f"{ident} stiffness is outside the supported numeric range")
            midpoint = (start / 2 + end / 2, wall["fixed"])
            if wall["axis"] == "y":
                midpoint = midpoint[::-1]
            distances = [(math.hypot(i * h - midpoint[0], j * h - midpoint[1]), (i, j))
                         for i, j in nodes]
            nearest = min(d for d, _ in distances)
            if not math.isfinite(nearest):
                raise InputError(f"{ident} node distances exceed the supported numeric range")
            candidates = sorted(node for d, node in distances
                                if math.isclose(d, nearest, rel_tol=1e-12, abs_tol=1e-10))
            selected = None
            if ident in choices:
                selected = _grid_point(choices[ident], f"node_choices.{ident}")
                chosen_ids.add(ident)
                if selected not in candidates:
                    raise InputError(f"node choice for {ident!r} must be a nearest mesh node")
            elif len(candidates) == 1:
                selected = candidates[0]
            else:
                unresolved.append(ident)
            leg.update({"status": "mapped" if selected is not None else "inconclusive_node_tie",
                        "k_kip_per_in": stiffness, "nearest_distance_ft": nearest,
                        "candidate_nodes": candidates, "node": selected})
            legs.append(leg)
            if selected is not None:
                springs.append({"id": ident, "node": selected, "axis": wall["axis"],
                                "k_kip_per_in": stiffness})
    unused = set(choices) - chosen_ids
    if unused:
        raise InputError(f"node_choices contains unknown or neglected legs: {', '.join(sorted(unused))}")
    if not any(leg["status"] != "neglected_below_minimum_width" for leg in legs):
        raise InputError("no panel legs meet the minimum width")
    return {
        "status": "partial", "evidence": evidence,
        "mesh_source": {"path": mesh_path, "sha256": hashlib.sha256(mesh_bytes).hexdigest()},
        "mesh_size_ft": h, "deck_height_ft": deck, "elastic_modulus_ksi": elastic,
        "shear_modulus_ksi": shear, "min_leg_width_ft": minimum, "legs": legs,
        "mapping_status": "inconclusive_node_ties" if unresolved else "mapped",
        "unresolved_leg_ids": unresolved,
        "springs": None if unresolved else springs,
        "limitations": "Inputs and leg geometry are caller-supplied; opening intervals represent full-height "
                       "excluded strips. Verify the panel inventory, opening extents, units, material properties "
                       "and nearest-node tie choices independently. Does not verify panel, connection or "
                       "foundation capacity, stability, drift, model adequacy or design compliance.",
    }
