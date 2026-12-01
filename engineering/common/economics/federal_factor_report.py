"""Prepare an auditable factor report from a caller-supplied federal workbook."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.common.economics.federal_present_value import FederalPresentValueFactors


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite number")
    return result


def calculate_federal_factor_report(data: object, workbook_bytes: bytes) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {
        "workbook_path", "evidence", "start_year", "end_year",
        "energy_selectors", "water_nominal_escalation_rate",
    }
    check_keys(data, keys, keys | {"single_cost_years"}, "input")
    path = text(data["workbook_path"], "workbook_path")
    evidence = text(data["evidence"], "evidence")
    selectors = mapping(data["energy_selectors"], "energy_selectors")
    selector_keys = {"release_year", "case", "region", "division", "sector", "fuel_type"}
    check_keys(selectors, selector_keys, selector_keys, "energy_selectors")
    year = selectors["release_year"]
    if isinstance(year, bool) or not isinstance(year, int) or year < 1:
        raise InputError("energy_selectors.release_year must be a positive integer")
    case = text(selectors["case"], "energy_selectors.case")
    region = text(selectors["region"], "energy_selectors.region")
    division = text(selectors["division"], "energy_selectors.division")
    sector = text(selectors["sector"], "energy_selectors.sector")
    fuel = text(selectors["fuel_type"], "energy_selectors.fuel_type")
    selection = {
        "release_year": year, "case": case, "region": region,
        "division": division, "sector": sector, "fuel_type": fuel,
    }
    event_years = sequence(data.get("single_cost_years", []), "single_cost_years")
    if len(event_years) > 100:
        raise InputError("single_cost_years cannot exceed 100 entries")
    start, end = data["start_year"], data["end_year"]
    if (isinstance(start, bool) or not isinstance(start, int) or start < 1
            or isinstance(end, bool) or not isinstance(end, int) or end < start):
        raise InputError("start_year and end_year must be positive integers in order")
    nominal_rate = _finite(data["water_nominal_escalation_rate"], "water_nominal_escalation_rate")
    validated_event_years = [_finite(value, "single_cost_years entry") for value in event_years]
    factors = FederalPresentValueFactors(workbook_bytes)
    energy = factors.energy_upv_factor(
        release_year=year, case=case, region=region, division=division,
        sector=sector, fuel_type=fuel, start_year=start, end_year=end,
    )
    nonfuel = factors.nonfuel_annual_factor(start, end)
    water_rate = factors.real_escalation_from_nominal(nominal_rate)
    water = factors.nonfuel_annual_factor(start, end, real_escalation_rate=water_rate)
    singles = [{"year": year, "factor": factors.single_cost_factor(year)} for year in validated_event_years]
    return {
        "status": "partial",
        "source": {"workbook_path": path, "evidence": evidence},
        "energy_selectors": selection,
        "start_year": start,
        "end_year": end,
        "discount_rate": factors.discount_rate,
        "implied_inflation_rate": factors.implied_inflation_rate,
        "water_real_escalation_rate": water_rate,
        "energy_factor": energy,
        "water_factor": water,
        "nonfuel_factor": nonfuel,
        "single_cost_factors": singles,
        "limitations": (
            "DOE factors only. Confirm the correct annual supplement, selector row, "
            "cost basis, escalation, and timing against project rules. This does not "
            "calculate consumption, annual costs, equipment selection, or compliance."
        ),
    }
