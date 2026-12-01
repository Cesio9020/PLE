"""Calculate equipment forces from caller-supplied final seismic coefficients."""

from __future__ import annotations

import math
from typing import Any

from engineering.structural.diaphragms.diaphragm import _finite
from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)
from engineering.structural.wind.equipment_wind import _vector


def calculate_equipment_seismic(data: object) -> dict[str, Any]:
    data = _mapping(data, "input")
    keys = {"equipment_id", "evidence", "weight_lb", "weight_evidence", "code_basis",
            "reference_point_ft", "application_point_ft", "cases"}
    _check_keys(data, keys, keys, "input")
    ident = _nonempty_text(data["equipment_id"], "equipment_id")
    evidence = _nonempty_text(data["evidence"], "evidence")
    weight = _positive_number(data["weight_lb"], "weight_lb")
    weight_evidence = _nonempty_text(data["weight_evidence"], "weight_evidence")
    basis = _nonempty_text(data["code_basis"], "code_basis")
    reference = _vector(data["reference_point_ft"], "reference_point_ft")
    point = _vector(data["application_point_ft"], "application_point_ft")
    lever = [_finite(point[i] - reference[i], "moment arm") for i in range(3)]
    reports = []
    seen = set()
    for index, raw in enumerate(_sequence(data["cases"], "cases")):
        label = f"cases[{index}]"
        case = _mapping(raw, label)
        fields = {"id", "coefficient", "direction", "evidence"}
        _check_keys(case, fields, fields, label)
        case_id = _nonempty_text(case["id"], f"{label}.id")
        if case_id in seen:
            raise InputError(f"duplicate seismic case {case_id!r}")
        seen.add(case_id)
        coefficient = _positive_number(case["coefficient"], f"{label}.coefficient", allow_zero=True)
        direction = _vector(case["direction"], f"{label}.direction")
        if direction[2] != 0 or not math.isclose(math.hypot(*direction), 1, abs_tol=1e-9, rel_tol=0):
            raise InputError(f"{label}.direction must be a horizontal unit vector")
        magnitude = _finite(weight * coefficient, f"{label}.force")
        force = [_finite(magnitude * value, f"{label}.force") for value in direction]
        moment = [
            _finite(lever[1] * force[2] - lever[2] * force[1], f"{label}.moment"),
            _finite(lever[2] * force[0] - lever[0] * force[2], f"{label}.moment"),
            _finite(lever[0] * force[1] - lever[1] * force[0], f"{label}.moment"),
        ]
        reports.append({
            "id": case_id, "coefficient": coefficient, "direction": direction,
            "evidence": _nonempty_text(case["evidence"], f"{label}.evidence"),
            "force_lb": force, "moment_lb_ft": moment,
        })
    if not reports:
        raise InputError("cases must not be empty")
    return {
        "status": "partial", "equipment_id": ident, "evidence": evidence, "weight_lb": weight,
        "weight_evidence": weight_evidence, "code_basis": basis,
        "reference_point_ft": reference, "application_point_ft": point, "cases": reports,
        "limitations": (
            "Multiplies weight by caller-supplied final horizontal force coefficients. It does not derive or verify "
            "the code edition, hazard, component factors, coefficients, bounds or their applicability. Cases are "
            "separate and not load combinations. Vertical seismic effects, flexible components, anchorage, "
            "force distribution, capacities and structural adequacy are not evaluated."
        ),
    }


def calculate_asce716_equipment_seismic(data: object) -> dict[str, Any]:
    """Evaluate the specified ASCE 7-16 equivalent-static component force."""
    data = _mapping(data, "input")
    keys = {"equipment_id", "evidence", "weight_lb", "weight_evidence", "code_basis",
            "reference_point_ft", "application_point_ft", "parameters", "cases"}
    _check_keys(data, keys, keys, "input")
    if _nonempty_text(data["code_basis"], "code_basis") != "ASCE/SEI 7-16":
        raise InputError("code_basis must explicitly be ASCE/SEI 7-16")
    p = _mapping(data["parameters"], "parameters")
    parameter_keys = {"sds", "ap", "rp", "ip", "z_ft", "h_ft", "evidence"}
    _check_keys(p, parameter_keys, parameter_keys, "parameters")
    sds = _positive_number(p["sds"], "parameters.sds", allow_zero=True)
    ap = _positive_number(p["ap"], "parameters.ap")
    rp = _positive_number(p["rp"], "parameters.rp")
    ip = _positive_number(p["ip"], "parameters.ip")
    z = _positive_number(p["z_ft"], "parameters.z_ft", allow_zero=True)
    h = _positive_number(p["h_ft"], "parameters.h_ft")
    if z > h:
        raise InputError("parameters.z_ft must not exceed parameters.h_ft")
    if not 1 <= ap <= 2.5 or not 1 <= rp <= 12 or ip not in (1.0, 1.5):
        raise InputError("parameters must use supported ASCE 7-16 ap, rp and ip ranges")
    parameter_evidence = _nonempty_text(p["evidence"], "parameters.evidence")
    base = _finite(sds * ip, "seismic coefficient")
    raw_coefficient = _finite(0.4 * ap * base / rp * (1 + 2 * (z / h)), "seismic coefficient")
    minimum = _finite(0.3 * base, "minimum seismic coefficient")
    maximum = _finite(1.6 * base, "maximum seismic coefficient")
    coefficient = min(max(raw_coefficient, minimum), maximum)
    cases = []
    for index, raw in enumerate(_sequence(data["cases"], "cases")):
        label = f"cases[{index}]"
        case = _mapping(raw, label)
        case_keys = {"id", "direction", "evidence"}
        _check_keys(case, case_keys, case_keys, label)
        cases.append({**case, "coefficient": coefficient})
    force_input = {key: data[key] for key in keys - {"parameters", "cases"}}
    force_input["cases"] = cases
    result = calculate_equipment_seismic(force_input)
    result["parameters"] = {
        "sds": sds, "ap": ap, "rp": rp, "ip": ip, "z_ft": z, "h_ft": h,
        "evidence": parameter_evidence,
    }
    result["coefficient_check"] = {
        "unbounded": raw_coefficient, "minimum": minimum, "maximum": maximum,
        "used": coefficient,
    }
    result["limitations"] = (
        "Evaluates the ASCE/SEI 7-16 equivalent-static horizontal component force and its bounds only. "
        "The user must verify code adoption, seismic hazard, component classification, parameters, operating "
        "weight, geometry, applicability and all required directions. Does not select hazard or factors, assess "
        "exemptions, dynamic response, vibration-isolation impact, vertical seismic effects, load combinations, "
        "anchor forces, attachment-specific requirements or structural capacity. Not design approval."
    )
    return result
