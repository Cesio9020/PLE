"""Compare selected cable, termination and raceway geometry with supplied limits."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.thermal_installations import _integer


_COMMON_FIELDS = {
    "circuit", "evidence", "sets", "maximum_sets", "phase_area_cmil",
    "minimum_parallel_phase_area_cmil", "ampacity_only_phase_area_cmil",
    "base_egc_area_cmil", "selected_egc_area_cmil", "egc_material", "terminals",
}


def check_common_cable_constraints(data: object) -> dict[str, Any]:
    """Compare selected conductor, grounding and terminal values."""
    data = mapping(data, "input")
    check_keys(data, _COMMON_FIELDS, _COMMON_FIELDS, "input")
    circuit = text(data["circuit"], "circuit")
    evidence = text(data["evidence"], "evidence")
    sets = _integer(data["sets"], "sets", 1, 1000)
    maximum_sets = _integer(data["maximum_sets"], "maximum_sets", 1, 1000)
    phase = number(data["phase_area_cmil"], "phase_area_cmil")
    parallel_min = number(data["minimum_parallel_phase_area_cmil"], "minimum_parallel_phase_area_cmil")
    ampacity_phase = number(data["ampacity_only_phase_area_cmil"], "ampacity_only_phase_area_cmil")
    base_egc = number(data["base_egc_area_cmil"], "base_egc_area_cmil")
    egc = number(data["selected_egc_area_cmil"], "selected_egc_area_cmil")
    material = text(data["egc_material"], "egc_material")
    ratio = max(1.0, phase / ampacity_phase)
    required_egc = base_egc * ratio
    if not math.isfinite(required_egc):
        raise InputError("grounding calculation exceeds the supported numeric range")

    terminals = sequence(data["terminals"], "terminals")
    if len(terminals) < 2:
        raise InputError("terminals must include both circuit ends")
    terminal_results = []
    seen = set()
    for index, raw in enumerate(terminals):
        label = f"terminals[{index}]"
        terminal = mapping(raw, label)
        fields = {"name", "maximum_conductor_area_cmil", "terminals_per_phase", "evidence"}
        check_keys(terminal, fields, fields, label)
        name = text(terminal["name"], f"{label}.name")
        if name in seen:
            raise InputError(f"{label}.name duplicates another terminal")
        seen.add(name)
        max_area = number(terminal["maximum_conductor_area_cmil"], f"{label}.maximum_conductor_area_cmil")
        count = _integer(terminal["terminals_per_phase"], f"{label}.terminals_per_phase", 1, 1000)
        terminal_results.append({
            "name": name, "evidence": text(terminal["evidence"], f"{label}.evidence"),
            "size_comparison": "pass" if phase <= max_area else "fail",
            "count_comparison": "pass" if sets <= count else "fail",
        })

    return {
        "status": "partial", "circuit": circuit, "evidence": evidence, "inputs": dict(data),
        "set_count_comparison": "pass" if sets <= maximum_sets else "fail",
        "parallel_size_comparison": "pass" if sets == 1 or phase >= parallel_min else "fail",
        "egc_required_area_cmil": required_egc,
        "egc_area_comparison": "pass" if egc >= required_egc else "fail",
        "egc_material_comparison": "pass" if material.casefold() == "copper" else "fail",
        "terminals": terminal_results,
        "limitations": (
            "Selected-candidate comparisons only. Supplied code-table values, the "
            "ampacity-only phase baseline, material compatibility and terminal data "
            "are not verified. Protection and overall compliance are not checked."
        ),
    }


def check_cable_constraints(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = _COMMON_FIELDS | {"raceway"}
    check_keys(data, keys, keys, "input")
    common = check_common_cable_constraints({key: data[key] for key in _COMMON_FIELDS})
    raceway = mapping(data["raceway"], "raceway")
    fields = {
        "evidence", "inside_diameter_in", "inside_area_sq_in", "fill_limit_fraction",
        "installed_trade_rank", "reference_trade_rank", "conductors",
        "inventory_complete", "jam_lower_ratio", "jam_upper_ratio",
    }
    check_keys(raceway, fields, fields, "raceway")
    raceway_evidence = text(raceway["evidence"], "raceway.evidence")
    inside_diameter = number(raceway["inside_diameter_in"], "raceway.inside_diameter_in")
    inside_area = number(raceway["inside_area_sq_in"], "raceway.inside_area_sq_in")
    fill_limit = number(raceway["fill_limit_fraction"], "raceway.fill_limit_fraction")
    if fill_limit > 1:
        raise InputError("raceway.fill_limit_fraction must not exceed 1")
    installed_rank = _integer(raceway["installed_trade_rank"], "raceway.installed_trade_rank", 1, 10000)
    reference_rank = _integer(raceway["reference_trade_rank"], "raceway.reference_trade_rank", 1, 10000)
    complete = raceway["inventory_complete"]
    if not isinstance(complete, bool):
        raise InputError("raceway.inventory_complete must be a boolean")
    lower = number(raceway["jam_lower_ratio"], "raceway.jam_lower_ratio")
    upper = number(raceway["jam_upper_ratio"], "raceway.jam_upper_ratio")
    if lower >= upper:
        raise InputError("raceway jam lower ratio must be less than upper ratio")
    conductors = sequence(raceway["conductors"], "raceway.conductors")
    if not conductors or len(conductors) > 1000:
        raise InputError("raceway.conductors must contain between 1 and 1000 entries")
    total_area = 0.0
    total_count = 0
    diameters = set()
    for index, raw in enumerate(conductors):
        label = f"raceway.conductors[{index}]"
        conductor = mapping(raw, label)
        conductor_keys = {"description", "count", "diameter_in", "area_sq_in", "evidence"}
        check_keys(conductor, conductor_keys, conductor_keys, label)
        text(conductor["description"], f"{label}.description")
        text(conductor["evidence"], f"{label}.evidence")
        count = _integer(conductor["count"], f"{label}.count", 1, 100000)
        diameter = number(conductor["diameter_in"], f"{label}.diameter_in")
        area = number(conductor["area_sq_in"], f"{label}.area_sq_in")
        total_count += count
        total_area += count * area
        diameters.add(diameter)
    fill = total_area / inside_area
    if not math.isfinite(fill):
        raise InputError("raceway fill calculation exceeds the supported numeric range")
    if not complete:
        jam_status = "inconclusive"
    elif total_count != 3:
        jam_status = "not_applicable"
    elif len(diameters) != 1:
        jam_status = "inconclusive"
    else:
        jam_ratio = inside_diameter / next(iter(diameters))
        if not math.isfinite(jam_ratio):
            raise InputError("raceway jam calculation exceeds the supported numeric range")
        jam_status = "fail" if lower <= jam_ratio <= upper else "pass"

    return {
        **common, "inputs": dict(data), "raceway_evidence": raceway_evidence,
        "raceway_fill_fraction": fill,
        "raceway_fill_comparison": (
            "fail" if fill > fill_limit else "pass" if complete else "inconclusive"
        ),
        "raceway_reference_size_comparison": "pass" if installed_rank >= reference_rank else "fail",
        "individual_conductor_fit_comparison": "pass" if max(diameters) <= inside_diameter else "fail",
        "jam_ratio": jam_ratio if jam_status in ("pass", "fail") else None,
        "jam_comparison": jam_status,
        "limitations": (
            "Selected-candidate comparisons only. Supplied code-table values, phase ampacity-only "
            "baseline, equal-set sizing, material rules, complete conductor inventory, raceway "
            "trade ranks and terminal compatibility are not verified. Different conductor "
            "diameters require independent jam assessment. Ampacity, voltage drop, protective "
            "device coordination, reduced-size termination tails, material compatibility, "
            "overall compliance and safety are not checked."
        ),
    }
