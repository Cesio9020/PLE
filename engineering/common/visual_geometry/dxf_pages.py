"""Convert DXF layouts to PDF pages so they can be viewed like other drawings."""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
import math
from pathlib import Path
import tempfile
from typing import Any, NamedTuple

import ezdxf
from ezdxf import recover
from ezdxf.addons.drawing import Frontend, RenderContext, config
from ezdxf.addons.drawing.backend import Backend
from ezdxf.addons.drawing.pipeline import RenderPipeline2d
from ezdxf.fonts.font_face import FontFace
from ezdxf.math import Vec2
from ezdxf.npshapes import NumpyPath2d

from engineering.common.validation import InputError

SHEET_IN = 36
MAX_ITEMS = 400_000
CAP_HEIGHT, CHARACTER_WIDTH = 0.718, 0.55  # Helvetica, as shares of the font size


class DxfPage(NamedTuple):
    name: str
    texts: list[tuple[int, int, str, int, int]]
    left: float  # drawing coordinates at the page's top left corner
    top: float
    units_per_px: float
    blocks: tuple[tuple[str, int], ...] = ()  # inserted blocks in the layout itself


class _Recorder(Backend):
    """Keep drawn primitives; text arrives as a tiny marker path so clipping still applies."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[tuple[str, list[list[Vec2]], str, float, tuple[float, ...]]] = []
        self.texts: list[tuple[str, Vec2, Vec2, float, str, str]] = []
        self.pending: tuple[str, float] | None = None
        self.dash: tuple[float, ...] = ()

    def _add(self, kind: str, paths: list[list[Vec2]], properties: Any) -> None:
        paths = [path for path in paths if path]
        if paths:
            self.items.append((kind, paths, properties.color, properties.lineweight, self.dash))
            if len(self.items) > MAX_ITEMS:
                raise InputError("DXF layout has too many items to draw; view a filtered copy made with ezdxf")

    def enter_entity(self, entity: Any, properties: Any) -> None:
        super().enter_entity(entity, properties)
        self.dash = tuple(value * properties.linetype_scale for value in properties.linetype_pattern)

    def set_background(self, color: str) -> None:
        pass

    def draw_point(self, pos: Vec2, properties: Any) -> None:
        self._add("line", [[pos, pos]], properties)

    def draw_line(self, start: Vec2, end: Vec2, properties: Any) -> None:
        self._add("line", [[start, end]], properties)

    def draw_solid_lines(self, lines: Any, properties: Any) -> None:
        self._add("line", [[start, end] for start, end in lines], properties)

    def draw_path(self, path: Any, properties: Any) -> None:
        if self.pending is not None:
            text, ratio = self.pending
            points = list(path.vertices())
            if len(points) == 3:
                height = (points[2] - points[1]).magnitude * ratio
                self.texts.append((text, points[0], points[1] - points[0], height, properties.color, properties.handle))
            return
        self._add("line", [list(path.flattening(self._sagitta(path)))], properties)

    def draw_filled_paths(self, paths: Any, properties: Any) -> None:
        self._add("fill", [list(path.flattening(self._sagitta(path))) for path in paths], properties)

    def draw_filled_polygon(self, points: Any, properties: Any) -> None:
        self._add("fill", [list(points.vertices())], properties)

    def draw_image(self, image_data: Any, properties: Any) -> None:
        pass  # dxf_notes says that images are left out

    def clear(self) -> None:
        pass

    @staticmethod
    def _sagitta(path: Any) -> float:
        points = list(path.control_vertices())
        spread = max((point - points[0]).magnitude for point in points) if points else 1
        return max(spread / 500, 1e-6)


class _Pipeline(RenderPipeline2d):
    default_font_face = FontFace()  # used when no fonts are installed

    def draw_text(self, text: str, transform: Any, properties: Any, cap_height: float, dxftype: str = "TEXT") -> None:
        content = " ".join(text.split())
        if not content or cap_height <= 0:
            return
        small = cap_height * 0.01
        corner = NumpyPath2d.from_vertices([Vec2(0, 0), Vec2(small, 0), Vec2(small, small)])
        corner.transform_inplace(transform)
        self.backend.pending = (content, 100.0)
        try:
            self._pipeline.draw_path(corner, properties)
        finally:
            self.backend.pending = None


def _joined(texts: list[tuple[str, Vec2, Vec2, float, str, str]]) -> list[tuple[str, Vec2, Vec2, float, str]]:
    """Join the words that an MTEXT entity is split into, line by line."""
    result: list[list[Any]] = []
    for text, origin, direction, height, colour, handle in texts:
        if direction.magnitude == 0 or height <= 0:
            continue
        direction = direction.normalize()
        if result:
            _, first, along, size, _, previous = result[-1]
            offset = origin - first
            if (handle and handle == previous and abs(along.det(offset)) < 0.2 * size
                    and along.dot(offset) > 0 and abs(size - height) < 0.01 * size and along.dot(direction) > 0.999):
                result[-1][0] += " " + text
                continue
        result.append([text, origin, direction, height, colour, handle])
    return [tuple(item[:5]) for item in result]


def _pdf(pages: list[tuple[float, float, bytes]]) -> bytes:
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for index, (width, height, content) in enumerate(pages):
        objects.append((
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width:.3f} {height:.3f}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>"
        ).encode())
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
    result, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(result))
        result += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(result)
    result += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    result += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    result += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start)
    return bytes(result)


_PDF_TEXT_SUBS = str.maketrans({
    "\u2300": "DIA ", "\u2205": "DIA ", "\u2265": ">=", "\u2264": "<=",
    "\u0394": "d", "\u03b4": "d", "\u03a9": "ohm", "\u2126": "ohm",
    "\u2032": "'", "\u2033": '"', "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u03a6": "PHI", "\u03c6": "phi", "\u03d5": "phi",
    "\u03b1": "alpha", "\u03b2": "beta", "\u03b3": "gamma", "\u03b8": "theta",
    "\u03bb": "lambda", "\u03c0": "pi", "\u03c1": "rho", "\u03c3": "sigma", "\u03c4": "tau",
    "\u215b": "1/8", "\u215c": "3/8", "\u215d": "5/8", "\u215e": "7/8",
    "\u2153": "1/3", "\u2154": "2/3",
    "\u2248": "~=", "\u2260": "!=", "\u221a": "sqrt", "\u221e": "inf",
})


def _pdf_safe_text(value: str) -> bytes:
    """Replace common engineering Unicode symbols before WinAnsi encoding so rendered DXFs stay legible."""
    return value.translate(_PDF_TEXT_SUBS).encode("cp1252", "replace")


def _page(name: str, recorder: _Recorder, dpi: int) -> tuple[tuple[float, float, bytes], DxfPage] | None:
    texts = _joined(recorder.texts)
    corners = [point for _, paths, *_ in recorder.items for path in paths for point in path]
    for text, origin, along, height, _ in texts:
        length = along * (len(text) * CHARACTER_WIDTH * height / CAP_HEIGHT)
        corners += [origin, origin + length, origin + along.orthogonal() * height]
    if not corners:
        return None
    left, right = min(p.x for p in corners), max(p.x for p in corners)
    bottom, top = min(p.y for p in corners), max(p.y for p in corners)
    margin = 0.02 * max(right - left, top - bottom, 1e-9)
    left, right, bottom, top = left - margin, right + margin, bottom - margin, top + margin
    scale = SHEET_IN * 72 / max(right - left, top - bottom)
    width, height_pt = max((right - left) * scale, 72), max((top - bottom) * scale, 72)

    def place(point: Vec2) -> str:
        return f"{(point.x - left) * scale:.3f} {height_pt - (top - point.y) * scale:.3f}"

    def rgb(colour: str) -> str:
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        light = 0.299 * parts[0] + 0.587 * parts[1] + 0.114 * parts[2]
        # Yellow or cyan lines made for a dark screen would vanish on white.
        return " ".join(f"{part * min(1, 0.55 / max(light, 0.01)):.3f}" for part in parts)

    out: list[str] = ["1 J 1 j"]
    for kind, paths, colour, weight, dash in recorder.items:
        shape = " ".join(
            f"{place(path[0])} m " + " ".join(f"{place(point)} l" for point in path[1:]) for path in paths
        )
        if kind == "fill":
            out.append(f"{rgb(colour)} rg {shape} f*")
        else:
            lengths = [max(value * scale, 0.5) for value in dash]
            pattern = " ".join(f"{value:.2f}" for value in lengths) if 0 < len(lengths) <= 12 else ""
            out.append(f"{rgb(colour)} RG {max(weight * 72 / 25.4, 0.5):.2f} w [{pattern}] 0 d {shape} S")
    lines = []
    pixels = dpi / 72
    for text, origin, along, height, colour in texts:
        size = height * scale / CAP_HEIGHT
        shown = _pdf_safe_text(text).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        out.append(
            f"BT {rgb(colour)} rg /F1 {size:.3f} Tf {along.x:.5f} {along.y:.5f} {-along.y:.5f} {along.x:.5f} "
            f"{place(origin)} Tm ({shown.decode('latin-1')}) Tj ET"
        )
        far = origin + along * (len(text) * CHARACTER_WIDTH * height / CAP_HEIGHT)
        box = [origin, far, origin + along.orthogonal() * height, far + along.orthogonal() * height]
        xs = [(point.x - left) * scale * pixels for point in box]
        ys = [(top - point.y) * scale * pixels for point in box]
        lines.append((round(min(xs)), round(min(ys)), text, round(max(xs)), round(max(ys))))
    page = DxfPage(name, lines, left, top, 1 / (scale * pixels))
    return (width, height_pt, "\n".join(out).encode("latin-1", "replace")), page


@lru_cache(maxsize=1)
def dxf_to_pdf(source: bytes, dpi: int) -> tuple[bytes, tuple[DxfPage, ...], str]:
    """Return a PDF with one page per nonempty layout, page details and the drawing's unit name."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "drawing.dxf")
        path.write_bytes(source)
        try:
            document, _ = recover.readfile(path)
        except (OSError, ezdxf.DXFError) as exc:
            raise InputError(f"could not open DXF: {exc}") from exc
    settings = config.Configuration(
        background_policy=config.BackgroundPolicy.WHITE, line_policy=config.LinePolicy.SOLID,
    )
    contents, pages = [], []
    names = ["Model", *(name for name in document.layouts.names_in_taborder() if name != "Model")]
    for name in names:
        recorder = _Recorder()
        frontend = Frontend(RenderContext(document), recorder, config=settings)
        frontend.pipeline = _Pipeline(recorder)
        frontend.pipeline.set_draw_entities_callback(frontend.draw_entities_callback)
        frontend.pipeline.set_config(frontend.config)
        frontend.draw_layout(document.layouts.get(name), finalize=False)
        built = _page(name, recorder, dpi)
        if built:
            blocks = Counter(
                insert.dxf.name for insert in document.layouts.get(name).query("INSERT")
                if not insert.dxf.name.startswith("*")
                for _ in range(max(1, insert.mcount))
            )
            contents.append(built[0])
            pages.append(built[1]._replace(blocks=tuple(blocks.most_common(40))))
    if not pages:
        raise InputError("DXF has nothing to draw")
    units = ezdxf.units.unit_name(document.units) if document.units else "unspecified units"
    return _pdf(contents), tuple(pages), units


def is_dxf(path: str, source: bytes) -> bool:
    return path.lower().endswith(".dxf") or source.startswith(b"AutoCAD Binary DXF")


def dxf_notes(pages: tuple[DxfPage, ...], number: int, units: str) -> str:
    page = pages[number - 1]
    # enough digits that rounding stays well below a pixel across the sheet
    digits = max(2, 6 - math.floor(math.log10(page.units_per_px)))
    layouts = "; ".join(f"{index} {item.name}" for index, item in enumerate(pages, 1))
    return (
        f"DXF layout {page.name!r} drawn as a page (pages: {layouts}). In drawing coordinates ({units}), "
        f"x = {page.left:.{digits}f} + px * {page.units_per_px:.{digits}f} and "
        f"y = {page.top:.{digits}f} - py * {page.units_per_px:.{digits}f}. Fonts are substituted, light colours are "
        "darkened and embedded images are left out. Take exact coordinates, layers and attributes from the file with code. "
        + ("Blocks inserted in the whole layout, hidden layers included: "
           + "; ".join(f"{name} x {count}" for name, count in page.blocks) + ". " if page.blocks else "")
    )
