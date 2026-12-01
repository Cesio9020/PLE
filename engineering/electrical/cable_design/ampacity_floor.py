"""Compare documented load and device-related conductor ampacity floors."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


def check_ampacity_floor(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {
        "circuit", "design_current_a", "corrected_ampacity_a",
        "device_rating_a", "device_floor_applies", "load_evidence",
        "device_evidence", "applicability_evidence",
    }
    check_keys(data, keys, keys, "input")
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
    return {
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
