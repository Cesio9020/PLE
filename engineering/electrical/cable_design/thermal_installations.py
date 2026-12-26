"""Review selected conductors using documented shared-thermal models."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.raceway_circuit import _temperature


def _integer(value: object, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise InputError(f"{label} must be an integer from {minimum} to {maximum}")
    return value


def _finite(values: list[float]) -> None:
    if not all(math.isfinite(value) for value in values):
        raise InputError("calculation exceeds the supported numeric range")


def check_duct_bank(data: object, *, _allow_empty: bool = False) -> dict[str, Any]:
    """Evaluate the specified simplified image-method model for occupied ducts."""
    data = mapping(data, "input")
    keys = {
        "evidence", "earth_ambient_c", "conductor_rating_c", "earth_resistivity_k_m_w",
        "encasement_resistivity_k_m_w", "insulation_resistivity_k_m_w",
        "duct_resistivity_k_m_w", "air_resistance_k_m_w", "load_factor",
        "bank_center_depth_m", "envelope_width_m", "envelope_height_m", "ducts",
        "thermal_inventory_complete",
    }
    check_keys(data, keys - {"thermal_inventory_complete", "evidence"}, keys | {"reported_ampacities"}, "input")
    thermal_complete = data.get("thermal_inventory_complete")
    if thermal_complete is not None and not isinstance(thermal_complete, bool):
        raise InputError("thermal_inventory_complete must be a boolean or null")
    missing_inputs = ([] if thermal_complete is True else ["thermal_inventory_complete"])
    if data.get("evidence") is None:
        missing_inputs.append("evidence")
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    ambient = _temperature(data["earth_ambient_c"], "earth_ambient_c")
    rating = _temperature(data["conductor_rating_c"], "conductor_rating_c")
    if ambient >= rating:
        raise InputError("earth_ambient_c must be below conductor_rating_c")
    earth = number(data["earth_resistivity_k_m_w"], "earth_resistivity_k_m_w")
    encasement = number(data["encasement_resistivity_k_m_w"], "encasement_resistivity_k_m_w")
    insulation = number(data["insulation_resistivity_k_m_w"], "insulation_resistivity_k_m_w")
    duct_resistivity = number(data["duct_resistivity_k_m_w"], "duct_resistivity_k_m_w")
    air = number(data["air_resistance_k_m_w"], "air_resistance_k_m_w", allow_zero=True)
    load_factor = number(data["load_factor"], "load_factor", allow_zero=True)
    if load_factor > 1:
        raise InputError("load_factor must be between 0 and 1")
    depth = number(data["bank_center_depth_m"], "bank_center_depth_m")
    width = number(data["envelope_width_m"], "envelope_width_m")
    height = number(data["envelope_height_m"], "envelope_height_m")
    if depth <= height / 2:
        raise InputError("the top of the encasement must be below ground")
    envelope_diameter = math.sqrt(4 * width * height / math.pi)
    raw_ducts = sequence(data["ducts"], "ducts")
    if not raw_ducts or len(raw_ducts) > 500:
        raise InputError("ducts must contain between 1 and 500 ducts")
    ducts = []
    seen = set()
    occupied_count = 0
    for index, raw in enumerate(raw_ducts):
        label = f"ducts[{index}]"
        duct = mapping(raw, label)
        required = {"id", "x_m", "depth_m", "inside_diameter_m", "outside_diameter_m", "occupied", "reserved"}
        check_keys(duct, required, required | {"conductor"}, label)
        duct_id = text(duct["id"], f"{label}.id")
        if duct_id in seen:
            raise InputError(f"{label}.id duplicates another duct")
        seen.add(duct_id)
        x_raw = duct["x_m"]
        if isinstance(x_raw, bool) or not isinstance(x_raw, (float, int)):
            raise InputError(f"{label}.x_m must be a finite number")
        try:
            x = float(x_raw)
        except OverflowError as exc:
            raise InputError(f"{label}.x_m must be a finite number") from exc
        if not math.isfinite(x):
            raise InputError(f"{label}.x_m must be a finite number")
        z = number(duct["depth_m"], f"{label}.depth_m")
        inside = number(duct["inside_diameter_m"], f"{label}.inside_diameter_m")
        outside = number(duct["outside_diameter_m"], f"{label}.outside_diameter_m")
        if outside <= inside:
            raise InputError(f"{label} outside diameter must exceed inside diameter")
        if abs(x) + outside / 2 > width / 2 or abs(z - depth) + outside / 2 > height / 2:
            raise InputError(f"{label} lies outside the encasement")
        occupied = duct["occupied"]
        if not isinstance(occupied, bool):
            raise InputError(f"{label}.occupied must be a boolean")
        reserved = duct["reserved"]
        if not isinstance(reserved, bool):
            raise InputError(f"{label}.reserved must be a boolean")
        if occupied and reserved:
            raise InputError(f"{label} cannot be both occupied and reserved")
        if occupied != ("conductor" in duct):
            raise InputError(f"{label} must specify conductor only when occupied")
        item: dict[str, Any] = {"id": duct_id, "x": x, "depth": z, "inside": inside, "outside": outside}
        if occupied:
            occupied_count += 1
            c = mapping(duct["conductor"], f"{label}.conductor")
            fields = {
                "circuit", "current_carrying_conductors", "operating_current_a",
                "design_current_a", "rac_ohm_per_m", "bare_diameter_m",
                "insulated_diameter_m", "termination_limit_a",
            }
            check_keys(c, fields, fields, f"{label}.conductor")
            item.update({
                "circuit": text(c["circuit"], f"{label}.conductor.circuit"),
                "n": _integer(c["current_carrying_conductors"], f"{label}.conductor.current_carrying_conductors", 1, 10000),
                "operating": number(c["operating_current_a"], f"{label}.conductor.operating_current_a", allow_zero=True),
                "design": number(c["design_current_a"], f"{label}.conductor.design_current_a"),
                "rac": number(c["rac_ohm_per_m"], f"{label}.conductor.rac_ohm_per_m"),
                "bare": number(c["bare_diameter_m"], f"{label}.conductor.bare_diameter_m"),
                "insulated": number(c["insulated_diameter_m"], f"{label}.conductor.insulated_diameter_m"),
                "termination": number(c["termination_limit_a"], f"{label}.conductor.termination_limit_a"),
            })
            if not item["bare"] < item["insulated"] < inside:
                raise InputError(f"{label} conductor diameters must increase and fit inside the duct")
        ducts.append(item)
    if not occupied_count and not _allow_empty:
        raise InputError("at least one duct must be occupied")

    for index, duct in enumerate(ducts):
        for other in ducts[:index]:
            if math.hypot(duct["x"] - other["x"], duct["depth"] - other["depth"]) < (duct["outside"] + other["outside"]) / 2:
                raise InputError(f"ducts {duct['id']!r} and {other['id']!r} overlap")

    results = []
    for duct in ducts:
        if "circuit" not in duct:
            continue
        mutual = 0.0
        for other in ducts:
            if "circuit" not in other or other is duct:
                continue
            distance = math.hypot(duct["x"] - other["x"], duct["depth"] - other["depth"])
            image_distance = math.hypot(duct["x"] - other["x"], duct["depth"] + other["depth"])
            watts = other["n"] * other["operating"] ** 2 * other["rac"]
            mutual += load_factor * watts * earth / (2 * math.pi) * math.log(image_distance / distance)
        ri = insulation / (2 * math.pi) * math.log(duct["insulated"] / duct["bare"])
        rd = duct_resistivity / (2 * math.pi) * math.log(duct["outside"] / duct["inside"]) + air
        re = earth / (2 * math.pi) * math.log(4 * depth / duct["outside"])
        rb = (encasement - earth) / (2 * math.pi) * math.log(4 * depth / envelope_diameter)
        thermal_resistance = ri + rd + re + rb
        _finite([mutual, ri, rd, re, rb, thermal_resistance])
        if thermal_resistance <= 0:
            raise InputError(f"duct {duct['id']!r} has non-positive thermal resistance")
        headroom = rating - ambient - mutual
        raw_ampacity = math.sqrt(headroom / (duct["n"] * duct["rac"] * thermal_resistance)) if headroom > 0 else 0.0
        ampacity = min(raw_ampacity, duct["termination"])
        _finite([raw_ampacity, ampacity])
        results.append({
            "duct": duct["id"], "circuit": duct["circuit"],
            "mutual_heating_rise_k": mutual,
            "thermal_resistance_k_m_w": thermal_resistance,
            "thermal_headroom_k": headroom,
            "ampacity_before_termination_a": raw_ampacity,
            "corrected_ampacity_a": ampacity,
            "design_current_a": duct["design"],
            "comparison": ("not_evaluated_missing_inputs" if evidence is None else
                           "fail" if ampacity < duct["design"] else
                           "pass" if thermal_complete is True else "inconclusive_incomplete_inventory"),
        })
    result = {
        "status": "partial", "evidence": evidence, "inputs": dict(data),
        "missing_inputs": missing_inputs, "thermal_inventory_complete": thermal_complete,
        "envelope_equivalent_diameter_m": envelope_diameter, "ducts": results,
        "limitations": (
            "Simplified project-supplied image-method thermal model only; each occupied duct "
            "represents one set. Inventory, actual currents, geometry, material values, "
            "temperature-dependent AC resistance and applicability are not verified. "
            "Numerical thermal results are conditional on supplied inputs, including any without evidence. "
            "Does not check voltage drop, fill, grounding, protection, reserved-duct rules, "
            "construction clearance or overall design approval."
        ),
    }
    if "reported_ampacities" in data:
        reported_rows = sequence(data["reported_ampacities"], "reported_ampacities")
        if len(reported_rows) > 500:
            raise InputError("reported_ampacities must contain at most 500 entries")
        reviews = []
        seen_circuits = set()
        for index, raw in enumerate(reported_rows):
            label = f"reported_ampacities[{index}]"
            row = mapping(raw, label)
            fields = {"circuit"}
            optional_fields = {"ampacity_per_set_a", "tolerance_a", "evidence"}
            check_keys(row, fields, fields | optional_fields, label)
            circuit = text(row["circuit"], f"{label}.circuit")
            if circuit in seen_circuits:
                raise InputError(f"{label}.circuit duplicates another reported circuit")
            seen_circuits.add(circuit)
            matches = [duct for duct in results if duct["circuit"] == circuit]
            if not matches:
                raise InputError(f"{label}.circuit must identify an occupied circuit in this bank")
            row_missing = [key for key in sorted(optional_fields) if row.get(key) is None]
            missing_inputs.extend(f"{label}.{key}" for key in row_missing)
            reported = (number(row["ampacity_per_set_a"], f"{label}.ampacity_per_set_a", allow_zero=True)
                        if row.get("ampacity_per_set_a") is not None else None)
            tolerance = (number(row["tolerance_a"], f"{label}.tolerance_a", allow_zero=True)
                         if row.get("tolerance_a") is not None else None)
            source = text(row["evidence"], f"{label}.evidence") if row.get("evidence") is not None else None
            limiting = min(duct["corrected_ampacity_a"] for duct in matches)
            comparison = ("inconclusive_missing_inputs" if reported is None or tolerance is None
                          or source is None or evidence is None else
                          "matches" if abs(reported - limiting) <= tolerance
                          else "below" if reported < limiting else "above")
            reviews.append({
                "circuit": circuit, "evidence": source,
                "reported_ampacity_per_set_a": reported, "tolerance_a": tolerance,
                "supplied_duct_limiting_ampacity_per_set_a": limiting,
                "bank_limiting_ampacity_per_set_a": limiting if thermal_complete is True and evidence is not None else None,
                "missing_inputs": row_missing,
                "limiting_ducts": [duct["duct"] for duct in matches if duct["corrected_ampacity_a"] == limiting],
                "comparison": comparison,
            })
        result["reported_ampacity_reviews"] = reviews
    return result


def check_cable_tray(data: object, *, _allow_empty: bool = False) -> dict[str, Any]:
    """Evaluate selected conductors together in one sun-exposed tray."""
    data = mapping(data, "input")
    keys = {
        "evidence", "ambient_c", "conductor_rating_c", "convection_w_m2_k",
        "solar_absorptivity", "solar_irradiance_w_m2", "tray_width_m",
        "maximum_fill_fraction", "fill_inventory_complete", "fill_evidence",
        "additional_cables", "circuits", "thermal_inventory_complete", "grouping_factor",
    }
    optional_keys = {"evidence", "maximum_fill_fraction", "fill_inventory_complete", "fill_evidence",
                     "thermal_inventory_complete"}
    check_keys(data, keys - optional_keys, keys, "input")
    missing_inputs = [key for key in sorted(optional_keys) if data.get(key) is None]
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    ambient = _temperature(data["ambient_c"], "ambient_c")
    rating = _temperature(data["conductor_rating_c"], "conductor_rating_c")
    if ambient >= rating:
        raise InputError("ambient_c must be below conductor_rating_c")
    convection = number(data["convection_w_m2_k"], "convection_w_m2_k")
    absorption = number(data["solar_absorptivity"], "solar_absorptivity", allow_zero=True)
    if absorption > 1:
        raise InputError("solar_absorptivity must not exceed 1")
    solar = number(data["solar_irradiance_w_m2"], "solar_irradiance_w_m2", allow_zero=True)
    width = number(data["tray_width_m"], "tray_width_m")
    fill_limit = (number(data["maximum_fill_fraction"], "maximum_fill_fraction")
                  if data.get("maximum_fill_fraction") is not None else None)
    if fill_limit is not None and fill_limit > 1:
        raise InputError("maximum_fill_fraction must not exceed 1")
    fill_complete = data.get("fill_inventory_complete")
    if fill_complete is not None and not isinstance(fill_complete, bool):
        raise InputError("fill_inventory_complete must be a boolean or null")
    fill_evidence = text(data["fill_evidence"], "fill_evidence") if data.get("fill_evidence") is not None else None
    thermal_complete = data.get("thermal_inventory_complete")
    if thermal_complete is not None and not isinstance(thermal_complete, bool):
        raise InputError("thermal_inventory_complete must be a boolean or null")
    if thermal_complete is not True and "thermal_inventory_complete" not in missing_inputs:
        missing_inputs.append("thermal_inventory_complete")
    grouping = mapping(data["grouping_factor"], "grouping_factor")
    grouping_keys = {"base_conductors", "increment_per_conductor", "evidence"}
    check_keys(grouping, grouping_keys, grouping_keys, "grouping_factor")
    base_conductors = _integer(grouping["base_conductors"], "grouping_factor.base_conductors", 1, 10000)
    increment = number(grouping["increment_per_conductor"], "grouping_factor.increment_per_conductor", allow_zero=True)
    text(grouping["evidence"], "grouping_factor.evidence")
    raw_circuits = sequence(data["circuits"], "circuits")
    if (not raw_circuits and not _allow_empty) or len(raw_circuits) > 1000:
        raise InputError("circuits must contain between 1 and 1000 entries")
    circuits = []
    seen = set()
    for index, raw in enumerate(raw_circuits):
        label = f"circuits[{index}]"
        c = mapping(raw, label)
        fields = {
            "id", "sets", "current_carrying_conductors_per_set", "diameter_m",
            "rac_ohm_per_m", "design_current_a", "termination_limit_a_per_set",
        }
        check_keys(c, fields, fields, label)
        ident = text(c["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another circuit")
        seen.add(ident)
        circuits.append({
            "id": ident,
            "sets": _integer(c["sets"], f"{label}.sets", 1, 1000),
            "n": _integer(c["current_carrying_conductors_per_set"], f"{label}.current_carrying_conductors_per_set", 1, 10000),
            "diameter": number(c["diameter_m"], f"{label}.diameter_m"),
            "rac": number(c["rac_ohm_per_m"], f"{label}.rac_ohm_per_m"),
            "design": number(c["design_current_a"], f"{label}.design_current_a"),
            "termination": number(c["termination_limit_a_per_set"], f"{label}.termination_limit_a_per_set"),
        })
    total_n = sum(c["sets"] * c["n"] for c in circuits)
    if total_n < base_conductors and not (_allow_empty and total_n == 0):
        raise InputError("the tray model requires at least grouping_factor.base_conductors current-carrying conductors")
    diameter_sum = sum(c["sets"] * c["n"] * c["diameter"] for c in circuits)
    additional = sequence(data["additional_cables"], "additional_cables")
    if len(additional) > 1000:
        raise InputError("additional_cables must contain at most 1000 entries")
    for index, raw in enumerate(additional):
        label = f"additional_cables[{index}]"
        cable = mapping(raw, label)
        fields = {"description", "count", "diameter_m", "evidence"}
        check_keys(cable, fields, fields, label)
        text(cable["description"], f"{label}.description")
        text(cable["evidence"], f"{label}.evidence")
        diameter_sum += (
            _integer(cable["count"], f"{label}.count", 1, 100000)
            * number(cable["diameter_m"], f"{label}.diameter_m")
        )
    tray_factor = 1 + increment * (total_n - base_conductors) if total_n else None
    results = []
    for circuit in circuits:
        assert tray_factor is not None
        rth = 1 / (math.pi * circuit["diameter"] * convection)
        solar_rise = absorption * solar * circuit["diameter"] * rth
        headroom = rating - ambient - solar_rise
        raw = math.sqrt(headroom / (circuit["rac"] * rth * tray_factor)) if headroom > 0 else 0.0
        per_set = min(raw, circuit["termination"])
        total = per_set * circuit["sets"]
        _finite([rth, solar_rise, headroom, raw, per_set, total])
        results.append({
            "circuit": circuit["id"], "solar_heating_rise_k": solar_rise,
            "thermal_headroom_k": headroom, "ampacity_before_termination_a_per_set": raw,
            "corrected_ampacity_a_per_set": per_set, "corrected_ampacity_a_total": total,
            "design_current_a": circuit["design"],
            "comparison": ("not_evaluated_missing_inputs" if evidence is None else
                           "fail" if total < circuit["design"] else
                           "pass" if thermal_complete is True else "inconclusive_incomplete_inventory"),
        })
    _finite([diameter_sum])
    fill_fraction = diameter_sum / width
    return {
        "status": "partial", "evidence": evidence, "inputs": dict(data),
        "missing_inputs": missing_inputs, "thermal_inventory_complete": thermal_complete,
        "current_carrying_conductors": total_n, "tray_factor": tray_factor,
        "sum_cable_diameters_m": diameter_sum, "fill_fraction": fill_fraction,
        "fill_evidence": fill_evidence,
        "fill_comparison": (
            "not_evaluated_missing_inputs" if evidence is None or fill_evidence is None else
            "fail" if fill_limit is not None and fill_fraction > fill_limit else
            "not_evaluated_missing_inputs" if fill_limit is None else
            "pass" if fill_complete is True else "inconclusive_incomplete_inventory"
        ),
        "circuits": results,
        "limitations": (
            "Shared thermal model only. Inventory, single-layer spacing, resistance at the "
            "conductor rating and environmental inputs are caller-supplied and unverified. "
            "Numerical thermal and fill results are conditional on supplied inputs, including any without evidence. "
            "Fill is a diameter-sum comparison, not a check of physical spacing. Voltage "
            "drop, grounding, protection and overall design approval are not checked."
        ),
    }
