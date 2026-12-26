"""Normalized correlation of one symbol with a drawing."""

from __future__ import annotations

import numpy as np
from scipy.ndimage import maximum_filter
from scipy.signal import fftconvolve

from engineering.common.validation import InputError

TILE = 2000
CERTAIN_SCORE, POSSIBLE_SCORE = 0.85, 0.65


def correlation(region: np.ndarray, template: np.ndarray) -> np.ndarray:
    """Return a score from -1 to 1 for the template's top left corner at each position."""
    th, tw = template.shape
    centered = template - template.mean(dtype=np.float64)
    template_energy = float(np.sum(centered * centered, dtype=np.float64))
    if template_energy <= 0:
        raise InputError("template crop must contain contrast")
    cross = fftconvolve(region, centered[::-1, ::-1], mode="valid")

    def window_sum(pixels: np.ndarray) -> np.ndarray:
        integral = np.pad(pixels, ((1, 0), (1, 0))).cumsum(axis=0, dtype=np.float64).cumsum(axis=1)
        return integral[th:, tw:] - integral[:-th, tw:] - integral[th:, :-tw] + integral[:-th, :-tw]

    sums = window_sum(region)
    squares = window_sum(region * region)
    variance = np.maximum(0, squares - sums * sums / (tw * th))
    denominator = np.sqrt(variance * template_energy)
    scores = np.full(cross.shape, -1.0, dtype=np.float64)
    np.divide(cross, denominator, out=scores, where=denominator > 1e-8)
    return np.clip(scores, -1.0, 1.0, out=scores)


def find_similar(region: np.ndarray, template: np.ndarray, limit: int = 400) -> list[tuple[float, float, float]]:
    """Return (centre x, centre y, score) of matches in any quarter turn, best first."""
    turns: list[np.ndarray] = []
    for quarter in range(4):
        turned = np.rot90(template, quarter)
        same = any(
            turned.shape == other.shape and correlation(turned, other)[0, 0] > 0.97 for other in turns
        )
        if not same:
            turns.append(turned)
    found: list[tuple[float, float, float]] = []
    for turned in turns:
        th, tw = turned.shape
        if region.shape[0] < th or region.shape[1] < tw:
            continue
        for top in range(0, region.shape[0] - th + 1, TILE):
            for left in range(0, region.shape[1] - tw + 1, TILE):
                tile = region[top:top + TILE + th - 1, left:left + TILE + tw - 1]
                if tile.min() == tile.max():
                    continue
                scores = correlation(tile, turned)
                peaks = (scores >= POSSIBLE_SCORE) & (scores == maximum_filter(scores, size=5, mode="nearest"))
                for y, x in zip(*np.nonzero(peaks)):
                    found.append((left + x + tw / 2, top + y + th / 2, float(scores[y, x])))
    spacing = 0.6 * min(template.shape)
    kept: list[tuple[float, float, float]] = []
    for x, y, score in sorted(found, key=lambda item: -item[2]):
        if all(max(abs(x - px), abs(y - py)) > spacing for px, py, _ in kept):
            kept.append((x, y, score))
            if len(kept) > limit:
                raise InputError(f"more than {limit} matches; choose a more distinctive symbol or a smaller crop")
    return kept
