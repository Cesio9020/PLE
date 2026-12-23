"""Screen one explicitly described, uniformly loaded roof-deck erection condition."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


_TEXT_FIELDS = {
    "panel_id", "geometry_evidence", "bearing_evidence", "load_evidence",
    "capacity_evidence", "properties_evidence", "deflection_evidence",
}
_POSITIVE_FIELDS = {
    "span_ft", "minimum_bearing_in", "uniform_capacity_psf", "capacity_span_ft",
    "deflection_coefficient", "elastic_modulus_psi", "inertia_in4_per_ft",
    "deflection_limit_in",
}
_NONNEGATIVE_FIELDS = {"bearing_in", "total_uniform_load_psf", "deflection_uniform_load_psf"}
_COUNT_FIELDS = {"span_count", "capacity_span_count", "coefficient_span_count"}
_FIELDS = _TEXT_FIELDS | _POSITIVE_FIELDS | _NONNEGATIVE_FIELDS | _COUNT_FIELDS | {"load_pattern"}


def screen_roof_erection(data: object) -> dict[str, Any]:
    """Compare supplied uniform-load, deflection and bearing data for one panel."""
    data = mapping(data, "input")
    check_keys(data, set(), _FIELDS, "input")
    values: dict[str, Any] = {}
    for key in sorted(_FIELDS):
        value = data.get(key)
        if value is None:
            continue
        if key in _TEXT_FIELDS:
            values[key] = text(value, key)
        elif key in _COUNT_FIELDS:
            if type(value) is not int or not 1 <= value <= 100:
                raise InputError(f"{key} must be an integer from 1 to 100")
            values[key] = value
        elif key == "load_pattern":
            pattern = text(value, key)
            if pattern != "equal_uniform_all_spans":
                raise InputError("load_pattern must be equal_uniform_all_spans")
            values[key] = pattern
        else:
            values[key] = number(value, key, allow_zero=key in _NONNEGATIVE_FIELDS)
    if "span_ft" in values and values["span_ft"] > 1000:
        raise InputError("span_ft exceeds the supported numeric range")

    common = {"panel_id", "span_count", "span_ft", "geometry_evidence"}
    checks: dict[str, dict[str, Any]] = {}

    def prerequisites(name: str, fields: set[str]) -> dict[str, Any]:
        missing = sorted(fields - values.keys())
        check: dict[str, Any] = {"status": "not_evaluated", "missing_inputs": missing, "issues": []}
        checks[name] = check
        return check

    bearing = prerequisites("bearing", common | {"bearing_in", "minimum_bearing_in", "bearing_evidence"})
    if not bearing["missing_inputs"]:
        bearing.update(
            demand_in=values["minimum_bearing_in"], provided_in=values["bearing_in"],
            status="passes_screen" if values["bearing_in"] >= values["minimum_bearing_in"] else "fails_screen",
        )

    strength = prerequisites("uniform_strength", common | {
        "load_pattern", "total_uniform_load_psf", "load_evidence", "uniform_capacity_psf",
        "capacity_span_count", "capacity_span_ft", "capacity_evidence",
    })
    if {"capacity_span_count", "span_count"} <= values.keys() and (
        values["capacity_span_count"] != values["span_count"]
    ):
        strength["issues"].append("Capacity span count does not match the panel.")
    if {"capacity_span_ft", "span_ft"} <= values.keys() and values["capacity_span_ft"] != values["span_ft"]:
        strength["issues"].append("Capacity span length does not match the panel.")
    if not strength["missing_inputs"] and not strength["issues"]:
        strength.update(
            demand_psf=values["total_uniform_load_psf"], capacity_psf=values["uniform_capacity_psf"],
            status="passes_screen" if values["total_uniform_load_psf"] <= values["uniform_capacity_psf"]
            else "fails_screen",
        )

    deflection = prerequisites("uniform_deflection", common | {
        "load_pattern", "deflection_uniform_load_psf", "load_evidence", "deflection_coefficient",
        "coefficient_span_count", "elastic_modulus_psi", "inertia_in4_per_ft",
        "deflection_limit_in", "deflection_evidence", "properties_evidence",
    })
    if {"coefficient_span_count", "span_count"} <= values.keys() and (
        values["coefficient_span_count"] != values["span_count"]
    ):
        deflection["issues"].append("Deflection coefficient span count does not match the panel.")
    calculation_fields = {
        "span_ft", "span_count", "coefficient_span_count", "load_pattern",
        "deflection_uniform_load_psf", "deflection_coefficient", "elastic_modulus_psi", "inertia_in4_per_ft",
    }
    if calculation_fields <= values.keys() and not deflection["issues"]:
        try:
            numerator = (
                values["deflection_coefficient"] * (values["deflection_uniform_load_psf"] / 12)
                * (values["span_ft"] * 12) ** 4
            )
            denominator = values["elastic_modulus_psi"] * values["inertia_in4_per_ft"]
            if (not math.isfinite(numerator) or not math.isfinite(denominator) or denominator == 0
                    or (values["deflection_uniform_load_psf"] > 0 and numerator == 0)):
                raise InputError("deflection calculation exceeds the supported numeric range")
            displacement = numerator / denominator
        except (OverflowError, ZeroDivisionError) as exc:
            raise InputError("deflection calculation exceeds the supported numeric range") from exc
        if not math.isfinite(displacement) or (numerator > 0 and displacement == 0):
            raise InputError("deflection calculation exceeds the supported numeric range")
        deflection["conditional_deflection_in"] = displacement
        if not deflection["missing_inputs"]:
            deflection.update(
                demand_in=displacement, limit_in=values["deflection_limit_in"],
                status="passes_screen" if displacement <= values["deflection_limit_in"] else "fails_screen",
            )
    return {
        "status": "partial", "inputs": values,
        "missing_inputs": sorted(_FIELDS - values.keys()), "checks": checks,
        "limitations": (
            "One supplied panel and one equal-uniform-load condition only. Source references, "
            "span geometry, bearing, capacity, coefficients and load applicability are not verified. "
            "No concentrated or partial-span loads, load combinations, joist stability, "
            "construction sequencing, opening covers, fastening, shared support load transfer or "
            "complete panel layout are checked. Passing comparisons do not establish erection safety "
            "or design approval."
        ),
    }
