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
    check_keys(data, {"connection_id"}, keys, "input")
    connection_id = text(data["connection_id"], "connection_id")
    support_type = text(data["support_type"], "support_type") if data.get("support_type") is not None else None
    if support_type is not None and support_type not in {"steel", "concrete", "unknown"}:
        raise InputError("support_type must be steel, concrete or unknown")

    missing_inputs = [key for key in ("support_type", "items") if data.get(key) is None]
    inventory_unknown = data.get("items") is None
    items = mapping(data["items"], "items") if not inventory_unknown else {}
    check_keys(items, set(), set(COMMON) | set(STEEL) | set(CONCRETE), "items")
    supplied = {}
    for key, raw in items.items():
        item = mapping(raw, f"items.{key}") if raw is not None else {}
        check_keys(item, set(), {"details", "evidence"}, f"items.{key}")
        item_missing = [field for field in ("details", "evidence") if item.get(field) is None]
        missing_inputs.extend(f"items.{key}.{field}" for field in item_missing)
        supplied[key] = {
            "details": text(item["details"], f"items.{key}.details") if item.get("details") is not None else None,
            "evidence": text(item["evidence"], f"items.{key}.evidence") if item.get("evidence") is not None else None,
            "missing_inputs": item_missing,
        }

    def checklist(requirements: dict[str, str]) -> list[dict[str, Any]]:
        return [
            {
                "id": key,
                "requirement": description,
                "status": ("unknown_inventory" if inventory_unknown else
                           "missing" if key not in supplied else
                           "incomplete" if supplied[key]["missing_inputs"] else "supplied_unverified"),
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
        "missing_inputs": missing_inputs,
        "common": checklist(COMMON),
        "support_checklists": branches if support_type in (None, "unknown") else {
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
