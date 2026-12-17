"""Screen a caller-supplied broad-crested overflow and freeboard model."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

from engineering.civil.geotechnical.excavation_uplift import _elevation
from engineering.common.validation import InputError, check_keys, mapping, number, text


def review_spillway(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "crest_elevation_ft", "berm_elevation_ft", "crest_length_ft",
            "weir_coefficient", "required_freeboard_ft", "routed_wsel_ft", "design_flow_cfs"}
    check_keys(data, keys, keys | {"flow_basis", "flow_basis_evidence"}, "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    crest = _elevation(data["crest_elevation_ft"], "crest_elevation_ft")
    berm = _elevation(data["berm_elevation_ft"], "berm_elevation_ft")
    if berm <= crest:
        raise InputError("berm_elevation_ft must exceed crest_elevation_ft")
    length = number(data["crest_length_ft"], "crest_length_ft")
    coefficient = number(data["weir_coefficient"], "weir_coefficient")
    required = number(data["required_freeboard_ft"], "required_freeboard_ft", allow_zero=True)
    wsel = None if data["routed_wsel_ft"] is None else _elevation(data["routed_wsel_ft"], "routed_wsel_ft")
    flow = None if data["design_flow_cfs"] is None else number(data["design_flow_cfs"], "design_flow_cfs", allow_zero=True)
    if ("flow_basis" in data) != ("flow_basis_evidence" in data):
        raise InputError("flow_basis and flow_basis_evidence must be supplied together")
    flow_basis = text(data["flow_basis"], "flow_basis") if "flow_basis" in data else "unknown"
    if flow_basis not in {"spillway_discharge", "basin_inflow", "unknown"}:
        raise InputError("flow_basis must be spillway_discharge, basin_inflow or unknown")
    flow_basis_evidence = (
        text(data["flow_basis_evidence"], "flow_basis_evidence")
        if "flow_basis_evidence" in data else None
    )
    crest_d, berm_d, required_d = Decimal(str(crest)), Decimal(str(berm)), Decimal(str(required))
    separation_d = berm_d - crest_d
    available_d = None if wsel is None else berm_d - Decimal(str(wsel))
    head_d = None if wsel is None else max(Decimal(0), Decimal(str(wsel)) - crest_d)
    separation = float(separation_d)
    available = None if available_d is None else float(available_d)
    head = None if head_d is None else float(head_d)
    try:
        capacity = None if head is None else coefficient * length * head ** 1.5
    except OverflowError as exc:
        raise InputError("spillway capacity must be finite") from exc
    if not all(math.isfinite(value) for value in (separation, *([] if available is None else [available]),
                                                   *([] if capacity is None else [capacity]))):
        raise InputError("spillway results must be finite")
    freeboard = ("inconclusive_no_routed_stage" if available_d is None else
                 "meets_supplied_freeboard" if available_d >= required_d else "below_supplied_freeboard")
    flow_comparison = ("inconclusive" if capacity is None or flow is None else
                       "inconclusive_flow_basis_not_spillway_discharge"
                       if flow_basis != "spillway_discharge" else
                       "meets_supplied_flow_at_stage" if capacity >= flow else "below_supplied_flow_at_stage")
    return {
        "status": "partial", "basis_evidence": evidence, "crest_elevation_ft": crest,
        "berm_elevation_ft": berm, "crest_length_ft": length, "weir_coefficient": coefficient,
        "required_freeboard_ft": required, "routed_wsel_ft": wsel, "design_flow_cfs": flow,
        "flow_basis": flow_basis, "flow_basis_evidence": flow_basis_evidence,
        "crest_to_berm_ft": separation,
        "positive_flow_freeboard_possible": separation_d > required_d,
        "routed_head_ft": head, "available_freeboard_ft": available,
        "freeboard_comparison": freeboard, "conditional_weir_capacity_cfs": capacity,
        "flow_comparison": flow_comparison,
        "limitations": "Uses supplied routed stage and a caller-selected US-customary broad-crested weir "
        "coefficient; capacity assumes the formula is applicable and does not route a hydrograph or "
        "verify tailwater, submergence, approach velocity, blockage, apron, erosion, downstream route, "
        "jurisdiction or source evidence. A comparison assumes the supplied discharge and stage represent the "
        "same event; freeboard feasibility assumes the supplied criterion applies at the spillway flow stage. "
        "A comparison is not a design or approval.",
    }
