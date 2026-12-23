"""Discount explicitly supplied cooling-system cash flows to a common base year."""

from __future__ import annotations

from decimal import Decimal
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _amount(value: object, label: str) -> Decimal:
    number(value, label, allow_zero=True)
    return Decimal(str(value))


def _year(value: object, label: str, limit: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= limit:
        raise InputError(f"{label} must be an integer from 1 to {limit}")
    return value


def calculate_cooling_tower_lcc(data: object) -> dict[str, Any]:
    """Compare listed cash flows; does not determine system performance or eligibility."""
    data = mapping(data, "input")
    fields = {"study_years", "discount_rate", "dollar_basis", "evidence", "alternatives"}
    check_keys(data, fields, fields | {"basic_alternative_id"}, "input")
    years = _year(data["study_years"], "study_years", 100)
    rate = data["discount_rate"]
    if isinstance(rate, bool) or not isinstance(rate, (int, float)):
        raise InputError("discount_rate must be finite and greater than -1")
    try:
        finite_rate = math.isfinite(rate)
    except OverflowError:
        finite_rate = False
    if not finite_rate or rate <= -1:
        raise InputError("discount_rate must be finite and greater than -1")
    discount = Decimal(1) + Decimal(str(rate))
    basis = text(data["dollar_basis"], "dollar_basis")
    if basis not in ("real", "nominal"):
        raise InputError("dollar_basis must be 'real' or 'nominal'")
    evidence = text(data["evidence"], "evidence")
    alternatives = sequence(data["alternatives"], "alternatives")
    if not alternatives or len(alternatives) > 50:
        raise InputError("alternatives must contain between 1 and 50 entries")

    results = []
    seen = set()
    for index, raw in enumerate(alternatives):
        label = f"alternatives[{index}]"
        item = mapping(raw, label)
        keys = {"id", "evidence", "initial_cost_usd", "periods", "events"}
        check_keys(item, keys, keys, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another alternative")
        seen.add(ident)
        alternative_evidence = text(item["evidence"], f"{label}.evidence")
        initial = _amount(item["initial_cost_usd"], f"{label}.initial_cost_usd")
        periods = sequence(item["periods"], f"{label}.periods")
        annual = {}
        missing_inputs = []
        wastewater_incomplete_years = []
        demand_incomplete_years = []
        period_fields = {
            "start_year", "end_year", "electricity_kwh", "electricity_usd_per_kwh",
            "water_m3", "water_usd_per_m3", "maintenance_usd", "other_usd", "evidence",
        }
        wastewater_fields = {"wastewater_m3", "wastewater_usd_per_m3"}
        demand_fields = {"peak_demand_kw", "demand_usd_per_kw_month", "billing_months"}
        for n, raw_period in enumerate(periods):
            name = f"{label}.periods[{n}]"
            period = mapping(raw_period, name)
            check_keys(period, period_fields, period_fields | wastewater_fields | demand_fields, name)
            start = _year(period["start_year"], f"{name}.start_year", years)
            end = _year(period["end_year"], f"{name}.end_year", years)
            if end < start:
                raise InputError(f"{name}.end_year precedes start_year")
            source = text(period["evidence"], f"{name}.evidence")
            energy = _amount(period["electricity_kwh"], f"{name}.electricity_kwh")
            electricity_rate = _amount(period["electricity_usd_per_kwh"], f"{name}.electricity_usd_per_kwh")
            water = _amount(period["water_m3"], f"{name}.water_m3")
            water_rate = _amount(period["water_usd_per_m3"], f"{name}.water_usd_per_m3")
            wastewater_supplied = bool(wastewater_fields & period.keys())
            wastewater_missing = ([key for key in sorted(wastewater_fields)
                                   if key not in period or period[key] is None]
                                  if wastewater_supplied else [])
            wastewater = (_amount(period["wastewater_m3"], f"{name}.wastewater_m3")
                          if period.get("wastewater_m3") is not None else None)
            wastewater_rate = (_amount(period["wastewater_usd_per_m3"], f"{name}.wastewater_usd_per_m3")
                               if period.get("wastewater_usd_per_m3") is not None else None)
            demand_supplied = bool(demand_fields & period.keys())
            demand_missing = ([key for key in sorted(demand_fields)
                               if key not in period or period[key] is None]
                              if demand_supplied else [])
            peak_demand = (_amount(period["peak_demand_kw"], f"{name}.peak_demand_kw")
                           if period.get("peak_demand_kw") is not None else None)
            demand_rate = (_amount(period["demand_usd_per_kw_month"], f"{name}.demand_usd_per_kw_month")
                           if period.get("demand_usd_per_kw_month") is not None else None)
            months = period.get("billing_months")
            if months is not None and (
                isinstance(months, bool) or not isinstance(months, int) or not 0 <= months <= 12
            ):
                raise InputError(f"{name}.billing_months must be an integer from 0 to 12")
            for key in wastewater_missing + demand_missing:
                missing_inputs.append(f"{name}.{key}")
            maintenance = _amount(period["maintenance_usd"], f"{name}.maintenance_usd")
            other = _amount(period["other_usd"], f"{name}.other_usd")
            for year in range(start, end + 1):
                if year in annual:
                    raise InputError(f"{label}.periods overlap in year {year}")
                annual[year] = {
                    "evidence": source,
                    "electricity_kwh": energy,
                    "electricity_usd_per_kwh": electricity_rate,
                    "electricity_usd": energy * electricity_rate,
                    "peak_demand_kw": peak_demand,
                    "demand_usd_per_kw_month": demand_rate,
                    "billing_months": months,
                    "demand_usd": (
                        peak_demand * demand_rate * months
                        if demand_supplied and not demand_missing else None
                    ),
                    "water_m3": water,
                    "water_usd_per_m3": water_rate,
                    "water_usd": water * water_rate,
                    "wastewater_m3": wastewater,
                    "wastewater_usd_per_m3": wastewater_rate,
                    "wastewater_usd": (
                        wastewater * wastewater_rate
                        if wastewater_supplied and not wastewater_missing else None
                    ),
                    "maintenance_usd": maintenance,
                    "other_usd": other,
                    "events": [],
                    "missing_inputs": [
                        f"{name}.{key}" for key in wastewater_missing + demand_missing
                    ],
                }
                if wastewater_missing:
                    wastewater_incomplete_years.append(year)
                if demand_missing:
                    demand_incomplete_years.append(year)
        missing = [year for year in range(1, years + 1) if year not in annual]
        if missing:
            raise InputError(f"{label}.periods do not cover years: {', '.join(map(str, missing))}")

        events = sequence(item["events"], f"{label}.events")
        if len(events) > 1000:
            raise InputError(f"{label}.events cannot exceed 1000 entries")
        for n, raw_event in enumerate(events):
            name = f"{label}.events[{n}]"
            event = mapping(raw_event, name)
            event_fields = {"year", "kind", "amount_usd", "evidence"}
            check_keys(event, event_fields, event_fields, name)
            year = _year(event["year"], f"{name}.year", years)
            kind = text(event["kind"], f"{name}.kind")
            if kind not in ("investment", "replacement", "disposal", "salvage"):
                raise InputError(f"{name}.kind must be 'investment', 'replacement', 'disposal', or 'salvage'")
            annual[year]["events"].append({
                "kind": kind,
                "amount_usd": _amount(event["amount_usd"], f"{name}.amount_usd"),
                "evidence": text(event["evidence"], f"{name}.evidence"),
            })

        known_total = initial
        cash_flows = []
        present_values = {key: Decimal(0) for key in (
            "electricity", "demand", "water", "wastewater", "maintenance",
            "other", "investment", "replacement", "disposal", "salvage",
        )}
        for year in range(1, years + 1):
            flow = annual[year]
            factor = discount ** year
            known_operating = sum(
                (flow[key] for key in ("electricity_usd", "water_usd", "maintenance_usd", "other_usd")),
                Decimal(0),
            )
            if flow["wastewater_usd"] is not None:
                known_operating += flow["wastewater_usd"]
            if flow["demand_usd"] is not None:
                known_operating += flow["demand_usd"]
            for category in ("electricity", "demand", "water", "wastewater", "maintenance", "other"):
                amount = flow[f"{category}_usd"]
                if amount is not None:
                    present_values[category] += amount / factor
            for event in flow["events"]:
                present_values[event["kind"]] += event["amount_usd"] / factor
            known_net = known_operating + sum(
                (-event["amount_usd"] if event["kind"] == "salvage" else event["amount_usd"]
                 for event in flow["events"]),
                Decimal(0),
            )
            known_present = known_net / factor
            known_total += known_present
            period_incomplete = bool(flow["missing_inputs"])
            cash_flows.append({
                "year": year,
                "evidence": flow["evidence"],
                **{key: str(flow[key]) for key in (
                    "electricity_kwh", "electricity_usd_per_kwh", "electricity_usd",
                    "water_m3", "water_usd_per_m3", "water_usd", "maintenance_usd", "other_usd",
                )},
                **{key: str(flow[key]) if flow[key] is not None else None for key in (
                    "wastewater_m3", "wastewater_usd_per_m3", "wastewater_usd",
                    "peak_demand_kw", "demand_usd_per_kw_month", "demand_usd",
                )},
                "billing_months": flow["billing_months"],
                "events": [{**event, "amount_usd": str(event["amount_usd"])} for event in flow["events"]],
                "missing_inputs": flow["missing_inputs"],
                "known_net_cost_usd": str(known_net),
                "known_present_value_usd": str(known_present),
                "net_cost_usd": None if period_incomplete else str(known_net),
                "present_value_usd": None if period_incomplete else str(known_present),
            })
        complete_cost = not missing_inputs
        results.append({
            "id": ident,
            "evidence": alternative_evidence,
            "initial_cost_usd": str(initial),
            "annual_cash_flows": cash_flows,
            "known_present_value_usd": str(known_total),
            "present_value_usd": str(known_total) if complete_cost else None,
            "known_present_value_components_usd": {
                key: str(value) for key, value in present_values.items()
            },
            "present_value_components_usd": {
                key: (None if (key == "wastewater" and wastewater_incomplete_years)
                      or (key == "demand" and demand_incomplete_years) else str(value))
                for key, value in present_values.items()
            },
            "missing_inputs": missing_inputs,
            "wastewater_not_separately_provided_years": [
                year for year in range(1, years + 1) if annual[year]["wastewater_usd"] is None
            ],
            "wastewater_incomplete_years": wastewater_incomplete_years,
            "demand_not_separately_provided_years": [
                year for year in range(1, years + 1) if annual[year]["demand_usd"] is None
            ],
            "demand_incomplete_years": demand_incomplete_years,
        })

    result = {
        "status": "partial",
        "study_years": years,
        "discount_rate": rate,
        "dollar_basis": basis,
        "evidence": evidence,
        "alternatives": results,
        "missing_inputs": [
            missing
            for alternative in results
            for missing in alternative["missing_inputs"]
        ],
        "limitations": (
            "Cash-flow arithmetic only; initial cost is at year 0 and all other costs "
            "and salvage are at year end. Supplied periods must already reflect the "
            "chosen real or nominal dollar basis and any escalation. The tool does not "
            "verify cited evidence, determine complete costs, model tower performance, "
            "size equipment, or establish compliance or the best project option. "
            "Wastewater and demand charges not separately provided are excluded unless "
            "included in other_usd. No present-value factors, energy escalation, "
            "or compliance checks are derived."
        ),
    }
    if "basic_alternative_id" in data:
        basic_id = text(data["basic_alternative_id"], "basic_alternative_id")
        basic = next((item for item in results if item["id"] == basic_id), None)
        if basic is None:
            raise InputError("basic_alternative_id does not match an alternative")
        base_cost = Decimal(basic["present_value_usd"]) if basic["present_value_usd"] is not None else None
        result["basic_alternative_id"] = basic_id
        for item in results:
            item_cost = Decimal(item["present_value_usd"]) if item["present_value_usd"] is not None else None
            item["net_savings_usd"] = (
                str(base_cost - item_cost) if base_cost is not None and item_cost is not None else None
            )
    return result
