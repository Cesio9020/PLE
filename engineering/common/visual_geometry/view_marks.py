"""Draw a coordinate grid, numbered marks and traced lines over a drawing view."""

from __future__ import annotations

from typing import Iterable

from PIL import Image, ImageDraw, ImageFont

GRID_STEPS = (10, 20, 50, 100, 200, 500, 1000, 2000, 5000)
CERTAIN, POSSIBLE, TRACE = (214, 0, 0), (0, 70, 220), (255, 0, 200)
Mark = tuple[float, float, str, tuple[int, int, int]]


def _label(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, colour: tuple[int, int, int]) -> None:
    draw.text(xy, text, fill=colour, font=ImageFont.load_default(16), stroke_width=3, stroke_fill="white")


def draw_grid(image: Image.Image, box: list[int]) -> Image.Image:
    """Draw light grid lines labelled with source pixels."""
    factor = image.width / (box[2] - box[0])
    longest = max(box[2] - box[0], box[3] - box[1])
    step = next((value for value in GRID_STEPS if longest / value <= 12), GRID_STEPS[-1])
    result = image.convert("RGBA")
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    lines = ImageDraw.Draw(layer)
    xs = range(-(-box[0] // step) * step, box[2], step)
    ys = range(-(-box[1] // step) * step, box[3], step)
    for x in xs:
        lines.line([((x - box[0]) * factor, 0), ((x - box[0]) * factor, image.height)], fill=(0, 120, 255, 90))
    for y in ys:
        lines.line([(0, (y - box[1]) * factor), (image.width, (y - box[1]) * factor)], fill=(0, 120, 255, 90))
    result = Image.alpha_composite(result, layer).convert("RGB")
    draw = ImageDraw.Draw(result)
    for x in xs:
        _label(draw, ((x - box[0]) * factor + 3, 2), str(x), (0, 90, 200))
    for y in ys:
        _label(draw, (3, (y - box[1]) * factor + 2), str(y), (0, 90, 200))
    return result


def draw_trace(image: Image.Image, box: list[int], segments: Iterable[tuple[float, float, float, float]]) -> Image.Image:
    factor = image.width / (box[2] - box[0])
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for x0, y0, x1, y1 in segments:
        draw.line([((x0 - box[0]) * factor, (y0 - box[1]) * factor),
                   ((x1 - box[0]) * factor, (y1 - box[1]) * factor)], fill=(*TRACE, 120), width=9)
    return Image.alpha_composite(image.convert("RGBA"), layer).convert("RGB")


def draw_marks(image: Image.Image, box: list[int], marks: Iterable[Mark]) -> Image.Image:
    factor = image.width / (box[2] - box[0])
    result = image.convert("RGB")
    draw = ImageDraw.Draw(result)
    for x, y, label, colour in marks:
        if box[0] <= x < box[2] and box[1] <= y < box[3]:
            cx, cy = (x - box[0]) * factor, (y - box[1]) * factor
            draw.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], outline=colour, width=3)
            _label(draw, (min(cx + 12, image.width - 30), max(cy - 28, 0)), label, colour)
    return result
