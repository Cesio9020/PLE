"""Review an explicitly specified ZIP package's file and format structure."""

from __future__ import annotations

import hashlib
import io
import csv
import json
import math
import zipfile
import zlib
from xml.etree import ElementTree

import ezdxf
from openpyxl import load_workbook
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


MAX_MEMBERS = 10000
MAX_UNCOMPRESSED = 512 * 1024 * 1024
JSON_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def _finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _row_key_value(value: object) -> bool:
    return (isinstance(value, str) and bool(value.strip())) or _finite_number(value)


def _json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _json_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("JSON numbers must be finite")
    return result


def _json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def _json_matches(value: object, kind: str) -> bool:
    if kind == "null":
        return value is None
    if kind == "boolean":
        return isinstance(value, bool)
    if kind in {"number", "integer"}:
        return not isinstance(value, bool) and isinstance(value, (int, float) if kind == "number" else int)
    return isinstance(value, {"object": dict, "array": list, "string": str}[kind])


def _bounded_zip(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    members = archive.infolist()
    if len(members) > MAX_MEMBERS or sum(item.file_size for item in members) > MAX_UNCOMPRESSED:
        raise ValueError("archive exceeds review limits")
    return members


def review_package(data: object, contents: bytes, contract_sources: dict[str, bytes] | None = None) -> dict:
    """Compare a ZIP and selected file structures to a caller-supplied contract."""
    data = mapping(data, "input")
    fields = {"archive_path", "evidence", "files"}
    check_keys(data, fields, fields, "input")
    path = text(data["archive_path"], "archive_path")
    evidence = text(data["evidence"], "evidence")
    specs = {}
    source_hashes = {}

    def contract_source(value: object, label: str) -> bytes:
        source_path = text(value, label)
        if contract_sources is None or source_path not in contract_sources:
            raise InputError(f"{label}: source bytes not supplied for {source_path}")
        source = contract_sources[source_path]
        if not isinstance(source, bytes):
            raise InputError(f"{label}: source must be bytes")
        source_hashes[source_path] = hashlib.sha256(source).hexdigest()
        return source

    def header_list(value: object, label: str) -> list[str]:
        headers = [text(header, label) for header in sequence(value, label)]
        if not headers or len(headers) != len(set(headers)):
            raise InputError(f"{label} must be nonempty and distinct")
        return headers

    for raw in sequence(data["files"], "files"):
        row = mapping(raw, "file")
        check_keys(row, {"name", "format"},
                   {"name", "format", "sheets", "key_value_sheets", "allow_extra_sheets",
                    "headers", "required_fields", "schema_path", "template_path", "row_coverage"},
                   "file")
        name = text(row["name"], "file.name")
        kind = text(row["format"], f"{name}.format")
        if "/" in name or "\\" in name or name in (".", "..") or name in specs:
            raise InputError("file names must be distinct root-level names")
        if kind not in {"xlsx", "dxf", "pdf", "markdown", "csv", "json"}:
            raise InputError(f"{name}: unsupported format {kind!r}")
        if not name.lower().endswith("." + ("md" if kind == "markdown" else kind)):
            raise InputError(f"{name}: extension does not match format")
        if kind != "xlsx" and any(
            key in row for key in ("sheets", "template_path", "key_value_sheets", "allow_extra_sheets",
                                   "row_coverage")
        ):
            raise InputError(f"{name}: sheet options are only supported for XLSX")
        if kind != "csv" and ("headers" in row or "schema_path" in row):
            raise InputError(f"{name}: headers and schema_path are only supported for CSV")
        if kind != "json" and "required_fields" in row:
            raise InputError(f"{name}: required_fields are only supported for JSON")
        required_fields = {}
        if kind == "json":
            for key, raw_type in mapping(row.get("required_fields", {}), f"{name}.required_fields").items():
                key = text(key, f"{name} field name")
                field_type = text(raw_type, f"{name}.{key} type")
                if field_type not in JSON_TYPES:
                    raise InputError(f"{name}.{key}: unsupported JSON type {field_type!r}")
                if key in required_fields:
                    raise InputError(f"{name}: required field names must be distinct")
                required_fields[key] = field_type
        headers = []
        if kind == "csv":
            if ("headers" in row) == ("schema_path" in row):
                raise InputError(f"{name}: provide exactly one of headers or schema_path")
            if "schema_path" in row:
                source = contract_source(row["schema_path"], f"{name}.schema_path")
                if len(source) > 1_000_000:
                    raise InputError(f"{name}: CSV schema exceeds 1 MB")
                try:
                    schema = mapping(json.loads(source.decode("utf-8-sig"), object_pairs_hook=_json_object,
                                                parse_float=_json_float, parse_constant=_json_constant),
                                     f"{name} CSV schema")
                except (UnicodeDecodeError, ValueError) as exc:
                    raise InputError(f"{name}: invalid CSV schema: {exc}") from exc
                headers = header_list(schema.get("columns"), f"{name} schema columns")
            else:
                headers = header_list(row["headers"], f"{name} headers")
        sheets = {}
        key_value_sheets = {}
        coverage = {}
        allow_extra_sheets = False
        if kind == "xlsx":
            allow_extra_sheets = row.get("allow_extra_sheets", False)
            if not isinstance(allow_extra_sheets, bool):
                raise InputError(f"{name}: allow_extra_sheets must be a boolean")
            if "template_path" in row and ("sheets" in row or "key_value_sheets" in row):
                raise InputError(f"{name}: template_path cannot be combined with sheet specifications")
            if "template_path" in row:
                source = contract_source(row["template_path"], f"{name}.template_path")
                try:
                    with zipfile.ZipFile(io.BytesIO(source)) as template_archive:
                        members = _bounded_zip(template_archive)
                        if len({item.filename for item in members}) != len(members):
                            raise ValueError("template has duplicate ZIP members")
                    workbook = load_workbook(io.BytesIO(source), read_only=True, data_only=False)
                    try:
                        for sheet in workbook:
                            if sheet.max_column is None or sheet.max_column > 16384:
                                raise ValueError(f"{sheet.title}: invalid template column dimensions")
                            values = list(next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ()))
                            while values and values[-1] is None:
                                values.pop()
                            sheets[sheet.title] = header_list(values, f"{sheet.title} template headers")
                    finally:
                        workbook.close()
                except (ValueError, KeyError, OSError, EOFError, RuntimeError, NotImplementedError,
                        zipfile.BadZipFile, ElementTree.ParseError, zlib.error) as exc:
                    raise InputError(f"{name}: invalid XLSX template: {exc}") from exc
            elif "sheets" in row:
                for sheet, raw_headers in mapping(row["sheets"], f"{name}.sheets").items():
                    sheet = text(sheet, "sheet name")
                    sheets[sheet] = header_list(raw_headers, f"{sheet} headers")
            for sheet, raw_fields in mapping(row.get("key_value_sheets", {}), f"{name}.key_value_sheets").items():
                sheet = text(sheet, "sheet name")
                if sheet in sheets:
                    raise InputError(f"{name}: sheet {sheet} has two specifications")
                fields = {}
                for key, raw_type in mapping(raw_fields, f"{sheet} keys").items():
                    key = text(key, f"{sheet} key")
                    field_type = text(raw_type, f"{sheet}.{key} type")
                    if field_type not in {"number", "string"}:
                        raise InputError(f"{sheet}.{key}: expected number or string")
                    if key in fields:
                        raise InputError(f"{sheet}: key names must be distinct")
                    fields[key] = field_type
                if not fields:
                    raise InputError(f"{sheet}: key specification must not be empty")
                key_value_sheets[sheet] = fields
            if not sheets and not key_value_sheets:
                raise InputError(f"{name}: sheet specifications must not be empty")
            for raw_check in sequence(row.get("row_coverage", []), f"{name}.row_coverage"):
                check = mapping(raw_check, "row coverage")
                fields = {"sheet", "key_columns", "numeric_columns", "required_rows", "evidence"}
                check_keys(check, fields, fields | {"comparisons"}, "row coverage")
                sheet = text(check["sheet"], "row coverage sheet")
                if sheet in coverage or sheet not in sheets:
                    raise InputError(f"{name}: row coverage sheet must be distinct and have headers specified")
                keys = header_list(check["key_columns"], "row coverage key columns")
                numeric = [text(value, "row coverage numeric column")
                           for value in sequence(check["numeric_columns"], "row coverage numeric columns")]
                if (len(numeric) != len(set(numeric)) or set(keys) & set(numeric)
                        or not set(keys + numeric) <= set(sheets[sheet])):
                    raise InputError(f"{name}: row coverage columns must be distinct specified headers")
                required = []
                raw_rows = sequence(check["required_rows"], "row coverage required_rows")
                if not 1 <= len(raw_rows) <= 5000:
                    raise InputError("row coverage required_rows must contain 1 to 5000 rows")
                for raw_values in raw_rows:
                    values = tuple(sequence(raw_values, "row coverage required row"))
                    if len(values) != len(keys) or not all(_row_key_value(value) for value in values):
                        raise InputError("row coverage required row keys must be nonempty strings or finite numbers")
                    required.append(values)
                if len(required) != len(set(required)):
                    raise InputError("row coverage required rows must be distinct")
                comparisons = []
                pairs = set()
                raw_comparisons = sequence(check.get("comparisons", []), "row coverage comparisons")
                if len(raw_comparisons) > 50:
                    raise InputError("row coverage supports at most 50 comparisons")
                for raw_comparison in raw_comparisons:
                    comparison = mapping(raw_comparison, "row coverage comparison")
                    comparison_fields = {"demand_column", "capacity_column", "evidence"}
                    check_keys(comparison, comparison_fields, comparison_fields, "row coverage comparison")
                    demand = text(comparison["demand_column"], "row coverage demand column")
                    capacity = text(comparison["capacity_column"], "row coverage capacity column")
                    if demand == capacity or demand not in numeric or capacity not in numeric:
                        raise InputError("row coverage comparison must use two distinct numeric columns")
                    if (demand, capacity) in pairs:
                        raise InputError("row coverage comparisons must be distinct")
                    pairs.add((demand, capacity))
                    comparisons.append({"demand_column": demand, "capacity_column": capacity,
                                        "evidence": text(comparison["evidence"], "comparison evidence")})
                coverage[sheet] = {"key_columns": keys, "numeric_columns": numeric,
                                   "required_rows": required, "comparisons": comparisons,
                                   "evidence": text(check["evidence"], "row coverage evidence")}
        specs[name] = {"format": kind, "sheets": sheets, "key_value_sheets": key_value_sheets,
                       "allow_extra_sheets": allow_extra_sheets, "headers": headers,
                       "required_fields": required_fields, "row_coverage": coverage}
    if not specs:
        raise InputError("files must not be empty")
    if not isinstance(contents, bytes):
        raise InputError("archive bytes were not supplied")

    issues = []
    checked = []
    coverage_results = []
    try:
        with zipfile.ZipFile(io.BytesIO(contents)) as archive:
            members = _bounded_zip(archive)
            names = [item.filename for item in members]
            if len(names) != len(set(names)):
                raise ValueError("archive has duplicate member names")
            for name in sorted(set(specs) - set(names)):
                issues.append(f"{name}: required file missing")
            for name in sorted(set(names) - set(specs)):
                issues.append(f"{name}: unexpected archive member")
            for name, spec in specs.items():
                if name not in names:
                    continue
                try:
                    payload = archive.read(name)
                    if spec["format"] == "xlsx":
                        with zipfile.ZipFile(io.BytesIO(payload)) as nested:
                            nested_members = _bounded_zip(nested)
                            if len({item.filename for item in nested_members}) != len(nested_members):
                                raise ValueError("workbook has duplicate ZIP members")
                        workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=False)
                        try:
                            if not spec["allow_extra_sheets"]:
                                for sheet in sorted(set(workbook.sheetnames) - set(spec["sheets"])
                                                    - set(spec["key_value_sheets"])):
                                    issues.append(f"{name}: unexpected sheet {sheet}")
                            for sheet, headers in spec["sheets"].items():
                                coverage = spec["row_coverage"].get(sheet)
                                coverage_result = None
                                if coverage:
                                    coverage_result = {"file": name, "sheet": sheet,
                                                       "evidence": coverage["evidence"],
                                                       "comparisons": coverage["comparisons"],
                                                       "status": "not_evaluated"}
                                    coverage_results.append(coverage_result)
                                if sheet not in workbook.sheetnames:
                                    issues.append(f"{name}: missing sheet {sheet}")
                                    continue
                                width = workbook[sheet].max_column
                                if width is None or width > 16384:
                                    issues.append(f"{name}: {sheet} column dimensions cannot be reviewed")
                                    continue
                                actual = next(workbook[sheet].iter_rows(
                                    min_row=1, max_row=1, max_col=max(width, len(headers)), values_only=True
                                ), ())
                                actual = list(actual)
                                while actual and actual[-1] is None:
                                    actual.pop()
                                if actual != headers:
                                    issues.append(f"{name}: {sheet} headers differ from contract")
                                    continue
                                if coverage and coverage_result is not None:
                                    ws = workbook[sheet]
                                    if ws.max_row is None or ws.max_row > 5001:
                                        issues.append(f"{name}: {sheet} row coverage exceeds 5000 rows or has unknown dimensions")
                                        continue
                                    indices = [headers.index(column) for column in coverage["key_columns"]]
                                    numeric_indices = [headers.index(column) for column in coverage["numeric_columns"]]
                                    required = set(coverage["required_rows"])
                                    seen = set()
                                    before = len(issues)
                                    ws.reset_dimensions()
                                    for row_number, cells in enumerate(
                                        ws.iter_rows(min_row=2, max_row=5002, max_col=len(headers)), 2
                                    ):
                                        if row_number > 5001:
                                            issues.append(f"{name}: {sheet} row coverage exceeds 5000 rows")
                                            break
                                        if all(cell.value is None for cell in cells):
                                            continue
                                        key_cells = [cells[index] for index in indices]
                                        if any(cell.data_type == "f" or not _row_key_value(cell.value)
                                               for cell in key_cells):
                                            issues.append(f"{name}: {sheet} row {row_number} invalid row key")
                                            continue
                                        key = tuple(cell.value for cell in key_cells)
                                        if key in seen:
                                            issues.append(f"{name}: {sheet} row {row_number} duplicate row key {key!r}")
                                        seen.add(key)
                                        for index in numeric_indices:
                                            cell = cells[index]
                                            if cell.data_type == "f" or not _finite_number(cell.value):
                                                issues.append(f"{name}: {sheet} row {row_number} {headers[index]} "
                                                              "must be a literal finite number")
                                        for comparison in coverage["comparisons"]:
                                            demand = cells[headers.index(comparison["demand_column"])]
                                            capacity = cells[headers.index(comparison["capacity_column"])]
                                            if (demand.data_type != "f" and capacity.data_type != "f"
                                                    and _finite_number(demand.value) and _finite_number(capacity.value)
                                                    and demand.value > capacity.value):
                                                issues.append(
                                                    f"{name}: {sheet} row {row_number} {comparison['demand_column']} "
                                                    f"exceeds {comparison['capacity_column']}"
                                                )
                                    missing = required - seen
                                    for key in sorted(missing, key=repr):
                                        issues.append(f"{name}: {sheet} missing required row {key!r}")
                                    coverage_result.update(
                                        status="issues_found" if len(issues) != before else "coverage_matches_unverified",
                                        required_count=len(required), missing_count=len(missing),
                                    )
                        finally:
                            workbook.close()
                        if spec["key_value_sheets"]:
                            workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
                            try:
                                for sheet, fields in spec["key_value_sheets"].items():
                                    if sheet not in workbook.sheetnames:
                                        issues.append(f"{name}: missing sheet {sheet}")
                                        continue
                                    values = {}
                                    for key, value in workbook[sheet].iter_rows(
                                        min_col=1, max_col=2, values_only=True
                                    ):
                                        if not isinstance(key, str) or key not in fields:
                                            continue
                                        if key in values:
                                            issues.append(f"{name}: {sheet} duplicate key {key}")
                                        else:
                                            values[key] = value
                                    for key, field_type in fields.items():
                                        if key not in values:
                                            issues.append(f"{name}: {sheet} missing key {key}")
                                            continue
                                        value = values[key]
                                        valid = (
                                            isinstance(value, str) and bool(value.strip())
                                            if field_type == "string" else
                                            not isinstance(value, bool) and isinstance(value, (int, float))
                                            and math.isfinite(value)
                                        )
                                        if not valid:
                                            issues.append(f"{name}: {sheet} {key} must have a cached {field_type} value")
                            finally:
                                workbook.close()
                    elif spec["format"] == "csv":
                        reader = csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
                        actual = next(reader, [])
                        if actual != spec["headers"]:
                            issues.append(f"{name}: CSV headers differ from contract")
                        for _ in reader:
                            pass
                    elif spec["format"] == "json":
                        document = json.loads(payload.decode("utf-8-sig"), object_pairs_hook=_json_object,
                                              parse_float=_json_float, parse_constant=_json_constant)
                        if not isinstance(document, dict):
                            raise ValueError("JSON root must be an object")
                        for key, field_type in spec["required_fields"].items():
                            if key not in document:
                                issues.append(f"{name}: missing required JSON field {key}")
                            elif not _json_matches(document[key], field_type):
                                issues.append(f"{name}: JSON field {key} must be {field_type}")
                    elif spec["format"] == "dxf":
                        drawing = ezdxf.read(io.StringIO(payload.decode("utf-8-sig")))
                        drawing.modelspace()
                    elif spec["format"] == "pdf":
                        reader = PdfReader(io.BytesIO(payload), strict=True)
                        if reader.is_encrypted:
                            raise ValueError("encrypted PDF cannot be reviewed")
                        if not reader.pages:
                            raise ValueError("PDF has no pages")
                    else:
                        if not payload.decode("utf-8-sig").strip():
                            raise ValueError("Markdown file is empty")
                    checked.append(name)
                except (ValueError, KeyError, OSError, EOFError, RuntimeError, NotImplementedError,
                        zipfile.BadZipFile, ElementTree.ParseError, ezdxf.DXFError, PdfReadError, zlib.error, csv.Error) as exc:
                    issues.append(f"{name}: invalid or unreadable {spec['format']}: {exc}")
    except (ValueError, OSError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error) as exc:
        issues.append(f"archive invalid or unreadable: {exc}")
    return {
        "status": "partial", "comparison": "issues_found" if issues else "structure_matches",
        "source": {"path": path, "sha256": hashlib.sha256(contents).hexdigest()},
        "contract_sources": [{"path": source_path, "sha256": digest}
                             for source_path, digest in sorted(source_hashes.items())],
        "evidence": evidence, "checked_files": checked, "issues": issues,
        "row_coverage": coverage_results,
        "limitations": (
            "Checks only explicitly supplied filenames, readable formats, sheet names, first-row headers, "
            "specified key-value types, optional selected row keys and literal numeric comparisons, "
            "and required top-level JSON field types. "
            "The supplied contract is not verified. Other data, drawings, PDF contents, engineering correctness, "
            "completeness, code compliance and approval are not evaluated."
        ),
    }
