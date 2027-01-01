"""Review an explicitly specified ZIP package's file and format structure."""

from __future__ import annotations

import hashlib
import io
import csv
import itertools
import json
import math
from pathlib import Path, PurePosixPath
import re
import tempfile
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
MAX_READABILITY_MEMBER = 64 * 1024 * 1024
MAX_READABILITY_CELLS = 500_000
# EXPRESS validation of a larger model can outlast the caller's time limit.
MAX_READABILITY_IFC = 15_000_000
READABLE_FORMATS = {".xlsx", ".xlsm", ".docx", ".dxf", ".pdf", ".json", ".csv", ".ifc"}
WORD_DOC_TAG = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}document"
# "#N/A" is omitted because schedules use it deliberately.
WORKBOOK_ERRORS = {"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#NUM!", "#NULL!"}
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


def _workbook_errors(payload: bytes) -> tuple[list[str], list[str], bool]:
    """Return cells holding spreadsheet errors, uncached formulas, and whether every cell was scanned."""
    has_formula_xml = False
    with zipfile.ZipFile(io.BytesIO(payload)) as nested:
        members = _bounded_zip(nested)
        for item in members:
            if item.filename.startswith("xl/worksheets/") and item.filename.endswith(".xml"):
                if b"<f" in nested.read(item):
                    has_formula_xml = True
                    break
    workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
    formulas_wb = (
        load_workbook(io.BytesIO(payload), read_only=True, data_only=False)
        if has_formula_xml else None
    )
    found: list[str] = []
    uncached: list[str] = []
    scanned = 0
    try:
        for sheet in workbook.worksheets:
            sheet.reset_dimensions()
            f_sheet = formulas_wb[sheet.title] if formulas_wb and sheet.title in formulas_wb.sheetnames else None
            if f_sheet is not None:
                f_sheet.reset_dimensions()
                row_iter = itertools.zip_longest(sheet.iter_rows(), f_sheet.iter_rows(), fillvalue=())
            else:
                row_iter = ((row, ()) for row in sheet.iter_rows())
            for row, f_row in row_iter:
                scanned += max(len(row), len(f_row))
                if scanned > MAX_READABILITY_CELLS:
                    return found, uncached, False
                found.extend(
                    f"{sheet.title}!{cell.coordinate} {cell.value}" for cell in row
                    if cell.data_type == "e" and cell.value in WORKBOOK_ERRORS
                )
                if f_row:
                    for v_cell, f_cell in itertools.zip_longest(row, f_row):
                        if f_cell is None:
                            continue
                        is_f = f_cell.data_type == "f" or (
                            isinstance(f_cell.value, str) and f_cell.value.startswith("=")
                        )
                        if is_f and (
                            v_cell is None or (v_cell.value is None and v_cell.data_type != "str")
                        ):
                            uncached.append(f"{sheet.title}!{getattr(f_cell, 'coordinate', '?')}")
    finally:
        workbook.close()
        if formulas_wb is not None:
            formulas_wb.close()
    return found, uncached, True


def _ifc_errors(name: str, payload: bytes) -> tuple[list[str], bool]:
    """Return IFC schema, placeholder, and null-geometry issues and whether IFC4 EXPRESS validated."""
    schema = re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", payload[:65536], re.I)
    if len(payload) > MAX_READABILITY_IFC:
        return [], False
    is_ifc4 = (not schema) or (schema.group(1).upper() == b"IFC4")
    from engineering.common.visual_geometry.ifc_geometry import review_ifc_schema

    report = review_ifc_schema(
        {"ifc_path": name, "evidence": "final file check", "allow_ifc2x3": not is_ifc4},
        payload,
    )
    issues: list[str] = []
    if report["schema_issue_count"]:
        issues.append(
            f"{name}: IFC EXPRESS validation found {report['schema_issue_count']} issue(s): "
            + "; ".join(report["schema_issues"][:3])[:1000]
        )
    if report["placeholder_name_count"]:
        samples = ", ".join(item["value"] for item in report["placeholder_names"][:3])
        issues.append(
            f"{name}: IFC contains {report['placeholder_name_count']} uninterpolated placeholder string(s) "
            f"such as {samples}"
        )
    geom = report["geometry_summary"]
    if geom["element_count"] > 0 and geom["elements_without_representation"] > 0:
        samples = ", ".join(geom["missing_representation_ids"][:5])
        issues.append(
            f"{name}: {geom['elements_without_representation']} of {geom['element_count']} physical IFC "
            f"element(s) have null Representation (no geometry), including {samples}"
        )
    elif geom["element_count"] == 0 and geom["building_count"] > 0 and geom["buildings_without_representation"] > 0:
        samples = ", ".join(geom["missing_building_representation_ids"][:5])
        issues.append(
            f"{name}: {geom['buildings_without_representation']} of {geom['building_count']} IfcBuilding "
            f"entit(ies) have null Representation (no geometry), including {samples}"
        )
    return issues, is_ifc4


def _read_dxf(payload: bytes) -> ezdxf.document.Drawing:
    """Read an ASCII or binary DXF payload with encoding auto-detection."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory, "drawing.dxf")
        path.write_bytes(payload)
        return ezdxf.readfile(path)


def review_file_readability(name: str, payload: bytes) -> dict[str, list[str]]:
    """Open one common engineering file; other formats return no findings."""
    issues: list[str] = []
    unchecked: list[str] = []
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in READABLE_FORMATS:
        return {"issues": issues, "unchecked": unchecked}
    if not payload:
        return {"issues": [f"{name}: file is empty"], "unchecked": unchecked}
    if len(payload) > MAX_READABILITY_MEMBER:
        return {"issues": issues, "unchecked": [name]}
    try:
        if suffix in {".xlsx", ".xlsm"}:
            errors, uncached, complete = _workbook_errors(payload)
            if errors:
                issues.append(
                    f"{name}: {len(errors)} spreadsheet error value(s), including "
                    + ", ".join(errors[:3])
                )
            if uncached:
                issues.append(
                    f"{name}: {len(uncached)} formula cell(s) have no cached result (including "
                    + ", ".join(uncached[:4])
                    + "), so automated graders read them as null/empty; recalculate with LibreOffice "
                    "(soffice --headless --convert-to xlsx) or write computed numeric values"
                )
            if not complete:
                unchecked.append(name)
        elif suffix == ".docx":
            with zipfile.ZipFile(io.BytesIO(payload)) as doc_zip:
                _bounded_zip(doc_zip)
                if "word/document.xml" not in doc_zip.namelist():
                    raise ValueError("missing word/document.xml")
                root = ElementTree.fromstring(doc_zip.read("word/document.xml"))
                if root.tag != WORD_DOC_TAG:
                    raise ValueError("invalid Word document XML root")
        elif suffix == ".dxf":
            _read_dxf(payload).modelspace()
        elif suffix == ".pdf":
            reader = PdfReader(io.BytesIO(payload))
            if not reader.is_encrypted and not reader.pages:
                raise ValueError("PDF has no pages")
        elif suffix == ".json":
            json.loads(payload.decode("utf-8-sig"))
        elif suffix == ".csv":
            decoded = payload.decode("utf-8-sig")
            if not decoded.strip():
                raise ValueError("CSV file is empty")
            reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)
            row_count = 0
            for _ in reader:
                row_count += 1
                if row_count > 100_000:
                    unchecked.append(name)
                    break
        elif suffix == ".ifc":
            errors, complete = _ifc_errors(name, payload)
            issues.extend(errors)
            if not complete:
                unchecked.append(name)
    except (ValueError, KeyError, OSError, EOFError, RuntimeError, NotImplementedError,
            zipfile.BadZipFile, ElementTree.ParseError, ezdxf.DXFError, PdfReadError, zlib.error, csv.Error) as exc:
        issues.append(f"{name}: invalid or unreadable {suffix[1:]}: {str(exc)[:300]}")
    # Damaged files can raise almost anything; report it and let other checks continue.
    except Exception as exc:  # pylint: disable=broad-exception-caught
        issues.append(f"{name}: the {suffix[1:]} checker failed ({type(exc).__name__}); confirm the file opens")
    return {"issues": issues, "unchecked": unchecked}


def review_archive_readability(contents: bytes) -> dict[str, list[str]]:
    """Open common engineering formats in a ZIP without needing a contract.

    `issues` are defects in the files; `unchecked` names files that were only
    partly checked or not checked because of size limits or IFC version.
    """
    issues: list[str] = []
    unchecked: list[str] = []
    with zipfile.ZipFile(io.BytesIO(contents)) as archive:
        for member in _bounded_zip(archive):
            name = member.filename
            suffix = PurePosixPath(name).suffix.lower()
            if member.is_dir() or suffix not in READABLE_FORMATS:
                continue
            if member.file_size > MAX_READABILITY_MEMBER:
                unchecked.append(name)
                continue
            try:
                payload = archive.read(member)
            except (OSError, EOFError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error) as exc:
                issues.append(f"{name}: invalid or unreadable {suffix[1:]}: {str(exc)[:300]}")
                continue
            report = review_file_readability(name, payload)
            issues.extend(report["issues"])
            unchecked.extend(report["unchecked"])
    return {"issues": issues, "unchecked": unchecked}


def _template_target(path: str) -> tuple[str, str] | None:
    """Return the deliverable stem and format an issued template describes."""
    name = PurePosixPath(path).name.casefold()
    if name.endswith(".schema.json"):
        stem, suffix = name[:-len(".schema.json")], ".csv"
    else:
        stem, suffix = PurePosixPath(name).stem, PurePosixPath(name).suffix
        if suffix not in {".xlsx", ".csv", ".json", ".dxf"}:
            return None
    stem = re.sub(r"[ _.-]*template$", "", stem)
    return (stem, suffix) if stem else None


def match_archive_templates(names: list[str], template_paths: list[str]) -> dict[str, str]:
    """Pair ZIP members with templates, leaving out any ambiguous match."""
    templates: dict[tuple[str, str], list[str]] = {}
    for path in template_paths:
        target = _template_target(path)
        if target is not None:
            templates.setdefault(target, []).append(path)
    members: dict[tuple[str, str], list[str]] = {}
    for name in names:
        file = PurePosixPath(name.casefold())
        members.setdefault((file.stem, file.suffix), []).append(name)
    return {
        members[target][0]: paths[0] for target, paths in templates.items()
        if len(paths) == 1 and len(members.get(target, [])) == 1
    }


def _label(value: object) -> str:
    return " ".join(str(value).split()).casefold()


def _missing(required: list[str], actual: list[object]) -> list[str]:
    present = {_label(value) for value in actual if value is not None}
    return [value for value in required if _label(value) not in present]


def _sheet_header_row(sheet: Any, min_cols: int = 0) -> tuple[int, list[object]]:
    """Find the header row across rows 1..5 (preferring the first row with >=2 string labels, else row 1)."""
    width = getattr(sheet, "max_column", None)
    max_c = max(width or 0, min_cols) or None
    first_row: list[object] = []
    for r_idx, raw_row in enumerate(
        sheet.iter_rows(min_row=1, max_row=5, max_col=max_c, values_only=True), 1
    ):
        vals = list(raw_row)
        while vals and vals[-1] is None:
            vals.pop()
        if r_idx == 1:
            first_row = vals
        if sum(1 for v in vals if isinstance(v, str) and v.strip()) >= 2:
            return r_idx, vals
    return 1, first_row


def _workbook_headers(payload: bytes) -> dict[str, list[object]]:
    with zipfile.ZipFile(io.BytesIO(payload)) as nested:
        _bounded_zip(nested)
    workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
    try:
        headers = {}
        for sheet in workbook.worksheets:
            sheet.reset_dimensions()
            _, hdr = _sheet_header_row(sheet)
            headers[sheet.title] = hdr
        return headers
    finally:
        workbook.close()


def _csv_header(payload: bytes) -> list[object]:
    return list(next(csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline="")), []))


def _template_issues(name: str, payload: bytes, template_path: str, template: bytes) -> list[str]:
    source = PurePosixPath(template_path).name
    suffix = PurePosixPath(name).suffix.lower()
    if suffix == ".xlsx":
        issues = []
        actual_sheets = {_label(title): row for title, row in _workbook_headers(payload).items()}
        for title, row in _workbook_headers(template).items():
            if _label(title) not in actual_sheets:
                issues.append(f"{name}: missing sheet {title!r} from template {source}")
                continue
            required = [value for value in row if isinstance(value, str) and value.strip()]
            # A single label is more likely a title than a header row.
            missing = _missing(required, actual_sheets[_label(title)]) if len(required) > 1 else []
            if missing:
                issues.append(f"{name}: sheet {title!r} row 1 is missing template columns {missing[:8]}")
        return issues
    if suffix == ".csv":
        if template_path.casefold().endswith(".schema.json"):
            schema = json.loads(template.decode("utf-8-sig"))
            columns = schema.get("columns") if isinstance(schema, dict) else None
            if not isinstance(columns, list) or not all(isinstance(value, str) for value in columns):
                return []
        else:
            columns = [str(value) for value in _csv_header(template) if str(value).strip()]
        missing = _missing(columns, _csv_header(payload))
        return [f"{name}: header is missing columns {missing[:8]} from {source}"] if missing else []
    if suffix == ".dxf":
        tpl_doc = _read_dxf(template)
        act_doc = _read_dxf(payload)
        default_layers = {"0", "defpoints"}
        tpl_layers = [
            layer.dxf.name for layer in tpl_doc.layers
            if layer.dxf.name.strip() and layer.dxf.name.strip().casefold() not in default_layers
        ]
        if not tpl_layers:
            return []
        act_layer_keys = {_label(layer.dxf.name) for layer in act_doc.layers}
        issues = []
        missing_layers = [lname for lname in tpl_layers if _label(lname) not in act_layer_keys]
        if missing_layers:
            issues.append(f"{name}: missing DXF layer(s) {missing_layers[:8]} from template {source}")
        act_entities = list(act_doc.modelspace())
        if act_entities and all(_label(ent.dxf.layer) in default_layers for ent in act_entities):
            issues.append(
                f"{name}: all {len(act_entities)} modelspace entities sit on default layer '0' while template "
                f"{source} defines dedicated layer(s) {tpl_layers[:6]}"
            )
        return issues
    expected, actual = (json.loads(value.decode("utf-8-sig")) for value in (template, payload))
    if not isinstance(expected, dict):
        return []
    if not isinstance(actual, dict):
        return [f"{name}: JSON root must be an object, as in template {source}"]
    missing = [key for key in expected if key not in actual]
    return [f"{name}: missing top-level fields {missing[:8]} from template {source}"] if missing else []


def review_archive_templates(contents: bytes, pairs: dict[str, tuple[str, bytes]]) -> list[str]:
    """Report template sheets, columns, layers or JSON fields absent from ZIP members.

    `pairs` maps a member name to its template path and bytes. Additional
    sheets, columns and fields are accepted. Files that cannot be parsed are
    skipped because `review_archive_readability` reports them.
    """
    issues: list[str] = []
    with zipfile.ZipFile(io.BytesIO(contents)) as archive:
        sizes = {member.filename: member.file_size for member in _bounded_zip(archive)}
        for name, (template_path, template) in pairs.items():
            if sizes.get(name, MAX_READABILITY_MEMBER + 1) > MAX_READABILITY_MEMBER:
                continue
            try:
                issues.extend(_template_issues(name, archive.read(name), template_path, template))
            except (ValueError, KeyError, OSError, EOFError, RuntimeError, NotImplementedError,
                    zipfile.BadZipFile, ElementTree.ParseError, ezdxf.DXFError, zlib.error, csv.Error):
                continue
    return issues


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
        if (
            "\\" in name
            or name.startswith("/")
            or any(part in ("", ".", "..") for part in name.split("/"))
            or name in specs
        ):
            raise InputError("file names must be distinct clean ZIP member paths")
        if kind not in {"xlsx", "xlsm", "dxf", "pdf", "markdown", "txt", "csv", "json", "docx", "ifc"}:
            raise InputError(f"{name}: unsupported format {kind!r}")
        expected_exts = (
            (".md",) if kind == "markdown"
            else ((".xlsx", ".xlsm") if kind == "xlsx" else ("." + kind,))
        )
        if not name.lower().endswith(expected_exts):
            raise InputError(f"{name}: extension does not match format")
        if kind not in {"xlsx", "xlsm"} and any(
            key in row for key in ("sheets", "template_path", "key_value_sheets", "allow_extra_sheets",
                                   "row_coverage")
        ):
            raise InputError(f"{name}: sheet options are only supported for XLSX/XLSM")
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
        if kind in {"xlsx", "xlsm"}:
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
                            _, values = _sheet_header_row(sheet)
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
                fields = {"sheet", "key_columns", "numeric_columns", "evidence"}
                check_keys(check, fields, fields | {"required_rows", "required_combinations", "comparisons"},
                           "row coverage")
                if ("required_rows" in check) == ("required_combinations" in check):
                    raise InputError("row coverage needs exactly one of required_rows or required_combinations")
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
                if "required_combinations" in check:
                    choices = mapping(check["required_combinations"], "row coverage required_combinations")
                    check_keys(choices, set(keys), set(keys), "row coverage required_combinations")
                    options = [sequence(choices[key], f"row coverage required_combinations.{key}") for key in keys]
                    # Sized before expansion so a large product is never built.
                    if not 1 <= math.prod(len(values) for values in options) <= 5000:
                        raise InputError("row coverage required_combinations must expand to 1 to 5000 rows")
                    raw_rows = [list(values) for values in itertools.product(*options)]
                else:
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
                    if spec["format"] in {"xlsx", "xlsm"}:
                        with zipfile.ZipFile(io.BytesIO(payload)) as nested:
                            nested_members = _bounded_zip(nested)
                            if len({item.filename for item in nested_members}) != len(nested_members):
                                raise ValueError("workbook has duplicate ZIP members")
                        workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=False)
                        workbook_vals = (
                            load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
                            if spec["row_coverage"] else None
                        )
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
                                ws_chk = workbook[sheet]
                                width = ws_chk.max_column
                                if width is None or width > 16384:
                                    issues.append(f"{name}: {sheet} column dimensions cannot be reviewed")
                                    continue
                                actual = list(next(ws_chk.iter_rows(
                                    min_row=1, max_row=1, max_col=max(width, len(headers)), values_only=True
                                ), ()))
                                while actual and actual[-1] is None:
                                    actual.pop()
                                hdr_row = 1
                                if actual != headers:
                                    cand_row, cand_actual = _sheet_header_row(ws_chk, max(width, len(headers)))
                                    if cand_actual == headers:
                                        hdr_row, actual = cand_row, cand_actual
                                if actual != headers:
                                    issues.append(f"{name}: {sheet} headers differ from contract")
                                    continue
                                if coverage and coverage_result is not None:
                                    ws = workbook[sheet]
                                    ws_vals = workbook_vals[sheet] if workbook_vals is not None else None
                                    max_allowed_row = 5000 + hdr_row
                                    if ws.max_row is None or ws.max_row > max_allowed_row:
                                        issues.append(f"{name}: {sheet} row coverage exceeds 5000 rows or has unknown dimensions")
                                        continue
                                    indices = [headers.index(column) for column in coverage["key_columns"]]
                                    numeric_indices = [headers.index(column) for column in coverage["numeric_columns"]]
                                    required = set(coverage["required_rows"])
                                    seen = set()
                                    before = len(issues)
                                    ws.reset_dimensions()
                                    data_start = hdr_row + 1
                                    if ws_vals is not None:
                                        ws_vals.reset_dimensions()
                                        row_pairs = itertools.zip_longest(
                                            ws.iter_rows(min_row=data_start, max_row=max_allowed_row + 1, max_col=len(headers)),
                                            ws_vals.iter_rows(min_row=data_start, max_row=max_allowed_row + 1, max_col=len(headers)),
                                            fillvalue=(),
                                        )
                                    else:
                                        row_pairs = ((row, ()) for row in ws.iter_rows(min_row=data_start, max_row=max_allowed_row + 1, max_col=len(headers)))

                                    def _eff_val(f_cell: Any, v_cells: tuple[Any, ...], col_idx: int) -> Any:
                                        if f_cell.data_type == "f":
                                            if col_idx < len(v_cells) and v_cells[col_idx] is not None:
                                                return v_cells[col_idx].value
                                            return None
                                        return f_cell.value

                                    for row_number, (cells, v_cells) in enumerate(row_pairs, data_start):
                                        if not cells:
                                            continue
                                        if row_number > max_allowed_row:
                                            issues.append(f"{name}: {sheet} row coverage exceeds 5000 rows")
                                            break
                                        if all(cell.value is None for cell in cells):
                                            continue
                                        eff_keys = [_eff_val(cells[index], v_cells, index) for index in indices]
                                        if any(not _row_key_value(val) for val in eff_keys):
                                            issues.append(f"{name}: {sheet} row {row_number} invalid row key")
                                            continue
                                        key = tuple(eff_keys)
                                        if key in seen:
                                            issues.append(f"{name}: {sheet} row {row_number} duplicate row key {key!r}")
                                        seen.add(key)
                                        for index in numeric_indices:
                                            eff_num = _eff_val(cells[index], v_cells, index)
                                            if not _finite_number(eff_num):
                                                issues.append(f"{name}: {sheet} row {row_number} {headers[index]} "
                                                              "must be a literal finite number")
                                        for comparison in coverage["comparisons"]:
                                            d_idx = headers.index(comparison["demand_column"])
                                            c_idx = headers.index(comparison["capacity_column"])
                                            d_val = _eff_val(cells[d_idx], v_cells, d_idx)
                                            c_val = _eff_val(cells[c_idx], v_cells, c_idx)
                                            if _finite_number(d_val) and _finite_number(c_val) and d_val > c_val:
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
                            if workbook_vals is not None:
                                workbook_vals.close()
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
                        drawing = _read_dxf(payload)
                        drawing.modelspace()
                    elif spec["format"] == "pdf":
                        reader = PdfReader(io.BytesIO(payload), strict=True)
                        if reader.is_encrypted:
                            raise ValueError("encrypted PDF cannot be reviewed")
                        if not reader.pages:
                            raise ValueError("PDF has no pages")
                    elif spec["format"] in {"docx", "ifc"}:
                        read_rep = review_file_readability(name, payload)
                        issues.extend(read_rep["issues"])
                    elif spec["format"] == "txt":
                        if not payload.decode("utf-8-sig").strip():
                            raise ValueError("Text file is empty")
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
