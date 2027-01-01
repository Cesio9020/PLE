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
    fx = image.width / max(1, box[2] - box[0])
    fy = image.height / max(1, box[3] - box[1])
    longest = max(box[2] - box[0], box[3] - box[1])
    step = next((value for value in GRID_STEPS if longest / value <= 12), GRID_STEPS[-1])
    result = image.convert("RGBA")
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    lines = ImageDraw.Draw(layer)
    xs = range(-(-box[0] // step) * step, box[2], step)
    ys = range(-(-box[1] // step) * step, box[3], step)
    for x in xs:
        lines.line([((x - box[0]) * fx, 0), ((x - box[0]) * fx, image.height)], fill=(0, 120, 255, 90))
    for y in ys:
        lines.line([(0, (y - box[1]) * fy), (image.width, (y - box[1]) * fy)], fill=(0, 120, 255, 90))
    result = Image.alpha_composite(result, layer).convert("RGB")
    draw = ImageDraw.Draw(result)
    for x in xs:
        _label(draw, ((x - box[0]) * fx + 3, 2), str(x), (0, 90, 200))
    for y in ys:
        _label(draw, (3, (y - box[1]) * fy + 2), str(y), (0, 90, 200))
    return result


def draw_trace(image: Image.Image, box: list[int], segments: Iterable[tuple[float, float, float, float]]) -> Image.Image:
    fx = image.width / max(1, box[2] - box[0])
    fy = image.height / max(1, box[3] - box[1])
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for x0, y0, x1, y1 in segments:
        draw.line([((x0 - box[0]) * fx, (y0 - box[1]) * fy),
                   ((x1 - box[0]) * fx, (y1 - box[1]) * fy)], fill=(*TRACE, 120), width=9)
    return Image.alpha_composite(image.convert("RGBA"), layer).convert("RGB")


def draw_marks(image: Image.Image, box: list[int], marks: Iterable[Mark]) -> Image.Image:
    fx = image.width / max(1, box[2] - box[0])
    fy = image.height / max(1, box[3] - box[1])
    result = image.convert("RGB")
    draw = ImageDraw.Draw(result)
    visible = [
        ((x - box[0]) * fx, (y - box[1]) * fy, label, colour)
        for x, y, label, colour in marks
        if box[0] <= x < box[2] and box[1] <= y < box[3]
    ]
    min_dist = 999.0
    if 2 <= len(visible) <= 250:
        for i, (cx, cy, _, _) in enumerate(visible):
            for ox, oy, _, _ in visible[i + 1:]:
                dist = ((cx - ox) ** 2 + (cy - oy) ** 2) ** 0.5
                if dist > 1.0 and dist < min_dist:
                    min_dist = dist
    radius = max(6, min(14, int(min_dist * 0.42))) if min_dist < 32.0 else 14
    placed_labels: list[tuple[float, float]] = []
    for idx, (cx, cy, label, colour) in enumerate(visible):
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], outline=colour, width=max(2, radius // 5))
        lx = min(cx + radius - 1, image.width - 30)
        ly = max(cy - radius - 14, 0)
        if any(abs(lx - px) < 22 and abs(ly - py) < 15 for px, py in placed_labels[-16:]):
            alt_y = min(cy + radius + 1, max(image.height - 18, 0))
            if not any(abs(lx - px) < 22 and abs(alt_y - py) < 15 for px, py in placed_labels[-16:]):
                ly = alt_y
            elif idx % 2 == 1:
                lx = max(cx - radius - 18, 2)
        placed_labels.append((lx, ly))
        _label(draw, (lx, ly), label, colour)
    return result
