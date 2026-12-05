"""Source-configured SRP-3 Screen D and prior-memo comparison."""

from __future__ import annotations

from datetime import datetime
import hashlib
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text
from engineering.electrical.interconnection.feeder_capacity import _date
from engineering.electrical.interconnection.interval_load import check_interval_load_workbook, _timestamp


def review_solar_minimum(data: object, workbook_bytes: bytes) -> dict[str, Any]:
    """Apply the explicitly selected SRP-3 Rev 3 window, without approving a site."""
    data = mapping(data, "input")
    fields = {"method", "review_date", "interval_review", "prior_memo"}
    check_keys(data, fields, fields, "input")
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
    return {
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
            "Screens A, B, C and E, other DIS-01 requirements, signatures, approval and filing are not checked."
        ),
    }
