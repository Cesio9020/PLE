"""Compare documented load and device-related conductor ampacity floors."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.thermal_installations import _integer


def check_ampacity_floor(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {
        "circuit", "design_current_a", "corrected_ampacity_a",
        "device_rating_a", "device_floor_applies", "load_evidence",
        "device_evidence", "applicability_evidence",
    }
    optional = {"design_current_a", "corrected_ampacity_a", "device_rating_a", "device_floor_applies",
                "load_evidence", "device_evidence", "applicability_evidence"}
    check_keys(data, keys - optional, keys | {"reported_design_current"}, "input")
    circuit = text(data["circuit"], "circuit")
    missing_inputs = [key for key in ("design_current_a", "corrected_ampacity_a", "device_rating_a",
                                      "device_floor_applies", "load_evidence", "device_evidence",
                                      "applicability_evidence") if data.get(key) is None]
    design = number(data["design_current_a"], "design_current_a") if data.get("design_current_a") is not None else None
    ampacity = (number(data["corrected_ampacity_a"], "corrected_ampacity_a", allow_zero=True)
                if data.get("corrected_ampacity_a") is not None else None)
    device = number(data["device_rating_a"], "device_rating_a") if data.get("device_rating_a") is not None else None
    applies = data.get("device_floor_applies")
    if applies is not None and not isinstance(applies, bool):
        raise InputError("device_floor_applies must be a boolean")
    evidence = {key: text(data[key], key) if data.get(key) is not None else None
                for key in ("load_evidence", "device_evidence", "applicability_evidence")}
    required = (max(design, device) if applies is True and design is not None and device is not None else
                design if applies is False else None)
    load_comparison = ("not_evaluated" if ampacity is None or design is None or evidence["load_evidence"] is None else
                       "pass" if ampacity >= design else "fail")
    device_comparison = ("not_evaluated" if evidence["applicability_evidence"] is None else
                         "not_applicable" if applies is False else
                         "not_evaluated" if applies is None or ampacity is None or device is None
                         or evidence["device_evidence"] is None else
                         "pass" if ampacity >= device else "fail")
    overall = ("fail" if "fail" in (load_comparison, device_comparison) else
               "pass" if load_comparison == "pass" and device_comparison in ("pass", "not_applicable") else
               "not_evaluated")
    result = {
        "status": "partial", "missing_inputs": missing_inputs, "circuit": circuit, "inputs": dict(data),
        "required_ampacity_a": required,
        "load_comparison": load_comparison,
        "device_floor_comparison": device_comparison,
        "ampacity_comparison": overall,
        "limitations": (
            "The applicable rule, device rating, design current and corrected ampacity are "
            "caller-supplied and unverified. Numerical floors are conditional on supplied inputs, "
            "including any without evidence. This compares only the explicitly selected "
            "device-rating floor; it does not determine overcurrent device selection, "
            "coordination, interrupting rating, fault duty or code compliance."
        ),
    }
    if "reported_design_current" in data and data["reported_design_current"] is None:
        missing_inputs.append("reported_design_current")
        result["reported_design_current_review"] = None
    elif "reported_design_current" in data:
        reported = mapping(data["reported_design_current"], "reported_design_current")
        fields = {"value_a", "sets", "tolerance_a", "evidence"}
        check_keys(reported, set(), fields, "reported_design_current")
        missing_inputs.extend(f"reported_design_current.{key}" for key in ("value_a", "sets", "tolerance_a", "evidence")
                              if reported.get(key) is None)
        value = (number(reported["value_a"], "reported_design_current.value_a")
                 if reported.get("value_a") is not None else None)
        sets = (_integer(reported["sets"], "reported_design_current.sets", 1, 1000)
                if reported.get("sets") is not None else None)
        tolerance = (number(reported["tolerance_a"], "reported_design_current.tolerance_a", allow_zero=True)
                     if reported.get("tolerance_a") is not None else None)
        reported_evidence = (text(reported["evidence"], "reported_design_current.evidence")
                             if reported.get("evidence") is not None else None)
        load_supported = evidence["load_evidence"] is not None
        floor_supported = (load_supported and evidence["applicability_evidence"] is not None
                           and (applies is False or (applies is True and evidence["device_evidence"] is not None)))

        def compare(target: float | None, supported: bool) -> str:
            if value is None or target is None or tolerance is None or reported_evidence is None or not supported:
                return "not_evaluated"
            if abs(value - target) <= tolerance:
                return "matches"
            return "below" if value < target else "above"

        result["reported_design_current_review"] = {
            "value_a": value, "sets": sets, "tolerance_a": tolerance, "evidence": reported_evidence,
            "load_comparison": compare(design, load_supported),
            "required_comparison": compare(required, floor_supported),
            "matches_load_per_set": (sets > 1 and abs(value - design / sets) <= tolerance
                                     if sets is not None and value is not None
                                     and design is not None and tolerance is not None
                                     and reported_evidence is not None and load_supported else None),
        }
    return result


def review_cable_full_fault(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {
        "circuit", "sets", "reported_design_current_a", "reported_evidence",
        "required_current_a", "protection_evidence", "corrected_ampacity_per_set_a",
        "ampacity_evidence", "fault_current_ka", "clearing_time_s", "fault_evidence",
        "full_fault_per_set_evidence", "withstand_ratings",
    }
    optional = {"sets", "reported_design_current_a", "required_current_a",
                "corrected_ampacity_per_set_a", "fault_current_ka", "clearing_time_s", "withstand_ratings",
                "reported_evidence", "protection_evidence", "ampacity_evidence",
                "fault_evidence", "full_fault_per_set_evidence"}
    check_keys(data, keys - optional, keys, "input")
    circuit = text(data["circuit"], "circuit")
    missing_inputs = [key for key in ("sets", "reported_design_current_a", "required_current_a",
                      "corrected_ampacity_per_set_a", "fault_current_ka", "clearing_time_s", "withstand_ratings",
                      "reported_evidence", "protection_evidence", "ampacity_evidence",
                      "fault_evidence", "full_fault_per_set_evidence")
                      if data.get(key) is None]
    sets = _integer(data["sets"], "sets", 1, 1000) if data.get("sets") is not None else None
    reported = (number(data["reported_design_current_a"], "reported_design_current_a")
                if data.get("reported_design_current_a") is not None else None)
    required = number(data["required_current_a"], "required_current_a") if data.get("required_current_a") is not None else None
    per_set = (number(data["corrected_ampacity_per_set_a"], "corrected_ampacity_per_set_a", allow_zero=True)
               if data.get("corrected_ampacity_per_set_a") is not None else None)
    fault = number(data["fault_current_ka"], "fault_current_ka") if data.get("fault_current_ka") is not None else None
    clearing = number(data["clearing_time_s"], "clearing_time_s") if data.get("clearing_time_s") is not None else None
    evidence = {key: text(data[key], key) if data.get(key) is not None else None
                for key in ("reported_evidence", "protection_evidence", "ampacity_evidence",
                            "fault_evidence", "full_fault_per_set_evidence")}
    total = sets * per_set if sets is not None and per_set is not None else None
    if total is not None and not math.isfinite(total):
        raise InputError("total ampacity exceeds the supported numeric range")

    raw_ratings = (sequence(data["withstand_ratings"], "withstand_ratings")
                   if data.get("withstand_ratings") is not None else [])
    if len(raw_ratings) > 1000:
        raise InputError("withstand_ratings must contain at most 1000 entries")
    ratings = []
    durations = set()
    for index, raw in enumerate(raw_ratings):
        label = f"withstand_ratings[{index}]"
        row = mapping(raw, label)
        fields = {"duration_s", "withstand_ka", "evidence"}
        check_keys(row, set(), fields, label)
        row_missing = [key for key in ("duration_s", "withstand_ka", "evidence") if row.get(key) is None]
        missing_inputs.extend(f"{label}.{key}" for key in row_missing)
        duration = number(row["duration_s"], f"{label}.duration_s") if row.get("duration_s") is not None else None
        if duration is not None and duration in durations:
            raise InputError(f"{label}.duration_s duplicates another rating")
        if duration is not None:
            durations.add(duration)
        ratings.append({
            "duration_s": duration,
            "withstand_ka": number(row["withstand_ka"], f"{label}.withstand_ka")
            if row.get("withstand_ka") is not None else None,
            "evidence": text(row["evidence"], f"{label}.evidence") if row.get("evidence") is not None else None,
        })
    selection_complete = (
        data.get("withstand_ratings") is not None and clearing is not None
        and all(row["duration_s"] is not None for row in ratings)
    )
    applicable = ([row for row in ratings if row["duration_s"] is not None and row["duration_s"] >= clearing]
                  if selection_complete and clearing is not None else [])
    selected = min(applicable, key=lambda row: row["duration_s"]) if applicable else None
    return {
        "status": "partial", "missing_inputs": missing_inputs, "circuit": circuit, "inputs": dict(data),
        "reported_current_comparison": (
            "not_evaluated" if reported is None or required is None or evidence["reported_evidence"] is None
            or evidence["protection_evidence"] is None else "match" if reported == required else "mismatch"),
        "total_ampacity_a": total,
        "ampacity_comparison": ("not_evaluated" if total is None or required is None
                                or evidence["ampacity_evidence"] is None or evidence["protection_evidence"] is None
                                else "pass" if total >= required else "fail"),
        "selected_rating": selected,
        "fault_comparison": (
            "not_evaluated" if not selection_complete or fault is None or evidence["fault_evidence"] is None
            or evidence["full_fault_per_set_evidence"] is None or any(row["evidence"] is None for row in ratings) else
            "inconclusive" if selected is None else
            "not_evaluated" if selected["withstand_ka"] is None else
            "pass" if selected["withstand_ka"] >= fault else "fail"
        ),
        "limitations": (
            "Assumes each identical parallel set must withstand the full supplied fault and may use "
            "the supplied next-equal-or-longer-duration rating. No rating is interpolated. "
            "Values, current schedule, table applicability, corrected ampacity, all route sections, "
            "fault model, protective coordination and terminal ratings are not verified; "
            "a selected rating is conditional when rating evidence is missing. "
            "this is not a cable selection or engineering approval."
        ),
    }
