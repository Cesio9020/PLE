"""Screen a caller-supplied broad-crested overflow and freeboard model."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

from engineering.civil.geotechnical.excavation_uplift import _elevation
from engineering.common.partial import MissingInputTracker
from engineering.common.validation import InputError, check_keys, mapping, number, text


def review_spillway(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "crest_elevation_ft", "berm_elevation_ft", "crest_length_ft",
            "weir_coefficient", "required_freeboard_ft", "routed_wsel_ft", "design_flow_cfs"}
    optional = {"crest_length_ft", "weir_coefficient", "required_freeboard_ft", "routed_wsel_ft", "design_flow_cfs"}
    check_keys(data, keys - optional, keys | {"flow_basis", "flow_basis_evidence"}, "input")
    missing_inputs = MissingInputTracker()
    evidence = text(data["basis_evidence"], "basis_evidence")
    crest = _elevation(data["crest_elevation_ft"], "crest_elevation_ft")
    berm = _elevation(data["berm_elevation_ft"], "berm_elevation_ft")
    if berm <= crest:
        raise InputError("berm_elevation_ft must exceed crest_elevation_ft")
    length = missing_inputs.optional_number(
        data, "crest_length_ft", path="crest_length_ft",
        required_for="conditional_weir_capacity_cfs",
    )
    coefficient = missing_inputs.optional_number(
        data, "weir_coefficient", path="weir_coefficient",
        required_for="conditional_weir_capacity_cfs",
    )
    required = missing_inputs.optional_number(
        data, "required_freeboard_ft", path="required_freeboard_ft",
        required_for="freeboard_comparison", allow_zero=True,
    )
    wsel_missing = missing_inputs.is_missing(
        data, "routed_wsel_ft", path="routed_wsel_ft",
        required_for="routed_head_ft_and_available_freeboard_ft",
    )
    wsel = None if wsel_missing else _elevation(data["routed_wsel_ft"], "routed_wsel_ft")
    flow = missing_inputs.optional_number(
        data, "design_flow_cfs", path="design_flow_cfs",
        required_for="flow_comparison", allow_zero=True,
    )
    basis_group_supplied = "flow_basis" in data or "flow_basis_evidence" in data
    if basis_group_supplied:
        basis_missing = missing_inputs.is_missing(
            data, "flow_basis", path="flow_basis", required_for="flow_comparison",
        )
        flow_basis_evidence_missing = missing_inputs.is_missing(
            data, "flow_basis_evidence", path="flow_basis_evidence",
            required_for="flow_comparison",
        )
    else:
        basis_missing = True
        flow_basis_evidence_missing = True
    flow_basis = (
        "unknown" if basis_missing else text(data["flow_basis"], "flow_basis")
    )
    if flow_basis not in {"spillway_discharge", "basin_inflow", "unknown"}:
        raise InputError("flow_basis must be spillway_discharge, basin_inflow or unknown")
    flow_basis_evidence = (
        None if flow_basis_evidence_missing else text(data["flow_basis_evidence"], "flow_basis_evidence")
    )
    crest_d, berm_d = Decimal(str(crest)), Decimal(str(berm))
    required_d = Decimal(str(required)) if required is not None else None
    separation_d = berm_d - crest_d
    available_d = None if wsel is None else berm_d - Decimal(str(wsel))
    head_d = None if wsel is None else max(Decimal(0), Decimal(str(wsel)) - crest_d)
    separation = float(separation_d)
    available = None if available_d is None else float(available_d)
    head = None if head_d is None else float(head_d)
    try:
        capacity = (coefficient * length * head ** 1.5
                    if head is not None and coefficient is not None and length is not None else None)
    except OverflowError as exc:
        raise InputError("spillway capacity must be finite") from exc
    if not all(math.isfinite(value) for value in (separation, *([] if available is None else [available]),
                                                   *([] if capacity is None else [capacity]))):
        raise InputError("spillway results must be finite")
    freeboard = ("inconclusive_no_routed_stage" if available_d is None else
                 "inconclusive_missing_freeboard_requirement" if required_d is None else
                 "meets_supplied_freeboard" if available_d >= required_d else "below_supplied_freeboard")
    flow_comparison = (
        "inconclusive" if capacity is None or flow is None else
        "inconclusive_flow_basis_not_spillway_discharge"
        if flow_basis != "spillway_discharge" else
        "inconclusive_missing_flow_basis_evidence" if flow_basis_evidence is None else
        "meets_supplied_flow_at_stage" if capacity >= flow else "below_supplied_flow_at_stage"
    )
    return {
        "status": "partial", "basis_evidence": evidence, "crest_elevation_ft": crest,
        "missing_inputs": missing_inputs.records,
        "berm_elevation_ft": berm, "crest_length_ft": length, "weir_coefficient": coefficient,
        "required_freeboard_ft": required, "routed_wsel_ft": wsel, "design_flow_cfs": flow,
        "flow_basis": flow_basis, "flow_basis_evidence": flow_basis_evidence,
        "crest_to_berm_ft": separation,
        "positive_flow_freeboard_possible": separation_d > required_d if required_d is not None else None,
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
