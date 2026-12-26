"""Screen an explicitly sequenced generator load schedule."""

from __future__ import annotations

import math

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def check_generator_steps(data: object) -> dict:
    data = mapping(data, "input")
    fields = {"basis_evidence", "generator_evidence", "limits_evidence", "alternator_kva",
              "xd2", "rated_power_factor", "standby_kw", "max_dip_pct",
              "max_recovery_s", "recovery_model", "emergency_in_first_step", "loads", "steps"}
    optional = {"alternator_kva", "xd2", "rated_power_factor", "standby_kw", "max_dip_pct", "max_recovery_s",
                "generator_evidence", "limits_evidence", "recovery_model", "emergency_in_first_step"}
    check_keys(data, fields - optional, fields | {"step_order_constraints"}, "input")
    missing_inputs = sorted(field for field in optional if data.get(field) is None)
    basis = text(data["basis_evidence"], "basis_evidence")
    generator_evidence = (text(data["generator_evidence"], "generator_evidence")
                          if data.get("generator_evidence") is not None else None)
    limits_evidence = (text(data["limits_evidence"], "limits_evidence")
                       if data.get("limits_evidence") is not None else None)
    kva = number(data["alternator_kva"], "alternator_kva") if data.get("alternator_kva") is not None else None
    xd2 = number(data["xd2"], "xd2") if data.get("xd2") is not None else None
    pf = number(data["rated_power_factor"], "rated_power_factor") if data.get("rated_power_factor") is not None else None
    if pf is not None and pf > 1:
        raise InputError("rated_power_factor cannot exceed 1")
    standby_kw = number(data["standby_kw"], "standby_kw") if data.get("standby_kw") is not None else None
    dip_limit = number(data["max_dip_pct"], "max_dip_pct") if data.get("max_dip_pct") is not None else None
    recovery_limit = number(data["max_recovery_s"], "max_recovery_s") if data.get("max_recovery_s") is not None else None
    recovery_model = None
    if data.get("recovery_model") is not None:
        model = mapping(data["recovery_model"], "recovery_model")
        model_keys = {"base_s", "seconds_per_pct_dip", "evidence"}
        check_keys(model, model_keys, model_keys, "recovery_model")
        recovery_model = {
            "base_s": number(model["base_s"], "recovery_model.base_s", allow_zero=True),
            "seconds_per_pct_dip": number(model["seconds_per_pct_dip"], "recovery_model.seconds_per_pct_dip",
                                          allow_zero=True),
            "evidence": text(model["evidence"], "recovery_model.evidence"),
        }
    emergency_first = data.get("emergency_in_first_step")
    if emergency_first is not None and type(emergency_first) is not bool:
        raise InputError("emergency_in_first_step must be boolean or null")
    loads = {}
    for index, raw in enumerate(sequence(data["loads"], "loads")):
        label = f"loads[{index}]"
        row = mapping(raw, label)
        keys = {"tag", "starting_kva", "running_kva", "emergency", "evidence"}
        load_fields = {"starting_kva", "running_kva", "emergency"}
        check_keys(row, keys - load_fields, keys, label)
        tag = text(row["tag"], f"{label}.tag")
        if tag in loads:
            raise InputError(f"duplicate load tag {tag}")
        emergency = row.get("emergency")
        if emergency is not None and type(emergency) is not bool:
            raise InputError(f"{label}.emergency must be boolean or null")
        missing_inputs.extend(f"loads[{tag}].{field}" for field in sorted(load_fields) if row.get(field) is None)
        loads[tag] = {
            "starting_kva": (number(row["starting_kva"], f"{label}.starting_kva", allow_zero=True)
                             if row.get("starting_kva") is not None else None),
            "running_kva": (number(row["running_kva"], f"{label}.running_kva", allow_zero=True)
                            if row.get("running_kva") is not None else None),
            "emergency": emergency, "evidence": text(row["evidence"], f"{label}.evidence"),
        }
    if not loads:
        raise InputError("loads must not be empty")
    steps = sequence(data["steps"], "steps")
    if not steps:
        raise InputError("steps must not be empty")
    seen = set()
    running: float | None = 0.0
    known_running = 0.0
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
            starts = [loads[tag]["starting_kva"] for tag in tags]
            known_start = math.fsum(value for value in starts if value is not None)
            start = known_start if all(value is not None for value in starts) else None
            if not math.isfinite(known_start):
                raise InputError("step calculation exceeds the supported numeric range")
            dip = None
            if kva is not None and xd2 is not None and start is not None and running is not None:
                denominator = kva + xd2 * (start + running)
                numerator = 100 * xd2 * start
                if not all(math.isfinite(value) for value in (denominator, numerator)):
                    raise InputError("step calculation exceeds the supported numeric range")
                dip = numerator / denominator
            running_values = [loads[tag]["running_kva"] for tag in tags]
            known_step_running = math.fsum(value for value in running_values if value is not None)
            known_next_running = math.fsum((known_running, known_step_running))
            step_running = known_step_running if all(value is not None for value in running_values) else None
            next_running = math.fsum((running, step_running)) if running is not None and step_running is not None else None
        except OverflowError as exc:
            raise InputError("step calculation exceeds the supported numeric range") from exc
        recovery = (recovery_model["base_s"] + recovery_model["seconds_per_pct_dip"] * dip
                    if dip is not None and recovery_model is not None else None)
        if recovery is not None and not math.isfinite(recovery):
            raise InputError("step calculation exceeds the supported numeric range")
        results.append({"step": index + 1, "loads": tags, "step_kva_start": start,
                        "known_step_kva_start": known_start,
                        "prior_running_kva": running, "known_prior_running_kva": known_running, "voltage_dip_pct": dip,
                        "recovery_s": recovery,
                        "dip_within_limit": (dip <= dip_limit if dip is not None and dip_limit is not None
                                             and generator_evidence is not None and limits_evidence is not None
                                             else None),
                        "recovery_within_limit": (recovery <= recovery_limit
                                                  if recovery is not None and recovery_limit is not None
                                                  and generator_evidence is not None and limits_evidence is not None
                                                  else None)})
        running = next_running
        known_running = known_next_running
    missing = sorted(set(loads) - seen)
    emergency_missing_first = sorted(tag for tag, row in loads.items()
                                     if row["emergency"] and tag not in results[0]["loads"])
    running_kw = running * pf if running is not None and pf is not None else None
    issues = []
    if missing:
        issues.append("load tags omitted from sequence: " + ", ".join(missing))
    if emergency_missing_first and emergency_first:
        issues.append("emergency load tags not in first step: " + ", ".join(emergency_missing_first))
    if running_kw is not None and standby_kw is not None and generator_evidence is not None and running_kw > standby_kw:
        issues.append("total sequenced running kW exceeds standby rating")
    if any(step["dip_within_limit"] is False or step["recovery_within_limit"] is False for step in results):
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
    return {"status": "partial", "comparison": ("issues_found" if issues else
            "inconclusive_missing_inputs" if missing_inputs else "supplied_sequence_within_limits"),
            "missing_inputs": sorted(missing_inputs),
            "basis_evidence": basis, "generator_evidence": generator_evidence, "limits_evidence": limits_evidence,
            "recovery_model": recovery_model, "emergency_in_first_step": emergency_first,
            "emergency_loads_after_first_step": emergency_missing_first,
            "loads": loads, "steps": results, "sequenced_running_kva": running, "known_sequenced_running_kva": known_running,
            "sequenced_running_kw": running_kw, "step_order_checks": order_checks, "issues": issues,
            "limitations": "Voltage dip is 100*xd2*S/(kVA + xd2*(S + prior running kVA)), and recovery is linear in dip "
            "using the supplied coefficients. Confirm that the project's basis uses this model. Inputs, load inventory, transfer-switch "
            "classification, source applicability and limit values require independent verification. "
            "Ordering checks do not verify elapsed seconds, actual transfer timing or staged-control hardware. "
            "Does not optimize step count, assess engine dynamics, starting time or approve the design."}
