"""Statically determinate, flexible diaphragm strip calculations."""

from __future__ import annotations

import math
from typing import Any

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)


def _signed_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite number")
    return result


def _finite(value: float, label: str) -> float:
    if not math.isfinite(value):
        raise InputError(f"{label} is outside the supported numeric range")
    return value


def _sum(values: list[float], label: str) -> float:
    try:
        return _finite(math.fsum(values), label)
    except OverflowError as exc:
        raise InputError(f"{label} is outside the supported numeric range") from exc


def _shares(value: object, label: str, seen: set[str]) -> list[dict[str, Any]]:
    entries = _sequence(value, label)
    if not entries:
        raise InputError(f"{label} must contain at least one wall")
    walls = []
    for index, item in enumerate(entries):
        name = f"{label}[{index}]"
        item = _mapping(item, name)
        _check_keys(item, {"wall_id", "fraction", "evidence"}, {"wall_id", "fraction", "evidence"}, name)
        wall_id = _nonempty_text(item["wall_id"], f"{name}.wall_id")
        if wall_id in seen:
            raise InputError(f"duplicate wall_id {wall_id!r}")
        seen.add(wall_id)
        fraction = _positive_number(item["fraction"], f"{name}.fraction")
        walls.append({"wall_id": wall_id, "fraction": fraction,
                      "evidence": _nonempty_text(item["evidence"], f"{name}.evidence")})
    total = _sum([wall["fraction"] for wall in walls], f"{label} fractions")
    if not math.isclose(total, 1.0, rel_tol=0, abs_tol=1e-9):
        raise InputError(f"{label} fractions must sum to 1")
    return walls


def _loads(value: object, span: float, label: str) -> list[dict[str, Any]]:
    entries = _sequence(value, label)
    if not entries:
        raise InputError(f"{label} must contain at least one load")
    loads = []
    seen = set()
    for index, entry in enumerate(entries):
        name = f"{label}[{index}]"
        entry = _mapping(entry, name)
        kind = _nonempty_text(entry.get("type"), f"{name}.type")
        base = {"id", "type", "evidence"}
        if kind == "point":
            keys = base | {"position_ft", "force_lb"}
        elif kind == "uniform_line":
            keys = base | {"start_ft", "end_ft", "line_load_plf"}
        elif kind == "uniform_pressure":
            keys = base | {"start_ft", "end_ft", "pressure_psf", "tributary_height_ft"}
        else:
            raise InputError(f"{name}.type must be point, uniform_line or uniform_pressure")
        _check_keys(entry, keys, keys, name)
        ident = _nonempty_text(entry["id"], f"{name}.id")
        if ident in seen:
            raise InputError(f"{label} has duplicate load id {ident!r}")
        seen.add(ident)
        evidence = _nonempty_text(entry["evidence"], f"{name}.evidence")
        if kind == "point":
            x = _positive_number(entry["position_ft"], f"{name}.position_ft")
            if x >= span:
                raise InputError(f"{name}.position_ft must be strictly inside the span")
            force = _signed_number(entry["force_lb"], f"{name}.force_lb")
            loads.append({"id": ident, "type": kind, "evidence": evidence,
                          "position_ft": x, "force_lb": force})
        else:
            start = _positive_number(entry["start_ft"], f"{name}.start_ft", allow_zero=True)
            end = _positive_number(entry["end_ft"], f"{name}.end_ft")
            if not start < end <= span:
                raise InputError(f"{name} must satisfy 0 <= start_ft < end_ft <= span_ft")
            if kind == "uniform_line":
                line_load = _signed_number(entry["line_load_plf"], f"{name}.line_load_plf")
            else:
                pressure = _signed_number(entry["pressure_psf"], f"{name}.pressure_psf")
                height = _positive_number(entry["tributary_height_ft"], f"{name}.tributary_height_ft")
                line_load = _finite(pressure * height, f"{name} line load")
            force = _finite(line_load * (end - start), f"{name} resultant")
            load = {"id": ident, "type": kind, "evidence": evidence, "start_ft": start,
                    "end_ft": end, "line_load_plf": line_load, "force_lb": force,
                    "position_ft": start + (end - start) / 2}
            if kind == "uniform_pressure":
                load.update({"pressure_psf": pressure, "tributary_height_ft": height})
            loads.append(load)
    return loads


def check_flexible_diaphragm(data: object) -> dict[str, Any]:
    """Calculate strip shear and end-wall loads for explicitly supplied cases."""
    data = _mapping(data, "input")
    keys = {"diaphragm_id", "span_ft", "evidence", "support_a_walls", "support_b_walls", "load_cases"}
    _check_keys(data, keys, keys, "input")
    ident = _nonempty_text(data["diaphragm_id"], "diaphragm_id")
    span = _positive_number(data["span_ft"], "span_ft")
    evidence = _nonempty_text(data["evidence"], "evidence")
    seen: set[str] = set()
    a_walls = _shares(data["support_a_walls"], "support_a_walls", seen)
    b_walls = _shares(data["support_b_walls"], "support_b_walls", seen)
    cases = _sequence(data["load_cases"], "load_cases")
    if not cases:
        raise InputError("load_cases must contain at least one case")
    reports = []
    case_ids = set()
    for index, case in enumerate(cases):
        label = f"load_cases[{index}]"
        case = _mapping(case, label)
        _check_keys(case, {"name", "evidence", "loads"}, {"name", "evidence", "loads"}, label)
        name = _nonempty_text(case["name"], f"{label}.name")
        if name in case_ids:
            raise InputError(f"duplicate load case {name!r}")
        case_ids.add(name)
        case_evidence = _nonempty_text(case["evidence"], f"{label}.evidence")
        loads = _loads(case["loads"], span, f"{label}.loads")
        total = _sum([load["force_lb"] for load in loads], f"{label} total force")
        # Divide by span first to avoid overflowing an otherwise finite moment.
        wall_b = _sum([_finite(load["force_lb"] * (load["position_ft"] / span), f"{label} wall B")
                       for load in loads], f"{label} wall B")
        wall_a = _finite(total - wall_b, f"{label} wall A")
        reaction_a, reaction_b = -wall_a, -wall_b
        stations = sorted({0.0, span} | {load["position_ft"] for load in loads if load["type"] == "point"}
                          | {load["start_ft"] for load in loads if load["type"] != "point"}
                          | {load["end_ft"] for load in loads if load["type"] != "point"})
        values = []
        for x in stations:
            distributed = [_finite(load["line_load_plf"] * max(0.0, min(x, load["end_ft"]) - load["start_ft"]),
                                   f"{label} distributed shear")
                           for load in loads if load["type"] != "point"]
            for side in ("left", "right"):
                points = [load["force_lb"] for load in loads if load["type"] == "point"
                          and (load["position_ft"] < x or (side == "right" and load["position_ft"] == x))]
                shear = _sum([reaction_a, *distributed, *points], f"{label} shear")
                values.append({"position_ft": x, "side": side, "shear_lb": shear})
        peak = max(values, key=lambda value: abs(value["shear_lb"]))
        wall_report = []
        for support, force, walls in (("A", wall_a, a_walls), ("B", wall_b, b_walls)):
            total_share = _sum([wall["fraction"] for wall in walls], f"{label} wall fractions")
            for wall in walls:
                wall_report.append({**wall, "support": support,
                                    "applied_load_lb": _finite(force * (wall["fraction"] / total_share), f"{label} wall load")})
        reports.append({
            "name": name, "evidence": case_evidence, "loads": loads,
            "total_applied_force_lb": total,
            "support_reactions_lb": {"A": reaction_a, "B": reaction_b},
            "wall_loads": wall_report, "shear_at_stations": values,
            "peak_absolute_shear_lb": abs(peak["shear_lb"]), "peak_shear_location": peak,
        })
    return {
        "status": "partial", "diaphragm_id": ident, "span_ft": span, "evidence": evidence,
        "sign_convention": "Applied loads and wall loads have the same sign; support reactions oppose applied loads. "
                           "Internal shear is the sum of external forces to the left of the cut.",
        "load_cases": reports,
        "limitations": "One straight simply supported flexible strip with two ideal end supports. "
                       "Input forces, tributary heights, factors, load cases and wall allocation fractions "
                       "are supplied by the caller and not verified. No wind pressure derivation, rigid or semi-rigid "
                       "distribution, intermediate supports, torsion, collectors, chords, openings, out-of-plane wall "
                       "loads, capacity checks or code compliance are assessed. Not a design approval.",
    }
