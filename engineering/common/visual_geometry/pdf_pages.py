"""Render bounded PDF page views with the exact text drawn inside them."""

from __future__ import annotations

import ctypes
from hashlib import sha256
import math
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from engineering.common.validation import InputError
from engineering.common.visual_geometry.drawing_images import MAX_VIEW_PX, encode_view, image_box, view_zoom

# Crop coordinates refer to the page at this resolution, whatever the zoom.
PAGE_DPI = 200
MAX_TEXT_CHARS = 6000


def is_pdf(source: bytes) -> bool:
    return b"%PDF-" in source[:1024]


def _text_lines(page: pdfium.PdfPage, size: tuple[int, int], box: list[int]) -> list[tuple[int, int, str]]:
    """Return (left, top, text) of every line with a character centred in a page-pixel box.

    Lines are kept whole, because a value cut at the crop edge would look like a different value.
    """
    text_page = page.get_textpage()
    x_px, y_px = ctypes.c_int(), ctypes.c_int()
    lines: list[tuple[int, int, str]] = []
    current: list[tuple[int, int, str]] = []

    def finish() -> None:
        visible = [item for item in current if not item[2].isspace()]
        if any(box[0] <= x < box[2] and box[1] <= y < box[3] for x, y, _ in visible):
            content = " ".join("".join(character for _, _, character in current).split())
            lines.append((min(x for x, _, _ in visible), min(y for _, y, _ in visible), content))
        current.clear()

    try:
        for index in range(text_page.count_chars()):
            code = pdfium_c.FPDFText_GetUnicode(text_page, index)
            character = chr(code) if 0 < code <= 0x10FFFF else ""
            if character in ("\r", "\n"):
                finish()
            elif character:
                left, bottom, right, top = text_page.get_charbox(index)
                # PDFium applies the page's rotation and crop box here.
                pdfium_c.FPDF_PageToDevice(
                    page, 0, 0, size[0], size[1], 0, (left + right) / 2, (bottom + top) / 2, x_px, y_px,
                )
                current.append((x_px.value, y_px.value, character))
        finish()
    finally:
        text_page.close()
    return lines


def prepare_page_view(
    source: bytes, page_number: object = None, crop_px: object = None, zoom: int = 1,
) -> tuple[dict[str, Any], bytes]:
    """Render one page or crop; zoom redraws vector detail instead of enlarging pixels."""
    view_zoom(zoom, crop_px)
    try:
        document = pdfium.PdfDocument(source)
    except pdfium.PdfiumError as exc:
        raise InputError(f"could not open PDF: {exc}") from exc
    try:
        count = len(document)
        if page_number is None and count == 1:
            page_number = 1
        if isinstance(page_number, bool) or not isinstance(page_number, int) or not 1 <= page_number <= count:
            raise InputError(f"page must be an integer from 1 to {count}")
        document.init_forms()
        page = document[page_number - 1]
        width_pt, height_pt = page.get_size()
        size = (max(1, round(width_pt * PAGE_DPI / 72)), max(1, round(height_pt * PAGE_DPI / 72)))
        box = image_box(crop_px if crop_px is not None else [0, 0, *size], list(size), "crop_px")
        longest = max(box[2] - box[0], box[3] - box[1])
        if zoom > 1 and longest * zoom > MAX_VIEW_PX:
            raise InputError("zoomed crop must not exceed 1800 pixels per side; choose a smaller crop or zoom")
        factor = zoom if zoom > 1 else min(1, MAX_VIEW_PX / longest)
        points = 72 / PAGE_DPI
        image = page.render(scale=factor / points, crop=(
            box[0] * points, max(0, height_pt - box[3] * points),
            max(0, width_pt - box[2] * points), box[1] * points,
        )).to_pil().convert("RGB")
        lines = _text_lines(page, size, box)
    except pdfium.PdfiumError as exc:
        raise InputError(f"could not render PDF page: {exc}") from exc
    finally:
        document.close()
    image.thumbnail((MAX_VIEW_PX, MAX_VIEW_PX))
    return {
        "sha256": sha256(source).hexdigest(), "source_size_px": list(size), "page": page_number,
        "page_count": count, "crop_px": box, "view_size_px": list(image.size), "zoom": zoom, "text_lines": lines,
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
    for left, top, text in sorted(lines, key=lambda line: (line[1], line[0])):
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
