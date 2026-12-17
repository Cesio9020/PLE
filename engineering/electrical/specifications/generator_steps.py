"""Screen an explicitly sequenced generator load schedule."""

from __future__ import annotations

import math

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def check_generator_steps(data: object) -> dict:
    data = mapping(data, "input")
    fields = {"basis_evidence", "generator_evidence", "limits_evidence", "alternator_kva",
              "xd2", "rated_power_factor", "standby_kw", "max_dip_pct",
              "max_recovery_s", "loads", "steps"}
    check_keys(data, fields, fields | {"step_order_constraints"}, "input")
    basis = text(data["basis_evidence"], "basis_evidence")
    generator_evidence = text(data["generator_evidence"], "generator_evidence")
    limits_evidence = text(data["limits_evidence"], "limits_evidence")
    kva = number(data["alternator_kva"], "alternator_kva")
    xd2 = number(data["xd2"], "xd2")
    pf = number(data["rated_power_factor"], "rated_power_factor")
    if pf > 1:
        raise InputError("rated_power_factor cannot exceed 1")
    standby_kw = number(data["standby_kw"], "standby_kw")
    dip_limit = number(data["max_dip_pct"], "max_dip_pct")
    recovery_limit = number(data["max_recovery_s"], "max_recovery_s")
    loads = {}
    for index, raw in enumerate(sequence(data["loads"], "loads")):
        label = f"loads[{index}]"
        row = mapping(raw, label)
        keys = {"tag", "starting_kva", "running_kva", "emergency", "evidence"}
        check_keys(row, keys, keys, label)
        tag = text(row["tag"], f"{label}.tag")
        if tag in loads:
            raise InputError(f"duplicate load tag {tag}")
        if type(row["emergency"]) is not bool:
            raise InputError(f"{label}.emergency must be boolean")
        loads[tag] = {
            "starting_kva": number(row["starting_kva"], f"{label}.starting_kva", allow_zero=True),
            "running_kva": number(row["running_kva"], f"{label}.running_kva", allow_zero=True),
            "emergency": row["emergency"], "evidence": text(row["evidence"], f"{label}.evidence"),
        }
    if not loads:
        raise InputError("loads must not be empty")
    steps = sequence(data["steps"], "steps")
    if not steps:
        raise InputError("steps must not be empty")
    seen = set()
    running = 0.0
    results = []
    for index, raw in enumerate(steps):
        tags = [text(tag, f"steps[{index}] tag") for tag in sequence(raw, f"steps[{index}]")]
        if not tags:
            raise InputError(f"steps[{index}] must not be empty")
        for tag in tags:
            if tag not in loads:
                raise InputError(f"unknown load tag {tag}")
            if tag in seen:
                raise InputError(f"load {tag} appears more than once")
            seen.add(tag)
        try:
            start = math.fsum(loads[tag]["starting_kva"] for tag in tags)
            denominator = kva + xd2 * (start + running)
            numerator = 100 * xd2 * start
            if not all(math.isfinite(value) for value in (start, denominator, numerator)):
                raise InputError("step calculation exceeds the supported numeric range")
            dip = numerator / denominator
            step_running = math.fsum(loads[tag]["running_kva"] for tag in tags)
            next_running = math.fsum((running, step_running))
        except OverflowError as exc:
            raise InputError("step calculation exceeds the supported numeric range") from exc
        recovery = 0.6 + 0.08 * dip
        results.append({"step": index + 1, "loads": tags, "step_kva_start": start,
                        "prior_running_kva": running, "voltage_dip_pct": dip,
                        "recovery_s": recovery, "dip_within_limit": dip <= dip_limit,
                        "recovery_within_limit": recovery <= recovery_limit})
        running = next_running
    missing = sorted(set(loads) - seen)
    emergency_missing_first = sorted(tag for tag, row in loads.items()
                                     if row["emergency"] and tag not in results[0]["loads"])
    running_kw = running * pf
    issues = []
    if missing:
        issues.append("load tags omitted from sequence: " + ", ".join(missing))
    if emergency_missing_first:
        issues.append("emergency load tags not in first step: " + ", ".join(emergency_missing_first))
    if running_kw > standby_kw:
        issues.append("total sequenced running kW exceeds standby rating")
    if any(not step["dip_within_limit"] or not step["recovery_within_limit"] for step in results):
        issues.append("one or more steps exceed dip or recovery limits")
    tag_steps = {tag: step["step"] for step in results for tag in step["loads"]}
    order_checks = []
    constraint_ids = set()
    for index, raw in enumerate(sequence(data.get("step_order_constraints", []), "step_order_constraints")):
        label = f"step_order_constraints[{index}]"
        row = mapping(raw, label)
        keys = {"id", "before", "after", "evidence"}
        check_keys(row, keys, keys, label)
        ident = text(row["id"], f"{label}.id")
        if ident in constraint_ids:
            raise InputError(f"{label}.id duplicates another constraint")
        constraint_ids.add(ident)
        groups = {}
        for key in ("before", "after"):
            tags = [text(tag, f"{label}.{key} tag") for tag in sequence(row[key], f"{label}.{key}")]
            if not tags or len(tags) != len(set(tags)):
                raise InputError(f"{label}.{key} must contain distinct load tags")
            if any(tag not in loads for tag in tags):
                raise InputError(f"{label}.{key} contains an unknown load tag")
            groups[key] = tags
        if set(groups["before"]) & set(groups["after"]):
            raise InputError(f"{label} before and after tags must not overlap")
        missing_tags = [tag for tag in groups["before"] + groups["after"] if tag not in tag_steps]
        if missing_tags:
            comparison = "inconclusive"
            issues.append(f"{ident}: step order cannot be checked because load tags are missing")
        elif max(tag_steps[tag] for tag in groups["before"]) < min(tag_steps[tag] for tag in groups["after"]):
            comparison = "ordered"
        else:
            comparison = "not_ordered"
            issues.append(f"{ident}: supplied before loads do not all precede after loads")
        order_checks.append({"id": ident, **groups, "evidence": text(row["evidence"], f"{label}.evidence"),
                             "comparison": comparison, "missing_tags": missing_tags})
    return {"status": "partial", "comparison": "issues_found" if issues else "supplied_sequence_within_limits",
            "basis_evidence": basis, "generator_evidence": generator_evidence, "limits_evidence": limits_evidence,
            "loads": loads, "steps": results, "sequenced_running_kva": running,
            "sequenced_running_kw": running_kw, "step_order_checks": order_checks, "issues": issues,
            "limitations": "Uses the supplied GSB-01 method only; inputs, load inventory, transfer-switch "
            "classification, source applicability and limit values require independent verification. "
            "Ordering checks do not verify elapsed seconds, actual transfer timing or staged-control hardware. "
            "Does not optimize step count, assess engine dynamics, starting time or approve the design."}
