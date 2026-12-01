"""Extract selected wall, station and bar-group values from a membrane report."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)
from engineering.structural.diaphragms.diaphragm import _signed_number
from engineering.structural.diaphragms.semirigid_diaphragm import _grid_point


def _named_results(items: object, key: str, label: str) -> dict[str, dict[str, object]]:
    result = {}
    for raw in _sequence(items, label):
        item = _mapping(raw, label)
        ident = _nonempty_text(item.get(key), f"{label}.{key}")
        if ident in result:
            raise InputError(f"{label} has duplicate {key} {ident!r}")
        result[ident] = item
    return result


def summarize_diaphragm(data: object, report_bytes: bytes) -> dict[str, Any]:
    data = _mapping(data, "input")
    keys = {"evidence", "report_path", "walls", "bar_groups", "station_fractions"}
    _check_keys(data, keys, keys | {"station_cell_choices", "station_cell_policies"}, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    path = _nonempty_text(data["report_path"], "report_path")
    if not isinstance(report_bytes, bytes):
        raise InputError("analysis report bytes were not supplied")
    try:
        report = _mapping(json.loads(report_bytes.decode("utf-8-sig")), "analysis report")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"analysis report is not valid UTF-8 JSON: {exc}") from exc
    if report.get("status") != "partial":
        raise InputError("analysis report must be a partial membrane result")
    h = _positive_number(report.get("mesh_size_ft"), "analysis report.mesh_size_ft")
    stations = [_positive_number(x, "station fraction") for x in _sequence(data["station_fractions"], "station_fractions")]
    if not stations or any(x >= 1 for x in stations) or len(set(stations)) != len(stations):
        raise InputError("station fractions must be distinct and strictly between 0 and 1")
    choices = {}
    for index, raw in enumerate(_sequence(data.get("station_cell_choices", []), "station_cell_choices")):
        label = f"station_cell_choices[{index}]"
        row = _mapping(raw, label)
        fields = {"case", "line", "station_frac", "grid", "evidence"}
        _check_keys(row, fields, fields, label)
        case_name = _nonempty_text(row["case"], f"{label}.case")
        line = _nonempty_text(row["line"], f"{label}.line")
        fraction = _positive_number(row["station_frac"], f"{label}.station_frac")
        key = (case_name, line, fraction)
        if key in choices:
            raise InputError(f"{label} duplicates a station choice")
        choices[key] = {
            "grid": _grid_point(row["grid"], f"{label}.grid"),
            "evidence": _nonempty_text(row["evidence"], f"{label}.evidence"),
        }
    policies = {}
    for index, raw in enumerate(_sequence(data.get("station_cell_policies", []), "station_cell_policies")):
        label = f"station_cell_policies[{index}]"
        row = _mapping(raw, label)
        fields = {"line", "station_frac", "grid", "evidence"}
        _check_keys(row, fields, fields, label)
        key = (_nonempty_text(row["line"], f"{label}.line"),
               _positive_number(row["station_frac"], f"{label}.station_frac"))
        if key in policies:
            raise InputError(f"{label} duplicates a station policy")
        policies[key] = {
            "grid": _grid_point(row["grid"], f"{label}.grid"),
            "evidence": _nonempty_text(row["evidence"], f"{label}.evidence"),
        }
    walls = []
    wall_ids = set()
    for n, raw in enumerate(_sequence(data["walls"], "walls")):
        label = f"walls[{n}]"
        row = _mapping(raw, label)
        required = {"id", "axis", "fixed_ft", "start_ft", "end_ft", "spring_ids", "evidence"}
        _check_keys(row, required, required, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        axis = _nonempty_text(row["axis"], f"{label}.axis")
        if ident in wall_ids or axis not in ("x", "y"):
            raise InputError(f"{label} requires a distinct ID and x/y axis")
        wall_ids.add(ident)
        fixed = _positive_number(row["fixed_ft"], f"{label}.fixed_ft", allow_zero=True)
        start = _positive_number(row["start_ft"], f"{label}.start_ft", allow_zero=True)
        end = _positive_number(row["end_ft"], f"{label}.end_ft")
        spring_ids = [_nonempty_text(x, f"{label}.spring_ids") for x in _sequence(row["spring_ids"], f"{label}.spring_ids")]
        if end <= start or not spring_ids or len(spring_ids) != len(set(spring_ids)):
            raise InputError(f"{label} requires increasing extents and distinct spring IDs")
        walls.append({"id": ident, "axis": axis, "fixed": fixed, "start": start, "end": end,
                      "spring_ids": spring_ids, "evidence": _nonempty_text(row["evidence"], f"{label}.evidence")})
    if not walls:
        raise InputError("walls must not be empty")
    groups = []
    group_ids = set()
    for n, raw in enumerate(_sequence(data["bar_groups"], "bar_groups")):
        label = f"bar_groups[{n}]"
        row = _mapping(raw, label)
        required = {"id", "bar_ids", "evidence"}
        _check_keys(row, required, required, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        bar_ids = [_nonempty_text(x, f"{label}.bar_ids") for x in _sequence(row["bar_ids"], f"{label}.bar_ids")]
        if ident in group_ids or not bar_ids or len(bar_ids) != len(set(bar_ids)):
            raise InputError(f"{label} requires a distinct ID and distinct bar IDs")
        group_ids.add(ident)
        groups.append({"id": ident, "bar_ids": bar_ids, "evidence": _nonempty_text(row["evidence"], f"{label}.evidence")})
    cases = _sequence(report.get("load_cases"), "analysis report.load_cases")
    if not cases:
        raise InputError("analysis report must contain load cases")
    results = []
    case_ids = set()
    used_choices = set()
    used_policies = set()
    for raw in cases:
        case = _mapping(raw, "load case")
        name = _nonempty_text(case.get("name"), "load case.name")
        if name in case_ids:
            raise InputError(f"duplicate load case {name!r}")
        case_ids.add(name)
        springs = _named_results(case.get("spring_reactions"), "id", f"{name}.spring_reactions")
        bars = _named_results(case.get("bar_axial_forces"), "id", f"{name}.bar_axial_forces")
        cells = {}
        for item in _sequence(case.get("cell_unit_shears"), f"{name}.cell_unit_shears"):
            item = _mapping(item, f"{name}.cell_unit_shears")
            point = _grid_point(item.get("grid"), f"{name}.cell.grid")
            if point in cells:
                raise InputError(f"{name} has duplicate cell {point}")
            cells[point] = _signed_number(item.get("unit_shear_plf"), f"{name}.cell.unit_shear_plf")
        wall_rows = []
        station_rows = []
        for wall in walls:
            missing = set(wall["spring_ids"]) - springs.keys()
            if missing:
                raise InputError(f"{name} wall {wall['id']} is missing springs: {', '.join(sorted(missing))}")
            selected = [springs[ident] for ident in wall["spring_ids"]]
            if any(s.get("axis") != wall["axis"] for s in selected):
                raise InputError(f"{name} wall {wall['id']} spring axes do not match the wall")
            try:
                reaction = math.fsum(_signed_number(s.get("reaction_kips"), f"{name}.reaction_kips") for s in selected)
            except OverflowError as exc:
                raise InputError(f"{name} wall reaction exceeds the supported numeric range") from exc
            wall_rows.append({"line": wall["id"], "reaction_kips": abs(reaction), "evidence": wall["evidence"]})
            candidate_cells = []
            for (i, j), shear in cells.items():
                lo, hi = (i * h, (i + 1) * h) if wall["axis"] == "x" else (j * h, (j + 1) * h)
                edge1, edge2 = (j * h, (j + 1) * h) if wall["axis"] == "x" else (i * h, (i + 1) * h)
                if max(lo, wall["start"]) < min(hi, wall["end"]) and (
                    math.isclose(edge1, wall["fixed"], abs_tol=1e-7, rel_tol=0)
                    or math.isclose(edge2, wall["fixed"], abs_tol=1e-7, rel_tol=0)
                ):
                    candidate_cells.append(((i, j), (lo + hi) / 2, shear))
            if not candidate_cells:
                raise InputError(f"{name} wall {wall['id']} has no adjacent cells")
            for fraction in stations:
                station = wall["start"] + fraction * (wall["end"] - wall["start"])
                distance = min(abs(centre - station) for _, centre, _ in candidate_cells)
                nearest = [(grid, shear) for grid, centre, shear in candidate_cells
                           if math.isclose(abs(centre - station), distance, abs_tol=1e-8, rel_tol=0)]
                magnitudes = [abs(shear) for _, shear in nearest]
                same = all(math.isclose(v, magnitudes[0], abs_tol=1e-9, rel_tol=1e-9) for v in magnitudes)
                choice_key = (name, wall["id"], fraction)
                policy_key = (wall["id"], fraction)
                choice = choices.get(choice_key)
                policy = policies.get(policy_key)
                if choice is not None and policy is not None:
                    raise InputError(f"{choice_key} has both a case choice and a station policy")
                if choice is None and not same:
                    choice = policy
                row = {"line": wall["id"], "station_frac": fraction,
                       "unit_shear_plf": magnitudes[0] if same else None,
                       "comparison": "calculated" if same else "inconclusive_tied_cells",
                       "candidate_cells": [{"grid": grid, "unit_shear_plf": abs(shear)}
                                           for grid, shear in nearest]}
                if choice is not None:
                    if same:
                        raise InputError(f"{choice_key} does not have an ambiguous station tie")
                    matches = [abs(shear) for grid, shear in nearest if grid == choice["grid"]]
                    if not matches:
                        raise InputError(f"{choice_key} selected grid is not a nearest candidate")
                    if policy is not None:
                        used_policies.add(policy_key)
                    else:
                        used_choices.add(choice_key)
                    row.update({"unit_shear_plf": matches[0], "comparison": "user_selected_unverified",
                                "selected_grid": choice["grid"], "selection_evidence": choice["evidence"]})
                station_rows.append(row)
        chord_rows = []
        for group in groups:
            missing = set(group["bar_ids"]) - bars.keys()
            if missing:
                raise InputError(f"{name} group {group['id']} is missing bars: {', '.join(sorted(missing))}")
            maximum = max(abs(_signed_number(bars[ident].get("axial_force_kips"), f"{name}.bar.force"))
                          for ident in group["bar_ids"])
            chord_rows.append({"chord_id": group["id"], "force_kips": maximum, "evidence": group["evidence"]})
        results.append({"name": name, "walls": wall_rows, "stations": station_rows, "bar_groups": chord_rows})
    unused = choices.keys() - used_choices
    if unused:
        raise InputError(f"station_cell_choices contain unmatched choices: {sorted(unused)}")
    unused_policies = policies.keys() - used_policies
    if unused_policies:
        raise InputError(f"station_cell_policies contain unmatched policies: {sorted(unused_policies)}")
    return {
        "status": "partial", "evidence": evidence,
        "source": {"path": path, "sha256": hashlib.sha256(report_bytes).hexdigest()},
        "load_cases": results,
        "limitations": "Extracts only selected wall reactions, station unit shears and bar forces. "
                       "Tied nearest cells with different magnitudes are inconclusive unless a caller selects "
                       "a candidate; selections and evidence are not verified. The caller must verify wall "
                       "geometry, spring and bar mapping, case factors, model correctness and tie policy. "
                       "Does not calculate wall line loads, drift, capacity, cost, drawings or a complete submission.",
    }
