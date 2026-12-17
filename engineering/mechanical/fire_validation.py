"""Partial fire-test time-series, validation, and assembly-evidence reviews."""

from __future__ import annotations

import csv
from decimal import Decimal, localcontext
from hashlib import sha256
import io
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool):
        raise InputError(f"{label} must be a finite number")
    try:
        result = float(value) if isinstance(value, (str, int, float)) else math.nan
    except (ValueError, OverflowError) as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite number")
    return result


def analyze_fire_timeseries(data: object, source: bytes) -> dict[str, Any]:
    """Interpolate first observed crossings of caller-supplied rise criteria."""
    data = mapping(data, "input")
    keys = {"series_path", "time_column", "time_unit", "temperature_unit", "criteria"}
    check_keys(data, keys, keys, "input")
    path = text(data["series_path"], "series_path")
    time_column = text(data["time_column"], "time_column")
    time_unit = text(data["time_unit"], "time_unit")
    temperature_unit = text(data["temperature_unit"], "temperature_unit")
    if time_unit not in {"min", "s"} or temperature_unit not in {"C", "F"}:
        raise InputError("time_unit must be min or s and temperature_unit must be C or F")
    raw_criteria = sequence(data["criteria"], "criteria")
    if not 1 <= len(raw_criteria) <= 100:
        raise InputError("criteria must contain 1 to 100 entries")
    criteria = []
    seen = set()
    for i, raw in enumerate(raw_criteria):
        label = f"criteria[{i}]"
        item = mapping(raw, label)
        fields = {"id", "column", "baseline", "limit_rise", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in seen:
            raise InputError(f"{label}.id duplicates another criterion")
        seen.add(ident.casefold())
        baseline = _finite(item["baseline"], f"{label}.baseline")
        rise = number(item["limit_rise"], f"{label}.limit_rise")
        threshold = baseline + rise
        if not math.isfinite(threshold):
            raise InputError(f"{label} threshold is outside the supported range")
        criteria.append({"id": ident, "column": text(item["column"], f"{label}.column"),
                         "baseline": baseline, "limit_rise": rise, "threshold": threshold,
                         "evidence": text(item["evidence"], f"{label}.evidence")})

    try:
        contents = source.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("series must be UTF-8 CSV") from exc
    reader = csv.DictReader(line for line in io.StringIO(contents) if not line.lstrip().startswith("#"))
    headers = reader.fieldnames
    if not headers or len(headers) != len(set(headers)):
        raise InputError("CSV must have distinct column headers")
    columns = {time_column, *(item["column"] for item in criteria)}
    if not columns.issubset(headers):
        raise InputError(f"CSV missing columns: {', '.join(sorted(columns - set(headers)))}")
    rows = []
    for i, row in enumerate(reader):
        if i >= 100000:
            raise InputError("CSV exceeds 100000 rows")
        if None in row:
            raise InputError(f"CSV row {i + 2} has extra values")
        values = {column: _finite(row[column], f"CSV row {i + 2} {column}") for column in columns}
        if rows and values[time_column] <= rows[-1][time_column]:
            raise InputError("CSV times must be strictly increasing")
        rows.append(values)
    if len(rows) < 2:
        raise InputError("CSV must contain at least two samples")

    results = []
    for item in criteria:
        col, threshold = item["column"], item["threshold"]
        result = dict(item, crossing_time=None, crossing_status="not_reached")
        if rows[0][col] >= threshold:
            result["crossing_status"] = "at_or_before_first_sample"
        else:
            for left, right in zip(rows, rows[1:]):
                if left[col] < threshold <= right[col]:
                    numerator = threshold - left[col]
                    denominator = right[col] - left[col]
                    if not math.isfinite(numerator) or not math.isfinite(denominator):
                        raise InputError("crossing bracket is outside the supported range")
                    fraction = numerator / denominator
                    crossing = left[time_column] + fraction * (right[time_column] - left[time_column])
                    if not math.isfinite(crossing):
                        raise InputError("calculated crossing time is outside the supported range")
                    result.update(crossing_time=crossing, crossing_status="interpolated",
                                  bracket_times=[left[time_column], right[time_column]])
                    result["values_at_crossing"] = {
                        other: left[other] + fraction * (right[other] - left[other])
                        for other in sorted(columns) if other != time_column
                    }
                    if not all(math.isfinite(value) for value in result["values_at_crossing"].values()):
                        raise InputError("interpolated value is outside the supported range")
                    break
        results.append(result)
    observed = [result for result in results if result["crossing_time"] is not None]
    censored = any(result["crossing_status"] == "at_or_before_first_sample" for result in results)
    earliest = min((result["crossing_time"] for result in observed), default=None)
    governing = ([result["id"] for result in observed if result["crossing_time"] == earliest]
                 if earliest is not None and not censored else [])
    return {"status": "partial", "series_path": path, "series_sha256": sha256(source).hexdigest(),
            "time_unit": time_unit, "temperature_unit": temperature_unit,
            "sample_count": len(rows), "sample_time_range": [rows[0][time_column], rows[-1][time_column]],
            "criteria": results, "governing_criteria": governing,
            "limitations": "First observed crossings assume linear change between samples. "
            "No extrapolation, source verification, unit conversion, code interpretation or approval is performed. "
            "A first sample at or above a limit is left-censored; governance cannot be established."}


def compare_fire_validation(data: object) -> dict[str, Any]:
    """Compare a caller-selected prediction and admissible test value."""
    data = mapping(data, "input")
    required = {"prediction", "prediction_source", "test_value", "test_source", "unit",
                "acceptance_fraction", "criterion_source", "uncertainty_components"}
    check_keys(data, required, required | {"amendment", "use_amendment"}, "input")
    prediction = number(data["prediction"], "prediction", allow_zero=True)
    original = number(data["test_value"], "test_value")
    fraction = number(data["acceptance_fraction"], "acceptance_fraction", allow_zero=True)
    use_amendment = data.get("use_amendment", False)
    if not isinstance(use_amendment, bool):
        raise InputError("use_amendment must be a boolean")
    amendment = None
    if "amendment" in data:
        raw = mapping(data["amendment"], "amendment")
        keys = {"value", "source", "reissued_report", "calibration_certificate", "supersession_statement"}
        check_keys(raw, keys, keys, "amendment")
        amendment = {"value": number(raw["value"], "amendment.value"),
                     "source": text(raw["source"], "amendment.source")}
        for key in ("reissued_report", "calibration_certificate", "supersession_statement"):
            amendment[key] = None if raw[key] is None else text(raw[key], f"amendment.{key}")
        amendment["documentation_supplied_by_caller"] = all(amendment[key] is not None
            for key in ("reissued_report", "calibration_certificate", "supersession_statement"))
    if use_amendment and (amendment is None or not amendment["documentation_supplied_by_caller"]):
        raise InputError("amended value requires caller-supplied references for reissue, calibration and supersession")
    adopted = amendment["value"] if use_amendment and amendment is not None else original
    components = []
    for i, raw in enumerate(sequence(data["uncertainty_components"], "uncertainty_components")):
        label = f"uncertainty_components[{i}]"
        item = mapping(raw, label)
        keys = {"id", "value", "source"}
        check_keys(item, keys, keys, label)
        components.append({"id": text(item["id"], f"{label}.id"),
                           "value": number(item["value"], f"{label}.value", allow_zero=True),
                           "source": text(item["source"], f"{label}.source")})
    if not components or len({item["id"].casefold() for item in components}) != len(components):
        raise InputError("uncertainty_components must contain distinct entries")
    uncertainty = math.hypot(*(item["value"] for item in components))
    with localcontext() as context:
        context.prec = 50
        decimal_prediction = Decimal(str(prediction))
        decimal_adopted = Decimal(str(adopted))
        decimal_error = decimal_prediction - decimal_adopted
        decimal_limit = Decimal(str(fraction)) * decimal_adopted
        variance = sum((Decimal(str(item["value"])) ** 2 for item in components), Decimal(0))
        error = float(decimal_error)
        limit = float(decimal_limit)
        maximum = float(decimal_adopted + decimal_limit)
        primary_met = abs(decimal_error) <= decimal_limit
        within_uncertainty = decimal_error ** 2 <= variance
    if not all(math.isfinite(x) for x in (uncertainty, error, limit, maximum)):
        raise InputError("calculated comparison is outside the supported range")
    return {"status": "partial", "unit": text(data["unit"], "unit"),
            "prediction": prediction, "prediction_source": text(data["prediction_source"], "prediction_source"),
            "original_test_value": original, "test_source": text(data["test_source"], "test_source"),
            "amendment": amendment, "adopted_test_value": adopted,
            "adopted_source": "amendment" if use_amendment else "original",
            "signed_error": error, "absolute_error": abs(error),
            "acceptance_fraction": fraction, "acceptance_limit": limit,
            "criterion_source": text(data["criterion_source"], "criterion_source"),
            "primary_criterion_met": primary_met,
            "uncertainty_components": components, "validation_uncertainty": uncertainty,
            "within_uncertainty": within_uncertainty, "maximum_prediction_meeting_criterion": maximum,
            "limitations": "Caller-supplied values, sources, amendment documentation, independence and "
            "applicability are not verified. Criterion and uncertainty are separate comparisons; "
            "this is not a certification or an unqualified validation claim."}


def review_fire_assembly(data: object) -> dict[str, Any]:
    """Compare caller-transcribed test, model and certification attributes."""
    data = mapping(data, "input")
    check_keys(data, {"assembly_id", "attributes"},
               {"assembly_id", "attributes", "required_attributes", "model_scope"}, "input")
    required = None
    if "required_attributes" in data:
        required = [text(value, "required_attributes item")
                    for value in sequence(data["required_attributes"], "required_attributes")]
        if not 1 <= len(required) <= 100 or len({name.casefold() for name in required}) != len(required):
            raise InputError("required_attributes must contain 1 to 100 distinct names")
    model_scope = text(data["model_scope"], "model_scope") if "model_scope" in data else None
    raw_attributes = sequence(data["attributes"], "attributes")
    if not 1 <= len(raw_attributes) <= 100:
        raise InputError("attributes must contain 1 to 100 entries")
    results = []
    seen = set()
    for i, raw in enumerate(raw_attributes):
        label = f"attributes[{i}]"
        item = mapping(raw, label)
        check_keys(item, {"name", "test", "model", "certification"},
                   {"name", "test", "model", "certification"}, label)
        name = text(item["name"], f"{label}.name")
        if name.casefold() in seen:
            raise InputError(f"{label}.name duplicates another attribute")
        seen.add(name.casefold())
        entries = {}
        for role in ("test", "model", "certification"):
            if item[role] is None:
                entries[role] = None
                continue
            entry = mapping(item[role], f"{label}.{role}")
            keys = {"value", "unit", "source"}
            check_keys(entry, keys, keys, f"{label}.{role}")
            value = entry["value"]
            if isinstance(value, str):
                value = text(value, f"{label}.{role}.value")
            else:
                value = _finite(value, f"{label}.{role}.value")
            entries[role] = {"value": value, "unit": text(entry["unit"], f"{label}.{role}.unit"),
                             "source": text(entry["source"], f"{label}.{role}.source")}
        present = [entry for entry in entries.values() if entry is not None]
        incomplete = len(present) < 3
        if len({entry["unit"] for entry in present}) > 1:
            comparison = "incomparable_units_incomplete" if incomplete else "incomparable_units"
        elif len({entry["value"] for entry in present}) > 1:
            comparison = "different_values_incomplete" if incomplete else "different_values"
        elif incomplete:
            comparison = "missing"
        else:
            comparison = "agree_unverified"
        results.append({"name": name, "comparison": comparison, **entries})
    missing = [name for name in required if name.casefold() not in seen] if required is not None else []
    return {"status": "partial", "assembly_id": text(data["assembly_id"], "assembly_id"),
            "model_scope": model_scope, "attributes": results,
            "coverage": {"required_attributes": required, "missing_attributes": missing,
                         "comparison": ("not_declared" if required is None else
                                        "missing_required_attributes" if missing else
                                        "required_attributes_present_unverified")},
            "limitations": "Compares only caller-transcribed attributes exactly; sources, applicability, "
            "model scope, required-attribute completeness, tolerances, units and categorical equivalence "
            "require independent review. Required attributes present does not mean evidence agrees. "
            "Agreement is not certification or proof of conformance."}
