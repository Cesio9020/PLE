"""Screen supplied per-anchor demands against supplied independent limits."""

from __future__ import annotations

import math
from typing import Any

from engineering.structural.diaphragms.diaphragm import _signed_number
from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys as check_keys, _mapping as mapping,
    _nonempty_text as text, _positive_number as number, _sequence as sequence,
)


def screen_anchor_demands(data: object) -> dict[str, Any]:
    """Compare coincident per-anchor tension and shear with supplied limits."""
    data = mapping(data, "input")
    keys = {"connection_id", "evidence", "capacity_basis", "anchors", "combinations"}
    check_keys(data, keys, keys, "input")
    connection_id = text(data["connection_id"], "connection_id")
    evidence = text(data["evidence"], "evidence")
    basis = text(data["capacity_basis"], "capacity_basis")
    anchors = {}
    for index, raw in enumerate(sequence(data["anchors"], "anchors")):
        label = f"anchors[{index}]"
        item = mapping(raw, label)
        fields = {"id", "tension_capacity_lb", "shear_capacity_lb", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in anchors:
            raise InputError(f"duplicate anchor id {ident!r}")
        anchors[ident] = {
            "id": ident,
            "tension_capacity_lb": number(item["tension_capacity_lb"], f"{label}.tension_capacity_lb"),
            "shear_capacity_lb": number(item["shear_capacity_lb"], f"{label}.shear_capacity_lb"),
            "evidence": text(item["evidence"], f"{label}.evidence"),
        }
    if not anchors:
        raise InputError("anchors must not be empty")

    reports = []
    seen = set()
    for index, raw in enumerate(sequence(data["combinations"], "combinations")):
        label = f"combinations[{index}]"
        item = mapping(raw, label)
        fields = {"id", "basis", "evidence", "demands"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"duplicate combination id {ident!r}")
        seen.add(ident)
        if text(item["basis"], f"{label}.basis") != basis:
            raise InputError(f"{label}.basis must match capacity_basis")
        source = text(item["evidence"], f"{label}.evidence")
        demands = []
        seen_anchors = set()
        for j, raw_demand in enumerate(sequence(item["demands"], f"{label}.demands")):
            name = f"{label}.demands[{j}]"
            demand = mapping(raw_demand, name)
            demand_keys = {"anchor_id", "tension_lb", "shear_x_lb", "shear_y_lb", "evidence"}
            check_keys(demand, demand_keys, demand_keys, name)
            anchor_id = text(demand["anchor_id"], f"{name}.anchor_id")
            if anchor_id not in anchors:
                raise InputError(f"{name} refers to unknown anchor {anchor_id!r}")
            if anchor_id in seen_anchors:
                raise InputError(f"{label} has duplicate demand for {anchor_id!r}")
            seen_anchors.add(anchor_id)
            tension = number(demand["tension_lb"], f"{name}.tension_lb", allow_zero=True)
            shear_x = _signed_number(demand["shear_x_lb"], f"{name}.shear_x_lb")
            shear_y = _signed_number(demand["shear_y_lb"], f"{name}.shear_y_lb")
            shear = math.hypot(shear_x, shear_y)
            if not math.isfinite(shear):
                raise InputError(f"{name} shear resultant is not finite")
            limits = anchors[anchor_id]
            checks = []
            for kind, value in (("tension", tension), ("shear", shear)):
                limit = limits[f"{kind}_capacity_lb"]
                ratio = value / limit
                if not math.isfinite(ratio):
                    raise InputError(f"{name} {kind} ratio is not finite")
                checks.append({"id": kind, "demand_lb": value, "capacity_lb": limit,
                               "utilization": ratio, "status": "pass" if value <= limit else "fail"})
            demands.append({
                "anchor_id": anchor_id, "evidence": text(demand["evidence"], f"{name}.evidence"),
                "capacity_evidence": limits["evidence"], "tension_lb": tension,
                "shear_x_lb": shear_x, "shear_y_lb": shear_y, "shear_resultant_lb": shear,
                "checks": checks, "interaction_status": "not_evaluated",
            })
        if seen_anchors != set(anchors):
            missing = sorted(set(anchors) - seen_anchors)
            raise InputError(f"{label} must include every anchor; missing: {', '.join(missing)}")
        reports.append({"id": ident, "basis": basis, "evidence": source, "demands": demands})
    if not reports:
        raise InputError("combinations must not be empty")
    return {
        "status": "partial", "connection_id": connection_id, "evidence": evidence,
        "capacity_basis": basis, "anchors": list(anchors.values()), "combinations": reports,
        "limitations": (
            "Only supplied individual anchor tension and resultant shear are compared separately with supplied limits. "
            "Demands, distribution, complete simultaneous combinations, limit states and capacities are not derived or verified. "
            "Matching basis labels do not establish compatibility. Tension-shear interaction, anchor group effects, "
            "concrete breakout, edge effects, steel failure, base plate, welds, supporting structure and load paths "
            "are not evaluated. Independent passes do not constitute anchor design or structural approval."
        ),
    }
