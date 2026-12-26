"""Prepare one drawing view with optional grid, marks, traced line and symbol matches."""

from __future__ import annotations

from io import BytesIO
from threading import Lock
from typing import Any, NamedTuple

import numpy as np
from PIL import Image

from engineering.common.validation import InputError
from engineering.common.visual_geometry.drawing_images import encode_view, image_box, inspect_image, prepare_image_view
from engineering.common.visual_geometry.dxf_pages import dxf_notes, dxf_to_pdf, is_dxf
from engineering.common.visual_geometry.page_lines import TOUCH, trace_line, trace_notes
from engineering.common.visual_geometry.pdf_pages import (
    PAGE_DPI, is_pdf, page_gray, page_notes, page_strokes, prepare_page_view,
)
from engineering.common.visual_geometry.template_match import CERTAIN_SCORE, find_similar
from engineering.common.visual_geometry.view_marks import CERTAIN, POSSIBLE, Mark, draw_grid, draw_marks, draw_trace

MAX_MARKS = 500
MAX_GAP = 200
_PDFIUM = Lock()  # PDFium is not thread-safe


class DrawingView(NamedTuple):
    metadata: dict[str, Any]
    contents: bytes  # the view the model sees
    clean: bytes  # the same view without added marks
    notes: str
    readable_scan: bool  # a full-detail view with no stored text


def _point(value: object, label: str, size: list[int]) -> tuple[float, float]:
    if (not isinstance(value, list) or len(value) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value)
            or not (0 <= value[0] <= size[0] and 0 <= value[1] <= size[1])):
        raise InputError(f"{label} must be [x, y] in source pixels within {size}")
    return float(value[0]), float(value[1])


def _similar(source: bytes, metadata: dict[str, Any], symbol: object, paged: bool) -> tuple[list[Mark], str]:
    size, box = metadata["source_size_px"], metadata["crop_px"]
    left, top, right, bottom = image_box(symbol, size, "find_like_px")
    width, height = right - left, bottom - top
    if not (8 <= width <= 300 and 8 <= height <= 300):
        raise InputError("find_like_px must frame one symbol closely, 8 to 300 pixels per side")
    # Search past the crop so that symbols on its edge are whole; count them by their centre.
    reach = max(width, height)
    search = [max(0, box[0] - reach), max(0, box[1] - reach),
              min(size[0], box[2] + reach), min(size[1], box[3] + reach)]

    def gray(area: list[int]) -> np.ndarray:
        if paged:
            return page_gray(source, metadata["page"], area)
        with Image.open(BytesIO(source)) as image:
            view = image.crop(area).convert("RGBA")
            background = Image.new("RGBA", view.size, "white")
            background.alpha_composite(view)
            return np.asarray(background.convert("L"), dtype=np.float32)

    found = [(x + search[0], y + search[1], score) for x, y, score in find_similar(gray(search), gray([left, top, right, bottom]))]
    found = [item for item in found if box[0] <= item[0] < box[2] and box[1] <= item[1] < box[3]]
    found.sort(key=lambda item: (item[2] < CERTAIN_SCORE, round(item[1] / 100), item[0]))
    close = sum(score >= CERTAIN_SCORE for _, _, score in found)
    marks = [(x, y, str(index) if score >= CERTAIN_SCORE else f"{index}?", CERTAIN if score >= CERTAIN_SCORE else POSSIBLE)
             for index, (x, y, score) in enumerate(found, 1)]
    listed = "; ".join(f"{mark[2]} [{x:.0f},{y:.0f}] {score:.2f}" for mark, (x, y, score) in zip(marks, found))
    return marks, (
        f"Symbol search in this view: {close} close matches (red) and {len(found) - close} possible ones (blue, marked ?). "
        f"{listed or 'No matches.'}\nThis is a candidate list, not the count. It finds the same size in quarter turns; it "
        "misses other sizes, angles, mirrored or partly covered symbols, and can match look-alikes, legend entries and "
        "other views of the same item. Check every mark, look for unmarked symbols area by area, and reconcile the "
        "total with a schedule."
    )


def drawing_view(
    path: str, source: bytes, page: object = None, crop_px: object = None, zoom: int = 1, grid: bool = False,
    marks_px: object = None, trace_from: object = None, trace_gap_px: float = 0, find_like_px: object = None,
) -> DrawingView:
    with _PDFIUM:
        return _drawing_view(path, source, page, crop_px, zoom, grid, marks_px, trace_from, trace_gap_px, find_like_px)


def _drawing_view(
    path: str, source: bytes, page: object, crop_px: object, zoom: int, grid: bool,
    marks_px: object, trace_from: object, trace_gap_px: float, find_like_px: object,
) -> DrawingView:
    layouts, units, texts = None, "", None
    pdf = source
    if is_dxf(path, source):
        pdf, layouts, units = dxf_to_pdf(source, PAGE_DPI)
        # The model or main layout comes first, so it is a safe default.
        page = 1 if page is None else page
        if isinstance(page, int) and not isinstance(page, bool) and 1 <= page <= len(layouts):
            texts = layouts[page - 1].texts
    paged = layouts is not None or is_pdf(source)
    if paged:
        metadata, clean = prepare_page_view(pdf, page, crop_px, zoom, texts)
        notes = (dxf_notes(layouts, metadata["page"], units) if layouts else "") + page_notes(metadata)
        scan = not metadata["text_lines"]
    else:
        if page not in (None, 1):
            raise InputError("page applies only to PDF and DXF files")
        inspect_image(source)
        metadata, clean = prepare_image_view(source, crop_px, zoom)
        notes, scan = "", True
    size, box = metadata["source_size_px"], metadata["crop_px"]
    detailed = (box[2] - box[0]) <= metadata["view_size_px"][0] * 1.05

    marks: list[Mark] = []
    if marks_px is not None:
        if not isinstance(marks_px, list) or not 1 <= len(marks_px) <= MAX_MARKS:
            raise InputError(f"marks_px must list 1 to {MAX_MARKS} [x, y] points")
        points = [_point(value, "marks_px item", size) for value in marks_px]
        marks = [(x, y, str(index), CERTAIN) for index, (x, y) in enumerate(points, 1)]
        inside = sum(box[0] <= x < box[2] and box[1] <= y < box[3] for x, y in points)
        notes += (
            f"\n{inside} of your {len(points)} marks are in this view, numbered in the order given. Look for marks that "
            "are not on an item, items marked twice, and items without a mark."
        )
    if find_like_px is not None:
        if marks:
            raise InputError("use marks_px or find_like_px, not both")
        marks, found = _similar(pdf if paged else source, metadata, find_like_px, paged)
        notes += "\n" + found
    trace = None
    if trace_from is not None:
        if not paged:
            raise InputError("trace_from needs a PDF or DXF with stored lines; follow the line in close crops instead")
        if isinstance(trace_gap_px, bool) or not isinstance(trace_gap_px, (int, float)) or not 0 <= trace_gap_px <= MAX_GAP:
            raise InputError(f"trace_gap_px must be from 0 to {MAX_GAP}")
        start = _point(trace_from, "trace_from", size)
        segments, styles, lines = page_strokes(pdf, metadata["page"], texts)
        trace = trace_line(segments, styles, lines, start, max(float(trace_gap_px), TOUCH))
        notes += "\n" + trace_notes(trace, max(float(trace_gap_px), TOUCH), PAGE_DPI)
    contents = clean
    if grid or marks or trace:
        with Image.open(BytesIO(clean)) as opened:
            image = opened.convert("RGB")
        if trace:
            image = draw_trace(image, box, trace["segments"])
        if grid:
            image = draw_grid(image, box)
        if marks:
            image = draw_marks(image, box, marks)
        contents = encode_view(image)
    return DrawingView(metadata, contents, clean, notes.strip(), scan and detailed)
