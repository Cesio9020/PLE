"""Review explicit operation-specific requirements and recorded completion forecasts."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.electrical.interconnection.feeder_capacity import _date


def _review_addressed(
    raw: object, label: str, rows: list[dict[str, Any]], pending: list[dict[str, Any]],
) -> tuple[list[dict[str, str]], list[str]]:
    addressed = sequence(raw, label)
    if len(addressed) > 1000:
        raise InputError(f"{label} must contain at most 1000 entries")
    by_id = {row["id"].casefold(): row["id"] for row in rows}
    seen: set[str] = set()
    transcribed = []
    for index, raw_item in enumerate(addressed):
        item_label = f"{label}[{index}]"
        item = mapping(raw_item, item_label)
        check_keys(item, {"id", "evidence"}, {"id", "evidence"}, item_label)
        ident = text(item["id"], f"{item_label}.id").casefold()
        if ident not in by_id:
            raise InputError(f"{item_label}.id is not a requirement ID")
        if ident in seen:
            raise InputError(f"{item_label}.id duplicates another addressed requirement")
        seen.add(ident)
        transcribed.append({"id": by_id[ident], "evidence": text(item["evidence"], f"{item_label}.evidence")})
    return transcribed, [row["id"] for row in pending if row["id"].casefold() not in seen]


def review_interconnection_readiness(data: object) -> dict[str, Any]:
    """Keep incomplete inventories and separately reviewed topics out of approval claims."""
    data = mapping(data, "input")
    fields = {"project_id", "operation", "review_date", "target_date", "inventory_complete",
              "inventory_evidence", "requirements"}
    check_keys(data, fields - {"inventory_complete", "inventory_evidence"},
               fields | {"reported_determination", "prepare_handoff", "deliverable_reviews"}, "input")
    project = text(data["project_id"], "project_id")
    operation = text(data["operation"], "operation")
    if operation not in ("supplemental_review", "pto", "backfeed"):
        raise InputError("operation must be supplemental_review, pto or backfeed")
    review = _date(data["review_date"], "review_date")
    target = _date(data["target_date"], "target_date")
    if target < review:
        raise InputError("target_date must not precede review_date")
    complete = data.get("inventory_complete")
    if complete is not None and not isinstance(complete, bool):
        raise InputError("inventory_complete must be a boolean or null")
    inventory_evidence = (text(data["inventory_evidence"], "inventory_evidence")
                          if data.get("inventory_evidence") is not None else None)
    missing_inputs = [key for key in ("inventory_complete", "inventory_evidence") if data.get(key) is None]
    rows = []
    ids = set()
    in_scope_details_missing = False
    requirements = sequence(data["requirements"], "requirements")
    if not 1 <= len(requirements) <= 1000:
        raise InputError("requirements must contain 1 to 1000 rows")
    for index, raw in enumerate(requirements):
        label = f"requirements[{index}]"
        item = mapping(raw, label)
        required = {"id", "topic", "scope", "scope_evidence", "state", "criterion_evidence",
                    "record_date", "record_evidence", "owner", "action", "forecast_date", "forecast_evidence"}
        check_keys(item, required - {"owner", "action", "forecast_date", "forecast_evidence"},
                   required | {"verification"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in ids:
            raise InputError(f"{label}: duplicate requirement ID")
        ids.add(ident.casefold())
        scope = text(item["scope"], f"{label}.scope")
        state = text(item["state"], f"{label}.state")
        if scope not in ("in_scope", "separate_review"):
            raise InputError(f"{label}.scope must be in_scope or separate_review")
        if state not in ("satisfied", "blocked", "unresolved", "not_applicable"):
            raise InputError(f"{label}.state is not supported")
        record_date = _date(item["record_date"], f"{label}.record_date")
        if record_date > review:
            raise InputError(f"{label}.record_date is after the review date")
        verification_result = {"status": "not_assessed"}
        reconfirm = False
        if "verification" in item:
            if scope != "in_scope" or state != "satisfied":
                raise InputError(f"{label}.verification applies only to satisfied in-scope requirements")
            verification = mapping(item["verification"], f"{label}.verification")
            check_keys(verification, {"basis", "verified_through", "evidence"},
                       {"basis", "verified_through", "evidence"}, f"{label}.verification")
            basis = text(verification["basis"], f"{label}.verification.basis")
            if basis not in ("date_bound", "at_operation"):
                raise InputError(f"{label}.verification.basis must be date_bound or at_operation")
            through = verification["verified_through"]
            if through is not None:
                through = _date(through, f"{label}.verification.verified_through")
                if through < record_date:
                    raise InputError(f"{label}.verification.verified_through precedes the record date")
            reconfirm = basis == "at_operation" or through is None or through < target
            verification_result = {
                "basis": basis, "verified_through": through.isoformat() if through is not None else None,
                "evidence": text(verification["evidence"], f"{label}.verification.evidence"),
                "status": "reconfirmation_required" if reconfirm else "covered_through_target_unverified",
            }
        pending = scope == "in_scope" and (state in ("blocked", "unresolved") or reconfirm)
        owner = text(item["owner"], f"{label}.owner") if item.get("owner") is not None else None
        action = text(item["action"], f"{label}.action") if item.get("action") is not None else None
        row_missing = []
        if owner is None:
            row_missing.append("owner")
        if pending and action is None:
            row_missing.append("action")
        missing_inputs.extend(f"{label}.{key}" for key in row_missing)
        in_scope_details_missing |= scope == "in_scope" and bool(row_missing)
        forecast_date = item.get("forecast_date")
        forecast_evidence = item.get("forecast_evidence")
        if (forecast_date is not None or forecast_evidence is not None) and not pending:
            raise InputError(f"{label}: forecasts apply only to pending in-scope requirements on or after review")
        if forecast_date is not None:
            forecast = _date(forecast_date, f"{label}.forecast_date")
            if forecast < review:
                raise InputError(f"{label}: forecasts apply only to pending in-scope requirements on or after review")
            forecast_date = forecast.isoformat()
        if forecast_evidence is not None:
            forecast_evidence = text(forecast_evidence, f"{label}.forecast_evidence")
        if pending:
            missing_inputs.extend(f"{label}.{key}" for key, value in
                                  (("forecast_date", forecast_date), ("forecast_evidence", forecast_evidence))
                                  if value is None)
        deadline = ("not_assessed_separate_review" if scope == "separate_review" else
                    "not_applicable" if state == "not_applicable" else
                    "documented_satisfied" if state == "satisfied" and not reconfirm else
                    "unknown" if forecast_date is None or forecast_evidence is None else
                    "forecast_by_target" if _date(forecast_date, "forecast_date") <= target else
                    "forecast_after_target")
        rows.append({
            "id": ident, "topic": text(item["topic"], f"{label}.topic"), "scope": scope,
            "scope_evidence": text(item["scope_evidence"], f"{label}.scope_evidence"),
            "state": state, "criterion_evidence": text(item["criterion_evidence"], f"{label}.criterion_evidence"),
            "record_date": record_date.isoformat(), "record_evidence": text(item["record_evidence"], f"{label}.record_evidence"),
            "owner": owner, "action": action, "forecast_date": forecast_date,
            "forecast_evidence": forecast_evidence, "deadline_comparison": deadline,
            "verification": verification_result, "requires_reconfirmation": reconfirm,
        })
    in_scope = [r for r in rows if r["scope"] == "in_scope"]
    if not in_scope:
        raise InputError("at least one requirement must be in scope")
    pending = [r for r in in_scope if r["state"] in ("blocked", "unresolved") or r["requires_reconfirmation"]]
    inventory_supported = complete is True and inventory_evidence is not None
    comparison = ("blocked_on_record" if any(r["state"] == "blocked" for r in in_scope) else
                  "inconclusive" if not inventory_supported or pending or in_scope_details_missing else
                  "documented_requirements_satisfied")
    deadline = ("not_established_unknown_inventory" if complete is None else
                "not_established_incomplete_inventory" if not complete else
                "not_established_missing_inventory_evidence" if inventory_evidence is None else
                "forecast_after_target" if any(r["deadline_comparison"] == "forecast_after_target" for r in pending) else
                "unknown" if any(r["deadline_comparison"] == "unknown" for r in pending) else
                "forecast_by_target" if pending else
                "not_established_missing_inputs" if in_scope_details_missing else "documented_requirements_satisfied")
    result: dict[str, Any] = {
        "status": "partial", "project_id": project, "operation": operation,
        "review_date": review.isoformat(), "target_date": target.isoformat(),
        "inventory_complete": complete, "inventory_evidence": inventory_evidence,
        "missing_inputs": missing_inputs,
        "comparison": comparison, "deadline_comparison": deadline, "requirements": rows,
        "pending_requirement_ids": [r["id"] for r in pending],
        "separately_reviewed_ids": [r["id"] for r in rows if r["scope"] == "separate_review"],
        "limitations": (
            "Reviews caller-transcribed operation-specific requirements and forecasts only. "
            "Does not read or authenticate sources, derive code compliance, discover omitted requirements, "
            "validate scope exclusions, compute engineering schedules or dependencies, authorize energization, "
            "grant PTO, sign a memo or create an OpenProject work package. Verification timing is not assessed "
            "unless explicitly supplied. Date-bound coverage does not verify time of day or continuing validity; "
            "an at-operation requirement needs confirmation at the actual operation. A forecast is not completion."
        ),
    }
    if "prepare_handoff" in data:
        prepare_handoff = data["prepare_handoff"]
        if not isinstance(prepare_handoff, bool):
            raise InputError("prepare_handoff must be a boolean")
        if prepare_handoff:
            result["pending_handoff"] = [
                {key: row[key] for key in ("id", "topic", "state", "criterion_evidence",
                                            "record_date", "record_evidence", "owner", "action",
                                            "verification", "requires_reconfirmation", "deadline_comparison",
                                            "forecast_date", "forecast_evidence")}
                for row in pending
            ]
    if "reported_determination" in data:
        claim = mapping(data["reported_determination"], "reported_determination")
        claim_fields = {"decision", "no_outstanding_items", "evidence"}
        check_keys(claim, claim_fields, claim_fields | {"addressed_requirements"}, "reported_determination")
        decision = text(claim["decision"], "reported_determination.decision")
        if decision not in ("ready", "conditional", "hold", "uncertain"):
            raise InputError("reported_determination.decision must be ready, conditional, hold or uncertain")
        no_outstanding = claim["no_outstanding_items"]
        if no_outstanding is not None and not isinstance(no_outstanding, bool):
            raise InputError("reported_determination.no_outstanding_items must be a boolean or null")
        issues = []
        if decision == "ready" and comparison != "documented_requirements_satisfied":
            issues.append("ready_not_supported_by_selected_review")
        if no_outstanding is True and pending:
            issues.append("selected_pending_items_not_reflected")
        claim_result: dict[str, Any] = {
            "decision": decision, "no_outstanding_items": no_outstanding,
            "evidence": text(claim["evidence"], "reported_determination.evidence"),
            "pending_requirement_ids": [r["id"] for r in pending],
            "limitations": (
                "Compares only the caller-transcribed determination with the selected readiness ledger; "
                "does not read the memo, assess how well it addresses an item, validate evidence or establish "
                "that a future operation will fail. "
                "No flagged issue does not verify the determination or establish approval."
            ),
        }
        if "addressed_requirements" in claim:
            transcribed, omitted = _review_addressed(
                claim["addressed_requirements"], "reported_determination.addressed_requirements", rows, pending,
            )
            if omitted:
                issues.append("selected_pending_items_not_addressed")
            claim_result["addressed_requirements"] = transcribed
            claim_result["unaddressed_pending_requirement_ids"] = omitted
        claim_result["issues"] = issues
        claim_result["issue_count"] = len(issues)
        result["reported_determination"] = claim_result
    if "deliverable_reviews" in data:
        deliverables = sequence(data["deliverable_reviews"], "deliverable_reviews")
        if not 1 <= len(deliverables) <= 20:
            raise InputError("deliverable_reviews must contain 1 to 20 entries")
        reviewed = []
        seen_deliverables: set[str] = set()
        for index, raw in enumerate(deliverables):
            label = f"deliverable_reviews[{index}]"
            item = mapping(raw, label)
            item_fields = {"id", "evidence", "addressed_requirements"}
            check_keys(item, item_fields, item_fields, label)
            ident = text(item["id"], f"{label}.id")
            if ident.casefold() in seen_deliverables:
                raise InputError(f"{label}.id duplicates another deliverable")
            seen_deliverables.add(ident.casefold())
            transcribed, omitted = _review_addressed(item["addressed_requirements"],
                                                       f"{label}.addressed_requirements", rows, pending)
            reviewed.append({
                "id": ident, "evidence": text(item["evidence"], f"{label}.evidence"),
                "addressed_requirements": transcribed, "unaddressed_pending_requirement_ids": omitted,
                "comparison": "selected_pending_items_not_addressed" if omitted else "selected_items_addressed",
            })
        result["deliverable_reviews"] = reviewed
        result["deliverable_review_limitations"] = (
            "Caller-transcribed coverage only; does not read deliverables, judge discussion adequacy, "
            "verify evidence, or establish that a document or external work package exists or was created."
        )
    return result
