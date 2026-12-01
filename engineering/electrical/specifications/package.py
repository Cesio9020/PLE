"""Review the structure of a Division 26 specification package."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import re
import zipfile
from xml.etree import ElementTree as ET

from openpyxl import load_workbook

from engineering.common.package_review import _bounded_zip
from engineering.common.validation import InputError, check_keys, mapping, sequence, text


HEADERS = {
    "Sections": ("number", "title", "basis"),
    "Feeders": ("feeder", "route_length_ft", "sets", "size", "raceway_in", "vd_pct", "fill_pct"),
    "ShortCircuit": ("bus", "voltage_v", "available_fault_ka", "specified_rating_ka"),
    "Photometric": ("space", "luminaire_type", "quantity", "avg_maintained_fc", "min_fc", "uniformity", "lpd_w_ft2"),
    "StepLoad": ("step", "loads", "step_kva_start", "voltage_dip_pct", "recovery_s"),
    "Register": ("req_id", "document", "clause", "requirement", "value", "applies_to"),
    "Findings": ("finding_id", "document", "location", "defect", "correction"),
}
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _read_docx(content: bytes) -> list[str]:
    with zipfile.ZipFile(BytesIO(content)) as archive:
        members = _bounded_zip(archive)
        names = [entry.filename for entry in members]
        if len(set(names)) != len(names):
            raise ValueError("DOCX has duplicate members")
        root = ET.fromstring(archive.read("word/document.xml"))
        body = root.find(_W + "body")
        if body is None:
            raise ValueError("DOCX has no document body")
        return ["".join(node.text or "" for node in paragraph.iter(_W + "t"))
                for paragraph in body.iter(_W + "p")]


def review_spec_package(data: object, source: bytes) -> dict:
    data = mapping(data, "input")
    keys = {"archive_path", "source_evidence", "sections", "known_sections"}
    check_keys(data, keys, keys, "input")
    path = text(data["archive_path"], "archive_path")
    evidence = text(data["source_evidence"], "source_evidence")
    sections = {}
    for raw in sequence(data["sections"], "sections"):
        row = mapping(raw, "section")
        check_keys(row, {"path", "number"}, {"path", "number"}, "section")
        name = text(row["path"], "section.path")
        number = text(row["number"], "section.number")
        if not re.fullmatch(r"specs/[^/\\]+\.docx", name, re.I) or name in sections:
            raise InputError("section paths must be unique DOCX files directly under specs/")
        if not re.fullmatch(r"\d{2} \d{2} \d{2}", number) or number in sections.values():
            raise InputError("section numbers must be unique nn nn nn values")
        sections[name] = number
    if not sections:
        raise InputError("sections must not be empty")
    known = {text(value, "known_sections item") for value in sequence(data["known_sections"], "known_sections")}
    if not all(re.fullmatch(r"\d{2} \d{2} \d{2}", value) for value in known):
        raise InputError("known_sections must contain nn nn nn values")
    if not set(sections.values()) <= known:
        raise InputError("known_sections must include the delivered section numbers")
    issues = []
    documents = []
    sheets = {}
    try:
        with zipfile.ZipFile(BytesIO(source)) as archive:
            members = _bounded_zip(archive)
            names = [entry.filename for entry in members]
            if len(set(names)) != len(names):
                raise ValueError("archive has duplicate members")
            files = {entry.filename for entry in members if not entry.is_dir()}
            expected = set(sections) | {"design_basis.xlsx"}
            issues.extend(f"missing file: {name}" for name in sorted(expected - files))
            issues.extend(f"unexpected file: {name}" for name in sorted(files - expected))
            for name, number in sections.items():
                if name not in files:
                    continue
                try:
                    paragraphs = _read_docx(archive.read(name))
                except (KeyError, ValueError, ET.ParseError, zipfile.BadZipFile, OSError, EOFError) as exc:
                    issues.append(f"{name}: unreadable DOCX: {exc}")
                    continue
                nonempty = [p.strip() for p in paragraphs if p.strip()]
                if not nonempty or nonempty[0] != f"SECTION {number}":
                    issues.append(f"{name}: first paragraph does not match section number")
                if len(nonempty) < 3:
                    issues.append(f"{name}: missing title or date paragraph")
                if not nonempty or nonempty[-1] != "-- End of Section --":
                    issues.append(f"{name}: missing final end marker")
                parts = ["PART 1   GENERAL", "PART 2   PRODUCTS", "PART 3   EXECUTION"]
                if any(nonempty.count(part) != 1 for part in parts):
                    issues.append(f"{name}: missing or duplicate literal part headings")
                elif [nonempty.index(part) for part in parts] != sorted(nonempty.index(part) for part in parts):
                    issues.append(f"{name}: part headings out of order")
                else:
                    offsets = [nonempty.index(part) for part in parts] + [len(nonempty) - 1]
                    for part_number in range(1, 4):
                        content = nonempty[offsets[part_number - 1] + 1:offsets[part_number]]
                        if content != ["Not used."] and not any(
                                re.match(rf"^{part_number}\.\d+(?:\.\d+)*\s+\S", p) for p in content):
                            issues.append(f"{name}: part {part_number} has no literal numbered article or Not used.")
                for index, paragraph in enumerate(paragraphs, 1):
                    if re.search(r"[\[\]]|_{3,}", paragraph):
                        issues.append(f"{name}: paragraph {index} contains brackets or a blank")
                    if re.search(r"\bNOTE\s*:", paragraph, re.I):
                        issues.append(f"{name}: paragraph {index} contains NOTE:; review for specifier notes")
                    for reference in re.findall(r"\bSECTION\s+(\d{2}\s+\d{2}\s+\d{2})\b", paragraph, re.I):
                        normalized = " ".join(reference.split())
                        if normalized not in known:
                            issues.append(f"{name}: paragraph {index} references unlisted section {normalized}")
                documents.append({"path": name, "number": number, "paragraphs": len(paragraphs)})
            if "design_basis.xlsx" in files:
                try:
                    workbook_bytes = archive.read("design_basis.xlsx")
                    with zipfile.ZipFile(BytesIO(workbook_bytes)) as nested:
                        nested_members = _bounded_zip(nested)
                        if len({item.filename for item in nested_members}) != len(nested_members):
                            raise ValueError("workbook has duplicate ZIP members")
                    workbook = load_workbook(BytesIO(workbook_bytes), read_only=True, data_only=False)
                    try:
                        for name, headers in HEADERS.items():
                            if name not in workbook.sheetnames:
                                issues.append(f"design_basis.xlsx: missing sheet {name}")
                                continue
                            sheet = workbook[name]
                            if sheet.max_column is None or sheet.max_column > 16384:
                                issues.append(f"design_basis.xlsx: {name} has invalid dimensions")
                                continue
                            first = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
                            missing = [header for header in headers if header not in first]
                            if missing:
                                issues.append(f"design_basis.xlsx: {name} missing headers: {', '.join(missing)}")
                            duplicates = [header for header in headers if first.count(header) > 1]
                            if duplicates:
                                issues.append(f"design_basis.xlsx: {name} duplicate headers: {', '.join(duplicates)}")
                            count = sum(1 for row in sheet.iter_rows(min_row=2, values_only=True)
                                        if any(value is not None for value in row))
                            sheets[name] = {"nonempty_rows": count}
                            if name not in ("Register", "Findings") and count == 0:
                                issues.append(f"design_basis.xlsx: {name} has no data rows")
                    finally:
                        workbook.close()
                except (KeyError, ValueError, ET.ParseError, zipfile.BadZipFile, OSError, EOFError) as exc:
                    issues.append(f"design_basis.xlsx: unreadable workbook: {exc}")
    except (ValueError, zipfile.BadZipFile, OSError, EOFError) as exc:
        raise InputError(f"unreadable package: {exc}") from exc
    return {"status": "partial", "comparison": "issues_found" if issues else "structure_matches",
            "archive_path": path, "source_evidence": evidence, "sha256": sha256(source).hexdigest(),
            "documents": documents, "sheets": sheets, "issues": issues,
            "limitations": "Checks supplied filenames and section numbers, selected literal headings, "
            "bracket/blank and NOTE heuristics, selected section references, and workbook headers and row counts. "
            "It does not verify guide-text retention, calculation values, formulas, source revisions, "
            "completeness, tailoring, engineering correctness, code compliance or approval."}
