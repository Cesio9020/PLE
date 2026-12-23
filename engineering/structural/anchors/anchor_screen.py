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
    check_keys(data, keys - {"evidence"}, keys, "input")
    connection_id = text(data["connection_id"], "connection_id")
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    basis = text(data["capacity_basis"], "capacity_basis")
    anchors = {}
    missing_inputs: list[dict[str, str]] = [{"field": "evidence"}] if evidence is None else []
    for index, raw in enumerate(sequence(data["anchors"], "anchors")):
        label = f"anchors[{index}]"
        item = mapping(raw, label)
        fields = {"id", "tension_capacity_lb", "shear_capacity_lb", "evidence"}
        capacity_fields = {"tension_capacity_lb", "shear_capacity_lb"}
        check_keys(item, {"id"}, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in anchors:
            raise InputError(f"duplicate anchor id {ident!r}")
        capacities = {
            field: number(item[field], f"{label}.{field}") if item.get(field) is not None else None
            for field in sorted(capacity_fields)
        }
        missing_inputs.extend({"anchor_id": ident, "field": field}
                              for field, value in capacities.items() if value is None)
        capacity_evidence = text(item["evidence"], f"{label}.evidence") if item.get("evidence") is not None else None
        if capacity_evidence is None:
            missing_inputs.append({"anchor_id": ident, "field": "evidence"})
        anchors[ident] = {
            "id": ident,
            **capacities,
            "evidence": capacity_evidence,
        }
    if not anchors:
        raise InputError("anchors must not be empty")

    reports = []
    seen = set()
    for index, raw in enumerate(sequence(data["combinations"], "combinations")):
        label = f"combinations[{index}]"
        item = mapping(raw, label)
        fields = {"id", "basis", "evidence", "demands"}
        check_keys(item, {"id", "basis"}, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"duplicate combination id {ident!r}")
        seen.add(ident)
        if text(item["basis"], f"{label}.basis") != basis:
            raise InputError(f"{label}.basis must match capacity_basis")
        source = text(item["evidence"], f"{label}.evidence") if item.get("evidence") is not None else None
        if source is None:
            missing_inputs.append({"combination_id": ident, "field": "evidence"})
        inventory_missing = item.get("demands") is None
        if inventory_missing:
            missing_inputs.append({"combination_id": ident, "field": "demands"})
        demands = []
        seen_anchors = set()
        raw_demands = sequence(item["demands"], f"{label}.demands") if not inventory_missing else ()
        for j, raw_demand in enumerate(raw_demands):
            name = f"{label}.demands[{j}]"
            demand = mapping(raw_demand, name)
            demand_keys = {"anchor_id", "tension_lb", "shear_x_lb", "shear_y_lb", "evidence"}
            check_keys(demand, {"anchor_id"}, demand_keys, name)
            anchor_id = text(demand["anchor_id"], f"{name}.anchor_id")
            if anchor_id not in anchors:
                raise InputError(f"{name} refers to unknown anchor {anchor_id!r}")
            if anchor_id in seen_anchors:
                raise InputError(f"{label} has duplicate demand for {anchor_id!r}")
            seen_anchors.add(anchor_id)
            tension = (number(demand["tension_lb"], f"{name}.tension_lb", allow_zero=True)
                       if demand.get("tension_lb") is not None else None)
            shear_x = (_signed_number(demand["shear_x_lb"], f"{name}.shear_x_lb")
                       if demand.get("shear_x_lb") is not None else None)
            shear_y = (_signed_number(demand["shear_y_lb"], f"{name}.shear_y_lb")
                       if demand.get("shear_y_lb") is not None else None)
            for field, value in (("tension_lb", tension), ("shear_x_lb", shear_x), ("shear_y_lb", shear_y)):
                if value is None:
                    missing_inputs.append({"combination_id": ident, "anchor_id": anchor_id, "field": field})
            demand_evidence = (text(demand["evidence"], f"{name}.evidence")
                               if demand.get("evidence") is not None else None)
            if demand_evidence is None:
                missing_inputs.append({"combination_id": ident, "anchor_id": anchor_id, "field": "evidence"})
            shear = math.hypot(shear_x, shear_y) if shear_x is not None and shear_y is not None else None
            if shear is not None and not math.isfinite(shear):
                raise InputError(f"{name} shear resultant is not finite")
            limits = anchors[anchor_id]
            checks = []
            for kind, value in (("tension", tension), ("shear", shear)):
                limit = limits[f"{kind}_capacity_lb"]
                ratio = value / limit if value is not None and limit is not None else None
                if ratio is not None and not math.isfinite(ratio):
                    raise InputError(f"{name} {kind} ratio is not finite")
                status = ("not_evaluated" if value is None or limit is None or
                          demand_evidence is None or limits["evidence"] is None or
                          evidence is None or source is None else
                          "pass" if value <= limit else "fail")
                checks.append({"id": kind, "demand_lb": value, "capacity_lb": limit,
                               "utilization": ratio, "status": status})
            demands.append({
                "anchor_id": anchor_id, "evidence": demand_evidence,
                "capacity_evidence": limits["evidence"], "tension_lb": tension,
                "shear_x_lb": shear_x, "shear_y_lb": shear_y, "shear_resultant_lb": shear,
                "checks": checks, "interaction_status": "not_evaluated",
            })
        missing_anchors = sorted(set(anchors) - seen_anchors)
        missing_inputs.extend({"combination_id": ident, "anchor_id": anchor_id, "field": "demand"}
                              for anchor_id in missing_anchors)
        reports.append({"id": ident, "basis": basis, "evidence": source,
                        "demands": None if inventory_missing else demands,
                        "missing_anchor_demands": missing_anchors})
    if not reports:
        raise InputError("combinations must not be empty")
    return {
        "status": "partial", "connection_id": connection_id, "evidence": evidence,
        "capacity_basis": basis, "anchors": list(anchors.values()), "combinations": reports,
        "missing_inputs": missing_inputs,
        "limitations": (
            "Only supplied individual anchor tension and resultant shear are compared separately with supplied limits. "
            "Demands, distribution, complete simultaneous combinations, limit states and capacities are not derived or verified. "
            "Matching basis labels do not establish compatibility. Tension-shear interaction, anchor group effects, "
            "concrete breakout, edge effects, steel failure, base plate, welds, supporting structure and load paths "
            "are not evaluated. Independent passes do not constitute anchor design or structural approval."
        ),
    }
