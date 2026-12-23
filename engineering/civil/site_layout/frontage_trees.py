"""Reconcile caller-supplied frontage lengths and tree inventories."""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

from engineering.common.partial import MissingInputTracker
from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def review_frontage_trees(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {"criteria_evidence", "spacing_ft", "rounding", "inventory_complete", "inventory_evidence", "segments"}
    check_keys(data, fields, fields | {"irrigation", "comparison_scope"}, "input")
    criteria = text(data["criteria_evidence"], "criteria_evidence")
    spacing = number(data["spacing_ft"], "spacing_ft")
    rounding = text(data["rounding"], "rounding")
    if rounding not in {"aggregate", "per_segment"}:
        raise InputError("rounding must be aggregate or per_segment")
    scope = text(data.get("comparison_scope", "aggregate"), "comparison_scope")
    if scope not in {"aggregate", "per_segment"}:
        raise InputError("comparison_scope must be aggregate or per_segment")
    if scope == "per_segment" and rounding != "per_segment":
        raise InputError("per_segment comparison_scope requires per_segment rounding")
    complete = data["inventory_complete"]
    if not isinstance(complete, bool):
        raise InputError("inventory_complete must be a boolean")
    inventory = text(data["inventory_evidence"], "inventory_evidence")
    segments = sequence(data["segments"], "segments")
    if not 1 <= len(segments) <= 1000:
        raise InputError("segments must contain 1 to 1000 entries")
    ids, rows = set(), []
    missing_inputs = MissingInputTracker()
    for index, raw in enumerate(segments):
        label = f"segments[{index}]"
        item = mapping(raw, label)
        check_keys(item, {"id", "evidence"}, {"id", "length_ft", "trees", "evidence"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in ids:
            raise InputError(f"{label}.id must be unique")
        ids.add(ident.casefold())
        length = missing_inputs.optional_number(
            item,
            "length_ft",
            path=f"{label}.length_ft",
            required_for="trees_required",
            allow_zero=True,
        )
        trees = (
            None if missing_inputs.is_missing(
                item,
                "trees",
                path=f"{label}.trees",
                required_for="count_shortfall",
            ) else item["trees"]
        )
        if trees is not None and (isinstance(trees, bool) or not isinstance(trees, int) or trees < 0):
            raise InputError(f"{label}.trees must be a nonnegative integer or null")
        rows.append({"id": ident, "length_ft": length, "trees": trees,
                     "evidence": text(item["evidence"], f"{label}.evidence")})
    lengths_known = all(row["length_ft"] is not None for row in rows)
    trees_known = all(row["trees"] is not None for row in rows)
    known_lengths = [row["length_ft"] for row in rows if row["length_ft"] is not None]
    known_trees = [row["trees"] for row in rows if row["trees"] is not None]
    known_length_subtotal = sum(known_lengths) if known_lengths else None
    known_trees_subtotal = sum(known_trees) if known_trees else None
    total_length = known_length_subtotal if lengths_known else None
    total_trees = known_trees_subtotal if trees_known else None
    if known_length_subtotal is not None and not math.isfinite(known_length_subtotal):
        raise InputError("total length must be finite")
    if rounding == "per_segment":
        divisor = Fraction(str(spacing))
        for row in rows:
            length = row["length_ft"]
            ratio = None if length is None else Fraction(str(length)) / divisor
            if ratio is not None and ratio > 1_000_000_000:
                raise InputError("required tree count exceeds the supported range")
            segment_required = None if ratio is None else math.ceil(ratio)
            row["trees_required"] = segment_required
            row["conditional_count_shortfall"] = (
                None if segment_required is None or row["trees"] is None
                else max(segment_required - row["trees"], 0)
            )
    if lengths_known:
        lengths = [Fraction(str(row["length_ft"])) for row in rows]
        divisor = Fraction(str(spacing))
        ratios = [length / divisor for length in lengths] if rounding == "per_segment" else [sum(lengths) / divisor]
        if not all(value <= 1_000_000_000 for value in ratios):
            raise InputError("required tree count exceeds the supported range")
        required = sum(math.ceil(value) for value in ratios)
    else:
        required = None
    if required is None or total_trees is None:
        deficit = None
    elif scope == "per_segment":
        deficit = sum(row["conditional_count_shortfall"] for row in rows)
    else:
        deficit = max(required - total_trees, 0)
    comparison = ("inconclusive" if not complete or deficit is None else
                  "count_shortfall" if deficit else "count_meets_supplied_ratio")
    result = {
        "status": "partial", "criteria_evidence": criteria, "spacing_ft": spacing,
        "rounding": rounding, "comparison_scope": scope,
        "inventory_complete": complete, "inventory_evidence": inventory,
        "segments": rows, "total_length_ft": total_length, "trees_counted": total_trees,
        "known_length_subtotal_ft": known_length_subtotal, "known_trees_subtotal": known_trees_subtotal,
        "missing_inputs": missing_inputs.records,
        "trees_required": required, "conditional_count_shortfall": deficit,
        "additional_trees": deficit if complete else None, "comparison": comparison,
        "limitations": (
            "Counts caller-selected segments and observations using the caller-selected ratio and "
            "rounding and comparison scope, not a universal street-tree rule. Does not verify jurisdiction, frontage "
            "eligibility, overlapping segments, actual tree positions or spacing, species, "
            "easements, source evidence or project approvals. An incomplete "
            "inventory makes the comparison inconclusive."
        ),
    }
    if "irrigation" in data:
        item = mapping(data["irrigation"], "irrigation")
        keys = {"gallons_per_tree_year", "baseline_gallons_per_year", "evidence"}
        check_keys(item, {"evidence"}, keys, "irrigation")
        rate = missing_inputs.optional_number(
            item,
            "gallons_per_tree_year",
            path="irrigation.gallons_per_tree_year",
            required_for="additional_gallons_per_year",
            allow_zero=True,
        )
        baseline = missing_inputs.optional_number(
            item,
            "baseline_gallons_per_year",
            path="irrigation.baseline_gallons_per_year",
            required_for="total_gallons_per_year",
            allow_zero=True,
        )
        result["missing_inputs"] = missing_inputs.records
        source = text(item["evidence"], "irrigation.evidence")
        additional = deficit * rate if complete and deficit is not None and rate is not None else None
        total = baseline + additional if baseline is not None and additional is not None else None
        if any(value is not None and not math.isfinite(value) for value in (additional, total)):
            raise InputError("irrigation demand must be finite")
        gallons_per_acre_foot = 43560 * 1728 / 231
        result["irrigation"] = {
            "evidence": source, "gallons_per_tree_year": rate, "baseline_gallons_per_year": baseline,
            "additional_gallons_per_year": additional,
            "additional_acre_feet_per_year": additional / gallons_per_acre_foot if additional is not None else None,
            "total_gallons_per_year": total,
            "total_acre_feet_per_year": total / gallons_per_acre_foot if total is not None else None,
            "limitations": "Assumes each required additional tree uses the same caller-supplied annual rate, "
                           "and the supplied baseline excludes all additions. No source, planting, water supply "
                           "or seasonal demand is verified.",
        }
    else:
        result["limitations"] += " Irrigation demand is not assessed."
    return result
