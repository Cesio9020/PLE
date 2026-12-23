"""Screen a single roof snow drift using caller-supplied coefficients."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


def calculate_roof_snow_drift(data: object) -> dict[str, Any]:
    """Evaluate one face using the supplied drift formula coefficients."""
    data = mapping(data, "input")
    keys = {"obstruction_id", "evidence", "method", "face_type", "fetch_ft",
            "obstruction_height_ft", "ground_snow_psf", "flat_roof_snow_psf", "snow_density_pcf",
            "criteria"}
    optional = {"fetch_ft", "ground_snow_psf", "obstruction_height_ft",
                "flat_roof_snow_psf", "snow_density_pcf"}
    check_keys(data, keys - optional, keys, "input")
    missing_inputs = sorted(name for name in optional if data.get(name) is None)
    ident = text(data["obstruction_id"], "obstruction_id")
    evidence = text(data["evidence"], "evidence")
    method = text(data["method"], "method")
    criteria = mapping(data["criteria"], "criteria")
    criteria_fields = {"evidence", "minimum_fetch_ft", "clear_height_thresholds_ft", "height_coefficient",
                       "fetch_exponent", "ground_snow_offset_psf", "ground_exponent", "height_offset_ft",
                       "face_factors", "full_width_factor", "truncated_width_cap_factor"}
    check_keys(criteria, {"evidence"}, criteria_fields, "criteria")
    criteria_evidence = text(criteria["evidence"], "criteria.evidence")
    face_names = {"windward", "sheltered", "parapet"}
    thresholds = (mapping(criteria["clear_height_thresholds_ft"], "criteria.clear_height_thresholds_ft")
                  if criteria.get("clear_height_thresholds_ft") is not None else {})
    face_factors = (mapping(criteria["face_factors"], "criteria.face_factors")
                    if criteria.get("face_factors") is not None else {})
    check_keys(thresholds, set(), face_names, "criteria.clear_height_thresholds_ft")
    check_keys(face_factors, set(), face_names, "criteria.face_factors")
    threshold_values = {name: (number(thresholds[name], f"criteria.clear_height_thresholds_ft.{name}", allow_zero=True)
                               if thresholds.get(name) is not None else None)
                        for name in face_names}
    factor_values = {name: (number(face_factors[name], f"criteria.face_factors.{name}")
                            if face_factors.get(name) is not None else None) for name in face_names}
    numeric_fields = criteria_fields - {"evidence", "clear_height_thresholds_ft", "face_factors"}
    factors = {name: (number(criteria[name], f"criteria.{name}",
                             allow_zero=name in {"ground_snow_offset_psf", "height_offset_ft",
                                                 "fetch_exponent", "ground_exponent"})
                      if criteria.get(name) is not None else None)
               for name in numeric_fields}
    if any(factors[name] is not None and factors[name] > 5 for name in ("fetch_exponent", "ground_exponent")):
        raise InputError("criteria exponents must not exceed 5")
    if (factors["truncated_width_cap_factor"] is not None and factors["full_width_factor"] is not None
            and factors["truncated_width_cap_factor"] < factors["full_width_factor"]):
        raise InputError("criteria truncated-width cap must not be less than the full-width factor")
    face = text(data["face_type"], "face_type")
    if face not in face_names:
        raise InputError("face_type must be windward, sheltered or parapet")
    missing_inputs.extend(f"criteria.{name}" for name in numeric_fields if factors[name] is None)
    if threshold_values[face] is None:
        missing_inputs.append(f"criteria.clear_height_thresholds_ft.{face}")
    if factor_values[face] is None:
        missing_inputs.append(f"criteria.face_factors.{face}")
    missing_inputs.sort()
    fetch = number(data["fetch_ft"], "fetch_ft", allow_zero=True) if data.get("fetch_ft") is not None else None
    height = (number(data["obstruction_height_ft"], "obstruction_height_ft")
              if data.get("obstruction_height_ft") is not None else None)
    ground = (number(data["ground_snow_psf"], "ground_snow_psf", allow_zero=True)
              if data.get("ground_snow_psf") is not None else None)
    balanced = (number(data["flat_roof_snow_psf"], "flat_roof_snow_psf", allow_zero=True)
                if data.get("flat_roof_snow_psf") is not None else None)
    density = number(data["snow_density_pcf"], "snow_density_pcf") if data.get("snow_density_pcf") is not None else None
    balanced_depth = (number(balanced / density, "balanced depth", allow_zero=True)
                      if balanced is not None and density is not None else None)
    clear_height = height - balanced_depth if height is not None and balanced_depth is not None else None
    minimum_fetch = factors["minimum_fetch_ft"]
    result: dict[str, Any] = {
        "status": "partial", "obstruction_id": ident, "evidence": evidence,
        "method": method, "criteria_evidence": criteria_evidence, "criteria": dict(criteria),
        "face_type": face, "fetch_ft": fetch, "missing_inputs": missing_inputs,
        "effective_fetch_ft": max(fetch, minimum_fetch) if fetch is not None and minimum_fetch is not None else None,
        "obstruction_height_ft": height,
        "ground_snow_psf": ground, "flat_roof_snow_psf": balanced,
        "snow_density_pcf": density, "balanced_depth_ft": balanced_depth,
        "clear_height_ft": clear_height,
        "limitations": (
            "One caller-selected face using a power-law height and triangular drift shape. "
            "The caller must verify that the formula, adopted coefficients, source values, obstruction type, "
            "height, wind direction and fetch are applicable. Does not establish geometry, grid loading, "
            "other faces, roof-edge clipping, load combinations, deck capacity or compliance."
        ),
    }
    if clear_height is None:
        result.update({"calculation": "not_evaluated", "reason": "Clear height inputs were not supplied."})
        return result
    if clear_height <= 0:
        result.update({"calculation": "not_evaluated", "reason": "obstruction does not extend above balanced snow"})
        return result
    threshold = threshold_values[face]
    if threshold is None:
        result.update({"calculation": "not_evaluated", "reason": "Face height threshold was not supplied."})
        return result
    if clear_height <= threshold:
        result.update({"calculation": "not_evaluated",
                       "reason": "clear height does not exceed the supplied face threshold"})
        return result
    formula_fields = ("minimum_fetch_ft", "height_coefficient", "fetch_exponent", "ground_snow_offset_psf",
                      "ground_exponent", "height_offset_ft")
    if fetch is None or ground is None or any(factors[name] is None for name in formula_fields) or factor_values[face] is None:
        result.update({"calculation": "not_evaluated", "reason": "Drift height inputs were not supplied."})
        return result
    assert minimum_fetch is not None and factor_values[face] is not None
    assert all(factors[name] is not None for name in formula_fields)
    ground_plus = number(ground + factors["ground_snow_offset_psf"], "ground snow plus offset", allow_zero=True)
    try:
        raw_height = number(
            factors["height_coefficient"] * max(fetch, minimum_fetch) ** factors["fetch_exponent"]
            * ground_plus ** factors["ground_exponent"], "drift height term", allow_zero=True,
        ) - factors["height_offset_ft"]
    except OverflowError as exc:
        raise InputError("drift height exceeds the supported numeric range") from exc
    drift_height = max(raw_height, 0.0) * factor_values[face]
    drift_height = number(drift_height, "drift height", allow_zero=True)
    assert density is not None and balanced is not None
    full_width = factors["full_width_factor"]
    cap = factors["truncated_width_cap_factor"]
    if drift_height <= clear_height:
        shape = "full_height"
        peak = number(density * drift_height, "drift surcharge", allow_zero=True)
    else:
        shape = "truncated"
        peak = number(density * clear_height, "drift surcharge", allow_zero=True)
    result.update({
        "shape": shape, "drift_height_ft": drift_height, "peak_surcharge_psf": peak,
        "peak_snow_load_psf": number(balanced + peak, "peak snow load", allow_zero=True),
    })
    if full_width is None or (shape == "truncated" and cap is None):
        result.update({"calculation": "not_evaluated", "reason": "Drift width inputs were not supplied.",
                       "drift_width_ft": None})
        return result
    if shape == "full_height":
        width = number(full_width * drift_height, "drift width", allow_zero=True)
    else:
        assert cap is not None
        ratio = drift_height / clear_height
        width = number(min(cap * clear_height, full_width * drift_height * ratio), "drift width", allow_zero=True)
    result.update({
        "calculation": "calculated", "drift_width_ft": width,
    })
    return result
