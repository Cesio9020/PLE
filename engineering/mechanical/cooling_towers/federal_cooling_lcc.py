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
    keys = {"evidence", "annual_hours", "water_method", "water_method_evidence",
            "factor_request", "tariff", "basic_alternative_id", "alternatives"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["evidence"], "evidence")
    annual_hours = number(data["annual_hours"], "annual_hours")
    water_method = text(data["water_method"], "water_method")
    if water_method not in {"LOSS-FACTOR", "SATURATED-EXIT"}:
        raise InputError("water_method must be LOSS-FACTOR or SATURATED-EXIT")
    water_method_evidence = text(data["water_method_evidence"], "water_method_evidence")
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
        item_keys = {"id", "evidence", "initial_cost_usd", "annual_maintenance_usd", "events"}
        check_keys(item, item_keys, item_keys | {"annual_report_path", "annual_report_missing_reason"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another alternative")
        seen.add(ident)
        source = text(item["evidence"], f"{label}.evidence")
        path = (text(item["annual_report_path"], f"{label}.annual_report_path")
                if item.get("annual_report_path") is not None else None)
        missing_reason = (text(item["annual_report_missing_reason"], f"{label}.annual_report_missing_reason")
                          if "annual_report_missing_reason" in item else None)
        if path is not None and missing_reason is not None:
            raise InputError(f"{label}.annual_report_missing_reason requires a missing annual report path")
        annual = None
        if path is not None:
            if path not in annual_reports:
                raise InputError(f"{label} annual report was not supplied: {path}")
            report = mapping(annual_reports[path], f"{label} annual report")
            hours = number(report.get("hours"), f"{label} annual report hours")
            if not math.isclose(hours, annual_hours, rel_tol=0, abs_tol=1e-6):
                raise InputError(f"{label} annual report hours do not match annual_hours")
            water = mapping(report.get("water_balance"), f"{label} water_balance")
            if water.get("method") != water_method:
                raise InputError(f"{label} water method does not match the selected method")
            warning_keys = {"unattainable_target_scenarios"}
            if water_method == "SATURATED-EXIT":
                warning_keys |= {"humidity_fallback_scenarios", "evaporation_clamped_scenarios",
                                 "below_freezing_saturation_scenarios"}
            annual = {
                "energy": _amount(report.get("annual_plant_kwh"), f"{label} annual_plant_kwh"),
                "peak": _amount(report.get("peak_coincident_kw"), f"{label} peak_coincident_kw"),
                "makeup": _amount(water.get("annual_makeup_gal"), f"{label} annual_makeup_gal"),
                "blowdown": _amount(water.get("annual_blowdown_gal"), f"{label} annual_blowdown_gal"),
                "warnings": {
                    key: [text(entry, f"{label}.{key} entry") for entry in sequence(water.get(key), f"{label}.{key}")]
                    for key in sorted(warning_keys)
                },
                "annual_limitations": text(report.get("limitations"), f"{label} annual report limitations"),
                "water_limitations": text(water.get("limitations"), f"{label} water balance limitations"),
            }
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
            "maintenance": maintenance, "annual": annual, "events": validated_events,
            "annual_report_missing_reason": missing_reason,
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
        if item["annual"] is None:
            results.append({
                "id": item["id"], "evidence": item["evidence"], "annual_report_path": None,
                "cost_calculation": "not_evaluated", "missing_inputs": ["annual_report_path"],
                "reason": item["annual_report_missing_reason"] or "Annual report path was not supplied.",
                "present_value_usd": None,
            })
            continue
        annual = item["annual"]
        annual_costs = {
            "electricity_energy": annual["energy"] * rates["electricity_usd_per_kwh"],
            "electricity_demand": annual["peak"] * rates["demand_usd_per_kw_month"] * months,
            "makeup": annual["makeup"] * rates["makeup_usd_per_1000_gal"] / 1000,
            "blowdown": annual["blowdown"] * rates["blowdown_usd_per_1000_gal"] / 1000,
            "treatment": annual["makeup"] * rates["treatment_usd_per_1000_gal"] / 1000,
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
            "cost_calculation": "calculated", "missing_inputs": [],
            "annual_quantities": {
                "electricity_kwh": str(annual["energy"]), "peak_demand_kw": str(annual["peak"]),
                "makeup_gal": str(annual["makeup"]), "blowdown_gal": str(annual["blowdown"]),
            },
            "annual_costs_usd": {key: str(value) for key, value in annual_costs.items()},
            "initial_cost_usd": str(item["initial"]),
            "present_value_components_usd": {key: str(value) for key, value in present.items()},
            "events": event_results, "present_value_usd": str(total),
            "water_warnings": annual["warnings"], "annual_limitations": annual["annual_limitations"],
            "water_limitations": annual["water_limitations"],
        })
    basic_result = next(result for result in results if result["id"] == basic)
    basic_value = (Decimal(basic_result["present_value_usd"])
                   if basic_result["present_value_usd"] is not None else None)
    for result in results:
        present_value = result["present_value_usd"]
        result["net_savings_usd"] = (
            str(basic_value - Decimal(present_value))
            if basic_value is not None and present_value is not None else None
        )
        result["net_savings_calculation"] = (
            "calculated" if result["net_savings_usd"] is not None else "not_evaluated"
        )
        result["net_savings_missing_inputs"] = [
            {"alternative_id": row["id"], "field": "annual_report_path"}
            for row in results if row["present_value_usd"] is None and row["id"] in {basic, result["id"]}
        ]
    return {
        "status": "partial", "evidence": evidence, "tariff_evidence": tariff_evidence,
        "tariff": {**{key: str(value) for key, value in rates.items()}, "billing_months": months},
        "annual_hours": annual_hours, "water_method": water_method,
        "water_method_evidence": water_method_evidence, "basic_alternative_id": basic,
        "factor_report": factors, "alternatives": results,
        "limitations": (
            "Costs assume the supplied annual quantities and base-date prices repeat throughout the "
            "specified operating years. Confirm factors, sources, tariffs, event schedule and all "
            "other costs. No service-life schedule, peak-day limits, equipment selection or "
            "project compliance is determined. Net savings are not a design approval."
        ),
    }
