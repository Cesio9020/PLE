"""Prepare bounded drawing-image views for model inspection."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import warnings
from typing import Any

from PIL import Image, UnidentifiedImageError

from engineering.common.validation import InputError


def inspect_image(source: bytes) -> dict[str, Any]:
    if len(source) > 10_000_000:
        raise InputError("image exceeds the 10 MB source limit")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(source)) as image:
                if image.format not in {"PNG", "JPEG"}:
                    raise InputError("image must be PNG or JPEG")
                if getattr(image, "n_frames", 1) != 1:
                    raise InputError("animated or multi-frame images are not supported")
                width, height = image.size
                if width * height > 40_000_000:
                    raise InputError("image exceeds the 40000000 pixel limit")
                if image.getexif().get(274, 1) != 1:
                    raise InputError("image has an EXIF orientation; normalize it before viewing")
            with Image.open(BytesIO(source)) as verification:
                verification.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError,
            Image.DecompressionBombWarning, SyntaxError) as exc:
        raise InputError(f"could not read image: {exc}") from exc
    return {"sha256": sha256(source).hexdigest(), "source_size_px": [width, height]}


def image_box(value: object, size: list[int], label: str) -> list[int]:
    if (not isinstance(value, list) or len(value) != 4
            or any(isinstance(v, bool) or not isinstance(v, int) for v in value)):
        raise InputError(f"{label} must be four integer pixel coordinates")
    left, top, right, bottom = value
    if not (0 <= left < right <= size[0] and 0 <= top < bottom <= size[1]):
        raise InputError(f"{label} must be a nonempty rectangle within the image")
    return list(value)


def prepare_image_view(source: bytes, crop_px: object = None, zoom: int = 1) -> tuple[dict[str, Any], bytes]:
    if isinstance(zoom, bool) or not isinstance(zoom, int) or not 1 <= zoom <= 4:
        raise InputError("zoom must be an integer from 1 to 4")
    if zoom > 1 and crop_px is None:
        raise InputError("zoom greater than 1 requires an explicit crop_px")
    metadata = inspect_image(source)
    width, height = metadata["source_size_px"]
    box = image_box(crop_px if crop_px is not None else [0, 0, width, height],
                    metadata["source_size_px"], "crop_px")
    left, top, right, bottom = box
    target_size = ((right - left) * zoom, (bottom - top) * zoom)
    if zoom > 1 and max(target_size) > 1800:
        raise InputError("zoomed crop must not exceed 1800 pixels per side; choose a smaller crop or zoom")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(source)) as image:
                region = image.crop((left, top, right, bottom)).convert("RGBA")
                background = Image.new("RGBA", region.size, "white")
                background.alpha_composite(region)
                result = background.convert("RGB")
                if zoom > 1:
                    result = result.resize(target_size, Image.Resampling.LANCZOS)
                else:
                    result.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
                output = BytesIO()
                result.save(output, format="PNG", optimize=True)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError,
            Image.DecompressionBombWarning, SyntaxError) as exc:
        raise InputError(f"could not read image: {exc}") from exc
    contents = output.getvalue()
    if len(contents) > 3_000_000:
        raise InputError("prepared image exceeds 3 MB; select a smaller crop")
    return {
        **metadata,
        "crop_px": list(box),
        "view_size_px": list(result.size),
        "zoom": zoom,
    }, contents
