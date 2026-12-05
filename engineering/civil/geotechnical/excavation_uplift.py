"""Screen a uniform excavation plug against a supplied confined-water head."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _elevation(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite elevation in feet")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite elevation in feet") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite elevation in feet")
    return result


def review_excavation_uplift(data: object) -> dict[str, Any]:
    """Compare factored uniform plug weight with hydrostatic uplift, not site safety."""
    data = mapping(data, "input")
    fields = {
        "basis_evidence", "excavation_elevation_ft", "aquifer_top_elevation_ft",
        "plug_unit_weight_pcf", "water_unit_weight_pcf", "resistance_factor",
        "required_factor_of_safety", "scenarios",
    }
    check_keys(data, fields, fields, "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    excavation = _elevation(data["excavation_elevation_ft"], "excavation_elevation_ft")
    aquifer = _elevation(data["aquifer_top_elevation_ft"], "aquifer_top_elevation_ft")
    thickness = excavation - aquifer
    if not math.isfinite(thickness) or thickness <= 0:
        raise InputError("excavation elevation must be above the aquifer top")
    soil_weight = number(data["plug_unit_weight_pcf"], "plug_unit_weight_pcf")
    water_weight = number(data["water_unit_weight_pcf"], "water_unit_weight_pcf")
    resistance_factor = number(data["resistance_factor"], "resistance_factor")
    if resistance_factor > 1:
        raise InputError("resistance_factor must not exceed 1")
    required_fs = number(data["required_factor_of_safety"], "required_factor_of_safety")
    plug_weight = thickness * soil_weight
    resistance = plug_weight * resistance_factor
    denominator = water_weight * required_fs
    if not all(math.isfinite(value) and value > 0 for value in (plug_weight, resistance, denominator)):
        raise InputError("plug weight, resistance and head denominator must be finite and positive")
    limiting_head = aquifer + resistance / denominator
    if not math.isfinite(limiting_head):
        raise InputError("limiting head must be finite")
    scenarios = sequence(data["scenarios"], "scenarios")
    if not 1 <= len(scenarios) <= 100:
        raise InputError("scenarios must contain 1 to 100 entries")
    results = []
    ids = set()
    for index, raw in enumerate(scenarios):
        label = f"scenarios[{index}]"
        item = mapping(raw, label)
        check_keys(item, {"id", "head_elevation_ft", "evidence"}, {"id", "head_elevation_ft", "evidence"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in ids:
            raise InputError(f"{label}.id must be unique")
        ids.add(ident.casefold())
        source = text(item["evidence"], f"{label}.evidence")
        head = item["head_elevation_ft"]
        if head is None:
            results.append({"id": ident, "head_elevation_ft": None, "evidence": source,
                            "uplift_psf": None, "factor_of_safety": None, "comparison": "inconclusive"})
            continue
        head = _elevation(head, f"{label}.head_elevation_ft")
        uplift = max(0.0, head - aquifer) * water_weight
        if not math.isfinite(uplift) or (head > aquifer and uplift == 0):
            raise InputError(f"{label}: uplift pressure must be representable")
        fs = resistance / uplift if uplift > 0 else None
        if fs is not None and not math.isfinite(fs):
            raise InputError(f"{label}: factor of safety must be finite")
        comparison = ("no_upward_pressure_in_model" if uplift == 0 else
                      "meets_supplied_factor" if head <= limiting_head else "below_supplied_factor")
        results.append({"id": ident, "head_elevation_ft": head, "evidence": source,
                        "uplift_psf": uplift, "factor_of_safety": fs, "comparison": comparison})
    return {
        "status": "partial", "basis_evidence": evidence, "plug_thickness_ft": thickness,
        "plug_weight_psf": plug_weight, "factored_resistance_psf": resistance,
        "required_factor_of_safety": required_fs,
        "limiting_head_elevation_ft": limiting_head, "scenarios": results,
        "limitations": (
            "Uniform soil plug and hydrostatic pressure at the aquifer top only, using caller-supplied "
            "elevations and factors on one vertical datum. Assumes excavation water has been removed; "
            "does not verify soil properties, saturation, head, groundwater control, time-dependent "
            "pumping, seepage, hydraulic gradients, piping, lateral earth loads, wall, anchors, "
            "adjacent structures or construction monitoring. A head limit is not an operating "
            "trigger or permission to excavate. Source citations and engineering applicability "
            "require independent review."
        ),
    }
