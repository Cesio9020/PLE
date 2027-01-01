"""Render bounded PDF page views with the exact text drawn inside them."""

from __future__ import annotations

import ctypes
from hashlib import sha256
import io
import math
import re
from typing import Any

import numpy as np
from PIL import Image
from pypdf import PdfReader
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

    Transforms all four character-box corners so horizontal, vertical and angled
    text all receive true pixel bounding boxes, uses declared font size as a
    height floor so leading minus/decimal glyphs do not split off numbers,
    splits stacked rows by directional continuity, and marks raised numeric
    superscripts with '^' so exponents/footnotes do not fuse into digits.
    """
    text_page = page.get_textpage()
    transform = page_transform(page, size)
    lines: list[TextLine] = []
    line_fonts: list[float] = []
    # Each entry: (cx, cy, cx0, cy0, cx1, cy1, char, font_px)
    current: list[tuple[float, float, float, float, float, float, str, float]] = []
    height = 0.0

    def finish() -> None:
        content = " ".join("".join(item[6] for item in current).split())
        if content:
            non_space = [item for item in current if not item[6].isspace()]
            if non_space:
                x0 = round(min(item[2] for item in non_space))
                y0 = round(min(item[3] for item in non_space))
                x1 = max(x0 + 1, round(max(item[4] for item in non_space)))
                y1 = max(y0 + 1, round(max(item[5] for item in non_space)))
                dom_font = max(item[7] for item in non_space)
                # Re-attach a small raised numeric superscript split onto its own line by PDFium's synthetic \r\n.
                if (
                    lines
                    and re.fullmatch(r"[+-]?\d+", content)
                    and 0.0 < dom_font <= 0.78 * line_fonts[-1]
                ):
                    px0, py0, ptxt, px1, py1 = lines[-1]
                    prev_h = max(1, py1 - py0)
                    if (
                        ptxt
                        and (ptxt[-1].isalnum() or ptxt[-1] in ")]")
                        and -2 <= (x0 - px1) <= max(6, round(0.6 * prev_h))
                        and (py1 - y1) >= 0.22 * prev_h
                        and y0 >= py0 - round(0.5 * prev_h)
                    ):
                        lines[-1] = (px0, min(py0, y0), f"{ptxt}^{content}", max(px1, x1), max(py1, y1))
                        current.clear()
                        return
                lines.append((x0, y0, content, x1, y1))
                line_fonts.append(dom_font)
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
                corners = [
                    transform @ (px, py, 1.0)
                    for px in (left, right) for py in (bottom, top)
                ]
                cx0 = min(pt[0] for pt in corners)
                cy0 = min(pt[1] for pt in corners)
                cx1 = max(pt[0] for pt in corners)
                cy1 = max(pt[1] for pt in corners)
                font_px = max(0.0, float(pdfium_c.FPDFText_GetFontSize(text_page, index)) * PAGE_DPI / 72.0)
                if not character.isspace():
                    non_space = [item for item in current if not item[6].isspace()]
                    previous = non_space[-1] if non_space else None
                    if previous is not None:
                        dx, dy = x - previous[0], y - previous[1]
                        dist = float(np.hypot(dx, dy))
                        split = dist > 3.0 * height
                        if not split and len(non_space) >= 2:
                            first = non_space[0]
                            rx, ry = previous[0] - first[0], previous[1] - first[1]
                            rnorm = float(np.hypot(rx, ry))
                            if rnorm > 1e-3:
                                ux, uy = rx / rnorm, ry / rnorm
                                along = dx * ux + dy * uy
                                perp = abs(-dx * uy + dy * ux)
                                if perp > 1.1 * height or along < -0.5 * height:
                                    split = True
                        if split:
                            finish()
                            non_space = []
                            previous = None
                    size_px = max(cx1 - cx0, cy1 - cy0, max(right - left, top - bottom) * PAGE_DPI / 72.0, font_px)
                    # Insert '^' before a clearly raised, smaller numeric superscript (e.g. 10^4, ft^2)
                    prev_ink_h = max(1.0, previous[5] - previous[3]) if previous is not None else 1.0
                    if (
                        previous is not None
                        and character in "0123456789+-"
                        and previous[6] != "^"
                        and (previous[6].isalnum() or previous[6] in ")]")
                        and previous[7] > 0.0
                        and 0.0 < font_px <= 0.78 * previous[7]
                        and (previous[5] - cy1) >= 0.22 * prev_ink_h
                        and x >= previous[0]
                    ):
                        current.append((x, y, cx0, cy0, cx1, cy1, "^", font_px))
                    height = max(height, size_px) if previous is not None else size_px
                current.append((x, y, cx0, cy0, cx1, cy1, character, font_px))
        finish()
    finally:
        text_page.close()
    return lines


def _touches(line: TextLine, box: list[int]) -> bool:
    return line[0] < box[2] and line[3] >= box[0] and line[1] < box[3] and line[4] >= box[1]


def _annot_lines(
    source: bytes, page_number: int, page: pdfium.PdfPage, size: tuple[int, int],
) -> list[TextLine]:
    """Extract PDF /Annots markup notes and /AcroForm widget values in 200-dpi page pixel coordinates."""
    # Use PDFium's parsed annotation count instead of raw byte search so PDF 1.5+ /ObjStm streams work.
    if pdfium_c.FPDFPage_GetAnnotCount(page) <= 0 and b"/AcroForm" not in source and b"/ObjStm" not in source:
        return []
    found: list[TextLine] = []
    try:
        reader = PdfReader(io.BytesIO(source))
        if reader.is_encrypted or not 1 <= page_number <= len(reader.pages):
            return []
        pdf_page = reader.pages[page_number - 1]
        raw_annots = pdf_page.get("/Annots") or []
        annot_list = raw_annots.get_object() if hasattr(raw_annots, "get_object") else raw_annots
        transform = page_transform(page, size)
        for raw in annot_list or []:
            try:
                obj = raw.get_object() if hasattr(raw, "get_object") else raw
                if not isinstance(obj, dict):
                    continue
                subtype = str(obj.get("/Subtype", "") or "").lstrip("/")
                if subtype in {"Popup", "Link"}:
                    continue
                rect = obj.get("/Rect")
                if isinstance(rect, (list, tuple)) and len(rect) == 4:
                    rx0, ry0, rx1, ry1 = (float(v) for v in rect)
                    pts = [transform @ (px, py, 1.0) for px in (rx0, rx1) for py in (ry0, ry1)]
                    left = max(0, round(min(p[0] for p in pts)))
                    right = min(size[0], max(left + 1, round(max(p[0] for p in pts))))
                    top = max(0, round(min(p[1] for p in pts)))
                    bottom = min(size[1], max(top + 1, round(max(p[1] for p in pts))))
                else:
                    left, top, right, bottom = 0, 0, min(20, size[0]), min(12, size[1])

                if subtype == "Widget":
                    field_name = str(obj.get("/T", "") or "").strip()
                    val = obj.get("/V")
                    parent = obj.get("/Parent")
                    parent_obj = parent.get_object() if hasattr(parent, "get_object") else parent
                    if isinstance(parent_obj, dict):
                        if not field_name:
                            field_name = str(parent_obj.get("/T", "") or "").strip()
                        if val is None:
                            val = parent_obj.get("/V")
                    val_str = " ".join(str(val or "").split()).lstrip("/")
                    if val_str and val_str.lower() != "off":
                        label = f"[form field {field_name}] {val_str}" if field_name else f"[form field] {val_str}"
                        found.append((left, top, label, right, bottom))
                    continue

                author = " ".join(str(obj.get("/T", "") or "").split())
                subj = " ".join(str(obj.get("/Subj", "") or "").split())
                stamp = " ".join(str(obj.get("/M", "") or "").split())
                contents = " ".join(str(obj.get("/Contents", "") or "").split())
                if not contents and obj.get("/RC"):
                    contents = " ".join(re.sub(r"<[^>]+>", " ", str(obj.get("/RC") or "")).split())
                if not (contents or subj):
                    continue
                body = f"{subj}: {contents}" if (subj and contents and subj != contents) else (contents or subj)
                meta_parts = [p for p in (subtype, f"by {author}" if author else "", stamp) if p]
                tag = f" ({', '.join(meta_parts)})" if meta_parts else ""
                # Preserve full annotation /Rect so cropping any part of a revision cloud or callout still matches.
                found.append((left, top, f"[markup{tag}] {body}", right, bottom))
            except Exception:  # pylint: disable=broad-exception-caught
                continue
    except Exception:  # pylint: disable=broad-exception-caught
        return []
    return found


def _obj_matrix(handle: Any) -> np.ndarray:
    value = pdfium_c.FS_MATRIX()
    pdfium_c.FPDFPageObj_GetMatrix(handle, value)
    return np.array([[value.a, value.c, value.e], [value.b, value.d, value.f], [0.0, 0.0, 1.0]])


def _inspect_page_objects(page: pdfium.PdfPage, size: tuple[int, int], box: list[int]) -> tuple[bool, bool]:
    """Return (has_large_raster, has_invisible_ocr_layer), descending recursively into Form XObjects."""
    crop_area = max(1.0, float((box[2] - box[0]) * (box[3] - box[1])))
    transform = page_transform(page, size)
    left, bottom, right, top = ctypes.c_float(), ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
    has_raster = False
    total_text_objs = 0
    invisible_text_objs = 0

    stack: list[tuple[Any, np.ndarray, int]] = [
        (pdfium_c.FPDFPage_GetObject(page, i), np.eye(3), 0)
        for i in range(pdfium_c.FPDFPage_CountObjects(page))
    ]
    while stack:
        obj, parent, depth = stack.pop()
        kind = pdfium_c.FPDFPageObj_GetType(obj)
        if kind == pdfium_c.FPDF_PAGEOBJ_FORM and depth < 15:
            form_mat = parent @ _obj_matrix(obj)
            stack.extend(
                (pdfium_c.FPDFFormObj_GetObject(obj, i), form_mat, depth + 1)
                for i in range(pdfium_c.FPDFFormObj_CountObjects(obj))
            )
            continue
        if kind not in (pdfium_c.FPDF_PAGEOBJ_IMAGE, pdfium_c.FPDF_PAGEOBJ_TEXT):
            continue
        if not pdfium_c.FPDFPageObj_GetBounds(obj, left, bottom, right, top):
            continue
        to_px = transform @ parent
        corners = [
            to_px @ (x, y, 1.0)
            for x in (left.value, right.value) for y in (bottom.value, top.value)
        ]
        ox0 = min(p[0] for p in corners)
        oy0 = min(p[1] for p in corners)
        ox1 = max(p[0] for p in corners)
        oy1 = max(p[1] for p in corners)
        ix0, iy0 = max(float(box[0]), ox0), max(float(box[1]), oy0)
        ix1, iy1 = min(float(box[2]), ox1), min(float(box[3]), oy1)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        if kind == pdfium_c.FPDF_PAGEOBJ_IMAGE:
            if (ix1 - ix0) * (iy1 - iy0) >= 0.6 * crop_area:
                has_raster = True
        else:
            total_text_objs += 1
            if pdfium_c.FPDFTextObj_GetTextRenderMode(obj) == pdfium_c.FPDF_TEXTRENDERMODE_INVISIBLE:
                invisible_text_objs += 1

    invisible_ocr = has_raster and total_text_objs > 0 and invisible_text_objs >= 0.5 * total_text_objs
    return has_raster, invisible_ocr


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
    return page.render(
        scale=factor / points,
        crop=(
            box[0] * points, max(0, height - box[3] * points), max(0, width - box[2] * points), box[1] * points,
        ),
        draw_annots=True,
    ).to_pil().convert("RGB")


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


def prepare_page_view_pil(
    source: bytes, page_number: object = None, crop_px: object = None, zoom: int = 1,
    text_lines: list[TextLine] | None = None, clamp_crop: bool = False,
) -> tuple[dict[str, Any], Image.Image]:
    """Render one page or crop as a PIL RGB image; zoom redraws vector detail instead of enlarging pixels."""
    view_zoom(zoom, crop_px)
    try:
        document = pdfium.PdfDocument(source)
    except pdfium.PdfiumError as exc:
        raise InputError(f"could not open PDF: {exc}") from exc
    clamped_from: list[int] | None = None
    zoom_clamped_from: int | None = None
    try:
        count = len(document)
        page, page_number, size = _open_page(document, page_number)
        req_crop = crop_px
        if (
            clamp_crop
            and isinstance(crop_px, list)
            and len(crop_px) == 4
            and all(isinstance(v, int) and not isinstance(v, bool) for v in crop_px)
            and 0 <= crop_px[0] < size[0]
            and 0 <= crop_px[1] < size[1]
            and crop_px[0] < crop_px[2] <= size[0] + MAX_VIEW_PX
            and crop_px[1] < crop_px[3] <= size[1] + MAX_VIEW_PX
            and (crop_px[2] > size[0] or crop_px[3] > size[1])
        ):
            clamped_from = list(crop_px)
            req_crop = [crop_px[0], crop_px[1], min(crop_px[2], size[0]), min(crop_px[3], size[1])]
        box = image_box(req_crop if req_crop is not None else [0, 0, *size], list(size), "crop_px")
        longest = max(box[2] - box[0], box[3] - box[1])
        if zoom > 1 and longest * zoom > MAX_VIEW_PX:
            if clamp_crop:
                zoom_clamped_from = zoom
                zoom = max(1, min(zoom, MAX_VIEW_PX // longest))
            else:
                raise InputError("zoomed crop must not exceed 1800 pixels per side; choose a smaller crop or zoom")
        factor = zoom if zoom > 1 else min(1, MAX_VIEW_PX / longest)
        image = _render(page, box, factor)
        raw_static = _text_lines(page, size) if text_lines is None else text_lines
        static_in_box = [line for line in raw_static if _touches(line, box)]
        extra_annots = (
            [line for line in _annot_lines(source, page_number, page, size) if _touches(line, box)]
            if text_lines is None else []
        )
        lines = static_in_box + extra_annots
        has_raster, invisible_ocr = (
            _inspect_page_objects(page, size, box) if text_lines is None else (False, False)
        )
    except pdfium.PdfiumError as exc:
        raise InputError(f"could not render PDF page: {exc}") from exc
    finally:
        document.close()
    image.thumbnail((MAX_VIEW_PX, MAX_VIEW_PX))
    meta: dict[str, Any] = {
        "sha256": sha256(source).hexdigest(), "source_size_px": list(size), "page": page_number,
        "page_count": count, "crop_px": box, "view_size_px": list(image.size), "zoom": zoom,
        "text_lines": lines, "static_text_count": len(static_in_box),
        "has_raster_scan": has_raster, "invisible_ocr_layer": invisible_ocr,
    }
    if clamped_from is not None:
        meta["crop_clamped_from"] = clamped_from
    if zoom_clamped_from is not None:
        meta["zoom_clamped_from"] = zoom_clamped_from
    return meta, image


def prepare_page_view(
    source: bytes, page_number: object = None, crop_px: object = None, zoom: int = 1,
    text_lines: list[TextLine] | None = None, clamp_crop: bool = False,
) -> tuple[dict[str, Any], bytes]:
    """Render one page or crop; zoom redraws vector detail instead of enlarging pixels.

    Text lines that touch the crop are returned whole, because a value cut at its
    edge would look like a different value. `text_lines` replaces the page's own.
    """
    meta, image = prepare_page_view_pil(
        source, page_number=page_number, crop_px=crop_px, zoom=zoom,
        text_lines=text_lines, clamp_crop=clamp_crop,
    )
    return meta, encode_view(image)


def _overview_landmarks(lines: list[TextLine]) -> str:
    """Return a compact coordinate index of large section/title headings on a reduced overview."""
    headings: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    markup_count = 0
    for left, top, text, _, bottom in sorted(lines, key=lambda item: (round(item[1] / 16), item[0])):
        if text.startswith(("[markup", "[form field")):
            markup_count += 1
            continue
        height = bottom - top
        letters = sum(ch.isalpha() for ch in text)
        if height < 26 or letters < 3 or len(text) > 70:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        headings.append((left, top, text))
        if len(headings) >= 20:
            break
    parts: list[str] = []
    if markup_count:
        parts.append(f"{markup_count} PDF markup/form annotation(s) present (crop to read notes)")
    if headings:
        listed = "; ".join(f"[{lx},{ty}] {txt}" for lx, ty, txt in headings)
        parts.append(f"Large headings at [left,top] px: {listed}")
    return (" " + ". ".join(parts) + ".") if parts else ""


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
        return notes + f"The area holds {len(lines)} stored text lines; crop to see them." + _overview_landmarks(lines)
    shown, used = [], 0
    for left, top, text, *_ in sorted(lines, key=lambda line: (round(line[1] / 8), line[0])):
        entry = f"[{left},{top}] {text}"
        if used + len(entry) > MAX_TEXT_CHARS:
            shown.append(f"({len(lines) - len(shown)} more lines; use a smaller crop)")
            break
        shown.append(entry)
        used += len(entry) + 1
    if metadata.get("invisible_ocr_layer"):
        return (
            notes + "WARNING: stored text below is an invisible pre-OCR layer over a scanned image (NOT exact CAD "
            "vector text) and may misread digits, signs or decimal points. Verify every value against the image and "
            "independent OCR/second reading.\n" + "\n".join(shown)
        )
    return (
        notes + "Text lines that touch this area, with their [left,top] page pixels, is exact but may omit symbols, "
        "handwriting or scanned parts and may be hidden or superseded on the sheet. Use the image for what each "
        "value belongs to; if text and image disagree, resolve it before using the value.\n" + "\n".join(shown)
    )
