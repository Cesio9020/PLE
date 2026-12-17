"""Reconcile equipment rental by calendar day and supplied circuit activity."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, localcontext
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _decimal(value: object, label: str, *, allow_zero: bool = False) -> Decimal:
    result = number(value, label, allow_zero=allow_zero)
    if result > 1_000_000:
        raise InputError(f"{label} exceeds the supported range")
    return Decimal(str(result))


def review_equipment_rental(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "units", "activities"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    units = sequence(data["units"], "units")
    activities = sequence(data["activities"], "activities")
    if not 1 <= len(units) <= 100 or not 1 <= len(activities) <= 1000:
        raise InputError("units must contain 1 to 100 entries and activities 1 to 1000 entries")

    rates: dict[str, Decimal] = {}
    unit_names: dict[str, str] = {}
    unit_evidence: dict[str, str] = {}
    for i, raw in enumerate(units):
        label = f"units[{i}]"
        unit = mapping(raw, label)
        fields = {"id", "daily_rate", "evidence"}
        check_keys(unit, fields, fields, label)
        ident = text(unit["id"], f"{label}.id")
        key = ident.casefold()
        if key in rates:
            raise InputError(f"{label}.id duplicates another unit")
        rates[key] = _decimal(unit["daily_rate"], f"{label}.daily_rate", allow_zero=True)
        unit_names[key] = ident
        unit_evidence[key] = text(unit["evidence"], f"{label}.evidence")

    groups: dict[tuple[str, int, str], list[tuple[Decimal, Decimal]]] = defaultdict(list)
    circuits: dict[str, str] = {}
    identifiers: set[str] = set()
    activity_results: list[dict[str, str]] = []
    chunks = 0
    for i, raw in enumerate(activities):
        label = f"activities[{i}]"
        activity = mapping(raw, label)
        fields = {"id", "unit_id", "circuit_id", "start_h", "finish_h", "evidence"}
        check_keys(activity, fields, fields, label)
        ident = text(activity["id"], f"{label}.id")
        if ident.casefold() in identifiers:
            raise InputError(f"{label}.id duplicates another activity")
        identifiers.add(ident.casefold())
        unit = text(activity["unit_id"], f"{label}.unit_id").casefold()
        if unit not in rates:
            raise InputError(f"{label}.unit_id does not identify a supplied unit")
        circuit = text(activity["circuit_id"], f"{label}.circuit_id")
        circuit_key = circuit.casefold()
        circuits.setdefault(circuit_key, circuit)
        start = _decimal(activity["start_h"], f"{label}.start_h", allow_zero=True)
        finish = _decimal(activity["finish_h"], f"{label}.finish_h")
        activity_evidence = text(activity["evidence"], f"{label}.evidence")
        if finish <= start:
            raise InputError(f"{label}.finish_h must be later than start_h")
        activity_results.append({"id": ident, "unit_id": unit_names[unit], "circuit_id": circuit,
                                 "start_h": str(start), "finish_h": str(finish),
                                 "evidence": activity_evidence})
        while start < finish:
            day = int(start // 24)
            end = min(finish, Decimal((day + 1) * 24))
            groups[(unit, day, circuit_key)].append((start, end))
            chunks += 1
            if chunks > 10000:
                raise InputError("activity-day segments exceed the supported limit of 10000")
            start = end

    days: dict[tuple[str, int], dict[str, list[tuple[Decimal, Decimal]]]] = defaultdict(dict)
    for (unit, day, circuit), intervals in groups.items():
        merged: list[tuple[Decimal, Decimal]] = []
        for start, finish in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(finish, merged[-1][1]))
            else:
                merged.append((start, finish))
        days[(unit, day)][circuit] = merged

    day_results: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    conflict_count = 0
    totals: dict[str, Decimal] = defaultdict(Decimal)
    with localcontext() as context:
        context.prec = 28
        for (unit, day), per_circuit in sorted(days.items()):
            durations = {c: sum((end - start for start, end in intervals), Decimal(0))
                         for c, intervals in per_circuit.items()}
            total_hours = sum(durations.values(), Decimal(0))
            names = sorted(per_circuit)
            for i, first in enumerate(names):
                for second in names[i + 1:]:
                    for first_start, first_end in per_circuit[first]:
                        for second_start, second_end in per_circuit[second]:
                            start, end = max(first_start, second_start), min(first_end, second_end)
                            if start < end:
                                conflict_count += 1
                                if len(conflicts) < 50:
                                    conflicts.append({
                                        "unit_id": unit_names[unit], "day": day,
                                        "circuits": [circuits[first], circuits[second]],
                                        "start_h": str(start), "finish_h": str(end),
                                    })
            allocations = []
            for circuit in names:
                cost = rates[unit] * durations[circuit] / total_hours
                totals[circuit] += cost
                allocations.append({"circuit_id": circuits[circuit], "hours": str(durations[circuit]),
                                    "allocated_cost": str(cost)})
            day_results.append({
                "unit_id": unit_names[unit], "day": day, "daily_rate": str(rates[unit]),
                "rate_evidence": unit_evidence[unit], "allocations": allocations,
            })
        total_cost = sum((rates[unit] for unit, _day in days), Decimal(0))
    return {
        "status": "partial", "basis_evidence": evidence,
        "activities": activity_results, "unit_days": day_results, "total_rental_cost": str(total_cost),
        "circuit_allocations": [{"circuit_id": circuits[key], "allocated_cost": str(totals[key])}
                                for key in sorted(totals)],
        "conflict_count": conflict_count, "conflict_examples": conflicts,
        "conflicts_truncated": conflict_count > len(conflicts),
        "limitations": "Counts only supplied equipment-use intervals as held days. Hours within the "
        "same circuit and unit are merged; overlapping use by different circuits is flagged but "
        "still apportioned provisionally. Does not verify equipment availability, idle rental periods, "
        "schedule completeness, rates, water, power, other costs or project compliance. Decimal "
        "calculations use 28-digit precision without currency rounding.",
    }
