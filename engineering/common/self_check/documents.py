"""Read the text and tables of common project files."""

from __future__ import annotations

import csv
from email import policy
from email.parser import BytesParser
import io
import json
from pathlib import PurePosixPath
import re
from typing import Any, NamedTuple
from xml.etree import ElementTree
import zipfile

from openpyxl import load_workbook

MAX_TEXT = 3_000_000
MAX_ROWS = 20_000
MAX_UNPACKED = 200_000_000
MAX_EXTENSIONLESS_BYTES = 500_000
EXTRA_TEXT_EXTENSIONS = frozenset({
    ".fds", ".sec", ".inp", ".dat", ".cfg", ".ini", ".conf", ".out", ".dict", ".foam",
})
READABLE = {
    ".docx", ".xlsx", ".xlsm", ".csv", ".json", ".md", ".txt", ".pdf", ".eml", ".dxf",
    ".xml", ".yaml", ".yml", ".log", ".html", ".htm", *EXTRA_TEXT_EXTENSIONS,
}
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def is_readable_path(name: str, size: int = 1) -> bool:
    """Return True if path has a readable extension or is a bounded extensionless text candidate."""
    path = PurePosixPath(name)
    suffix = path.suffix.lower()
    if suffix in READABLE:
        return True
    base = path.name
    return suffix == "" and bool(base) and not base.startswith(".") and 0 < size <= MAX_EXTENSIONLESS_BYTES


class Table(NamedTuple):
    place: str  # sheet or table name within the file
    header: list[str]
    rows: list[list[Any]]


LIST_HEADER = ["Property", "Value"]


class Document(NamedTuple):
    name: str
    text: str
    tables: list[Table]


def _table(place: str, rows: list[list[Any]]) -> Table | None:
    """Return a table whose header is the first row with at least two text cells."""
    for index, row in enumerate(rows[:30]):
        filled = [cell for cell in row if cell not in (None, "")]
        if len(filled) >= 2 and all(isinstance(cell, str) for cell in filled) and index + 1 < len(rows):
            header = ["" if cell is None else " ".join(str(cell).split()) for cell in row]
            return Table(place, header, rows[index + 1:])
    return None


def _property_list(place: str, rows: list[list[Any]]) -> Table | None:
    """Return a sheet of property names beside their values as a table."""
    pairs = []
    for row in rows:
        filled = [cell for cell in row if cell not in (None, "")]
        if not filled:
            continue
        if len(filled) > 4 or not isinstance(filled[0], str):
            return None
        if len(filled) >= 2:
            pairs.append([" ".join(filled[0].split()), filled[1]])
    names = {name.lower() for name, _ in pairs}
    numbers = sum(isinstance(value, (int, float)) for _, value in pairs)
    if len(pairs) >= 3 and len(names) == len(pairs) and numbers >= 0.4 * len(pairs):
        return Table(place, LIST_HEADER, pairs)
    return None


def _docx(payload: bytes) -> tuple[str, list[Table]]:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
            raise ValueError("document is too large when unpacked")
        names = set(archive.namelist())
        body = ElementTree.fromstring(archive.read("word/document.xml"))
        extra_parts: list[tuple[str, ElementTree.Element]] = []
        for member in sorted(n for n in names if re.fullmatch(r"word/(?:header|footer)\d*\.xml", n)):
            extra_parts.append((PurePosixPath(member).stem, ElementTree.fromstring(archive.read(member))))
        for member, tag in (("word/footnotes.xml", "footnote"), ("word/endnotes.xml", "endnote"), ("word/comments.xml", "comment")):
            if member in names:
                extra_parts.append((tag, ElementTree.fromstring(archive.read(member))))

    def words(node: ElementTree.Element) -> str:
        parts = []
        for part in node.iter():
            if part.tag == f"{_WORD}t":
                parts.append(part.text or "")
            elif part.tag == f"{_WORD}delText" and part.text:
                parts.append(f"[DEL:{part.text}]")
            elif part.tag == f"{_WORD}tab":
                parts.append("\t")
        return "".join(parts)

    lines = [words(paragraph) for paragraph in body.iter(f"{_WORD}p")]
    for tag, root in extra_parts:
        for paragraph in root.iter(f"{_WORD}p"):
            txt = words(paragraph).strip()
            if txt:
                lines.append(f"[{tag}] {txt}")
    text = "\n".join(lines)
    tables = []
    for number, node in enumerate(body.iter(f"{_WORD}tbl"), 1):
        rows: list[list[Any]] = [
            [" ".join(words(cell).split()) for cell in row.findall(f"{_WORD}tc")] for row in node.findall(f"{_WORD}tr")
        ]
        tables.append(_table(f"table {number}", rows))
    return text, [table for table in tables if table]


def hidden_trap_summary(name: str, payload: bytes) -> str:
    """Return a concise description of DOCX comments/deletions, hidden Excel sheets/comments, or PDF annotations."""
    suffix = PurePosixPath(name).suffix.lower()
    notes: list[str] = []
    try:
        if suffix == ".docx":
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
                    return ""
                names = set(archive.namelist())
                if "word/comments.xml" in names:
                    root = ElementTree.fromstring(archive.read("word/comments.xml"))
                    count = sum(1 for c in root.findall(f".//{_WORD}comment") if "".join(c.itertext()).strip())
                    if count:
                        notes.append(f"{count} DOCX comment(s)")
                if "word/document.xml" in names:
                    doc_xml = archive.read("word/document.xml")
                    if b"delText" in doc_xml:
                        root = ElementTree.fromstring(doc_xml)
                        dels = sum(1 for d in root.iter(f"{_WORD}delText") if (d.text or "").strip())
                        if dels:
                            notes.append(f"{dels} tracked deletion(s)")
        elif suffix in (".xlsx", ".xlsm"):
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
                    return ""
                comment_files = [
                    n for n in archive.namelist()
                    if re.fullmatch(r"xl/(?:comments\d*|comments/comment\d*|threadedComments/threadedComment\d*)\.xml", n)
                ]
            wb = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
            try:
                hidden = [s.title for s in wb.worksheets if getattr(s, "sheet_state", "visible") != "visible"]
            finally:
                wb.close()
            if hidden:
                shown = ", ".join(hidden[:4]) + ("..." if len(hidden) > 4 else "")
                notes.append(f"{len(hidden)} hidden sheet(s): {shown}")
            if comment_files:
                notes.append(f"cell comments ({len(comment_files)} sheet(s))")
        elif suffix == ".pdf" and (b"/Annots" in payload or b"/AcroForm" in payload or b"/ObjStm" in payload):
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(payload))
            if not reader.is_encrypted:
                annots_count = 0
                for page in reader.pages[:150]:
                    annots = page.get("/Annots") or []
                    annot_list = annots.get_object() if hasattr(annots, "get_object") else annots
                    for raw in annot_list or []:
                        obj = raw.get_object() if hasattr(raw, "get_object") else raw
                        if isinstance(obj, dict) and (
                            str(obj.get("/Contents", "") or "").strip()
                            or str(obj.get("/Subj", "") or "").strip()
                            or str(obj.get("/RC", "") or "").strip()
                        ):
                            annots_count += 1
                if annots_count:
                    notes.append(f"{annots_count} PDF markup annotation(s)")
                fields = reader.get_fields() or {}
                if fields:
                    notes.append(f"{len(fields)} PDF AcroForm field(s)")
    except Exception:  # pylint: disable=broad-exception-caught
        return ""
    return ", ".join(notes)


def _workbook(payload: bytes) -> tuple[str, list[Table]]:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
            raise ValueError("workbook is too large when unpacked")
    workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
    lines, tables = [], []
    try:
        for sheet in workbook.worksheets:
            sheet.reset_dimensions()
            rows = [list(row) for _, row in zip(range(MAX_ROWS), sheet.iter_rows(values_only=True))]
            lines.append(sheet.title)
            lines += ["\t".join("" if cell is None else str(cell) for cell in row) for row in rows if any(
                cell is not None for cell in row
            )]
            listed = _property_list(sheet.title, rows)
            tables.append(listed)
            # A first row of two texts can be a heading or the first property, so keep both readings.
            if listed is None or isinstance(listed.rows[0][1], str):
                tables.append(_table(sheet.title, rows))
    finally:
        workbook.close()
    return "\n".join(lines), [table for table in tables if table]


def _json_tables(value: Any, place: str = "") -> list[Table]:
    """Return every list of records in a JSON value as a table."""
    if isinstance(value, dict):
        return [table for key, item in value.items() for table in _json_tables(item, f"{place}.{key}".strip("."))]
    if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
        header = list(dict.fromkeys(key for item in value for key in item))
        rows = [[item.get(key) for key in header] for item in value[:MAX_ROWS]]
        return [Table(place or "list", header, rows)]
    return []


def _pdf_annots_and_fields(payload: bytes) -> list[str]:
    """Extract PDF markup annotations (/Annots) and AcroForm widget values (/V) when present."""
    if b"/Annots" not in payload and b"/AcroForm" not in payload and b"/ObjStm" not in payload:
        return []
    extras: list[str] = []
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(payload))
        if reader.is_encrypted:
            return []
        for page in reader.pages[:250]:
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
                        body = f"{subj}: {contents}" if (subj and contents and subj != contents) else (contents or subj)
                        extras.append(f"[annot] {body}")
            except Exception:  # pylint: disable=broad-exception-caught
                continue
        try:
            fields = reader.get_fields() or {}
            for fname, field in fields.items():
                val = field.get("/V") if isinstance(field, dict) else None
                if val is not None and str(val).strip():
                    extras.append(f"[field {fname}] {str(val).strip()}")
        except Exception:  # pylint: disable=broad-exception-caught
            pass
    except Exception:  # pylint: disable=broad-exception-caught
        return []
    return extras


def read_document(name: str, payload: bytes) -> Document:
    """Read a file by its extension; unsupported or damaged files raise an exception."""
    suffix = PurePosixPath(name).suffix.lower()
    tables: list[Table] = []
    if suffix == ".docx":
        text, tables = _docx(payload)
    elif suffix in (".xlsx", ".xlsm"):
        text, tables = _workbook(payload)
    elif suffix == ".pdf":
        import pypdfium2 as pdfium

        from engineering.common.visual_geometry.drawing_view import PDFIUM

        pages = []
        with PDFIUM, pdfium.PdfDocument(payload) as document:
            for page in document:
                pages.append(page.get_textpage().get_text_bounded())
                if sum(map(len, pages)) > MAX_TEXT:
                    break
        pages.extend(_pdf_annots_and_fields(payload))
        text = "\n".join(pages)
    elif suffix == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(payload)
        body = message.get_body(("plain", "html"))
        content = body.get_content() if body else ""
        text = f"{message['subject'] or ''}\n{message['date'] or ''}\n{re.sub(r'<[^>]+>', ' ', content)}"
    elif suffix == ".dxf":
        lines_out: list[str] = []
        try:
            from pathlib import Path
            import tempfile
            import ezdxf

            with tempfile.TemporaryDirectory() as directory:
                dxf_path = Path(directory, "drawing.dxf")
                dxf_path.write_bytes(payload)
                drawing = ezdxf.readfile(dxf_path)
            for layout in drawing.layouts:
                for entity in layout:
                    kind = entity.dxftype()
                    if kind == "TEXT":
                        val = str(entity.dxf.get("text", "") or "").strip()
                        if val:
                            lines_out.append(val)
                    elif kind == "MTEXT":
                        val = entity.plain_text().strip() if hasattr(entity, "plain_text") else str(entity.text or "").strip()
                        if val:
                            lines_out.append(val)
                    elif kind == "INSERT":
                        for attrib in getattr(entity, "attribs", ()):
                            val = str(attrib.dxf.get("text", "") or "").strip()
                            if val:
                                lines_out.append(val)
        except Exception:  # pylint: disable=broad-exception-caught
            pass
        if not lines_out:
            # Fallback: group codes 1 and 3 hold TEXT, MTEXT and attribute text.
            raw = payload.decode("utf-8", "replace").splitlines()
            lines_out = [value for code, value in zip(raw[::2], raw[1::2]) if code.strip() in ("1", "3")]
        text = "\n".join(lines_out)
    elif suffix in READABLE or suffix == "":
        if suffix == "":
            if not payload or len(payload) > MAX_EXTENSIONLESS_BYTES or b"\0" in payload[:4096]:
                raise ValueError("unsupported binary or empty extensionless file")
            try:
                payload[:4096].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("non-UTF-8 extensionless file") from exc
        elif suffix in EXTRA_TEXT_EXTENSIONS and b"\0" in payload[:4096]:
            raise ValueError(f"binary {suffix} file")
        text = payload.decode("utf-8-sig", "replace")
        if suffix in (".html", ".htm"):
            text = re.sub(r"<[^>]+>", " ", text)
        elif suffix == ".csv":
            rows: list[list[Any]] = [list(row) for _, row in zip(range(MAX_ROWS), csv.reader(io.StringIO(text)))]
            table = _table("rows", rows)
            tables = [table] if table else []
        elif suffix == ".json":
            tables = _json_tables(json.loads(text))
        elif suffix == ".md":
            block: list[list[Any]] = []
            for line in [*text.splitlines(), ""]:
                if line.lstrip().startswith("|"):
                    cells = [cell.strip(" *`") for cell in line.strip().strip("|").split("|")]
                    if not all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                        block.append(cells)
                elif block:
                    table = _table(f"table {len(tables) + 1}", block)
                    tables += [table] if table else []
                    block = []
    else:
        raise ValueError(f"unsupported format {suffix}")
    return Document(name, text[:MAX_TEXT], tables)
