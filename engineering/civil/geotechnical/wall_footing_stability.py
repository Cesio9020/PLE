"""Screen supplied wall-footing stability load cases."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


def review_wall_footing_stability(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "width_ft", "sliding", "uplift", "eccentricity"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    width = number(data["width_ft"], "width_ft")

    slide = mapping(data["sliding"], "sliding")
    slide_fields = {"normal_force_kip", "horizontal_force_kip", "friction_angle_deg",
                    "available_passive_force_kip", "passive_fraction", "minimum_fs",
                    "evidence"}
    check_keys(slide, slide_fields, slide_fields, "sliding")
    normal = number(slide["normal_force_kip"], "sliding.normal_force_kip", allow_zero=True)
    horizontal = number(slide["horizontal_force_kip"], "sliding.horizontal_force_kip", allow_zero=True)
    angle = number(slide["friction_angle_deg"], "sliding.friction_angle_deg", allow_zero=True)
    passive = number(slide["available_passive_force_kip"], "sliding.available_passive_force_kip", allow_zero=True)
    fraction = number(slide["passive_fraction"], "sliding.passive_fraction", allow_zero=True)
    slide_min = number(slide["minimum_fs"], "sliding.minimum_fs")
    slide_evidence = text(slide["evidence"], "sliding.evidence")
    if angle >= 90 or fraction > 1:
        raise InputError("sliding friction angle must be below 90 degrees and passive fraction at most 1")
    friction = normal * math.tan(math.radians(angle))
    passive_credit = passive * fraction
    resistance = friction + passive_credit
    slide_fs = resistance / horizontal if horizontal else None

    uplift = mapping(data["uplift"], "uplift")
    uplift_fields = {"dead_load_kip", "footing_weight_kip", "soil_weight_kip",
                     "resistance_factor", "upward_force_kip", "minimum_fs", "evidence"}
    check_keys(uplift, uplift_fields, uplift_fields, "uplift")
    dead = number(uplift["dead_load_kip"], "uplift.dead_load_kip", allow_zero=True)
    footing = number(uplift["footing_weight_kip"], "uplift.footing_weight_kip", allow_zero=True)
    soil = number(uplift["soil_weight_kip"], "uplift.soil_weight_kip", allow_zero=True)
    factor = number(uplift["resistance_factor"], "uplift.resistance_factor")
    upward = number(uplift["upward_force_kip"], "uplift.upward_force_kip", allow_zero=True)
    uplift_min = number(uplift["minimum_fs"], "uplift.minimum_fs")
    uplift_evidence = text(uplift["evidence"], "uplift.evidence")
    uplift_resistance = factor * (dead + footing + soil)
    uplift_fs = uplift_resistance / upward if upward else None

    eccentric = mapping(data["eccentricity"], "eccentricity")
    eccentric_fields = {"vertical_force_kip", "net_moment_kip_ft", "maximum_width_fraction",
                        "evidence"}
    check_keys(eccentric, eccentric_fields, eccentric_fields, "eccentricity")
    vertical = number(eccentric["vertical_force_kip"], "eccentricity.vertical_force_kip")
    moment = number(eccentric["net_moment_kip_ft"], "eccentricity.net_moment_kip_ft", allow_zero=True)
    maximum_fraction = number(eccentric["maximum_width_fraction"], "eccentricity.maximum_width_fraction")
    eccentric_evidence = text(eccentric["evidence"], "eccentricity.evidence")
    if maximum_fraction > 0.5:
        raise InputError("eccentricity.maximum_width_fraction must not exceed 0.5")
    eccentricity = moment / vertical
    maximum_eccentricity = width * maximum_fraction
    values = (friction, passive_credit, resistance, uplift_resistance, eccentricity,
              maximum_eccentricity, slide_fs, uplift_fs)
    if any(value is not None and not math.isfinite(value) for value in values):
        raise InputError("wall-footing stability results must be finite")

    return {
        "status": "partial",
        "basis_evidence": evidence,
        "width_ft": width,
        "sliding": {
            "evidence": slide_evidence, "friction_resistance_kip": friction,
            "passive_credit_kip": passive_credit, "resistance_kip": resistance,
            "horizontal_force_kip": horizontal, "factor_of_safety": slide_fs,
            "minimum_fs": slide_min,
            "comparison": ("no_supplied_demand" if slide_fs is None else
                           "meets_supplied_minimum" if slide_fs >= slide_min else "below_supplied_minimum"),
        },
        "uplift": {
            "evidence": uplift_evidence, "resistance_kip": uplift_resistance,
            "upward_force_kip": upward, "factor_of_safety": uplift_fs,
            "minimum_fs": uplift_min,
            "comparison": ("no_supplied_demand" if uplift_fs is None else
                           "meets_supplied_minimum" if uplift_fs >= uplift_min else "below_supplied_minimum"),
        },
        "eccentricity": {
            "evidence": eccentric_evidence, "eccentricity_ft": eccentricity,
            "maximum_eccentricity_ft": maximum_eccentricity,
            "comparison": ("meets_supplied_limit" if eccentricity <= maximum_eccentricity
                           else "exceeds_supplied_limit"),
        },
        "limitations": "Uses separately supplied load cases, weights, soil resistance and criteria; "
        "does not derive combinations, normal force, passive resistance or net moment, verify sources, "
        "check bearing, settlement, reinforcement or shear, or establish foundation safety.",
    }
