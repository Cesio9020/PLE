"""Coordinate-based vector PDF table, form-field and annotation extractor."""

from __future__ import annotations

import ctypes
import hashlib
import io
from typing import Any

from pypdf import PdfReader
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from engineering.common.validation import InputError, number, sequence, text
from engineering.common.visual_geometry.drawing_images import image_box
from engineering.common.visual_geometry.drawing_view import PDFIUM
from engineering.common.visual_geometry.pdf_pages import PAGE_DPI, page_transform

MAX_PDF_BYTES = 25_000_000
MAX_PAGES_DEFAULT = 25
MAX_PAGES_HARD = 50


def _extract_word_spans(page: pdfium.PdfPage, size: tuple[int, int], box: list[int] | None) -> list[dict[str, Any]]:
    """Extract word-level bounding boxes in 200-dpi source pixel coordinates."""
    text_page = page.get_textpage()
    transform = page_transform(page, size)
    spans: list[dict[str, Any]] = []
    cur_chars: list[str] = []
    cur_box = [0.0, 0.0, 0.0, 0.0]
    prev_h = 0.0

    def flush() -> None:
        nonlocal cur_chars
        word = "".join(cur_chars).strip()
        cur_chars = []
        if not word:
            return
        x0, y0, x1, y1 = cur_box
        if box is not None and (x1 < box[0] or x0 > box[2] or y1 < box[1] or y0 > box[3]):
            return
        spans.append({
            "text": word,
            "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "ymid": 0.5 * (y0 + y1),
            "h": max(1.0, y1 - y0),
        })

    try:
        count = text_page.count_chars()
        for idx in range(count):
            ch = chr(pdfium_c.FPDFText_GetUnicode(text_page, idx))
            if ch in "\r\n\t ":
                flush()
                continue
            l, r, b, t = ctypes.c_double(), ctypes.c_double(), ctypes.c_double(), ctypes.c_double()
            if not pdfium_c.FPDFText_GetCharBox(text_page, idx, l, r, b, t):
                continue
            if l.value == r.value and b.value == t.value:
                continue
            corners = [
                transform @ (px, py, 1.0)
                for px in (l.value, r.value) for py in (b.value, t.value)
            ]
            x0 = min(p[0] for p in corners)
            x1 = max(p[0] for p in corners)
            y0 = min(p[1] for p in corners)
            y1 = max(p[1] for p in corners)
            ch_h = max(1.0, y1 - y0)
            if cur_chars:
                same_line = abs(0.5 * (y0 + y1) - 0.5 * (cur_box[1] + cur_box[3])) <= max(ch_h, prev_h) * 0.65
                gap = x0 - cur_box[2]
                if not same_line or gap > max(ch_h, prev_h) * 0.55 or gap < -max(ch_h, prev_h) * 0.8:
                    flush()
            if not cur_chars:
                cur_box = [x0, y0, x1, y1]
                prev_h = ch_h
            else:
                cur_box[0] = min(cur_box[0], x0)
                cur_box[1] = min(cur_box[1], y0)
                cur_box[2] = max(cur_box[2], x1)
                cur_box[3] = max(cur_box[3], y1)
                prev_h = max(prev_h, ch_h)
            cur_chars.append(ch)
        flush()
    finally:
        text_page.close()
    return spans


def _spans_to_rows(spans: list[dict[str, Any]], row_tol: float, col_gap: float) -> list[dict[str, Any]]:
    """Cluster word spans into horizontal rows and merge nearby words into cells."""
    if not spans:
        return []
    ordered = sorted(spans, key=lambda s: (s["ymid"], s["x0"]))
    rows_raw: list[list[dict[str, Any]]] = []
    for sp in ordered:
        if rows_raw:
            avg_y = sum(item["ymid"] for item in rows_raw[-1]) / len(rows_raw[-1])
            avg_h = sum(item["h"] for item in rows_raw[-1]) / len(rows_raw[-1])
            if abs(sp["ymid"] - avg_y) <= max(row_tol, 0.35 * avg_h):
                rows_raw[-1].append(sp)
                continue
        rows_raw.append([sp])

    rows: list[dict[str, Any]] = []
    for grp in rows_raw:
        grp.sort(key=lambda s: s["x0"])
        cells: list[dict[str, Any]] = []
        for sp in grp:
            if cells and (sp["x0"] - cells[-1]["x1"]) <= col_gap:
                cells[-1]["text"] += " " + sp["text"]
                cells[-1]["x1"] = max(cells[-1]["x1"], sp["x1"])
                cells[-1]["y0"] = min(cells[-1]["y0"], sp["y0"])
                cells[-1]["y1"] = max(cells[-1]["y1"], sp["y1"])
            else:
                cells.append({
                    "text": sp["text"], "x0": sp["x0"], "y0": sp["y0"], "x1": sp["x1"], "y1": sp["y1"],
                })
        rows.append({
            "y0": min(c["y0"] for c in cells),
            "y1": max(c["y1"] for c in cells),
            "x0": min(c["x0"] for c in cells),
            "x1": max(c["x1"] for c in cells),
            "cells": cells,
        })
    return rows


def _rows_to_tables(rows: list[dict[str, Any]], page_num: int, col_gap: float) -> list[dict[str, Any]]:
    """Group consecutive multi-column rows into aligned column tables."""
    tables: list[dict[str, Any]] = []
    block: list[dict[str, Any]] = []

    def emit() -> None:
        nonlocal block
        if len(block) < 2:
            block = []
            return
        # Build unified X-column bands across the block
        intervals = sorted((c["x0"], c["x1"]) for r in block for c in r["cells"])
        bands: list[list[float]] = []
        merge_pad = col_gap * 0.25
        for lo, hi in intervals:
            if bands and lo <= bands[-1][1] + merge_pad:
                bands[-1][1] = max(bands[-1][1], hi)
            else:
                bands.append([lo, hi])
        if len(bands) < 2:
            block = []
            return
        grid: list[list[str]] = []
        for r in block:
            out_row = [""] * len(bands)
            for c in r["cells"]:
                cx = 0.5 * (c["x0"] + c["x1"])
                col_idx = min(
                    range(len(bands)),
                    key=lambda idx: 0.0 if bands[idx][0] <= cx <= bands[idx][1]
                    else min(abs(cx - bands[idx][0]), abs(cx - bands[idx][1])),
                )
                out_row[col_idx] = (out_row[col_idx] + " " + c["text"]).strip() if out_row[col_idx] else c["text"]
            grid.append(out_row)
        tables.append({
            "table_index": len(tables) + 1,
            "page": page_num,
            "bbox_px": [
                round(min(r["x0"] for r in block)),
                round(min(r["y0"] for r in block)),
                round(max(r["x1"] for r in block)),
                round(max(r["y1"] for r in block)),
            ],
            "column_count": len(bands),
            "row_count": len(grid),
            "header": grid[0],
            "rows": grid[1:],
        })
        block = []

    for r in rows:
        if len(r["cells"]) >= 2:
            if block:
                prev_h = max(8.0, block[-1]["y1"] - block[-1]["y0"])
                if (r["y0"] - block[-1]["y1"]) > max(60.0, prev_h * 4.5):
                    emit()
            block.append(r)
        else:
            emit()
    emit()
    return tables


def extract_pdf_tables(
    pdf_path: str,
    source: bytes,
    *,
    pages: list[int] | None = None,
    crop_px: list[int] | None = None,
    row_tolerance_px: float = 4.0,
    col_gap_px: float = 12.0,
    include_annotations: bool = True,
    include_form_fields: bool = True,
) -> dict[str, Any]:
    """Extract coordinate-aligned tables, raw text rows, annotations and AcroForm fields from a vector PDF."""
    pdf_path = text(pdf_path, "pdf_path")
    if len(source) > MAX_PDF_BYTES:
        raise InputError(f"PDF exceeds {MAX_PDF_BYTES // 1_000_000} MB limit")
    row_tol = number(row_tolerance_px, "row_tolerance_px", allow_zero=True)
    col_gap = number(col_gap_px, "col_gap_px", allow_zero=False)
    if not isinstance(include_annotations, bool):
        raise InputError("include_annotations must be a boolean")
    if not isinstance(include_form_fields, bool):
        raise InputError("include_form_fields must be a boolean")

    tables: list[dict[str, Any]] = []
    raw_lines_by_page: dict[str, list[str]] = {}
    with PDFIUM:
        try:
            doc = pdfium.PdfDocument(source)
        except pdfium.PdfiumError as exc:
            raise InputError(f"could not open PDF: {exc}") from exc
        try:
            page_count = len(doc)
            if pages is None:
                selected_pages = list(range(1, min(page_count, MAX_PAGES_DEFAULT) + 1))
            else:
                selected_pages = []
                for v in sequence(pages, "pages"):
                    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= page_count:
                        raise InputError(f"pages items must be integers from 1 to {page_count}")
                    if v not in selected_pages:
                        selected_pages.append(v)
                if not selected_pages:
                    raise InputError("pages must not be empty when provided")
                if len(selected_pages) > MAX_PAGES_HARD:
                    raise InputError(f"at most {MAX_PAGES_HARD} pages can be extracted in one call")
            for pnum in selected_pages:
                page = doc[pnum - 1]
                w_px, h_px = (max(1, round(side * PAGE_DPI / 72)) for side in page.get_size())
                box = image_box(crop_px, (w_px, h_px), "crop_px") if crop_px is not None else None
                spans = _extract_word_spans(page, (w_px, h_px), box)
                rows = _spans_to_rows(spans, row_tol, col_gap)
                page_tables = _rows_to_tables(rows, pnum, col_gap)
                for tbl in page_tables:
                    tbl["table_index"] = len(tables) + 1
                    tables.append(tbl)
                raw_lines_by_page[str(pnum)] = [
                    " | ".join(c["text"] for c in r["cells"]) for r in rows[:200]
                ]
        finally:
            doc.close()

    annotations: list[dict[str, Any]] = []
    form_fields: list[dict[str, Any]] = []
    if include_annotations or include_form_fields:
        try:
            reader = PdfReader(io.BytesIO(source))
            if not reader.is_encrypted:
                if include_form_fields:
                    fields = reader.get_fields() or {}
                    for fname, fobj in sorted(fields.items()):
                        val = fobj.get("/V") if isinstance(fobj, dict) else None
                        ft = fobj.get("/FT") if isinstance(fobj, dict) else None
                        form_fields.append({
                            "name": str(fname),
                            "type": str(ft or ""),
                            "value": "" if val is None else str(val),
                        })
                if include_annotations:
                    for pnum in selected_pages:
                        if pnum > len(reader.pages):
                            continue
                        annots = reader.pages[pnum - 1].get("/Annots") or []
                        annot_list = annots.get_object() if hasattr(annots, "get_object") else annots
                        for raw_a in annot_list or []:
                            obj = raw_a.get_object() if hasattr(raw_a, "get_object") else raw_a
                            if not isinstance(obj, dict):
                                continue
                            contents = str(obj.get("/Contents", "") or "").strip()
                            subj = str(obj.get("/Subj", "") or "").strip()
                            author = str(obj.get("/T", "") or "").strip()
                            subtype = str(obj.get("/Subtype", "") or "").lstrip("/")
                            if contents or subj:
                                rect = obj.get("/Rect")
                                annotations.append({
                                    "page": pnum, "subtype": subtype, "author": author,
                                    "subject": subj, "contents": contents,
                                    "rect_pt": [round(float(v), 2) for v in rect] if rect else None,
                                })
        except Exception:
            pass

    return {
        "source_path": pdf_path,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "page_count": page_count,
        "pages_extracted": selected_pages,
        "table_count": len(tables),
        "tables": tables,
        "annotation_count": len(annotations),
        "annotations": annotations[:200],
        "form_field_count": len(form_fields),
        "form_fields": form_fields[:200],
        "raw_lines_by_page": raw_lines_by_page,
    }
