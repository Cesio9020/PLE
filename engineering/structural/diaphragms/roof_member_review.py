"""Review selected roof-model member forces against supplied capacities."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def review_roof_member_forces(data: object, model: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"evidence", "model_path", "groups"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["evidence"], "evidence")
    model_path = text(data["model_path"], "model_path")
    model = mapping(model, "model")
    opening = mapping(model.get("opening_review"), "model.opening_review")
    opening_status = text(opening.get("status"), "model.opening_review.status")
    if opening_status not in {"not_checked", "review_required", "no_conflicts_detected"}:
        raise InputError("model.opening_review.status is not recognized")
    conflicts = sequence(opening.get("conflicts"), "model.opening_review.conflicts")
    if conflicts and opening_status != "review_required":
        raise InputError("model.opening_review.status conflicts with its reported conflicts")

    cases: dict[str, tuple[str, bool, dict[str, float]]] = {}
    raw_cases = sequence(model.get("load_cases"), "model.load_cases")
    if not 1 <= len(raw_cases) <= 100:
        raise InputError("model.load_cases must contain 1 to 100 cases")
    for i, raw in enumerate(raw_cases):
        label = f"model.load_cases[{i}]"
        case = mapping(raw, label)
        name = text(case.get("name"), f"{label}.name")
        if name in cases:
            raise InputError(f"{label}.name duplicates another case")
        status = text(case.get("load_path_status"), f"{label}.load_path_status")
        if status not in {"review_required", "within_2_percent_screen"}:
            raise InputError(f"{label}.load_path_status is not recognized")
        regularization = number(case.get("regularization_fraction_of_applied_force"),
                                f"{label}.regularization_fraction_of_applied_force", allow_zero=True)
        unsupported = sequence(case.get("unsupported_loaded_dofs"), f"{label}.unsupported_loaded_dofs")
        needs_review = status == "review_required" or regularization > 0.02 or bool(unsupported)
        forces: dict[str, float] = {}
        bars = sequence(case.get("bar_axial_forces"), f"{label}.bar_axial_forces")
        if len(bars) > 20000:
            raise InputError(f"{label}.bar_axial_forces exceeds the supported size")
        for j, raw_bar in enumerate(bars):
            bar_label = f"{label}.bar_axial_forces[{j}]"
            bar = mapping(raw_bar, bar_label)
            ident = text(bar.get("id"), f"{bar_label}.id")
            if ident in forces:
                raise InputError(f"{bar_label}.id duplicates another bar")
            forces[ident] = signed_number(bar.get("axial_force_kip"), f"{bar_label}.axial_force_kip")
        cases[name] = (status, needs_review, forces)

    raw_groups = sequence(data["groups"], "groups")
    if not 1 <= len(raw_groups) <= 100:
        raise InputError("groups must contain 1 to 100 entries")
    group_ids: set[str] = set()
    groups = []
    for i, raw in enumerate(raw_groups):
        label = f"groups[{i}]"
        group = mapping(raw, label)
        fields = {"id", "bar_ids", "force_mode", "member_capacity_kip", "splice_capacity_kip",
                  "capacity_evidence", "case_factors"}
        check_keys(group, fields, fields, label)
        ident = text(group["id"], f"{label}.id")
        if ident in group_ids:
            raise InputError(f"{label}.id duplicates another group")
        group_ids.add(ident)
        bars = [text(value, f"{label}.bar_ids") for value in sequence(group["bar_ids"], f"{label}.bar_ids")]
        if not 1 <= len(bars) <= 20000 or len(bars) != len(set(bars)):
            raise InputError(f"{label}.bar_ids must be nonempty and unique")
        mode = text(group["force_mode"], f"{label}.force_mode")
        if mode not in {"tension", "compression", "absolute"}:
            raise InputError(f"{label}.force_mode must be tension, compression or absolute")
        member_capacity = number(group["member_capacity_kip"], f"{label}.member_capacity_kip")
        splice_capacity = number(group["splice_capacity_kip"], f"{label}.splice_capacity_kip")
        capacity_evidence = text(group["capacity_evidence"], f"{label}.capacity_evidence")
        factors = sequence(group["case_factors"], f"{label}.case_factors")
        if not 1 <= len(factors) <= 100:
            raise InputError(f"{label}.case_factors must contain 1 to 100 cases")
        seen_cases: set[str] = set()
        checks = []
        for j, raw_factor in enumerate(factors):
            factor_label = f"{label}.case_factors[{j}]"
            entry = mapping(raw_factor, factor_label)
            factor_fields = {"case_name", "factor", "evidence"}
            check_keys(entry, factor_fields, factor_fields, factor_label)
            case_name = text(entry["case_name"], f"{factor_label}.case_name")
            if case_name in seen_cases:
                raise InputError(f"{factor_label}.case_name duplicates another selection")
            seen_cases.add(case_name)
            if case_name not in cases:
                raise InputError(f"{factor_label}.case_name is absent from the model report")
            factor = number(entry["factor"], f"{factor_label}.factor")
            factor_evidence = text(entry["evidence"], f"{factor_label}.evidence")
            status, needs_review, forces = cases[case_name]
            missing = [bar for bar in bars if bar not in forces]
            if missing:
                raise InputError(f"{factor_label}: model is missing selected bars: {', '.join(missing)}")
            values = {bar: (abs(forces[bar]) if mode == "absolute" else
                            max(forces[bar], 0) if mode == "tension" else max(-forces[bar], 0))
                      for bar in bars}
            raw_demand = max(values.values())
            demand = raw_demand * factor
            if not math.isfinite(demand):
                raise InputError(f"{factor_label}: factored force exceeds the supported range")
            member_check = "meets_supplied_capacity" if demand <= member_capacity else "exceeds_supplied_capacity"
            splice_check = "meets_supplied_capacity" if demand <= splice_capacity else "exceeds_supplied_capacity"
            review_required = needs_review or opening_status == "review_required"
            checks.append({
                "case_name": case_name, "load_path_status": status,
                "factor": factor, "factor_evidence": factor_evidence,
                "raw_demand_kip": raw_demand, "factored_demand_kip": demand,
                "governing_bars": [bar for bar in bars if values[bar] == raw_demand],
                "member_arithmetic": member_check, "splice_arithmetic": splice_check,
                "comparison": ("inconclusive_model_review_required" if review_required else
                               "exceeds_supplied_capacity" if "exceeds_supplied_capacity" in
                               (member_check, splice_check) else "meets_supplied_capacities"),
            })
        groups.append({
            "id": ident, "bar_ids": bars, "force_mode": mode, "member_capacity_kip": member_capacity,
            "splice_capacity_kip": splice_capacity, "capacity_evidence": capacity_evidence,
            "checks": checks,
        })
    return {
        "status": "partial", "evidence": evidence, "model_path": model_path,
        "opening_review_status": opening_status, "groups": groups,
        "limitations": "Compares only caller-selected bar forces, case factors and supplied capacities. "
        "Positive model force is treated as tension. Member and splice capacities must be applicable "
        "to the selected force mode, limit state and design basis. The report, load cases, factors, "
        "bar grouping, opening interpretation, capacities and source claims are not independently verified. "
        "An unchecked opening review, a screened load path or a passing comparison does not establish "
        "model validity, stability, full connection design or structural compliance.",
    }
