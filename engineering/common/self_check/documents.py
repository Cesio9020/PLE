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
READABLE = {".docx", ".xlsx", ".xlsm", ".csv", ".json", ".md", ".txt", ".pdf", ".eml", ".dxf"}
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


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
        body = ElementTree.fromstring(archive.read("word/document.xml"))

    def words(node: ElementTree.Element) -> str:
        return "".join(
            (part.text or "") if part.tag == f"{_WORD}t" else "\t" if part.tag == f"{_WORD}tab" else ""
            for part in node.iter()
        )

    text = "\n".join(words(paragraph) for paragraph in body.iter(f"{_WORD}p"))
    tables = []
    for number, node in enumerate(body.iter(f"{_WORD}tbl"), 1):
        rows: list[list[Any]] = [
            [" ".join(words(cell).split()) for cell in row.findall(f"{_WORD}tc")] for row in node.findall(f"{_WORD}tr")
        ]
        tables.append(_table(f"table {number}", rows))
    return text, [table for table in tables if table]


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
        text = "\n".join(pages)
    elif suffix == ".eml":
        message = BytesParser(policy=policy.default).parsebytes(payload)
        body = message.get_body(("plain", "html"))
        content = body.get_content() if body else ""
        text = f"{message['subject'] or ''}\n{message['date'] or ''}\n{re.sub(r'<[^>]+>', ' ', content)}"
    elif suffix == ".dxf":
        # Group code 1 holds the text of TEXT, MTEXT and attributes.
        raw = payload.decode("utf-8", "replace").splitlines()
        text = "\n".join(value for code, value in zip(raw[::2], raw[1::2]) if code.strip() == "1")
    elif suffix in READABLE:
        text = payload.decode("utf-8-sig", "replace")
        if suffix == ".csv":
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
