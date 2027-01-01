"""Find straight line work in a scanned drawing so that it can be followed."""

from __future__ import annotations

import numpy as np
from scipy import ndimage

from engineering.common.validation import InputError

MAX_AREA = 16_000_000
MAX_THICKNESS = 14
ANGLES = range(0, 90, 5)  # 5-degree sweep (max 2.5 deg off-axis) also finds orthogonal lines 90..175 deg


def _runs(mask: np.ndarray, shortest: int) -> np.ndarray:
    """Keep pixels that belong to a horizontal run of at least `shortest`."""
    total = np.pad(mask, ((0, 0), (1, 0))).cumsum(axis=1, dtype=np.int32)
    starts = total[:, shortest:] - total[:, :-shortest] == shortest
    change = np.zeros((mask.shape[0], mask.shape[1] + 1), dtype=np.int32)
    change[:, :starts.shape[1]] += starts
    change[:, shortest:shortest + starts.shape[1]] -= starts
    return change.cumsum(axis=1)[:, :-1] > 0


def raster_segments(gray: np.ndarray, shortest: int) -> tuple[np.ndarray, np.ndarray]:
    """Return segments [x0, y0, x1, y1] and styles [0, 0, 0, width] in image pixels."""
    if gray.size > MAX_AREA:
        raise InputError("choose a crop of at most 16 million pixels, such as 4000 x 4000, to follow a scanned line")
    # Invert light-on-dark CAD screenshots so bright lines become dark strokes on a light background.
    if float(np.median(gray)) < 110.0:
        gray = 255.0 - gray
    ink_pct = min(0.5, max(0.01, 25.0 * 100.0 / max(gray.size, 1)))
    paper, ink = float(np.median(gray)), float(np.percentile(gray, ink_pct))
    if paper - ink < 40:
        raise InputError("no clear dark lines in this view")
    dark = gray < (paper + ink) / 2
    segments, widths = [], []
    for angle in ANGLES:
        radians = np.deg2rad(angle)
        turn = np.array([[np.cos(radians), np.sin(radians)], [-np.sin(radians), np.cos(radians)]])
        shape = np.array(dark.shape)
        if angle:
            size = np.ceil(np.abs(turn) @ shape).astype(int)
            offset = (shape - 1) / 2 - turn @ ((size - 1) / 2)
            turned = ndimage.affine_transform(
                dark.astype(np.float32), turn, offset=offset, output_shape=tuple(size), order=1,
            ) > 0.4
        else:
            offset, turned = np.zeros(2), dark
        for upright in (False, True):
            mask = turned.T if upright else turned
            if mask.shape[1] <= shortest:
                continue
            # Growing by one pixel keeps slightly skewed lines in one piece.
            found = _runs(ndimage.binary_dilation(mask, np.ones((3, 1), dtype=bool)), shortest)
            labels, count = ndimage.label(found, structure=np.ones((3, 3)))
            if not count:
                continue
            for index, (rows, columns) in enumerate(ndimage.find_objects(labels), 1):
                piece = (labels[rows, columns] == index) & mask[rows, columns]
                length = piece.shape[1]
                width = piece.sum() / length
                if not 0.5 <= width <= MAX_THICKNESS or length < max(shortest, 3 * width):
                    continue
                ends = []
                for part, column in ((piece[:, :4], columns.start), (piece[:, -4:], columns.stop - 1)):
                    ys = np.nonzero(part)[0]
                    if len(ys):
                        ends.append((rows.start + ys.mean(), column))
                if len(ends) == 2:
                    points = [turn @ (end[::-1] if upright else end) + offset for end in ends]
                    segments.append((points[0][1], points[0][0], points[1][1], points[1][0]))
                    widths.append((0, 0, 0, round(float(width), 1)))
    return np.array(segments, dtype=float).reshape(-1, 4), np.array(widths, dtype=float).reshape(-1, 4)
