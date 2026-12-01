"""Screen a simply supported roof beam against explicitly supplied capacities."""

from __future__ import annotations

from typing import Any

from engineering.structural.diaphragms.diaphragm import _finite, _signed_number, _sum
from engineering.structural.steel_beams.beam_checks import (
    InputError, _action_effects, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)


def screen_roof_beam(data: object) -> dict[str, Any]:
    """Evaluate caller-supplied vertical load combinations and resistance limits."""
    data = _mapping(data, "input")
    keys = {"beam_id", "span_ft", "evidence", "capacity_basis", "capacities", "load_cases", "combinations"}
    _check_keys(data, keys, keys, "input")
    beam_id = _nonempty_text(data["beam_id"], "beam_id")
    span = _positive_number(data["span_ft"], "span_ft")
    evidence = _nonempty_text(data["evidence"], "evidence")
    basis = _nonempty_text(data["capacity_basis"], "capacity_basis")
    capacities = _mapping(data["capacities"], "capacities")
    capacity_keys = {"sagging_moment_kip_ft", "hogging_moment_kip_ft", "shear_kip",
                     "a_bearing_kip", "a_uplift_kip", "b_bearing_kip", "b_uplift_kip", "evidence"}
    _check_keys(capacities, capacity_keys, capacity_keys, "capacities")
    capacity_evidence = _nonempty_text(capacities["evidence"], "capacities.evidence")
    limits = {key: _positive_number(capacities[key], f"capacities.{key}", allow_zero=True)
              for key in capacity_keys - {"evidence"}}

    cases = {}
    for index, raw in enumerate(_sequence(data["load_cases"], "load_cases")):
        label = f"load_cases[{index}]"
        case = _mapping(raw, label)
        case_keys = {"id", "evidence", "uniform_kip_per_ft", "point_loads"}
        _check_keys(case, case_keys, case_keys, label)
        ident = _nonempty_text(case["id"], f"{label}.id")
        if ident in cases:
            raise InputError(f"duplicate load case {ident!r}")
        uniform = _signed_number(case["uniform_kip_per_ft"], f"{label}.uniform_kip_per_ft")
        points = []
        seen_points = set()
        for j, raw_point in enumerate(_sequence(case["point_loads"], f"{label}.point_loads")):
            plabel = f"{label}.point_loads[{j}]"
            point = _mapping(raw_point, plabel)
            point_keys = {"id", "position_ft", "force_kip", "evidence"}
            _check_keys(point, point_keys, point_keys, plabel)
            point_id = _nonempty_text(point["id"], f"{plabel}.id")
            if point_id in seen_points:
                raise InputError(f"duplicate point load {point_id!r} in {ident!r}")
            seen_points.add(point_id)
            x = _positive_number(point["position_ft"], f"{plabel}.position_ft")
            if x >= span:
                raise InputError(f"{plabel}.position_ft must be strictly inside the beam span")
            points.append({"id": point_id, "position_ft": x,
                           "force_kip": _signed_number(point["force_kip"], f"{plabel}.force_kip"),
                           "evidence": _nonempty_text(point["evidence"], f"{plabel}.evidence")})
        if uniform == 0 and not any(p["force_kip"] != 0 for p in points):
            raise InputError(f"{label} must contain a nonzero load")
        cases[ident] = {"id": ident, "uniform_kip_per_ft": uniform, "point_loads": points,
                        "evidence": _nonempty_text(case["evidence"], f"{label}.evidence")}
    if not cases:
        raise InputError("load_cases must not be empty")

    reports = []
    names = set()
    for index, raw in enumerate(_sequence(data["combinations"], "combinations")):
        label = f"combinations[{index}]"
        combo = _mapping(raw, label)
        combo_keys = {"id", "basis", "factors", "evidence"}
        _check_keys(combo, combo_keys, combo_keys, label)
        ident = _nonempty_text(combo["id"], f"{label}.id")
        if ident in names:
            raise InputError(f"duplicate combination {ident!r}")
        names.add(ident)
        if _nonempty_text(combo["basis"], f"{label}.basis") != basis:
            raise InputError(f"{label}.basis must match capacity_basis")
        factors_raw = _mapping(combo["factors"], f"{label}.factors")
        if set(factors_raw) != set(cases):
            raise InputError(f"{label}.factors must specify every load case exactly")
        factors = {case_id: _positive_number(value, f"{label}.factors.{case_id}", allow_zero=True)
                   for case_id, value in factors_raw.items()}
        if not any(factors.values()):
            raise InputError(f"{label} must include at least one nonzero factor")
        uniform = _sum([_finite(case["uniform_kip_per_ft"] * factors[case_id], label)
                        for case_id, case in cases.items()], label)
        points = [(_finite(point["force_kip"] * factors[case_id], label), point["position_ft"])
                  for case_id, case in cases.items() for point in case["point_loads"]]
        try:
            a, shear, sagging = _action_effects(span, uniform, points)
            _, _, hogging = _action_effects(span, -uniform, [(-force, x) for force, x in points])
            total = _sum([_finite(uniform * span, label), *(force for force, _ in points)], label)
            a = _finite(a, f"{label} support A reaction")
            b = _finite(total - a, f"{label} support B reaction")
            shear = _finite(shear, f"{label} shear")
            sagging = _finite(sagging, f"{label} sagging moment")
            hogging = _finite(hogging, f"{label} hogging moment")
        except OverflowError as exc:
            raise InputError(f"{label} calculation exceeded supported numeric range") from exc
        demands = {"sagging_moment_kip_ft": sagging, "hogging_moment_kip_ft": hogging,
                   "shear_kip": shear, "a_bearing_kip": max(0.0, a), "a_uplift_kip": max(0.0, -a),
                   "b_bearing_kip": max(0.0, b), "b_uplift_kip": max(0.0, -b)}
        checks = [{"id": key, "demand": demand, "capacity": limits[key],
                   "status": "pass" if demand <= limits[key] else "fail"}
                  for key, demand in demands.items()]
        reports.append({
            "id": ident, "evidence": _nonempty_text(combo["evidence"], f"{label}.evidence"),
            "basis": basis, "factors": factors, "combined_uniform_kip_per_ft": uniform,
            "combined_point_loads": [
                {"case_id": case_id, "id": point["id"], "position_ft": point["position_ft"],
                 "force_kip": _finite(point["force_kip"] * factors[case_id], label)}
                for case_id, case in cases.items() for point in case["point_loads"]
            ],
            "total_downward_load_kip": total, "support_reactions_kip": {"A": a, "B": b}, "checks": checks,
        })
    if not reports:
        raise InputError("combinations must not be empty")
    return {
        "status": "partial", "beam_id": beam_id, "span_ft": span, "evidence": evidence,
        "capacity_basis": basis, "capacities": {**limits, "evidence": capacity_evidence},
        "load_cases": list(cases.values()), "combinations": reports,
        "sign_convention": "Downward loads and upward support reactions are positive; negative reactions require uplift resistance.",
        "limitations": (
            "Simply supported prismatic beam, first-order vertical statics, full-span uniform loads and interior point loads. "
            "Capacities, load cases, factors, support locations and force distributions are supplied, not derived or verified. "
            "Bearing and uplift comparisons use supplied support limits and do not design anchors or connections. "
            "No wind or seismic force generation, horizontal forces, torsion, combined-action interaction, "
            "deflection, buckling, local bearing, fatigue, load-path verification or code compliance is established. "
            "This is not structural approval."
        ),
    }
