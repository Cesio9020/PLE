"""Compare supplied assembly properties against supplied condition requirements."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.electrical.device_takeoff.device_bom import _integer


def _tokens(raw: object, label: str, *, allow_empty: bool) -> set[str]:
    values = sequence(raw, label)
    if len(values) > 100 or (not values and not allow_empty):
        raise InputError(f"{label} must contain {'at most' if allow_empty else '1 to'} 100 tokens")
    result = [text(value, label) for value in values]
    if len(result) != len(set(result)):
        raise InputError(f"{label} contains duplicate tokens")
    return set(result)


def review_device_assembly(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {"type_mark", "condition", "evidence", "items", "requirements", "forbidden"}
    check_keys(data, fields, fields, "input")
    mark = text(data["type_mark"], "type_mark")
    condition = text(data["condition"], "condition")
    evidence = text(data["evidence"], "evidence")
    raw_items = sequence(data["items"], "items")
    if not raw_items or len(raw_items) > 1000:
        raise InputError("items must contain between 1 and 1000 entries")
    items = []
    seen_items = set()
    for index, raw in enumerate(raw_items):
        label = f"items[{index}]"
        item = mapping(raw, label)
        item_fields = {"line_item", "per_device", "capabilities", "evidence"}
        check_keys(item, item_fields, item_fields, label)
        ident = text(item["line_item"], f"{label}.line_item")
        if ident in seen_items:
            raise InputError(f"{label}.line_item duplicates another item")
        seen_items.add(ident)
        items.append({
            "line_item": ident, "per_device": _integer(item["per_device"], f"{label}.per_device"),
            "capabilities": _tokens(item["capabilities"], f"{label}.capabilities", allow_empty=True),
            "evidence": text(item["evidence"], f"{label}.evidence"),
        })
    raw_requirements = sequence(data["requirements"], "requirements")
    if not raw_requirements or len(raw_requirements) > 1000:
        raise InputError("requirements must contain between 1 and 1000 entries")
    checks = []
    seen_requirements = set()
    for index, raw in enumerate(raw_requirements):
        label = f"requirements[{index}]"
        requirement = mapping(raw, label)
        rf = {"id", "all_of", "minimum_per_device", "evidence"}
        check_keys(requirement, rf, rf, label)
        ident = text(requirement["id"], f"{label}.id")
        if ident in seen_requirements:
            raise InputError(f"{label}.id duplicates another requirement")
        seen_requirements.add(ident)
        tokens = _tokens(requirement["all_of"], f"{label}.all_of", allow_empty=False)
        minimum = _integer(requirement["minimum_per_device"], f"{label}.minimum_per_device")
        matches = [item["line_item"] for item in items
                   if tokens <= item["capabilities"] and item["per_device"] >= minimum]
        checks.append({
            "id": ident, "all_of": sorted(tokens), "minimum_per_device": minimum,
            "evidence": text(requirement["evidence"], f"{label}.evidence"),
            "matching_items": matches, "comparison": "matched" if matches else "not_demonstrated",
        })
    forbidden = []
    raw_forbidden = sequence(data["forbidden"], "forbidden")
    if len(raw_forbidden) > 1000:
        raise InputError("forbidden must contain at most 1000 entries")
    seen_tokens = set()
    for index, raw in enumerate(raw_forbidden):
        label = f"forbidden[{index}]"
        entry = mapping(raw, label)
        check_keys(entry, {"token", "evidence"}, {"token", "evidence"}, label)
        token = text(entry["token"], f"{label}.token")
        if token in seen_tokens:
            raise InputError(f"{label}.token duplicates another forbidden token")
        seen_tokens.add(token)
        matches = [item["line_item"] for item in items if token in item["capabilities"]]
        forbidden.append({
            "token": token, "evidence": text(entry["evidence"], f"{label}.evidence"),
            "matching_items": matches, "comparison": "present" if matches else "not_present_in_supplied_items",
        })
    return {
        "status": "partial", "type_mark": mark, "condition": condition, "evidence": evidence,
        "items": [{**item, "capabilities": sorted(item["capabilities"])} for item in items],
        "requirements": checks, "forbidden": forbidden,
        "limitations": (
            "Compares only caller-supplied requirements, item capability tags and per-device "
            "quantities. Each requirement must be met by one item, not by combining properties "
            "from different items. Missing tags mean not demonstrated, not proof of failure. "
            "The tool does not verify sources, item listings, condition assignment, catalog or "
            "assembly completeness, installation geometry, safety or code compliance."
        ),
    }
