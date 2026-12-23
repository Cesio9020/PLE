"""Find raster symbol candidates for independent visual review."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import warnings
from typing import Any

import numpy as np
from PIL import Image, UnidentifiedImageError
from scipy.ndimage import maximum_filter
from scipy.signal import fftconvolve

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.device_takeoff.device_bom import _integer


def _box(value: object, label: str) -> tuple[int, int, int, int]:
    values = sequence(value, label)
    if len(values) != 4:
        raise InputError(f"{label} must contain left, top, right, bottom")
    left, top, right, bottom = (_integer(v, f"{label} coordinate", minimum=0) for v in values)
    if right <= left or bottom <= top:
        raise InputError(f"{label} must have positive width and height")
    return left, top, right, bottom


def _crop_png(contents: bytes, box: tuple[int, int, int, int], label: str) -> np.ndarray:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(contents)) as image:
                if image.format != "PNG":
                    raise InputError(f"{label} must be a PNG image")
                if image.width * image.height > 50_000_000:
                    raise InputError(f"{label} exceeds 50000000 pixels")
                if box[2] > image.width or box[3] > image.height:
                    raise InputError(f"{label} crop is outside the image")
                crop = image.crop(box).convert("RGBA")
                background = Image.new("RGBA", crop.size, "white")
                background.alpha_composite(crop)
                return np.asarray(background.convert("L"), dtype=np.float32)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise InputError(f"could not read {label}: {exc}") from exc


def find_symbol_candidates(data: object, template_bytes: bytes, plan_bytes: bytes) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {
        "template_path", "plan_path", "template_evidence", "plan_evidence", "symbol_label",
        "template_box_px", "search_box_px", "minimum_score", "minimum_spacing_px", "max_candidates",
    }
    optional = {"template_evidence", "plan_evidence", "symbol_label"}
    check_keys(data, fields - optional, fields, "input")
    template_path = text(data["template_path"], "template_path")
    plan_path = text(data["plan_path"], "plan_path")
    template_evidence = (text(data["template_evidence"], "template_evidence")
                         if data.get("template_evidence") is not None else None)
    plan_evidence = text(data["plan_evidence"], "plan_evidence") if data.get("plan_evidence") is not None else None
    symbol = text(data["symbol_label"], "symbol_label") if data.get("symbol_label") is not None else None
    missing_inputs = [key for key in ("template_evidence", "plan_evidence", "symbol_label")
                      if data.get(key) is None]
    template_box = _box(data["template_box_px"], "template_box_px")
    search_box = _box(data["search_box_px"], "search_box_px")
    tw, th = template_box[2] - template_box[0], template_box[3] - template_box[1]
    sw, sh = search_box[2] - search_box[0], search_box[3] - search_box[1]
    if not 4 <= tw <= 200 or not 4 <= th <= 200:
        raise InputError("template must be 4 to 200 pixels in each dimension")
    if sw < tw or sh < th or sw * sh > 4_000_000:
        raise InputError("search box must fit the template and contain at most 4000000 pixels")
    threshold = number(data["minimum_score"], "minimum_score")
    if threshold > 1:
        raise InputError("minimum_score must be greater than zero and at most 1")
    spacing = _integer(data["minimum_spacing_px"], "minimum_spacing_px", minimum=0)
    if spacing > 200:
        raise InputError("minimum_spacing_px must be at most 200")
    limit = _integer(data["max_candidates"], "max_candidates")
    if limit > 1000:
        raise InputError("max_candidates must be at most 1000")

    template = _crop_png(template_bytes, template_box, "template")
    region = _crop_png(plan_bytes, search_box, "plan")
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
    np.clip(scores, -1.0, 1.0, out=scores)
    peaks = (scores >= threshold) & (scores == maximum_filter(scores, size=2 * spacing + 1, mode="constant", cval=-1))
    ys, xs = np.nonzero(peaks)
    order = np.argsort(scores[ys, xs])[::-1]
    selected: list[tuple[int, int, float]] = []
    for i in order:
        x, y = int(xs[i]), int(ys[i])
        if any(max(abs(x - px), abs(y - py)) <= spacing for px, py, _ in selected):
            continue
        selected.append((x, y, float(scores[y, x])))
        if len(selected) > limit:
            break
    truncated = len(selected) > limit
    candidates = [{
        "box_px": [search_box[0] + x, search_box[1] + y,
                   search_box[0] + x + tw, search_box[1] + y + th],
        "score": score,
    } for x, y, score in selected[:limit]]
    accepted = np.zeros(scores.shape, dtype=bool)
    for x, y, _ in selected[:limit]:
        accepted[y, x] = True
    local_peaks = (scores >= threshold) & (
        scores == maximum_filter(scores, size=3, mode="constant", cval=-1)
    )
    nearby = maximum_filter(accepted, size=2 * spacing + 1, mode="constant", cval=0)
    suppressed_y, suppressed_x = np.nonzero(local_peaks & nearby & ~accepted)
    suppressed_order = np.argsort(scores[suppressed_y, suppressed_x])[::-1]
    suppressed = [{
        "box_px": [search_box[0] + int(suppressed_x[i]), search_box[1] + int(suppressed_y[i]),
                   search_box[0] + int(suppressed_x[i]) + tw, search_box[1] + int(suppressed_y[i]) + th],
        "score": float(scores[suppressed_y[i], suppressed_x[i]]),
    } for i in suppressed_order[:limit]]
    return {
        "status": "partial", "symbol_label": symbol, "template_path": template_path, "plan_path": plan_path,
        "template_sha256": sha256(template_bytes).hexdigest(), "plan_sha256": sha256(plan_bytes).hexdigest(),
        "template_evidence": template_evidence, "plan_evidence": plan_evidence, "missing_inputs": missing_inputs,
        "template_box_px": list(template_box), "search_box_px": list(search_box),
        "minimum_score": threshold, "minimum_spacing_px": spacing,
        "truncated": truncated, "candidates": candidates,
        "suppressed_nearby_peaks": suppressed,
        "suppressed_nearby_peaks_truncated": len(suppressed_order) > limit,
        "limitations": (
            "Candidates only, not device counts. Uses grayscale normalized correlation at one "
            "fixed scale and orientation in the selected region. Similar symbols and background "
            "geometry can produce false matches; other scales, rotations, obscured symbols and "
            "items below the supplied threshold can be missed. The score is not a probability. "
            "Nearby suppressed peaks may be separate symbols or duplicate responses to one symbol; "
            "they are not an exhaustive list of missed matches. "
            "Legend identity, match lines, addenda, keyed notes, conditions and completeness "
            "require independent review."
        ),
    }
