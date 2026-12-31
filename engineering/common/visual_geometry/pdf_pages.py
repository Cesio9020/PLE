"""Render bounded PDF page views with the exact text drawn inside them."""

from __future__ import annotations

import ctypes
from hashlib import sha256
import math
from typing import Any

import numpy as np
from PIL import Image
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from engineering.common.validation import InputError
from engineering.common.visual_geometry.drawing_images import MAX_VIEW_PX, encode_view, image_box, view_zoom
from engineering.common.visual_geometry.page_lines import (
    TextLine, page_transform, repeated_shapes, stroked_segments,
)

# Crop coordinates refer to the page at this resolution, whatever the zoom.
PAGE_DPI = 200
MAX_TEXT_CHARS = 6000


def is_pdf(source: bytes) -> bool:
    return b"%PDF-" in source[:1024]


def _text_lines(page: pdfium.PdfPage, size: tuple[int, int]) -> list[TextLine]:
    """Return (left, top, text, right, bottom) of every stored line, in page pixels.

    A line is split at wide gaps, so that separate labels in one row keep their own positions.
    """
    text_page = page.get_textpage()
    transform = page_transform(page, size)
    lines: list[TextLine] = []
    current: list[tuple[float, float, str]] = []
    height = 0.0

    def finish() -> None:
        content = " ".join("".join(character for _, _, character in current).split())
        if content:
            xs = [x for x, _, character in current if not character.isspace()]
            ys = [y for _, y, character in current if not character.isspace()]
            lines.append((round(min(xs)), round(min(ys)), content, round(max(xs)), round(max(ys))))
        current.clear()

    try:
        for index in range(text_page.count_chars()):
            code = pdfium_c.FPDFText_GetUnicode(text_page, index)
            character = chr(code) if 0 < code <= 0x10FFFF else ""
            if character in ("\r", "\n"):
                finish()
            elif character:
                left, bottom, right, top = text_page.get_charbox(index)
                x, y = transform @ ((left + right) / 2, (bottom + top) / 2, 1)
                if not character.isspace():
                    previous = next((item for item in reversed(current) if not item[2].isspace()), None)
                    if previous and np.hypot(x - previous[0], y - previous[1]) > 3 * height:
                        finish()
                        previous = None
                    size_px = max(right - left, top - bottom) * PAGE_DPI / 72
                    height = max(height, size_px) if previous else size_px
                current.append((x, y, character))
        finish()
    finally:
        text_page.close()
    return lines


def _touches(line: TextLine, box: list[int]) -> bool:
    return line[0] < box[2] and line[3] >= box[0] and line[1] < box[3] and line[4] >= box[1]


def _has_large_raster(page: pdfium.PdfPage, size: tuple[int, int], box: list[int]) -> bool:
    """Return True if a stored PDF image covers at least 60% of the requested crop box."""
    crop_area = max(1.0, float((box[2] - box[0]) * (box[3] - box[1])))
    transform = page_transform(page, size)
    left, bottom, right, top = ctypes.c_float(), ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
    for i in range(pdfium_c.FPDFPage_CountObjects(page)):
        obj = pdfium_c.FPDFPage_GetObject(page, i)
        if pdfium_c.FPDFPageObj_GetType(obj) != pdfium_c.FPDF_PAGEOBJ_IMAGE:
            continue
        if not pdfium_c.FPDFPageObj_GetBounds(obj, left, bottom, right, top):
            continue
        corners = [
            transform @ (x, y, 1.0)
            for x in (left.value, right.value) for y in (bottom.value, top.value)
        ]
        ix0 = max(box[0], min(p[0] for p in corners))
        iy0 = max(box[1], min(p[1] for p in corners))
        ix1 = min(box[2], max(p[0] for p in corners))
        iy1 = min(box[3], max(p[1] for p in corners))
        if ix1 > ix0 and iy1 > iy0 and (ix1 - ix0) * (iy1 - iy0) >= 0.6 * crop_area:
            return True
    return False


def _open_page(document: pdfium.PdfDocument, page_number: object) -> tuple[pdfium.PdfPage, int, tuple[int, int]]:
    count = len(document)
    if page_number is None and count == 1:
        page_number = 1
    if isinstance(page_number, bool) or not isinstance(page_number, int) or not 1 <= page_number <= count:
        raise InputError(f"page must be an integer from 1 to {count}")
    document.init_forms()
    page = document[page_number - 1]
    width, height = (max(1, round(side * PAGE_DPI / 72)) for side in page.get_size())
    return page, page_number, (width, height)


def _render(page: pdfium.PdfPage, box: list[int], factor: float) -> Image.Image:
    width, height = page.get_size()
    points = 72 / PAGE_DPI
    return page.render(scale=factor / points, crop=(
        box[0] * points, max(0, height - box[3] * points), max(0, width - box[2] * points), box[1] * points,
    )).to_pil().convert("RGB")


def page_gray(source: bytes, page_number: int, box: list[int]) -> np.ndarray:
    """Return part of a page at PAGE_DPI as gray levels."""
    with pdfium.PdfDocument(source) as document:
        page, _, _ = _open_page(document, page_number)
        image = _render(page, box, 1).convert("L")
        return np.asarray(image, dtype=np.float32)


def page_strokes(
    source: bytes, page_number: int, text_lines: list[TextLine] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[TextLine]]:
    """Return a page's stroked segments, their styles and its stored text lines."""
    with pdfium.PdfDocument(source) as document:
        page, _, size = _open_page(document, page_number)
        segments, styles = stroked_segments(page, size)
        return segments, styles, _text_lines(page, size) if text_lines is None else text_lines


def page_shapes(source: bytes, page_number: int, box: list[int]) -> list[tuple[int, list[int], list[list[int]]]]:
    """Return the identical small shapes stored in part of a page."""
    with pdfium.PdfDocument(source) as document:
        page, _, size = _open_page(document, page_number)
        return repeated_shapes(page, size, box)


def prepare_page_view(
    source: bytes, page_number: object = None, crop_px: object = None, zoom: int = 1,
    text_lines: list[TextLine] | None = None,
) -> tuple[dict[str, Any], bytes]:
    """Render one page or crop; zoom redraws vector detail instead of enlarging pixels.

    Text lines that touch the crop are returned whole, because a value cut at its
    edge would look like a different value. `text_lines` replaces the page's own.
    """
    view_zoom(zoom, crop_px)
    try:
        document = pdfium.PdfDocument(source)
    except pdfium.PdfiumError as exc:
        raise InputError(f"could not open PDF: {exc}") from exc
    try:
        count = len(document)
        page, page_number, size = _open_page(document, page_number)
        box = image_box(crop_px if crop_px is not None else [0, 0, *size], list(size), "crop_px")
        longest = max(box[2] - box[0], box[3] - box[1])
        if zoom > 1 and longest * zoom > MAX_VIEW_PX:
            raise InputError("zoomed crop must not exceed 1800 pixels per side; choose a smaller crop or zoom")
        factor = zoom if zoom > 1 else min(1, MAX_VIEW_PX / longest)
        image = _render(page, box, factor)
        lines = [
            line for line in (_text_lines(page, size) if text_lines is None else text_lines) if _touches(line, box)
        ]
        has_raster = _has_large_raster(page, size, box) if text_lines is None else False
    except pdfium.PdfiumError as exc:
        raise InputError(f"could not render PDF page: {exc}") from exc
    finally:
        document.close()
    image.thumbnail((MAX_VIEW_PX, MAX_VIEW_PX))
    return {
        "sha256": sha256(source).hexdigest(), "source_size_px": list(size), "page": page_number,
        "page_count": count, "crop_px": box, "view_size_px": list(image.size), "zoom": zoom,
        "text_lines": lines, "has_raster_scan": has_raster,
    }, encode_view(image)


def page_notes(metadata: dict[str, Any]) -> str:
    """Describe a page view's exact text, or how to cover a sheet that was reduced."""
    lines, box = metadata["text_lines"], metadata["crop_px"]
    width, height = box[2] - box[0], box[3] - box[1]
    reduction = max(width, height) / MAX_VIEW_PX
    notes = f"Page {metadata['page']} of {metadata['page_count']}; crop_px refers to the page at {PAGE_DPI} dpi. "
    if reduction > 1.05:
        step = MAX_VIEW_PX - 100
        columns, rows = (max(1, math.ceil((side - 100) / step)) for side in (width, height))
        notes += (
            f"This view is reduced {reduction:.1f} times, so small text and symbols are unreliable. "
            f"Read values from crops of at most {MAX_VIEW_PX} px per side; full coverage takes "
            f"{columns} x {rows} crops at {step} px steps. "
        )
    if not lines:
        return notes + "No text is stored in this area: it may be scanned or outlined, so read it from close crops."
    if reduction > 1.05:
        return notes + f"The area holds {len(lines)} stored text lines; crop to see them."
    shown, used = [], 0
    for left, top, text, *_ in sorted(lines, key=lambda line: (round(line[1] / 8), line[0])):
        entry = f"[{left},{top}] {text}"
        if used + len(entry) > MAX_TEXT_CHARS:
            shown.append(f"({len(lines) - len(shown)} more lines; use a smaller crop)")
            break
        shown.append(entry)
        used += len(entry) + 1
    return (
        notes + "Text lines that touch this area, with their [left,top] page pixels, is exact but may omit symbols, "
        "handwriting or scanned parts and may be hidden or superseded on the sheet. Use the image for what each "
        "value belongs to; if text and image disagree, resolve it before using the value.\n" + "\n".join(shown)
    )
