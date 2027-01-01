"""Check that the clauses cited in a requirements register exist in their documents."""

from __future__ import annotations

import csv
from decimal import Decimal
from email import policy
from email.parser import BytesParser
import hashlib
import io
import re
from typing import Any
from pathlib import PurePosixPath
from xml.etree import ElementTree
import zipfile
import zlib

from openpyxl import load_workbook
from pypdf import PdfReader

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


MAX_ROWS = 2000
MAX_DOCUMENTS = 60
MAX_PDF_PAGES = 1500
MAX_UNCOMPRESSED = 128 * 1024 * 1024
MAX_EXTENSIONLESS_BYTES = 500_000
VALUE_WINDOW = 4000
TEXT_SUFFIXES = {
    ".txt", ".md", ".csv", ".json", ".xml", ".sec", ".html", ".htm",
    ".yaml", ".yml", ".log", ".idf", ".fds", ".inp", ".dat", ".cfg",
    ".ini", ".conf", ".out", ".dict", ".foam",
}
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

LABELLED = {"table": "table|tbl", "figure": "figure|fig", "appendix": "appendix|annex", "note": "note",
            "chapter": "chapter"}
SECTION = "section|sect|sec|clause|paragraph|para|article|art|item|part|rule|§"
KIND = "|".join([*LABELLED.values(), SECTION])
IDENTIFIER = r"(?:[A-Z]{1,4}[.\-]?)?\d+(?:[.\-]\d+)*[A-Z]?(?:\([A-Z0-9]{1,4}\))*"
REFERENCE = re.compile(
    rf"(?<![\w.\-])(?:(?P<kind>{KIND})s?\.?\s*)?(?P<id>{IDENTIFIER}|(?<=\s)[A-Z])(?!\w|[.\-]\d)", re.I,
)
SPECIFIC = re.compile(r"\d[.\-]\d|[A-Z][.\-]?\d", re.I)
# "6.g" cites paragraph g of clause 6, which documents usually print as "g." alone.
LETTERED = re.compile(r"(?<=\d)\.[A-Z](?![\w.\-])", re.I)
RANGE = re.compile(r"(\d+(?:\.\d+)+)\s*-\s*(\d+(?:\.\d+)+)")
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w]*\.\d)")


def _plain(value: str) -> str:
    return re.sub(r"[\u2010-\u2015\u2212]", "-", value.replace("\u00a0", " ").replace("\u00ad", ""))


def _tokens(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.casefold()).split())


def register_review_paths(data: object) -> tuple[str, list[str]]:
    """Return the register path and the cited document paths."""
    data = mapping(data, "input")
    register = text(mapping(data.get("register"), "register").get("path"), "register.path")
    documents = [
        text(mapping(item, "document").get("path"), "document.path")
        for item in sequence(data.get("documents"), "documents")
    ]
    if not 1 <= len(documents) <= MAX_DOCUMENTS or len(set(documents)) != len(documents):
        raise InputError(f"documents must list 1 to {MAX_DOCUMENTS} distinct paths")
    return register, documents


def _open_zip(payload: bytes) -> zipfile.ZipFile:
    archive = zipfile.ZipFile(io.BytesIO(payload))
    if sum(item.file_size for item in archive.infolist()) > MAX_UNCOMPRESSED:
        raise ValueError("file is too large when uncompressed")
    return archive


def _sheet_rows(payload: bytes, sheet: str | None) -> list[list[object]]:
    _open_zip(payload).close()
    workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
    try:
        if sheet is None:
            if len(workbook.worksheets) != 1:
                raise InputError("register.sheet is required when the workbook has several sheets")
            worksheet = workbook.worksheets[0]
        elif sheet in workbook.sheetnames:
            worksheet = workbook[sheet]
        else:
            raise InputError(f"register sheet not found: {sheet}")
        worksheet.reset_dimensions()
        rows = []
        for row in worksheet.iter_rows(values_only=True):
            rows.append(list(row))
            if len(rows) > MAX_ROWS + 1:
                break
        return rows
    finally:
        workbook.close()


def _has_automatic_numbers(archive: zipfile.ZipFile, root: ElementTree.Element) -> bool:
    """Whether Word generates paragraph numbers, which the text then lacks."""
    def part(name: str) -> ElementTree.Element | None:
        return ElementTree.fromstring(archive.read(name)) if name in archive.namelist() else None

    def number_id(node: ElementTree.Element) -> str | None:
        found = node.find(f"{WORD}pPr/{WORD}numPr/{WORD}numId")
        return None if found is None else found.get(f"{WORD}val")

    numbering, styles = part("word/numbering.xml"), part("word/styles.xml")
    if numbering is None:
        return False
    counted = {
        item.get(f"{WORD}abstractNumId") for item in numbering.iter(f"{WORD}abstractNum")
        if any(node.get(f"{WORD}val") not in {"bullet", "none"} for node in item.iter(f"{WORD}numFmt"))
    }
    numbers = {
        item.get(f"{WORD}numId") for item in numbering.iter(f"{WORD}num")
        if (link := item.find(f"{WORD}abstractNumId")) is not None and link.get(f"{WORD}val") in counted
    }
    numbered_styles = {
        item.get(f"{WORD}styleId") for item in (styles.iter(f"{WORD}style") if styles is not None else ())
        if number_id(item) in numbers
    }
    for paragraph in root.iter(f"{WORD}p"):
        style = paragraph.find(f"{WORD}pPr/{WORD}pStyle")
        if number_id(paragraph) in numbers or (
            style is not None and style.get(f"{WORD}val") in numbered_styles
        ):
            return True
    return False


def _pdf_extra_text(reader: Any, pages_read: int) -> list[str]:
    """Extract PDF markup annotations (/Annots) and AcroForm widget values when present."""
    extras: list[str] = []
    for page in reader.pages[:pages_read]:
        try:
            annots = page.get("/Annots") or []
            annot_list = annots.get_object() if hasattr(annots, "get_object") else annots
            for raw in annot_list or []:
                obj = raw.get_object() if hasattr(raw, "get_object") else raw
                if not isinstance(obj, dict):
                    continue
                subj = str(obj.get("/Subj", "") or "").strip()
                contents = str(obj.get("/Contents", "") or "").strip()
                if not contents and obj.get("/RC"):
                    contents = " ".join(re.sub(r"<[^>]+>", " ", str(obj.get("/RC") or "")).split())
                if subj or contents:
                    extras.append(f"{subj}: {contents}" if (subj and contents and subj != contents) else (contents or subj))
        except Exception:  # pylint: disable=broad-exception-caught
            continue
    try:
        fields = reader.get_fields() or {}
        for fname, field in fields.items():
            val = field.get("/V") if isinstance(field, dict) else None
            if val is not None and str(val).strip():
                extras.append(f"{fname}: {str(val).strip()}")
    except Exception:  # pylint: disable=broad-exception-caught
        pass
    return extras


def _document_text(path: str, payload: bytes) -> tuple[str, str | None]:
    """Return searchable text and any reason a missing clause is not conclusive."""
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(io.BytesIO(payload))
        if reader.is_encrypted:
            raise ValueError("PDF is encrypted")
        pages = [page.extract_text() or "" for _, page in zip(range(MAX_PDF_PAGES), reader.pages)]
        extras = _pdf_extra_text(reader, len(pages))
        blank = sum(not page.strip() for page in pages)
        gap = (f"only the first {MAX_PDF_PAGES} pages were read" if len(reader.pages) > MAX_PDF_PAGES else
               f"{blank} of {len(pages)} pages have no extractable text" if blank * 10 > len(pages) and not extras else None)
        return "\n".join([*pages, *extras]), gap
    if suffix == ".docx":
        with _open_zip(payload) as archive:
            names = set(archive.namelist())
            root = ElementTree.fromstring(archive.read("word/document.xml"))
            numbered = _has_automatic_numbers(archive, root)
            extra_roots = [
                ElementTree.fromstring(archive.read(member))
                for member in [
                    *sorted(n for n in names if re.fullmatch(r"word/(?:header|footer)\d*\.xml", n)),
                    *(m for m in ("word/footnotes.xml", "word/endnotes.xml", "word/comments.xml") if m in names),
                ]
            ]

        def para_str(paragraph: ElementTree.Element) -> str:
            parts: list[str] = []
            for node in paragraph.iter():
                if node.tag == f"{WORD}t":
                    parts.append(node.text or "")
                elif node.tag == f"{WORD}delText" and node.text:
                    parts.append(f" [DEL:{node.text}] ")
                elif node.tag in (f"{WORD}tab", f"{WORD}br"):
                    parts.append(" ")
            return "".join(parts)

        lines = [para_str(paragraph) for paragraph in root.iter(f"{WORD}p")]
        for extra_root in extra_roots:
            for paragraph in extra_root.iter(f"{WORD}p"):
                txt = para_str(paragraph).strip()
                if txt:
                    lines.append(txt)
        return "\n".join(lines), "automatic Word numbering is not included in the text" if numbered else None
    if suffix in {".xlsx", ".xlsm"}:
        comment_lines: list[str] = []
        with _open_zip(payload) as archive:
            for member in sorted(
                n for n in archive.namelist()
                if re.fullmatch(r"xl/(?:comments\d*|comments/comment\d*|threadedComments/threadedComment\d*)\.xml", n)
            ):
                try:
                    croot = ElementTree.fromstring(archive.read(member))
                    for cm in croot.findall(f".//{XLSX_NS}comment"):
                        txt = " ".join("".join(cm.itertext()).split())
                        if txt:
                            comment_lines.append(txt)
                except ElementTree.ParseError:
                    pass
        workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
        try:
            sheet_lines = [
                " ".join(str(value) for value in row if value is not None)
                for worksheet in workbook.worksheets for row in worksheet.iter_rows(values_only=True)
            ]
            return "\n".join([*sheet_lines, *comment_lines]), None
        finally:
            workbook.close()
    if suffix == ".eml":
        msg = BytesParser(policy=policy.default).parsebytes(payload)
        hdrs = [f"{k}: {msg.get(k)}" for k in ("Subject", "Date", "From", "To") if msg.get(k)]
        body_part = msg.get_body(("plain", "html"))
        body = body_part.get_content() if body_part else ""
        if body_part and body_part.get_content_type() == "text/html":
            body = re.sub(r"<[^>]+>", " ", body)
        return "\n".join([*hdrs, body]), None
    if suffix == ".dxf":
        from engineering.common.document_search import _extract_dxf_segments

        segs, _ = _extract_dxf_segments(payload)
        return "\n".join(val for _, val in segs), None
    if suffix == "":
        if not payload or len(payload) > MAX_EXTENSIONLESS_BYTES or b"\0" in payload[:4096]:
            raise ValueError("unsupported binary or empty extensionless document")
        try:
            payload[:4096].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("non-UTF-8 extensionless document") from exc
        return payload.decode("utf-8-sig", errors="replace"), None
    if suffix not in TEXT_SUFFIXES:
        raise ValueError(f"unsupported document format {suffix or '(none)'}")
    if b"\0" in payload[:4096]:
        raise ValueError(f"binary {suffix} document")
    contents = payload.decode("utf-8-sig", errors="replace")
    if suffix in {".xml", ".sec", ".html", ".htm"}:
        contents = re.sub(r"<[^>]+>", " ", contents)
    return contents, None


def _references(clause: str) -> list[tuple[str | None, str]]:
    """Split a clause cell into (label kind, identifier) references."""
    found: list[tuple[str | None, str]] = []
    for part in re.split(r"[;,\n]|\band\b|&", RANGE.sub(r"\1, \2", _plain(clause))):
        part = LETTERED.sub("", part.strip())
        for match in REFERENCE.finditer(part):
            kind, identifier = match.group("kind"), match.group("id")
            # "Section 4 Rev 2" must not turn the revision into a clause.
            if re.match(r"rev", identifier, re.I) or (
                kind is None and not SPECIFIC.search(identifier) and match.group(0) != part
            ):
                continue
            label = next(
                (name for name, words in LABELLED.items() if kind and re.fullmatch(words, kind, re.I)), None,
            )
            if (label, identifier) not in found:
                found.append((label, identifier))
    return found


def _occurrences(contents: str, label: str | None, identifier: str) -> tuple[list[int], bool]:
    """Return match positions, preferring line starts, and whether they start a line."""
    base = re.escape(re.sub(r"\(.*", "", identifier))
    end = r"(?!\w|[.\-]\d)"
    if label:
        pattern = rf"\b(?:{LABELLED[label]})s?\.?\s*{base}{end}"
        starts = rf"(?m)^[ \t]*{pattern}"
    else:
        words = rf"(?:\b(?:{SECTION.removesuffix('|§')})s?\.?|§)\s*"
        if SPECIFIC.search(identifier):
            starts = rf"(?m)^[ \t]*(?:{words})?{base}{end}"
            pattern = rf"(?<![\w.\-]){base}{end}"
        else:
            # A bare number also starts table rows, so require a label or heading words.
            starts = rf"(?m)^[ \t]*(?:{words}{base}{end}|{base}[.):]?[ \t]+[^\W\d_])"
            pattern = rf"{words}{base}{end}"
    at_start = [match.start() for match in re.finditer(starts, contents, re.I)]
    if at_start:
        # Contents-page entries carry dot leaders; prefer the clause itself.
        body = [start for start in at_start if "...." not in contents[start:start + 160].split("\n", 1)[0]]
        return body or at_start, True
    return [match.start() for match in re.finditer(pattern, contents, re.I)], False


def _numbers(value: str) -> set[Decimal]:
    return {Decimal(match.replace(",", "")) for match in NUMBER.findall(_plain(value))}


def _match_document(cell: str, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cited = _tokens(cell)
    best, matches = 0, []
    for document in documents:
        score = max((len(name) for name in document["names"] if f" {name} " in f" {cited} "), default=0)
        if score > best:
            best, matches = score, [document]
        elif score and score == best:
            matches.append(document)
    if not matches and cited:
        matches = [item for item in documents if any(f" {cited} " in f" {name} " for name in item["names"])]
    return matches


def _review_clause(clause: str, value: str, document: dict[str, Any]) -> dict[str, Any]:
    contents = document["text"]
    references = _references(clause)
    missing, positions, in_text = [], [], []
    if references:
        for label, identifier in references:
            name = f"{label} {identifier}" if label else identifier
            starts, at_line_start = _occurrences(contents, label, identifier)
            if not starts:
                missing.append(name)
            elif not at_line_start:
                in_text.append(name)
            positions.extend(starts)
    else:
        start = contents.casefold().find(_plain(clause).strip().casefold())
        if start < 0:
            return {"status": "clause_not_recognized"}
        positions, in_text = [start], [clause.strip()]
    result: dict[str, Any] = {}
    if missing:
        result["missing_clauses"] = missing
        if document["gap"]:
            return {"status": "clause_not_confirmed", **result, "reason": document["gap"]}
        return {"status": "clause_not_found", **result}
    if in_text:
        result["only_mentioned_in_text"] = in_text
    if references and LETTERED.search(_plain(clause)):
        result["subparagraph_not_checked"] = True
    result["excerpt"] = " ".join(contents[positions[0]:positions[0] + 240].split())
    wanted = _numbers(value)
    if wanted:
        nearby: set[Decimal] = set()
        for start in positions[:50]:
            nearby |= _numbers(contents[start:start + VALUE_WINDOW])
        absent = sorted(wanted - nearby)
        if absent:
            result["numbers_not_near_clause"] = [str(item) for item in absent]
    return {"status": "clause_found_unverified", **result}


def needs_review(row: dict[str, Any]) -> bool:
    return row["status"] != "clause_found_unverified" or any(
        key in row for key in ("numbers_not_near_clause", "only_mentioned_in_text", "subparagraph_not_checked"))


def review_register(data: object, sources: dict[str, bytes | None]) -> dict[str, Any]:
    """Look up each register row's cited clause in the supplied documents.

    A `None` source is a document that could not be transferred. Finding a
    clause shows only that it exists, not that it governs or says what the row
    claims.
    """
    data = mapping(data, "input")
    check_keys(data, {"register", "documents"}, {"register", "documents"}, "input")
    register_path, document_paths = register_review_paths(data)
    register = mapping(data["register"], "register")
    required = {"path", "document_column", "clause_column"}
    check_keys(register, required, required | {"archive_member", "sheet", "value_column"}, "register")
    columns = {key: text(register[key], f"register.{key}")
               for key in ("document_column", "clause_column", "value_column") if key in register}
    payload = sources.get(register_path)
    if payload is None:
        raise InputError("register file could not be read")
    name = register_path
    try:
        if "archive_member" in register:
            name = text(register["archive_member"], "register.archive_member")
            with _open_zip(payload) as archive:
                payload = archive.read(name)
        suffix = PurePosixPath(name).suffix.lower()
        if suffix in {".xlsx", ".xlsm"}:
            sheet = text(register["sheet"], "register.sheet") if "sheet" in register else None
            rows = _sheet_rows(payload, sheet)
        elif suffix == ".csv":
            rows = [list(row) for row in csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline=""))]
        else:
            raise InputError("register must be an XLSX, XLSM or CSV file")
    except InputError:
        raise
    except (ValueError, KeyError, OSError, zipfile.BadZipFile, zlib.error, ElementTree.ParseError, csv.Error) as exc:
        raise InputError(f"register could not be read: {exc}") from exc
    header_row_idx = 0
    indices: dict[str, int] = {}
    for cand_idx in range(min(5, len(rows))):
        cand_header = [_tokens(str(value)) if value is not None else "" for value in rows[cand_idx]]
        if all(cand_header.count(_tokens(column)) == 1 for column in columns.values()):
            header_row_idx = cand_idx
            indices = {key: cand_header.index(_tokens(column)) for key, column in columns.items()}
            break
    if not indices:
        header = [_tokens(str(value)) if value is not None else "" for value in (rows[0] if rows else [])]
        for key, column in columns.items():
            if header.count(_tokens(column)) != 1:
                raise InputError(f"register row 1 must contain the column {column!r} exactly once")
            indices[key] = header.index(_tokens(column))
    data_rows = rows[header_row_idx + 1:]
    if len(data_rows) > MAX_ROWS:
        raise InputError(f"register exceeds {MAX_ROWS} rows")

    documents = []
    for path, raw in zip(document_paths, sequence(data["documents"], "documents")):
        item = mapping(raw, "document")
        check_keys(item, {"path"}, {"path", "names", "use"}, "document")
        use = text(item.get("use", "governing"), "document.use")
        if use not in {"governing", "not_governing"}:
            raise InputError("document.use must be governing or not_governing")
        names = [_tokens(text(value, "document name")) for value in sequence(item.get("names", []), "document.names")]
        names.append(_tokens(PurePosixPath(path).stem))
        contents = sources.get(path)
        document: dict[str, Any] = {"path": path, "names": [value for value in names if value], "use": use,
                                    "text": "", "gap": None, "error": None}
        if contents is None:
            document["error"] = "file could not be transferred; extract its text and supply the text file"
        else:
            document["sha256"] = hashlib.sha256(contents).hexdigest()
            try:
                found, document["gap"] = _document_text(path, contents)
                document["text"] = _plain(found)
                if not found.strip():
                    document["error"] = "no extractable text; the file may be scanned"
            # Damaged files can raise almost anything; keep reviewing the others.
            except Exception as exc:  # pylint: disable=broad-exception-caught
                document["error"] = f"unreadable: {str(exc)[:200]}"
        documents.append(document)

    def cell(row: list[object], key: str) -> str:
        index = indices.get(key)
        value = row[index] if index is not None and index < len(row) else None
        return "" if value is None else str(value).strip()

    results = []
    for number, row in enumerate(data_rows, header_row_idx + 2):
        if not any(value is not None and str(value).strip() for value in row):
            continue
        cited, clause = cell(row, "document_column"), cell(row, "clause_column")
        result: dict[str, Any] = {"row": number, "document": cited, "clause": clause}
        matches = _match_document(cited, documents)
        if not cited or not clause:
            result["status"] = "citation_incomplete"
        elif not matches:
            result["status"] = "document_not_supplied"
        elif len(matches) > 1:
            result.update(status="document_ambiguous", candidates=[item["path"] for item in matches])
        else:
            document = matches[0]
            result["matched_path"] = document["path"]
            if document["use"] == "not_governing":
                result["status"] = "document_not_governing"
            elif document["error"]:
                result.update(status="document_unreadable", reason=document["error"])
            else:
                result.update(_review_clause(clause, cell(row, "value_column"), document))
        results.append(result)
    counts: dict[str, int] = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    return {
        "status": "partial",
        "register": {"path": register_path, "file": name, "sha256": hashlib.sha256(payload).hexdigest()},
        "documents": [{key: item.get(key) for key in ("path", "use", "sha256", "gap", "error")} for item in documents],
        "row_count": len(results), "status_counts": counts,
        "needs_review": sum(needs_review(row) for row in results),
        "rows": results,
        "limitations": (
            "Finds clause identifiers in extracted text only. A found clause may not govern, may not state the "
            "registered requirement or value, and may be a cross-reference. Subparagraphs in parentheses, tables "
            "drawn as images and automatic numbering are not checked. A missing match may be an extraction "
            "problem, so read the document before changing a row. Document choice, revision status, completeness "
            "and requirement meaning are not verified."
        ),
    }
