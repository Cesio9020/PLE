"""Follow the stored line work of a PDF page from one point."""

from __future__ import annotations

import ctypes
from typing import Any, Iterator

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
import shapely

from engineering.common.validation import InputError

MAX_SEGMENTS = 300_000
START_RADIUS = 25
TOUCH = 3.0
LABEL_RADIUS = 80
TextLine = tuple[int, int, str, int, int]


def page_transform(page: pdfium.PdfPage, size: tuple[int, int]) -> np.ndarray:
    """Return the 2x3 matrix from page units to page pixels, including rotation and crop box."""
    fine = 64
    points = []
    x_px, y_px = ctypes.c_int(), ctypes.c_int()
    for x, y in ((0, 0), (1000, 0), (0, 1000)):
        pdfium_c.FPDF_PageToDevice(page, 0, 0, size[0] * fine, size[1] * fine, 0, x, y, x_px, y_px)
        points.append((x_px.value / fine, y_px.value / fine))
    origin, along, up = np.array(points)
    return np.column_stack([(along - origin) / 1000, (up - origin) / 1000, origin])


def _matrix(handle: Any) -> np.ndarray:
    value = pdfium_c.FS_MATRIX()
    pdfium_c.FPDFPageObj_GetMatrix(handle, value)
    return np.array([[value.a, value.c, value.e], [value.b, value.d, value.f], [0, 0, 1]])


def _paths(page: pdfium.PdfPage) -> Iterator[tuple[Any, np.ndarray]]:
    stack = [(pdfium_c.FPDFPage_GetObject(page, i), np.eye(3), 0)
             for i in range(pdfium_c.FPDFPage_CountObjects(page))]
    while stack:
        handle, parent, depth = stack.pop()
        kind = pdfium_c.FPDFPageObj_GetType(handle)
        if kind == pdfium_c.FPDF_PAGEOBJ_PATH:
            yield handle, parent @ _matrix(handle)
        elif kind == pdfium_c.FPDF_PAGEOBJ_FORM and depth < 15:
            matrix = parent @ _matrix(handle)
            stack.extend((pdfium_c.FPDFFormObj_GetObject(handle, i), matrix, depth + 1)
                         for i in range(pdfium_c.FPDFFormObj_CountObjects(handle)))


def stroked_segments(page: pdfium.PdfPage, size: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Return segments [x0, y0, x1, y1] in page pixels and their [r, g, b, width] styles."""
    to_pixels = page_transform(page, size)
    segments: list[tuple[float, float, float, float]] = []
    styles: list[tuple[float, float, float, float]] = []
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    x, y, width = ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
    colour = [ctypes.c_uint() for _ in range(4)]
    for handle, matrix in _paths(page):
        pdfium_c.FPDFPath_GetDrawMode(handle, fill, stroke)
        if not stroke.value:
            continue
        pdfium_c.FPDFPageObj_GetStrokeColor(handle, *colour)
        if not colour[3].value:
            continue
        pdfium_c.FPDFPageObj_GetStrokeWidth(handle, width)
        affine = to_pixels @ matrix
        scale = abs(np.linalg.det(affine[:, :2])) ** 0.5
        style = (*(float(part.value) for part in colour[:3]), round(width.value * scale, 2))
        start = current = np.zeros(2)
        curve: list[np.ndarray] = []

        def add(first: np.ndarray, second: np.ndarray) -> None:
            if np.hypot(*(second - first)) > 0.05:
                segments.append((*first, *second))
                styles.append(style)

        for index in range(pdfium_c.FPDFPath_CountSegments(handle)):
            part = pdfium_c.FPDFPath_GetPathSegment(handle, index)
            pdfium_c.FPDFPathSegment_GetPoint(part, x, y)
            point = affine @ (x.value, y.value, 1)
            kind = pdfium_c.FPDFPathSegment_GetType(part)
            if kind == pdfium_c.FPDF_SEGMENT_MOVETO:
                start = current = point
            elif kind == pdfium_c.FPDF_SEGMENT_LINETO:
                add(current, point)
                current = point
            else:
                curve.append(point)
                if len(curve) == 3:
                    a, b, c, d = current, *curve
                    for t in np.linspace(0.125, 1, 8):
                        point = (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t ** 2 * c + t ** 3 * d
                        add(current, point)
                        current = point
                    curve.clear()
            if pdfium_c.FPDFPathSegment_GetClose(part):
                add(current, start)
                current = start
            if len(segments) > MAX_SEGMENTS:
                raise InputError("page has too many line segments to trace; follow the line in close crops")
    return np.array(segments).reshape(-1, 4), np.array(styles).reshape(-1, 4)


def trace_line(
    segments: np.ndarray, styles: np.ndarray, texts: list[TextLine], start: tuple[float, float], gap: float,
) -> dict[str, Any]:
    """Collect the line touching `start` with everything of the same style joined to it.

    Lines join where an end touches another line. Lines that only cross are kept
    apart. `gap` also joins ends that are at most that many pixels apart.
    """
    if not len(segments):
        raise InputError("no stored lines on this page; it may be a scan, so follow the line in close crops")
    lines = shapely.linestrings(segments.reshape(-1, 2, 2))
    distances = shapely.distance(lines, shapely.Point(start))
    nearest = int(np.argmin(distances))
    if distances[nearest] > START_RADIUS:
        raise InputError(
            f"no stored line within {START_RADIUS} pixels of trace_from; the nearest is {distances[nearest]:.0f} away"
        )
    style = styles[nearest]
    same = np.nonzero(
        (np.abs(styles[:, :3] - style[:3]).max(axis=1) <= 8) & (np.abs(styles[:, 3] - style[3]) <= 0.1 + 0.1 * style[3])
    )[0]
    chosen, geometry = segments[same], lines[same]
    ends = shapely.points(np.concatenate([chosen[:, :2], chosen[:, 2:]]))
    count = len(same)
    point, line = shapely.STRtree(geometry).query(ends, predicate="dwithin", distance=TOUCH)
    first, second = [point % count], [line]
    if gap > TOUCH:
        a, b = shapely.STRtree(ends).query(ends, predicate="dwithin", distance=gap)
        first.append(a % count)
        second.append(b % count)
    a, b = np.concatenate(first), np.concatenate(second)
    _, groups = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(count, count)), directed=False)
    member = groups == groups[int(np.nonzero(same == nearest)[0][0])]
    run = chosen[member]
    run_ends = np.concatenate([run[:, :2], run[:, 2:]])
    touching, _ = shapely.STRtree(geometry[member]).query(
        shapely.points(run_ends), predicate="dwithin", distance=TOUCH,
    )
    free = run_ends[np.bincount(touching, minlength=len(run_ends)) <= 1]

    whole = shapely.union_all(geometry[member])
    others = np.ones(len(segments), dtype=bool)
    others[same[member]] = False
    others &= np.hypot(segments[:, 2] - segments[:, 0], segments[:, 3] - segments[:, 1]) >= 40
    other_tree = shapely.STRtree(lines[others]) if others.any() else None
    labels = []
    for left, top, text, right, bottom in texts:
        box = shapely.box(left, top, max(right, left + 1), max(bottom, top + 1))
        distance = shapely.distance(whole, box)
        if distance > LABEL_RADIUS:
            continue
        closer = other_tree is not None and len(
            other_tree.query(box, predicate="dwithin", distance=max(0, distance - 1))
        ) > 0
        labels.append((round(float(distance)), closer, text, left, top))
    return {
        "segments": [tuple(map(float, item)) for item in run],
        "length_px": float(np.hypot(run[:, 2] - run[:, 0], run[:, 3] - run[:, 1]).sum()),
        "bounds": [round(float(v)) for v in whole.bounds],
        "free_ends": sorted({(round(float(x)), round(float(y))) for x, y in free}),
        "labels": sorted(labels),
        "style": {"rgb": [int(v) for v in style[:3]], "width_px": float(style[3])},
    }


def trace_notes(trace: dict[str, Any], gap: float, dpi: int) -> str:
    ends, labels = trace["free_ends"], trace["labels"]
    listed = "; ".join(f"[{x},{y}]" for x, y in ends[:30]) + (" ..." if len(ends) > 30 else "")
    nearby = "\n".join(
        f"- {distance} px away at [{left},{top}]{' (another line is closer)' if closer else ''}: {text}"
        for distance, closer, text, left, top in labels[:25]
    )
    return (
        f"Traced line (highlighted in pink): {len(trace['segments'])} joined segments of colour {trace['style']['rgb']}, "
        f"width {trace['style']['width_px']} px, within {trace['bounds']}; total drawn length "
        f"{trace['length_px']:.0f} px = {trace['length_px'] / dpi:.2f} in on the sheet, all branches included "
        f"(apply the sheet's stated scale; not valid for schematic or not-to-scale drawings). "
        f"Open ends: {listed or 'none'}.\n"
        f"Stored text within {LABEL_RADIUS} px of it:\n{nearby or '- none'}\n"
        "The trace joins lines of one style whose ends touch"
        + (f" or are at most {gap:g} px apart" if gap > TOUCH else "")
        + "; lines that only cross stay separate. It stops where the line breaks at a symbol, label, fitting or match "
        "line, and it can include borders or tables of the same style. Check in close crops that the highlight is the "
        "intended line; for a break, use trace_gap_px or trace again from beyond it. A nearby label may belong to "
        "another line or be joined by a leader."
    )
