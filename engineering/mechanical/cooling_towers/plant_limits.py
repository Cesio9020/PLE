"""Compare supplied cooling-plant water and demand results with explicit limits."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def check_cooling_plant_limits(data: object, annual_report: object, design_day_report: object) -> dict[str, Any]:
    """Compare annual and 24-hour scenario results without approving a design."""
    data = mapping(data, "input")
    keys = {"annual_report_path", "design_day_report_path", "expected_annual_hours", "evidence", "limits"}
    check_keys(data, keys, keys, "input")
    annual_path = text(data["annual_report_path"], "annual_report_path")
    day_path = text(data["design_day_report_path"], "design_day_report_path")
    evidence = text(data["evidence"], "evidence")
    expected_hours = number(data["expected_annual_hours"], "expected_annual_hours")
    if expected_hours <= 24:
        raise InputError("expected_annual_hours must exceed 24")
    limits = mapping(data["limits"], "limits")
    limit_keys = {
        "annual_makeup_gal", "peak_day_makeup_gal", "daily_blowdown_gal",
        "peak_coincident_kw", "evidence",
    }
    check_keys(limits, {"evidence"}, limit_keys, "limits")
    limit_evidence = text(limits["evidence"], "limits.evidence")
    maximums = {
        key: number(limits[key], f"limits.{key}") if limits.get(key) is not None else None
        for key in sorted(limit_keys - {"evidence"})
    }
    missing_inputs = [f"limits.{key}" for key, limit in maximums.items() if limit is None]
    annual = mapping(annual_report, "annual_report")
    day = mapping(design_day_report, "design_day_report")
    annual_hours = number(annual.get("hours"), "annual_report.hours")
    day_hours = number(day.get("hours"), "design_day_report.hours")
    if not math.isclose(annual_hours, expected_hours, rel_tol=0, abs_tol=1e-6):
        raise InputError("annual report hours do not match expected_annual_hours")
    if not math.isclose(day_hours, 24, rel_tol=0, abs_tol=1e-6):
        raise InputError("design-day report must cover exactly 24 hours")
    scenarios = sequence(day.get("scenarios"), "design_day_report.scenarios")
    if len(scenarios) != 1:
        raise InputError("design-day report must contain one continuous operating scenario")
    day_scenario = mapping(scenarios[0], "design_day_report.scenarios[0]")
    if not math.isclose(number(day_scenario.get("hours"), "design-day scenario hours"), 24, rel_tol=0, abs_tol=1e-6):
        raise InputError("design-day scenario must cover 24 hours")
    cells_on = day_scenario.get("cells_on")
    if isinstance(cells_on, bool) or not isinstance(cells_on, int) or cells_on < 1:
        raise InputError("design-day scenario must be operating")
    day_id = text(day_scenario.get("id"), "design-day scenario id")
    day_evidence = text(day_scenario.get("evidence"), "design-day scenario evidence")
    annual_water = mapping(annual.get("water_balance"), "annual_report.water_balance")
    day_water = mapping(day.get("water_balance"), "design_day_report.water_balance")
    method = text(annual_water.get("method"), "annual_report.water_balance.method")
    if method not in {"LOSS-FACTOR", "SATURATED-EXIT"}:
        raise InputError("annual water method must be LOSS-FACTOR or SATURATED-EXIT")
    if day_water.get("method") != method:
        raise InputError("annual and design-day water methods must match")
    for key in ("cycles_of_concentration", "drift_percent_of_design_flow"):
        annual_value = number(annual_water.get(key), f"annual water {key}", allow_zero=True)
        day_value = number(day_water.get(key), f"design-day water {key}", allow_zero=True)
        if annual_value != day_value:
            raise InputError(f"annual and design-day water {key} must match")
        if (key == "cycles_of_concentration" and annual_value <= 1) or (
            key == "drift_percent_of_design_flow" and annual_value > 100
        ):
            raise InputError(f"annual and design-day water {key} is invalid")
    if method == "SATURATED-EXIT":
        for key in ("barometric_pressure_pa", "design_air_cfm_per_cell"):
            annual_value = number(annual_water.get(key), f"annual water {key}")
            day_value = number(day_water.get(key), f"design-day water {key}")
            if annual_value != day_value:
                raise InputError(f"annual and design-day water {key} must match")
    annual_source = mapping(annual.get("source"), "annual_report.source")
    day_source = mapping(day.get("source"), "design_day_report.source")
    for key in ("coefficient_path", "object_name"):
        if text(annual_source.get(key), f"annual_report.source.{key}") != text(
            day_source.get(key), f"design_day_report.source.{key}"
        ):
            raise InputError(f"annual and design-day tower {key} must match")
    for key in ("chiller_idf_path", "chiller_object_name"):
        if key in annual_source or key in day_source:
            if text(annual_source.get(key), f"annual_report.source.{key}") != text(
                day_source.get(key), f"design_day_report.source.{key}"
            ):
                raise InputError(f"annual and design-day {key} must match")

    measured = {
        "annual_makeup_gal": number(annual_water.get("annual_makeup_gal"), "annual makeup", allow_zero=True),
        "peak_day_makeup_gal": number(day_water.get("annual_makeup_gal"), "peak-day makeup", allow_zero=True),
        "daily_blowdown_gal": number(day_water.get("annual_blowdown_gal"), "peak-day blowdown", allow_zero=True),
        "peak_coincident_kw": number(annual.get("peak_coincident_kw"), "annual peak demand", allow_zero=True),
    }
    scenario_water = mapping(day_scenario.get("water_balance"), "design-day scenario water_balance")
    for total_key, rate_key in (("peak_day_makeup_gal", "makeup_gpm"), ("daily_blowdown_gal", "blowdown_gpm")):
        rate = number(scenario_water.get(rate_key), f"design-day scenario {rate_key}", allow_zero=True)
        if not math.isclose(measured[total_key], rate * 1440, rel_tol=1e-12, abs_tol=1e-7):
            raise InputError(f"design-day {total_key} does not match its 24-hour scenario rate")
    checks = []
    units = {
        "annual_makeup_gal": "gal/year", "peak_day_makeup_gal": "gal/day",
        "daily_blowdown_gal": "gal/day", "peak_coincident_kw": "kW",
    }
    for key, quantity in measured.items():
        limit = maximums[key]
        margin = (limit - quantity) / limit if limit is not None else None
        if margin is not None and not math.isfinite(margin):
            raise InputError(f"{key} relative margin is not finite")
        checks.append({
            "id": key, "value": quantity, "limit": limit,
            "unit": units[key],
            "status": "not_evaluated" if limit is None else "pass" if quantity <= limit else "fail",
            "relative_margin": margin,
        })
    warning_keys = ["unattainable_target_scenarios"]
    if method == "SATURATED-EXIT":
        warning_keys += [
            "humidity_fallback_scenarios", "evaporation_clamped_scenarios",
            "below_freezing_saturation_scenarios",
        ]
    warnings = {
        label: {
            key: [text(entry, f"{label}.{key} entry") for entry in sequence(water.get(key), f"{label}.{key}")]
            for key in warning_keys
        }
        for label, water in (("annual", annual_water), ("design_day", day_water))
    }
    return {
        "status": "partial", "evidence": evidence, "limits_evidence": limit_evidence,
        "missing_inputs": missing_inputs,
        "annual_report_path": annual_path, "design_day_report_path": day_path,
        "design_day_scenario_id": day_id, "design_day_scenario_evidence": day_evidence,
        "water_method": method, "checks": checks, "water_warnings": warnings,
        "limitations": (
            "Only supplied annual makeup, 24-hour makeup and blowdown, and annual peak "
            "coincident demand are compared. Verify the annual bins, design-day weather, "
            "load, controls, equipment and source limits. The reports do not establish "
            "that the two simulations use the same complete design. No cooling capacity, "
            "redundancy, water chemistry, equipment flow, structural, roof, noise or "
            "other compliance checks are performed; this is not design approval."
        ),
    }
