"""Extract explicitly selected, provenance-labelled spreadsheet or CSV rows."""

from __future__ import annotations

import csv
from hashlib import sha256
from io import BytesIO, StringIO
import math
from typing import Any
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.electrical.cable_design.thermal_installations import _integer


def extract_source_rows(data: object, source_bytes: bytes) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {
        "source_path", "source_format", "source_evidence", "header_row",
        "first_data_row", "last_data_row", "columns",
    }
    check_keys(data, keys - {"source_evidence"}, keys | {"sheet_name"}, "input")
    path = text(data["source_path"], "source_path")
    source_format = text(data["source_format"], "source_format")
    evidence = text(data["source_evidence"], "source_evidence") if data.get("source_evidence") is not None else None
    missing_inputs = ["source_evidence"] if evidence is None else []
    if source_format not in ("xlsx", "csv"):
        raise InputError("source_format must be xlsx or csv")
    if (source_format == "xlsx") != ("sheet_name" in data):
        raise InputError("sheet_name is required for xlsx and not permitted for csv")
    header_row = _integer(data["header_row"], "header_row", 1, 1000000)
    first = _integer(data["first_data_row"], "first_data_row", 1, 1000000)
    last = _integer(data["last_data_row"], "last_data_row", 1, 1000000)
    if not header_row < first <= last or last - first >= 10000:
        raise InputError("data rows must follow the header and contain at most 10000 rows")
    raw_columns = sequence(data["columns"], "columns")
    if not raw_columns or len(raw_columns) > 256:
        raise InputError("columns must contain between 1 and 256 entries")
    columns = []
    seen_names = set()
    seen_columns = set()
    for index, raw in enumerate(raw_columns):
        label = f"columns[{index}]"
        column = mapping(raw, label)
        fields = {"name", "column", "expected_header", "unit", "allow_blank"}
        check_keys(column, fields - {"unit"}, fields, label)
        name = text(column["name"], f"{label}.name")
        letter = text(column["column"], f"{label}.column")
        if not letter.isascii() or not letter.isalpha() or letter != letter.upper():
            raise InputError(f"{label}.column must be uppercase column letters")
        try:
            column_index = column_index_from_string(letter)
        except ValueError as exc:
            raise InputError(f"{label}.column is invalid") from exc
        if column_index > 16384:
            raise InputError(f"{label}.column is outside the supported range")
        if name in seen_names or column_index in seen_columns:
            raise InputError(f"{label} duplicates a selected name or column")
        seen_names.add(name)
        seen_columns.add(column_index)
        allow_blank = column["allow_blank"]
        if not isinstance(allow_blank, bool):
            raise InputError(f"{label}.allow_blank must be a boolean")
        unit = text(column["unit"], f"{label}.unit") if column.get("unit") is not None else None
        if unit is None:
            missing_inputs.append(f"{label}.unit")
        columns.append({
            "name": name, "index": column_index, "column": get_column_letter(column_index),
            "header": text(column["expected_header"], f"{label}.expected_header"),
            "unit": unit, "allow_blank": allow_blank,
        })

    def literal(value: object, label: str, allow_blank: bool, is_formula: bool = False) -> object:
        if is_formula:
            raise InputError(f"{label} is a formula; independently verify its value")
        if value is None or value == "":
            if not allow_blank:
                raise InputError(f"{label} is blank")
            return None
        if not isinstance(value, (str, int, float, bool)):
            raise InputError(f"{label} is not a supported literal text, number or boolean")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                finite = math.isfinite(value)
            except OverflowError as exc:
                raise InputError(f"{label} must be finite") from exc
            if not finite:
                raise InputError(f"{label} must be finite")
        return value

    rows = []
    if source_format == "csv":
        try:
            source_text = source_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise InputError("CSV must be UTF-8 encoded") from exc
        reader = csv.reader(StringIO(source_text, newline=""), strict=True)
        try:
            for record_index, record in enumerate(reader, 1):
                if record_index < header_row:
                    continue
                if record_index == header_row:
                    for column in columns:
                        if column["index"] > len(record) or record[column["index"] - 1] != column["header"]:
                            raise InputError(f"CSV header at {column['column']}{header_row} does not match expected_header")
                if first <= record_index <= last:
                    values = {}
                    for column in columns:
                        if column["index"] > len(record):
                            raise InputError(f"CSV record {record_index} has no column {column['column']}")
                        value = literal(record[column["index"] - 1], f"CSV {column['column']}{record_index}", column["allow_blank"])
                        values[column["name"]] = {"value": value, "source_cell": f"{column['column']}{record_index}", "unit": column["unit"]}
                    rows.append({"source_row": record_index, "values": values})
                if record_index >= last:
                    break
        except csv.Error as exc:
            raise InputError(f"CSV parsing failed: {exc}") from exc
    else:
        sheet_name = text(data["sheet_name"], "sheet_name")
        try:
            workbook = load_workbook(BytesIO(source_bytes), read_only=True, data_only=False)
        except (BadZipFile, KeyError, ValueError, ParseError) as exc:
            raise InputError(f"could not read XLSX workbook: {exc}") from exc
        try:
            if sheet_name not in workbook.sheetnames:
                raise InputError(f"sheet {sheet_name!r} is not present")
            sheet = workbook[sheet_name]
            if sheet.max_row is not None and last > sheet.max_row:
                raise InputError("last_data_row exceeds the worksheet's reported row count")
            low_col = min(column["index"] for column in columns)
            high_col = max(column["index"] for column in columns)
            header_cells = next(sheet.iter_rows(
                min_row=header_row, max_row=header_row, min_col=low_col, max_col=high_col,
            ), ())
            for column in columns:
                if not header_cells:
                    raise InputError("header_row exceeds the worksheet's reported row count")
                cell = header_cells[column["index"] - low_col]
                coordinate = f"{column['column']}{header_row}"
                header = literal(cell.value, f"{sheet_name}!{coordinate}", False, cell.data_type == "f")
                if header != column["header"]:
                    raise InputError(f"header at {sheet_name}!{coordinate} does not match expected_header")
            for row_number, cells in enumerate(sheet.iter_rows(
                min_row=first, max_row=last, min_col=low_col, max_col=high_col,
            ), first):
                values = {}
                for column in columns:
                    cell = cells[column["index"] - low_col]
                    coordinate = f"{column['column']}{row_number}"
                    value = literal(cell.value, f"{sheet_name}!{coordinate}", column["allow_blank"], cell.data_type == "f")
                    values[column["name"]] = {"value": value, "source_cell": f"{sheet_name}!{coordinate}", "unit": column["unit"]}
                rows.append({"source_row": row_number, "values": values})
        finally:
            workbook.close()
    if len(rows) != last - first + 1:
        raise InputError("the selected source does not contain every requested data row")
    return {
        "status": "partial", "source_path": path, "source_format": source_format,
        "source_evidence": evidence, "sha256": sha256(source_bytes).hexdigest(), "missing_inputs": missing_inputs,
        "rows": rows,
        "limitations": (
            "Copies selected literal source values only. CSV values remain text; units are "
            "caller labels, not conversions. The selected rows, governing document, source "
            "accuracy and applicability are not verified. CSV row numbers are record indices, "
            "not physical line numbers when quoted fields span lines."
        ),
    }
