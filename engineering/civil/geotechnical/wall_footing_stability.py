"""Screen supplied wall-footing stability load cases."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from engineering.common.partial import MissingInputTracker
from engineering.common.validation import InputError, check_keys, mapping, text


def review_wall_footing_stability(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "width_ft", "sliding", "uplift", "eccentricity"}
    check_keys(data, {"basis_evidence"}, keys, "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    missing_inputs = MissingInputTracker()

    def value(
        item: Mapping[str, object], field: str, prefix: str, required_for: str, *, allow_zero: bool = False,
    ) -> float | None:
        label = f"{prefix}.{field}" if prefix else field
        return missing_inputs.optional_number(
            item, field, path=label, required_for=required_for, allow_zero=allow_zero,
        )

    width = value(data, "width_ft", "", "eccentricity_limit_and_comparison")
    slide_result: dict[str, Any] = {"comparison": "not_evaluated", "reason": "Sliding case was not supplied."}
    if data.get("sliding") is None:
        missing_inputs.is_missing(data, "sliding", path="sliding", required_for="sliding_case")
    else:
        slide = mapping(data["sliding"], "sliding")
        slide_fields = {"normal_force_kip", "horizontal_force_kip", "friction_angle_deg",
                        "available_passive_force_kip", "passive_fraction", "minimum_fs", "evidence"}
        check_keys(slide, {"evidence"}, slide_fields, "sliding")
        normal = value(slide, "normal_force_kip", "sliding", "sliding_friction_resistance", allow_zero=True)
        horizontal = value(
            slide, "horizontal_force_kip", "sliding", "sliding_factor_of_safety_and_comparison",
            allow_zero=True,
        )
        angle = value(slide, "friction_angle_deg", "sliding", "sliding_friction_resistance", allow_zero=True)
        passive = value(
            slide, "available_passive_force_kip", "sliding", "sliding_passive_credit_and_resistance",
            allow_zero=True,
        )
        fraction = value(
            slide, "passive_fraction", "sliding", "sliding_passive_credit_and_resistance", allow_zero=True,
        )
        slide_min = value(slide, "minimum_fs", "sliding", "sliding_comparison")
        if (angle is not None and angle >= 90) or (fraction is not None and fraction > 1):
            raise InputError("sliding friction angle must be below 90 degrees and passive fraction at most 1")
        friction = normal * math.tan(math.radians(angle)) if normal is not None and angle is not None else None
        passive_credit = passive * fraction if passive is not None and fraction is not None else None
        known_resistance_components = [
            component for component in (friction, passive_credit) if component is not None
        ]
        known_resistance = (
            sum(known_resistance_components) if known_resistance_components else None
        )
        resistance = friction + passive_credit if friction is not None and passive_credit is not None else None
        slide_fs = resistance / horizontal if resistance is not None and horizontal else None
        comparison = (
            "no_supplied_demand" if horizontal == 0 else
            "not_evaluated" if slide_fs is None or slide_min is None else
            "meets_supplied_minimum" if slide_fs >= slide_min else "below_supplied_minimum"
        )
        slide_result = {
            "evidence": text(slide["evidence"], "sliding.evidence"), "friction_resistance_kip": friction,
            "passive_credit_kip": passive_credit, "known_resistance_subtotal_kip": known_resistance,
            "resistance_kip": resistance,
            "horizontal_force_kip": horizontal, "factor_of_safety": slide_fs,
            "minimum_fs": slide_min, "comparison": comparison,
        }
        if any(v is not None and not math.isfinite(v) for v in (
            friction, passive_credit, known_resistance, resistance, slide_fs,
        )):
            raise InputError("wall-footing stability results must be finite")

    uplift_result: dict[str, Any] = {"comparison": "not_evaluated", "reason": "Uplift case was not supplied."}
    if data.get("uplift") is None:
        missing_inputs.is_missing(data, "uplift", path="uplift", required_for="uplift_case")
    else:
        uplift = mapping(data["uplift"], "uplift")
        uplift_fields = {"dead_load_kip", "footing_weight_kip", "soil_weight_kip",
                         "resistance_factor", "upward_force_kip", "minimum_fs", "evidence"}
        check_keys(uplift, {"evidence"}, uplift_fields, "uplift")
        dead = value(uplift, "dead_load_kip", "uplift", "uplift_resistance", allow_zero=True)
        footing = value(uplift, "footing_weight_kip", "uplift", "uplift_resistance", allow_zero=True)
        soil = value(uplift, "soil_weight_kip", "uplift", "uplift_resistance", allow_zero=True)
        factor = value(uplift, "resistance_factor", "uplift", "uplift_resistance")
        upward = value(uplift, "upward_force_kip", "uplift", "uplift_factor_of_safety", allow_zero=True)
        uplift_min = value(uplift, "minimum_fs", "uplift", "uplift_comparison")
        known_loads = [load for load in (dead, footing, soil) if load is not None]
        known_load_subtotal = sum(known_loads) if known_loads else None
        known_resistance = (
            factor * known_load_subtotal
            if factor is not None and known_load_subtotal is not None else None
        )
        uplift_resistance = (factor * (dead + footing + soil)
                             if factor is not None and dead is not None and footing is not None and soil is not None
                             else None)
        uplift_fs = uplift_resistance / upward if uplift_resistance is not None and upward else None
        comparison = (
            "no_supplied_demand" if upward == 0 else
            "not_evaluated" if uplift_fs is None or uplift_min is None else
            "meets_supplied_minimum" if uplift_fs >= uplift_min else "below_supplied_minimum"
        )
        uplift_result = {
            "evidence": text(uplift["evidence"], "uplift.evidence"),
            "known_resistance_subtotal_kip": known_resistance, "resistance_kip": uplift_resistance,
            "upward_force_kip": upward, "factor_of_safety": uplift_fs,
            "minimum_fs": uplift_min, "comparison": comparison,
        }
        if any(v is not None and not math.isfinite(v) for v in (
            known_resistance, uplift_resistance, uplift_fs,
        )):
            raise InputError("wall-footing stability results must be finite")

    eccentric_result: dict[str, Any] = {"comparison": "not_evaluated",
                                        "reason": "Eccentricity case was not supplied."}
    if data.get("eccentricity") is None:
        missing_inputs.is_missing(data, "eccentricity", path="eccentricity", required_for="eccentricity_case")
    else:
        eccentric = mapping(data["eccentricity"], "eccentricity")
        eccentric_fields = {"vertical_force_kip", "net_moment_kip_ft", "maximum_width_fraction", "evidence"}
        check_keys(eccentric, {"evidence"}, eccentric_fields, "eccentricity")
        vertical = value(eccentric, "vertical_force_kip", "eccentricity", "eccentricity_calculation")
        moment = value(
            eccentric, "net_moment_kip_ft", "eccentricity", "eccentricity_calculation", allow_zero=True,
        )
        maximum_fraction = value(
            eccentric, "maximum_width_fraction", "eccentricity", "eccentricity_limit_and_comparison",
        )
        if maximum_fraction is not None and maximum_fraction > 0.5:
            raise InputError("eccentricity.maximum_width_fraction must not exceed 0.5")
        eccentricity = moment / vertical if moment is not None and vertical is not None else None
        maximum_eccentricity = width * maximum_fraction if width is not None and maximum_fraction is not None else None
        comparison = (
            "not_evaluated" if eccentricity is None or maximum_eccentricity is None else
            "meets_supplied_limit" if eccentricity <= maximum_eccentricity else "exceeds_supplied_limit"
        )
        eccentric_result = {
            "evidence": text(eccentric["evidence"], "eccentricity.evidence"), "eccentricity_ft": eccentricity,
            "maximum_eccentricity_ft": maximum_eccentricity, "comparison": comparison,
        }
        if any(v is not None and not math.isfinite(v) for v in (eccentricity, maximum_eccentricity)):
            raise InputError("wall-footing stability results must be finite")

    return {
        "status": "partial", "basis_evidence": evidence, "width_ft": width,
        "missing_inputs": missing_inputs.records,
        "sliding": slide_result, "uplift": uplift_result, "eccentricity": eccentric_result,
        "limitations": "Uses separately supplied load cases, weights, soil resistance and criteria; "
        "does not derive combinations, normal force, passive resistance or net moment, verify sources, "
        "check bearing, settlement, reinforcement or shear, or establish foundation safety.",
    }
