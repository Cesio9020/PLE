"""Aggregate explicitly reviewed device observations into takeoff tables."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.electrical.device_takeoff.device_bom import _integer


def aggregate_device_observations(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {"evidence", "legend", "observations"}
    check_keys(data, fields, fields, "input")
    evidence = text(data["evidence"], "evidence")
    legend = sequence(data["legend"], "legend")
    if not legend or len(legend) > 10000:
        raise InputError("legend must contain between 1 and 10000 entries")
    marks: dict[str, dict[str, str]] = {}
    for index, raw in enumerate(legend):
        label = f"legend[{index}]"
        item = mapping(raw, label)
        item_fields = {"type_mark", "description", "evidence"}
        check_keys(item, item_fields, item_fields, label)
        mark = text(item["type_mark"], f"{label}.type_mark")
        if mark in marks:
            raise InputError(f"{label}.type_mark duplicates another legend entry")
        marks[mark] = {
            "description": text(item["description"], f"{label}.description"),
            "evidence": text(item["evidence"], f"{label}.evidence"),
        }

    observations = sequence(data["observations"], "observations")
    if len(observations) > 100000:
        raise InputError("observations must contain at most 100000 entries")
    seen: set[str] = set()
    totals: dict[str, int] = defaultdict(int)
    locations: dict[tuple[str, str, str, str], int] = defaultdict(int)
    conditions: dict[tuple[str, str], int] = defaultdict(int)
    excluded = []
    unresolved = []
    for index, raw in enumerate(observations):
        label = f"observations[{index}]"
        obs = mapping(raw, label)
        required = {"id", "sheet", "grid_bay", "type_mark", "condition", "count", "disposition", "evidence"}
        check_keys(obs, required, required | {"symbol_description"}, label)
        ident = text(obs["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another observation")
        seen.add(ident)
        sheet = text(obs["sheet"], f"{label}.sheet")
        bay = text(obs["grid_bay"], f"{label}.grid_bay")
        count = _integer(obs["count"], f"{label}.count")
        disposition = text(obs["disposition"], f"{label}.disposition")
        source = text(obs["evidence"], f"{label}.evidence")
        if disposition not in ("counted", "reference", "deleted", "unresolved"):
            raise InputError(f"{label}.disposition must be counted, reference, deleted or unresolved")
        if disposition == "unresolved":
            if obs["type_mark"] is not None or obs["condition"] is not None:
                raise InputError(f"{label} unresolved symbols must not have a type mark or condition")
            symbol = text(obs.get("symbol_description"), f"{label}.symbol_description")
            unresolved.append({"id": ident, "sheet": sheet, "grid_bay": bay, "count": count,
                               "symbol_description": symbol, "evidence": source})
            continue
        if "symbol_description" in obs:
            raise InputError(f"{label}.symbol_description is only permitted for unresolved symbols")
        mark = text(obs["type_mark"], f"{label}.type_mark")
        if mark not in marks:
            raise InputError(f"{label}.type_mark is not in the supplied legend")
        if disposition != "counted":
            if obs["condition"] is not None:
                text(obs["condition"], f"{label}.condition")
            excluded.append(dict(obs))
            continue
        condition = text(obs["condition"], f"{label}.condition")
        totals[mark] += count
        if totals[mark] > 1_000_000_000:
            raise InputError(f"total for {mark!r} exceeds the supported range")
        locations[(sheet, mark, bay, condition)] += count
        conditions[(mark, condition)] += count

    return {
        "status": "partial", "evidence": evidence, "legend": dict(marks),
        "takeoff_rows": [
            {"type_mark": mark, "description": item["description"], "quantity": totals[mark]}
            for mark, item in marks.items()
        ],
        "location_rows": [
            {"sheet": sheet, "type_mark": mark, "grid_bay": bay, "condition": condition, "count": count}
            for (sheet, mark, bay, condition), count in sorted(locations.items())
        ],
        "condition_totals": [
            {"type_mark": mark, "condition": condition, "count": count}
            for (mark, condition), count in sorted(conditions.items())
        ],
        "excluded_observations": excluded, "unresolved_symbols": unresolved,
        "observations": [dict(mapping(obs, "observation")) for obs in observations],
        "limitations": (
            "Aggregates caller-reviewed observations only. It does not recognize symbols, verify "
            "the legend, drawings, addenda, keyed-note quantities, match-line duplication, grid bays, "
            "conditions or the completeness of supplied observations. Unresolved symbols are not "
            "counted. No engineering compliance or correct takeoff is established."
        ),
    }
