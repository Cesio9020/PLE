"""Review one selected raceway conductor against supplied electrical criteria."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text
from engineering.electrical.cable_design.voltage_drop import voltage_drop_v


def _temperature(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite temperature in degrees Celsius")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite temperature in degrees Celsius") from exc
    if not math.isfinite(result) or result < -273.15:
        raise InputError(f"{label} must be a finite temperature at or above absolute zero")
    return result


def check_raceway_circuit(data: object) -> dict[str, Any]:
    """Compare one candidate with supplied ampacity and voltage-drop limits."""
    data = mapping(data, "input")
    keys = {
        "circuit", "candidate_evidence", "criteria_evidence", "load_evidence",
        "design_current_a", "vd_load_a", "sets", "phases", "system_voltage_v",
        "one_way_length_ft", "power_factor", "r_ohm_per_kft", "x_ohm_per_kft",
        "reference_ampacity_a_per_set", "reference_ambient_c", "insulation_rating_c",
        "ambient_c", "current_carrying_conductors_per_raceway",
        "termination_limit_a_per_set", "upstream_drop_pct", "upstream_evidence",
        "circuit_vd_limit_pct", "cumulative_vd_limit_pct",
    }
    check_keys(data, keys, keys, "input")
    circuit = text(data["circuit"], "circuit")
    candidate_evidence = text(data["candidate_evidence"], "candidate_evidence")
    criteria_evidence = text(data["criteria_evidence"], "criteria_evidence")
    load_evidence = text(data["load_evidence"], "load_evidence")
    upstream_evidence = text(data["upstream_evidence"], "upstream_evidence")

    sets = data["sets"]
    if isinstance(sets, bool) or not isinstance(sets, int) or not 1 <= sets <= 1000:
        raise InputError("sets must be an integer from 1 to 1000")
    phases = data["phases"]
    if isinstance(phases, bool) or not isinstance(phases, int) or phases not in (1, 3):
        raise InputError("phases must be 1 or 3")
    ccc = data["current_carrying_conductors_per_raceway"]
    if isinstance(ccc, bool) or not isinstance(ccc, int) or not 1 <= ccc <= 10000:
        raise InputError("current_carrying_conductors_per_raceway must be an integer from 1 to 10000")

    design = number(data["design_current_a"], "design_current_a")
    vd_load = number(data["vd_load_a"], "vd_load_a", allow_zero=True)
    voltage = number(data["system_voltage_v"], "system_voltage_v")
    length = number(data["one_way_length_ft"], "one_way_length_ft")
    pf = number(data["power_factor"], "power_factor", allow_zero=True)
    if pf > 1:
        raise InputError("power_factor must be between 0 and 1")
    resistance = number(data["r_ohm_per_kft"], "r_ohm_per_kft")
    reactance = number(data["x_ohm_per_kft"], "x_ohm_per_kft", allow_zero=True)
    reference = number(data["reference_ampacity_a_per_set"], "reference_ampacity_a_per_set")
    termination = number(data["termination_limit_a_per_set"], "termination_limit_a_per_set")
    ambient = _temperature(data["ambient_c"], "ambient_c")
    ref_ambient = _temperature(data["reference_ambient_c"], "reference_ambient_c")
    insulation = _temperature(data["insulation_rating_c"], "insulation_rating_c")
    if ambient >= insulation or ref_ambient >= insulation:
        raise InputError("ambient and reference temperatures must be below the insulation rating")
    upstream = number(data["upstream_drop_pct"], "upstream_drop_pct", allow_zero=True)
    circuit_limit = number(data["circuit_vd_limit_pct"], "circuit_vd_limit_pct")
    cumulative_limit = number(data["cumulative_vd_limit_pct"], "cumulative_vd_limit_pct")

    ambient_factor = math.sqrt((insulation - ambient) / (insulation - ref_ambient))
    grouping_factor = 1.0 if ccc <= 3 else math.sqrt(3 / ccc)
    corrected = reference * ambient_factor * grouping_factor
    per_set = min(corrected, termination)
    total_ampacity = per_set * sets
    drop_v = voltage_drop_v(phases, vd_load, length, resistance, reactance, pf, sets)
    drop_pct = 100 * drop_v / voltage
    cumulative_pct = upstream + drop_pct
    if not all(math.isfinite(value) for value in (
        ambient_factor, grouping_factor, corrected, total_ampacity, drop_v, drop_pct, cumulative_pct
    )):
        raise InputError("calculation exceeds the supported numeric range")

    return {
        "status": "partial",
        "circuit": circuit,
        "candidate_evidence": candidate_evidence,
        "criteria_evidence": criteria_evidence,
        "load_evidence": load_evidence,
        "upstream_evidence": upstream_evidence,
        "inputs": dict(data),
        "ambient_factor": ambient_factor,
        "grouping_factor": grouping_factor,
        "corrected_ampacity_before_termination_a_per_set": corrected,
        "corrected_ampacity_a_per_set": per_set,
        "corrected_ampacity_a_total": total_ampacity,
        "ampacity_comparison": "pass" if total_ampacity >= design else "fail",
        "drop_v": drop_v,
        "drop_pct": drop_pct,
        "cumulative_drop_pct": cumulative_pct,
        "circuit_drop_comparison": "pass" if drop_pct <= circuit_limit else "fail",
        "cumulative_drop_comparison": "pass" if cumulative_pct <= cumulative_limit else "fail",
        "limitations": (
            "Single selected candidate in interior raceway, balanced steady-state single- or "
            "three-phase AC with lagging power factor and equal parallel load sharing. "
            "This is not a cable sizing, code compliance or safety approval. Duct-bank and "
            "tray heating, conductor selection, overcurrent protection, grounding, raceway "
            "fill, equipment, source data and upstream voltage-drop basis are not verified."
        ),
    }
