"""Calculate sourced wind forces and moments on equipment components."""

from __future__ import annotations

import math
from typing import Any

from engineering.structural.diaphragms.diaphragm import _finite, _signed_number, _sum
from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)
from engineering.structural.wind.velocity_pressure import _velocity_pressure


def _vector(value: object, label: str) -> tuple[float, float, float]:
    values = _sequence(value, label)
    if len(values) != 3:
        raise InputError(f"{label} must contain three coordinates")
    return (_signed_number(values[0], label), _signed_number(values[1], label),
            _signed_number(values[2], label))


def _extreme(values: list[tuple[str, float]], *, maximum: bool) -> dict[str, Any]:
    value = (max if maximum else min)(v for _, v in values)
    return {"value": value, "case_ids": [case_id for case_id, v in values if v == value]}


def calculate_equipment_wind(data: object) -> dict[str, Any]:
    """Evaluate explicit component force-coefficient wind cases."""
    data = _mapping(data, "input")
    keys = {"equipment_id", "evidence", "reference_point_ft", "velocity", "cases"}
    _check_keys(data, keys - {"reference_point_ft"}, keys, "input")
    equipment_id = _nonempty_text(data["equipment_id"], "equipment_id")
    evidence = _nonempty_text(data["evidence"], "evidence")
    reference = (_vector(data["reference_point_ft"], "reference_point_ft")
                 if data.get("reference_point_ft") is not None else None)
    velocity = _mapping(data["velocity"], "velocity")
    velocity_keys = {"wind_speed_mph", "kzt", "kd", "ground_elevation_ft", "pressure_constant",
                     "kz_coefficient", "kz_reference_height_ft", "kz_exponent", "minimum_height_ft",
                     "elevation_coefficient", "evidence"}
    _check_keys(velocity, {"evidence"}, velocity_keys, "velocity")
    velocity_evidence = _nonempty_text(velocity["evidence"], "velocity.evidence")
    values = {key: (_positive_number(velocity[key], f"velocity.{key}",
                                     allow_zero=key in {"ground_elevation_ft", "elevation_coefficient"})
                    if velocity.get(key) is not None else None)
              for key in velocity_keys - {"evidence"}}
    pressure_values = {key: value for key, value in values.items() if value is not None}
    cases = _sequence(data["cases"], "cases")
    if not cases:
        raise InputError("cases must not be empty")
    reports = []
    missing_inputs = (["reference_point_ft"] if reference is None else [])
    missing_inputs.extend(f"velocity.{key}" for key, value in values.items() if value is None)
    seen_cases = set()
    for i, raw in enumerate(cases):
        label = f"cases[{i}]"
        case = _mapping(raw, label)
        case_keys = {"id", "evidence", "components"}
        _check_keys(case, case_keys, case_keys, label)
        ident = _nonempty_text(case["id"], f"{label}.id")
        if ident in seen_cases:
            raise InputError(f"duplicate wind case {ident!r}")
        seen_cases.add(ident)
        case_evidence = _nonempty_text(case["evidence"], f"{label}.evidence")
        components = _sequence(case["components"], f"{label}.components")
        if not components:
            raise InputError(f"{label}.components must not be empty")
        rows = []
        seen_components = set()
        for j, raw_component in enumerate(components):
            name = f"{label}.components[{j}]"
            component = _mapping(raw_component, name)
            component_keys = {"id", "evidence", "height_ft", "area_sqft", "force_coefficient",
                              "gust_factor", "direction", "application_point_ft"}
            input_fields = {"height_ft", "area_sqft", "force_coefficient", "gust_factor",
                            "direction", "application_point_ft"}
            _check_keys(component, component_keys - input_fields, component_keys, name)
            component_id = _nonempty_text(component["id"], f"{name}.id")
            if component_id in seen_components:
                raise InputError(f"{label} has duplicate component {component_id!r}")
            seen_components.add(component_id)
            source = _nonempty_text(component["evidence"], f"{name}.evidence")
            missing_inputs.extend(f"cases[{ident}].components[{component_id}].{key}"
                                  for key in sorted(input_fields) if component.get(key) is None)
            height = (_positive_number(component["height_ft"], f"{name}.height_ft", allow_zero=True)
                      if component.get("height_ft") is not None else None)
            area = (_positive_number(component["area_sqft"], f"{name}.area_sqft")
                    if component.get("area_sqft") is not None else None)
            coefficient = (_positive_number(component["force_coefficient"], f"{name}.force_coefficient", allow_zero=True)
                           if component.get("force_coefficient") is not None else None)
            gust = (_positive_number(component["gust_factor"], f"{name}.gust_factor")
                    if component.get("gust_factor") is not None else None)
            direction = _vector(component["direction"], f"{name}.direction") if component.get("direction") is not None else None
            if direction is not None and not math.isclose(math.hypot(*direction), 1.0, rel_tol=0, abs_tol=1e-9):
                raise InputError(f"{name}.direction must be a unit vector")
            point = (_vector(component["application_point_ft"], f"{name}.application_point_ft")
                     if component.get("application_point_ft") is not None else None)
            pressure = (_velocity_pressure(pressure_values, height)
                        if height is not None and len(pressure_values) == len(values) else None)
            magnitude = (_finite(pressure * gust * coefficient * area, f"{name} force")
                         if pressure is not None and gust is not None and coefficient is not None and area is not None
                         else None)
            force = None
            if magnitude is not None and direction is not None:
                force = [_finite(magnitude * value, f"{name} force component") for value in direction]
            moment = None
            if point is not None and reference is not None and force is not None:
                lever = [_finite(point[k] - reference[k], f"{name} moment arm") for k in range(3)]
                moment = [
                    _finite(lever[1] * force[2] - lever[2] * force[1], f"{name} moment"),
                    _finite(lever[2] * force[0] - lever[0] * force[2], f"{name} moment"),
                    _finite(lever[0] * force[1] - lever[1] * force[0], f"{name} moment"),
                ]
            rows.append({
                "id": component_id, "evidence": source, "height_ft": height, "area_sqft": area,
                "force_coefficient": coefficient, "gust_factor": gust, "direction": direction,
                "application_point_ft": point, "velocity_pressure_psf": pressure,
                "force_magnitude_lb": magnitude, "force_lb": force, "moment_lb_ft": moment,
                "force_status": "evaluated" if force is not None else "not_evaluated",
                "moment_status": "evaluated" if moment is not None else "not_evaluated",
            })
        force_rows = [row["force_lb"] for row in rows if row["force_lb"] is not None]
        moment_rows = [row["moment_lb_ft"] for row in rows if row["moment_lb_ft"] is not None]
        known_force = ([_sum([row[axis] for row in force_rows], f"{label} force") for axis in range(3)]
                       if force_rows else None)
        known_moment = ([_sum([row[axis] for row in moment_rows], f"{label} moment") for axis in range(3)]
                        if moment_rows else None)
        reports.append({
            "id": ident, "evidence": case_evidence, "components": rows,
            "known_resultant_force_lb": known_force, "known_resultant_moment_lb_ft": known_moment,
            "resultant_force_lb": known_force if len(force_rows) == len(rows) else None,
            "resultant_moment_lb_ft": known_moment if len(moment_rows) == len(rows) else None,
            "force_status": "evaluated" if len(force_rows) == len(rows) else "not_evaluated",
            "moment_status": "evaluated" if len(moment_rows) == len(rows) else "not_evaluated",
        })
    component_extremes = {}
    for key in ("resultant_force_lb", "resultant_moment_lb_ft"):
        if any(case[key] is None for case in reports):
            component_extremes[key] = None
            continue
        component_extremes[key] = {}
        for axis, name in enumerate(("x", "y", "z")):
            values_for_axis = [(case["id"], case[key][axis]) for case in reports]
            component_extremes[key][name] = {
                "minimum": _extreme(values_for_axis, maximum=False),
                "maximum": _extreme(values_for_axis, maximum=True),
            }
    forces_complete = all(case["resultant_force_lb"] is not None for case in reports)
    moments_complete = all(case["resultant_moment_lb_ft"] is not None for case in reports)
    horizontal_force = ([(case["id"], _finite(math.hypot(*case["resultant_force_lb"][:2]),
                                              f"{case['id']} horizontal force")) for case in reports]
                        if forces_complete else [])
    overturning_moment = ([(case["id"], _finite(math.hypot(*case["resultant_moment_lb_ft"][:2]),
                                                f"{case['id']} overturning moment")) for case in reports]
                          if moments_complete else [])
    return {
        "status": "partial", "equipment_id": equipment_id, "evidence": evidence,
        "missing_inputs": sorted(missing_inputs),
        "reference_point_ft": reference, "velocity": {**values, "evidence": velocity_evidence}, "cases": reports,
        "case_summary": {
            "force_status": "evaluated" if forces_complete else "not_evaluated",
            "moment_status": "evaluated" if moments_complete else "not_evaluated",
            "component_extremes": component_extremes,
            "maximum_horizontal_force_lb": _extreme(horizontal_force, maximum=True) if forces_complete else None,
            "maximum_horizontal_moment_lb_ft": _extreme(overturning_moment, maximum=True) if moments_complete else None,
        },
        "limitations": (
            "Caller supplies and verifies site wind speed, velocity parameters, heights, force coefficients, gust "
            "factors, effective areas, force directions, application points and complete cases. This uses one "
            "supplied power-law velocity-pressure formulation; it does not select a code edition, exposure, "
            "minimum loads, shielding or equipment coefficients. Do not duplicate forces or factors. "
            "Component extrema may arise from different cases and do not form a simultaneous load vector. "
            "Moments are about the supplied reference point and do not determine individual anchor forces, "
            "connections, load combinations, structural adequacy or design approval."
        ),
    }
