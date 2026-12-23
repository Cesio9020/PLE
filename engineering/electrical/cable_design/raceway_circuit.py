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
    required = {"circuit"}
    check_keys(data, required, keys, "input")
    missing_inputs = sorted(key for key in keys - required if data.get(key) is None)
    circuit = text(data["circuit"], "circuit")
    candidate_evidence = (text(data["candidate_evidence"], "candidate_evidence")
                          if data.get("candidate_evidence") is not None else None)
    criteria_evidence = (text(data["criteria_evidence"], "criteria_evidence")
                         if data.get("criteria_evidence") is not None else None)
    load_evidence = text(data["load_evidence"], "load_evidence") if data.get("load_evidence") is not None else None
    upstream_evidence = (text(data["upstream_evidence"], "upstream_evidence")
                         if data.get("upstream_evidence") is not None else None)

    sets = data.get("sets")
    if sets is not None and (isinstance(sets, bool) or not isinstance(sets, int) or not 1 <= sets <= 1000):
        raise InputError("sets must be an integer from 1 to 1000")
    phases = data.get("phases")
    if phases is not None and (isinstance(phases, bool) or not isinstance(phases, int) or phases not in (1, 3)):
        raise InputError("phases must be 1 or 3")
    ccc = data.get("current_carrying_conductors_per_raceway")
    if ccc is not None and (isinstance(ccc, bool) or not isinstance(ccc, int) or not 1 <= ccc <= 10000):
        raise InputError("current_carrying_conductors_per_raceway must be an integer from 1 to 10000")

    def optional_number(key: str, *, allow_zero: bool = False) -> float | None:
        return number(data[key], key, allow_zero=allow_zero) if data.get(key) is not None else None

    def optional_temperature(key: str) -> float | None:
        return _temperature(data[key], key) if data.get(key) is not None else None

    design = optional_number("design_current_a")
    vd_load = optional_number("vd_load_a", allow_zero=True)
    voltage = optional_number("system_voltage_v")
    length = optional_number("one_way_length_ft")
    pf = optional_number("power_factor", allow_zero=True)
    if pf is not None and pf > 1:
        raise InputError("power_factor must be between 0 and 1")
    resistance = optional_number("r_ohm_per_kft")
    reactance = optional_number("x_ohm_per_kft", allow_zero=True)
    reference = optional_number("reference_ampacity_a_per_set")
    termination = optional_number("termination_limit_a_per_set")
    ambient = optional_temperature("ambient_c")
    ref_ambient = optional_temperature("reference_ambient_c")
    insulation = optional_temperature("insulation_rating_c")
    if insulation is not None and (
        (ambient is not None and ambient >= insulation) or
        (ref_ambient is not None and ref_ambient >= insulation)
    ):
        raise InputError("ambient and reference temperatures must be below the insulation rating")
    upstream = optional_number("upstream_drop_pct", allow_zero=True)
    circuit_limit = optional_number("circuit_vd_limit_pct")
    cumulative_limit = optional_number("cumulative_vd_limit_pct")

    ambient_factor = (math.sqrt((insulation - ambient) / (insulation - ref_ambient))
                      if insulation is not None and ambient is not None and ref_ambient is not None else None)
    grouping_factor = (1.0 if ccc <= 3 else math.sqrt(3 / ccc)) if ccc is not None else None
    corrected = (reference * ambient_factor * grouping_factor
                 if reference is not None and ambient_factor is not None and grouping_factor is not None else None)
    per_set = min(corrected, termination) if corrected is not None and termination is not None else None
    total_ampacity = per_set * sets if per_set is not None and sets is not None else None
    known_ampacity_bounds = [value * sets for value in (corrected, termination)
                             if value is not None and sets is not None]
    drop_v = (voltage_drop_v(phases, vd_load, length, resistance, reactance, pf, sets)
              if phases is not None and vd_load is not None and length is not None and resistance is not None
              and reactance is not None and pf is not None and sets is not None else None)
    drop_pct = 100 * drop_v / voltage if drop_v is not None and voltage is not None else None
    cumulative_pct = upstream + drop_pct if upstream is not None and drop_pct is not None else None
    supported = candidate_evidence is not None and criteria_evidence is not None and load_evidence is not None
    if not all(math.isfinite(value) for value in (
        ambient_factor, grouping_factor, corrected, total_ampacity, drop_v, drop_pct, cumulative_pct,
        *known_ampacity_bounds,
    ) if value is not None):
        raise InputError("calculation exceeds the supported numeric range")

    return {
        "status": "partial",
        "circuit": circuit,
        "candidate_evidence": candidate_evidence,
        "criteria_evidence": criteria_evidence,
        "load_evidence": load_evidence,
        "upstream_evidence": upstream_evidence,
        "inputs": {key: data.get(key) for key in keys},
        "missing_inputs": missing_inputs,
        "ambient_factor": ambient_factor,
        "grouping_factor": grouping_factor,
        "corrected_ampacity_before_termination_a_per_set": corrected,
        "corrected_ampacity_a_per_set": per_set,
        "corrected_ampacity_a_total": total_ampacity,
        "ampacity_comparison": (
            "not_evaluated_missing_inputs" if not supported else
            "fail" if design is not None and any(bound < design for bound in known_ampacity_bounds) else
            "pass" if design is not None and total_ampacity is not None else "not_evaluated_missing_inputs"
        ),
        "drop_v": drop_v,
        "drop_pct": drop_pct,
        "cumulative_drop_pct": cumulative_pct,
        "circuit_drop_comparison": (
            "not_evaluated_missing_inputs" if drop_pct is None or circuit_limit is None or not supported else
            "pass" if drop_pct <= circuit_limit else "fail"
        ),
        "cumulative_drop_comparison": (
            "fail" if cumulative_limit is not None and criteria_evidence is not None and (
                (supported and drop_pct is not None and drop_pct > cumulative_limit) or
                (upstream is not None and upstream_evidence is not None and upstream > cumulative_limit)
            ) else
            "not_evaluated_missing_inputs" if cumulative_pct is None or cumulative_limit is None
            or upstream_evidence is None or not supported else
            "pass" if cumulative_pct <= cumulative_limit else "fail"
        ),
        "limitations": (
            "Single selected candidate in interior raceway, balanced steady-state single- or "
            "three-phase AC with lagging power factor and equal parallel load sharing. "
            "This is not a cable sizing, code compliance or safety approval. Duct-bank and "
            "tray heating, conductor selection, overcurrent protection, grounding, raceway "
            "fill, equipment, source data and upstream voltage-drop basis are not verified. "
            "Numerical values are conditional on supplied inputs, including any without evidence."
        ),
    }
