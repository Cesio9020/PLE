"""Normalized correlation of one symbol with a drawing."""

from __future__ import annotations

import numpy as np
from PIL import Image
from scipy.fft import irfft2, next_fast_len, rfft2
from scipy.ndimage import maximum_filter
from scipy.signal import fftconvolve

from engineering.common.validation import InputError

TILE = 2000
CERTAIN_SCORE, POSSIBLE_SCORE, VARIANT_SCORE = 0.85, 0.65, 0.78
VARIANT_AREA = 6_000_000  # largest region searched at every angle and size
VARIANT_SCALES = (0.55, 0.7, 0.85, 1.0, 1.2, 1.45, 1.7)
VARIANT_ANGLES = tuple(a * 7.5 for a in range(48))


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
            if len(kept) >= limit:
                break
    return kept


def _variants(template: np.ndarray, factor: float) -> list[tuple[np.ndarray, str]]:
    """Return the symbol at other angles and sizes, and mirrored, without repeats."""
    background = float(np.median(np.concatenate([template[0], template[-1], template[:, 0], template[:, -1]])))
    kept: list[tuple[np.ndarray, str]] = []
    for scale in VARIANT_SCALES:
        same_size: list[np.ndarray] = []
        for mirrored in (False, True):
            image = Image.fromarray(template[:, ::-1].copy() if mirrored else template)
            image = image.resize(
                [max(5, round(side * scale * factor)) for side in image.size], Image.Resampling.BOX if factor < 0.5
                else Image.Resampling.BILINEAR,
            )
            for angle in VARIANT_ANGLES:
                turned = np.asarray(
                    image.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=background), dtype=np.float32,
                )
                if turned.max() - turned.min() < 20 or any(
                    abs(turned.shape[0] - other.shape[0]) <= 1 and abs(turned.shape[1] - other.shape[1]) <= 1
                    and correlation(np.pad(turned, 2, constant_values=background), other).max() > 0.93
                    for other in same_size
                ):
                    continue
                same_size.append(turned)
                if scale == 1 and not mirrored and angle % 90 == 0:
                    continue  # already searched in full detail
                angle_str = f"{angle:g}"
                name = ", ".join(part for part in (
                    "mirrored" if mirrored else "", f"turned {angle_str} degrees" if angle else "",
                    f"{scale:g} times the size" if scale != 1 else "",
                ) if part)
                kept.append((turned, name))
    return kept


def find_variants(
    region: np.ndarray, template: np.ndarray, known: list[tuple[float, float, float]], limit: int = 200,
) -> list[tuple[float, float, float, str]]:
    """Return matches at other angles and sizes that are not already in `known`."""
    factor = min(1.0, 20 / min(template.shape))
    height, width = (max(1, round(side * factor)) for side in region.shape)
    small = np.asarray(Image.fromarray(region).resize((width, height), Image.Resampling.BOX), dtype=np.float64)
    variants = _variants(template, factor)
    if not variants:
        return []
    reach = max(max(turned.shape) for turned, _ in variants)
    shape = [next_fast_len(side + reach, real=True) for side in small.shape]
    spectrum = rfft2(small, shape)
    totals, squares = (
        np.pad(values, ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1) for values in (small, small * small)
    )
    found: list[tuple[float, float, float, str]] = []
    for turned, name in variants:
        th, tw = turned.shape
        if th >= small.shape[0] or tw >= small.shape[1]:
            continue
        centered = turned - turned.mean(dtype=np.float64)
        energy = float(np.sum(centered * centered))
        cross = irfft2(spectrum * np.conj(rfft2(centered, shape)), shape)[:small.shape[0] - th + 1, :small.shape[1] - tw + 1]
        total, square = (
            values[th:, tw:] - values[:-th, tw:] - values[th:, :-tw] + values[:-th, :-tw] for values in (totals, squares)
        )
        spread = np.sqrt(np.maximum(0, square - total * total / (tw * th)) * energy)
        scores = np.divide(cross, spread, out=np.zeros_like(cross), where=spread > 1e-6 * energy)
        peaks = (scores >= VARIANT_SCORE) & (scores == maximum_filter(scores, size=5, mode="nearest"))
        found += [((x + tw / 2) / factor, (y + th / 2) / factor, float(scores[y, x]), name)
                  for y, x in zip(*np.nonzero(peaks))]
    spacing = 0.6 * min(template.shape)
    taken = [(x, y) for x, y, _ in known]
    kept: list[tuple[float, float, float, str]] = []
    for item in sorted(found, key=lambda match: -match[2]):
        if all(max(abs(item[0] - x), abs(item[1] - y)) > spacing for x, y in taken):
            kept.append(item)
            taken.append(item[:2])
            if len(kept) >= limit:
                break
    return kept
