"""Review an explicitly specified ZIP package's file and format structure."""

from __future__ import annotations

import hashlib
import io
import csv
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


def _bounded_zip(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    members = archive.infolist()
    if len(members) > MAX_MEMBERS or sum(item.file_size for item in members) > MAX_UNCOMPRESSED:
        raise ValueError("archive exceeds review limits")
    return members


def review_package(data: object, contents: bytes) -> dict:
    """Compare a ZIP and selected file structures to a caller-supplied contract."""
    data = mapping(data, "input")
    fields = {"archive_path", "evidence", "files"}
    check_keys(data, fields, fields, "input")
    path = text(data["archive_path"], "archive_path")
    evidence = text(data["evidence"], "evidence")
    specs = {}
    for raw in sequence(data["files"], "files"):
        row = mapping(raw, "file")
        check_keys(row, {"name", "format"}, {"name", "format", "sheets", "headers"}, "file")
        name = text(row["name"], "file.name")
        kind = text(row["format"], f"{name}.format")
        if "/" in name or "\\" in name or name in (".", "..") or name in specs:
            raise InputError("file names must be distinct root-level names")
        if kind not in {"xlsx", "dxf", "pdf", "markdown", "csv"}:
            raise InputError(f"{name}: unsupported format {kind!r}")
        if not name.lower().endswith("." + ("md" if kind == "markdown" else kind)):
            raise InputError(f"{name}: extension does not match format")
        if kind != "xlsx" and "sheets" in row:
            raise InputError(f"{name}: sheets are only supported for XLSX")
        if kind != "csv" and "headers" in row:
            raise InputError(f"{name}: headers are only supported for CSV")
        headers = []
        if kind == "csv":
            headers = [text(header, f"{name} header") for header in sequence(row.get("headers"), f"{name}.headers")]
            if not headers or len(headers) != len(set(headers)):
                raise InputError(f"{name}: headers must be nonempty and distinct")
        sheets = {}
        if kind == "xlsx":
            for sheet, raw_headers in mapping(row.get("sheets"), f"{name}.sheets").items():
                sheet = text(sheet, "sheet name")
                headers = [text(header, f"{sheet} header") for header in sequence(raw_headers, f"{sheet} headers")]
                if not headers or len(headers) != len(set(headers)):
                    raise InputError(f"{sheet}: headers must be nonempty and distinct")
                sheets[sheet] = headers
            if not sheets:
                raise InputError(f"{name}: sheets must not be empty")
        specs[name] = {"format": kind, "sheets": sheets, "headers": headers}
    if not specs:
        raise InputError("files must not be empty")
    if not isinstance(contents, bytes):
        raise InputError("archive bytes were not supplied")

    issues = []
    checked = []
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
                            for sheet in sorted(set(workbook.sheetnames) - set(spec["sheets"])):
                                issues.append(f"{name}: unexpected sheet {sheet}")
                            for sheet, headers in spec["sheets"].items():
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
                        finally:
                            workbook.close()
                    elif spec["format"] == "csv":
                        reader = csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
                        actual = next(reader, [])
                        if actual != spec["headers"]:
                            issues.append(f"{name}: CSV headers differ from contract")
                        for _ in reader:
                            pass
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
        "evidence": evidence, "checked_files": checked, "issues": issues,
        "limitations": (
            "Checks only the explicitly supplied filenames, readable formats, sheet names and first-row headers. "
            "The supplied contract is not verified. Data rows, drawings, PDF contents, engineering correctness, "
            "completeness, code compliance and approval are not evaluated."
        ),
    }
