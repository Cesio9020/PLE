"""Screen supplied excavation support geometry and anchor arithmetic."""

from __future__ import annotations

import math
from typing import Any

from engineering.civil.geotechnical.excavation_uplift import _elevation
from engineering.common.partial import MissingInputTracker
from engineering.common.validation import InputError, check_keys, mapping, number, text


def _review_clay_toe(
    data: object, excavation: float, toe: float, layer_bottom: float, anchor: float,
    strength_reference: dict[str, Any] | None, missing_inputs: MissingInputTracker,
) -> dict[str, Any]:
    model = mapping(data, "undrained_clay_toe_model")
    fields = {"shear_strength_psf", "vertical_overburden_psf", "driving_moment_ft_lb_per_ft",
              "required_factor_of_safety", "evidence"}
    check_keys(model, {"evidence"}, fields, "undrained_clay_toe_model")
    strength = missing_inputs.optional_number(
        model, "shear_strength_psf", path="undrained_clay_toe_model.shear_strength_psf",
        required_for="clay_toe_net_pressure_and_resistance",
    )
    overburden = missing_inputs.optional_number(
        model, "vertical_overburden_psf", path="undrained_clay_toe_model.vertical_overburden_psf",
        required_for="clay_toe_net_pressure_and_resistance", allow_zero=True,
    )
    driving_moment = missing_inputs.optional_number(
        model, "driving_moment_ft_lb_per_ft",
        path="undrained_clay_toe_model.driving_moment_ft_lb_per_ft",
        required_for="clay_toe_moment_ratio",
    )
    required = missing_inputs.optional_number(
        model, "required_factor_of_safety",
        path="undrained_clay_toe_model.required_factor_of_safety",
        required_for="clay_toe_comparison",
    )
    evidence = text(model["evidence"], "undrained_clay_toe_model.evidence")
    depth = excavation - max(toe, layer_bottom)
    pressure = 4 * strength - overburden if strength is not None and overburden is not None else None
    if not all(math.isfinite(value) for value in (depth, pressure) if value is not None):
        raise InputError("clay toe model values must be finite")
    force = moment = ratio = None
    if depth > 0 and pressure is not None and pressure > 0:
        force = pressure * depth
        moment = force * (anchor - excavation + depth / 2)
        ratio = moment / driving_moment if driving_moment is not None else None
        if not all(math.isfinite(value) for value in (force, moment, ratio) if value is not None):
            raise InputError("clay toe model results must be finite")
    if depth == 0:
        comparison = "inconclusive_no_clay_embedment"
    elif pressure is None:
        comparison = "inconclusive_missing_inputs"
    elif pressure <= 0:
        comparison = "inconclusive_nonpositive_net_pressure"
    elif toe < layer_bottom:
        comparison = "inconclusive_additional_stratum"
    elif strength_reference is not None and strength is not None and not (
        strength_reference["reference_min_psf"] <= strength <= strength_reference["reference_max_psf"]
    ):
        comparison = "inconclusive_strength_basis"
    elif ratio is None or required is None:
        comparison = "inconclusive_missing_inputs"
    else:
        comparison = "meets_supplied_factor_in_model" if ratio >= required else "below_supplied_factor_in_model"
    toe_missing = [
        record for record in missing_inputs.records
        if record["path"].startswith("undrained_clay_toe_model.")
    ]
    return {
        "evidence": evidence, "shear_strength_psf": strength, "vertical_overburden_psf": overburden,
        "driving_moment_ft_lb_per_ft": driving_moment, "required_factor_of_safety": required,
        "missing_inputs": toe_missing,
        "net_pressure_psf": pressure, "clay_embedment_ft": depth, "clay_resistance_lb_per_ft": force,
        "clay_resisting_moment_ft_lb_per_ft": moment, "clay_moment_ratio": ratio, "comparison": comparison,
    }


def review_excavation_support(data: object) -> dict[str, Any]:
    """Evaluate one explicitly supplied passive-reaction and anchor-bond model."""
    data = mapping(data, "input")
    fields = {
        "basis_evidence", "excavation_elevation_ft", "toe_elevation_ft",
        "assumed_resistance_layer_bottom_ft", "anchor_elevation_ft", "anchor_angle_deg",
        "free_length_ft", "bond_length_ft", "anchor_spacing_ft", "hole_diameter_in",
        "bond_stress_psi", "required_bond_factor_of_safety", "driving_load_lb_per_ft",
        "unfactored_passive_load_lb_per_ft", "passive_factor_of_safety",
    }
    load_fields = {"driving_load_lb_per_ft", "unfactored_passive_load_lb_per_ft", "passive_factor_of_safety"}
    bond_criteria_fields = {"bond_stress_psi", "required_bond_factor_of_safety"}
    missing_inputs = MissingInputTracker()
    check_keys(data, fields - load_fields - bond_criteria_fields,
               fields | {"undrained_strength_reference", "undrained_clay_toe_model"},
               "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    excavation = _elevation(data["excavation_elevation_ft"], "excavation_elevation_ft")
    toe = _elevation(data["toe_elevation_ft"], "toe_elevation_ft")
    layer_bottom = _elevation(data["assumed_resistance_layer_bottom_ft"], "assumed_resistance_layer_bottom_ft")
    anchor = _elevation(data["anchor_elevation_ft"], "anchor_elevation_ft")
    if not toe < excavation < anchor:
        raise InputError("elevations must satisfy toe < excavation < anchor")
    if layer_bottom > excavation:
        raise InputError("assumed resistance layer must extend to the excavation elevation")
    angle = number(data["anchor_angle_deg"], "anchor_angle_deg", allow_zero=True)
    if angle >= 90:
        raise InputError("anchor_angle_deg must be less than 90 degrees below horizontal")
    free = number(data["free_length_ft"], "free_length_ft", allow_zero=True)
    bond = number(data["bond_length_ft"], "bond_length_ft")
    spacing = number(data["anchor_spacing_ft"], "anchor_spacing_ft")
    diameter = number(data["hole_diameter_in"], "hole_diameter_in")
    stress = missing_inputs.optional_number(
        data, "bond_stress_psi", path="bond_stress_psi",
        required_for="bond_capacity_and_factor_of_safety",
    )
    required_fs = missing_inputs.optional_number(
        data, "required_bond_factor_of_safety", path="required_bond_factor_of_safety",
        required_for="bond_comparison",
    )
    drive = missing_inputs.optional_number(
        data, "driving_load_lb_per_ft", path="driving_load_lb_per_ft",
        required_for="conditional_anchor_load_and_bond_factor_of_safety",
    )
    passive = missing_inputs.optional_number(
        data, "unfactored_passive_load_lb_per_ft", path="unfactored_passive_load_lb_per_ft",
        required_for="conditional_anchor_load_and_bond_factor_of_safety", allow_zero=True,
    )
    passive_fs = missing_inputs.optional_number(
        data, "passive_factor_of_safety", path="passive_factor_of_safety",
        required_for="conditional_anchor_load_and_bond_factor_of_safety",
    )
    missing_loads = any(value is None for value in (drive, passive, passive_fs))
    missing_bond_criteria = stress is None or required_fs is None
    strength_reference = None
    if "undrained_strength_reference" in data:
        strength = mapping(data["undrained_strength_reference"], "undrained_strength_reference")
        strength_fields = {"adopted_psf", "reference_min_psf", "reference_max_psf", "evidence"}
        check_keys(strength, strength_fields, strength_fields, "undrained_strength_reference")
        adopted = number(strength["adopted_psf"], "adopted_psf")
        minimum = number(strength["reference_min_psf"], "reference_min_psf")
        maximum = number(strength["reference_max_psf"], "reference_max_psf")
        if minimum > maximum:
            raise InputError("reference_min_psf must not exceed reference_max_psf")
        strength_reference = {
            "adopted_psf": adopted, "reference_min_psf": minimum, "reference_max_psf": maximum,
            "evidence": text(strength["evidence"], "undrained_strength_reference.evidence"),
            "comparison": ("below_supplied_range" if adopted < minimum else
                           "above_supplied_range" if adopted > maximum else "within_supplied_range"),
        }
    radians = math.radians(angle)
    limited_passive = passive / passive_fs if passive is not None and passive_fs is not None else None
    reaction = max(0.0, drive - limited_passive) if drive is not None and limited_passive is not None else None
    load = reaction * spacing / math.cos(radians) if reaction is not None else None
    bond_capacity = math.pi * diameter * (bond * 12) * stress if stress is not None else None
    bond_fs = bond_capacity / load if bond_capacity is not None and load is not None and load > 0 else None
    penetration = max(0.0, layer_bottom - toe)
    values = (limited_passive, reaction, load, bond_capacity, penetration,
              anchor - free * math.sin(radians), anchor - (free + bond) * math.sin(radians))
    if not all(math.isfinite(value) for value in values if value is not None) or (
        bond_fs is not None and not math.isfinite(bond_fs)
    ):
        raise InputError("calculated support values must be finite")
    clay_toe = (
        _review_clay_toe(
            data["undrained_clay_toe_model"], excavation, toe, layer_bottom, anchor,
            strength_reference, missing_inputs,
        )
        if "undrained_clay_toe_model" in data else None
    )
    return {
        "status": "partial", "basis_evidence": evidence, "embedment_ft": excavation - toe,
        "missing_inputs": missing_inputs.records,
        "penetration_below_assumed_layer_ft": penetration,
        "layer_assumption": "crosses_assumed_layer_bottom" if penetration else "within_assumed_layer",
        "anchor_bond_start_elevation_ft": values[5], "anchor_bond_end_elevation_ft": values[6],
        "assumed_allowable_passive_lb_per_ft": limited_passive,
        "conditional_horizontal_reaction_lb_per_ft": reaction, "conditional_anchor_load_lb": load,
        "calculated_bond_capacity_lb": bond_capacity, "conditional_bond_factor_of_safety": bond_fs,
        "undrained_strength_reference": strength_reference,
        "undrained_clay_toe_model": clay_toe,
        "bond_comparison": (
            "inconclusive_layer_model" if penetration else
            "inconclusive_strength_basis" if strength_reference is not None
            and strength_reference["comparison"] != "within_supplied_range" else
            "inconclusive_missing_load_inputs" if missing_loads else
            "no_anchor_reaction_in_supplied_model" if load == 0 else
            "inconclusive_missing_inputs" if missing_bond_criteria else
            "meets_supplied_factor" if bond_fs >= required_fs else "below_supplied_factor"
        ),
        "limitations": (
            "The supplied driving and passive loads are not independently derived or verified. "
            "The anchor reaction assumes the supplied passive resistance is mobilized and can be "
            "credited as stated; it does not solve force and moment equilibrium or wall deflection. "
            "The uniformly bonded cylindrical-hole calculation does not verify ground conditions, "
            "grout, tendon, proof tests, creep, bond-zone placement, anchor interference or setbacks. "
            "Any supplied strength range comparison assumes comparable test and design parameters, "
            "does not verify source evidence or derive passive resistance, and a mismatch requires review. "
            "The optional uniform undrained clay toe model is a separate sensitivity calculation using "
            "4su minus supplied overburden; it does not replace the passive load supplied for the anchor "
            "calculation or model other soil layers. It does not establish wall equilibrium. "
            "Penetration below the assumed layer flags a geometric inconsistency, not a seal or "
            "hydraulic assessment. No wall, seepage, groundwater control, adjacent work or overall "
            "excavation safety is established."
        ),
    }
