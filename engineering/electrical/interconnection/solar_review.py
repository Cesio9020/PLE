"""Source-configured SRP-3 Screen D and prior-memo comparison."""

from __future__ import annotations

from datetime import datetime
import hashlib
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.interconnection.feeder_capacity import _date
from engineering.electrical.interconnection.interval_load import check_interval_load_workbook, _timestamp


def review_solar_minimum(data: object, workbook_bytes: bytes) -> dict[str, Any]:
    """Apply the explicitly selected SRP-3 Rev 3 window, without approving a site."""
    data = mapping(data, "input")
    fields = {"method", "review_date", "interval_review", "prior_memo"}
    check_keys(data, fields, fields | {"supplemental_review"}, "input")
    if text(data["method"], "method") != "SRP-3 Rev 3 Screen D":
        raise InputError("method must explicitly select SRP-3 Rev 3 Screen D")
    review = _date(data["review_date"], "review_date")
    config = mapping(data["interval_review"], "interval_review")
    start = _timestamp(config.get("period_start"), "period_start")
    end = _timestamp(config.get("period_end_exclusive"), "period_end_exclusive")
    current_month = datetime(review.year, review.month, 1)
    if end != current_month or start.day != 1:
        raise InputError("Screen D period must use complete calendar months ending at the review month")
    months = (end.year - start.year) * 12 + end.month - start.month
    if months != 12:
        raise InputError("this Screen D checker requires twelve complete months; shorter records require separate review")
    if config.get("cadence_minutes") != 15 or isinstance(config.get("cadence_minutes"), bool):
        raise InputError("Screen D cadence must be 15 minutes")
    if config.get("window_start") != "10:00" or config.get("window_end") != "16:00":
        raise InputError("Screen D window must be 10:00 to 16:00")
    prior = mapping(data["prior_memo"], "prior_memo")
    prior_fields = {"id", "minimum_load_kw", "cadence_minutes", "evidence", "countersigned"}
    check_keys(prior, prior_fields, prior_fields, "prior_memo")
    prior_id = text(prior["id"], "prior_memo.id")
    old_minimum = number(prior["minimum_load_kw"], "prior_memo.minimum_load_kw", allow_zero=True)
    cadence = number(prior["cadence_minutes"], "prior_memo.cadence_minutes")
    if not cadence.is_integer():
        raise InputError("prior_memo.cadence_minutes must be an integer")
    if not isinstance(prior["countersigned"], bool):
        raise InputError("prior_memo.countersigned must be a boolean")
    prior_evidence = text(prior["evidence"], "prior_memo.evidence")
    result = check_interval_load_workbook(config, workbook_bytes)
    differs = result["minimum_load_kw"] is not None and old_minimum != result["minimum_load_kw"]
    disposition = ("recompute_review_required" if result["comparison"] == "inconclusive" else
                   "supersede_prior_screen_d" if differs else "same_minimum_review_basis")
    report: dict[str, Any] = {
        "status": "partial", "method": data["method"], "review_date": review.isoformat(),
        "workbook_sha256": hashlib.sha256(workbook_bytes).hexdigest(),
        "screen_d": result, "data_window_months": months,
        "prior_memo": {"id": prior_id, "minimum_load_kw": old_minimum,
                       "cadence_minutes": int(cadence), "evidence": prior_evidence,
                       "countersigned": prior["countersigned"]},
        "minimum_differs": differs, "prior_memo_action": disposition,
        "limitations": (
            "Checks only Screen D on twelve complete months using a fixed local clock; DST and "
            "shorter-record fallback are not supported. Endpoint inclusion and exclusions must be "
            "explicitly sourced. Prior memo values, capacity and exclusion completeness are supplied "
            "by the caller. Supersession is a documented action, not a change to source files. "
            "Screens A, B, C and E are not independently evaluated. Other DIS-01 requirements, "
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
            "study_agreement_indicated" if inconclusive or "E" in failures else
            "study_agreement_candidate" if failures else
            "screen_review_incomplete" if missing else
            "all_applicable_screens_passed"
        )
        review: dict[str, Any] = {
            "screen_results": {name: screen_results[name] for name in ("A", "B", "C", "D", "E")},
            "not_reviewed": missing, "inconclusive_screens": inconclusive, "failed_screens": failures,
            "assessment": assessment,
            "limitations": (
                "Only Screen D is calculated; other screen outcomes and applicability are caller-transcribed "
                "and unverified. Missing reviews are not treated as conclusive. An inconclusive supplied result "
                "indicates study under SRP-3 section 2; failure of E indicates study, while other failures are "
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
