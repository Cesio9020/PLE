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
    check_keys(data, fields, fields, "input")
    circuit = text(data["circuit"], "circuit")
    evidence = text(data["evidence"], "evidence")
    sets = data["sets"]
    if isinstance(sets, bool) or not isinstance(sets, int) or not 1 <= sets <= 1000:
        raise InputError("sets must be an integer from 1 to 1000")
    phases = data["phases"]
    if isinstance(phases, bool) or not isinstance(phases, int) or phases not in (1, 3):
        raise InputError("phases must be 1 or 3")
    voltage = number(data["system_voltage_v"], "system_voltage_v")
    raw_segments = sequence(data["segments"], "segments")
    if not raw_segments or len(raw_segments) > 1000:
        raise InputError("segments must contain between 1 and 1000 entries")
    segments = []
    seen = set()
    for index, raw in enumerate(raw_segments):
        label = f"segments[{index}]"
        segment = mapping(raw, label)
        sf = {"id", "one_way_length_ft", "r_ohm_per_kft", "x_ohm_per_kft", "evidence"}
        check_keys(segment, sf, sf, label)
        ident = text(segment["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another segment")
        seen.add(ident)
        segments.append({
            "id": ident, "length": number(segment["one_way_length_ft"], f"{label}.one_way_length_ft"),
            "r": number(segment["r_ohm_per_kft"], f"{label}.r_ohm_per_kft"),
            "x": number(segment["x_ohm_per_kft"], f"{label}.x_ohm_per_kft", allow_zero=True),
            "evidence": text(segment["evidence"], f"{label}.evidence"),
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
        check_keys(case, cf, cf, label)
        ident = text(case["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another case")
        seen.add(ident)
        current = number(case["vd_load_a"], f"{label}.vd_load_a", allow_zero=True)
        pf = number(case["power_factor"], f"{label}.power_factor", allow_zero=True)
        if pf > 1:
            raise InputError(f"{label}.power_factor must be between 0 and 1")
        limit = number(case["circuit_limit_pct"], f"{label}.circuit_limit_pct")
        source = text(case["evidence"], f"{label}.evidence")
        parts = [
            {
                "id": segment["id"], "evidence": segment["evidence"],
                "drop_v": voltage_drop_v(phases, current, segment["length"], segment["r"], segment["x"], pf, sets),
            }
            for segment in segments
        ]
        total_v = sum(part["drop_v"] for part in parts)
        drop_pct = 100 * total_v / voltage
        if not math.isfinite(drop_pct):
            raise InputError("voltage-drop calculation exceeds the supported numeric range")
        results.append({
            "id": ident, "evidence": source, "segments": parts, "drop_v": total_v,
            "drop_pct": drop_pct, "circuit_limit_pct": limit,
            "circuit_comparison": "pass" if drop_pct <= limit else "fail",
        })
    return {
        "status": "partial", "circuit": circuit, "evidence": evidence, "inputs": dict(data),
        "cases": results,
        "limitations": (
            "Balanced steady-state single- or three-phase AC, lagging power factor and equal "
            "load sharing among parallel sets. Source values, path geometry, loads, impedance "
            "temperature, transformer behavior and protection are not verified; this is not "
            "a code compliance or safety approval."
        ),
    }
