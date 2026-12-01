"""Compare caller-transcribed numeric source claims across disciplines."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


def _signed_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite number")
    return result


def review_source_claims(data: object) -> dict[str, Any]:
    """Compare provided numeric claims without interpreting their authority."""
    data = mapping(data, "input")
    keys = {"project_id", "required_parameters", "claims"}
    check_keys(data, keys, keys, "input")
    project = text(data["project_id"], "project_id")
    required = [text(value, "required_parameters item")
                for value in sequence(data["required_parameters"], "required_parameters")]
    if not required or len(set(required)) != len(required):
        raise InputError("required_parameters must contain distinct names")
    claims: dict[str, list[dict[str, Any]]] = {name: [] for name in required}
    for index, raw in enumerate(sequence(data["claims"], "claims")):
        label = f"claims[{index}]"
        item = mapping(raw, label)
        fields = {"parameter", "value", "unit", "source_file", "locator", "revision"}
        check_keys(item, fields, fields, label)
        parameter = text(item["parameter"], f"{label}.parameter")
        if parameter not in claims:
            raise InputError(f"{label}.parameter is not listed in required_parameters")
        claims[parameter].append({
            "value": _signed_number(item["value"], f"{label}.value"),
            **{key: text(item[key], f"{label}.{key}")
               for key in ("unit", "source_file", "locator", "revision")},
        })
    results = []
    for parameter, entries in claims.items():
        if not entries:
            status = "missing"
        elif len({entry["unit"] for entry in entries}) != 1:
            status = "incomparable_units"
        elif len({entry["value"] for entry in entries}) > 1:
            status = "different_values"
        elif len(entries) == 1:
            status = "single_source_unverified"
        else:
            status = "agree_unverified"
        results.append({"parameter": parameter, "comparison": status, "claims": entries})
    return {
        "status": "partial", "project_id": project, "parameters": results,
        "limitations": (
            "Compares caller-transcribed numeric claims only; it does not read or authenticate documents, "
            "convert units, apply tolerances, verify revisions, determine whether differences are genuine "
            "conflicts, choose the governing source, or verify engineering applicability."
        ),
    }
