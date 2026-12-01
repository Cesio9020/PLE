"""Price annual cooling scenarios with supplied tariffs and federal factors."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.common.economics.federal_factor_report import calculate_federal_factor_report


def _amount(value: object, label: str) -> Decimal:
    number(value, label, allow_zero=True)
    return Decimal(str(value))


def calculate_federal_cooling_lcc(
    data: object, workbook_bytes: bytes, annual_reports: Mapping[str, object],
) -> dict[str, Any]:
    """Apply annual tariffs, supplied cash events and workbook-derived factors."""
    data = mapping(data, "input")
    keys = {"evidence", "annual_hours", "factor_request", "tariff", "basic_alternative_id", "alternatives"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["evidence"], "evidence")
    annual_hours = number(data["annual_hours"], "annual_hours")
    factor_request = mapping(data["factor_request"], "factor_request")
    factor_keys = {
        "workbook_path", "evidence", "start_year", "end_year",
        "energy_selectors", "water_nominal_escalation_rate",
    }
    check_keys(factor_request, factor_keys, factor_keys, "factor_request")
    start, end = factor_request["start_year"], factor_request["end_year"]
    if (isinstance(start, bool) or not isinstance(start, int) or start < 1
            or isinstance(end, bool) or not isinstance(end, int) or end < start):
        raise InputError("factor_request years must be positive integers in order")
    tariff = mapping(data["tariff"], "tariff")
    tariff_keys = {
        "evidence", "electricity_usd_per_kwh", "demand_usd_per_kw_month", "billing_months",
        "makeup_usd_per_1000_gal", "blowdown_usd_per_1000_gal", "treatment_usd_per_1000_gal",
    }
    check_keys(tariff, tariff_keys, tariff_keys, "tariff")
    tariff_evidence = text(tariff["evidence"], "tariff.evidence")
    months = tariff["billing_months"]
    if isinstance(months, bool) or not isinstance(months, int) or not 0 <= months <= 12:
        raise InputError("tariff.billing_months must be an integer from 0 to 12")
    rates = {key: _amount(tariff[key], f"tariff.{key}") for key in tariff_keys - {"evidence", "billing_months"}}
    basic = text(data["basic_alternative_id"], "basic_alternative_id")
    alternatives = sequence(data["alternatives"], "alternatives")
    if not alternatives or len(alternatives) > 50:
        raise InputError("alternatives must contain between 1 and 50 entries")
    seen: set[str] = set()
    prepared = []
    event_years: set[int] = set()
    for index, raw in enumerate(alternatives):
        label = f"alternatives[{index}]"
        item = mapping(raw, label)
        item_keys = {"id", "evidence", "annual_report_path", "initial_cost_usd", "annual_maintenance_usd", "events"}
        check_keys(item, item_keys, item_keys, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another alternative")
        seen.add(ident)
        source = text(item["evidence"], f"{label}.evidence")
        path = text(item["annual_report_path"], f"{label}.annual_report_path")
        if path not in annual_reports:
            raise InputError(f"{label} annual report was not supplied: {path}")
        report = mapping(annual_reports[path], f"{label} annual report")
        hours = number(report.get("hours"), f"{label} annual report hours")
        if not math.isclose(hours, annual_hours, rel_tol=0, abs_tol=1e-6):
            raise InputError(f"{label} annual report hours do not match annual_hours")
        energy = _amount(report.get("annual_plant_kwh"), f"{label} annual_plant_kwh")
        peak = _amount(report.get("peak_coincident_kw"), f"{label} peak_coincident_kw")
        water = mapping(report.get("water_balance"), f"{label} water_balance")
        if water.get("method") != "SATURATED-EXIT":
            raise InputError(f"{label} requires SATURATED-EXIT water quantities")
        makeup = _amount(water.get("annual_makeup_gal"), f"{label} annual_makeup_gal")
        blowdown = _amount(water.get("annual_blowdown_gal"), f"{label} annual_blowdown_gal")
        warning_keys = {
            "unattainable_target_scenarios", "humidity_fallback_scenarios",
            "evaporation_clamped_scenarios", "below_freezing_saturation_scenarios",
        }
        warnings = {
            key: [text(entry, f"{label}.{key} entry") for entry in sequence(water.get(key), f"{label}.{key}")]
            for key in sorted(warning_keys)
        }
        annual_limitations = text(report.get("limitations"), f"{label} annual report limitations")
        water_limitations = text(water.get("limitations"), f"{label} water balance limitations")
        initial = _amount(item["initial_cost_usd"], f"{label}.initial_cost_usd")
        maintenance = _amount(item["annual_maintenance_usd"], f"{label}.annual_maintenance_usd")
        events = sequence(item["events"], f"{label}.events")
        if len(events) > 1000:
            raise InputError(f"{label}.events cannot exceed 1000 entries")
        validated_events = []
        for event_index, raw_event in enumerate(events):
            name = f"{label}.events[{event_index}]"
            event = mapping(raw_event, name)
            event_keys = {"year", "kind", "amount_usd", "evidence"}
            check_keys(event, event_keys, event_keys, name)
            year = event["year"]
            if isinstance(year, bool) or not isinstance(year, int) or not 1 <= year <= end:
                raise InputError(f"{name}.year must be an integer from 1 through {end}")
            kind = text(event["kind"], f"{name}.kind")
            if kind not in {"investment", "replacement", "disposal", "salvage"}:
                raise InputError(f"{name}.kind must be investment, replacement, disposal or salvage")
            validated_events.append({
                "year": year, "kind": kind, "amount_usd": _amount(event["amount_usd"], f"{name}.amount_usd"),
                "evidence": text(event["evidence"], f"{name}.evidence"),
            })
            event_years.add(year)
        prepared.append({
            "id": ident, "evidence": source, "annual_report_path": path, "initial": initial,
            "maintenance": maintenance, "energy": energy, "peak": peak, "makeup": makeup,
            "blowdown": blowdown, "events": validated_events, "warnings": warnings,
            "annual_limitations": annual_limitations, "water_limitations": water_limitations,
        })
    if basic not in seen:
        raise InputError("basic_alternative_id must name a listed alternative")
    factors = calculate_federal_factor_report(
        {**factor_request, "single_cost_years": sorted(event_years)}, workbook_bytes
    )
    for key in ("energy_factor", "water_factor", "nonfuel_factor"):
        number(factors[key], f"factor_report.{key}")
    for entry in factors["single_cost_factors"]:
        number(entry["factor"], "factor_report.single_cost_factor")
    single_factors = {item["year"]: Decimal(str(item["factor"])) for item in factors["single_cost_factors"]}
    results = []
    for item in prepared:
        annual_costs = {
            "electricity_energy": item["energy"] * rates["electricity_usd_per_kwh"],
            "electricity_demand": item["peak"] * rates["demand_usd_per_kw_month"] * months,
            "makeup": item["makeup"] * rates["makeup_usd_per_1000_gal"] / 1000,
            "blowdown": item["blowdown"] * rates["blowdown_usd_per_1000_gal"] / 1000,
            "treatment": item["makeup"] * rates["treatment_usd_per_1000_gal"] / 1000,
            "maintenance": item["maintenance"],
        }
        present = {
            "electricity": (annual_costs["electricity_energy"] + annual_costs["electricity_demand"])
                * Decimal(str(factors["energy_factor"])),
            "water": (annual_costs["makeup"] + annual_costs["blowdown"]) * Decimal(str(factors["water_factor"])),
            "nonfuel": (annual_costs["treatment"] + annual_costs["maintenance"])
                * Decimal(str(factors["nonfuel_factor"])),
        }
        event_results = []
        event_total = Decimal(0)
        for event in item["events"]:
            factor = single_factors[event["year"]]
            value = event["amount_usd"] * factor
            event_total += -value if event["kind"] == "salvage" else value
            event_results.append({
                **event, "amount_usd": str(event["amount_usd"]),
                "factor": str(factor), "present_value_usd": str(value),
            })
        total = item["initial"] + sum(present.values(), Decimal(0)) + event_total
        results.append({
            "id": item["id"], "evidence": item["evidence"], "annual_report_path": item["annual_report_path"],
            "annual_quantities": {
                "electricity_kwh": str(item["energy"]), "peak_demand_kw": str(item["peak"]),
                "makeup_gal": str(item["makeup"]), "blowdown_gal": str(item["blowdown"]),
            },
            "annual_costs_usd": {key: str(value) for key, value in annual_costs.items()},
            "initial_cost_usd": str(item["initial"]),
            "present_value_components_usd": {key: str(value) for key, value in present.items()},
            "events": event_results, "present_value_usd": str(total),
            "water_warnings": item["warnings"], "annual_limitations": item["annual_limitations"],
            "water_limitations": item["water_limitations"],
        })
    basic_value = Decimal(next(result["present_value_usd"] for result in results if result["id"] == basic))
    for result in results:
        result["net_savings_usd"] = str(basic_value - Decimal(result["present_value_usd"]))
    return {
        "status": "partial", "evidence": evidence, "tariff_evidence": tariff_evidence,
        "tariff": {**{key: str(value) for key, value in rates.items()}, "billing_months": months},
        "annual_hours": annual_hours, "basic_alternative_id": basic,
        "factor_report": factors, "alternatives": results,
        "limitations": (
            "Costs assume the supplied annual quantities and base-date prices repeat throughout the "
            "specified operating years. Confirm factors, sources, tariffs, event schedule and all "
            "other costs. No service-life schedule, peak-day limits, equipment selection or "
            "project compliance is determined. Net savings are not a design approval."
        ),
    }
