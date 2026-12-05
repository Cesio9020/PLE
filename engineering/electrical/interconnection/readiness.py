"""Review explicit operation-specific requirements and recorded completion forecasts."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.electrical.interconnection.feeder_capacity import _date


def review_interconnection_readiness(data: object) -> dict[str, Any]:
    """Keep incomplete inventories and separately reviewed topics out of approval claims."""
    data = mapping(data, "input")
    fields = {"project_id", "operation", "review_date", "target_date", "inventory_complete",
              "inventory_evidence", "requirements"}
    check_keys(data, fields, fields, "input")
    project = text(data["project_id"], "project_id")
    operation = text(data["operation"], "operation")
    if operation not in ("supplemental_review", "pto", "backfeed"):
        raise InputError("operation must be supplemental_review, pto or backfeed")
    review = _date(data["review_date"], "review_date")
    target = _date(data["target_date"], "target_date")
    if target < review:
        raise InputError("target_date must not precede review_date")
    complete = data["inventory_complete"]
    if not isinstance(complete, bool):
        raise InputError("inventory_complete must be a boolean")
    inventory_evidence = text(data["inventory_evidence"], "inventory_evidence")
    rows = []
    ids = set()
    requirements = sequence(data["requirements"], "requirements")
    if not 1 <= len(requirements) <= 1000:
        raise InputError("requirements must contain 1 to 1000 rows")
    for index, raw in enumerate(requirements):
        label = f"requirements[{index}]"
        item = mapping(raw, label)
        required = {"id", "topic", "scope", "scope_evidence", "state", "criterion_evidence",
                    "record_date", "record_evidence", "owner", "action", "forecast_date", "forecast_evidence"}
        check_keys(item, required, required, label)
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
        pending = scope == "in_scope" and state in ("blocked", "unresolved")
        owner = text(item["owner"], f"{label}.owner")
        action = text(item["action"], f"{label}.action") if pending else item["action"]
        if not pending and action is not None:
            action = text(action, f"{label}.action")
        forecast_date = item["forecast_date"]
        forecast_evidence = item["forecast_evidence"]
        if (forecast_date is None) != (forecast_evidence is None):
            raise InputError(f"{label}: forecast date and evidence must be supplied together")
        if forecast_date is not None:
            forecast = _date(forecast_date, f"{label}.forecast_date")
            if not pending or forecast < review:
                raise InputError(f"{label}: forecasts apply only to pending in-scope requirements on or after review")
            forecast_date = forecast.isoformat()
            forecast_evidence = text(forecast_evidence, f"{label}.forecast_evidence")
        deadline = ("not_assessed_separate_review" if scope == "separate_review" else
                    "not_applicable" if state == "not_applicable" else
                    "documented_satisfied" if state == "satisfied" else
                    "unknown" if forecast_date is None else
                    "forecast_by_target" if _date(forecast_date, "forecast_date") <= target else
                    "forecast_after_target")
        rows.append({
            "id": ident, "topic": text(item["topic"], f"{label}.topic"), "scope": scope,
            "scope_evidence": text(item["scope_evidence"], f"{label}.scope_evidence"),
            "state": state, "criterion_evidence": text(item["criterion_evidence"], f"{label}.criterion_evidence"),
            "record_date": record_date.isoformat(), "record_evidence": text(item["record_evidence"], f"{label}.record_evidence"),
            "owner": owner, "action": action, "forecast_date": forecast_date,
            "forecast_evidence": forecast_evidence, "deadline_comparison": deadline,
        })
    in_scope = [r for r in rows if r["scope"] == "in_scope"]
    if not in_scope:
        raise InputError("at least one requirement must be in scope")
    pending = [r for r in in_scope if r["state"] in ("blocked", "unresolved")]
    comparison = ("blocked_on_record" if any(r["state"] == "blocked" for r in in_scope) else
                  "inconclusive" if not complete or pending else "documented_requirements_satisfied")
    deadline = ("not_established_incomplete_inventory" if not complete else
                "forecast_after_target" if any(r["deadline_comparison"] == "forecast_after_target" for r in pending) else
                "unknown" if any(r["deadline_comparison"] == "unknown" for r in pending) else
                "forecast_by_target" if pending else "documented_requirements_satisfied")
    return {
        "status": "partial", "project_id": project, "operation": operation,
        "review_date": review.isoformat(), "target_date": target.isoformat(),
        "inventory_complete": complete, "inventory_evidence": inventory_evidence,
        "comparison": comparison, "deadline_comparison": deadline, "requirements": rows,
        "pending_requirement_ids": [r["id"] for r in pending],
        "separately_reviewed_ids": [r["id"] for r in rows if r["scope"] == "separate_review"],
        "limitations": (
            "Reviews caller-transcribed operation-specific requirements and forecasts only. "
            "Does not read or authenticate sources, derive code compliance, discover omitted requirements, "
            "validate scope exclusions, compute engineering schedules or dependencies, authorize energization, "
            "grant PTO, sign a memo or create an OpenProject work package. A forecast is not completion."
        ),
    }
