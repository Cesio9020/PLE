"""Render IFC models to orthographic plan, elevation and isometric PNG views."""

from __future__ import annotations

import hashlib
from io import BytesIO
import math
from typing import Any, NamedTuple

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.unit
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from engineering.common.validation import InputError, sequence, text

MAX_IFC_BYTES = 25_000_000
DEFAULT_MAX_ELEMENTS = 1500
HARD_MAX_ELEMENTS = 3000
MAX_ELEMENT_TRIANGLES = 15_000
MAX_TOTAL_TRIANGLES = 120_000
MAX_LABELS = 40
EDGE_DRAW_LIMIT = 20_000
SHEET_SIZE = (1800, 1350)
SINGLE_SIZE = (1400, 1050)
VALID_VIEWS = ("sheet", "plan", "front", "side", "iso")
SKIP_DEFAULT_CLASSES = ("IfcOpeningElement", "IfcFeatureElementSubtraction", "IfcSpace")

# Distinct, colorblind-aware RGB palette grouped loosely by engineering discipline.
_CLASS_COLOR_RULES: tuple[tuple[tuple[str, ...], tuple[int, int, int]], ...] = (
    (("IfcPipeSegment", "IfcPipeFitting", "IfcValve", "IfcPump", "IfcFlowTerminal"), (204, 88, 62)),
    (("IfcDuctSegment", "IfcDuctFitting", "IfcAirTerminal", "IfcChiller", "IfcCoolingTower", "IfcFan"), (54, 128, 198)),
    (("IfcCableCarrierSegment", "IfcCableCarrierFitting", "IfcCableSegment", "IfcElectricDistributionBoard",
      "IfcTransformer", "IfcSwitchingDevice", "IfcElectricAppliance"), (224, 168, 42)),
    (("IfcFlowSegment", "IfcFlowFitting", "IfcFlowController", "IfcFlowMovingDevice",
      "IfcFlowStorageDevice", "IfcFlowTreatmentDevice", "IfcEnergyConversionDevice"), (102, 158, 192)),
    (("IfcColumn", "IfcBeam", "IfcMember", "IfcFooting", "IfcPile", "IfcPlate"), (110, 120, 132)),
    (("IfcWall", "IfcCurtainWall", "IfcRoof"), (156, 164, 174)),
    (("IfcSlab", "IfcStair", "IfcRamp"), (188, 192, 198)),
    (("IfcDoor", "IfcWindow"), (118, 176, 154)),
    (("IfcBuilding", "IfcSite", "IfcGeographicElement", "IfcCivilElement"), (106, 156, 102)),
    (("IfcFurniture", "IfcFurnishingElement"), (164, 132, 184)),
)
_FALLBACK_COLORS: tuple[tuple[int, int, int], ...] = (
    (90, 148, 146), (168, 130, 96), (132, 146, 192), (176, 118, 142),
    (128, 164, 98), (156, 148, 124),
)
_HIGHLIGHT_COLOR = (224, 36, 94)
_HIGHLIGHT_EDGE = (120, 10, 42)
_BBOX_FACES = np.array([
    (0, 1, 2), (0, 2, 3),  # bottom
    (4, 6, 5), (4, 7, 6),  # top
    (0, 4, 5), (0, 5, 1),  # front
    (2, 6, 7), (2, 7, 3),  # back
    (0, 3, 7), (0, 7, 4),  # left
    (1, 5, 6), (1, 6, 2),  # right
], dtype=int)


class RenderResult(NamedTuple):
    metadata: dict[str, Any]
    contents: bytes  # PNG bytes
    summary: str


def _class_color(ifc_class: str, fallback_cache: dict[str, tuple[int, int, int]]) -> tuple[int, int, int]:
    for names, rgb in _CLASS_COLOR_RULES:
        if ifc_class in names:
            return rgb
    if ifc_class not in fallback_cache:
        fallback_cache[ifc_class] = _FALLBACK_COLORS[len(fallback_cache) % len(_FALLBACK_COLORS)]
    return fallback_cache[ifc_class]


def _dim_color(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    return tuple(int(round(0.32 * ch + 0.68 * 218)) for ch in rgb)  # type: ignore[return-value]


def _read_ifc(source: bytes) -> ifcopenshell.file:
    if len(source) > MAX_IFC_BYTES:
        raise InputError(f"IFC exceeds the {MAX_IFC_BYTES // 1_000_000} MB render limit")
    try:
        content = source.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError("IFC must be UTF-8 STEP text") from exc
    if not content.lstrip().startswith("ISO-10303-21;"):
        raise InputError("IFC parsing failed: missing STEP file header")
    try:
        model = ifcopenshell.file.from_string(content)
    except (ifcopenshell.Error, RuntimeError, ValueError) as exc:
        raise InputError(f"IFC parsing failed: {exc}") from exc
    if model is None:
        raise InputError("IFC parsing failed")
    return model


def _bbox_triangles(lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    corners = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=float)
    return corners[_BBOX_FACES]


def _unit_name(model: ifcopenshell.file) -> str:
    try:
        unit = ifcopenshell.util.unit.get_project_unit(model, "LENGTHUNIT")
    except (AttributeError, IndexError, RuntimeError, ValueError):
        return "unspecified"
    if unit is None:
        return "unspecified"
    prefix = getattr(unit, "Prefix", None) or ""
    name = getattr(unit, "Name", None) or unit.is_a()
    return f"{prefix}{name}".lower()


def _load_font(size: int) -> ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _view_basis(view: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, str, str, str]:
    """Return (right, up, forward_to_camera, title, h_label, v_label)."""
    if view == "plan":
        return (
            np.array([1.0, 0.0, 0.0]),
            np.array([0.0, 1.0, 0.0]),
            np.array([0.0, 0.0, 1.0]),
            "TOP PLAN (X-Y, looking -Z)",
            "X (m)",
            "Y (m)",
        )
    if view == "front":
        return (
            np.array([1.0, 0.0, 0.0]),
            np.array([0.0, 0.0, 1.0]),
            np.array([0.0, -1.0, 0.0]),
            "FRONT ELEVATION (X-Z, looking +Y)",
            "X (m)",
            "Z (m)",
        )
    if view == "side":
        return (
            np.array([0.0, 1.0, 0.0]),
            np.array([0.0, 0.0, 1.0]),
            np.array([1.0, 0.0, 0.0]),
            "SIDE ELEVATION (Y-Z, looking -X)",
            "Y (m)",
            "Z (m)",
        )
    # Isometric: classic front-right 3/4 view (camera in +X, -Y, +Z octant).
    az, el = math.radians(-50.0), math.radians(28.0)
    forward = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
    world_up = np.array([0.0, 0.0, 1.0])
    right = np.cross(world_up, forward)
    right /= np.linalg.norm(right)
    up = np.cross(forward, right)
    up /= np.linalg.norm(up)
    return right, up, forward, "ISOMETRIC (3D)", "", ""


def _nice_step(span: float, target_ticks: int = 5) -> float:
    if span <= 0 or not math.isfinite(span):
        return 1.0
    raw = span / max(target_ticks, 1)
    exponent = math.floor(math.log10(raw))
    fraction = raw / (10 ** exponent)
    for step in (1.0, 2.0, 5.0, 10.0):
        if fraction <= step:
            return step * (10 ** exponent)
    return 10.0 * (10 ** exponent)


def _fmt_coord(value: float) -> str:
    if abs(value) >= 100 or value == 0:
        return f"{value:.0f}"
    if abs(value) >= 1:
        return f"{value:.1f}"
    return f"{value:.2f}"


def _feature_edges(triangles: np.ndarray, quant: float = 1e-4, angle_deg: float = 22.0) -> np.ndarray:
    """Return crease and boundary edges (N, 2, 3), omitting coplanar triangulation diagonals."""
    if len(triangles) == 0:
        return np.empty((0, 2, 3), dtype=float)
    v1 = triangles[:, 1] - triangles[:, 0]
    v2 = triangles[:, 2] - triangles[:, 0]
    normals = np.cross(v1, v2)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    valid = lengths[:, 0] > 1e-12
    unit_n = np.zeros_like(normals)
    unit_n[valid] = normals[valid] / lengths[valid]
    cos_thresh = math.cos(math.radians(angle_deg))

    edge_map: dict[tuple[tuple[int, int, int], tuple[int, int, int]], tuple[np.ndarray, np.ndarray, np.ndarray, int]] = {}
    for tri_idx in range(len(triangles)):
        if not valid[tri_idx]:
            continue
        tri = triangles[tri_idx]
        n = unit_n[tri_idx]
        keys = [tuple(int(round(c / quant)) for c in pt) for pt in tri]
        for a, b in ((0, 1), (1, 2), (2, 0)):
            ka, kb = keys[a], keys[b]
            if ka == kb:
                continue
            ekey = (ka, kb) if ka < kb else (kb, ka)
            prev = edge_map.get(ekey)
            if prev is None:
                edge_map[ekey] = (tri[a], tri[b], n, 1)
            else:
                pa, pb, pn, count = prev
                if count == 1 and abs(float(np.dot(pn, n))) < cos_thresh:
                    edge_map[ekey] = (pa, pb, pn, -1)  # crease edge: keep
                elif count != -1:
                    edge_map[ekey] = (pa, pb, pn, count + 1)
    kept = [(pa, pb) for pa, pb, _, count in edge_map.values() if count in (1, -1)]
    return np.asarray(kept, dtype=float) if kept else np.empty((0, 2, 3), dtype=float)


def _shade_color(
    rgb: tuple[int, int, int],
    normal: np.ndarray,
    light_dir: np.ndarray,
    cam_dir: np.ndarray,
) -> tuple[int, int, int]:
    norm = float(np.linalg.norm(normal))
    if norm <= 1e-12:
        factor = 0.85
    else:
        n = normal / norm
        # Two-sided shading keeps single-sided shells legible.
        if float(np.dot(n, cam_dir)) < 0:
            n = -n
        diffuse = max(0.0, float(np.dot(n, light_dir)))
        facing = max(0.0, float(np.dot(n, cam_dir)))
        factor = min(1.08, 0.42 + 0.48 * diffuse + 0.16 * facing)
    return tuple(max(0, min(255, int(round(ch * factor)))) for ch in rgb)  # type: ignore[return-value]


def _render_panel(
    items: list[dict[str, Any]],
    view: str,
    size: tuple[int, int],
    world_min: np.ndarray,
    world_max: np.ndarray,
    show_labels: bool,
    highlight_set: set[str],
    font: ImageFont.ImageFont,
    small_font: ImageFont.ImageFont,
) -> Image.Image:
    width, height = size
    image = Image.new("RGB", size, (250, 251, 253))
    draw = ImageDraw.Draw(image)
    right, up, forward, title, h_label, v_label = _view_basis(view)
    header_h = 30
    pad_left = 56 if h_label else 24
    pad_right = 20
    pad_top = header_h + 14
    pad_bottom = 38 if h_label else 20
    plot_w = max(1, width - pad_left - pad_right)
    plot_h = max(1, height - pad_top - pad_bottom)

    # Panel frame and header bar.
    draw.rectangle([0, 0, width - 1, height - 1], outline=(204, 210, 218), width=1)
    draw.rectangle([1, 1, width - 2, header_h], fill=(238, 242, 247))
    draw.text((12, 7), title, fill=(32, 42, 56), font=font)

    # Project all 8 corners of the world bounding box to fit view stably.
    corners = np.array([
        [x, y, z]
        for x in (world_min[0], world_max[0])
        for y in (world_min[1], world_max[1])
        for z in (world_min[2], world_max[2])
    ], dtype=float)
    proj_u = corners @ right
    proj_v = corners @ up
    u_min, u_max = float(proj_u.min()), float(proj_u.max())
    v_min, v_max = float(proj_v.min()), float(proj_v.max())
    u_span = max(u_max - u_min, 1e-3)
    v_span = max(v_max - v_min, 1e-3)
    scale = 0.88 * min(plot_w / u_span, plot_h / v_span)
    u_mid = 0.5 * (u_min + u_max)
    v_mid = 0.5 * (v_min + v_max)
    cx = pad_left + 0.5 * plot_w
    cy = pad_top + 0.5 * plot_h

    def project_points(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        su = cx + (pts @ right - u_mid) * scale
        sv = cy - (pts @ up - v_mid) * scale
        depth = pts @ forward
        return su, sv, depth

    # Subtle coordinate grid & axis labels for orthographic views.
    if h_label:
        vis_u_min = u_mid - 0.5 * plot_w / scale
        vis_u_max = u_mid + 0.5 * plot_w / scale
        vis_v_min = v_mid - 0.5 * plot_h / scale
        vis_v_max = v_mid + 0.5 * plot_h / scale
        step = _nice_step(max(vis_u_max - vis_u_min, vis_v_max - vis_v_min), 6)
        u_tick = math.ceil(vis_u_min / step) * step
        while u_tick <= vis_u_max:
            sx = cx + (u_tick - u_mid) * scale
            if pad_left <= sx <= width - pad_right:
                draw.line([(sx, pad_top), (sx, height - pad_bottom)], fill=(230, 234, 240), width=1)
                label = _fmt_coord(u_tick)
                draw.text((sx - 10, height - pad_bottom + 4), label, fill=(92, 102, 116), font=small_font)
            u_tick += step
        v_tick = math.ceil(vis_v_min / step) * step
        while v_tick <= vis_v_max:
            sy = cy - (v_tick - v_mid) * scale
            if pad_top <= sy <= height - pad_bottom:
                draw.line([(pad_left, sy), (width - pad_right, sy)], fill=(230, 234, 240), width=1)
                label = _fmt_coord(v_tick)
                draw.text((6, sy - 6), label, fill=(92, 102, 116), font=small_font)
            v_tick += step
        draw.rectangle([pad_left, pad_top, width - pad_right, height - pad_bottom], outline=(182, 190, 202), width=1)
        draw.text((pad_left + plot_w // 2 - 14, height - 17), h_label, fill=(64, 74, 88), font=small_font)
        draw.text((6, pad_top - 12), v_label, fill=(64, 74, 88), font=small_font)
        # Scale bar inside top-right corner of plot (always choose a bar that fits cleanly).
        bar_step = step
        while bar_step * scale > 210:
            bar_step = _nice_step(bar_step * 0.45, 1)
        while bar_step * scale < 40:
            bar_step = _nice_step(bar_step * 2.2, 1)
        bar_px = bar_step * scale
        if 24 <= bar_px <= 230:
            bx1 = width - pad_right - 12
            bx0 = bx1 - bar_px
            by = pad_top + 14
            draw.line([(bx0, by), (bx1, by)], fill=(52, 62, 76), width=2)
            draw.line([(bx0, by - 4), (bx0, by + 4)], fill=(52, 62, 76), width=2)
            draw.line([(bx1, by - 4), (bx1, by + 4)], fill=(52, 62, 76), width=2)
            draw.text((bx0 + 4, by + 4), f"{_fmt_coord(bar_step)} m", fill=(52, 62, 76), font=small_font)
    else:
        # World axes triad in bottom-left corner of iso view.
        origin_px = (48, height - 48)
        triad_len = 30.0
        for axis_vec, color, name in (
            (np.array([1.0, 0.0, 0.0]), (204, 62, 62), "X"),
            (np.array([0.0, 1.0, 0.0]), (52, 152, 74), "Y"),
            (np.array([0.0, 0.0, 1.0]), (48, 108, 204), "Z"),
        ):
            vx = float(axis_vec @ right)
            vy = -float(axis_vec @ up)
            end = (origin_px[0] + vx * triad_len, origin_px[1] + vy * triad_len)
            draw.line([origin_px, end], fill=color, width=2)
            tx = origin_px[0] + vx * (triad_len + 10) - 4
            ty = origin_px[1] + vy * (triad_len + 10) - 6
            draw.text((tx, ty), name, fill=color, font=small_font)

    # Assemble triangles and sort back-to-front (painter's algorithm per triangle).
    light_dir = 0.55 * forward + 0.55 * up + 0.63 * right
    light_dir /= np.linalg.norm(light_dir)
    all_tris = []
    all_colors = []
    all_hi = []
    all_elem_idx = []
    elem_edges: list[tuple[np.ndarray, bool, tuple[int, int, int]]] = []
    for elem_i, item in enumerate(items):
        tris = item["triangles"]
        if len(tris) == 0:
            continue
        is_hi = item["id"] in highlight_set
        base_rgb = _HIGHLIGHT_COLOR if is_hi else (
            _dim_color(item["color"]) if highlight_set else item["color"]
        )
        all_tris.append(tris)
        all_colors.append(np.full((len(tris), 3), base_rgb, dtype=np.float32))
        all_hi.append(np.full(len(tris), is_hi, dtype=bool))
        all_elem_idx.append(np.full(len(tris), len(elem_edges), dtype=int))
        edge_rgb = _HIGHLIGHT_EDGE if is_hi else tuple(max(0, ch - 68) for ch in base_rgb)
        elem_edges.append((item["edges"], is_hi, edge_rgb))

    if all_tris:
        tris_arr = np.concatenate(all_tris, axis=0)
        base_colors = np.concatenate(all_colors, axis=0)
        hi_mask = np.concatenate(all_hi, axis=0)
        total_tris = len(tris_arr)
        flat = tris_arr.reshape(-1, 3)
        su, sv, depth = project_points(flat)
        su = su.reshape(-1, 3)
        sv = sv.reshape(-1, 3)
        depth = depth.reshape(-1, 3).mean(axis=1)
        # Highlighted elements draw slightly in front of coincident background faces.
        order = np.argsort(depth + np.where(hi_mask, 1e-3, 0.0))

        v1 = tris_arr[:, 1] - tris_arr[:, 0]
        v2 = tris_arr[:, 2] - tris_arr[:, 0]
        normals = np.cross(v1, v2)
        draw_edges = total_tris <= EDGE_DRAW_LIMIT
        # Use object-level depth order for clean crease outlines on modest meshes.
        for idx in order:
            pts = [
                (float(su[idx, 0]), float(sv[idx, 0])),
                (float(su[idx, 1]), float(sv[idx, 1])),
                (float(su[idx, 2]), float(sv[idx, 2])),
            ]
            rgb = (int(base_colors[idx, 0]), int(base_colors[idx, 1]), int(base_colors[idx, 2]))
            fill = _shade_color(rgb, normals[idx], light_dir, forward)
            draw.polygon(pts, fill=fill)

        if draw_edges:
            for edges, is_hi, edge_rgb in elem_edges:
                if len(edges) == 0:
                    continue
                eu, ev, _ = project_points(edges.reshape(-1, 3))
                eu = eu.reshape(-1, 2)
                ev = ev.reshape(-1, 2)
                lw = 2 if is_hi else 1
                for e_i in range(len(edges)):
                    draw.line(
                        [(float(eu[e_i, 0]), float(ev[e_i, 0])), (float(eu[e_i, 1]), float(ev[e_i, 1]))],
                        fill=edge_rgb,
                        width=lw,
                    )

    # Optional element labels (highlighted items always prioritized, otherwise small models).
    if show_labels:
        label_items = [it for it in items if it["id"] in highlight_set] if highlight_set else (
            items if len(items) <= 25 else []
        )
        for item in label_items[:MAX_LABELS]:
            center = item["center"][None, :]
            lx, ly, _ = project_points(center)
            px, py = float(lx[0]), float(ly[0])
            if not (pad_left <= px <= width - pad_right and pad_top <= py <= height - pad_bottom):
                continue
            tag = (item["name"] or item["id"][:8]).strip()[:18]
            tx = px + 8
            ty = max(pad_top + 4, py - 22)
            box = draw.textbbox((tx, ty), tag, font=small_font)
            if box[2] + 4 > width - pad_right:
                shift = box[2] + 4 - (width - pad_right)
                tx -= shift
                box = draw.textbbox((tx, ty), tag, font=small_font)
            draw.rectangle([box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1], fill=(255, 255, 255), outline=(120, 130, 145))
            draw.text((tx, ty), tag, fill=(140, 14, 48) if item["id"] in highlight_set else (28, 36, 48), font=small_font)
    return image


def render_ifc_views(
    ifc_path: str,
    source: bytes,
    view: str = "sheet",
    ifc_classes: list[str] | None = None,
    exclude_classes: list[str] | None = None,
    z_range_m: list[float] | None = None,
    highlight_ids: list[str] | None = None,
    labels: bool = True,
    max_elements: int = DEFAULT_MAX_ELEMENTS,
) -> RenderResult:
    """Render orthographic plan, elevation and/or isometric views of an IFC model to PNG."""
    ifc_path = text(ifc_path, "ifc_path")
    if view not in VALID_VIEWS:
        raise InputError(f"view must be one of {', '.join(VALID_VIEWS)}")
    if not isinstance(labels, bool):
        raise InputError("labels must be a boolean")
    if isinstance(max_elements, bool) or not isinstance(max_elements, int) or not 1 <= max_elements <= HARD_MAX_ELEMENTS:
        raise InputError(f"max_elements must be an integer from 1 to {HARD_MAX_ELEMENTS}")
    class_filter = None
    if ifc_classes is not None:
        class_filter = [text(cls, "ifc_classes item") for cls in sequence(ifc_classes, "ifc_classes")]
        if not class_filter:
            raise InputError("ifc_classes must not be empty when provided")
    skip_classes: list[str] = list(SKIP_DEFAULT_CLASSES)
    extra_excludes: list[str] = []
    if exclude_classes is not None:
        extra_excludes = [text(cls, "exclude_classes item") for cls in sequence(exclude_classes, "exclude_classes")]
        skip_classes.extend(extra_excludes)
    z_bounds: tuple[float, float] | None = None
    if z_range_m is not None:
        vals = sequence(z_range_m, "z_range_m")
        if len(vals) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in vals):
            raise InputError("z_range_m must be [z_min_m, z_max_m] with finite numbers")
        z_lo, z_hi = float(vals[0]), float(vals[1])
        if z_lo >= z_hi:
            raise InputError("z_range_m requires z_min_m < z_max_m")
        z_bounds = (z_lo, z_hi)
    highlight_list: list[str] = []
    if highlight_ids is not None:
        highlight_list = [text(gid, "highlight_ids item") for gid in sequence(highlight_ids, "highlight_ids")]
    highlight_set = set(highlight_list)

    model = _read_ifc(source)
    schema = str(model.schema)
    unit = _unit_name(model)
    known = ifcopenshell.schema_by_name(schema)
    for cls in (class_filter or []):
        try:
            known.declaration_by_name(cls)
        except RuntimeError as exc:
            raise InputError(f"unknown IFC class: {cls}") from exc
    for cls in extra_excludes:
        try:
            known.declaration_by_name(cls)
        except RuntimeError as exc:
            raise InputError(f"unknown IFC class in exclude_classes: {cls}") from exc
    all_elements = model.by_type("IfcProduct")
    selected = []
    for element in all_elements:
        if class_filter is not None:
            if not any(element.is_a(cls) for cls in class_filter):
                continue
        if any(element.is_a(skip) for skip in skip_classes):
            continue
        if element.Representation is None:
            continue
        selected.append(element)

    truncated_elements = max(0, len(selected) - max_elements)
    if truncated_elements:
        # Keep highlighted elements inside the cap so the caller still sees what they asked for.
        hi_first = [el for el in selected if el.GlobalId in highlight_set]
        rest = [el for el in selected if el.GlobalId not in highlight_set]
        selected = (hi_first + rest)[:max_elements]

    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    items: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    class_counts: dict[str, int] = {}
    color_cache: dict[str, tuple[int, int, int]] = {}
    bbox_fallback_count = 0
    total_triangles = 0

    from engineering.common.visual_geometry.ifc_geometry import IFC_GEOM_LOCK

    with IFC_GEOM_LOCK:
        for element in selected:
            gid = element.GlobalId or f"#{element.id()}"
            ifc_class = element.is_a()
            try:
                shape = ifcopenshell.geom.create_shape(settings, element)
                verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
                faces = np.asarray(shape.geometry.faces, dtype=int).reshape(-1, 3)
                if len(verts) == 0 or len(faces) == 0 or not np.all(np.isfinite(verts)):
                    skipped.append({"id": gid, "ifc_class": ifc_class, "reason": "empty or non-finite mesh"})
                    continue
                lo = verts.min(axis=0)
                hi = verts.max(axis=0)
                if z_bounds is not None and (hi[2] < z_bounds[0] or lo[2] > z_bounds[1]):
                    continue
                use_bbox = (
                    len(faces) > MAX_ELEMENT_TRIANGLES
                    or total_triangles + len(faces) > MAX_TOTAL_TRIANGLES
                )
                if use_bbox:
                    triangles = _bbox_triangles(lo, hi)
                    bbox_fallback_count += 1
                else:
                    triangles = verts[faces]
                total_triangles += len(triangles)
                color = _class_color(ifc_class, color_cache)
                class_counts[ifc_class] = class_counts.get(ifc_class, 0) + 1
                items.append({
                    "id": gid,
                    "name": element.Name or "",
                    "ifc_class": ifc_class,
                    "color": color,
                    "triangles": triangles,
                    "edges": _feature_edges(triangles) if len(triangles) <= 2_000 else np.empty((0, 2, 3), dtype=float),
                    "lo": lo,
                    "hi": hi,
                    "center": 0.5 * (lo + hi),
                })
            except (RuntimeError, ValueError, TypeError, IndexError, AttributeError) as exc:
                skipped.append({"id": gid, "ifc_class": ifc_class, "reason": str(exc)[:120]})

    if not items:
        raise InputError(
            "no renderable IFC geometry found for the selection"
            + (f" ({len(skipped)} element(s) skipped)" if skipped else "")
        )

    world_min = np.min([it["lo"] for it in items], axis=0)
    world_max = np.max([it["hi"] for it in items], axis=0)
    font = _load_font(14)
    small_font = _load_font(12)

    legend_h = 56
    if view == "sheet":
        canvas_w, canvas_h = SHEET_SIZE
        panel_h = (canvas_h - legend_h) // 2
        panel_w = canvas_w // 2
        canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
        panels = [
            ("plan", (0, 0)),
            ("iso", (panel_w, 0)),
            ("front", (0, panel_h)),
            ("side", (panel_w, panel_h)),
        ]
        for v_name, (ox, oy) in panels:
            panel = _render_panel(
                items, v_name, (panel_w, panel_h), world_min, world_max,
                labels, highlight_set, font, small_font,
            )
            canvas.paste(panel, (ox, oy))
    else:
        canvas_w, canvas_h = SINGLE_SIZE
        canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
        panel = _render_panel(
            items, view, (canvas_w, canvas_h - legend_h), world_min, world_max,
            labels, highlight_set, font, small_font,
        )
        canvas.paste(panel, (0, 0))

    # Footer legend strip with class colors, counts and world extents.
    draw = ImageDraw.Draw(canvas)
    ly0 = canvas_h - legend_h
    draw.rectangle([0, ly0, canvas_w, canvas_h], fill=(244, 246, 250), outline=(204, 210, 218))
    span = world_max - world_min
    header_line = (
        f"IFC: {schema} (source unit: {unit}, plotted in meters) | "
        f"Rendered: {len(items)} element(s)"
        + (f", {len(skipped)} skipped" if skipped else "")
        + (f", {bbox_fallback_count} bbox-proxy" if bbox_fallback_count else "")
        + (f", {truncated_elements} capped" if truncated_elements else "")
        + (f" | Z-slice: [{z_bounds[0]:g}, {z_bounds[1]:g}] m" if z_bounds is not None else "")
        + f" | Size: {span[0]:.2f} x {span[1]:.2f} x {span[2]:.2f} m"
    )
    draw.text((12, ly0 + 6), header_line, fill=(32, 42, 56), font=small_font)
    x_cursor = 12
    y_cursor = ly0 + 28
    sorted_classes = sorted(class_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    for cls_name, count in sorted_classes:
        entry = f"{cls_name} ({count})"
        entry_w = int(draw.textlength(entry, font=small_font)) + 34
        if x_cursor + entry_w > canvas_w - 12:
            draw.text((x_cursor, y_cursor), f"+{len(sorted_classes) - sorted_classes.index((cls_name, count))} more", fill=(90, 98, 112), font=small_font)
            break
        rgb = _class_color(cls_name, color_cache)
        draw.rectangle([x_cursor, y_cursor + 2, x_cursor + 12, y_cursor + 14], fill=rgb, outline=(90, 96, 106))
        draw.text((x_cursor + 16, y_cursor + 1), entry, fill=(44, 52, 64), font=small_font)
        x_cursor += entry_w
    if highlight_set:
        hi_entry = f"Highlighted ({len(highlight_set)})"
        hi_w = int(draw.textlength(hi_entry, font=small_font)) + 34
        if x_cursor + hi_w <= canvas_w - 12:
            draw.rectangle([x_cursor, y_cursor + 2, x_cursor + 12, y_cursor + 14], fill=_HIGHLIGHT_COLOR, outline=_HIGHLIGHT_EDGE)
            draw.text((x_cursor + 16, y_cursor + 1), hi_entry, fill=_HIGHLIGHT_EDGE, font=small_font)

    from engineering.common.visual_geometry.drawing_images import encode_view

    png_bytes = encode_view(canvas)
    missing_highlights = sorted(highlight_set - {it["id"] for it in items})
    metadata = {
        "source_path": ifc_path,
        "sha256": hashlib.sha256(source).hexdigest(),
        "schema": schema,
        "source_length_unit": unit,
        "view": view,
        "view_size_px": [canvas_w, canvas_h],
        "rendered_count": len(items),
        "skipped_count": len(skipped),
        "skipped": skipped[:25],
        "bbox_fallback_count": bbox_fallback_count,
        "truncated_count": truncated_elements,
        "world_bounds_min_m": [round(float(v), 4) for v in world_min],
        "world_bounds_max_m": [round(float(v), 4) for v in world_max],
        "world_size_m": [round(float(v), 4) for v in span],
        "z_range_m": list(z_bounds) if z_bounds is not None else None,
        "class_counts": dict(sorted_classes),
        "highlight_missing_ids": missing_highlights,
    }
    summary = (
        f"IFC visual view ({view}) of {ifc_path}; schema {schema}; source unit {unit}; "
        f"plotted in metres; SHA-256 {metadata['sha256']}; view size {canvas_w}x{canvas_h} px; "
        f"{len(items)} element(s) rendered"
        + (f", {len(skipped)} skipped" if skipped else "")
        + (f", {bbox_fallback_count} bbox-proxy" if bbox_fallback_count else "")
        + (f", {truncated_elements} capped" if truncated_elements else "")
        + f"; world bounds min {metadata['world_bounds_min_m']} m, max {metadata['world_bounds_max_m']} m "
        f"(size {metadata['world_size_m']} m); classes: "
        + ", ".join(f"{k}={v}" for k, v in sorted_classes[:12])
        + ("..." if len(sorted_classes) > 12 else "")
        + (f"; highlight IDs not rendered: {missing_highlights}" if missing_highlights else "")
        + ". Visual preview is untrusted screening evidence, not proof of schema compliance, joints, clashes or dimensions."
    )
    return RenderResult(metadata=metadata, contents=png_bytes, summary=summary)
