"""Screen supplied panel connection details against supplied ASD criteria."""

from __future__ import annotations

from typing import Any

from engineering.structural.diaphragms.diaphragm import _finite, _signed_number
from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _integer, _mapping, _nonempty_text, _positive_number, _sequence,
)


def check_panel_connections(data: object) -> dict[str, Any]:
    data = _mapping(data, "input")
    keys = {"panel_id", "geometry", "criteria", "embeds", "tie_down", "load_cases"}
    _check_keys(data, keys, keys, "input")
    panel_id = _nonempty_text(data["panel_id"], "panel_id")
    missing_inputs: list[str] = []
    geometry = _mapping(data["geometry"], "geometry")
    geometry_keys = {"length_ft", "thickness_in", "top_ft", "deck_ft", "evidence"}
    _check_keys(geometry, geometry_keys - {"evidence"}, geometry_keys, "geometry")
    length = _positive_number(geometry["length_ft"], "geometry.length_ft")
    thickness = _positive_number(geometry["thickness_in"], "geometry.thickness_in")
    top = _positive_number(geometry["top_ft"], "geometry.top_ft")
    deck = _positive_number(geometry["deck_ft"], "geometry.deck_ft")
    if top < deck:
        raise InputError("geometry.top_ft must not be below geometry.deck_ft")
    geometry_evidence = (_nonempty_text(geometry["evidence"], "geometry.evidence")
                         if geometry.get("evidence") is not None else None)
    if geometry_evidence is None:
        missing_inputs.append("geometry.evidence")

    criteria = _mapping(data["criteria"], "criteria")
    criteria_keys = {"basis", "embed_capacity_kip", "max_embed_spacing_ft", "minimum_embeds",
                     "base_capacity_kip_per_ft", "tie_down_capacity_kip",
                     "unit_weight_kip_per_ft3", "dead_load_factor", "evidence"}
    _check_keys(criteria, {"basis"}, criteria_keys, "criteria")
    missing_inputs.extend(f"criteria.{key}" for key in (
        "embed_capacity_kip", "max_embed_spacing_ft", "minimum_embeds", "base_capacity_kip_per_ft",
        "tie_down_capacity_kip", "unit_weight_kip_per_ft3", "dead_load_factor",
    ) if criteria.get(key) is None)
    basis = _nonempty_text(criteria["basis"], "criteria.basis")
    if basis != "ASD":
        raise InputError("criteria.basis must be ASD")
    embed_capacity = (_positive_number(criteria["embed_capacity_kip"], "criteria.embed_capacity_kip")
                      if criteria.get("embed_capacity_kip") is not None else None)
    spacing_limit = (_positive_number(criteria["max_embed_spacing_ft"], "criteria.max_embed_spacing_ft")
                     if criteria.get("max_embed_spacing_ft") is not None else None)
    minimum = _integer(criteria["minimum_embeds"], "criteria.minimum_embeds") if criteria.get("minimum_embeds") is not None else None
    if minimum is not None and not 2 <= minimum <= 10000:
        raise InputError("criteria.minimum_embeds must be between 2 and 10000")
    base_per_ft = (_positive_number(criteria["base_capacity_kip_per_ft"], "criteria.base_capacity_kip_per_ft")
                   if criteria.get("base_capacity_kip_per_ft") is not None else None)
    tie_capacity = (_positive_number(criteria["tie_down_capacity_kip"], "criteria.tie_down_capacity_kip")
                    if criteria.get("tie_down_capacity_kip") is not None else None)
    density = (_positive_number(criteria["unit_weight_kip_per_ft3"], "criteria.unit_weight_kip_per_ft3")
               if criteria.get("unit_weight_kip_per_ft3") is not None else None)
    dead_factor = (_positive_number(criteria["dead_load_factor"], "criteria.dead_load_factor")
                   if criteria.get("dead_load_factor") is not None else None)
    criteria_evidence = (_nonempty_text(criteria["evidence"], "criteria.evidence")
                         if criteria.get("evidence") is not None else None)
    if criteria_evidence is None:
        missing_inputs.append("criteria.evidence")

    embeds = _mapping(data["embeds"], "embeds")
    _check_keys(embeds, set(), {"locations_ft", "evidence"}, "embeds")
    locations = None
    spacing = None
    if embeds.get("locations_ft") is not None:
        locations = [_positive_number(value, "embed location", allow_zero=True)
                     for value in _sequence(embeds["locations_ft"], "embeds.locations_ft")]
        if len(locations) > 10000 or len(locations) != len(set(locations)):
            raise InputError("embed locations must be distinct and contain at most 10000 entries")
        if any(value > length for value in locations):
            raise InputError("embed locations must lie on the panel")
        locations.sort()
        spacing = max((b - a for a, b in zip(locations, locations[1:])), default=None)
    else:
        missing_inputs.append("embeds.locations_ft")
    embed_evidence = _nonempty_text(embeds["evidence"], "embeds.evidence") if embeds.get("evidence") is not None else None
    if embed_evidence is None:
        missing_inputs.append("embeds.evidence")

    tie = _mapping(data["tie_down"], "tie_down")
    _check_keys(tie, set(), {"pair_provided", "evidence"}, "tie_down")
    if tie.get("pair_provided") is not None and not isinstance(tie["pair_provided"], bool):
        raise InputError("tie_down.pair_provided must be a boolean or null")
    tie_provided = tie.get("pair_provided")
    if tie_provided is None:
        missing_inputs.append("tie_down.pair_provided")
    tie_evidence = _nonempty_text(tie["evidence"], "tie_down.evidence") if tie.get("evidence") is not None else None
    if tie_evidence is None:
        missing_inputs.append("tie_down.evidence")

    weight = _finite(length * (thickness / 12) * top * density, "gross panel weight") if density is not None else None
    restoring = (_finite(dead_factor * weight * length / 2, "panel restoring moment")
                 if dead_factor is not None and weight is not None else None)
    base_capacity = _finite(base_per_ft * length, "panel base capacity") if base_per_ft is not None else None
    group_capacity = (
        _finite(embed_capacity * len(locations), "embed group capacity")
        if locations is not None and embed_capacity is not None else None
    )
    tie_moment = (
        _finite(tie_capacity * length, "tie-down resisting moment") if tie_provided and tie_capacity is not None
        else 0.0 if tie_provided is False else None
    )
    available_moment = (_finite(restoring + tie_moment, "available resisting moment")
                        if restoring is not None and tie_moment is not None else None)
    cases = []
    seen = set()
    for index, raw in enumerate(_sequence(data["load_cases"], "load_cases")):
        label = f"load_cases[{index}]"
        case = _mapping(raw, label)
        fields = {"id", "basis", "panel_shear_kip", "evidence"}
        _check_keys(case, {"id", "basis"}, fields, label)
        case_id = _nonempty_text(case["id"], f"{label}.id")
        if case_id in seen:
            raise InputError(f"duplicate load case {case_id!r}")
        seen.add(case_id)
        if _nonempty_text(case["basis"], f"{label}.basis") != basis:
            raise InputError(f"{label}.basis must match criteria.basis")
        if case.get("panel_shear_kip") is None:
            missing_inputs.append(f"{label}.panel_shear_kip")
        case_evidence = _nonempty_text(case["evidence"], f"{label}.evidence") if case.get("evidence") is not None else None
        if case_evidence is None:
            missing_inputs.append(f"{label}.evidence")
        shear = (_signed_number(case["panel_shear_kip"], f"{label}.panel_shear_kip")
                 if case.get("panel_shear_kip") is not None else None)
        demand = abs(shear) if shear is not None else None
        overturning = _finite(demand * deck, f"{label} overturning moment") if demand is not None else None
        required_uplift = (_finite(max(0.0, overturning - restoring) / length, f"{label} required uplift")
                           if overturning is not None and restoring is not None else None)
        common_evidence = geometry_evidence is not None and criteria_evidence is not None and case_evidence is not None
        cases.append({
            "id": case_id, "basis": basis, "evidence": case_evidence,
            "panel_shear_kip": shear,
            "embed_group": {"demand_kip": demand, "capacity_kip": group_capacity,
                            "status": "not_evaluated" if (group_capacity is None or demand is None
                                                            or not common_evidence or embed_evidence is None) else (
                                "pass" if demand <= group_capacity else "fail")},
            "base_shear": {"demand_kip": demand, "capacity_kip": base_capacity,
                           "status": "not_evaluated" if demand is None or base_capacity is None or not common_evidence else (
                               "pass" if demand <= base_capacity else "fail")},
            "stability": {"overturning_kip_ft": overturning, "restoring_kip_ft": restoring,
                          "tie_down_moment_kip_ft": tie_moment, "capacity_kip_ft": available_moment,
                          "without_tie_down_status": "not_evaluated" if (overturning is None or restoring is None
                                                                           or not common_evidence) else (
                              "pass" if overturning <= restoring else "fail"),
                          "required_tie_down_uplift_kip": required_uplift,
                          "hypothetical_pair_uplift_capacity_kip": tie_capacity,
                          "hypothetical_pair_status": "not_evaluated" if (required_uplift is None or tie_capacity is None
                                                                           or not common_evidence) else (
                              "pass" if required_uplift <= tie_capacity else "fail"),
                          "status": "not_evaluated" if (available_moment is None or overturning is None
                                                          or not common_evidence or tie_evidence is None) else (
                              "pass" if overturning <= available_moment else "fail")},
        })
    if not cases:
        raise InputError("load_cases must not be empty")
    return {
        "status": "partial", "missing_inputs": missing_inputs, "panel_id": panel_id, "basis": basis,
        "geometry_evidence": geometry_evidence, "criteria_evidence": criteria_evidence,
        "geometry": {"length_ft": length, "thickness_in": thickness, "top_ft": top, "deck_ft": deck},
        "criteria": {"embed_capacity_kip": embed_capacity, "max_embed_spacing_ft": spacing_limit,
                     "minimum_embeds": minimum, "base_capacity_kip_per_ft": base_per_ft,
                     "tie_down_capacity_kip": tie_capacity, "unit_weight_kip_per_ft3": density,
                     "dead_load_factor": dead_factor},
        "gross_weight_kip": weight, "embed_evidence": embed_evidence,
        "embed_count": len(locations) if locations is not None else None, "embed_locations_ft": locations,
        "minimum_embed_count": minimum,
        "minimum_count_status": "not_evaluated" if (locations is None or minimum is None
                                                      or criteria_evidence is None or embed_evidence is None) else (
            "pass" if len(locations) >= minimum else "fail"),
        "max_consecutive_embed_spacing_ft": spacing,
        "consecutive_spacing_status": "not_evaluated" if (spacing is None or spacing_limit is None
                                                             or criteria_evidence is None or embed_evidence is None) else (
            "pass" if spacing <= spacing_limit else "fail"
        ),
        "tie_down_pair_provided": tie_provided, "tie_down_evidence": tie_evidence,
        "load_cases": cases,
        "limitations": (
            "Uses caller-supplied geometry, ASD panel shears, connection capacities and criteria without verification. "
            "Unknown embed layouts and tie-down provision are not evaluated. "
            "The hypothetical tie-down comparison assumes the supplied uplift capacity acts over the panel length; "
            "it does not establish that a pair is selected, installed, or adequate in other failure modes. "
            "Embed spacing covers consecutive listed locations only; edge distances and end coverage are not assessed. "
            "The supplied tie-down pair must be appropriate and provided at both panel ends. "
            "Aggregate embed resistance does not verify force distribution, local welds, individual embeds, concrete "
            "failure or construction details. Panel geometry, loading, supporting foundation, out-of-plane behavior, "
            "all required cases and engineering adequacy need independent review. This is not a complete design."
        ),
    }
