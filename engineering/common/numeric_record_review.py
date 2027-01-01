"""Screen explicitly selected numeric fields in a JSON record collection."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import hashlib
import json
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError(f"invalid JSON number {value}")


def _decimal(value: object, label: str, *, positive: bool = False) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise InputError(f"{label} must be a finite number")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not result.is_finite() or (positive and result <= 0):
        raise InputError(f"{label} must be finite" + (" and positive" if positive else ""))
    return result


def review_numeric_records(data: object, source: bytes) -> dict[str, Any]:
    """Compare caller-selected JSON record fields without deriving design values."""
    data = mapping(data, "input")
    required = {"source_path", "collection_path", "evidence"}
    check_keys(data, required, required | {"comparisons", "increments"}, "input")
    source_path = text(data["source_path"], "source_path")
    evidence = text(data["evidence"], "evidence")
    path = [text(part, "collection_path item") for part in sequence(data["collection_path"], "collection_path")]
    if not 1 <= len(path) <= 12:
        raise InputError("collection_path must contain 1 to 12 items")
    rules = []
    seen = set()
    for kind in ("comparisons", "increments"):
        entries = sequence(data.get(kind, []), kind)
        for raw in entries:
            rule = mapping(raw, f"{kind} item")
            fields = ({"name", "value_field", "maximum_field", "unit", "evidence"} if kind == "comparisons"
                      else {"name", "value_field", "increment", "unit", "evidence"})
            check_keys(rule, fields, fields, f"{kind} item")
            name = text(rule["name"], f"{kind} name")
            if name in seen:
                raise InputError("rule names must be distinct")
            seen.add(name)
            prepared: dict[str, Any] = {
                "kind": kind, "name": name, "value_field": text(rule["value_field"], "value_field"),
                "unit": text(rule["unit"], "unit"), "evidence": text(rule["evidence"], "rule evidence"),
            }
            if kind == "comparisons":
                prepared["maximum_field"] = text(rule["maximum_field"], "maximum_field")
            else:
                prepared["increment"] = _decimal(rule["increment"], "increment", positive=True)
            rules.append(prepared)
    if not 1 <= len(rules) <= 32:
        raise InputError("provide 1 to 32 numeric rules")
    if not isinstance(source, bytes) or len(source) > 10_000_000:
        raise InputError("JSON source must be bytes no larger than 10 MB")
    try:
        document = json.loads(source.decode("utf-8-sig"), object_pairs_hook=_object,
                              parse_float=Decimal, parse_int=Decimal, parse_constant=_invalid_constant)
    except (UnicodeDecodeError, ValueError, InvalidOperation, RecursionError) as exc:
        raise InputError(f"JSON source is invalid: {exc}") from exc
    selected: list[tuple[list[str], object]] = [([], document)]
    for part in path:
        next_selected = []
        for previous, value in selected:
            if isinstance(value, dict):
                keys = list(value) if part == "*" else [part]
                if not keys:
                    raise InputError(f"collection_path reaches an empty object at {previous}")
                for key in keys:
                    if key not in value:
                        raise InputError(f"collection_path missing field {key!r} at {previous}")
                    next_selected.append((previous + [key], value[key]))
                    if len(next_selected) > 1000:
                        raise InputError("collection_path selects more than 1000 records")
            elif isinstance(value, list):
                if not value:
                    raise InputError(f"collection_path reaches an empty array at {previous}")
                if part == "*":
                    indices = list(range(len(value)))
                elif part.isdigit() and int(part) < len(value):
                    indices = [int(part)]
                else:
                    raise InputError(f"collection_path invalid array index {part!r} at {previous}")
                for idx in indices:
                    next_selected.append((previous + [str(idx)], value[idx]))
                    if len(next_selected) > 1000:
                        raise InputError("collection_path selects more than 1000 records")
            else:
                raise InputError(f"collection_path reaches a non-object at {previous}")
        selected = next_selected
    if not selected:
        raise InputError("collection_path selected no records")
    results = []
    for record_path, raw in selected:
        record = mapping(raw, f"record {record_path}")
        checks = []
        for rule in rules:
            check = {"name": rule["name"], "unit": rule["unit"], "evidence": rule["evidence"],
                     "value_field": rule["value_field"]}
            try:
                value = _decimal(record.get(rule["value_field"]), rule["value_field"])
                if rule["kind"] == "comparisons":
                    check["maximum_field"] = rule["maximum_field"]
                    maximum = _decimal(record.get(rule["maximum_field"]), rule["maximum_field"])
                    check.update(value=str(value), maximum=str(maximum),
                                 comparison="meets_supplied_maximum" if value <= maximum
                                 else "exceeds_supplied_maximum")
                else:
                    increment = rule["increment"]
                    check.update(value=str(value), increment=str(increment),
                                 comparison="matches_supplied_increment" if value % increment == 0
                                 else "does_not_match_supplied_increment")
            except InputError as exc:
                check["comparison"] = "inconclusive_invalid_or_missing_value"
                check["reason"] = str(exc)
            except InvalidOperation:
                check["comparison"] = "inconclusive_invalid_or_missing_value"
                check["reason"] = "number exceeds supported decimal precision"
            checks.append(check)
        results.append({"path": record_path, "checks": checks})
    statuses = [check["comparison"] for row in results for check in row["checks"]]
    return {
        "status": "partial", "source": {"path": source_path, "sha256": hashlib.sha256(source).hexdigest()},
        "evidence": evidence, "collection_path": path, "record_count": len(results), "records": results,
        "summary": {
            "exceeds_maximum": statuses.count("exceeds_supplied_maximum"),
            "incorrect_increment": statuses.count("does_not_match_supplied_increment"),
            "inconclusive": statuses.count("inconclusive_invalid_or_missing_value"),
        },
        "limitations": "Compares only selected supplied fields and criteria. Does not verify inputs, units, "
                       "load cases, engineering assumptions, source completeness or design compliance.",
    }
