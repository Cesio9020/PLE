"""Partial one-story seismic weight and diaphragm force-term calculation."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def calculate_one_story_seismic_loads(data: object) -> dict[str, Any]:
    """Calculate force terms from supplied weights and a supplied response coefficient."""
    data = mapping(data, "input")
    keys = {"project_id", "evidence", "coefficient_evidence", "cs", "sds", "ie", "weights"}
    check_keys(data, keys - {"cs", "sds", "ie"}, keys, "input")
    project = text(data["project_id"], "project_id")
    evidence = text(data["evidence"], "evidence")
    coefficient_evidence = text(data["coefficient_evidence"], "coefficient_evidence")
    missing_inputs = [key for key in ("cs", "sds", "ie") if data.get(key) is None]
    cs = number(data["cs"], "cs") if data.get("cs") is not None else None
    sds = number(data["sds"], "sds") if data.get("sds") is not None else None
    ie = number(data["ie"], "ie") if data.get("ie") is not None else None
    entries = []
    seen = set()
    for index, value in enumerate(sequence(data["weights"], "weights")):
        label = f"weights[{index}]"
        item = mapping(value, label)
        fields = {"id", "weight_kip", "role", "evidence"}
        check_keys(item, fields - {"weight_kip"}, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"duplicate weight id: {ident}")
        seen.add(ident)
        role = text(item["role"], f"{label}.role")
        if role not in {"roof", "wall_x", "wall_y"}:
            raise InputError(f"{label}.role must be roof, wall_x or wall_y")
        if item.get("weight_kip") is None:
            missing_inputs.append(f"{label}.weight_kip")
        entries.append({
            "id": ident, "weight_kip": (number(item["weight_kip"], f"{label}.weight_kip")
                                         if item.get("weight_kip") is not None else None),
            "role": role, "evidence": text(item["evidence"], f"{label}.evidence"),
        })
    roles = ("roof", "wall_x", "wall_y")
    supplied_roles = {item["role"] for item in entries}
    missing_inputs.extend(f"weights.role.{role}" for role in roles if role not in supplied_roles)
    known_subtotals = {
        role: number(sum(item["weight_kip"] for item in entries
                         if item["role"] == role and item["weight_kip"] is not None),
                     f"{role} known subtotal", allow_zero=True) if role in supplied_roles else None
        for role in roles
    }
    totals = {
        role: None if role not in supplied_roles or any(
            item["role"] == role and item["weight_kip"] is None for item in entries)
        else known_subtotals[role]
        for role in roles
    }
    weight = (number(sum(value for value in totals.values() if value is not None), "total weight")
              if all(value is not None for value in totals.values()) else None)
    base_shear = number(cs * weight, "base shear") if cs is not None and weight is not None else None
    directions = {}
    for axis, perpendicular in (("x", "wall_y"), ("y", "wall_x")):
        roof_weight, wall_weight = totals["roof"], totals[perpendicular]
        tributary = (number(roof_weight + wall_weight, f"{axis} tributary weight")
                     if roof_weight is not None and wall_weight is not None else None)
        terms = {
            "eq_12_10_1_kip": (number(cs * tributary, f"{axis} eq_12_10_1_kip")
                               if cs is not None and tributary is not None else None),
            "eq_12_10_2_spectral_term_kip": (
                number(0.2 * sds * ie * tributary, f"{axis} eq_12_10_2_spectral_term_kip")
                if sds is not None and ie is not None and tributary is not None else None),
            "eq_12_10_3_spectral_term_kip": (
                number(0.4 * sds * ie * tributary, f"{axis} eq_12_10_3_spectral_term_kip")
                if sds is not None and ie is not None and tributary is not None else None),
        }
        directions[axis] = {
            "diaphragm_tributary_weight_kip": tributary,
            "parallel_wall_weight_kip": totals[f"wall_{axis}"],
            "force_terms": terms,
        }
    return {
        "status": "partial", "missing_inputs": missing_inputs, "project_id": project, "evidence": evidence,
        "coefficient_evidence": coefficient_evidence, "cs": cs, "sds": sds, "ie": ie,
        "weights": entries, "known_weight_subtotals_kip": known_subtotals,
        "weight_totals_kip": totals, "total_weight_kip": weight,
        "base_shear_kip": base_shear, "directions": directions,
        "limitations": (
            "One-story arithmetic only, assuming all effective seismic weight is assigned to the "
            "roof level: weights are caller-supplied roof-tributary values and Cs is "
            "a caller-supplied final coefficient. This does not derive or validate wall tributary "
            "weights, hazard, Cs, period, code applicability, SFRS selection, stages or mass inventories. "
            "Force terms are not a selected design force: the Fx lower-bound wording and its interaction "
            "with the upper limit must be resolved for the project; transfer forces are omitted. "
            "Does not distribute wall forces, apply torsion, combinations or ASD factors, "
            "check capacities or establish design compliance."
        ),
    }
