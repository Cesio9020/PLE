"""Screen a single roof snow drift under an explicitly selected project method."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


def calculate_roof_snow_drift(data: object) -> dict[str, Any]:
    """Evaluate one face using the DC-2 EOR-DC-RD-01 Rev 2 method."""
    data = mapping(data, "input")
    keys = {"obstruction_id", "evidence", "method", "face_type", "fetch_ft",
            "obstruction_height_ft", "ground_snow_psf", "flat_roof_snow_psf", "snow_density_pcf"}
    check_keys(data, keys, keys, "input")
    ident = text(data["obstruction_id"], "obstruction_id")
    evidence = text(data["evidence"], "evidence")
    method = text(data["method"], "method")
    if method != "EOR-DC-RD-01 Rev 2 sections 5.3-5.5":
        raise InputError("method must explicitly select EOR-DC-RD-01 Rev 2 sections 5.3-5.5")
    face = text(data["face_type"], "face_type")
    if face not in {"windward", "sheltered", "parapet"}:
        raise InputError("face_type must be windward, sheltered or parapet")
    fetch = number(data["fetch_ft"], "fetch_ft", allow_zero=True)
    height = number(data["obstruction_height_ft"], "obstruction_height_ft")
    ground = number(data["ground_snow_psf"], "ground_snow_psf", allow_zero=True)
    balanced = number(data["flat_roof_snow_psf"], "flat_roof_snow_psf", allow_zero=True)
    density = number(data["snow_density_pcf"], "snow_density_pcf")
    balanced_depth = number(balanced / density, "balanced depth", allow_zero=True)
    clear_height = height - balanced_depth
    result: dict[str, Any] = {
        "status": "partial", "obstruction_id": ident, "evidence": evidence,
        "method": method, "face_type": face, "fetch_ft": fetch,
        "effective_fetch_ft": max(fetch, 20.0), "obstruction_height_ft": height,
        "ground_snow_psf": ground, "flat_roof_snow_psf": balanced,
        "snow_density_pcf": density, "balanced_depth_ft": balanced_depth,
        "clear_height_ft": clear_height,
        "limitations": (
            "One caller-selected face only, using the stated project-specific method. "
            "The caller must verify the adopted criteria, source values, obstruction type, "
            "height, wind direction and fetch. Does not establish geometry, grid loading, "
            "other faces, roof-edge clipping, load combinations, deck capacity or compliance."
        ),
    }
    if clear_height <= 0:
        result.update({"calculation": "not_evaluated", "reason": "obstruction does not extend above balanced snow"})
        return result
    if face != "parapet" and clear_height <= 2:
        result.update({"calculation": "not_evaluated",
                       "reason": "non-parapet clear height does not exceed the project drift threshold"})
        return result
    ground_plus = number(ground + 10, "ground snow plus 10")
    raw_height = number(
        0.43 * max(fetch, 20.0) ** (1 / 3) * ground_plus ** (1 / 4),
        "drift height term",
    ) - 1.5
    drift_height = max(raw_height, 0.0) * (1.0 if face == "sheltered" else 0.75)
    drift_height = number(drift_height, "drift height", allow_zero=True)
    if drift_height <= clear_height:
        width = number(4 * drift_height, "drift width", allow_zero=True)
        peak = number(density * drift_height, "drift surcharge", allow_zero=True)
        shape = "full_height"
    else:
        ratio = drift_height / clear_height
        width = number(8 * clear_height if ratio >= 2 ** 0.5 else 4 * drift_height * ratio,
                       "drift width", allow_zero=True)
        peak = number(density * clear_height, "drift surcharge", allow_zero=True)
        shape = "truncated"
    result.update({
        "calculation": "calculated", "shape": shape, "drift_height_ft": drift_height,
        "drift_width_ft": width, "peak_surcharge_psf": peak,
        "peak_snow_load_psf": number(balanced + peak, "peak snow load", allow_zero=True),
    })
    return result
