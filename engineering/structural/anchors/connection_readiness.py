"""Inventory supplied evidence for preliminary connection assessment."""

from __future__ import annotations

from typing import Any

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys as check_keys, _mapping as mapping,
    _nonempty_text as text,
)


COMMON = {
    "support_identification": "Support type and location, supported by project evidence",
    "design_criteria": "Applicable jurisdiction, adopted standards, editions and design basis",
    "connection_detail": "Connection geometry, attachment details and load path",
    "load_combinations": "Applicable simultaneous load combinations and force and moment demands",
    "wind": "Applicable wind demands or evidence that wind is not applicable",
    "seismic": "Applicable seismic demands or evidence that seismic is not applicable",
    "equipment_interface": "Equipment support and manufacturer connection requirements",
    "engineering_review": "Responsible engineer and review requirements",
}

STEEL = {
    "steel_support": "Supporting steel member geometry, material and condition",
    "steel_fasteners": "Bolt or other fastener layout, properties and installation, if applicable",
    "steel_welds": "Weld geometry, properties and inspection requirements, if applicable",
    "steel_plates": "Connection plate geometry and material, if applicable",
}

CONCRETE = {
    "concrete_support": "Concrete member geometry, strength, condition and reinforcement",
    "anchor_layout": "Anchor locations, spacing, edge distances and embedment",
    "anchor_product": "Anchor type, material, installation and applicable product documentation",
    "base_plate": "Base plate, grout and weld details, if applicable",
}


def assess_connection_readiness(data: object) -> dict[str, Any]:
    """Report supplied descriptions and missing evidence without evaluating adequacy."""
    data = mapping(data, "input")
    keys = {"connection_id", "support_type", "items"}
    check_keys(data, keys, keys, "input")
    connection_id = text(data["connection_id"], "connection_id")
    support_type = text(data["support_type"], "support_type")
    if support_type not in {"steel", "concrete", "unknown"}:
        raise InputError("support_type must be steel, concrete or unknown")

    items = mapping(data["items"], "items")
    check_keys(items, set(), set(COMMON) | set(STEEL) | set(CONCRETE), "items")
    supplied = {}
    for key, raw in items.items():
        item = mapping(raw, f"items.{key}")
        check_keys(item, {"details", "evidence"}, {"details", "evidence"}, f"items.{key}")
        supplied[key] = {
            "details": text(item["details"], f"items.{key}.details"),
            "evidence": text(item["evidence"], f"items.{key}.evidence"),
        }

    def checklist(requirements: dict[str, str]) -> list[dict[str, Any]]:
        return [
            {
                "id": key,
                "requirement": description,
                "status": "supplied_unverified" if key in supplied else "missing",
                **(supplied[key] if key in supplied else {}),
            }
            for key, description in requirements.items()
        ]

    branches = {
        "steel": checklist(STEEL),
        "concrete": checklist(CONCRETE),
    }
    return {
        "status": "partial",
        "connection_id": connection_id,
        "support_type": support_type,
        "common": checklist(COMMON),
        "support_checklists": branches if support_type == "unknown" else {
            support_type: branches[support_type]
        },
        "limitations": (
            "This is an evidence inventory, not a readiness determination or design check. "
            "Supplied descriptions, evidence, applicability and support type are not verified. "
            "The checklist is not exhaustive; missing items and additional project-specific "
            "requirements need review. No loads, capacities, failure modes, code compliance "
            "or engineering approval are evaluated."
        ),
    }
