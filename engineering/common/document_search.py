"""Cross-format project document inventory and full-text/annotation/comment search."""

from __future__ import annotations

import csv
from email import policy
from email.parser import BytesParser
import hashlib
import io
from pathlib import PurePosixPath
import re
from typing import Any
from xml.etree import ElementTree as ET
import zipfile

from openpyxl import load_workbook
from pypdf import PdfReader

from engineering.common.validation import InputError

MAX_FILE_BYTES = 25_000_000
MAX_UNPACKED_BYTES = 150_000_000
MAX_EXTENSIONLESS_BYTES = 500_000
MAX_ROWS_PER_SHEET = 15_000
MAX_PDF_PAGES = 250
MAX_MATCHES_HARD = 500

EXTRA_TEXT_EXTENSIONS = frozenset({
    ".fds", ".sec", ".inp", ".dat", ".cfg", ".ini", ".conf", ".out", ".dict", ".foam",
})
SUPPORTED_EXTENSIONS = frozenset({
    ".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".txt", ".md",
    ".eml", ".json", ".xml", ".yaml", ".yml", ".log", ".idf", ".dxf",
    ".html", ".htm", *EXTRA_TEXT_EXTENSIONS,
})


def is_supported_path(path: str, size: int = 1) -> bool:
    """Return True if path has a supported extension or is a bounded extensionless text candidate."""
    p = PurePosixPath(path)
    suffix = p.suffix.lower()
    if suffix in SUPPORTED_EXTENSIONS:
        return True
    base = p.name
    return suffix == "" and bool(base) and not base.startswith(".") and 0 < size <= MAX_EXTENSIONLESS_BYTES

_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

_STATUS_FLAG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SUPERSEDED", re.compile(r"\bsuperseded\b", re.I)),
    ("VOID", re.compile(r"\bvoid(?:ed)?\b", re.I)),
    ("CANCELLED", re.compile(r"\bcancell?ed\b", re.I)),
    ("DRAFT", re.compile(r"\b(?:draft|preliminary|for\s+review\s+only|not\s+for\s+construction)\b", re.I)),
    ("ADDENDUM", re.compile(r"\baddend(?:um|a)\b", re.I)),
    ("AMENDMENT", re.compile(r"\bamendment\b", re.I)),
    ("RFI", re.compile(r"\brfi\b", re.I)),
    ("BULLETIN", re.compile(r"\bbulletin\b", re.I)),
    ("HOLD", re.compile(r"\b(?:hold\s+point|on\s+hold|stop[- ]work)\b", re.I)),
    ("REVISION", re.compile(r"\b(?:rev(?:ision)?\.?\s*[A-Z0-9]+|issued\s+for\s+construction)\b", re.I)),
)


def _col_letter(index: int) -> str:
    """Convert 1-based column index to Excel column letters."""
    chars: list[str] = []
    n = index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars)) or "A"


def _detect_status_flags(path: str, sample_text: str) -> list[str]:
    combined = f"{PurePosixPath(path).name}\n{sample_text[:12_000]}"
    return [label for label, pattern in _STATUS_FLAG_PATTERNS if pattern.search(combined)]


def _extract_docx_segments(payload: bytes) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """Extract body paragraphs, tables, headers, footers, comments, footnotes and tracked deletions."""
    segments: list[tuple[str, str]] = []
    comments_count = 0
    deletions_count = 0
    first_heading = ""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
            raise ValueError("DOCX exceeds unpacked size limit")
        names = set(archive.namelist())

        def para_text(node: ET.Element) -> str:
            nonlocal deletions_count
            parts: list[str] = []
            for elem in node.iter():
                if elem.tag == f"{_WORD_NS}t" and elem.text:
                    parts.append(elem.text)
                elif elem.tag == f"{_WORD_NS}delText" and elem.text:
                    deletions_count += 1
                    parts.append(f"[DEL:{elem.text}]")
                elif elem.tag == f"{_WORD_NS}tab":
                    parts.append("\t")
            return "".join(parts).strip()

        def read_xml_paragraphs(member: str, prefix: str) -> None:
            nonlocal first_heading
            if member not in names:
                return
            root = ET.fromstring(archive.read(member))
            for idx, para in enumerate(root.iter(f"{_WORD_NS}p"), 1):
                txt = para_text(para)
                if txt:
                    if not first_heading and prefix == "body":
                        first_heading = txt[:160]
                    segments.append((f"{prefix} p{idx}", txt))

        read_xml_paragraphs("word/document.xml", "body")
        for member in sorted(n for n in names if re.fullmatch(r"word/(?:header|footer)\d*\.xml", n)):
            tag = PurePosixPath(member).stem
            read_xml_paragraphs(member, tag)
        for member, tag in (("word/footnotes.xml", "footnote"), ("word/endnotes.xml", "endnote")):
            if member in names:
                root = ET.fromstring(archive.read(member))
                for note in root.findall(f".//{_WORD_NS}{tag}"):
                    nid = note.attrib.get(f"{_WORD_NS}id", "?")
                    txt = " ".join(t for p in note.iter(f"{_WORD_NS}p") if (t := para_text(p)))
                    if txt:
                        segments.append((f"{tag} #{nid}", txt))
        if "word/comments.xml" in names:
            root = ET.fromstring(archive.read("word/comments.xml"))
            for comment in root.findall(f".//{_WORD_NS}comment"):
                cid = comment.attrib.get(f"{_WORD_NS}id", "?")
                author = comment.attrib.get(f"{_WORD_NS}author", "unknown")
                date = comment.attrib.get(f"{_WORD_NS}date", "")
                txt = " ".join(t for p in comment.iter(f"{_WORD_NS}p") if (t := para_text(p)))
                if txt:
                    comments_count += 1
                    who = f"{author}, {date[:10]}" if date else author
                    segments.append((f"comment #{cid} ({who})", txt))

        embedded_images = sorted(
            n for n in names
            if n.startswith("word/media/") and not n.endswith("/")
        )

    meta = {
        "paragraphs_indexed": len(segments),
        "annotation_or_comment_count": comments_count,
        "tracked_deletions_count": deletions_count,
        "embedded_image_count": len(embedded_images),
        "embedded_images": embedded_images[:50],
        "first_heading_or_subject": first_heading,
    }
    return segments, meta


def _extract_xlsx_segments(payload: bytes) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """Extract all sheets (including hidden ones), cell values, and Excel cell comments."""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
            raise ValueError("XLSX exceeds unpacked size limit")
        zip_names = set(archive.namelist())
        raw_comments: list[tuple[str, str]] = []
        for member in sorted(
            n for n in zip_names
            if re.fullmatch(r"xl/(?:comments\d*|comments/comment\d*|threadedComments/threadedComment\d*)\.xml", n)
        ):
            try:
                root = ET.fromstring(archive.read(member))
                authors = [
                    "".join(a.itertext()).strip()
                    for a in root.findall(f".//{_XLSX_NS}author")
                ]
                for cm in root.findall(f".//{_XLSX_NS}comment"):
                    ref = cm.attrib.get("ref", "?")
                    author_idx = cm.attrib.get("authorId")
                    author = (
                        authors[int(author_idx)]
                        if author_idx is not None and author_idx.isdigit() and int(author_idx) < len(authors)
                        else ""
                    )
                    txt = " ".join("".join(cm.itertext()).split())
                    if txt:
                        tag = f"{PurePosixPath(member).stem}!{ref}" + (f" ({author})" if author else "")
                        raw_comments.append((tag, txt))
            except ET.ParseError:
                pass

        embedded_images = sorted(
            n for n in zip_names
            if (n.startswith("xl/media/") or n.startswith("xl/charts/")) and not n.endswith("/")
        )

    wb = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
    segments: list[tuple[str, str]] = []
    sheet_names: list[str] = []
    hidden_sheets: list[str] = []
    try:
        for sheet in wb.worksheets:
            sheet_names.append(sheet.title)
            is_hidden = getattr(sheet, "sheet_state", "visible") != "visible"
            if is_hidden:
                hidden_sheets.append(sheet.title)
            sheet_tag = f"{sheet.title} [hidden]" if is_hidden else sheet.title
            sheet.reset_dimensions()
            for r_idx, row in enumerate(sheet.iter_rows(values_only=True), 1):
                if r_idx > MAX_ROWS_PER_SHEET:
                    break
                cells = [
                    f"{_col_letter(c_idx)}{r_idx}={val}"
                    for c_idx, val in enumerate(row, 1)
                    if val is not None and str(val).strip() != ""
                ]
                if cells:
                    segments.append((f"{sheet_tag} row {r_idx}", " | ".join(cells)))
    finally:
        wb.close()

    segments.extend(raw_comments)
    meta = {
        "sheets": sheet_names,
        "hidden_sheets": hidden_sheets,
        "annotation_or_comment_count": len(raw_comments),
        "embedded_image_count": len(embedded_images),
        "embedded_images": embedded_images[:50],
        "first_heading_or_subject": ", ".join(sheet_names[:8]),
    }
    return segments, meta


def _extract_pdf_segments(payload: bytes) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """Extract per-page PDF text plus PDF markup annotations (/Annots) and AcroForm fields."""
    reader = PdfReader(io.BytesIO(payload))
    if reader.is_encrypted:
        raise ValueError("PDF is encrypted")
    page_count = len(reader.pages)
    segments: list[tuple[str, str]] = []
    annots_count = 0
    form_fields_count = 0
    text_pages_count = 0
    first_line = ""
    for idx, page in enumerate(reader.pages[:MAX_PDF_PAGES], 1):
        try:
            page_text = (page.extract_text() or "").strip()
        except Exception:
            page_text = ""
        if page_text:
            text_pages_count += 1
            if not first_line:
                first_line = next((ln.strip() for ln in page_text.splitlines() if ln.strip()), "")[:160]
            segments.append((f"page {idx}", page_text))
        annots = page.get("/Annots") or []
        try:
            annot_list = annots.get_object() if hasattr(annots, "get_object") else annots
        except Exception:
            annot_list = []
        for raw_annot in annot_list or []:
            try:
                obj = raw_annot.get_object() if hasattr(raw_annot, "get_object") else raw_annot
                if not isinstance(obj, dict):
                    continue
                subtype = str(obj.get("/Subtype", ""))
                contents = str(obj.get("/Contents", "") or "").strip()
                if not contents and obj.get("/RC"):
                    contents = " ".join(re.sub(r"<[^>]+>", " ", str(obj.get("/RC") or "")).split())
                subj = str(obj.get("/Subj", "") or "").strip()
                author = str(obj.get("/T", "") or "").strip()
                if contents or subj:
                    annots_count += 1
                    label = f"page {idx} annot {subtype.lstrip('/')}" + (f" ({author})" if author else "")
                    body = f"{subj}: {contents}" if (subj and contents and subj != contents) else (contents or subj)
                    segments.append((label, body))
            except Exception:
                continue
    try:
        fields = reader.get_fields() or {}
        for fname, field in fields.items():
            val = field.get("/V") if isinstance(field, dict) else None
            if val is not None and str(val).strip():
                form_fields_count += 1
                segments.append((f"form field {fname}", str(val).strip()))
    except Exception:
        pass
    meta = {
        "page_count": page_count,
        "text_pages_count": text_pages_count,
        "no_extractable_page_text": page_count > 0 and text_pages_count == 0,
        "pages_truncated": page_count > MAX_PDF_PAGES,
        "annotation_or_comment_count": annots_count,
        "form_field_count": form_fields_count,
        "first_heading_or_subject": first_line,
    }
    return segments, meta


def _extract_eml_segments(payload: bytes) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    msg = BytesParser(policy=policy.default).parsebytes(payload)
    headers = []
    for key in ("From", "To", "Cc", "Date", "Subject"):
        if msg.get(key):
            headers.append(f"{key}: {msg.get(key)}")
    attachments = [
        part.get_filename()
        for part in msg.walk()
        if part.get_filename()
    ]
    if attachments:
        headers.append(f"Attachments: {', '.join(attachments)}")
    body_part = msg.get_body(("plain", "html"))
    body = body_part.get_content() if body_part else ""
    if body_part and body_part.get_content_type() == "text/html":
        body = re.sub(r"<[^>]+>", " ", body)
    segments = [("email headers", "\n".join(headers))]
    for idx, line in enumerate(body.splitlines(), 1):
        if line.strip():
            segments.append((f"line {idx}", line.strip()))
    meta = {
        "subject": str(msg.get("Subject") or ""),
        "date": str(msg.get("Date") or ""),
        "attachments": attachments,
        "annotation_or_comment_count": 0,
        "first_heading_or_subject": str(msg.get("Subject") or "")[:160],
    }
    return segments, meta


def _decode_dxf_codes(val: str) -> str:
    """Decode common AutoCAD %% control sequences into searchable Unicode symbols."""
    return (
        re.sub(r"%%c", "\u00d8", val, flags=re.I)
        .replace("%%d", "\u00b0").replace("%%D", "\u00b0")
        .replace("%%p", "\u00b1").replace("%%P", "\u00b1")
    )


def _extract_dxf_segments(payload: bytes) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """Extract TEXT, full multi-chunk MTEXT, MLEADER, DIMENSION and INSERT ATTRIB strings via ezdxf."""
    segments: list[tuple[str, str]] = []
    try:
        from pathlib import Path
        import tempfile
        from ezdxf import recover
        from ezdxf.tools.text import plain_mtext

        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder, "doc.dxf")
            p.write_bytes(payload)
            doc, _ = recover.readfile(p)
        for layout_name in doc.layouts.names_in_taborder():
            space = doc.layouts.get(layout_name)
            for entity in space:
                dt = entity.dxftype()
                lyr = getattr(entity.dxf, "layer", "0") or "0"
                if dt == "TEXT":
                    txt = _decode_dxf_codes(" ".join((entity.dxf.text or "").split()))
                    if txt:
                        segments.append((f"{layout_name}/{lyr} TEXT", txt))
                elif dt == "MTEXT":
                    try:
                        raw_m = entity.plain_text()
                    except Exception:
                        raw_m = getattr(entity, "text", "") or ""
                    mtext_lines = [" ".join(ln.split()) for ln in str(raw_m).replace("\\P", "\n").splitlines() if ln.strip()]
                    txt = _decode_dxf_codes("\n".join(mtext_lines))
                    if txt:
                        segments.append((f"{layout_name}/{lyr} MTEXT", txt))
                elif dt in ("MLEADER", "MULTILEADER"):
                    ctx = getattr(entity, "context", None)
                    mt = getattr(ctx, "mtext", None) if ctx is not None else None
                    raw_ml = getattr(mt, "default_content", "") if mt is not None else ""
                    txt = _decode_dxf_codes(" ".join(plain_mtext(raw_ml).split())) if raw_ml else ""
                    if txt:
                        segments.append((f"{layout_name}/{lyr} MLEADER", txt))
                elif dt == "DIMENSION":
                    ov = (entity.dxf.text or "").strip()
                    if ov and ov != "<>":
                        segments.append((f"{layout_name}/{lyr} DIMENSION", _decode_dxf_codes(" ".join(ov.split()))))
                    else:
                        try:
                            meas = entity.get_measurement()
                            if isinstance(meas, (int, float)):
                                segments.append((f"{layout_name}/{lyr} DIMENSION", f"{meas:.4g}"))
                        except Exception:
                            pass
                elif dt == "INSERT":
                    bname = getattr(entity.dxf, "name", "")
                    for att in getattr(entity, "attribs", ()) or ():
                        tag = (getattr(att.dxf, "tag", "") or "").strip()
                        val = _decode_dxf_codes(" ".join((getattr(att.dxf, "text", "") or "").split()))
                        if val:
                            segments.append((f"{layout_name}/{lyr} INSERT {bname}.{tag}", val))
    except Exception:
        # Fallback to raw ASCII group-code scan (1, 3, 304) if ezdxf fails.
        raw = payload.decode("utf-8", "replace").splitlines()
        for idx in range(0, len(raw) - 1, 2):
            if raw[idx].strip() in ("1", "3", "304") and raw[idx + 1].strip():
                segments.append((f"dxf line {idx + 2}", _decode_dxf_codes(raw[idx + 1].strip())))
    meta = {
        "text_entities": len(segments),
        "annotation_or_comment_count": 0,
        "first_heading_or_subject": segments[0][1][:160] if segments else "",
    }
    return segments, meta


def _extract_text_segments(payload: bytes, suffix: str) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    decoded = payload.decode("utf-8-sig", "replace")
    if suffix in (".html", ".htm"):
        decoded = re.sub(r"<[^>]+>", " ", decoded)
    segments: list[tuple[str, str]] = []
    if suffix == ".csv":
        for idx, row in enumerate(csv.reader(io.StringIO(decoded)), 1):
            if idx > MAX_ROWS_PER_SHEET:
                break
            line = " | ".join(cell.strip() for cell in row if cell.strip())
            if line:
                segments.append((f"row {idx}", line))
    else:
        for idx, line in enumerate(decoded.splitlines(), 1):
            if line.strip():
                segments.append((f"line {idx}", line.strip()))
    first = segments[0][1][:160] if segments else ""
    return segments, {
        "lines_indexed": len(segments),
        "annotation_or_comment_count": 0,
        "first_heading_or_subject": first,
    }


def _extract_file(path: str, payload: bytes) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf_segments(payload)
    if suffix == ".docx":
        return _extract_docx_segments(payload)
    if suffix in (".xlsx", ".xlsm"):
        return _extract_xlsx_segments(payload)
    if suffix == ".eml":
        return _extract_eml_segments(payload)
    if suffix == ".dxf":
        return _extract_dxf_segments(payload)
    if suffix == "":
        if not payload or len(payload) > MAX_EXTENSIONLESS_BYTES or b"\0" in payload[:4096]:
            raise ValueError("binary or empty extensionless file")
        try:
            payload[:4096].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("non-UTF-8 extensionless file") from exc
        return _extract_text_segments(payload, "")
    if suffix in SUPPORTED_EXTENSIONS:
        if suffix in EXTRA_TEXT_EXTENSIONS and b"\0" in payload[:4096]:
            raise ValueError(f"binary {suffix} file")
        return _extract_text_segments(payload, suffix)
    raise ValueError(f"unsupported extension: {suffix}")


def search_project_documents(
    files: dict[str, bytes],
    *,
    mode: str = "inventory",
    query: str | None = None,
    regex: bool = False,
    case_sensitive: bool = False,
    max_matches: int = 100,
) -> dict[str, Any]:
    """Inventory or search project documents across PDF, DOCX, XLSX, CSV, EML, DXF and text files."""
    if mode not in ("inventory", "query"):
        raise InputError("mode must be 'inventory' or 'query'")
    if not isinstance(regex, bool):
        raise InputError("regex must be a boolean")
    if not isinstance(case_sensitive, bool):
        raise InputError("case_sensitive must be a boolean")
    if isinstance(max_matches, bool) or not isinstance(max_matches, int) or not 1 <= max_matches <= MAX_MATCHES_HARD:
        raise InputError(f"max_matches must be an integer from 1 to {MAX_MATCHES_HARD}")

    pattern: re.Pattern[str] | None = None
    if mode == "query":
        if not isinstance(query, str) or not query.strip():
            raise InputError("query must be a non-empty string when mode is 'query'")
        flags = 0 if case_sensitive else re.I
        try:
            pattern = re.compile(query if regex else re.escape(query), flags)
        except re.error as exc:
            raise InputError(f"invalid regex query: {exc}") from exc

    inventory: list[dict[str, Any]] = []
    matches: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    total_matches = 0

    for path in sorted(files):
        payload = files[path]
        suffix = PurePosixPath(path).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS and suffix != "":
            skipped.append({"path": path, "reason": f"unsupported extension {suffix}"})
            continue
        if suffix == "" and (not payload or len(payload) > MAX_EXTENSIONLESS_BYTES):
            skipped.append({"path": path, "reason": "extensionless file empty or too large"})
            continue
        if len(payload) > MAX_FILE_BYTES:
            skipped.append({"path": path, "reason": f"exceeds {MAX_FILE_BYTES // 1_000_000} MB limit"})
            continue
        try:
            segments, meta = _extract_file(path, payload)
        except Exception as exc:
            skipped.append({"path": path, "reason": str(exc)[:180]})
            continue

        sample = "\n".join(text for _, text in segments[:40])
        status_flags = _detect_status_flags(path, sample)
        entry = {
            "path": path,
            "format": suffix.lstrip(".") or "text",
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "status_flags": status_flags,
            **meta,
        }
        inventory.append(entry)

        if pattern is not None:
            for locator, text_val in segments:
                for hit in pattern.finditer(text_val):
                    total_matches += 1
                    if len(matches) < max_matches:
                        lo = max(0, hit.start() - 120)
                        hi = min(len(text_val), hit.end() + 120)
                        snippet = " ".join(text_val[lo:hi].split())
                        if lo > 0:
                            snippet = "..." + snippet
                        if hi < len(text_val):
                            snippet = snippet + "..."
                        matches.append({
                            "path": path,
                            "locator": locator,
                            "match": hit.group(0),
                            "snippet": snippet,
                            "status_flags": status_flags,
                        })

    scanned_pdfs = [d["path"] for d in inventory if d.get("no_extractable_page_text")]
    result: dict[str, Any] = {
        "mode": mode,
        "files_indexed": len(inventory),
        "files_skipped": len(skipped),
        "skipped": skipped[:50],
        "scanned_or_no_text_pdfs": scanned_pdfs,
    }
    if mode == "inventory":
        result["documents"] = inventory
        result["flagged_documents"] = [
            {"path": d["path"], "status_flags": d["status_flags"]}
            for d in inventory if d["status_flags"]
        ]
        result["documents_with_comments_or_annotations"] = [
            {"path": d["path"], "count": d["annotation_or_comment_count"]}
            for d in inventory if d.get("annotation_or_comment_count", 0) > 0
        ]
        result["documents_with_hidden_sheets"] = [
            {"path": d["path"], "hidden_sheets": d["hidden_sheets"]}
            for d in inventory if d.get("hidden_sheets")
        ]
        result["documents_with_embedded_images"] = [
            {"path": d["path"], "count": d["embedded_image_count"], "images": d["embedded_images"]}
            for d in inventory if d.get("embedded_image_count", 0) > 0
        ]
    else:
        result["query"] = query
        result["regex"] = regex
        result["total_matches"] = total_matches
        result["matches_truncated"] = total_matches > len(matches)
        result["matches"] = matches
    return result
