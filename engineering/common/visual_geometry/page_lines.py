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
STRAIGHT_BREAK = 60  # a break this long is jumped when the line carries straight on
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


def _filled_ribbon_segment(points: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Extract centerline endpoints and width when a stroke-less filled polygon is a narrow CAD line bar."""
    if not 4 <= len(points) <= 8:
        return None
    pts = np.asarray(points, dtype=float)
    if np.hypot(*(pts[0] - pts[-1])) <= 1e-3:
        pts = pts[:-1]
    if len(pts) < 4:
        return None
    mean = pts.mean(axis=0)
    centered = pts - mean
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    proj = centered @ vt.T
    span_major = float(proj[:, 0].max() - proj[:, 0].min())
    span_minor = float(proj[:, 1].max() - proj[:, 1].min())
    if span_major < 12.0 or not (0.4 <= span_minor <= 16.0) or span_major < 4.5 * span_minor:
        return None
    # Verify actual polygon fill area is close to a solid rectangle (rules out L-frames or triangles).
    poly = shapely.Polygon(pts)
    if not poly.is_valid:
        poly = poly.buffer(0)
    rect_area = span_major * span_minor
    if poly.is_empty or not (0.72 * rect_area <= float(poly.area) <= 1.15 * rect_area):
        return None
    p0 = mean + float(proj[:, 0].min()) * vt[0]
    p1 = mean + float(proj[:, 0].max()) * vt[0]
    return p0, p1, round(span_minor, 2)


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
        if not stroke.value and not fill.value:
            continue
        affine = to_pixels @ matrix
        if not stroke.value:
            # CAD plotters often export thick lines, walls or busways as narrow stroke-less filled bars.
            pdfium_c.FPDFPageObj_GetFillColor(handle, *colour)
            if not colour[3].value:
                continue
            f_rgb = tuple(float(part.value) for part in colour[:3])
            sub_pts: list[np.ndarray] = []
            for index in range(pdfium_c.FPDFPath_CountSegments(handle)):
                part = pdfium_c.FPDFPath_GetPathSegment(handle, index)
                kind = pdfium_c.FPDFPathSegment_GetType(part)
                if kind == pdfium_c.FPDF_SEGMENT_MOVETO and sub_pts:
                    rib = _filled_ribbon_segment(sub_pts)
                    if rib is not None:
                        segments.append((*rib[0], *rib[1]))
                        styles.append((*f_rgb, rib[2]))
                    sub_pts = []
                pdfium_c.FPDFPathSegment_GetPoint(part, x, y)
                sub_pts.append(affine @ (x.value, y.value, 1))
                if pdfium_c.FPDFPathSegment_GetClose(part) and sub_pts:
                    rib = _filled_ribbon_segment(sub_pts)
                    if rib is not None:
                        segments.append((*rib[0], *rib[1]))
                        styles.append((*f_rgb, rib[2]))
                    sub_pts = []
            if sub_pts:
                rib = _filled_ribbon_segment(sub_pts)
                if rib is not None:
                    segments.append((*rib[0], *rib[1]))
                    styles.append((*f_rgb, rib[2]))
            continue
        pdfium_c.FPDFPageObj_GetStrokeColor(handle, *colour)
        if not colour[3].value:
            continue
        pdfium_c.FPDFPageObj_GetStrokeWidth(handle, width)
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


def _straight_on(
    segments: np.ndarray, groups: np.ndarray, loose: np.ndarray, first: int,
) -> tuple[set[int], list[tuple[float, float, float, float]]]:
    """Extend a group of joined segments across short breaks where the line carries straight on."""
    count = len(segments)
    ends = np.concatenate([segments[:, :2], segments[:, 2:]])
    away = np.concatenate([segments[:, :2] - segments[:, 2:], segments[:, 2:] - segments[:, :2]])
    away = away / np.maximum(np.hypot(*away.T), 1e-9)[:, None]
    free = np.nonzero(loose)[0]
    if not len(free):
        return {first}, []
    tree = shapely.STRtree(shapely.points(ends[free]))
    wanted, waiting, breaks = {first}, [first], []
    while waiting:
        group = waiting.pop()
        for end in free[groups[free % count] == group]:
            best = None
            for other in free[tree.query(shapely.Point(ends[end]), predicate="dwithin", distance=STRAIGHT_BREAK)]:
                step = ends[other] - ends[end]
                ahead, aside = away[end] @ step, abs(away[end][0] * step[1] - away[end][1] * step[0])
                if (groups[other % count] not in wanted and ahead > 0 and aside <= 3
                        and away[end] @ away[other] < -0.985 and (best is None or ahead < best[0])):
                    best = (ahead, other)
            if best is not None:
                other = best[1]
                wanted.add(groups[other % count])
                waiting.append(groups[other % count])
                breaks.append((*ends[end], *ends[other]))
    return wanted, breaks


def repeated_shapes(page: pdfium.PdfPage, size: tuple[int, int], box: list[int]) -> list[tuple[int, list[int], list[list[int]]]]:
    """Return (count, [width, height], centres) of small stored shapes drawn at least three times in a box."""
    to_pixels = page_transform(page, size)
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    x, y = ctypes.c_float(), ctypes.c_float()
    shapes: dict[tuple[Any, ...], list[list[int]]] = {}

    def keep(points: list[np.ndarray]) -> None:
        if len(points) < 3:
            return
        outline = np.array(points)
        low, high = outline.min(axis=0), outline.max(axis=0)
        width, height = high - low
        middle = (low + high) / 2
        if (6 <= max(width, height) <= 250 and min(width, height) >= 3
                and box[0] <= middle[0] < box[2] and box[1] <= middle[1] < box[3]):
            form = tuple(np.floor(outline - outline[0] + 0.501).astype(int).ravel())
            key = (fill.value, stroke.value, round(float(width)), round(float(height)), form)
            shapes.setdefault(key, []).append([round(float(middle[0])), round(float(middle[1]))])

    for handle, matrix in _paths(page):
        pdfium_c.FPDFPath_GetDrawMode(handle, fill, stroke)
        affine = to_pixels @ matrix
        points: list[np.ndarray] = []
        for index in range(pdfium_c.FPDFPath_CountSegments(handle)):
            part = pdfium_c.FPDFPath_GetPathSegment(handle, index)
            if pdfium_c.FPDFPathSegment_GetType(part) == pdfium_c.FPDF_SEGMENT_MOVETO:
                keep(points)
                points = []
            pdfium_c.FPDFPathSegment_GetPoint(part, x, y)
            points.append(affine @ (x.value, y.value, 1))
        keep(points)
    result, seen = [], set()
    for (_, _, width, height, _), centres in sorted(shapes.items(), key=lambda item: -len(item[1])):
        places = sorted({tuple(centre) for centre in centres}, key=lambda centre: (centre[1], centre[0]))
        # A symbol's fill, outline and inner parts share their centres; report it once.
        if len(places) >= 3 and tuple(places) not in seen:
            seen.add(tuple(places))
            result.append((len(places), [width, height], [list(place) for place in places]))
    return result


def shape_notes(shapes: list[tuple[int, list[int], list[list[int]]]]) -> str:
    if not shapes:
        return ""
    listed = "\n".join(
        f"- {count} of {width} x {height} px, at " + "; ".join(f"[{x},{y}]" for x, y in places[:4])
        + (" ..." if count > 4 else "")
        for count, (width, height), places in shapes[:8]
    )
    return (
        "Identical small shapes stored in this view, counted from the file" + (" (most frequent)" if len(shapes) > 8 else "")
        + f":\n{listed}\nThey can be symbols, parts of symbols, arrowheads, table cells or legend samples. Look at an example "
        "to see what each is, use find_like_px to number them, and count separately any drawn another way."
    )


def trace_line(
    segments: np.ndarray, styles: np.ndarray, texts: list[TextLine], start: tuple[float, float], gap: float,
    scanned: bool = False,
) -> dict[str, Any]:
    """Collect the line touching `start` with everything of the same style joined to it.

    Lines join where an end touches another line. Lines that only cross are kept
    apart. A free end is also joined to a free end straight ahead of it across a
    short break, and `gap` joins any ends at most that many pixels apart. A
    `scanned` line is found by image analysis, so its ends and width are less exact.
    """
    touch, slack = (7.0, 1.5) if scanned else (TOUCH, 0.1)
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
        (np.abs(styles[:, :3] - style[:3]).max(axis=1) <= 8) & (np.abs(styles[:, 3] - style[3]) <= slack + 0.1 * style[3])
    )[0]
    chosen, geometry = segments[same], lines[same]
    ends = shapely.points(np.concatenate([chosen[:, :2], chosen[:, 2:]]))
    count = len(same)
    point, line = shapely.STRtree(geometry).query(ends, predicate="dwithin", distance=touch)
    loose = np.bincount(point, minlength=2 * count) <= 1
    first, second = [point % count], [line]
    if gap > touch:
        a, b = shapely.STRtree(ends).query(ends, predicate="dwithin", distance=gap)
        first.append(a % count)
        second.append(b % count)
    a, b = np.concatenate(first), np.concatenate(second)
    _, groups = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(count, count)), directed=False)
    wanted, breaks = _straight_on(chosen, groups, loose, groups[int(np.nonzero(same == nearest)[0][0])])
    member = np.isin(groups, list(wanted))
    run = np.concatenate([chosen[member], np.array(breaks).reshape(-1, 4)])
    run_ends = np.concatenate([run[:, :2], run[:, 2:]])
    touching, _ = shapely.STRtree(shapely.linestrings(run.reshape(-1, 2, 2))).query(
        shapely.points(run_ends), predicate="dwithin", distance=touch,
    )
    free = run_ends[np.bincount(touching, minlength=len(run_ends)) <= 1]

    whole = shapely.union_all(geometry[member])
    others = np.ones(len(segments), dtype=bool)
    others[same[member]] = False
    non_member_idx = np.nonzero(~np.isin(np.arange(len(segments)), same[member]))[0]
    seg_lengths = np.hypot(segments[:, 2] - segments[:, 0], segments[:, 3] - segments[:, 1])
    others &= seg_lengths >= 40
    other_tree = shapely.STRtree(lines[others]) if others.any() else None

    # Detect 1- or 2-segment leader pointers whose tip touches `whole` (<= 8 px)
    # and whose tail terminates beside a text label (<= 28 px).
    leader_tails: list[shapely.Point] = []
    cand_mask = np.zeros(len(segments), dtype=bool)
    cand_mask[non_member_idx] = (seg_lengths[non_member_idx] >= 12) & (seg_lengths[non_member_idx] <= 240)
    cand_segs = segments[cand_mask]
    if 0 < len(cand_segs) <= 15_000:
        p_starts = shapely.points(cand_segs[:, :2])
        p_ends = shapely.points(cand_segs[:, 2:])
        d_starts = shapely.distance(whole, p_starts)
        d_ends = shapely.distance(whole, p_ends)
        hop1_tails: list[np.ndarray] = []
        rest_segs: list[np.ndarray] = []
        for idx_c in range(len(cand_segs)):
            ds, de = float(d_starts[idx_c]), float(d_ends[idx_c])
            if ds <= 8.0 and de > 12.0:
                tail = cand_segs[idx_c, 2:]
                leader_tails.append(shapely.Point(tail))
                hop1_tails.append(tail)
            elif de <= 8.0 and ds > 12.0:
                tail = cand_segs[idx_c, :2]
                leader_tails.append(shapely.Point(tail))
                hop1_tails.append(tail)
            elif ds > 8.0 and de > 8.0 and seg_lengths[cand_mask][idx_c] <= 120:
                rest_segs.append(cand_segs[idx_c])
        # Second hop of a bent 2-segment CAD leader (e.g. angled pointer + short horizontal dogleg)
        if hop1_tails and rest_segs and len(rest_segs) <= 5000:
            rest_arr = np.asarray(rest_segs)
            tail_tree = shapely.STRtree([shapely.Point(t) for t in hop1_tails])
            for seg2 in rest_arr:
                if len(tail_tree.query(shapely.Point(seg2[:2]), predicate="dwithin", distance=4.0)) > 0:
                    leader_tails.append(shapely.Point(seg2[2:]))
                elif len(tail_tree.query(shapely.Point(seg2[2:]), predicate="dwithin", distance=4.0)) > 0:
                    leader_tails.append(shapely.Point(seg2[:2]))
    leader_tree = shapely.STRtree(leader_tails) if leader_tails else None

    labels = []
    for left, top, text, right, bottom in texts:
        box = shapely.box(left, top, max(right, left + 1), max(bottom, top + 1))
        distance = float(shapely.distance(whole, box))
        via_leader = (
            leader_tree is not None
            and distance <= 240.0
            and len(leader_tree.query(box, predicate="dwithin", distance=28.0)) > 0
        )
        if distance > LABEL_RADIUS and not via_leader:
            continue
        closer = (
            not via_leader
            and other_tree is not None
            and len(other_tree.query(box, predicate="dwithin", distance=max(0.0, distance - 1.0))) > 0
        )
        note_text = f"{text} (joined by leader)" if (via_leader and distance > 18.0) else text
        labels.append((round(distance), closer, note_text, left, top))
    return {
        "segments": [tuple(map(float, item)) for item in run],
        "length_px": float(np.hypot(run[:, 2] - run[:, 0], run[:, 3] - run[:, 1]).sum()),
        "bounds": [round(float(v)) for v in whole.bounds],
        "free_ends": sorted({(round(float(x)), round(float(y))) for x, y in free}),
        "labels": sorted(labels),
        "breaks": [((x0 + x1) / 2, (y0 + y1) / 2) for x0, y0, x1, y1 in breaks],
        "style": {"rgb": [int(v) for v in style[:3]], "width_px": float(style[3])},
    }


def trace_notes(trace: dict[str, Any], gap: float, dpi: int, scanned: bool = False) -> str:
    ends, labels, breaks = trace["free_ends"], trace["labels"], trace["breaks"]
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
        + (f"It carries straight on across {len(breaks)} short breaks, assumed to be the same line: "
           + "; ".join(f"[{x:.0f},{y:.0f}]" for x, y in breaks[:30]) + ". Check what is drawn in each break.\n" if breaks else "")
        + ("This line was found by image analysis, not read from the file: straight parts at 5 degree steps, while tight curves "
           "and faint or freehand lines can be missed, and ends are approximate. Read its labels from the image.\n"
           if scanned else "")
        + ("" if scanned else f"Stored text within {LABEL_RADIUS} px of it:\n{nearby or '- none'}\n")
        + "The trace joins lines of one style whose ends touch"
        + (f" or are at most {gap:g} px apart" if gap > TOUCH else "")
        + "; lines that only cross stay separate. It stops where a symbol, label, fitting or match line interrupts it at a turn or for "
        "longer, and it can include borders or tables of the same style. Check in close crops that the highlight is the "
        "intended line; for a break, use trace_gap_px or trace again from beyond it. A nearby label may belong to "
        "another line or be joined by a leader."
    )
