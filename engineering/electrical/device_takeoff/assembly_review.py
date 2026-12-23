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
    check_keys(data, {"type_mark", "condition"}, fields, "input")
    mark = text(data["type_mark"], "type_mark")
    condition = text(data["condition"], "condition")
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    missing_inputs = [key for key in ("evidence", "items", "requirements", "forbidden") if data.get(key) is None]
    items_known = data.get("items") is not None
    raw_items = sequence(data["items"], "items") if items_known else []
    if items_known and (not raw_items or len(raw_items) > 1000):
        raise InputError("items must contain between 1 and 1000 entries")
    items = []
    seen_items = set()
    for index, raw in enumerate(raw_items):
        label = f"items[{index}]"
        item = mapping(raw, label)
        item_fields = {"line_item", "per_device", "capabilities", "evidence"}
        check_keys(item, {"line_item"}, item_fields, label)
        ident = text(item["line_item"], f"{label}.line_item")
        if ident in seen_items:
            raise InputError(f"{label}.line_item duplicates another item")
        seen_items.add(ident)
        missing_inputs.extend(f"{label}.{key}" for key in ("per_device", "capabilities", "evidence")
                              if item.get(key) is None)
        items.append({
            "line_item": ident, "per_device": (_integer(item["per_device"], f"{label}.per_device")
                                                 if item.get("per_device") is not None else None),
            "capabilities": (_tokens(item["capabilities"], f"{label}.capabilities", allow_empty=True)
                             if item.get("capabilities") is not None else None),
            "evidence": text(item["evidence"], f"{label}.evidence") if item.get("evidence") is not None else None,
        })
    requirements_known = data.get("requirements") is not None
    raw_requirements = sequence(data["requirements"], "requirements") if requirements_known else []
    if requirements_known and (not raw_requirements or len(raw_requirements) > 1000):
        raise InputError("requirements must contain between 1 and 1000 entries")
    checks = []
    seen_requirements = set()
    for index, raw in enumerate(raw_requirements):
        label = f"requirements[{index}]"
        requirement = mapping(raw, label)
        rf = {"id", "all_of", "minimum_per_device", "evidence"}
        check_keys(requirement, {"id"}, rf, label)
        ident = text(requirement["id"], f"{label}.id")
        if ident in seen_requirements:
            raise InputError(f"{label}.id duplicates another requirement")
        seen_requirements.add(ident)
        missing = [key for key in ("all_of", "minimum_per_device", "evidence") if requirement.get(key) is None]
        missing_inputs.extend(f"{label}.{key}" for key in missing)
        tokens = (_tokens(requirement["all_of"], f"{label}.all_of", allow_empty=False)
                  if requirement.get("all_of") is not None else None)
        minimum = (_integer(requirement["minimum_per_device"], f"{label}.minimum_per_device")
                   if requirement.get("minimum_per_device") is not None else None)
        matches = [item["line_item"] for item in items if tokens is not None and minimum is not None
                   and item["capabilities"] is not None and tokens <= item["capabilities"]
                   and item["per_device"] is not None and item["per_device"] >= minimum
                   and item["evidence"] is not None]
        possible_unknown = (not items_known or any(
            (item["capabilities"] is None or item["evidence"] is None or tokens <= item["capabilities"])
            and (item["per_device"] is None or item["per_device"] >= minimum)
            and (item["capabilities"] is None or item["per_device"] is None or item["evidence"] is None)
            for item in items
        )) if tokens is not None and minimum is not None else False
        checks.append({
            "id": ident, "all_of": sorted(tokens) if tokens is not None else None, "minimum_per_device": minimum,
            "missing_inputs": missing,
            "evidence": (text(requirement["evidence"], f"{label}.evidence")
                         if requirement.get("evidence") is not None else None),
            "matching_items": matches,
            "comparison": ("not_evaluated_missing_inputs" if missing or evidence is None else "matched" if matches else
                           "inconclusive_missing_inputs" if possible_unknown else "not_demonstrated"),
        })
    forbidden = []
    forbidden_known = data.get("forbidden") is not None
    raw_forbidden = sequence(data["forbidden"], "forbidden") if forbidden_known else []
    if len(raw_forbidden) > 1000:
        raise InputError("forbidden must contain at most 1000 entries")
    seen_tokens = set()
    for index, raw in enumerate(raw_forbidden):
        label = f"forbidden[{index}]"
        entry = mapping(raw, label)
        check_keys(entry, {"token"}, {"token", "evidence"}, label)
        token = text(entry["token"], f"{label}.token")
        if token in seen_tokens:
            raise InputError(f"{label}.token duplicates another forbidden token")
        seen_tokens.add(token)
        source = text(entry["evidence"], f"{label}.evidence") if entry.get("evidence") is not None else None
        if source is None:
            missing_inputs.append(f"{label}.evidence")
        matches = [item["line_item"] for item in items if item["evidence"] is not None
                   and item["per_device"] is not None
                   and item["capabilities"] is not None and token in item["capabilities"]]
        forbidden.append({
            "token": token, "evidence": source,
            "matching_items": matches, "comparison": (
                "not_evaluated_missing_inputs" if evidence is None or source is None else
                "present" if matches else "inconclusive_missing_inputs"
                if not items_known or any(item["capabilities"] is None or item["evidence"] is None
                                          or (item["per_device"] is None and token in item["capabilities"])
                                          for item in items)
                else "not_present_in_supplied_items"),
        })
    return {
        "status": "partial", "missing_inputs": missing_inputs, "type_mark": mark, "condition": condition, "evidence": evidence,
        "items": [{**item, "capabilities": sorted(item["capabilities"]) if item["capabilities"] is not None else None}
                  for item in items] if items_known else None,
        "requirements": checks if requirements_known else None, "forbidden": forbidden if forbidden_known else None,
        "limitations": (
            "Compares only caller-supplied requirements, item capability tags and per-device "
            "quantities. Each requirement must be met by one item, not by combining properties "
            "from different items. Missing tags mean not demonstrated, not proof of failure. "
            "The tool does not verify sources, item listings, condition assignment, catalog or "
            "assembly completeness, installation geometry, safety or code compliance."
        ),
    }
