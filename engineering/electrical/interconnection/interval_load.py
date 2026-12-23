"""Compare capacity with a minimum from explicitly selected load intervals."""

from __future__ import annotations

import csv
from datetime import datetime, time, timedelta
import io
import math
from typing import Any
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _timestamp(value: object, label: str) -> datetime:
    value = text(value, label)
    try:
        result = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S")
    except ValueError as exc:
        raise InputError(f"{label} must be a local YYYY-MM-DDTHH:MM:SS timestamp") from exc
    if result.isoformat() != value:
        raise InputError(f"{label} must be a local YYYY-MM-DDTHH:MM:SS timestamp")
    return result


def _time(value: object, label: str) -> time:
    value = text(value, label)
    try:
        result = datetime.strptime(value, "%H:%M").time()
    except ValueError as exc:
        raise InputError(f"{label} must use HH:MM") from exc
    if result.strftime("%H:%M") != value:
        raise InputError(f"{label} must use HH:MM")
    return result


def check_interval_load(data: object, csv_text: str) -> dict[str, Any]:
    """Review a fixed-clock interval series against caller-supplied criteria."""
    data = mapping(data, "input")
    keys = {
        "csv_path", "source_evidence", "criteria_evidence", "period_start",
        "period_end_exclusive", "cadence_minutes", "window_start", "window_end",
        "window_end_inclusive", "capacity_kw", "capacity_evidence",
        "exclusions", "exclusions_confirmed", "exclusions_review_evidence",
    }
    optional = {"capacity_kw", "capacity_evidence", "source_evidence", "criteria_evidence",
                "exclusions_confirmed", "exclusions_review_evidence"}
    check_keys(data, keys - optional, keys, "input")
    csv_path = text(data["csv_path"], "csv_path")
    source = (text(data["source_evidence"], "source_evidence")
              if data.get("source_evidence") is not None else None)
    criteria = (text(data["criteria_evidence"], "criteria_evidence")
                if data.get("criteria_evidence") is not None else None)
    missing_inputs = [key for key in ("capacity_kw", "capacity_evidence", "source_evidence",
                                      "criteria_evidence", "exclusions_confirmed",
                                      "exclusions_review_evidence") if data.get(key) is None]
    capacity_evidence = (text(data["capacity_evidence"], "capacity_evidence")
                         if data.get("capacity_evidence") is not None else None)
    review_evidence = (text(data["exclusions_review_evidence"], "exclusions_review_evidence")
                       if data.get("exclusions_review_evidence") is not None else None)
    start = _timestamp(data["period_start"], "period_start")
    end = _timestamp(data["period_end_exclusive"], "period_end_exclusive")
    if start.time() != time.min or end.time() != time.min or end <= start:
        raise InputError("period boundaries must be increasing local midnights")
    cadence = number(data["cadence_minutes"], "cadence_minutes")
    if not cadence.is_integer() or cadence > 1440 or 1440 % int(cadence):
        raise InputError("cadence_minutes must be a positive integer divisor of 1440")
    step = timedelta(minutes=int(cadence))
    expected_count = (end - start) // step
    if expected_count > 1_000_000:
        raise InputError("period exceeds the supported one million intervals")
    window_start = _time(data["window_start"], "window_start")
    window_end = _time(data["window_end"], "window_end")
    if window_end <= window_start:
        raise InputError("window_end must be later than window_start on the same day")
    inclusive = data["window_end_inclusive"]
    confirmed = data.get("exclusions_confirmed")
    if not isinstance(inclusive, bool) or (confirmed is not None and not isinstance(confirmed, bool)):
        raise InputError("window_end_inclusive must be a boolean and exclusions_confirmed must be a boolean or null")
    capacity = number(data["capacity_kw"], "capacity_kw") if data.get("capacity_kw") is not None else None

    exclusions: list[tuple[datetime, datetime, str, str]] = []
    for index, raw in enumerate(sequence(data["exclusions"], "exclusions")):
        label = f"exclusions[{index}]"
        item = mapping(raw, label)
        exclusion_keys = {"start", "end_exclusive", "reason", "evidence"}
        check_keys(item, exclusion_keys, exclusion_keys, label)
        first = _timestamp(item["start"], f"{label}.start")
        last = _timestamp(item["end_exclusive"], f"{label}.end_exclusive")
        if not (start <= first < last <= end) or (first - start) % step or (last - start) % step:
            raise InputError(f"{label} must be inside the period and aligned to the cadence")
        exclusions.append((first, last, text(item["reason"], f"{label}.reason"),
                           text(item["evidence"], f"{label}.evidence")))
    exclusions.sort()
    if any(current[0] < prior[1] for prior, current in zip(exclusions, exclusions[1:])):
        raise InputError("exclusions must not overlap")

    reader = csv.DictReader(io.StringIO(csv_text))
    if reader.fieldnames != ["timestamp", "load_kw"]:
        raise InputError("CSV header must be exactly timestamp,load_kw")
    readings: dict[datetime, float] = {}
    for row_number, row in enumerate(reader, 2):
        if None in row or row.get("timestamp") is None or row.get("load_kw") is None:
            raise InputError(f"CSV row {row_number} must have exactly two fields")
        stamp = _timestamp(row["timestamp"], f"CSV row {row_number} timestamp")
        if not start <= stamp < end or (stamp - start) % step:
            raise InputError(f"CSV row {row_number} timestamp is outside the period or off cadence")
        if stamp in readings:
            raise InputError(f"CSV row {row_number} duplicates timestamp {stamp.isoformat()}")
        try:
            load = float(row["load_kw"])
        except ValueError as exc:
            raise InputError(f"CSV row {row_number} load_kw must be numeric") from exc
        if not math.isfinite(load):
            raise InputError(f"CSV row {row_number} load_kw must be finite")
        readings[stamp] = load

    missing: list[str] = []
    candidates: list[tuple[float, datetime]] = []
    excluded_count = 0
    exclusion_index = 0
    for index in range(expected_count):
        stamp = start + index * step
        while exclusion_index < len(exclusions) and stamp >= exclusions[exclusion_index][1]:
            exclusion_index += 1
        if exclusion_index < len(exclusions) and exclusions[exclusion_index][0] <= stamp:
            excluded_count += 1
            continue
        if stamp not in readings:
            missing.append(stamp.isoformat())
            continue
        if window_start <= stamp.time() and (
            stamp.time() <= window_end if inclusive else stamp.time() < window_end
        ):
            candidates.append((readings[stamp], stamp))
    minimum = min(candidates) if candidates else None
    exclusions_supported = confirmed is True and review_evidence is not None
    minimum_complete = (not missing and exclusions_supported and minimum is not None
                        and source is not None and criteria is not None)
    outcome = "inconclusive"
    if not missing_inputs and exclusions_supported and minimum is not None:
        if capacity is not None and capacity > minimum[0]:
            outcome = "fail"
        elif minimum_complete:
            outcome = "pass"
    return {
        "status": "partial",
        "comparison": outcome,
        "missing_inputs": missing_inputs,
        "minimum_load_kw": minimum[0] if minimum else None,
        "minimum_timestamp": minimum[1].isoformat() if minimum else None,
        "minimum_complete": minimum_complete,
        "capacity_kw": capacity,
        "selected_interval_count": len(candidates),
        "expected_interval_count": expected_count,
        "provided_interval_count": len(readings),
        "excluded_interval_count": excluded_count,
        "missing_nonexcluded_interval_count": len(missing),
        "first_missing_timestamps": missing[:20],
        "exclusions_confirmed": confirmed,
        "exclusions_review_evidence": review_evidence,
        "exclusions": [
            {"start": first.isoformat(), "end_exclusive": last.isoformat(),
             "reason": reason, "evidence": evidence}
            for first, last, reason, evidence in exclusions
        ],
        "period_start": start.isoformat(),
        "period_end_exclusive": end.isoformat(),
        "cadence_minutes": int(cadence),
        "window_start": data["window_start"],
        "window_end": data["window_end"],
        "window_end_inclusive": inclusive,
        "csv_path": csv_path,
        "source_evidence": source,
        "criteria_evidence": criteria,
        "capacity_evidence": capacity_evidence,
        "limitations": "Fixed local clock without DST handling; input and exclusions are not independently verified. Not an interconnection approval.",
    }


def check_interval_load_workbook(data: object, workbook_bytes: bytes) -> dict[str, Any]:
    """Review explicitly selected XLSX cells using the same checks as CSV."""
    data = mapping(data, "input")
    if "csv_path" in data:
        raise InputError("provide either csv_path or xlsx_path, not both")
    fields = {
        "xlsx_path", "sheet_name", "timestamp_column", "load_column",
        "first_data_row", "last_data_row",
    }
    missing = fields - data.keys()
    if missing:
        raise InputError(f"input is missing: {', '.join(sorted(missing))}")
    path = text(data["xlsx_path"], "xlsx_path")
    sheet_name = text(data["sheet_name"], "sheet_name")
    columns = []
    for field in ("timestamp_column", "load_column"):
        column = text(data[field], field)
        try:
            index = column_index_from_string(column)
        except ValueError as exc:
            raise InputError(f"{field} must be an Excel column letter") from exc
        if index > 16384:
            raise InputError(f"{field} exceeds the XLSX column limit")
        columns.append(index)
    if columns[0] == columns[1]:
        raise InputError("timestamp_column and load_column must differ")
    rows = []
    for field in ("first_data_row", "last_data_row"):
        value = data[field]
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1_048_576:
            raise InputError(f"{field} must be a valid positive XLSX row number")
        rows.append(value)
    first_row, last_row = rows
    if first_row > last_row or last_row - first_row + 1 > 1_000_000:
        raise InputError("row range must be increasing and contain at most one million rows")

    try:
        workbook = load_workbook(io.BytesIO(workbook_bytes), read_only=True, data_only=False)
    except (BadZipFile, KeyError, ValueError, ParseError) as exc:
        raise InputError(f"could not read XLSX workbook: {exc}") from exc
    try:
        if sheet_name not in workbook.sheetnames:
            raise InputError(f"worksheet {sheet_name!r} not found")
        sheet = workbook[sheet_name]
        if sheet.max_row is not None and last_row > sheet.max_row:
            raise InputError("last_data_row exceeds the worksheet's reported row count")
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["timestamp", "load_kw"])
        row_by_timestamp: dict[str, int] = {}
        low_col, high_col = sorted(columns)
        processed_rows = 0
        for row_number, cells in enumerate(
            sheet.iter_rows(
                min_row=first_row, max_row=last_row,
                min_col=low_col, max_col=high_col,
            ),
            first_row,
        ):
            timestamp_cell = cells[columns[0] - low_col]
            load_cell = cells[columns[1] - low_col]
            if timestamp_cell.data_type == "f" or load_cell.data_type == "f":
                raise InputError(f"worksheet row {row_number} contains a formula; provide verified values")
            timestamp = timestamp_cell.value
            if isinstance(timestamp, datetime):
                timestamp = timestamp.isoformat()
            elif not isinstance(timestamp, str):
                raise InputError(f"worksheet row {row_number} timestamp must be a date-time or ISO text")
            timestamp = _timestamp(timestamp, f"worksheet row {row_number} timestamp").isoformat()
            value = load_cell.value
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InputError(f"worksheet row {row_number} load must be numeric kW")
            writer.writerow([timestamp, value])
            row_by_timestamp[timestamp] = row_number
            processed_rows += 1
        if processed_rows != last_row - first_row + 1:
            raise InputError("worksheet did not provide every row in the selected range")
    finally:
        workbook.close()

    csv_config = {key: value for key, value in data.items() if key not in fields}
    csv_config["csv_path"] = path
    report = check_interval_load(csv_config, output.getvalue())
    del report["csv_path"]
    report["workbook"] = {
        "path": path,
        "sheet_name": sheet_name,
        "timestamp_column": get_column_letter(columns[0]),
        "load_column": get_column_letter(columns[1]),
        "first_data_row": first_row,
        "last_data_row": last_row,
    }
    minimum_stamp = report["minimum_timestamp"]
    if minimum_stamp is not None:
        row = row_by_timestamp[minimum_stamp]
        report["minimum_timestamp_cell"] = f"{get_column_letter(columns[0])}{row}"
        report["minimum_load_cell"] = f"{get_column_letter(columns[1])}{row}"
    else:
        report["minimum_timestamp_cell"] = None
        report["minimum_load_cell"] = None
    return report
