"""Source-configured interval screen and prior-memo comparison."""

from __future__ import annotations

from datetime import datetime
import hashlib
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.interconnection.feeder_capacity import _date
from engineering.electrical.interconnection.interval_load import check_interval_load_workbook, _timestamp


def review_solar_minimum(data: object, workbook_bytes: bytes) -> dict[str, Any]:
    """Apply explicitly supplied review criteria, without approving a site."""
    data = mapping(data, "input")
    fields = {"method", "review_date", "interval_review", "review_criteria"}
    check_keys(data, fields, fields | {"prior_memo", "supplemental_review"}, "input")
    method = text(data["method"], "method")
    criteria = mapping(data["review_criteria"], "review_criteria")
    criteria_fields = {"evidence", "months", "cadence_minutes", "window_start", "window_end", "end_at_review_month",
                       "study_on_failure", "study_on_inconclusive"}
    check_keys(criteria, criteria_fields, criteria_fields, "review_criteria")
    criteria_evidence = text(criteria["evidence"], "review_criteria.evidence")
    required_months = criteria["months"]
    cadence_minutes = criteria["cadence_minutes"]
    if type(required_months) is not int or not 1 <= required_months <= 120:
        raise InputError("review_criteria.months must be an integer from 1 to 120")
    if type(cadence_minutes) is not int or not 1 <= cadence_minutes <= 1440:
        raise InputError("review_criteria.cadence_minutes must be an integer from 1 to 1440")
    window_start = text(criteria["window_start"], "review_criteria.window_start")
    window_end = text(criteria["window_end"], "review_criteria.window_end")
    study_screens = [text(value, "review_criteria.study_on_failure item")
                     for value in sequence(criteria["study_on_failure"], "review_criteria.study_on_failure")]
    if len(study_screens) != len(set(study_screens)) or not set(study_screens) <= set("ABCDE"):
        raise InputError("review_criteria.study_on_failure must contain distinct screen IDs A through E")
    study_inconclusive = criteria["study_on_inconclusive"]
    if not isinstance(study_inconclusive, bool):
        raise InputError("review_criteria.study_on_inconclusive must be a boolean")
    end_at_review_month = criteria["end_at_review_month"]
    if not isinstance(end_at_review_month, bool):
        raise InputError("review_criteria.end_at_review_month must be a boolean")
    review = _date(data["review_date"], "review_date")
    config = mapping(data["interval_review"], "interval_review")
    start = _timestamp(config.get("period_start"), "period_start")
    end = _timestamp(config.get("period_end_exclusive"), "period_end_exclusive")
    current_month = datetime(review.year, review.month, 1)
    if (start != datetime(start.year, start.month, 1)
            or end != datetime(end.year, end.month, 1)):
        raise InputError("Screen D period must use complete calendar months")
    if end_at_review_month and end != current_month:
        raise InputError("Screen D period must end at the review month")
    months = (end.year - start.year) * 12 + end.month - start.month
    if months != required_months:
        raise InputError("Screen D period must match the supplied complete-month requirement")
    if config.get("cadence_minutes") != cadence_minutes or isinstance(config.get("cadence_minutes"), bool):
        raise InputError("Screen D cadence must match review_criteria.cadence_minutes")
    if config.get("window_start") != window_start or config.get("window_end") != window_end:
        raise InputError("Screen D window must match the supplied review criteria")
    prior_result = None
    old_minimum = None
    missing_inputs = []
    if data.get("prior_memo") is None:
        missing_inputs.append("prior_memo")
    else:
        prior = mapping(data["prior_memo"], "prior_memo")
        prior_fields = {"id", "cadence_minutes", "evidence", "countersigned"}
        check_keys(prior, prior_fields, prior_fields | {"minimum_load_kw"}, "prior_memo")
        if prior.get("minimum_load_kw") is None:
            missing_inputs.append("prior_memo.minimum_load_kw")
        else:
            old_minimum = number(prior["minimum_load_kw"], "prior_memo.minimum_load_kw", allow_zero=True)
        cadence = number(prior["cadence_minutes"], "prior_memo.cadence_minutes")
        if not cadence.is_integer():
            raise InputError("prior_memo.cadence_minutes must be an integer")
        if not isinstance(prior["countersigned"], bool):
            raise InputError("prior_memo.countersigned must be a boolean")
        prior_result = {
            "id": text(prior["id"], "prior_memo.id"), "minimum_load_kw": old_minimum,
            "cadence_minutes": int(cadence), "evidence": text(prior["evidence"], "prior_memo.evidence"),
            "countersigned": prior["countersigned"],
        }
    result = check_interval_load_workbook(config, workbook_bytes)
    missing_inputs.extend(f"interval_review.{key}" for key in result["missing_inputs"])
    differs = (old_minimum != result["minimum_load_kw"]
               if old_minimum is not None and result["minimum_complete"] else None)
    disposition = ("not_evaluated_missing_prior_minimum" if old_minimum is None else
                   "recompute_review_required" if result["comparison"] == "inconclusive"
                   or not result["minimum_complete"] else
                   "not_evaluated_missing_screen_d_minimum" if differs is None else
                   "supersede_prior_screen_d" if differs else "same_minimum_review_basis")
    report: dict[str, Any] = {
        "status": "partial", "method": method, "review_date": review.isoformat(),
        "review_criteria": dict(criteria), "review_criteria_evidence": criteria_evidence,
        "workbook_sha256": hashlib.sha256(workbook_bytes).hexdigest(),
        "screen_d": result, "data_window_months": months,
        "prior_memo": prior_result, "missing_inputs": missing_inputs,
        "minimum_differs": differs, "prior_memo_action": disposition,
        "limitations": (
            "Checks only Screen D over caller-selected complete months using a fixed local clock; DST and "
            "shorter-record fallback are not supported. Endpoint inclusion and exclusions must be "
            "explicitly sourced. Prior memo values, capacity and exclusion completeness are supplied "
            "by the caller. Supersession is a documented action, not a change to source files. "
            "Screens A, B, C and E are not independently evaluated. Other requirements, "
            "signatures, approval and filing are not checked."
        ),
    }
    if "supplemental_review" in data:
        supplemental = mapping(data["supplemental_review"], "supplemental_review")
        check_keys(supplemental, {"other_screens"}, {"other_screens", "reported_disposition"},
                   "supplemental_review")
        other = sequence(supplemental["other_screens"], "supplemental_review.other_screens")
        if len(other) > 4:
            raise InputError("supplemental_review.other_screens must contain at most four entries")
        screens: dict[str, dict[str, str]] = {}
        for index, raw in enumerate(other):
            label = f"supplemental_review.other_screens[{index}]"
            item = mapping(raw, label)
            check_keys(item, {"screen", "result", "evidence"}, {"screen", "result", "evidence"}, label)
            screen = text(item["screen"], f"{label}.screen")
            value = text(item["result"], f"{label}.result")
            if screen not in {"A", "B", "C", "E"}:
                raise InputError(f"{label}.screen must be A, B, C or E")
            if screen in screens:
                raise InputError(f"{label}.screen duplicates another screen")
            if value not in {"pass", "fail", "inconclusive", "not_applicable"}:
                raise InputError(f"{label}.result must be pass, fail, inconclusive or not_applicable")
            screens[screen] = {"result": value, "evidence": text(item["evidence"], f"{label}.evidence")}
        screen_results: dict[str, dict[str, str | None]] = {
            name: dict(screens[name]) if name in screens else {"result": "not_reviewed", "evidence": None}
            for name in ("A", "B", "C", "E")
        }
        screen_results["D"] = {"result": result["comparison"], "evidence": "Calculated Screen D in this report"}
        missing = [name for name in ("A", "B", "C", "E") if name not in screens]
        inconclusive = [name for name in ("A", "B", "C", "D", "E")
                        if screen_results[name]["result"] == "inconclusive"]
        failures = [name for name in ("A", "B", "C", "D", "E")
                    if screen_results[name]["result"] == "fail"]
        assessment = (
            "study_agreement_indicated" if (inconclusive and study_inconclusive) or set(study_screens) & set(failures) else
            "study_agreement_candidate" if failures else
            "screen_review_incomplete" if missing or inconclusive else
            "all_applicable_screens_passed"
        )
        review: dict[str, Any] = {
            "screen_results": {name: screen_results[name] for name in ("A", "B", "C", "D", "E")},
            "not_reviewed": missing, "inconclusive_screens": inconclusive, "failed_screens": failures,
            "assessment": assessment,
            "limitations": (
                "Only Screen D is calculated; other screen outcomes and applicability are caller-transcribed "
                "and unverified. Missing reviews are not treated as conclusive. An inconclusive supplied result "
                "is interpreted only using the caller-supplied study criteria; other failures are "
                "study candidates. Passing all screens is not interconnection approval or proof other requirements "
                "are satisfied. The memo and disposition are not read or authenticated."
            ),
        }
        if "reported_disposition" in supplemental:
            claim = mapping(supplemental["reported_disposition"], "supplemental_review.reported_disposition")
            claim_fields = {"value", "evidence"}
            check_keys(claim, claim_fields, claim_fields, "supplemental_review.reported_disposition")
            value = text(claim["value"], "supplemental_review.reported_disposition.value")
            if value not in {"advance_without_study", "advance_to_study", "return_for_deficiency", "undetermined"}:
                raise InputError("supplemental_review.reported_disposition.value is not supported")
            issues = (["advance_without_study_not_supported_by_selected_screens"]
                      if value == "advance_without_study" and assessment != "all_applicable_screens_passed" else [])
            review["reported_disposition"] = {
                "value": value, "evidence": text(claim["evidence"], "supplemental_review.reported_disposition.evidence"),
                "issues": issues,
            }
        report["supplemental_review"] = review
    return report
