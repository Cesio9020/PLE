"""Calculate balanced AC voltage drop across supplied circuit sections and load cases."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def voltage_drop_v(
    phases: int, current_a: float, length_ft: float, resistance: float,
    reactance: float, power_factor: float, sets: int,
) -> float:
    coefficient = math.sqrt(3) if phases == 3 else 2.0
    result = (
        coefficient * current_a * (length_ft / 1000)
        * (resistance * power_factor + reactance * math.sqrt(max(0.0, 1 - power_factor * power_factor))) / sets
    )
    if not math.isfinite(result):
        raise InputError("voltage-drop calculation exceeds the supported numeric range")
    return result


def check_voltage_drop_circuit(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {"circuit", "evidence", "sets", "phases", "system_voltage_v", "segments", "cases"}
    optional = {"sets", "phases", "system_voltage_v", "evidence"}
    check_keys(data, fields - optional, fields, "input")
    missing_inputs = [key for key in sorted(optional) if data.get(key) is None]
    circuit = text(data["circuit"], "circuit")
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    sets = data.get("sets")
    if sets is not None and (isinstance(sets, bool) or not isinstance(sets, int) or not 1 <= sets <= 1000):
        raise InputError("sets must be an integer from 1 to 1000")
    phases = data.get("phases")
    if phases is not None and (isinstance(phases, bool) or not isinstance(phases, int) or phases not in (1, 3)):
        raise InputError("phases must be 1 or 3")
    voltage = number(data["system_voltage_v"], "system_voltage_v") if data.get("system_voltage_v") is not None else None
    raw_segments = sequence(data["segments"], "segments")
    if not raw_segments or len(raw_segments) > 1000:
        raise InputError("segments must contain between 1 and 1000 entries")
    segments = []
    seen = set()
    for index, raw in enumerate(raw_segments):
        label = f"segments[{index}]"
        segment = mapping(raw, label)
        sf = {"id", "one_way_length_ft", "r_ohm_per_kft", "x_ohm_per_kft", "evidence"}
        input_fields = {"one_way_length_ft", "r_ohm_per_kft", "x_ohm_per_kft", "evidence"}
        check_keys(segment, sf - input_fields, sf, label)
        ident = text(segment["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another segment")
        seen.add(ident)
        missing_inputs.extend(f"segments[{ident}].{key}" for key in sorted(input_fields) if segment.get(key) is None)
        segments.append({
            "id": ident,
            "length": (number(segment["one_way_length_ft"], f"{label}.one_way_length_ft")
                       if segment.get("one_way_length_ft") is not None else None),
            "r": (number(segment["r_ohm_per_kft"], f"{label}.r_ohm_per_kft")
                  if segment.get("r_ohm_per_kft") is not None else None),
            "x": (number(segment["x_ohm_per_kft"], f"{label}.x_ohm_per_kft", allow_zero=True)
                  if segment.get("x_ohm_per_kft") is not None else None),
            "evidence": (text(segment["evidence"], f"{label}.evidence")
                         if segment.get("evidence") is not None else None),
        })
    raw_cases = sequence(data["cases"], "cases")
    if not raw_cases or len(raw_cases) > 1000:
        raise InputError("cases must contain between 1 and 1000 entries")
    results = []
    seen = set()
    for index, raw in enumerate(raw_cases):
        label = f"cases[{index}]"
        case = mapping(raw, label)
        cf = {"id", "vd_load_a", "power_factor", "circuit_limit_pct", "evidence"}
        input_fields = {"vd_load_a", "power_factor", "circuit_limit_pct", "evidence"}
        check_keys(case, cf - input_fields, cf, label)
        ident = text(case["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another case")
        seen.add(ident)
        missing_inputs.extend(f"cases[{ident}].{key}" for key in sorted(input_fields) if case.get(key) is None)
        current = (number(case["vd_load_a"], f"{label}.vd_load_a", allow_zero=True)
                   if case.get("vd_load_a") is not None else None)
        pf = (number(case["power_factor"], f"{label}.power_factor", allow_zero=True)
              if case.get("power_factor") is not None else None)
        if pf is not None and pf > 1:
            raise InputError(f"{label}.power_factor must be between 0 and 1")
        limit = (number(case["circuit_limit_pct"], f"{label}.circuit_limit_pct")
                 if case.get("circuit_limit_pct") is not None else None)
        source = text(case["evidence"], f"{label}.evidence") if case.get("evidence") is not None else None
        parts = []
        for segment in segments:
            length, resistance, reactance = segment["length"], segment["r"], segment["x"]
            drop = (voltage_drop_v(phases, current, length, resistance, reactance, pf, sets)
                    if phases is not None and current is not None and length is not None and resistance is not None
                    and reactance is not None and pf is not None and sets is not None
                    else None)
            parts.append({"id": segment["id"], "evidence": segment["evidence"], "drop_v": drop})
        known_parts = [part["drop_v"] for part in parts if part["drop_v"] is not None]
        known_drop = sum(known_parts) if known_parts else None
        total_v = known_drop if len(known_parts) == len(parts) else None
        drop_pct = 100 * total_v / voltage if total_v is not None and voltage is not None else None
        if (known_drop is not None and not math.isfinite(known_drop)) or (drop_pct is not None and not math.isfinite(drop_pct)):
            raise InputError("voltage-drop calculation exceeds the supported numeric range")
        results.append({
            "id": ident, "evidence": source, "segments": parts, "drop_v": total_v, "known_segment_drop_v": known_drop,
            "drop_pct": drop_pct, "circuit_limit_pct": limit,
            "circuit_comparison": ("not_evaluated" if drop_pct is None or limit is None or evidence is None
                                   or source is None or any(segment["evidence"] is None for segment in segments) else
                                   "pass" if drop_pct <= limit else "fail"),
        })
    return {
        "status": "partial", "circuit": circuit, "evidence": evidence, "inputs": dict(data),
        "missing_inputs": sorted(missing_inputs),
        "cases": results,
        "limitations": (
            "Balanced steady-state single- or three-phase AC, lagging power factor and equal "
            "load sharing among parallel sets. Numerical drops are conditional on supplied inputs, "
            "including any without evidence. Source values, path geometry, loads, impedance "
            "temperature, transformer behavior and protection are not verified; this is not "
            "a code compliance or safety approval."
        ),
    }
