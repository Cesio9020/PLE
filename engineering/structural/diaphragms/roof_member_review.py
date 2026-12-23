"""Review selected roof-model member forces against supplied capacities."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def review_roof_member_forces(data: object, model: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"evidence", "model_path", "groups"}
    check_keys(data, {"model_path", "groups"}, keys, "input")
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    missing_inputs = ["evidence"] if evidence is None else []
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
        capacity_fields = {"member_capacity_kip", "splice_capacity_kip"}
        check_keys(group, fields - capacity_fields - {"capacity_evidence"}, fields, label)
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
        member_capacity = (number(group["member_capacity_kip"], f"{label}.member_capacity_kip")
                           if group.get("member_capacity_kip") is not None else None)
        splice_capacity = (number(group["splice_capacity_kip"], f"{label}.splice_capacity_kip")
                           if group.get("splice_capacity_kip") is not None else None)
        missing_capacities = sorted(key for key in capacity_fields if group.get(key) is None)
        capacity_evidence = (text(group["capacity_evidence"], f"{label}.capacity_evidence")
                             if group.get("capacity_evidence") is not None else None)
        group_missing = missing_capacities + (["capacity_evidence"] if capacity_evidence is None else [])
        factors = sequence(group["case_factors"], f"{label}.case_factors")
        if not 1 <= len(factors) <= 100:
            raise InputError(f"{label}.case_factors must contain 1 to 100 cases")
        seen_cases: set[str] = set()
        checks = []
        for j, raw_factor in enumerate(factors):
            factor_label = f"{label}.case_factors[{j}]"
            entry = mapping(raw_factor, factor_label)
            factor_fields = {"case_name", "factor", "evidence"}
            check_keys(entry, {"case_name"}, factor_fields, factor_label)
            case_name = text(entry["case_name"], f"{factor_label}.case_name")
            if case_name in seen_cases:
                raise InputError(f"{factor_label}.case_name duplicates another selection")
            seen_cases.add(case_name)
            if case_name not in cases:
                raise InputError(f"{factor_label}.case_name is absent from the model report")
            factor = number(entry["factor"], f"{factor_label}.factor") if entry.get("factor") is not None else None
            factor_evidence = (text(entry["evidence"], f"{factor_label}.evidence")
                               if entry.get("evidence") is not None else None)
            factor_missing = [key for key in ("factor", "evidence") if entry.get(key) is None]
            status, needs_review, forces = cases[case_name]
            missing_bars = [bar for bar in bars if bar not in forces]
            values = {bar: (abs(forces[bar]) if mode == "absolute" else
                            max(forces[bar], 0) if mode == "tension" else max(-forces[bar], 0))
                      for bar in bars if bar in forces}
            known_bar_demand = max(values.values(), default=None)
            raw_demand = None if missing_bars else known_bar_demand
            known_factored_demand = (
                known_bar_demand * factor
                if known_bar_demand is not None and factor is not None else None
            )
            demand = (
                raw_demand * factor
                if raw_demand is not None and factor is not None else None
            )
            if any(value is not None and not math.isfinite(value) for value in (demand, known_factored_demand)):
                raise InputError(f"{factor_label}: factored force exceeds the supported range")
            missing_evidence = evidence is None or capacity_evidence is None or factor_evidence is None
            def capacity_check(capacity: float | None) -> str:
                if (known_factored_demand is not None and capacity is not None
                        and not missing_evidence and known_factored_demand > capacity):
                    return "exceeds_supplied_capacity"
                if demand is None or capacity is None or missing_evidence:
                    return "not_evaluated"
                return "meets_supplied_capacity" if demand <= capacity else "exceeds_supplied_capacity"

            member_check = capacity_check(member_capacity)
            splice_check = capacity_check(splice_capacity)
            review_required = needs_review or opening_status == "review_required"
            checks.append({
                "case_name": case_name, "load_path_status": status,
                "factor": factor, "factor_evidence": factor_evidence, "missing_inputs": factor_missing,
                "raw_demand_kip": raw_demand, "factored_demand_kip": demand,
                "known_bar_demand_lower_bound_kip": known_bar_demand,
                "known_factored_demand_lower_bound_kip": known_factored_demand,
                "missing_bar_ids": missing_bars,
                "governing_bars": (
                    [bar for bar in bars if values[bar] == raw_demand] if not missing_bars else None
                ),
                "known_demand_governing_bars": (
                    [bar for bar in bars if bar in values and values[bar] == known_bar_demand]
                    if known_bar_demand is not None else []
                ),
                "member_arithmetic": member_check, "splice_arithmetic": splice_check,
                "comparison": ("inconclusive_model_review_required" if review_required else
                               "inconclusive_missing_evidence" if missing_evidence else
                               "inconclusive_missing_factor" if factor is None else
                               "exceeds_supplied_capacity" if "exceeds_supplied_capacity" in
                               (member_check, splice_check) else
                               "inconclusive_missing_model_bars" if missing_bars else
                               "inconclusive_missing_capacity" if missing_capacities else
                               "meets_supplied_capacities"),
            })
        groups.append({
            "id": ident, "bar_ids": bars, "force_mode": mode, "member_capacity_kip": member_capacity,
            "splice_capacity_kip": splice_capacity, "capacity_evidence": capacity_evidence,
            "missing_inputs": group_missing, "checks": checks,
        })
    return {
        "status": "partial", "evidence": evidence, "missing_inputs": missing_inputs, "model_path": model_path,
        "opening_review_status": opening_status, "groups": groups,
        "limitations": "Compares only caller-selected bar forces, case factors and supplied capacities. "
        "Positive model force is treated as tension. Member and splice capacities must be applicable "
        "to the selected force mode, limit state and design basis. The report, load cases, factors, "
        "bar grouping, opening interpretation, capacities and source claims are not independently verified. "
        "A selected bar omitted from one model case leaves complete demand and pass comparisons unavailable; "
        "a known lower-bound exceedance is retained but does not establish a pass. "
        "An unchecked opening review, a screened load path or a passing comparison does not establish "
        "model validity, stability, full connection design or structural compliance.",
    }
