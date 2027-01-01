"""Prepare one drawing view with optional grid, marks, traced line and symbol matches."""

from __future__ import annotations

from io import BytesIO
import math
from threading import Lock
from typing import Any, NamedTuple

import numpy as np
from PIL import Image

from engineering.common.validation import InputError
from engineering.common.visual_geometry.drawing_images import (
    MAX_VIEW_PX, encode_view, flatten_alpha, image_box, open_normalized_image, prepare_image_view_pil,
)
from engineering.common.visual_geometry.dxf_pages import dxf_notes, dxf_to_pdf, is_dxf
from engineering.common.visual_geometry.page_lines import START_RADIUS, TOUCH, shape_notes, trace_line, trace_notes
from engineering.common.visual_geometry.pdf_pages import (
    PAGE_DPI, is_pdf, page_gray, page_notes, page_shapes, page_strokes, prepare_page_view_pil,
)
from engineering.common.visual_geometry.raster_lines import raster_segments
from engineering.common.visual_geometry.template_match import (
    CERTAIN_SCORE, VARIANT_AREA, find_similar, find_variants,
)
from engineering.common.visual_geometry.view_marks import CERTAIN, POSSIBLE, Mark, draw_grid, draw_marks, draw_trace

MAX_MARKS = 500
MAX_GAP = 200
LARGE_SHEET_PX = 2400  # 12 inches: smaller pages are usually documents, not drawings
SCAN_REACH = 2000
PDFIUM = Lock()  # PDFium is not thread-safe


class DrawingView(NamedTuple):
    metadata: dict[str, Any]
    contents: bytes  # the view the model sees
    clean: bytes  # the same view without added marks
    notes: str
    readable_scan: bool  # a full-detail view with no stored text
    drawing: bool  # a DXF or a large sheet, rather than a document page or small image


def _point(value: object, label: str, size: list[int]) -> tuple[float, float]:
    if (not isinstance(value, list) or len(value) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value)
            or not (0 <= value[0] <= size[0] and 0 <= value[1] <= size[1])):
        raise InputError(f"{label} must be [x, y] in source pixels within {size}")
    return float(value[0]), float(value[1])


def _gray(source: bytes, metadata: dict[str, Any], paged: bool, area: list[int]) -> np.ndarray:
    """Return part of the drawing at source pixels as gray levels."""
    if paged:
        with PDFIUM:
            return page_gray(source, metadata["page"], area)
    image = open_normalized_image(source, page=metadata.get("page"))
    return np.asarray(flatten_alpha(image.crop(area)).convert("L"), dtype=np.float32)


def _scanned_trace(
    source: bytes, metadata: dict[str, Any], paged: bool, start: tuple[float, float], gap: float,
) -> dict[str, Any]:
    """Follow a line in the image itself, within the crop and a set distance of the start."""
    box = metadata["crop_px"]
    area = [max(box[0], int(start[0]) - SCAN_REACH), max(box[1], int(start[1]) - SCAN_REACH),
            min(box[2], int(start[0]) + SCAN_REACH), min(box[3], int(start[1]) + SCAN_REACH)]
    if not (area[0] <= start[0] < area[2] and area[1] <= start[1] < area[3]):
        raise InputError("trace_from must be inside crop_px to follow a scanned line")
    gray = _gray(source, metadata, paged, area)
    # Long strokes first; short ones, which include dashes but also lettering, only if needed.
    for shortest in (40, 14):
        segments, styles = raster_segments(gray, shortest)
        if len(segments):
            segments = segments + np.array([area[0], area[1], area[0], area[1]])
            try:
                return trace_line(segments, styles, [], start, gap, scanned=True)
            except InputError:
                continue
    raise InputError(f"no straight line found within {START_RADIUS} pixels of trace_from; use grid to place the point")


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

    region = _gray(source, metadata, paged, search)
    template = _gray(source, metadata, paged, [left, top, right, bottom])
    upright = find_similar(region, template)
    thorough = region.size <= VARIANT_AREA
    others = []
    if thorough:
        others = find_variants(region, template, [item for item in upright if item[2] >= CERTAIN_SCORE])
        # Where both searches found a doubtful match, keep the one that fits better.
        spacing = 0.6 * min(template.shape)

        def beaten(item: tuple[Any, ...], rivals: list[Any]) -> bool:
            return any(max(abs(item[0] - x), abs(item[1] - y)) <= spacing and score > item[2] for x, y, score, *_ in rivals)

        upright, others = (
            [item for item in upright if item[2] >= CERTAIN_SCORE or not beaten(item, others)],
            [item for item in others if not beaten(item, upright)],
        )
    found = [
        (x + search[0], y + search[1], score, note)
        for x, y, score, note in [*((*item, "") for item in upright), *others]
    ]
    found = [item for item in found if box[0] <= item[0] < box[2] and box[1] <= item[1] < box[3]]
    certain = [score >= CERTAIN_SCORE and not note for _, _, score, note in found]
    order = sorted(range(len(found)), key=lambda i: (not certain[i], round(found[i][1] / 100), found[i][0]))
    close = sum(certain)
    marks, entries = [], []
    for number, i in enumerate(order, 1):
        x, y, score, note = found[i]
        label = str(number) if certain[i] else f"{number}?"
        marks.append((x, y, label, CERTAIN if certain[i] else POSSIBLE))
        entries.append(f"{label} [{x:.0f},{y:.0f}] {score:.2f}" + (f" {note}" if note else ""))
    listed = "; ".join(entries)
    scope = (
        "It also tried every 7.5 degrees, sizes from 0.55 to 1.7 times and mirror images; those matches are always listed as "
        "possible. " if thorough else
        "This area is too large to try other angles and sizes; use crops of about 2000 x 2000 px for that. "
    )
    return marks, (
        f"Symbol search in this view: {close} close matches (red) and {len(found) - close} possible ones (blue, marked ?). "
        f"{listed or 'No matches.'}\n{scope}This is a candidate list, not the count: it can miss partly covered symbols "
        "and match look-alikes, legend entries and other views of the same item. Check every mark, look for unmarked symbols area by area, and reconcile the "
        "total with a schedule."
    )


def drawing_view(
    path: str, source: bytes, page: object = None, crop_px: object = None, zoom: int = 1, grid: bool = False,
    marks_px: object = None, trace_from: object = None, trace_gap_px: float = 0, find_like_px: object = None,
    clamp_crop: bool = False,
) -> DrawingView:
    return _drawing_view(
        path, source, page, crop_px, zoom, grid, marks_px, trace_from, trace_gap_px, find_like_px, clamp_crop,
    )


def _drawing_view(
    path: str, source: bytes, page: object, crop_px: object, zoom: int, grid: bool,
    marks_px: object, trace_from: object, trace_gap_px: float, find_like_px: object, clamp_crop: bool = False,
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
        with PDFIUM:
            metadata, clean_image = prepare_page_view_pil(pdf, page, crop_px, zoom, texts, clamp_crop=clamp_crop)
        clean = encode_view(clean_image)
        notes = (dxf_notes(layouts, metadata["page"], units) if layouts else "") + page_notes(metadata)
        static_count = metadata.get("static_text_count", len(metadata["text_lines"]))
        # Treat empty-text scans, hybrid raster+stamp PDFs, and pre-OCR'd invisible-text scans as scans.
        scan = (
            (static_count == 0 and not metadata["text_lines"])
            or (bool(metadata.get("has_raster_scan")) and static_count <= 12)
            or bool(metadata.get("invisible_ocr_layer"))
        )
    else:
        metadata, clean_image = prepare_image_view_pil(source, crop_px, zoom, page=page, clamp_crop=clamp_crop)
        clean = encode_view(clean_image)
        notes_parts: list[str] = []
        if metadata.get("page_count", 1) > 1:
            notes_parts.append(f"Multi-page image page {metadata['page']} of {metadata['page_count']}.")
        cbox = metadata["crop_px"]
        cw, ch = cbox[2] - cbox[0], cbox[3] - cbox[1]
        reduction = max(cw, ch) / MAX_VIEW_PX
        if reduction > 1.05:
            step = MAX_VIEW_PX - 100
            columns, rows = (max(1, math.ceil((side - 100) / step)) for side in (cw, ch))
            notes_parts.append(
                f"This image is reduced {reduction:.1f} times, so small text and symbols are unreliable. "
                f"Read values from crops of at most {MAX_VIEW_PX} px per side; full coverage takes "
                f"{columns} x {rows} crops at {step} px steps."
            )
        notes = " ".join(notes_parts)
        scan = True
    size, box = metadata["source_size_px"], metadata["crop_px"]
    drawing = layouts is not None or max(size) >= LARGE_SHEET_PX
    if paged and drawing:
        with PDFIUM:
            shapes = shape_notes(page_shapes(pdf, metadata["page"], box))
        notes += f"\n{shapes}" if shapes else ""
    max_ocr_ratio = 1.35 if (crop_px is not None or not drawing) else 1.05
    detailed = (box[2] - box[0]) <= metadata["view_size_px"][0] * max_ocr_ratio
    if scan and not detailed:
        notes += (
            "\nNote: this view has no exact vector text (scanned, stroked/SHX lettering, or pre-OCR scan) and "
            "exceeds full-detail OCR resolution, so automatic OCR/second-reading was skipped; crop <= 1800 px "
            "per side to transcribe small labels."
        )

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
        if isinstance(trace_gap_px, bool) or not isinstance(trace_gap_px, (int, float)) or not 0 <= trace_gap_px <= MAX_GAP:
            raise InputError(f"trace_gap_px must be from 0 to {MAX_GAP}")
        start = _point(trace_from, "trace_from", size)
        gap = max(float(trace_gap_px), TOUCH)
        if paged:
            with PDFIUM:
                segments, styles, lines = page_strokes(pdf, metadata["page"], texts)
            try:
                trace = trace_line(segments, styles, lines, start, gap)
            except InputError as exc:
                if "no stored line" not in str(exc):
                    raise
        scanned = trace is None
        if trace is None:
            trace = _scanned_trace(pdf if paged else source, metadata, paged, start, gap)
        notes += "\n" + trace_notes(trace, gap, PAGE_DPI, scanned)
    contents = clean
    if grid or marks or trace:
        image = clean_image.convert("RGB")
        if trace:
            image = draw_trace(image, box, trace["segments"])
        if grid:
            image = draw_grid(image, box)
        if marks:
            image = draw_marks(image, box, marks)
        contents = encode_view(image)
    return DrawingView(metadata, contents, clean, notes.strip(), scan and detailed, drawing)
