"""Screen supplied excavation support geometry and anchor arithmetic."""

from __future__ import annotations

import math
from typing import Any

from engineering.civil.geotechnical.excavation_uplift import _elevation
from engineering.common.validation import InputError, check_keys, mapping, number, text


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
    check_keys(data, fields, fields, "input")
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
    stress = number(data["bond_stress_psi"], "bond_stress_psi")
    required_fs = number(data["required_bond_factor_of_safety"], "required_bond_factor_of_safety")
    drive = number(data["driving_load_lb_per_ft"], "driving_load_lb_per_ft")
    passive = number(data["unfactored_passive_load_lb_per_ft"], "unfactored_passive_load_lb_per_ft", allow_zero=True)
    passive_fs = number(data["passive_factor_of_safety"], "passive_factor_of_safety")
    radians = math.radians(angle)
    limited_passive = passive / passive_fs
    reaction = max(0.0, drive - limited_passive)
    load = reaction * spacing / math.cos(radians)
    bond_capacity = math.pi * diameter * (bond * 12) * stress
    bond_fs = bond_capacity / load if load else None
    penetration = max(0.0, layer_bottom - toe)
    values = (limited_passive, reaction, load, bond_capacity, penetration,
              anchor - free * math.sin(radians), anchor - (free + bond) * math.sin(radians))
    if not all(math.isfinite(value) for value in values) or (bond_fs is not None and not math.isfinite(bond_fs)):
        raise InputError("calculated support values must be finite")
    return {
        "status": "partial", "basis_evidence": evidence, "embedment_ft": excavation - toe,
        "penetration_below_assumed_layer_ft": penetration,
        "layer_assumption": "crosses_assumed_layer_bottom" if penetration else "within_assumed_layer",
        "anchor_bond_start_elevation_ft": values[5], "anchor_bond_end_elevation_ft": values[6],
        "assumed_allowable_passive_lb_per_ft": limited_passive,
        "conditional_horizontal_reaction_lb_per_ft": reaction, "conditional_anchor_load_lb": load,
        "calculated_bond_capacity_lb": bond_capacity, "conditional_bond_factor_of_safety": bond_fs,
        "bond_comparison": (
            "inconclusive_layer_model" if penetration else "no_anchor_reaction_in_supplied_model" if load == 0 else
            "meets_supplied_factor" if bond_fs >= required_fs else "below_supplied_factor"
        ),
        "limitations": (
            "The supplied driving and passive loads are not independently derived or verified. "
            "The anchor reaction assumes the supplied passive resistance is mobilized and can be "
            "credited as stated; it does not solve force and moment equilibrium or wall deflection. "
            "The uniformly bonded cylindrical-hole calculation does not verify ground conditions, "
            "grout, tendon, proof tests, creep, bond-zone placement, anchor interference or setbacks. "
            "Penetration below the assumed layer flags a geometric inconsistency, not a seal or "
            "hydraulic assessment. No wall, seepage, groundwater control, adjacent work or overall "
            "excavation safety is established."
        ),
    }
