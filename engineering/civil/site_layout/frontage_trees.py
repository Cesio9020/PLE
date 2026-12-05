"""Reconcile caller-supplied frontage lengths and tree inventories."""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def review_frontage_trees(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {"criteria_evidence", "spacing_ft", "rounding", "inventory_complete", "inventory_evidence", "segments"}
    check_keys(data, fields, fields, "input")
    criteria = text(data["criteria_evidence"], "criteria_evidence")
    spacing = number(data["spacing_ft"], "spacing_ft")
    rounding = text(data["rounding"], "rounding")
    if rounding not in {"aggregate", "per_segment"}:
        raise InputError("rounding must be aggregate or per_segment")
    complete = data["inventory_complete"]
    if not isinstance(complete, bool):
        raise InputError("inventory_complete must be a boolean")
    inventory = text(data["inventory_evidence"], "inventory_evidence")
    segments = sequence(data["segments"], "segments")
    if not 1 <= len(segments) <= 1000:
        raise InputError("segments must contain 1 to 1000 entries")
    ids, rows = set(), []
    for index, raw in enumerate(segments):
        label = f"segments[{index}]"
        item = mapping(raw, label)
        check_keys(item, {"id", "length_ft", "trees", "evidence"}, {"id", "length_ft", "trees", "evidence"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in ids:
            raise InputError(f"{label}.id must be unique")
        ids.add(ident.casefold())
        length = None if item["length_ft"] is None else number(item["length_ft"], f"{label}.length_ft", allow_zero=True)
        trees = item["trees"]
        if trees is not None and (isinstance(trees, bool) or not isinstance(trees, int) or trees < 0):
            raise InputError(f"{label}.trees must be a nonnegative integer or null")
        rows.append({"id": ident, "length_ft": length, "trees": trees,
                     "evidence": text(item["evidence"], f"{label}.evidence")})
    lengths_known = all(row["length_ft"] is not None for row in rows)
    trees_known = all(row["trees"] is not None for row in rows)
    total_length = sum(row["length_ft"] for row in rows) if lengths_known else None
    total_trees = sum(row["trees"] for row in rows) if trees_known else None
    if total_length is not None and not math.isfinite(total_length):
        raise InputError("total length must be finite")
    if lengths_known:
        lengths = [Fraction(str(row["length_ft"])) for row in rows]
        divisor = Fraction(str(spacing))
        ratios = [length / divisor for length in lengths] if rounding == "per_segment" else [sum(lengths) / divisor]
        if not all(value <= 1_000_000_000 for value in ratios):
            raise InputError("required tree count exceeds the supported range")
        required = sum(math.ceil(value) for value in ratios)
    else:
        required = None
    deficit = None if required is None or total_trees is None else max(required - total_trees, 0)
    comparison = ("inconclusive" if not complete or deficit is None else
                  "count_shortfall" if deficit else "count_meets_supplied_ratio")
    return {
        "status": "partial", "criteria_evidence": criteria, "spacing_ft": spacing,
        "rounding": rounding, "inventory_complete": complete, "inventory_evidence": inventory,
        "segments": rows, "total_length_ft": total_length, "trees_counted": total_trees,
        "trees_required": required, "conditional_count_shortfall": deficit,
        "additional_trees": deficit if complete else None, "comparison": comparison,
        "limitations": (
            "Counts caller-selected segments and observations using the caller-selected ratio and "
            "rounding, not a universal street-tree rule. Does not verify jurisdiction, frontage "
            "eligibility, overlapping segments, actual tree positions or spacing, species, "
            "easements, irrigation demand, source evidence or project approvals. An incomplete "
            "inventory makes the comparison inconclusive."
        ),
    }
