"""Prepare bounded drawing-image views for model inspection."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import warnings
from typing import Any

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from engineering.common.validation import InputError

MAX_VIEW_PX = 1800
MAX_VIEW_BYTES = 3_000_000
MAX_SOURCE_IMAGE_BYTES = 25_000_000
ALLOWED_IMAGE_FORMATS = frozenset({"PNG", "JPEG", "TIFF", "WEBP", "BMP", "GIF"})


def _normalize_bit_depth(image: Image.Image) -> Image.Image:
    """Scale high-bit-depth grayscale images (I;16, I, F) into 8-bit L without Pillow's >=255 clipping."""
    if image.mode not in ("I", "F") and not image.mode.startswith("I;16"):
        return image
    arr = np.asarray(image, dtype=np.float32)
    if not np.all(np.isfinite(arr)):
        arr = np.where(np.isfinite(arr), arr, 0.0)
    lo = float(arr.min()) if arr.size else 0.0
    hi = float(arr.max()) if arr.size else 0.0
    if hi <= lo:
        scaled = np.zeros(arr.shape, dtype=np.uint8)
    elif lo >= 0.0 and hi <= 255.0:
        scaled = np.clip(np.rint(arr), 0, 255).astype(np.uint8)
    elif image.mode.startswith("I;16") and lo >= 0.0 and hi > 4096.0 and hi <= 65535.0:
        scaled = np.clip(np.rint(arr * (255.0 / 65535.0)), 0, 255).astype(np.uint8)
    else:
        scaled = np.clip(np.rint((arr - lo) * (255.0 / (hi - lo))), 0, 255).astype(np.uint8)
    return Image.fromarray(scaled, mode="L")


def flatten_alpha(region: Image.Image) -> Image.Image:
    """Composite transparent images onto white, or dark slate when foreground ink is white/light."""
    has_alpha = (
        region.mode in ("RGBA", "LA", "PA")
        or (region.mode in ("P", "RGB", "L") and "transparency" in region.info)
    )
    if not has_alpha:
        return region.convert("RGB")
    rgba = region.convert("RGBA")
    arr = np.asarray(rgba)
    alpha = arr[:, :, 3]
    bg_color: tuple[int, int, int, int] = (255, 255, 255, 255)
    if bool((alpha < 250).any()) and bool((alpha > 16).any()):
        vis = arr[alpha > 16]
        lum = (
            0.299 * vis[:, 0].astype(np.float32)
            + 0.587 * vis[:, 1].astype(np.float32)
            + 0.114 * vis[:, 2].astype(np.float32)
        )
        if float(lum.mean()) >= 215.0 and float(np.percentile(lum, 10)) >= 190.0:
            bg_color = (24, 28, 36, 255)
    background = Image.new("RGBA", rgba.size, bg_color)
    background.alpha_composite(rgba)
    return background.convert("RGB")


def open_normalized_image(source: bytes, page: object = None) -> Image.Image:
    """Open a raster image (or one page of a multi-page TIFF) and normalize EXIF and bit depth."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(BytesIO(source)) as raw:
            if raw.format not in ALLOWED_IMAGE_FORMATS:
                raise InputError("image must be PNG, JPEG, TIFF, WebP, BMP or single-frame GIF")
            n_frames = int(getattr(raw, "n_frames", 1) or 1)
            if n_frames > 1:
                if raw.format != "TIFF":
                    raise InputError("animated or multi-frame images are not supported")
                if page is None:
                    raise InputError(f"page must be an integer from 1 to {n_frames}")
                if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= n_frames:
                    raise InputError(f"page must be an integer from 1 to {n_frames}")
                raw.seek(page - 1)
            elif page not in (None, 1):
                raise InputError("page applies only to multi-page PDF, DXF and TIFF files")
            if raw.size[0] * raw.size[1] > 40_000_000:
                raise InputError("image exceeds the 40000000 pixel limit")
            orientation = raw.getexif().get(274, 1)
            normalized = ImageOps.exif_transpose(raw) if orientation != 1 else raw.copy()
            normalized.load()
            return _normalize_bit_depth(normalized)


def _load_verified_image(source: bytes, page: object = None) -> tuple[dict[str, Any], Image.Image]:
    if len(source) > MAX_SOURCE_IMAGE_BYTES:
        raise InputError("image exceeds the 25 MB source limit")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(source)) as verification:
                n_frames = int(getattr(verification, "n_frames", 1) or 1)
                if n_frames == 1:
                    verification.verify()
        normalized = open_normalized_image(source, page=page)
        width, height = normalized.size
    except InputError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError,
            Image.DecompressionBombWarning, SyntaxError, ValueError) as exc:
        raise InputError(f"could not read image: {exc}") from exc
    meta: dict[str, Any] = {"sha256": sha256(source).hexdigest(), "source_size_px": [width, height]}
    if n_frames > 1:
        meta["page"] = int(page)
        meta["page_count"] = n_frames
    return meta, normalized


def inspect_image(source: bytes, page: object = None) -> dict[str, Any]:
    meta, _ = _load_verified_image(source, page=page)
    return meta


def image_box(value: object, size: list[int], label: str) -> list[int]:
    if (not isinstance(value, list) or len(value) != 4
            or any(isinstance(v, bool) or not isinstance(v, int) for v in value)):
        raise InputError(f"{label} must be four integer pixel coordinates")
    left, top, right, bottom = value
    if not (0 <= left < right <= size[0] and 0 <= top < bottom <= size[1]):
        raise InputError(f"{label} must be a nonempty rectangle within the image")
    return list(value)


def view_zoom(zoom: object, crop_px: object) -> None:
    if isinstance(zoom, bool) or not isinstance(zoom, int) or not 1 <= zoom <= 4:
        raise InputError("zoom must be an integer from 1 to 4")
    if zoom > 1 and crop_px is None:
        raise InputError("zoom greater than 1 requires an explicit crop_px")


def encode_view(image: Image.Image) -> bytes:
    """Encode losslessly, or as high-quality JPEG when a scan or photo would be too large."""
    for options in (
        {"format": "PNG", "optimize": True},
        {"format": "JPEG", "quality": 90},
        {"format": "JPEG", "quality": 82},
    ):
        output = BytesIO()
        image.save(output, **options)
        if output.tell() <= MAX_VIEW_BYTES:
            return output.getvalue()
    raise InputError("prepared image exceeds 3 MB; select a smaller crop")


def view_media_type(contents: bytes) -> str:
    return "image/jpeg" if contents.startswith(b"\xff\xd8") else "image/png"


def prepare_image_view_pil(
    source: bytes, crop_px: object = None, zoom: int = 1, page: object = None, clamp_crop: bool = False,
) -> tuple[dict[str, Any], Image.Image]:
    view_zoom(zoom, crop_px)
    metadata, normalized = _load_verified_image(source, page=page)
    width, height = metadata["source_size_px"]
    req_crop = crop_px
    clamped_from: list[int] | None = None
    zoom_clamped_from: int | None = None
    if (
        clamp_crop
        and isinstance(crop_px, list)
        and len(crop_px) == 4
        and all(isinstance(v, int) and not isinstance(v, bool) for v in crop_px)
        and 0 <= crop_px[0] < width
        and 0 <= crop_px[1] < height
        and crop_px[0] < crop_px[2] <= width + MAX_VIEW_PX
        and crop_px[1] < crop_px[3] <= height + MAX_VIEW_PX
        and (crop_px[2] > width or crop_px[3] > height)
    ):
        clamped_from = list(crop_px)
        req_crop = [crop_px[0], crop_px[1], min(crop_px[2], width), min(crop_px[3], height)]
    box = image_box(req_crop if req_crop is not None else [0, 0, width, height],
                    metadata["source_size_px"], "crop_px")
    left, top, right, bottom = box
    longest = max(right - left, bottom - top)
    if zoom > 1 and longest * zoom > MAX_VIEW_PX:
        if clamp_crop:
            zoom_clamped_from = zoom
            zoom = max(1, min(zoom, MAX_VIEW_PX // longest))
        else:
            raise InputError("zoomed crop must not exceed 1800 pixels per side; choose a smaller crop or zoom")
    target_size = ((right - left) * zoom, (bottom - top) * zoom)
    try:
        result = flatten_alpha(normalized.crop((left, top, right, bottom)))
        if zoom > 1:
            result = result.resize(target_size, Image.Resampling.LANCZOS)
        else:
            result.thumbnail((MAX_VIEW_PX, MAX_VIEW_PX), Image.Resampling.LANCZOS)
    except InputError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError,
            Image.DecompressionBombWarning, SyntaxError, ValueError) as exc:
        raise InputError(f"could not read image: {exc}") from exc
    out_meta: dict[str, Any] = {
        **metadata,
        "crop_px": list(box),
        "view_size_px": list(result.size),
        "zoom": zoom,
    }
    if clamped_from is not None:
        out_meta["crop_clamped_from"] = clamped_from
    if zoom_clamped_from is not None:
        out_meta["zoom_clamped_from"] = zoom_clamped_from
    return out_meta, result


def prepare_image_view(
    source: bytes, crop_px: object = None, zoom: int = 1, page: object = None, clamp_crop: bool = False,
) -> tuple[dict[str, Any], bytes]:
    out_meta, result = prepare_image_view_pil(
        source, crop_px=crop_px, zoom=zoom, page=page, clamp_crop=clamp_crop,
    )
    return out_meta, encode_view(result)
