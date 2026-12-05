"""Partial one-story seismic weight and diaphragm force-term calculation."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def calculate_one_story_seismic_loads(data: object) -> dict[str, Any]:
    """Calculate force terms from supplied weights and a supplied response coefficient."""
    data = mapping(data, "input")
    keys = {"project_id", "evidence", "coefficient_evidence", "cs", "sds", "ie", "weights"}
    check_keys(data, keys, keys, "input")
    project = text(data["project_id"], "project_id")
    evidence = text(data["evidence"], "evidence")
    coefficient_evidence = text(data["coefficient_evidence"], "coefficient_evidence")
    cs = number(data["cs"], "cs")
    sds = number(data["sds"], "sds")
    ie = number(data["ie"], "ie")
    entries = []
    seen = set()
    for index, value in enumerate(sequence(data["weights"], "weights")):
        label = f"weights[{index}]"
        item = mapping(value, label)
        fields = {"id", "weight_kip", "role", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"duplicate weight id: {ident}")
        seen.add(ident)
        role = text(item["role"], f"{label}.role")
        if role not in {"roof", "wall_x", "wall_y"}:
            raise InputError(f"{label}.role must be roof, wall_x or wall_y")
        entries.append({
            "id": ident, "weight_kip": number(item["weight_kip"], f"{label}.weight_kip"),
            "role": role, "evidence": text(item["evidence"], f"{label}.evidence"),
        })
    if {item["role"] for item in entries} != {"roof", "wall_x", "wall_y"}:
        raise InputError("weights must include roof, wall_x and wall_y entries")
    totals = {
        role: number(sum(item["weight_kip"] for item in entries if item["role"] == role),
                     f"{role} total", allow_zero=True)
        for role in ("roof", "wall_x", "wall_y")
    }
    weight = number(sum(totals.values()), "total weight")
    base_shear = number(cs * weight, "base shear")
    directions = {}
    for axis, perpendicular in (("x", "wall_y"), ("y", "wall_x")):
        tributary = number(totals["roof"] + totals[perpendicular], f"{axis} tributary weight")
        terms = {
            "eq_12_10_1_kip": cs * tributary,
            "eq_12_10_2_spectral_term_kip": 0.2 * sds * ie * tributary,
            "eq_12_10_3_spectral_term_kip": 0.4 * sds * ie * tributary,
        }
        directions[axis] = {
            "diaphragm_tributary_weight_kip": tributary,
            "parallel_wall_weight_kip": totals[f"wall_{axis}"],
            "force_terms": {key: number(value, f"{axis} {key}") for key, value in terms.items()},
        }
    return {
        "status": "partial", "project_id": project, "evidence": evidence,
        "coefficient_evidence": coefficient_evidence, "cs": cs, "sds": sds, "ie": ie,
        "weights": entries, "weight_totals_kip": totals, "total_weight_kip": weight,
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
