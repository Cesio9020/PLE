"""Reconcile caller-reviewed queue evidence against a capacity baseline."""

from __future__ import annotations

from datetime import date
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _date(value: object, label: str) -> date:
    value = text(value, label)
    try:
        result = date.fromisoformat(value)
    except ValueError as exc:
        raise InputError(f"{label} must be a YYYY-MM-DD date") from exc
    if result.isoformat() != value:
        raise InputError(f"{label} must be a YYYY-MM-DD date")
    return result


def review_feeder_capacity(data: object) -> dict[str, Any]:
    """Calculate a conditional queue-netted screening figure, not a study."""
    data = mapping(data, "input")
    fields = {
        "feeder", "review_date", "baseline", "queue", "requested_kw",
        "request_evidence", "projects",
    }
    check_keys(data, fields, fields | {"adjustment_cutoff", "reported_claim"}, "input")
    feeder = text(data["feeder"], "feeder")
    review_date = _date(data["review_date"], "review_date")
    requested_kw = number(data["requested_kw"], "requested_kw")
    request_evidence = text(data["request_evidence"], "request_evidence")

    baseline = mapping(data["baseline"], "baseline")
    baseline_fields = {"capacity_kw", "as_of", "evidence", "scope_evidence"}
    check_keys(baseline, baseline_fields, baseline_fields, "baseline")
    baseline_kw = number(baseline["capacity_kw"], "baseline.capacity_kw", allow_zero=True)
    baseline_date = _date(baseline["as_of"], "baseline.as_of")
    baseline_evidence = text(baseline["evidence"], "baseline.evidence")
    scope_evidence = text(baseline["scope_evidence"], "baseline.scope_evidence")
    if baseline_date > review_date:
        raise InputError("baseline.as_of must not be after review_date")

    cutoff_date = None
    cutoff_report = None
    if "adjustment_cutoff" in data:
        cutoff = mapping(data["adjustment_cutoff"], "adjustment_cutoff")
        cutoff_fields = {"excluded_through", "evidence"}
        check_keys(cutoff, cutoff_fields, cutoff_fields, "adjustment_cutoff")
        cutoff_date = _date(cutoff["excluded_through"], "adjustment_cutoff.excluded_through")
        if cutoff_date > baseline_date:
            raise InputError("adjustment_cutoff.excluded_through must not be after baseline.as_of")
        cutoff_report = {
            "excluded_through": cutoff_date.isoformat(),
            "evidence": text(cutoff["evidence"], "adjustment_cutoff.evidence"),
        }

    queue = mapping(data["queue"], "queue")
    queue_fields = {"as_of", "evidence", "inventory_complete", "inventory_evidence"}
    check_keys(queue, queue_fields, queue_fields, "queue")
    queue_date = _date(queue["as_of"], "queue.as_of")
    queue_evidence = text(queue["evidence"], "queue.evidence")
    inventory_evidence = text(queue["inventory_evidence"], "queue.inventory_evidence")
    complete = queue["inventory_complete"]
    if not isinstance(complete, bool):
        raise InputError("queue.inventory_complete must be a boolean")
    if not baseline_date <= queue_date <= review_date:
        raise InputError("queue.as_of must be between baseline.as_of and review_date")

    raw_projects = sequence(data["projects"], "projects")
    if len(raw_projects) > 10000:
        raise InputError("projects must contain at most 10000 entries")
    projects: list[dict[str, Any]] = []
    seen_projects: set[str] = set()
    deductions: list[float] = []
    missing_inputs: list[dict[str, str]] = []
    issues: list[str] = []
    if not complete:
        issues.append("Queue inventory has not been confirmed complete.")
    if queue_date != review_date:
        issues.append("Queue snapshot is not as of the review date.")

    for index, raw in enumerate(raw_projects):
        label = f"projects[{index}]"
        project = mapping(raw, label)
        project_fields = {
            "id", "treatment", "treatment_evidence", "observations",
            "selected_observation", "differences_review_evidence",
        }
        check_keys(project, project_fields, project_fields, label)
        project_id = text(project["id"], f"{label}.id")
        key = project_id.casefold()
        if key in seen_projects:
            raise InputError(f"{label}.id duplicates another project")
        seen_projects.add(key)
        treatment = text(project["treatment"], f"{label}.treatment")
        if treatment not in ("already_in_baseline", "deduct", "exclude", "exclude_by_date", "unresolved"):
            raise InputError(f"{label}.treatment is not supported")
        treatment_evidence = text(project["treatment_evidence"], f"{label}.treatment_evidence")
        difference_evidence = project["differences_review_evidence"]
        if difference_evidence is not None:
            difference_evidence = text(difference_evidence, f"{label}.differences_review_evidence")
        selected_id = text(project["selected_observation"], f"{label}.selected_observation")
        raw_observations = sequence(project["observations"], f"{label}.observations")
        if not 1 <= len(raw_observations) <= 100:
            raise InputError(f"{label}.observations must contain 1 to 100 entries")
        observations: list[dict[str, Any]] = []
        seen_observations: set[str] = set()
        for obs_index, raw_obs in enumerate(raw_observations):
            obs_label = f"{label}.observations[{obs_index}]"
            obs = mapping(raw_obs, obs_label)
            obs_fields = {"id", "as_of", "queue_date", "feeder", "capacity_kw", "status", "evidence"}
            check_keys(obs, obs_fields - {"capacity_kw"}, obs_fields, obs_label)
            obs_id = text(obs["id"], f"{obs_label}.id")
            if obs_id.casefold() in seen_observations:
                raise InputError(f"{obs_label}.id duplicates another observation")
            seen_observations.add(obs_id.casefold())
            obs_date = _date(obs["as_of"], f"{obs_label}.as_of")
            if obs_date > review_date:
                raise InputError(f"{obs_label}.as_of must not be after review_date")
            queue_entry = obs["queue_date"]
            if queue_entry is not None:
                entry_date = _date(queue_entry, f"{obs_label}.queue_date")
                if entry_date > obs_date:
                    raise InputError(f"{obs_label}.queue_date must not be after observation as_of")
                queue_entry = entry_date.isoformat()
            capacity = obs.get("capacity_kw")
            if capacity is not None:
                capacity = number(capacity, f"{obs_label}.capacity_kw")
            observations.append({
                "id": obs_id, "as_of": obs_date.isoformat(), "queue_date": queue_entry,
                "feeder": text(obs["feeder"], f"{obs_label}.feeder"),
                "capacity_kw": capacity, "status": text(obs["status"], f"{obs_label}.status"),
                "evidence": text(obs["evidence"], f"{obs_label}.evidence"),
            })
        selected = next((obs for obs in observations if obs["id"] == selected_id), None)
        if selected is None:
            raise InputError(f"{label}.selected_observation does not match an observation id")
        differences = [
            field for field in ("feeder", "capacity_kw", "status", "queue_date")
            if len({obs[field].casefold() if isinstance(obs[field], str) else obs[field]
                    for obs in observations}) > 1
        ]
        if differences and difference_evidence is None:
            issues.append(f"{project_id}: differing observations require review: {', '.join(differences)}.")
        if treatment == "unresolved":
            issues.append(f"{project_id}: baseline treatment is unresolved.")
        if treatment == "exclude_by_date":
            if cutoff_date is None:
                raise InputError(f"{label} requires adjustment_cutoff for exclude_by_date")
            if selected["feeder"].casefold() != feeder.casefold():
                raise InputError(f"{label} selects a different feeder for exclude_by_date")
            if selected["queue_date"] is None:
                raise InputError(f"{label} needs a selected queue_date for exclude_by_date")
            if date.fromisoformat(selected["queue_date"]) > cutoff_date:
                raise InputError(f"{label} queue_date is after adjustment_cutoff.excluded_through")
        if treatment == "deduct":
            if selected["feeder"].casefold() != feeder.casefold():
                raise InputError(f"{label} selects a different feeder for deduction")
            if selected["capacity_kw"] is None:
                missing_inputs.append({"project_id": project_id, "observation_id": selected_id,
                                       "field": "capacity_kw"})
                issues.append(f"{project_id}: selected capacity is missing for deduction.")
            else:
                deductions.append(selected["capacity_kw"])
        projects.append({
            "id": project_id, "treatment": treatment,
            "treatment_evidence": treatment_evidence,
            "selected_observation": selected_id, "observations": observations,
            "differing_fields": differences,
            "differences_review_evidence": difference_evidence,
        })

    try:
        known_deductions_kw = math.fsum(deductions)
        deducted_kw = known_deductions_kw if not missing_inputs else None
        candidate_kw = baseline_kw - deducted_kw if deducted_kw is not None else None
    except OverflowError as exc:
        raise InputError("queue deductions exceed the supported numeric range") from exc
    if not math.isfinite(known_deductions_kw) or (candidate_kw is not None and not math.isfinite(candidate_kw)):
        raise InputError("candidate capacity exceeds the supported numeric range")
    comparison = "inconclusive"
    if not issues and candidate_kw is not None:
        comparison = "within_candidate" if requested_kw <= candidate_kw else "above_candidate"
    result: dict[str, Any] = {
        "status": "partial", "feeder": feeder, "review_date": review_date.isoformat(),
        "baseline": {
            "capacity_kw": baseline_kw, "as_of": baseline_date.isoformat(),
            "evidence": baseline_evidence, "scope_evidence": scope_evidence,
        },
        "adjustment_cutoff": cutoff_report,
        "queue": {
            "as_of": queue_date.isoformat(), "evidence": queue_evidence,
            "inventory_complete": complete, "inventory_evidence": inventory_evidence,
        },
        "requested_kw": requested_kw, "request_evidence": request_evidence,
        "projects": projects, "deducted_kw": deducted_kw, "known_deductions_kw": known_deductions_kw,
        "missing_inputs": missing_inputs,
        "candidate_kw": candidate_kw, "comparison": comparison, "issues": issues,
        "limitations": (
            "Candidate arithmetic uses caller-selected treatments and observations; "
            "the tool does not verify sources, completeness, withdrawal policy, baseline "
            "membership or eligibility. It cannot add back baseline withdrawals, model "
            "thermal, voltage or protection constraints, establish current hosting "
            "capacity, reserve capacity, or approve interconnection."
        ),
    }
    if "reported_claim" in data:
        claim = mapping(data["reported_claim"], "reported_claim")
        required_claim = {"value_kw", "kind", "tolerance_kw", "evidence"}
        check_keys(
            claim, required_claim,
            required_claim | {"baseline_kw", "baseline_scope_evidence", "deductions"}, "reported_claim",
        )
        value = signed_number(claim["value_kw"], "reported_claim.value_kw")
        tolerance = number(claim["tolerance_kw"], "reported_claim.tolerance_kw", allow_zero=True)
        kind = text(claim["kind"], "reported_claim.kind")
        if kind not in {"conditional_candidate", "current_available", "upper_bound"}:
            raise InputError("reported_claim.kind must be conditional_candidate, current_available or upper_bound")
        claim_issues = []
        if candidate_kw is not None and abs(value - candidate_kw) > tolerance:
            claim_issues.append("differs_from_selected_candidate")
        if kind in {"current_available", "upper_bound"}:
            claim_issues.append("current_capacity_claim_not_established_by_screen")
        elif comparison == "inconclusive":
            claim_issues.append("candidate_comparison_inconclusive")
        claim_result: dict[str, Any] = {
            "value_kw": value, "kind": kind, "tolerance_kw": tolerance,
            "evidence": text(claim["evidence"], "reported_claim.evidence"),
            "selected_candidate_kw": candidate_kw,
            "value_comparison": ("not_evaluated_missing_capacity" if candidate_kw is None else
                                 "matches_selected_candidate" if abs(value - candidate_kw) <= tolerance
                                 else "differs_from_selected_candidate"),
            "limitations": (
                "Compares caller-transcribed claims with a conditional screening scenario, not the original "
                "response or independently verified sources. A numerical match does not establish current "
                "capacity, an upper bound or approval. Deductions from different baselines may both be valid; "
                "their treatments are compared only when baseline values match and the caller "
                "supplies evidence that their scopes match."
            ),
        }
        same_baseline = None
        if "baseline_kw" in claim:
            reported_baseline = number(claim["baseline_kw"], "reported_claim.baseline_kw", allow_zero=True)
            same_baseline = abs(reported_baseline - baseline_kw) <= tolerance
            claim_result["baseline_kw"] = reported_baseline
            claim_result["baseline_comparison"] = (
                "matches_selected_baseline" if same_baseline else "different_baseline_requires_reconciliation"
            )
            if not same_baseline:
                claim_issues.append("different_baseline_requires_reconciliation")
        scope_confirmed = False
        if "baseline_scope_evidence" in claim:
            scope_evidence_claim = text(claim["baseline_scope_evidence"], "reported_claim.baseline_scope_evidence")
            if same_baseline is not True:
                raise InputError("reported_claim.baseline_scope_evidence requires matching baseline values")
            claim_result["baseline_scope_evidence"] = scope_evidence_claim
            scope_confirmed = True
        if "deductions" in claim:
            deductions_claim = sequence(claim["deductions"], "reported_claim.deductions")
            if len(deductions_claim) > 10000:
                raise InputError("reported_claim.deductions must contain at most 10000 entries")
            by_project = {row["id"].casefold(): row for row in projects}
            seen_deductions: set[str] = set()
            reported_deductions = []
            for index, raw in enumerate(deductions_claim):
                label = f"reported_claim.deductions[{index}]"
                item = mapping(raw, label)
                check_keys(item, {"id", "evidence"}, {"id", "evidence"}, label)
                ident = text(item["id"], f"{label}.id")
                key = ident.casefold()
                if key in seen_deductions:
                    raise InputError(f"{label}.id duplicates another reported deduction")
                seen_deductions.add(key)
                project = by_project.get(key)
                if project is None:
                    deduction_comparison = "not_in_selected_review"
                    claim_issues.append(f"{ident}: deduction not in selected review")
                elif not scope_confirmed:
                    deduction_comparison = "not_compared_baseline_scope_unconfirmed"
                elif project["treatment"] == "deduct":
                    deduction_comparison = "matches_selected_treatment"
                elif project["treatment"] == "unresolved":
                    deduction_comparison = "selected_treatment_unresolved"
                    claim_issues.append(f"{ident}: selected treatment unresolved")
                else:
                    deduction_comparison = "incompatible_with_selected_treatment"
                    claim_issues.append(f"{ident}: deduction incompatible with selected treatment")
                reported_deductions.append({
                    "id": ident, "evidence": text(item["evidence"], f"{label}.evidence"),
                    "comparison": deduction_comparison,
                })
            missing = ([row["id"] for row in projects
                        if row["treatment"] == "deduct" and row["id"].casefold() not in seen_deductions]
                       if scope_confirmed else [])
            if missing:
                claim_issues.append("selected_deductions_not_reported")
            if same_baseline is True and not scope_confirmed:
                claim_issues.append("baseline_scope_unconfirmed")
            claim_result["deductions"] = reported_deductions
            claim_result["selected_deductions_not_reported"] = missing if scope_confirmed else None
        claim_result["issues"] = claim_issues
        result["reported_claim"] = claim_result
    return result
