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
    required = {"circuit"}
    check_keys(data, required, _COMMON_FIELDS, "input")
    missing_inputs = sorted(key for key in _COMMON_FIELDS - required if data.get(key) is None)
    circuit = text(data["circuit"], "circuit")
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    def optional_number(key: str) -> float | None:
        return number(data[key], key) if data.get(key) is not None else None

    sets = _integer(data["sets"], "sets", 1, 1000) if data.get("sets") is not None else None
    maximum_sets = (_integer(data["maximum_sets"], "maximum_sets", 1, 1000)
                    if data.get("maximum_sets") is not None else None)
    phase = optional_number("phase_area_cmil")
    parallel_min = optional_number("minimum_parallel_phase_area_cmil")
    ampacity_phase = optional_number("ampacity_only_phase_area_cmil")
    base_egc = optional_number("base_egc_area_cmil")
    egc = optional_number("selected_egc_area_cmil")
    material = text(data["egc_material"], "egc_material") if data.get("egc_material") is not None else None
    required_egc = (base_egc * max(1.0, phase / ampacity_phase)
                    if base_egc is not None and phase is not None and ampacity_phase is not None else None)
    if required_egc is not None and not math.isfinite(required_egc):
        raise InputError("grounding calculation exceeds the supported numeric range")

    terminals = sequence(data["terminals"], "terminals") if data.get("terminals") is not None else None
    if terminals is not None and len(terminals) < 2:
        raise InputError("terminals must include both circuit ends")
    terminal_results = []
    seen = set()
    for index, raw in enumerate(terminals or []):
        label = f"terminals[{index}]"
        terminal = mapping(raw, label)
        fields = {"name", "maximum_conductor_area_cmil", "terminals_per_phase", "evidence"}
        check_keys(terminal, {"name"}, fields, label)
        name = text(terminal["name"], f"{label}.name")
        if name in seen:
            raise InputError(f"{label}.name duplicates another terminal")
        seen.add(name)
        missing_inputs.extend(f"{label}.{key}" for key in ("maximum_conductor_area_cmil", "terminals_per_phase", "evidence")
                              if terminal.get(key) is None)
        max_area = (number(terminal["maximum_conductor_area_cmil"], f"{label}.maximum_conductor_area_cmil")
                    if terminal.get("maximum_conductor_area_cmil") is not None else None)
        count = (_integer(terminal["terminals_per_phase"], f"{label}.terminals_per_phase", 1, 1000)
                 if terminal.get("terminals_per_phase") is not None else None)
        terminal_evidence = (text(terminal["evidence"], f"{label}.evidence")
                             if terminal.get("evidence") is not None else None)
        terminal_results.append({
            "name": name, "evidence": terminal_evidence,
            "size_comparison": ("not_evaluated_missing_inputs" if phase is None or max_area is None
                                or evidence is None or terminal_evidence is None else
                                "pass" if phase <= max_area else "fail"),
            "count_comparison": ("not_evaluated_missing_inputs" if sets is None or count is None
                                 or evidence is None or terminal_evidence is None else
                                 "pass" if sets <= count else "fail"),
        })

    return {
        "status": "partial", "circuit": circuit, "evidence": evidence,
        "inputs": {key: data.get(key) for key in _COMMON_FIELDS}, "missing_inputs": missing_inputs,
        "set_count_comparison": ("not_evaluated_missing_inputs" if sets is None or maximum_sets is None
                                 or evidence is None else
                                 "pass" if sets <= maximum_sets else "fail"),
        "parallel_size_comparison": ("not_evaluated_missing_inputs" if evidence is None else
                                     "pass" if sets == 1 else
                                     "not_evaluated_missing_inputs" if sets is None or phase is None or parallel_min is None else
                                     "pass" if phase >= parallel_min else "fail"),
        "egc_required_area_cmil": required_egc,
        "egc_area_comparison": ("not_evaluated_missing_inputs" if evidence is None else
                                "fail" if egc is not None and base_egc is not None and egc < base_egc else
                                "not_evaluated_missing_inputs" if egc is None or required_egc is None else
                                "pass" if egc >= required_egc else "fail"),
        "egc_material_comparison": ("not_evaluated_missing_inputs" if material is None or evidence is None else
                                    "pass" if material.casefold() == "copper" else "fail"),
        "terminals": terminal_results if terminals is not None else None,
        "limitations": (
            "Selected-candidate comparisons only. Supplied code-table values, the "
            "ampacity-only phase baseline, material compatibility and terminal data "
            "are not verified. Numeric grounding area is conditional on supplied inputs, "
            "including any without evidence. Protection and overall compliance are not checked."
        ),
    }


def check_cable_constraints(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = _COMMON_FIELDS | {"raceway"}
    check_keys(data, {"circuit"}, keys, "input")
    common = check_common_cable_constraints({key: data[key] for key in _COMMON_FIELDS if key in data})
    missing_inputs = list(common["missing_inputs"])
    if data.get("raceway") is None:
        missing_inputs.append("raceway")
        return {
            **common, "inputs": {**common["inputs"], "raceway": None}, "missing_inputs": missing_inputs,
            "raceway_evidence": None, "raceway_fill_fraction": None, "known_raceway_fill_fraction": None,
            "raceway_fill_comparison": "not_evaluated_missing_inputs",
            "raceway_reference_size_comparison": "not_evaluated_missing_inputs",
            "individual_conductor_fit_comparison": "not_evaluated_missing_inputs",
            "jam_ratio": None, "jam_comparison": "not_evaluated_missing_inputs",
        }
    raceway = mapping(data["raceway"], "raceway")
    fields = {
        "evidence", "inside_diameter_in", "inside_area_sq_in", "fill_limit_fraction",
        "installed_trade_rank", "reference_trade_rank", "conductors",
        "inventory_complete", "jam_lower_ratio", "jam_upper_ratio",
    }
    check_keys(raceway, set(), fields, "raceway")
    missing_inputs.extend(f"raceway.{key}" for key in sorted(fields) if raceway.get(key) is None)
    raceway_evidence = (text(raceway["evidence"], "raceway.evidence")
                        if raceway.get("evidence") is not None else None)
    def optional_raceway_number(key: str) -> float | None:
        return number(raceway[key], f"raceway.{key}") if raceway.get(key) is not None else None

    inside_diameter = optional_raceway_number("inside_diameter_in")
    inside_area = optional_raceway_number("inside_area_sq_in")
    fill_limit = optional_raceway_number("fill_limit_fraction")
    if fill_limit is not None and fill_limit > 1:
        raise InputError("raceway.fill_limit_fraction must not exceed 1")
    installed_rank = (_integer(raceway["installed_trade_rank"], "raceway.installed_trade_rank", 1, 10000)
                      if raceway.get("installed_trade_rank") is not None else None)
    reference_rank = (_integer(raceway["reference_trade_rank"], "raceway.reference_trade_rank", 1, 10000)
                      if raceway.get("reference_trade_rank") is not None else None)
    complete = raceway.get("inventory_complete")
    if complete is not None and not isinstance(complete, bool):
        raise InputError("raceway.inventory_complete must be a boolean or null")
    lower = optional_raceway_number("jam_lower_ratio")
    upper = optional_raceway_number("jam_upper_ratio")
    if lower is not None and upper is not None and lower >= upper:
        raise InputError("raceway jam lower ratio must be less than upper ratio")
    conductors = sequence(raceway["conductors"], "raceway.conductors") if raceway.get("conductors") is not None else None
    if conductors is not None and (not conductors or len(conductors) > 1000):
        raise InputError("raceway.conductors must contain between 1 and 1000 entries")
    total_area = 0.0
    supported_area = 0.0
    total_count = 0
    diameters: set[float] = set()
    supported_diameters: set[float] = set()
    conductors_evidenced = conductors is not None
    area_complete = count_complete = diameter_complete = conductors is not None
    for index, raw in enumerate(conductors or []):
        label = f"raceway.conductors[{index}]"
        conductor = mapping(raw, label)
        conductor_keys = {"description", "count", "diameter_in", "area_sq_in", "evidence"}
        check_keys(conductor, {"description"}, conductor_keys, label)
        text(conductor["description"], f"{label}.description")
        conductor_evidence = (text(conductor["evidence"], f"{label}.evidence")
                              if conductor.get("evidence") is not None else None)
        conductors_evidenced &= conductor_evidence is not None
        missing_inputs.extend(f"{label}.{key}" for key in ("count", "diameter_in", "area_sq_in", "evidence")
                              if conductor.get(key) is None)
        count = _integer(conductor["count"], f"{label}.count", 1, 100000) if conductor.get("count") is not None else None
        diameter = number(conductor["diameter_in"], f"{label}.diameter_in") if conductor.get("diameter_in") is not None else None
        area = number(conductor["area_sq_in"], f"{label}.area_sq_in") if conductor.get("area_sq_in") is not None else None
        if count is not None:
            total_count += count
        else:
            count_complete = False
        if count is not None and area is not None:
            total_area += count * area
            if conductor_evidence is not None:
                supported_area += count * area
        else:
            area_complete = False
        if diameter is not None:
            diameters.add(diameter)
            if conductor_evidence is not None:
                supported_diameters.add(diameter)
        else:
            diameter_complete = False
    if not math.isfinite(total_area):
        raise InputError("raceway fill calculation exceeds the supported numeric range")
    known_fill = total_area / inside_area if inside_area is not None and conductors is not None else None
    fill = known_fill if complete is True and area_complete else None
    if known_fill is not None and not math.isfinite(known_fill):
        raise InputError("raceway fill calculation exceeds the supported numeric range")
    supported_fill = supported_area / inside_area if inside_area is not None and conductors is not None else None
    jam_ratio = None
    if complete is not True or not count_complete:
        jam_status = "inconclusive"
    elif total_count != 3:
        jam_status = "not_applicable"
    elif not diameter_complete:
        jam_status = "inconclusive"
    elif len(diameters) != 1:
        jam_status = "inconclusive"
    elif inside_diameter is None:
        jam_status = "not_evaluated_missing_inputs"
    else:
        jam_ratio = inside_diameter / next(iter(diameters))
        if not math.isfinite(jam_ratio):
            raise InputError("raceway jam calculation exceeds the supported numeric range")
        jam_status = ("not_evaluated_missing_inputs" if lower is None or upper is None else
                      "fail" if lower <= jam_ratio <= upper else "pass")
    if raceway_evidence is None or (conductors is not None and not conductors_evidenced):
        jam_status = "not_evaluated_missing_inputs"

    return {
        **common, "inputs": {**common["inputs"], "raceway": dict(raceway)},
        "missing_inputs": missing_inputs, "raceway_evidence": raceway_evidence,
        "raceway_fill_fraction": fill, "known_raceway_fill_fraction": known_fill,
        "raceway_fill_comparison": (
            "not_evaluated_missing_inputs" if known_fill is None or fill_limit is None or raceway_evidence is None else
            "fail" if supported_fill is not None and supported_fill > fill_limit else
            "not_evaluated_missing_inputs" if not conductors_evidenced else
            "pass" if fill is not None else "inconclusive"
        ),
        "raceway_reference_size_comparison": (
            "not_evaluated_missing_inputs" if installed_rank is None or reference_rank is None
            or raceway_evidence is None else
            "pass" if installed_rank >= reference_rank else "fail"),
        "individual_conductor_fit_comparison": (
            "not_evaluated_missing_inputs" if inside_diameter is None or not diameters or raceway_evidence is None else
            "fail" if supported_diameters and max(supported_diameters) > inside_diameter else
            "not_evaluated_missing_inputs" if not conductors_evidenced else
            "pass" if complete is True and diameter_complete else "inconclusive"),
        "jam_ratio": jam_ratio,
        "jam_comparison": jam_status,
        "limitations": (
            "Selected-candidate comparisons only. Supplied code-table values, phase ampacity-only "
            "baseline, equal-set sizing, material rules, complete conductor inventory, raceway "
            "trade ranks and terminal compatibility are not verified. Different conductor "
            "diameters require independent jam assessment. Ampacity, voltage drop, protective "
            "device coordination, reduced-size termination tails, material compatibility, "
            "overall compliance and safety are not checked. Numeric fill and jam ratios are "
            "conditional on supplied values, including any without evidence."
        ),
    }
