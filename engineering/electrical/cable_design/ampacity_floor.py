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
    check_keys(data, keys, keys | {"reported_design_current"}, "input")
    circuit = text(data["circuit"], "circuit")
    design = number(data["design_current_a"], "design_current_a")
    ampacity = number(data["corrected_ampacity_a"], "corrected_ampacity_a", allow_zero=True)
    device = number(data["device_rating_a"], "device_rating_a")
    applies = data["device_floor_applies"]
    if not isinstance(applies, bool):
        raise InputError("device_floor_applies must be a boolean")
    text(data["load_evidence"], "load_evidence")
    text(data["device_evidence"], "device_evidence")
    text(data["applicability_evidence"], "applicability_evidence")
    required = max(design, device) if applies else design
    result = {
        "status": "partial", "circuit": circuit, "inputs": dict(data),
        "required_ampacity_a": required,
        "load_comparison": "pass" if ampacity >= design else "fail",
        "device_floor_comparison": (
            ("pass" if ampacity >= device else "fail") if applies else "not_applicable"
        ),
        "ampacity_comparison": "pass" if ampacity >= required else "fail",
        "limitations": (
            "The applicable rule, device rating, design current and corrected ampacity are "
            "caller-supplied and unverified. This compares only the explicitly selected "
            "device-rating floor; it does not determine overcurrent device selection, "
            "coordination, interrupting rating, fault duty or code compliance."
        ),
    }
    if "reported_design_current" in data:
        reported = mapping(data["reported_design_current"], "reported_design_current")
        fields = {"value_a", "sets", "tolerance_a", "evidence"}
        check_keys(reported, fields, fields, "reported_design_current")
        value = number(reported["value_a"], "reported_design_current.value_a")
        sets = _integer(reported["sets"], "reported_design_current.sets", 1, 1000)
        tolerance = number(reported["tolerance_a"], "reported_design_current.tolerance_a", allow_zero=True)
        evidence = text(reported["evidence"], "reported_design_current.evidence")

        def compare(target: float) -> str:
            if abs(value - target) <= tolerance:
                return "matches"
            return "below" if value < target else "above"

        result["reported_design_current_review"] = {
            "value_a": value, "sets": sets, "tolerance_a": tolerance, "evidence": evidence,
            "load_comparison": compare(design), "required_comparison": compare(required),
            "matches_load_per_set": sets > 1 and abs(value - design / sets) <= tolerance,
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
    check_keys(data, keys, keys, "input")
    circuit = text(data["circuit"], "circuit")
    sets = _integer(data["sets"], "sets", 1, 1000)
    reported = number(data["reported_design_current_a"], "reported_design_current_a")
    required = number(data["required_current_a"], "required_current_a")
    per_set = number(data["corrected_ampacity_per_set_a"], "corrected_ampacity_per_set_a", allow_zero=True)
    fault = number(data["fault_current_ka"], "fault_current_ka")
    clearing = number(data["clearing_time_s"], "clearing_time_s")
    for key in ("reported_evidence", "protection_evidence", "ampacity_evidence",
                "fault_evidence", "full_fault_per_set_evidence"):
        text(data[key], key)
    total = sets * per_set
    if not math.isfinite(total):
        raise InputError("total ampacity exceeds the supported numeric range")

    raw_ratings = sequence(data["withstand_ratings"], "withstand_ratings")
    if len(raw_ratings) > 1000:
        raise InputError("withstand_ratings must contain at most 1000 entries")
    ratings = []
    durations = set()
    for index, raw in enumerate(raw_ratings):
        label = f"withstand_ratings[{index}]"
        row = mapping(raw, label)
        fields = {"duration_s", "withstand_ka", "evidence"}
        check_keys(row, fields, fields, label)
        duration = number(row["duration_s"], f"{label}.duration_s")
        if duration in durations:
            raise InputError(f"{label}.duration_s duplicates another rating")
        durations.add(duration)
        ratings.append({
            "duration_s": duration,
            "withstand_ka": number(row["withstand_ka"], f"{label}.withstand_ka"),
            "evidence": text(row["evidence"], f"{label}.evidence"),
        })
    applicable = [row for row in ratings if row["duration_s"] >= clearing]
    selected = min(applicable, key=lambda row: row["duration_s"]) if applicable else None
    return {
        "status": "partial", "circuit": circuit, "inputs": dict(data),
        "reported_current_comparison": "match" if reported == required else "mismatch",
        "total_ampacity_a": total,
        "ampacity_comparison": "pass" if total >= required else "fail",
        "selected_rating": selected,
        "fault_comparison": (
            "inconclusive" if selected is None else "pass" if selected["withstand_ka"] >= fault else "fail"
        ),
        "limitations": (
            "Assumes each identical parallel set must withstand the full supplied fault and may use "
            "the supplied next-equal-or-longer-duration rating. No rating is interpolated. "
            "Values, current schedule, table applicability, corrected ampacity, all route sections, "
            "fault model, protective coordination and terminal ratings are not verified; "
            "this is not a cable selection or engineering approval."
        ),
    }
