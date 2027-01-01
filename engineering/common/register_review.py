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
    ".ini", ".conf", ".out", ".dict", ".foam", ".ifc",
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
NUMBER = re.compile(
    r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?:[eE][+-]\d{1,2}|(?<=\.\d)[eE]\d{1,2})?(?![A-Za-z0-9_]|\.\d)"
)
_XML_COMBINED_SUBCLAUSE_RE = re.compile(r"\b\d+(?:\.\d+)+(?:\([A-Za-z0-9ivxIVX]+\))+")
_IFC_SCHEMA_CLAUSE_RE = re.compile(r"\b(?:pset_\w+|qto_\w+|ifc[a-z]\w+)\b", re.I)
_XLSX_LOCATOR_WORD_RE = re.compile(
    r"\b(?:sheet\d*|tab\d*|table\d*|tbl\d*|note|sec|section|clause|row|col|column|cell|header|schedule|summary|part|appendix|annex|item|line|page)\b",
    re.I,
)
_PART_MARK_CLAUSE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9./xX\-]{1,18}$")
_NEG_SMALL_CONST_RE = re.compile(r"^\s*-\s*(?:0\.0{3,}\d+|\d+(?:\.\d+)?[eE]-0*(?:[4-9]|\d{2,}))\b")
_HEADING_SCAN_RE = re.compile(
    r"(?m)^[ \t]*(?:"
    r"(?P<lkind>Note|Table)s?\.?[ \t]+(?P<lid>\d{1,3}[A-Z]?)\b[.: \t-]*(?P<ltitle>[^\n]{0,120})"
    r"|(?:(?:Section|Sect|Sec|Clause|Article|Art)\.?\s+|§\s*)?(?P<sid>\d{1,2}(?:\.\d{1,3}){1,3}|\d{1,2})(?:[.):])?[ \t]+(?P<stitle>[A-Z][^\n]{2,120})"
    r")"
)
_GOVERNING_MODAL_RE = re.compile(
    r"\b(?:shall|must|required|minimum|maximum|not\s+exceed|at\s+least|no\s+more\s+than|limit|allowable|govern\w*|adopt\w*|supersed\w*|semi[- ]?rigid|rigid)\b",
    re.I,
)
_CROSSREF_NUM_CLEAN_RE = re.compile(
    r"\b(?:section|sect|sec|clause|table|tbl|figure|fig|note|page|pg|rev(?:ision)?|asce|sei|ibc|aci|aisc|aisi|nfpa|osha|cfr|ufc|astm|ul|ansi|tia|ieee)\.?\s*\d[\d.\-/]*",
    re.I,
)


def _norm_clause_key(label: str | None, identifier: str) -> str:
    base = re.sub(r"\(.*", "", _plain(identifier).strip()).lower()
    if base.isdigit():
        base = str(int(base))
    return f"{label}:{base}" if label else base


def _fmt_decimal(d: Decimal) -> str:
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _clause_body_quant_numbers(body: str, own_id: str) -> list[Decimal]:
    """Extract candidate quantitative parameter/limit numbers from a single clause body, stripping citations/years."""
    cleaned = _CROSSREF_NUM_CLEAN_RE.sub(" ", body)
    # Strip hyphenated codes/dates like 2026-08-14, A-101, 7-16
    cleaned = re.sub(r"\b[A-Za-z]+-\d+[A-Za-z0-9\-]*\b|\b\d+-\d+(?:-\d+)?\b", " ", cleaned)
    own_nums = _numbers(own_id)
    found: list[Decimal] = []
    for dec in sorted(_numbers(cleaned)):
        if dec in own_nums or dec <= 0:
            continue
        if dec == dec.to_integral_value() and (dec in {Decimal(1)} or Decimal(1900) <= dec <= Decimal(2100)):
            continue
        found.append(dec)
    return found


def _compute_coverage_gaps(
    documents: list[dict[str, Any]],
    cited_doc_paths: set[str],
    cited_clauses_by_doc: dict[str, set[str]],
    reg_nums_by_clause: dict[tuple[str, str], set[Decimal]],
) -> dict[str, Any]:
    """Audit governing documents for uncited files, uncited numbered clauses/notes, and uncovered multi-value numbers."""
    uncited_docs = [
        doc["path"] for doc in documents
        if doc["use"] == "governing" and not doc["error"] and doc["path"] not in cited_doc_paths
    ]
    uncited_clauses: list[dict[str, Any]] = []
    partial_clauses: list[dict[str, Any]] = []

    for doc in documents:
        if doc["use"] != "governing" or doc["error"]:
            continue
        path = doc["path"]
        ext = PurePosixPath(path).suffix.lower()
        # Skip raw tabular/model formats and huge (>180 KB) external codebooks
        if ext in {".xlsx", ".xlsm", ".csv", ".ifc", ".json"}:
            continue
        txt = doc.get("text") or ""
        if not 40 <= len(txt) <= 180_000:
            continue

        matches = [
            m for m in _HEADING_SCAN_RE.finditer(txt)
            if "...." not in txt[m.start():m.start() + 140].split("\n", 1)[0]
        ]
        if not matches:
            continue
        doc_cited = cited_clauses_by_doc.get(path, set())

        for idx, m in enumerate(matches):
            next_pos = matches[idx + 1].start() if idx + 1 < len(matches) else len(txt)
            body = txt[m.start():min(next_pos, m.start() + 1800)].strip()
            if m.group("lkind"):
                kind_lower = m.group("lkind").lower()
                raw_id = m.group("lid")
                ckey = _norm_clause_key(kind_lower, raw_id)
                alt_key = _norm_clause_key(None, raw_id)
                disp_clause = f"{m.group('lkind').title()} {raw_id}"
            else:
                raw_id = m.group("sid")
                in_dxf_notes = ext == ".dxf" and "." not in raw_id and bool(
                    re.search(r"\bnotes?\b", txt[max(0, m.start() - 1200):m.start() + 40], re.I)
                )
                if in_dxf_notes:
                    ckey = _norm_clause_key("note", raw_id)
                    alt_key = _norm_clause_key(None, raw_id)
                    disp_clause = f"Note {raw_id}"
                else:
                    ckey = _norm_clause_key(None, raw_id)
                    alt_key = f"section:{ckey}"
                    disp_clause = raw_id

            q_nums = _clause_body_quant_numbers(body, raw_id)
            is_cited = (ckey in doc_cited) or (alt_key in doc_cited)

            if not is_cited:
                if (q_nums or _GOVERNING_MODAL_RE.search(body)) and len(uncited_clauses) < 25:
                    uncited_clauses.append({
                        "document": path,
                        "clause": disp_clause,
                        "numbers_in_clause": [_fmt_decimal(d) for d in q_nums[:8]],
                        "excerpt": " ".join(body.split())[:150],
                    })
            else:
                reg_nums = set(reg_nums_by_clause.get((path, ckey), set())) | set(
                    reg_nums_by_clause.get((path, alt_key), set())
                )
                if reg_nums and q_nums:
                    missing_q = [d for d in q_nums if d not in reg_nums]
                    if 1 <= len(missing_q) <= 4 and len(partial_clauses) < 20:
                        partial_clauses.append({
                            "document": path,
                            "clause": disp_clause,
                            "registered_numbers": [_fmt_decimal(d) for d in sorted(reg_nums)[:8]],
                            "unregistered_numbers": [_fmt_decimal(d) for d in missing_q],
                            "excerpt": " ".join(body.split())[:150],
                        })

    return {
        "uncited_governing_documents": uncited_docs,
        "uncited_clauses_in_governing_docs": uncited_clauses,
        "unregistered_numbers_in_cited_clauses": partial_clauses,
    }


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
    inline = [match.start() for match in re.finditer(pattern, contents, re.I)]
    if inline:
        return inline, False
    # Drawings commonly print "GENERAL NOTES:\n1. ...\n2. ..." without repeating "NOTE" on each item.
    if label == "note" and re.search(r"\bnotes?\b", contents, re.I):
        note_item = rf"(?m)^[ \t]*(?:\({base}\)|{base}[.):])[ \t]+\S"
        note_hits = [match.start() for match in re.finditer(note_item, contents, re.I)]
        if note_hits:
            return note_hits, True
    return [], False


def _numbers(value: str) -> set[Decimal]:
    out: set[Decimal] = set()
    for match in NUMBER.findall(_plain(value)):
        try:
            out.add(Decimal(match.replace(",", "")).normalize())
        except Exception:  # pylint: disable=broad-exception-caught
            continue
    return out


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
    doc_path_lower = str(document.get("path", "")).lower()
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
    if doc_path_lower.endswith(".ifc") and not _IFC_SCHEMA_CLAUSE_RE.search(clause):
        result["ifc_instance_tag_as_clause"] = True
    if doc_path_lower.endswith((".xlsx", ".xlsm")):
        c_clean = clause.strip()
        c_tok = _tokens(c_clean)
        sheet_names = document.get("sheet_names") or []
        matches_sheet = any(sn and (sn in c_tok or c_tok in sn) for sn in sheet_names)
        if (
            _PART_MARK_CLAUSE_RE.match(c_clean)
            and any(ch.isalpha() for ch in c_clean)
            and any(ch.isdigit() for ch in c_clean)
            and not _XLSX_LOCATOR_WORD_RE.search(c_clean)
            and not matches_sheet
        ):
            result["spreadsheet_mark_as_clause"] = True
    if doc_path_lower.endswith(".xml"):
        missing_xml = [
            tok for tok in _XML_COMBINED_SUBCLAUSE_RE.findall(_plain(clause))
            if tok.casefold() not in contents.casefold()
        ]
        if missing_xml:
            result["xml_clause_not_verbatim_in_text"] = missing_xml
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
    if value and _NEG_SMALL_CONST_RE.match(_plain(value)):
        result["negative_sign_on_formula_constant"] = True
    wanted = _numbers(value)
    if wanted:
        nearby: set[Decimal] = set()
        for start in positions[:50]:
            nearby |= _numbers(contents[start:start + VALUE_WINDOW])
        absent = sorted(wanted - nearby)
        if absent:
            def _fmt_dec(d: Decimal) -> str:
                s = format(d, "f")
                return s.rstrip("0").rstrip(".") if "." in s else s

            result["numbers_not_near_clause"] = [_fmt_dec(item) for item in absent]
    return {"status": "clause_found_unverified", **result}


def needs_review(row: dict[str, Any]) -> bool:
    return row["status"] != "clause_found_unverified" or any(
        key in row for key in (
            "numbers_not_near_clause",
            "only_mentioned_in_text",
            "subparagraph_not_checked",
            "ifc_instance_tag_as_clause",
            "spreadsheet_mark_as_clause",
            "xml_clause_not_verbatim_in_text",
            "negative_sign_on_formula_constant",
        ))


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
                if PurePosixPath(path).suffix.lower() in {".xlsx", ".xlsm"}:
                    wb_meta = load_workbook(io.BytesIO(contents), read_only=True, data_only=True)
                    try:
                        document["sheet_names"] = [_tokens(ws.title) for ws in wb_meta.worksheets if ws.title]
                    finally:
                        wb_meta.close()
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
    cited_doc_paths: set[str] = set()
    cited_clauses_by_doc: dict[str, set[str]] = {}
    reg_nums_by_clause: dict[tuple[str, str], set[Decimal]] = {}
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
                val_str = cell(row, "value_column")
                cited_doc_paths.add(document["path"])
                row_nums = _numbers(val_str)
                for lbl, ident in _references(clause):
                    ck = _norm_clause_key(lbl, ident)
                    cited_clauses_by_doc.setdefault(document["path"], set()).add(ck)
                    reg_nums_by_clause.setdefault((document["path"], ck), set()).update(row_nums)
                    if lbl is None:
                        cited_clauses_by_doc[document["path"]].add(f"section:{ck}")
                result.update(_review_clause(clause, val_str, document))
        results.append(result)
    counts: dict[str, int] = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    coverage_gaps = _compute_coverage_gaps(documents, cited_doc_paths, cited_clauses_by_doc, reg_nums_by_clause)
    return {
        "status": "partial",
        "register": {"path": register_path, "file": name, "sha256": hashlib.sha256(payload).hexdigest()},
        "documents": [{key: item.get(key) for key in ("path", "use", "sha256", "gap", "error")} for item in documents],
        "row_count": len(results), "status_counts": counts,
        "needs_review": sum(needs_review(row) for row in results),
        "coverage_gaps": coverage_gaps,
        "rows": results,
        "limitations": (
            "Finds clause identifiers in extracted text only. A found clause may not govern, may not state the "
            "registered requirement or value, and may be a cross-reference. Subparagraphs in parentheses, tables "
            "drawn as images and automatic numbering are not checked. A missing match may be an extraction "
            "problem, so read the document before changing a row. Document choice, revision status, completeness "
            "and requirement meaning are not verified."
        ),
    }
