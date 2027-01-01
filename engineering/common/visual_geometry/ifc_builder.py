"""Declarative 3D IFC4 model builder, starter-IFC patcher, and 3D A* clash-free router."""

from __future__ import annotations

import heapq
import json
import math
from typing import Any

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

from engineering.common.validation import InputError, mapping, number, sequence, signed_number, text
from engineering.common.visual_geometry.ifc_geometry import (
    DEFAULT_EXCLUDE_CLASSES,
    IFC_GEOM_LOCK,
    check_ifc_geometry_candidates,
    review_ifc_schema,
)

MAX_ELEMENTS = 4000
MAX_ROUTES = 300
MAX_GRID_CELLS = 450_000

_DEFAULT_FITTING_CLASS: dict[str, str] = {
    "IfcPipeSegment": "IfcPipeFitting",
    "IfcDuctSegment": "IfcDuctFitting",
    "IfcCableCarrierSegment": "IfcCableCarrierFitting",
    "IfcCableSegment": "IfcJunctionBox",
    "IfcFlowSegment": "IfcFlowFitting",
}


def _finite_vec(raw: Any, dim: int, label: str) -> list[float]:
    seq = sequence(raw, label)
    if len(seq) != dim:
        raise InputError(f"{label} must have {dim} numeric coordinates")
    out: list[float] = []
    for idx, val in enumerate(seq):
        out.append(float(signed_number(val, f"{label}[{idx}]")))
    return out


def _clean_ring_2d(raw_pts: Any, label: str, *, ccw: bool = True) -> list[tuple[float, float]]:
    pts_raw = sequence(raw_pts, label)
    if len(pts_raw) < 3:
        raise InputError(f"{label} must have at least 3 [x, y] vertices")
    pts: list[tuple[float, float]] = []
    for idx, item in enumerate(pts_raw):
        xy = _finite_vec(item, 2, f"{label}[{idx}]")
        pt = (xy[0], xy[1])
        if not pts or math.hypot(pt[0] - pts[-1][0], pt[1] - pts[-1][1]) > 1e-7:
            pts.append(pt)
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-7:
        pts.pop()
    if len(pts) < 3:
        raise InputError(f"{label} degenerates to fewer than 3 distinct vertices")
    area2 = sum(
        pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
        for i in range(len(pts))
    )
    if abs(area2) <= 1e-10:
        raise InputError(f"{label} has zero polygon area")
    if (area2 > 0) != ccw:
        pts.reverse()
    return pts


def _model_unit_scale_m(model: ifcopenshell.file) -> tuple[str, float]:
    """Return (unit_name, metres_per_model_unit)."""
    try:
        scale = float(ifcopenshell.util.unit.calculate_unit_scale(model))
    except Exception:
        scale = 1.0
    try:
        unit = ifcopenshell.util.unit.get_project_unit(model, "LENGTHUNIT")
        prefix = (getattr(unit, "Prefix", None) or "") if unit is not None else ""
        uname = (getattr(unit, "Name", None) or "") if unit is not None else ""
        label = f"{prefix}{uname}".lower() or "metre"
    except Exception:
        label = "metre" if abs(scale - 1.0) < 1e-6 else "custom"
    return label, (scale if scale > 0 else 1.0)


def _input_scale_to_m(input_unit: str, model_scale_m: float) -> float:
    u = input_unit.strip().lower()
    if u in ("auto", "model", "project"):
        return model_scale_m
    if u in ("m", "meter", "meters", "metre", "metres"):
        return 1.0
    if u in ("mm", "millimeter", "millimeters", "millimetre", "millimetres"):
        return 0.001
    if u in ("ft", "foot", "feet"):
        return 0.3048
    if u in ("in", "inch", "inches"):
        return 0.0254
    raise InputError(f"unsupported input_unit {input_unit!r}; use 'auto', 'm', 'mm', 'ft', or 'in'")


def _resolve_predefined_and_object_type(
    schema_decl: Any,
    predefined_type: str | None,
    object_type: str | None,
    fallback_name: str,
) -> tuple[str | None, str | None]:
    """Ensure PredefinedType and ObjectType satisfy IFC4 EXPRESS enum and USERDEFINED rules."""
    attrs = {a.name(): a for a in schema_decl.all_attributes()}
    pt_attr = attrs.get("PredefinedType")
    has_ot = "ObjectType" in attrs
    ot_val = object_type.strip() if isinstance(object_type, str) and object_type.strip() else None
    pt_raw = predefined_type.strip() if isinstance(predefined_type, str) and predefined_type.strip() else None

    if pt_attr is None:
        if pt_raw and not ot_val and has_ot:
            ot_val = pt_raw
        return None, (ot_val if has_ot else None)

    enum_items: tuple[str, ...] = ()
    try:
        declared = pt_attr.type_of_attribute().declared_type()
        enum_items = tuple(declared.enumeration_items())
    except Exception:
        enum_items = ()

    if not pt_raw:
        return None, (ot_val if has_ot else None)

    pt_up = pt_raw.upper()
    if pt_up in enum_items:
        if pt_up == "USERDEFINED" and has_ot and not ot_val:
            ot_val = fallback_name or "CUSTOM"
        return pt_up, (ot_val if has_ot else None)
    if "USERDEFINED" in enum_items:
        if has_ot and not ot_val:
            ot_val = pt_raw
        return "USERDEFINED", (ot_val if has_ot else None)
    return None, (ot_val or pt_raw if has_ot else None)


def _extrusion_frame(axis_dir: tuple[float, float, float]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return unit (w_hat, u_hat) where w_hat is extrusion axis (+Z_local) and u_hat is horizontal width (+X_local)."""
    dx, dy, dz = axis_dir
    norm = math.sqrt(dx * dx + dy * dy + dz * dz)
    if norm <= 1e-9:
        raise InputError("segment extrusion length must be positive")
    wx, wy, wz = dx / norm, dy / norm, dz / norm
    horiz = math.hypot(wx, wy)
    if horiz > 1e-3:
        ux, uy, uz = -wy / horiz, wx / horiz, 0.0
    else:
        ux, uy, uz = 1.0, 0.0, 0.0
    return (wx, wy, wz), (ux, uy, uz)


def _segment_aabb_m(
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    width_m: float,
    height_m: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute tight world-space AABB (min_m, max_m) for an upright extruded segment."""
    dx, dy, dz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
    w_hat, u_hat = _extrusion_frame((dx, dy, dz))
    # v_hat = w_hat x u_hat
    vx = w_hat[1] * u_hat[2] - w_hat[2] * u_hat[1]
    vy = w_hat[2] * u_hat[0] - w_hat[0] * u_hat[2]
    vz = w_hat[0] * u_hat[1] - w_hat[1] * u_hat[0]
    hw, hh = 0.5 * width_m, 0.5 * height_m
    ex = abs(u_hat[0]) * hw + abs(vx) * hh
    ey = abs(u_hat[1]) * hw + abs(vy) * hh
    ez = abs(u_hat[2]) * hw + abs(vz) * hh
    lo = np.array([min(p1[0], p2[0]) - ex, min(p1[1], p2[1]) - ey, min(p1[2], p2[2]) - ez], dtype=float)
    hi = np.array([max(p1[0], p2[0]) + ex, max(p1[1], p2[1]) + ey, max(p1[2], p2[2]) + ez], dtype=float)
    return lo, hi


def _extract_existing_obstacle_boxes_m(
    model: ifcopenshell.file,
    ignore_classes: set[str],
    ignore_ids: set[str],
) -> tuple[np.ndarray, np.ndarray]:
    """Extract triangle-level AABBs in metres for existing solids so wall openings stay passable."""
    exclude = set(DEFAULT_EXCLUDE_CLASSES) | ignore_classes | {"IfcZone"}
    products = [
        p for p in model.by_type("IfcProduct")
        if p.Representation is not None
        and not p.is_a("IfcSpatialStructureElement")
        and (p.GlobalId or "") not in ignore_ids
        and not any(p.is_a(cls) for cls in exclude)
    ]
    if not products:
        return np.zeros((0, 3), dtype=float), np.zeros((0, 3), dtype=float)

    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    mins_list: list[np.ndarray] = []
    maxs_list: list[np.ndarray] = []

    with IFC_GEOM_LOCK:
        for prod in products:
            try:
                shape = ifcopenshell.geom.create_shape(settings, prod)
                verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
                faces = np.asarray(shape.geometry.faces, dtype=int).reshape(-1, 3)
            except Exception:
                continue
            if not len(verts):
                continue
            has_openings = bool(getattr(prod, "HasOpenings", None))
            if has_openings and len(faces) and len(faces) <= 4000:
                tris = verts[faces]
                mins_list.append(tris.min(axis=1))
                maxs_list.append(tris.max(axis=1))
            else:
                mins_list.append(verts.min(axis=0, keepdims=True))
                maxs_list.append(verts.max(axis=0, keepdims=True))

    if not mins_list:
        return np.zeros((0, 3), dtype=float), np.zeros((0, 3), dtype=float)
    return np.concatenate(mins_list, axis=0), np.concatenate(maxs_list, axis=0)


def _trim_target_outside_obstacles(
    prev_pt: tuple[float, float, float],
    target_pt: tuple[float, float, float],
    obs_mins: np.ndarray,
    obs_maxs: np.ndarray,
    half_w: float,
    half_h: float,
    clearance_m: float,
) -> tuple[float, float, float]:
    """If the final approach segment enters an existing obstacle (e.g. consumer rack), stop clearance_m outside it."""
    if not len(obs_mins):
        return target_pt
    p0 = np.array(prev_pt, dtype=float)
    p1 = np.array(target_pt, dtype=float)
    vec = p1 - p0
    seg_len = float(np.linalg.norm(vec))
    if seg_len <= 1e-6:
        return target_pt

    pad = np.array([half_w + clearance_m, half_w + clearance_m, half_h + clearance_m], dtype=float)
    # Candidate boxes near target_pt
    near_mask = np.all((obs_mins - pad <= p1) & (obs_maxs + pad >= p1), axis=1)
    if not np.any(near_mask):
        return target_pt

    b_lo = obs_mins[near_mask] - pad
    b_hi = obs_maxs[near_mask] + pad
    # Ray-box slab intersection t in [0, 1] along p0 + t * vec
    t_enter_min = 1.0
    inv_vec = np.where(np.abs(vec) > 1e-12, 1.0 / np.where(np.abs(vec) > 1e-12, vec, 1.0), np.inf)
    for k in range(len(b_lo)):
        lo, hi = b_lo[k], b_hi[k]
        # Skip boxes that already contain p0 so we don't collapse the whole segment
        if np.all((lo < p0) & (p0 < hi)):
            continue
        t0, t1 = 0.0, 1.0
        hit = True
        for ax in range(3):
            if abs(vec[ax]) <= 1e-12:
                if p0[ax] < lo[ax] or p0[ax] > hi[ax]:
                    hit = False
                    break
            else:
                ta = (lo[ax] - p0[ax]) * inv_vec[ax]
                tb = (hi[ax] - p0[ax]) * inv_vec[ax]
                if ta > tb:
                    ta, tb = tb, ta
                t0 = max(t0, ta)
                t1 = min(t1, tb)
                if t0 > t1:
                    hit = False
                    break
        if hit and 0.02 < t0 < t_enter_min:
            t_enter_min = t0

    if t_enter_min < 1.0 and t_enter_min * seg_len >= 0.025:
        stopped = p0 + t_enter_min * vec
        return (float(stopped[0]), float(stopped[1]), float(stopped[2]))
    return target_pt


def _compress_collinear(pts: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """Remove duplicate and collinear interior vertices along a 3D polyline."""
    dedup: list[tuple[float, float, float]] = []
    for pt in pts:
        if not dedup or math.dist(pt, dedup[-1]) > 1e-5:
            dedup.append(pt)
    if len(dedup) <= 2:
        return dedup
    out = [dedup[0]]
    for i in range(1, len(dedup) - 1):
        a, b, c = out[-1], dedup[i], dedup[i + 1]
        v1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        v2 = (c[0] - b[0], c[1] - b[1], c[2] - b[2])
        l1 = math.sqrt(v1[0] ** 2 + v1[1] ** 2 + v1[2] ** 2)
        l2 = math.sqrt(v2[0] ** 2 + v2[1] ** 2 + v2[2] ** 2)
        if l1 <= 1e-6 or l2 <= 1e-6:
            continue
        cos_a = (v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]) / (l1 * l2)
        if cos_a < 1.0 - 1e-6:
            out.append(b)
    out.append(dedup[-1])
    return out


def _build_axis_ticks(
    lo: float,
    hi: float,
    step: float,
    exact_vals: list[float],
    min_gap: float,
) -> np.ndarray:
    """Build sorted 1D grid coordinates preserving all exact terminal/trunk values plus uniform background ticks."""
    dedup_exact: list[float] = []
    for v in sorted(exact_vals):
        if not dedup_exact or abs(v - dedup_exact[-1]) >= 0.02:
            dedup_exact.append(v)
    n_unif = max(2, int(math.ceil((hi - lo) / step)) + 1)
    unif = [lo + i * step for i in range(n_unif)]
    kept = list(dedup_exact)
    for u in unif:
        if all(abs(u - e) >= min_gap for e in dedup_exact):
            kept.append(u)
    kept.sort()
    return np.array(kept, dtype=float)


def _astar_grid_tree_m(
    start_m: tuple[float, float, float],
    via_m: list[tuple[float, float, float]],
    targets_m: list[tuple[float, float, float]],
    base_obs_mins: np.ndarray,
    base_obs_maxs: np.ndarray,
    added_obs_mins: np.ndarray,
    added_obs_maxs: np.ndarray,
    *,
    half_w: float,
    half_h: float,
    clearance_m: float,
    grid_step_m: float,
    bounds_m: tuple[tuple[float, float, float], tuple[float, float, float]] | None,
    z_range_m: tuple[float, float] | None,
    trunk_z_m: float | None,
    add_drops: bool,
) -> list[dict[str, Any]]:
    """Route a clash-free 3D orthogonal trunk + multi-target branch tree in metres on a Hanan-augmented grid."""
    all_pts = [start_m, *via_m, *targets_m]
    exact_z_pts = [trunk_z_m] if trunk_z_m is not None else []
    exact_z_pts.extend(p[2] for p in all_pts)
    all_pts_z = list(exact_z_pts)
    if z_range_m is not None:
        all_pts_z.extend([z_range_m[0], z_range_m[1]])

    min_leg_xy = max(2.0 * half_w, 2.0 * half_h) * 1.15 + 0.025
    min_leg_z = max(2.0 * half_h, 2.0 * half_w) * 1.15 + 0.025
    step = max(float(grid_step_m), min_leg_xy * 1.05, 0.10)
    margin = max(1.5, step * 4.0)

    all_obs_mins = (
        np.concatenate([base_obs_mins, added_obs_mins], axis=0)
        if len(base_obs_mins) and len(added_obs_mins)
        else (base_obs_mins if len(base_obs_mins) else added_obs_mins)
    )
    all_obs_maxs = (
        np.concatenate([base_obs_maxs, added_obs_maxs], axis=0)
        if len(base_obs_maxs) and len(added_obs_maxs)
        else (base_obs_maxs if len(base_obs_maxs) else added_obs_maxs)
    )

    if bounds_m is not None:
        b_lo, b_hi = bounds_m
        xmin = min(b_lo[0], min(p[0] for p in all_pts) - step)
        ymin = min(b_lo[1], min(p[1] for p in all_pts) - step)
        zmin = min(b_lo[2], min(all_pts_z) - step)
        xmax = max(b_hi[0], max(p[0] for p in all_pts) + step)
        ymax = max(b_hi[1], max(p[1] for p in all_pts) + step)
        zmax = max(b_hi[2], max(all_pts_z) + step)
    else:
        xmin = min(p[0] for p in all_pts) - margin
        ymin = min(p[1] for p in all_pts) - margin
        zmin = min(all_pts_z) - max(0.5, step * 2.0)
        xmax = max(p[0] for p in all_pts) + margin
        ymax = max(p[1] for p in all_pts) + margin
        zmax = max(all_pts_z) + max(0.5, step * 2.0)
        if len(all_obs_mins):
            xmin = min(xmin, float(all_obs_mins[:, 0].min()) + 0.1)
            ymin = min(ymin, float(all_obs_mins[:, 1].min()) + 0.1)
            xmax = max(xmax, float(all_obs_maxs[:, 0].max()) - 0.1)
            ymax = max(ymax, float(all_obs_maxs[:, 1].max()) - 0.1)

    exact_x = [p[0] for p in all_pts]
    exact_y = [p[1] for p in all_pts]
    exact_z = list(exact_z_pts)
    xs = _build_axis_ticks(xmin, xmax, step, exact_x, min_leg_xy)
    ys = _build_axis_ticks(ymin, ymax, step, exact_y, min_leg_xy)
    zs = _build_axis_ticks(zmin, zmax, step, exact_z, min_leg_z)
    while len(xs) * len(ys) * len(zs) > MAX_GRID_CELLS:
        step *= 1.35
        xs = _build_axis_ticks(xmin, xmax, step, exact_x, min_leg_xy)
        ys = _build_axis_ticks(ymin, ymax, step, exact_y, min_leg_xy)
        zs = _build_axis_ticks(zmin, zmax, step, exact_z, min_leg_z)

    nx, ny, nz = len(xs), len(ys), len(zs)
    pad_xy = half_w + clearance_m
    pad_z = half_h + clearance_m

    def mark_grid_and_edges(
        mins_arr: np.ndarray,
        maxs_arr: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Mark blocked nodes AND blocked X/Y/Z grid edges so thin walls/slabs between ticks are never crossed."""
        nodes = np.zeros((nx, ny, nz), dtype=bool)
        ex = np.zeros((max(1, nx - 1), ny, nz), dtype=bool)
        ey = np.zeros((nx, max(1, ny - 1), nz), dtype=bool)
        ez = np.zeros((nx, ny, max(1, nz - 1)), dtype=bool)
        if not len(mins_arr):
            return nodes, ex, ey, ez
        in_dom = (
            (maxs_arr[:, 0] + pad_xy >= xs[0]) & (mins_arr[:, 0] - pad_xy <= xs[-1])
            & (maxs_arr[:, 1] + pad_xy >= ys[0]) & (mins_arr[:, 1] - pad_xy <= ys[-1])
            & (maxs_arr[:, 2] + pad_z >= zs[0]) & (mins_arr[:, 2] - pad_z <= zs[-1])
        )
        lo_a = mins_arr[in_dom]
        hi_a = maxs_arr[in_dom]
        x_lo = lo_a[:, 0] - pad_xy
        x_hi = hi_a[:, 0] + pad_xy
        y_lo = lo_a[:, 1] - pad_xy
        y_hi = hi_a[:, 1] + pad_xy
        z_lo = lo_a[:, 2] - pad_z
        z_hi = hi_a[:, 2] + pad_z

        ix0 = np.searchsorted(xs, x_lo, side="left")
        ix1 = np.searchsorted(xs, x_hi, side="right") - 1
        iy0 = np.searchsorted(ys, y_lo, side="left")
        iy1 = np.searchsorted(ys, y_hi, side="right") - 1
        iz0 = np.searchsorted(zs, z_lo, side="left")
        iz1 = np.searchsorted(zs, z_hi, side="right") - 1

        # Edge span indices: edge i connects tick i and tick i+1; overlaps [lo, hi] iff tick[i+1] >= lo and tick[i] <= hi
        ex0 = np.clip(np.searchsorted(xs[1:], x_lo, side="left"), 0, max(0, nx - 2))
        ex1 = np.clip(np.searchsorted(xs[:-1], x_hi, side="right") - 1, -1, nx - 2)
        ey0 = np.clip(np.searchsorted(ys[1:], y_lo, side="left"), 0, max(0, ny - 2))
        ey1 = np.clip(np.searchsorted(ys[:-1], y_hi, side="right") - 1, -1, ny - 2)
        ez0 = np.clip(np.searchsorted(zs[1:], z_lo, side="left"), 0, max(0, nz - 2))
        ez1 = np.clip(np.searchsorted(zs[:-1], z_hi, side="right") - 1, -1, nz - 2)

        for k in range(len(lo_a)):
            yk_ok = iy0[k] <= iy1[k]
            zk_ok = iz0[k] <= iz1[k]
            xk_ok = ix0[k] <= ix1[k]
            if xk_ok and yk_ok and zk_ok:
                nodes[ix0[k]:ix1[k] + 1, iy0[k]:iy1[k] + 1, iz0[k]:iz1[k] + 1] = True
            if nx > 1 and ex0[k] <= ex1[k] and yk_ok and zk_ok:
                ex[ex0[k]:ex1[k] + 1, iy0[k]:iy1[k] + 1, iz0[k]:iz1[k] + 1] = True
            if ny > 1 and xk_ok and ey0[k] <= ey1[k] and zk_ok:
                ey[ix0[k]:ix1[k] + 1, ey0[k]:ey1[k] + 1, iz0[k]:iz1[k] + 1] = True
            if nz > 1 and xk_ok and yk_ok and ez0[k] <= ez1[k]:
                ez[ix0[k]:ix1[k] + 1, iy0[k]:iy1[k] + 1, ez0[k]:ez1[k] + 1] = True
        return nodes, ex, ey, ez

    base_blocked, base_ex, base_ey, base_ez = mark_grid_and_edges(base_obs_mins, base_obs_maxs)
    added_blocked, added_ex, added_ey, added_ez = mark_grid_and_edges(added_obs_mins, added_obs_maxs)

    def edge_is_blocked(
        x: int, y: int, z: int, nx_i: int, ny_i: int, nz_i: int,
        ex_arr: np.ndarray, ey_arr: np.ndarray, ez_arr: np.ndarray,
    ) -> bool:
        if nx_i != x:
            return bool(ex_arr[min(x, nx_i), y, z])
        if ny_i != y:
            return bool(ey_arr[x, min(y, ny_i), z])
        return bool(ez_arr[x, y, min(z, nz_i)])

    def to_idx(pt: tuple[float, float, float]) -> tuple[int, int, int]:
        return (
            int(np.argmin(np.abs(xs - pt[0]))),
            int(np.argmin(np.abs(ys - pt[1]))),
            int(np.argmin(np.abs(zs - pt[2]))),
        )

    def to_xyz(idx: tuple[int, int, int]) -> tuple[float, float, float]:
        return (float(xs[idx[0]]), float(ys[idx[1]]), float(zs[idx[2]]))

    def pick_free_from_added(idx: tuple[int, int, int], used_tree: set[tuple[int, int, int]]) -> tuple[int, int, int]:
        """If a previously-routed service already occupies idx, shift to closest adjacent node outside obstacles."""
        ix, iy, iz = idx
        if not added_blocked[ix, iy, iz] and idx not in used_tree:
            return idx
        p0 = to_xyz(idx)
        for allow_base in (False, True):
            best: tuple[int, int, int] | None = None
            best_d = math.inf
            for rx in range(-3, 4):
                for ry in range(-3, 4):
                    for rz in range(0, 3):
                        cx, cy, cz = ix + rx, iy + ry, iz + rz
                        if not (0 <= cx < nx and 0 <= cy < ny and 0 <= cz < nz):
                            continue
                        if added_blocked[cx, cy, cz] or (cx, cy, cz) in used_tree:
                            continue
                        if not allow_base and base_blocked[cx, cy, cz]:
                            continue
                        cp = to_xyz((cx, cy, cz))
                        d = math.dist(p0, cp)
                        if d < best_d:
                            best_d = d
                            best = (cx, cy, cz)
            if best is not None:
                return best
        return idx

    z_band_vals = z_range_m
    z_pref_val = trunk_z_m if trunk_z_m is not None else (0.5 * (z_range_m[0] + z_range_m[1]) if z_range_m is not None else None)
    neighbors = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
    unblock_r_m = max(pad_xy, pad_z) + 0.12

    def segment_hits_added(a_idx: tuple[int, int, int], b_idx: tuple[int, int, int]) -> bool:
        x0, x1 = min(a_idx[0], b_idx[0]), max(a_idx[0], b_idx[0])
        y0, y1 = min(a_idx[1], b_idx[1]), max(a_idx[1], b_idx[1])
        z0, z1 = min(a_idx[2], b_idx[2]), max(a_idx[2], b_idx[2])
        return bool(np.any(added_blocked[x0:x1 + 1, y0:y1 + 1, z0:z1 + 1]))

    def astar_search(
        sources: list[tuple[int, int, int]],
        goal: tuple[int, int, int],
        forbid_nodes: set[tuple[int, int, int]],
        *,
        allow_outside_zband_xy: bool = False,
    ) -> list[tuple[int, int, int]] | None:
        gx, gy, gz = goal
        g_xyz = to_xyz(goal)
        goal_in_base = bool(base_blocked[gx, gy, gz])
        g_cost: dict[tuple[int, int, int, int], float] = {}
        parent: dict[tuple[int, int, int, int], tuple[int, int, int, int] | None] = {}
        pq: list[tuple[float, float, int, int, int, int]] = []

        blocked_src_xyzs = [to_xyz(s) for s in sources[:6] if base_blocked[s[0], s[1], s[2]]]
        for sx, sy, sz in sources:
            h = abs(g_xyz[0] - xs[sx]) + abs(g_xyz[1] - ys[sy]) + abs(g_xyz[2] - zs[sz])
            state = (sx, sy, sz, -1)
            g_cost[state] = 0.0
            parent[state] = None
            heapq.heappush(pq, (h, 0.0, sx, sy, sz, -1))

        best_goal_state: tuple[int, int, int, int] | None = None
        while pq:
            _, g, x, y, z, d_prev = heapq.heappop(pq)
            state = (x, y, z, d_prev)
            if g > g_cost.get(state, math.inf) + 1e-9:
                continue
            if (x, y, z) == goal:
                best_goal_state = state
                break
            for d_idx, (dx, dy, dz) in enumerate(neighbors):
                nx_i, ny_i, nz_i = x + dx, y + dy, z + dz
                if not (0 <= nx_i < nx and 0 <= ny_i < ny and 0 <= nz_i < nz):
                    continue
                if (nx_i, ny_i, nz_i) in forbid_nodes and (nx_i, ny_i, nz_i) != goal:
                    continue
                # Never enter or cross solids we placed earlier (added_blocked / added edges)
                if added_blocked[nx_i, ny_i, nz_i] or edge_is_blocked(x, y, z, nx_i, ny_i, nz_i, added_ex, added_ey, added_ez):
                    continue
                np_xyz = (float(xs[nx_i]), float(ys[ny_i]), float(zs[nz_i]))
                near_goal = goal_in_base and (
                    max(abs(np_xyz[0] - g_xyz[0]), abs(np_xyz[1] - g_xyz[1]), abs(np_xyz[2] - g_xyz[2])) <= unblock_r_m
                )
                near_src = bool(blocked_src_xyzs) and any(
                    max(abs(np_xyz[0] - sp[0]), abs(np_xyz[1] - sp[1]), abs(np_xyz[2] - sp[2])) <= unblock_r_m
                    for sp in blocked_src_xyzs
                )
                if (
                    base_blocked[nx_i, ny_i, nz_i]
                    or edge_is_blocked(x, y, z, nx_i, ny_i, nz_i, base_ex, base_ey, base_ez)
                ) and not (near_goal or near_src):
                    continue

                phys_step = abs(np_xyz[0] - xs[x]) + abs(np_xyz[1] - ys[y]) + abs(np_xyz[2] - zs[z])
                step_cost = phys_step
                if z_band_vals is not None and dz == 0 and not (z_band_vals[0] - 1e-4 <= np_xyz[2] <= z_band_vals[1] + 1e-4):
                    near_xy_goal = max(abs(np_xyz[0] - g_xyz[0]), abs(np_xyz[1] - g_xyz[1])) <= max(step * 1.5, unblock_r_m)
                    if not allow_outside_zband_xy and not (near_goal or near_src or near_xy_goal):
                        continue
                    step_cost += 2.5 * phys_step
                if z_pref_val is not None and dz == 0:
                    step_cost += 0.08 * abs(np_xyz[2] - z_pref_val)
                if d_prev != -1 and d_idx != d_prev:
                    step_cost += 0.75 * step

                ng = g + step_cost
                nstate = (nx_i, ny_i, nz_i, d_idx)
                if ng + 1e-9 < g_cost.get(nstate, math.inf):
                    g_cost[nstate] = ng
                    parent[nstate] = state
                    h = abs(g_xyz[0] - np_xyz[0]) + abs(g_xyz[1] - np_xyz[1]) + abs(g_xyz[2] - np_xyz[2])
                    heapq.heappush(pq, (ng + h, ng, nx_i, ny_i, nz_i, d_idx))

        if best_goal_state is None:
            return None
        path_idx: list[tuple[int, int, int]] = []
        cur: tuple[int, int, int, int] | None = best_goal_state
        while cur is not None:
            path_idx.append((cur[0], cur[1], cur[2]))
            cur = parent[cur]
        path_idx.reverse()
        return path_idx

    def route_pair_or_tree(
        sources: list[tuple[int, int, int]],
        goal: tuple[int, int, int],
        forbid_nodes: set[tuple[int, int, int]],
        label: str,
    ) -> list[tuple[int, int, int]]:
        res = astar_search(sources, goal, forbid_nodes, allow_outside_zband_xy=False)
        if res is None:
            res = astar_search(sources, goal, forbid_nodes, allow_outside_zband_xy=True)
        if res is None:
            raise InputError(
                f"auto_route could not find an obstacle-free 3D path to {label}; "
                "check coordinates, obstacle_clearance, or bounds_xyz"
            )
        return res

    chains: list[dict[str, Any]] = []
    node_owner_chain: dict[tuple[int, int, int], int] = {}
    used_tree_set: set[tuple[int, int, int]] = set()

    cur_idx = pick_free_from_added(to_idx(start_m), used_tree_set)
    trunk_grid_nodes: list[tuple[int, int, int]] = [cur_idx]
    for v_i, v_pt in enumerate(via_m):
        v_raw = to_idx((v_pt[0], v_pt[1], trunk_z_m if (trunk_z_m is not None and not add_drops) else v_pt[2]))
        v_goal = pick_free_from_added(v_raw, used_tree_set)
        leg = route_pair_or_tree([cur_idx], v_goal, set(trunk_grid_nodes), f"via_xyz[{v_i}]")
        trunk_grid_nodes.extend(leg[1:])
        cur_idx = v_goal

    remaining_targets = list(enumerate(targets_m))
    if not via_m and remaining_targets:
        remaining_targets.sort(
            key=lambda item: abs(item[1][0] - start_m[0]) + abs(item[1][1] - start_m[1]) + abs(item[1][2] - start_m[2])
        )
        t0_i, t0_pt = remaining_targets.pop(0)
        goal_pt_0 = (t0_pt[0], t0_pt[1], t0_pt[2] if add_drops else (trunk_z_m if trunk_z_m is not None else start_m[2]))
        g0_idx = pick_free_from_added(to_idx(goal_pt_0), set(trunk_grid_nodes))
        leg0 = route_pair_or_tree([cur_idx], g0_idx, set(trunk_grid_nodes), f"targets_xyz[{t0_i}]")
        trunk_grid_nodes.extend(leg0[1:])
        trunk_pts = _compress_collinear([to_xyz(n) for n in trunk_grid_nodes])
        if len(trunk_pts) >= 2:
            trunk_pts[-1] = _trim_target_outside_obstacles(
                trunk_pts[-2], trunk_pts[-1], base_obs_mins, base_obs_maxs, half_w, half_h, clearance_m,
            )
            trunk_pts = _orthogonalize_snapped_chain(trunk_pts)
    else:
        trunk_pts = _orthogonalize_snapped_chain([to_xyz(n) for n in trunk_grid_nodes])

    if len(trunk_pts) >= 2:
        chains.append({
            "points": trunk_pts,
            "is_branch_at_start": False,
            "parent_chain_idx": None,
        })
        for n in trunk_grid_nodes:
            node_owner_chain[n] = 0
            used_tree_set.add(n)

    tree_nodes: list[tuple[int, int, int]] = list(dict.fromkeys(trunk_grid_nodes))
    _ = segment_hits_added

    while remaining_targets:
        best_pos = 0
        best_dist = math.inf
        for pos, (_, t_pt) in enumerate(remaining_targets):
            d = min(
                abs(t_pt[0] - xs[tx]) + abs(t_pt[1] - ys[ty]) + abs(t_pt[2] - zs[tz])
                for tx, ty, tz in tree_nodes
            )
            if d < best_dist:
                best_dist = d
                best_pos = pos
        t_i, t_pt = remaining_targets.pop(best_pos)
        goal_exact = (
            t_pt[0],
            t_pt[1],
            t_pt[2] if add_drops else (trunk_z_m if trunk_z_m is not None else start_m[2]),
        )
        raw_g_idx = to_idx(goal_exact)
        if raw_g_idx in node_owner_chain and not added_blocked[raw_g_idx[0], raw_g_idx[1], raw_g_idx[2]]:
            continue
        goal_idx = pick_free_from_added(raw_g_idx, used_tree_set)
        if goal_idx in used_tree_set:
            continue
        g_xyz_c = to_xyz(goal_idx)
        ranked_sources = sorted(
            tree_nodes,
            key=lambda n: abs(xs[n[0]] - g_xyz_c[0]) + abs(ys[n[1]] - g_xyz_c[1]) + abs(zs[n[2]] - g_xyz_c[2]),
        )[:96]
        leg = route_pair_or_tree(ranked_sources, goal_idx, used_tree_set, f"targets_xyz[{t_i}]")
        root_node = leg[0]
        parent_chain = node_owner_chain.get(root_node, 0 if chains else None)
        branch_pts = _compress_collinear([to_xyz(n) for n in leg])
        if len(branch_pts) >= 2:
            branch_pts[-1] = _trim_target_outside_obstacles(
                branch_pts[-2], branch_pts[-1], base_obs_mins, base_obs_maxs, half_w, half_h, clearance_m,
            )
            branch_pts = _orthogonalize_snapped_chain(branch_pts)
        if len(branch_pts) >= 2:
            c_idx = len(chains)
            chains.append({
                "points": branch_pts,
                "is_branch_at_start": bool(chains),
                "parent_chain_idx": parent_chain,
            })
            for n in leg[1:]:
                if n not in node_owner_chain:
                    node_owner_chain[n] = c_idx
                    used_tree_set.add(n)
                    tree_nodes.append(n)

    return chains


def _orthogonalize_snapped_chain(pts: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """Ensure off-grid start/end coordinates join adjacent grid nodes via orthogonal jogs rather than diagonals."""
    raw = _compress_collinear(pts)
    if len(raw) < 2:
        return raw
    out: list[tuple[float, float, float]] = [raw[0]]
    for nxt in raw[1:]:
        cur = out[-1]
        diffs = [abs(nxt[k] - cur[k]) > 1e-4 for k in range(3)]
        if sum(diffs) <= 1:
            out.append(nxt)
        else:
            # Break into orthogonal steps (X, then Y, then Z so vertical drop happens last)
            p_x = (nxt[0], cur[1], cur[2])
            if math.dist(p_x, cur) > 1e-4:
                out.append(p_x)
                cur = p_x
            p_xy = (cur[0], nxt[1], cur[2])
            if math.dist(p_xy, cur) > 1e-4:
                out.append(p_xy)
                cur = p_xy
            if math.dist(nxt, cur) > 1e-4:
                out.append(nxt)
    return _compress_collinear(out)


def _cross_half_extent(
    seg_dir: tuple[float, float, float],
    width_m: float,
    height_m: float,
    query_dir: tuple[float, float, float],
) -> float:
    """Exact cross-sectional half-extent of an upright segment along query_dir."""
    w_hat, u_hat = _extrusion_frame(seg_dir)
    vx = w_hat[1] * u_hat[2] - w_hat[2] * u_hat[1]
    vy = w_hat[2] * u_hat[0] - w_hat[0] * u_hat[2]
    vz = w_hat[0] * u_hat[1] - w_hat[1] * u_hat[0]
    qx, qy, qz = query_dir
    dot_u = abs(u_hat[0] * qx + u_hat[1] * qy + u_hat[2] * qz)
    dot_v = abs(vx * qx + vy * qy + vz * qz)
    return 0.5 * width_m * dot_u + 0.5 * height_m * dot_v


def _point_to_seg_dist_m(
    pt: np.ndarray,
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
) -> float:
    a = np.array(p1, dtype=float)
    b = np.array(p2, dtype=float)
    ab = b - a
    denom = float(np.dot(ab, ab))
    if denom <= 1e-12:
        return float(np.linalg.norm(pt - a))
    t = max(0.0, min(1.0, float(np.dot(pt - a, ab)) / denom))
    return float(np.linalg.norm(pt - (a + t * ab)))


def _resolve_chain_primitives_m(
    points_m: list[tuple[float, float, float]],
    *,
    is_branch_at_start: bool,
    parent_dir_at_start: tuple[float, float, float] | None = None,
    profile_shape: str,
    width_m: float,
    height_m: float,
    insert_fittings: bool,
    joint_gap_m: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert a 3D centerline polyline in metres into non-overlapping trimmed segments and corner fittings."""
    pts = _compress_collinear(points_m)
    if len(pts) < 2:
        return [], []

    n_seg = len(pts) - 1
    dirs: list[tuple[float, float, float]] = []
    lengths: list[float] = []
    for i in range(n_seg):
        dx = pts[i + 1][0] - pts[i][0]
        dy = pts[i + 1][1] - pts[i][1]
        dz = pts[i + 1][2] - pts[i][2]
        seg_l = math.sqrt(dx * dx + dy * dy + dz * dz)
        lengths.append(seg_l)
        dirs.append((dx / seg_l, dy / seg_l, dz / seg_l) if seg_l > 1e-9 else (1.0, 0.0, 0.0))

    half_max = 0.5 * max(width_m, height_m)
    trim_start = [0.0] * n_seg
    trim_end = [0.0] * n_seg
    fittings: list[dict[str, Any]] = []

    if is_branch_at_start:
        # Trim branch start outside parent trunk wall using exact cross-section half-extent
        d0 = dirs[0]
        if parent_dir_at_start is not None:
            perp_r = _cross_half_extent(parent_dir_at_start, width_m, height_m, d0)
        else:
            perp_r = half_max
        trim_start[0] = min(perp_r + joint_gap_m, 0.42 * lengths[0])

    for v_idx in range(1, len(pts) - 1):
        d_in = dirs[v_idx - 1]
        d_out = dirs[v_idx]
        cos_th = max(-1.0, min(1.0, d_in[0] * d_out[0] + d_in[1] * d_out[1] + d_in[2] * d_out[2]))
        theta = math.acos(cos_th)
        if theta <= 1e-3:
            continue
        tan_half = math.tan(min(theta, math.radians(150.0)) * 0.5)
        v_pt = pts[v_idx]

        if insert_fittings:
            t_req = max(half_max, half_max * tan_half) + joint_gap_m
            max_allow = 0.42 * min(lengths[v_idx - 1], lengths[v_idx])
            if t_req <= max_allow:
                trim_end[v_idx - 1] = max(trim_end[v_idx - 1], t_req)
                trim_start[v_idx] = max(trim_start[v_idx], t_req)
                is_vert_turn = abs(d_in[2]) > 0.5 or abs(d_out[2]) > 0.5
                fit_h = 2.0 * half_max if is_vert_turn else height_m
                fittings.append({
                    "after_seg_idx": v_idx - 1,
                    "center_m": v_pt,
                    "shape": "cylinder" if (profile_shape == "circle" and not is_vert_turn) else "box",
                    "width_m": 2.0 * half_max,
                    "depth_m": 2.0 * half_max,
                    "height_m": fit_h,
                })
                continue

        # Fittingless corner: L-butt for ~90 deg turns (zero overlap, joint_gap_m gap), symmetric miter trim otherwise
        is_ortho_90 = abs(cos_th) <= 0.08
        r_in_ext = _cross_half_extent(d_out, width_m, height_m, d_in)
        r_out_trim = _cross_half_extent(d_in, width_m, height_m, d_out)
        if is_ortho_90 and (lengths[v_idx] > (r_out_trim + joint_gap_m) * 2.2):
            trim_end[v_idx - 1] = -min(r_in_ext, 0.25 * lengths[v_idx - 1])
            trim_start[v_idx] = r_out_trim + joint_gap_m
        else:
            t_sym = min(half_max * tan_half + 0.5 * joint_gap_m, 0.42 * min(lengths[v_idx - 1], lengths[v_idx]))
            trim_end[v_idx - 1] = max(trim_end[v_idx - 1], t_sym)
            trim_start[v_idx] = max(trim_start[v_idx], t_sym)

    segments: list[dict[str, Any]] = []
    for i in range(n_seg):
        eff_len = lengths[i] - trim_start[i] - trim_end[i]
        if eff_len <= 1e-4:
            continue
        dx, dy, dz = dirs[i]
        p1 = (
            pts[i][0] + dx * trim_start[i],
            pts[i][1] + dy * trim_start[i],
            pts[i][2] + dz * trim_start[i],
        )
        p2 = (
            pts[i + 1][0] - dx * trim_end[i],
            pts[i + 1][1] - dy * trim_end[i],
            pts[i + 1][2] - dz * trim_end[i],
        )
        segments.append({
            "orig_seg_idx": i,
            "p1_m": p1,
            "p2_m": p2,
            "length_m": eff_len,
        })
    return segments, fittings


def _generate_supports_m(
    segments: list[dict[str, Any]],
    *,
    width_m: float,
    height_m: float,
    sup_cfg: dict[str, Any],
    in_to_m: float,
    joint_gap_m: float,
    clearance_m: float,
    obs_mins: np.ndarray,
    obs_maxs: np.ndarray,
) -> list[dict[str, Any]]:
    """Generate non-clashing periodic vertical support/hanger rods along horizontal route segments."""
    spacing_m = float(number(sup_cfg.get("spacing"), "supports.spacing")) * in_to_m
    if spacing_m <= 0.05:
        raise InputError("supports.spacing must be >= 0.05 m")
    anchor_z_m = float(signed_number(sup_cfg.get("anchor_z"), "supports.anchor_z")) * in_to_m
    rod_d_m = float(number(sup_cfg.get("diameter", 0.02 / in_to_m), "supports.diameter")) * in_to_m
    rod_d_m = max(rod_d_m, 0.006)
    ifc_cls = text(sup_cfg.get("ifc_class", "IfcDiscreteAccessory"), "supports.ifc_class")
    prefix = text(sup_cfg.get("name_prefix", "HGR"), "supports.name_prefix")

    supports: list[dict[str, Any]] = []
    half_h = 0.5 * height_m
    end_margin = max(0.25, 0.6 * width_m)
    anchor_gap = max(clearance_m, joint_gap_m, 0.005)
    rod_r = 0.5 * rod_d_m

    for seg in segments:
        p1, p2 = seg["p1_m"], seg["p2_m"]
        seg_l = seg["length_m"]
        dz = abs(p2[2] - p1[2])
        if seg_l < max(0.6 * spacing_m, 2.0 * end_margin) or dz > 0.25 * seg_l:
            continue
        usable = seg_l - 2.0 * end_margin
        n_sup = max(1, int(math.floor(usable / spacing_m)) + 1)
        step_s = usable / max(n_sup, 1)
        ux = (p2[0] - p1[0]) / seg_l
        uy = (p2[1] - p1[1]) / seg_l
        uz = (p2[2] - p1[2]) / seg_l

        for k in range(n_sup):
            s_base = end_margin + (0.5 * usable if n_sup == 1 else k * (usable / (n_sup - 1)))
            placed = False
            for nudge in (0.0, 0.18, -0.18):
                s = s_base + nudge
                if s < end_margin * 0.5 or s > seg_l - end_margin * 0.5:
                    continue
                cx = p1[0] + ux * s
                cy = p1[1] + uy * s
                cz = p1[2] + uz * s
                if anchor_z_m > cz:
                    z0 = cz + half_h + max(joint_gap_m, 0.002)
                    z1 = anchor_z_m - anchor_gap
                else:
                    z0 = anchor_z_m + anchor_gap
                    z1 = cz - half_h - max(joint_gap_m, 0.002)
                if z1 - z0 <= 0.02:
                    continue
                if len(obs_mins):
                    lo = np.array([cx - rod_r - 0.005, cy - rod_r - 0.005, z0], dtype=float)
                    hi = np.array([cx + rod_r + 0.005, cy + rod_r + 0.005, z1], dtype=float)
                    clash = np.any(np.all((obs_mins <= hi) & (obs_maxs >= lo), axis=1))
                    if clash:
                        continue
                supports.append({
                    "ifc_class": ifc_cls,
                    "name": f"{prefix}-{len(supports) + 1:03d}",
                    "p1_m": (cx, cy, z0),
                    "p2_m": (cx, cy, z1),
                    "diameter_m": rod_d_m,
                })
                placed = True
                break
            _ = (placed, step_s)
    return supports


class _IfcAuthorContext:
    """Shared low-level entity author for both direct IFC generation and standalone script parity."""

    def __init__(self, model: ifcopenshell.file, spec: dict[str, Any], *, is_base_model: bool) -> None:
        self.model = model
        self.schema_name = str(model.schema)
        self.schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(self.schema_name)
        self.owner_history = (
            model.by_type("IfcOwnerHistory")[0]
            if self.schema_name == "IFC2X3" and model.by_type("IfcOwnerHistory")
            else None
        )

        if not is_base_model:
            unit_choice = str(spec.get("length_unit", "METRE")).strip().upper()
            if unit_choice in ("MM", "MILLIMETRE", "MILLIMETER", "MILLIMETRES", "MILLIMETERS"):
                si_unit = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE")
            elif unit_choice in ("M", "METRE", "METER", "METRES", "METERS"):
                si_unit = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
            else:
                raise InputError(f"unsupported length_unit {unit_choice!r}; use 'METRE' or 'MILLIMETRE'")
            proj = model.create_entity(
                "IfcProject",
                GlobalId=ifcopenshell.guid.new(),
                Name=str(spec.get("project_name", "Project")),
                UnitsInContext=model.create_entity("IfcUnitAssignment", Units=[si_unit]),
            )
        else:
            projects = model.by_type("IfcProject")
            if not projects:
                raise InputError("base_ifc_path contains no IfcProject")
            proj = projects[0]

        self.project = proj
        self.unit_label, self.model_scale_m = _model_unit_scale_m(model)

        # Shared canonical axes & representation subcontext
        self.origin3 = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
        self.dir_z3 = model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
        self.dir_x3 = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
        self.wcs3 = model.create_entity("IfcAxis2Placement3D", Location=self.origin3, Axis=self.dir_z3, RefDirection=self.dir_x3)
        self.origin2 = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0))
        self.dir_x2 = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0))
        self.wcs2 = model.create_entity("IfcAxis2Placement2D", Location=self.origin2, RefDirection=self.dir_x2)

        self.body_ctx = self._ensure_body_context()
        self.containers_by_name: dict[str, Any] = {}
        self.containment_rels: dict[int, Any] = {}
        self.systems_by_name: dict[str, Any] = {}
        self.system_rels: dict[int, Any] = {}
        self._init_spatial_hierarchy(spec)

    def _ensure_body_context(self) -> Any:
        for sub in self.model.by_type("IfcGeometricRepresentationSubContext"):
            if (getattr(sub, "ContextIdentifier", "") or "").lower() == "body":
                return sub
        model_ctx = None
        for ctx in self.model.by_type("IfcGeometricRepresentationContext"):
            if not ctx.is_a("IfcGeometricRepresentationSubContext") and getattr(ctx, "CoordinateSpaceDimension", 3) == 3:
                model_ctx = ctx
                break
        if model_ctx is None:
            model_ctx = self.model.create_entity(
                "IfcGeometricRepresentationContext",
                ContextIdentifier="Model",
                ContextType="Model",
                CoordinateSpaceDimension=3,
                Precision=1e-5,
                WorldCoordinateSystem=self.wcs3,
            )
            existing = list(getattr(self.project, "RepresentationContexts", None) or ())
            self.project.RepresentationContexts = [*existing, model_ctx]
        return self.model.create_entity(
            "IfcGeometricRepresentationSubContext",
            ContextIdentifier="Body",
            ContextType="Model",
            ParentContext=model_ctx,
            TargetView="MODEL_VIEW",
        )

    def _make_root_kwargs(self, name: str, description: str | None = None) -> dict[str, Any]:
        kw: dict[str, Any] = {"GlobalId": ifcopenshell.guid.new(), "Name": name}
        if description:
            kw["Description"] = description
        if self.owner_history is not None:
            kw["OwnerHistory"] = self.owner_history
        return kw

    def _init_spatial_hierarchy(self, spec: dict[str, Any]) -> None:
        m = self.model
        sites = list(m.by_type("IfcSite"))
        if not sites:
            site = m.create_entity(
                "IfcSite",
                **self._make_root_kwargs(str(spec.get("site_name", "Site"))),
                ObjectPlacement=m.create_entity("IfcLocalPlacement", RelativePlacement=self.wcs3),
                CompositionType="ELEMENT",
            )
            m.create_entity("IfcRelAggregates", **self._make_root_kwargs("ProjectToSite"), RelatingObject=self.project, RelatedObjects=[site])
            sites = [site]
        self.default_site = sites[0]

        buildings = list(m.by_type("IfcBuilding"))
        if not buildings:
            bldg = m.create_entity(
                "IfcBuilding",
                **self._make_root_kwargs(str(spec.get("building_name", "Building"))),
                ObjectPlacement=m.create_entity(
                    "IfcLocalPlacement", PlacementRelTo=self.default_site.ObjectPlacement, RelativePlacement=self.wcs3
                ),
                CompositionType="ELEMENT",
            )
            m.create_entity("IfcRelAggregates", **self._make_root_kwargs("SiteToBuilding"), RelatingObject=self.default_site, RelatedObjects=[bldg])
            buildings = [bldg]
        self.default_building = buildings[0]

        storeys = list(m.by_type("IfcBuildingStorey"))
        raw_storeys = spec.get("storeys")
        in_to_m = _input_scale_to_m(str(spec.get("input_unit", "auto")), self.model_scale_m)
        if raw_storeys is not None:
            existing_names = {(s.Name or "").strip().lower(): s for s in storeys}
            new_storeys: list[Any] = []
            for idx, item in enumerate(sequence(raw_storeys, "storeys")):
                st_map = mapping(item, f"storeys[{idx}]")
                st_name = text(st_map.get("name", f"Level {idx + 1}"), f"storeys[{idx}].name")
                elev_m = float(signed_number(st_map.get("elevation", 0.0), f"storeys[{idx}].elevation")) * in_to_m
                elev_u = elev_m / self.model_scale_m
                if st_name.lower() in existing_names:
                    continue
                st_pl = m.create_entity(
                    "IfcLocalPlacement",
                    PlacementRelTo=self.default_building.ObjectPlacement,
                    RelativePlacement=m.create_entity(
                        "IfcAxis2Placement3D",
                        Location=m.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, float(elev_u))),
                        Axis=self.dir_z3,
                        RefDirection=self.dir_x3,
                    ),
                )
                st = m.create_entity(
                    "IfcBuildingStorey",
                    **self._make_root_kwargs(st_name),
                    ObjectPlacement=st_pl,
                    CompositionType="ELEMENT",
                    Elevation=float(elev_u),
                )
                new_storeys.append(st)
                storeys.append(st)
            if new_storeys:
                m.create_entity(
                    "IfcRelAggregates",
                    **self._make_root_kwargs("BuildingToStoreys"),
                    RelatingObject=self.default_building,
                    RelatedObjects=new_storeys,
                )
        elif not storeys:
            st = m.create_entity(
                "IfcBuildingStorey",
                **self._make_root_kwargs(str(spec.get("storey_name", "Level 1"))),
                ObjectPlacement=m.create_entity(
                    "IfcLocalPlacement", PlacementRelTo=self.default_building.ObjectPlacement, RelativePlacement=self.wcs3
                ),
                CompositionType="ELEMENT",
                Elevation=0.0,
            )
            m.create_entity("IfcRelAggregates", **self._make_root_kwargs("BuildingToStorey"), RelatingObject=self.default_building, RelatedObjects=[st])
            storeys = [st]

        self.default_storey = storeys[0]
        for sp in [*sites, *buildings, *storeys, *m.by_type("IfcSpace")]:
            if sp.Name:
                self.containers_by_name[sp.Name.strip().lower()] = sp
            self.containers_by_name[sp.is_a().lower()] = sp
        for rel in m.by_type("IfcRelContainedInSpatialStructure"):
            st_ent = getattr(rel, "RelatingStructure", None)
            if st_ent is not None and st_ent.id() not in self.containment_rels:
                self.containment_rels[st_ent.id()] = rel
        for grp in m.by_type("IfcSystem"):
            if grp.Name:
                self.systems_by_name[grp.Name.strip().lower()] = grp
        for rel in m.by_type("IfcRelAssignsToGroup"):
            grp = getattr(rel, "RelatingGroup", None)
            if grp is not None and grp.is_a("IfcSystem") and grp.id() not in self.system_rels:
                self.system_rels[grp.id()] = rel

    def resolve_container(self, name: str | None) -> Any:
        if not name:
            return self.default_storey
        key = name.strip().lower()
        if key in self.containers_by_name:
            return self.containers_by_name[key]
        if key in ("site", "ifcsite"):
            return self.default_site
        if key in ("building", "ifcbuilding"):
            return self.default_building
        if key in ("storey", "level", "ifcbuildingstorey"):
            return self.default_storey
        raise InputError(f"unknown spatial container {name!r}; available: {sorted(self.containers_by_name)}")

    def world_placement(
        self,
        origin_m: tuple[float, float, float],
        axis_z: tuple[float, float, float],
        ref_x: tuple[float, float, float],
        container: Any | None,
    ) -> Any:
        """Create IfcLocalPlacement in container's frame that resolves exactly to world (origin_m, axis_z, ref_x)."""
        s = self.model_scale_m
        z_v = np.array(axis_z, dtype=float)
        z_v /= np.linalg.norm(z_v)
        x_v = np.array(ref_x, dtype=float)
        x_v = x_v - np.dot(x_v, z_v) * z_v
        x_v /= np.linalg.norm(x_v)
        y_v = np.cross(z_v, x_v)

        mw = np.eye(4, dtype=float)
        mw[:3, 0] = x_v
        mw[:3, 1] = y_v
        mw[:3, 2] = z_v
        mw[:3, 3] = np.array([origin_m[0] / s, origin_m[1] / s, origin_m[2] / s], dtype=float)

        rel_to = getattr(container, "ObjectPlacement", None) if container is not None else None
        if rel_to is not None:
            mc = ifcopenshell.util.placement.get_local_placement(rel_to)
            ml = np.linalg.inv(mc) @ mw
        else:
            ml = mw

        loc = tuple(float(v) for v in ml[:3, 3])
        lz = tuple(float(v) for v in ml[:3, 2] / np.linalg.norm(ml[:3, 2]))
        lx = tuple(float(v) for v in ml[:3, 0] / np.linalg.norm(ml[:3, 0]))
        ax3 = self.model.create_entity(
            "IfcAxis2Placement3D",
            Location=self.model.create_entity("IfcCartesianPoint", Coordinates=loc),
            Axis=self.model.create_entity("IfcDirection", DirectionRatios=lz),
            RefDirection=self.model.create_entity("IfcDirection", DirectionRatios=lx),
        )
        return self.model.create_entity("IfcLocalPlacement", PlacementRelTo=rel_to, RelativePlacement=ax3)

    def make_swept_rep(self, profile: Any, depth_m: float) -> Any:
        depth_u = float(depth_m / self.model_scale_m)
        if depth_u <= 0:
            raise InputError("extrusion depth must be positive")
        solid = self.model.create_entity(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=self.wcs3,
            ExtrudedDirection=self.dir_z3,
            Depth=depth_u,
        )
        shape = self.model.create_entity(
            "IfcShapeRepresentation",
            ContextOfItems=self.body_ctx,
            RepresentationIdentifier="Body",
            RepresentationType="SweptSolid",
            Items=[solid],
        )
        return self.model.create_entity("IfcProductDefinitionShape", Representations=[shape])

    def rect_profile(self, width_m: float, height_m: float) -> Any:
        s = self.model_scale_m
        return self.model.create_entity(
            "IfcRectangleProfileDef",
            ProfileType="AREA",
            Position=self.wcs2,
            XDim=float(width_m / s),
            YDim=float(height_m / s),
        )

    def circle_profile(self, radius_m: float) -> Any:
        s = self.model_scale_m
        return self.model.create_entity(
            "IfcCircleProfileDef",
            ProfileType="AREA",
            Position=self.wcs2,
            Radius=float(radius_m / s),
        )

    def poly_profile(self, outer_m: list[tuple[float, float]], holes_m: list[list[tuple[float, float]]]) -> Any:
        s = self.model_scale_m

        def make_closed_polyline(ring: list[tuple[float, float]]) -> Any:
            pts = [self.model.create_entity("IfcCartesianPoint", Coordinates=(float(x / s), float(y / s))) for x, y in ring]
            pts.append(pts[0])
            return self.model.create_entity("IfcPolyline", Points=pts)

        outer_curve = make_closed_polyline(outer_m)
        if holes_m:
            inner_curves = [make_closed_polyline(h) for h in holes_m]
            return self.model.create_entity(
                "IfcArbitraryProfileDefWithVoids",
                ProfileType="AREA",
                OuterCurve=outer_curve,
                InnerCurves=inner_curves,
            )
        return self.model.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=outer_curve)

    def contain(self, element: Any, container: Any) -> None:
        cid = container.id()
        rel = self.containment_rels.get(cid)
        if rel is None:
            rel = self.model.create_entity(
                "IfcRelContainedInSpatialStructure",
                **self._make_root_kwargs(f"Contain_{container.Name or cid}"),
                RelatingStructure=container,
                RelatedElements=[element],
            )
            self.containment_rels[cid] = rel
        else:
            existing = list(getattr(rel, "RelatedElements", None) or ())
            rel.RelatedElements = [*existing, element]

    def assign_system(self, element: Any, system_name: str) -> None:
        key = system_name.strip().lower()
        if not key:
            return
        grp = self.systems_by_name.get(key)
        if grp is None:
            grp = self.model.create_entity("IfcSystem", **self._make_root_kwargs(system_name.strip()))
            self.systems_by_name[key] = grp
        gid = grp.id()
        rel = self.system_rels.get(gid)
        if rel is None:
            rel = self.model.create_entity(
                "IfcRelAssignsToGroup",
                **self._make_root_kwargs(f"System_{grp.Name}"),
                RelatingGroup=grp,
                RelatedObjects=[element],
            )
            self.system_rels[gid] = rel
        else:
            existing = list(getattr(rel, "RelatedObjects", None) or ())
            rel.RelatedObjects = [*existing, element]

    def attach_psets(self, product: Any, psets: dict[str, Any] | None) -> None:
        if not psets:
            return
        for pset_name, raw_props in mapping(psets, "psets").items():
            props_map = mapping(raw_props, f"psets.{pset_name}")
            pvals: list[Any] = []
            for k, v in props_map.items():
                if v is None:
                    continue
                if isinstance(v, bool):
                    wrapped = self.model.create_entity("IfcBoolean", v)
                elif isinstance(v, int):
                    wrapped = self.model.create_entity("IfcInteger", v)
                elif isinstance(v, float):
                    if not math.isfinite(v):
                        raise InputError(f"non-finite property value in {pset_name}.{k}")
                    wrapped = self.model.create_entity("IfcReal", v)
                else:
                    wrapped = self.model.create_entity("IfcLabel", str(v))
                pvals.append(self.model.create_entity("IfcPropertySingleValue", Name=str(k), NominalValue=wrapped))
            if pvals:
                pset = self.model.create_entity(
                    "IfcPropertySet",
                    **self._make_root_kwargs(str(pset_name)),
                    HasProperties=pvals,
                )
                self.model.create_entity(
                    "IfcRelDefinesByProperties",
                    **self._make_root_kwargs(f"Rel_{pset_name}"),
                    RelatedObjects=[product],
                    RelatingPropertyDefinition=pset,
                )

    def connect_elements(self, el_a: Any, el_b: Any) -> None:
        if el_a is None or el_b is None or el_a.id() == el_b.id():
            return
        self.model.create_entity(
            "IfcRelConnectsElements",
            **self._make_root_kwargs("FlowJoint"),
            RelatingElement=el_a,
            RelatedElement=el_b,
        )

    def create_physical_or_spatial(
        self,
        *,
        ifc_class: str,
        name: str,
        description: str | None,
        object_type: str | None,
        predefined_type: str | None,
        tag: str | None,
        origin_m: tuple[float, float, float],
        axis_z: tuple[float, float, float],
        ref_x: tuple[float, float, float],
        rep: Any,
        container_name: str | None,
        system_name: str | None,
        psets: dict[str, Any] | None,
    ) -> Any:
        try:
            decl = self.schema.declaration_by_name(ifc_class)
        except RuntimeError as exc:
            raise InputError(
                f"unknown {self.schema_name} class {ifc_class!r} (for bollards/pads/equipment use e.g. "
                "'IfcDiscreteAccessory', 'IfcBuildingElementProxy', 'IfcCivilElement', 'IfcGeographicElement')"
            ) from exc

        attrs = {a.name() for a in decl.all_attributes()}
        is_spatial = any(
            ifc_class == sp_cls or decl.name() == sp_cls
            for sp_cls in ("IfcSite", "IfcBuilding", "IfcBuildingStorey", "IfcSpace")
        )
        # Reuse existing unrepresented default Building/Site if name matches or single building massing is requested
        if ifc_class == "IfcBuilding" and self.default_building.Representation is None and (
            not self.default_building.Name
            or self.default_building.Name in ("Building", name)
        ):
            target_b = self.default_building
            old_b_pl = getattr(target_b, "ObjectPlacement", None)
            dependents: list[tuple[Any, np.ndarray]] = []
            if old_b_pl is not None:
                for cand in self.model.by_type("IfcProduct"):
                    if cand == target_b:
                        continue
                    cpl = getattr(cand, "ObjectPlacement", None)
                    if cpl is not None and getattr(cpl, "PlacementRelTo", None) == old_b_pl:
                        dependents.append((cand, ifcopenshell.util.placement.get_local_placement(cpl)))
            target_b.Name = name
            if description:
                target_b.Description = description
            new_b_pl = self.world_placement(origin_m, axis_z, ref_x, self.default_site)
            target_b.ObjectPlacement = new_b_pl
            target_b.Representation = rep
            if dependents:
                mb_inv = np.linalg.inv(ifcopenshell.util.placement.get_local_placement(new_b_pl))
                for dep_ent, mw_dep in dependents:
                    ml_dep = mb_inv @ mw_dep
                    loc_d = tuple(float(v) for v in ml_dep[:3, 3])
                    lz_d = tuple(float(v) for v in ml_dep[:3, 2] / np.linalg.norm(ml_dep[:3, 2]))
                    lx_d = tuple(float(v) for v in ml_dep[:3, 0] / np.linalg.norm(ml_dep[:3, 0]))
                    dep_ent.ObjectPlacement.PlacementRelTo = new_b_pl
                    dep_ent.ObjectPlacement.RelativePlacement = self.model.create_entity(
                        "IfcAxis2Placement3D",
                        Location=self.model.create_entity("IfcCartesianPoint", Coordinates=loc_d),
                        Axis=self.model.create_entity("IfcDirection", DirectionRatios=lz_d),
                        RefDirection=self.model.create_entity("IfcDirection", DirectionRatios=lx_d),
                    )
            self.containers_by_name[name.strip().lower()] = target_b
            self.attach_psets(target_b, psets)
            return target_b

        parent_container = (
            self.default_site if ifc_class == "IfcBuilding"
            else (self.project if ifc_class == "IfcSite" else self.resolve_container(container_name))
        )
        placement = self.world_placement(
            origin_m,
            axis_z,
            ref_x,
            None if parent_container == self.project else parent_container,
        )
        pt_val, ot_val = _resolve_predefined_and_object_type(decl, predefined_type, object_type, name)
        kw = self._make_root_kwargs(name, description)
        kw["ObjectPlacement"] = placement
        kw["Representation"] = rep
        if ot_val is not None and "ObjectType" in attrs:
            kw["ObjectType"] = ot_val
        if pt_val is not None and "PredefinedType" in attrs:
            kw["PredefinedType"] = pt_val
        if tag is not None and "Tag" in attrs:
            kw["Tag"] = str(tag)
        if "CompositionType" in attrs:
            kw["CompositionType"] = "ELEMENT"

        entity = self.model.create_entity(ifc_class, **kw)
        if is_spatial:
            self.model.create_entity(
                "IfcRelAggregates",
                **self._make_root_kwargs(f"Agg_{name}"),
                RelatingObject=parent_container,
                RelatedObjects=[entity],
            )
            self.containers_by_name[name.strip().lower()] = entity
        else:
            self.contain(entity, parent_container)
        if system_name:
            self.assign_system(entity, system_name)
        self.attach_psets(entity, psets)
        return entity


def _emit_standalone_script(
    resolved_records: list[dict[str, Any]],
    connections: list[tuple[int, int]],
    spec_meta: dict[str, Any],
    base_ifc_path: str | None,
    default_output_ifc_path: str,
) -> str:
    """Emit a self-contained Python 3 ifcopenshell script reproducing the exact validated IFC model."""
    payload = {
        "meta": spec_meta,
        "base_ifc_path": base_ifc_path,
        "default_output_ifc_path": default_output_ifc_path,
        "records": resolved_records,
        "connections": connections,
    }
    payload_json = json.dumps(payload, indent=2, sort_keys=False)
    return (
        '#!/usr/bin/env python3\n'
        '"""Standalone clash-free IFC4 generator script produced by build_ifc_model."""\n\n'
        'from __future__ import annotations\n\n'
        'import json\n'
        'import math\n'
        'from pathlib import Path\n'
        'import sys\n\n'
        'import ifcopenshell\n'
        'import ifcopenshell.util.placement\n'
        'import ifcopenshell.util.unit\n'
        'import numpy as np\n\n'
        f'PLAN = json.loads({payload_json!r})\n\n\n'
        'def _load_base_or_new() -> tuple[ifcopenshell.file, bool]:\n'
        '    base_rel = PLAN.get("base_ifc_path")\n'
        '    if not base_rel:\n'
        '        return ifcopenshell.file(schema="IFC4"), False\n'
        '    candidates = [Path(base_rel)]\n'
        '    if len(sys.argv) >= 3:\n'
        '        candidates.insert(0, Path(sys.argv[2]))\n'
        '    p_base = Path(base_rel)\n'
        '    if not p_base.is_absolute():\n'
        '        candidates.extend([\n'
        '            Path.cwd() / p_base,\n'
        '            Path(__file__).resolve().parent.parent / p_base,\n'
        '            Path("/filesystem") / p_base,\n'
        '        ])\n'
        '    for cand in candidates:\n'
        '        if cand.is_file():\n'
        '            return ifcopenshell.open(str(cand)), True\n'
        '    matches = list(Path.cwd().rglob(p_base.name))\n'
        '    if matches:\n'
        '        return ifcopenshell.open(str(matches[0])), True\n'
        '    raise FileNotFoundError(f"Starter IFC not found: {base_rel}")\n\n\n'
        'def build(out_path: str) -> None:\n'
        '    m, is_base = _load_base_or_new()\n'
        '    meta = PLAN["meta"]\n'
        '    schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(str(m.schema))\n'
        '    owner = m.by_type("IfcOwnerHistory")[0] if str(m.schema) == "IFC2X3" and m.by_type("IfcOwnerHistory") else None\n'
        '    def rkw(name: str, desc: str | None = None) -> dict:\n'
        '        d = {"GlobalId": ifcopenshell.guid.new(), "Name": name}\n'
        '        if desc: d["Description"] = desc\n'
        '        if owner is not None: d["OwnerHistory"] = owner\n'
        '        return d\n'
        '    if not is_base:\n'
        '        u_choice = meta.get("length_unit", "METRE").upper()\n'
        '        si = m.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE") if "MILLI" in u_choice or u_choice == "MM" else m.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")\n'
        '        proj = m.create_entity("IfcProject", **rkw(meta.get("project_name", "Project")), UnitsInContext=m.create_entity("IfcUnitAssignment", Units=[si]))\n'
        '    else:\n'
        '        proj = m.by_type("IfcProject")[0]\n'
        '    s = float(ifcopenshell.util.unit.calculate_unit_scale(m)) or 1.0\n'
        '    o3 = m.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))\n'
        '    z3 = m.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))\n'
        '    x3 = m.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))\n'
        '    w3 = m.create_entity("IfcAxis2Placement3D", Location=o3, Axis=z3, RefDirection=x3)\n'
        '    w2 = m.create_entity("IfcAxis2Placement2D", Location=m.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0)), RefDirection=m.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0)))\n'
        '    body = next((c for c in m.by_type("IfcGeometricRepresentationSubContext") if (c.ContextIdentifier or "").lower() == "body"), None)\n'
        '    if body is None:\n'
        '        mctx = next((c for c in m.by_type("IfcGeometricRepresentationContext") if not c.is_a("IfcGeometricRepresentationSubContext")), None)\n'
        '        if mctx is None:\n'
        '            mctx = m.create_entity("IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model", CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=w3)\n'
        '            proj.RepresentationContexts = [*(proj.RepresentationContexts or ()), mctx]\n'
        '        body = m.create_entity("IfcGeometricRepresentationSubContext", ContextIdentifier="Body", ContextType="Model", ParentContext=mctx, TargetView="MODEL_VIEW")\n'
        '    sites = list(m.by_type("IfcSite"))\n'
        '    if not sites:\n'
        '        st0 = m.create_entity("IfcSite", **rkw(meta.get("site_name", "Site")), ObjectPlacement=m.create_entity("IfcLocalPlacement", RelativePlacement=w3), CompositionType="ELEMENT")\n'
        '        m.create_entity("IfcRelAggregates", **rkw("ProjSite"), RelatingObject=proj, RelatedObjects=[st0])\n'
        '        sites = [st0]\n'
        '    bldgs = list(m.by_type("IfcBuilding"))\n'
        '    if not bldgs:\n'
        '        b0 = m.create_entity("IfcBuilding", **rkw(meta.get("building_name", "Building")), ObjectPlacement=m.create_entity("IfcLocalPlacement", PlacementRelTo=sites[0].ObjectPlacement, RelativePlacement=w3), CompositionType="ELEMENT")\n'
        '        m.create_entity("IfcRelAggregates", **rkw("SiteBldg"), RelatingObject=sites[0], RelatedObjects=[b0])\n'
        '        bldgs = [b0]\n'
        '    storeys = list(m.by_type("IfcBuildingStorey"))\n'
        '    for st_def in meta.get("storeys_m", []):\n'
        '        if any((x.Name or "").lower() == st_def["name"].lower() for x in storeys): continue\n'
        '        eu = float(st_def["elevation_m"] / s)\n'
        '        spl = m.create_entity("IfcLocalPlacement", PlacementRelTo=bldgs[0].ObjectPlacement, RelativePlacement=m.create_entity("IfcAxis2Placement3D", Location=m.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, eu)), Axis=z3, RefDirection=x3))\n'
        '        ns = m.create_entity("IfcBuildingStorey", **rkw(st_def["name"]), ObjectPlacement=spl, CompositionType="ELEMENT", Elevation=eu)\n'
        '        m.create_entity("IfcRelAggregates", **rkw("BldgStorey"), RelatingObject=bldgs[0], RelatedObjects=[ns])\n'
        '        storeys.append(ns)\n'
        '    if not storeys:\n'
        '        ns = m.create_entity("IfcBuildingStorey", **rkw(meta.get("storey_name", "Level 1")), ObjectPlacement=m.create_entity("IfcLocalPlacement", PlacementRelTo=bldgs[0].ObjectPlacement, RelativePlacement=w3), CompositionType="ELEMENT", Elevation=0.0)\n'
        '        m.create_entity("IfcRelAggregates", **rkw("BldgStorey"), RelatingObject=bldgs[0], RelatedObjects=[ns])\n'
        '        storeys = [ns]\n'
        '    cmap = {}\n'
        '    for sp in [*sites, *bldgs, *storeys, *m.by_type("IfcSpace")]:\n'
        '        if sp.Name: cmap[sp.Name.strip().lower()] = sp\n'
        '        cmap[sp.is_a().lower()] = sp\n'
        '    crels = {r.RelatingStructure.id(): r for r in m.by_type("IfcRelContainedInSpatialStructure") if r.RelatingStructure}\n'
        '    smap = {g.Name.strip().lower(): g for g in m.by_type("IfcSystem") if g.Name}\n'
        '    srels = {r.RelatingGroup.id(): r for r in m.by_type("IfcRelAssignsToGroup") if r.RelatingGroup and r.RelatingGroup.is_a("IfcSystem")}\n'
        '    created = []\n'
        '    for rec in PLAN["records"]:\n'
        '        g = rec["geom"]\n'
        '        if g["kind"] == "rect":\n'
        '            prof = m.create_entity("IfcRectangleProfileDef", ProfileType="AREA", Position=w2, XDim=float(g["w_m"]/s), YDim=float(g["h_m"]/s))\n'
        '        elif g["kind"] == "circle":\n'
        '            prof = m.create_entity("IfcCircleProfileDef", ProfileType="AREA", Position=w2, Radius=float(g["r_m"]/s))\n'
        '        else:\n'
        '            def mk_pl(ring):\n'
        '                pts = [m.create_entity("IfcCartesianPoint", Coordinates=(float(x/s), float(y/s))) for x, y in ring]\n'
        '                pts.append(pts[0]); return m.create_entity("IfcPolyline", Points=pts)\n'
        '            oc = mk_pl(g["outer_m"])\n'
        '            prof = m.create_entity("IfcArbitraryProfileDefWithVoids", ProfileType="AREA", OuterCurve=oc, InnerCurves=[mk_pl(h) for h in g["holes_m"]]) if g.get("holes_m") else m.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=oc)\n'
        '        solid = m.create_entity("IfcExtrudedAreaSolid", SweptArea=prof, Position=w3, ExtrudedDirection=z3, Depth=float(g["depth_m"]/s))\n'
        '        rep = m.create_entity("IfcProductDefinitionShape", Representations=[m.create_entity("IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[solid])])\n'
        '        cls = rec["ifc_class"]\n'
        '        ckey = (rec.get("container") or "").strip().lower()\n'
        '        parent = sites[0] if cls == "IfcBuilding" else (proj if cls == "IfcSite" else cmap.get(ckey, storeys[0]))\n'
        '        zv = np.array(rec["axis_z"], dtype=float); zv /= np.linalg.norm(zv)\n'
        '        xv = np.array(rec["ref_x"], dtype=float); xv -= np.dot(xv, zv)*zv; xv /= np.linalg.norm(xv)\n'
        '        mw = np.eye(4); mw[:3,0]=xv; mw[:3,1]=np.cross(zv,xv); mw[:3,2]=zv; mw[:3,3]=np.array(rec["origin_m"])/s\n'
        '        rel_to = getattr(parent, "ObjectPlacement", None) if parent != proj else None\n'
        '        ml = (np.linalg.inv(ifcopenshell.util.placement.get_local_placement(rel_to)) @ mw) if rel_to is not None else mw\n'
        '        pl = m.create_entity("IfcLocalPlacement", PlacementRelTo=rel_to, RelativePlacement=m.create_entity("IfcAxis2Placement3D", Location=m.create_entity("IfcCartesianPoint", Coordinates=tuple(float(v) for v in ml[:3,3])), Axis=m.create_entity("IfcDirection", DirectionRatios=tuple(float(v) for v in ml[:3,2]/np.linalg.norm(ml[:3,2]))), RefDirection=m.create_entity("IfcDirection", DirectionRatios=tuple(float(v) for v in ml[:3,0]/np.linalg.norm(ml[:3,0])))))\n'
        '        if cls == "IfcBuilding" and bldgs[0].Representation is None and (not bldgs[0].Name or bldgs[0].Name in ("Building", rec["name"])):\n'
        '            ent = bldgs[0]; old_bpl = ent.ObjectPlacement\n'
        '            deps = [(c, ifcopenshell.util.placement.get_local_placement(c.ObjectPlacement)) for c in m.by_type("IfcProduct") if c != ent and getattr(c, "ObjectPlacement", None) and getattr(c.ObjectPlacement, "PlacementRelTo", None) == old_bpl]\n'
        '            ent.Name = rec["name"]; ent.ObjectPlacement = pl; ent.Representation = rep\n'
        '            if deps:\n'
        '                mbi = np.linalg.inv(ifcopenshell.util.placement.get_local_placement(pl))\n'
        '                for de, mwd in deps:\n'
        '                    mld = mbi @ mwd\n'
        '                    de.ObjectPlacement.PlacementRelTo = pl\n'
        '                    de.ObjectPlacement.RelativePlacement = m.create_entity("IfcAxis2Placement3D", Location=m.create_entity("IfcCartesianPoint", Coordinates=tuple(float(v) for v in mld[:3,3])), Axis=m.create_entity("IfcDirection", DirectionRatios=tuple(float(v) for v in mld[:3,2]/np.linalg.norm(mld[:3,2]))), RefDirection=m.create_entity("IfcDirection", DirectionRatios=tuple(float(v) for v in mld[:3,0]/np.linalg.norm(mld[:3,0]))))\n'
        '        else:\n'
        '            decl = schema.declaration_by_name(cls); attrs = {a.name() for a in decl.all_attributes()}\n'
        '            kw = rkw(rec["name"], rec.get("description")); kw["ObjectPlacement"] = pl; kw["Representation"] = rep\n'
        '            if rec.get("object_type") and "ObjectType" in attrs: kw["ObjectType"] = rec["object_type"]\n'
        '            if rec.get("predefined_type") and "PredefinedType" in attrs: kw["PredefinedType"] = rec["predefined_type"]\n'
        '            if rec.get("tag") and "Tag" in attrs: kw["Tag"] = str(rec["tag"])\n'
        '            if "CompositionType" in attrs: kw["CompositionType"] = "ELEMENT"\n'
        '            ent = m.create_entity(cls, **kw)\n'
        '            if cls in ("IfcSite", "IfcBuilding", "IfcBuildingStorey", "IfcSpace"):\n'
        '                m.create_entity("IfcRelAggregates", **rkw("Agg"), RelatingObject=parent, RelatedObjects=[ent])\n'
        '                cmap[rec["name"].strip().lower()] = ent\n'
        '            else:\n'
        '                r = crels.get(parent.id())\n'
        '                if r is None:\n'
        '                    crels[parent.id()] = m.create_entity("IfcRelContainedInSpatialStructure", **rkw("Contain"), RelatingStructure=parent, RelatedElements=[ent])\n'
        '                else:\n'
        '                    r.RelatedElements = [*(r.RelatedElements or ()), ent]\n'
        '        if rec.get("system_name"):\n'
        '            sk = rec["system_name"].strip().lower()\n'
        '            grp = smap.get(sk)\n'
        '            if grp is None:\n'
        '                grp = m.create_entity("IfcSystem", **rkw(rec["system_name"].strip())); smap[sk] = grp\n'
        '            sr = srels.get(grp.id())\n'
        '            if sr is None:\n'
        '                srels[grp.id()] = m.create_entity("IfcRelAssignsToGroup", **rkw("Sys"), RelatingGroup=grp, RelatedObjects=[ent])\n'
        '            else:\n'
        '                sr.RelatedObjects = [*(sr.RelatedObjects or ()), ent]\n'
        '        for pname, props in (rec.get("psets") or {}).items():\n'
        '            pvals = []\n'
        '            for k, v in props.items():\n'
        '                if v is None: continue\n'
        '                wv = m.create_entity("IfcBoolean", v) if isinstance(v, bool) else (m.create_entity("IfcInteger", v) if isinstance(v, int) else (m.create_entity("IfcReal", v) if isinstance(v, float) else m.create_entity("IfcLabel", str(v))))\n'
        '                pvals.append(m.create_entity("IfcPropertySingleValue", Name=str(k), NominalValue=wv))\n'
        '            if pvals:\n'
        '                ps = m.create_entity("IfcPropertySet", **rkw(str(pname)), HasProperties=pvals)\n'
        '                m.create_entity("IfcRelDefinesByProperties", **rkw("Pset"), RelatedObjects=[ent], RelatingPropertyDefinition=ps)\n'
        '        created.append(ent)\n'
        '    for ia, ib in PLAN["connections"]:\n'
        '        m.create_entity("IfcRelConnectsElements", **rkw("FlowJoint"), RelatingElement=created[ia], RelatedElement=created[ib])\n'
        '    out_p = Path(out_path)\n'
        '    out_p.parent.mkdir(parents=True, exist_ok=True)\n'
        '    m.write(str(out_p))\n\n\n'
        'if __name__ == "__main__":\n'
        '    target = sys.argv[1] if len(sys.argv) >= 2 else PLAN["default_output_ifc_path"]\n'
        '    build(target)\n'
    )


def build_ifc_model(
    spec_data: Any,
    *,
    base_ifc_bytes: bytes | None = None,
    base_ifc_path: str | None = None,
    output_ifc_path: str = "model.ifc",
    emit_script: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """Build or patch an IFC4/IFC2x3 model with declarative 3D elements and clash-free routed systems."""
    spec = mapping(spec_data, "spec")
    if base_ifc_bytes is not None:
        if len(base_ifc_bytes) > 25_000_000:
            raise InputError("base_ifc_path exceeds 25 MB limit")
        try:
            content = base_ifc_bytes.decode("utf-8")
            model = ifcopenshell.file.from_string(content)
        except Exception as exc:
            raise InputError(f"could not parse base_ifc_path: {exc}") from exc
        is_base = True
    else:
        model = ifcopenshell.file(schema="IFC4")
        is_base = False

    ctx = _IfcAuthorContext(model, spec, is_base_model=is_base)
    in_to_m = _input_scale_to_m(str(spec.get("input_unit", "auto")), ctx.model_scale_m)

    raw_elements = sequence(spec.get("elements", []), "elements")
    raw_routes = sequence(spec.get("routes", []), "routes")
    if not raw_elements and not raw_routes:
        raise InputError("spec must provide at least one item in 'elements' or 'routes'")
    if len(raw_elements) > MAX_ELEMENTS:
        raise InputError(f"elements exceeds {MAX_ELEMENTS} limit")
    if len(raw_routes) > MAX_ROUTES:
        raise InputError(f"routes exceeds {MAX_ROUTES} limit")

    # Track live obstacle AABBs in metres so later routes avoid both starter solids and newly placed elements/routes
    need_obstacles = any(
        isinstance(r, dict) and (r.get("auto_route") is not None or r.get("supports") is not None)
        for r in raw_routes
    )
    global_ignore_classes = {
        text(c, "ignore_obstacle_classes item")
        for c in sequence(spec.get("ignore_obstacle_classes", []), "ignore_obstacle_classes")
    }
    global_ignore_ids = {
        text(i, "ignore_obstacle_ids item")
        for i in sequence(spec.get("ignore_obstacle_ids", []), "ignore_obstacle_ids")
    }
    if need_obstacles and is_base:
        obs_mins, obs_maxs = _extract_existing_obstacle_boxes_m(model, global_ignore_classes, global_ignore_ids)
    else:
        obs_mins = np.zeros((0, 3), dtype=float)
        obs_maxs = np.zeros((0, 3), dtype=float)

    added_obs_lo: list[np.ndarray] = []
    added_obs_hi: list[np.ndarray] = []

    def current_obstacles() -> tuple[np.ndarray, np.ndarray]:
        if not added_obs_lo:
            return obs_mins, obs_maxs
        extra_lo = np.vstack(added_obs_lo)
        extra_hi = np.vstack(added_obs_hi)
        if not len(obs_mins):
            return extra_lo, extra_hi
        return np.concatenate([obs_mins, extra_lo], axis=0), np.concatenate([obs_maxs, extra_hi], axis=0)

    resolved_records: list[dict[str, Any]] = []
    created_entities: list[Any] = []
    connections: list[tuple[int, int]] = []

    def add_record(
        *,
        ifc_class: str,
        name: str,
        description: str | None,
        object_type: str | None,
        predefined_type: str | None,
        tag: str | None,
        origin_m: tuple[float, float, float],
        axis_z: tuple[float, float, float],
        ref_x: tuple[float, float, float],
        geom: dict[str, Any],
        container_name: str | None,
        system_name: str | None,
        psets: dict[str, Any] | None,
        aabb_m: tuple[np.ndarray, np.ndarray] | None,
    ) -> int:
        if geom["kind"] == "rect":
            prof = ctx.rect_profile(geom["w_m"], geom["h_m"])
        elif geom["kind"] == "circle":
            prof = ctx.circle_profile(geom["r_m"])
        else:
            prof = ctx.poly_profile(geom["outer_m"], geom.get("holes_m") or [])
        rep = ctx.make_swept_rep(prof, geom["depth_m"])
        ent = ctx.create_physical_or_spatial(
            ifc_class=ifc_class,
            name=name,
            description=description,
            object_type=object_type,
            predefined_type=predefined_type,
            tag=tag,
            origin_m=origin_m,
            axis_z=axis_z,
            ref_x=ref_x,
            rep=rep,
            container_name=container_name,
            system_name=system_name,
            psets=psets,
        )
        decl = ctx.schema.declaration_by_name(ifc_class)
        pt_val, ot_val = _resolve_predefined_and_object_type(decl, predefined_type, object_type, name)
        idx = len(created_entities)
        created_entities.append(ent)
        resolved_records.append({
            "ifc_class": ifc_class,
            "name": name,
            "description": description,
            "object_type": ot_val,
            "predefined_type": pt_val,
            "tag": tag,
            "origin_m": [round(float(v), 7) for v in origin_m],
            "axis_z": [round(float(v), 7) for v in axis_z],
            "ref_x": [round(float(v), 7) for v in ref_x],
            "geom": geom,
            "container": container_name,
            "system_name": system_name,
            "psets": psets,
        })
        if aabb_m is not None and need_obstacles:
            added_obs_lo.append(aabb_m[0].reshape(1, 3))
            added_obs_hi.append(aabb_m[1].reshape(1, 3))
        return idx

    # 1. Author declarative 3D elements
    for idx_e, raw_el in enumerate(raw_elements):
        el = mapping(raw_el, f"elements[{idx_e}]")
        ifc_cls = text(el.get("ifc_class", "IfcBuildingElementProxy"), f"elements[{idx_e}].ifc_class")
        name = text(el.get("name", f"Elem_{idx_e + 1:03d}"), f"elements[{idx_e}].name")
        desc = str(el["description"]) if el.get("description") is not None else None
        obj_type = str(el["object_type"]) if el.get("object_type") is not None else None
        pred_type = str(el["predefined_type"]) if el.get("predefined_type") is not None else None
        tag = str(el["tag"]) if el.get("tag") is not None else None
        container_name = str(el["container"]) if el.get("container") is not None else None
        sys_name = str(el["system_name"]) if el.get("system_name") is not None else None
        psets = mapping(el["psets"], f"elements[{idx_e}].psets") if el.get("psets") is not None else None

        shape = str(el.get("shape") or "").strip().lower()
        if not shape:
            if "footprint_xy" in el:
                shape = "polygon"
            elif "diameter" in el or "radius" in el:
                shape = "cylinder"
            else:
                shape = "box"

        if shape in ("polygon", "footprint"):
            outer_in = _clean_ring_2d(el.get("footprint_xy"), f"elements[{idx_e}].footprint_xy", ccw=True)
            outer_m = [(x * in_to_m, y * in_to_m) for x, y in outer_in]
            holes_m: list[list[tuple[float, float]]] = []
            for h_i, raw_h in enumerate(sequence(el.get("holes_xy", []), f"elements[{idx_e}].holes_xy")):
                h_in = _clean_ring_2d(raw_h, f"elements[{idx_e}].holes_xy[{h_i}]", ccw=False)
                holes_m.append([(x * in_to_m, y * in_to_m) for x, y in h_in])
            elev_m = float(signed_number(el.get("elevation_z", 0.0), f"elements[{idx_e}].elevation_z")) * in_to_m
            height_m = float(number(el.get("height"), f"elements[{idx_e}].height")) * in_to_m
            xs = [p[0] for p in outer_m]
            ys = [p[1] for p in outer_m]
            aabb = (
                np.array([min(xs), min(ys), elev_m], dtype=float),
                np.array([max(xs), max(ys), elev_m + height_m], dtype=float),
            )
            add_record(
                ifc_class=ifc_cls,
                name=name,
                description=desc,
                object_type=obj_type,
                predefined_type=pred_type,
                tag=tag,
                origin_m=(0.0, 0.0, elev_m),
                axis_z=(0.0, 0.0, 1.0),
                ref_x=(1.0, 0.0, 0.0),
                geom={"kind": "poly", "outer_m": outer_m, "holes_m": holes_m, "depth_m": height_m},
                container_name=container_name,
                system_name=sys_name,
                psets=psets,
                aabb_m=aabb,
            )
        elif shape == "cylinder":
            if el.get("radius") is not None:
                r_m = float(number(el["radius"], f"elements[{idx_e}].radius")) * in_to_m
            else:
                r_m = 0.5 * float(number(el.get("diameter"), f"elements[{idx_e}].diameter")) * in_to_m
            if r_m <= 0:
                raise InputError(f"elements[{idx_e}] cylinder radius must be positive")
            if el.get("p1_xyz") is not None and el.get("p2_xyz") is not None:
                p1 = tuple(v * in_to_m for v in _finite_vec(el["p1_xyz"], 3, f"elements[{idx_e}].p1_xyz"))
                p2 = tuple(v * in_to_m for v in _finite_vec(el["p2_xyz"], 3, f"elements[{idx_e}].p2_xyz"))
                dx, dy, dz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
                depth_m = math.sqrt(dx * dx + dy * dy + dz * dz)
                w_hat, u_hat = _extrusion_frame((dx, dy, dz))
                origin_m = p1
                aabb = _segment_aabb_m(p1, p2, 2.0 * r_m, 2.0 * r_m)
            else:
                depth_m = float(number(el.get("height"), f"elements[{idx_e}].height")) * in_to_m
                if el.get("base_xyz") is not None:
                    bx, by, bz = (v * in_to_m for v in _finite_vec(el["base_xyz"], 3, f"elements[{idx_e}].base_xyz"))
                else:
                    cx, cy, cz = (v * in_to_m for v in _finite_vec(el.get("center_xyz"), 3, f"elements[{idx_e}].center_xyz"))
                    bx, by, bz = cx, cy, cz - 0.5 * depth_m
                origin_m = (bx, by, bz)
                w_hat, u_hat = (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)
                aabb = (
                    np.array([bx - r_m, by - r_m, bz], dtype=float),
                    np.array([bx + r_m, by + r_m, bz + depth_m], dtype=float),
                )
            add_record(
                ifc_class=ifc_cls,
                name=name,
                description=desc,
                object_type=obj_type,
                predefined_type=pred_type,
                tag=tag,
                origin_m=origin_m,
                axis_z=w_hat,
                ref_x=u_hat,
                geom={"kind": "circle", "r_m": r_m, "depth_m": depth_m},
                container_name=container_name,
                system_name=sys_name,
                psets=psets,
                aabb_m=aabb,
            )
        elif shape == "box":
            rot_deg = float(signed_number(el.get("rotation_deg", 0.0), f"elements[{idx_e}].rotation_deg"))
            if el.get("min_xyz") is not None and el.get("max_xyz") is not None:
                lo_v = [v * in_to_m for v in _finite_vec(el["min_xyz"], 3, f"elements[{idx_e}].min_xyz")]
                hi_v = [v * in_to_m for v in _finite_vec(el["max_xyz"], 3, f"elements[{idx_e}].max_xyz")]
                lx, ly, lz = hi_v[0] - lo_v[0], hi_v[1] - lo_v[1], hi_v[2] - lo_v[2]
                if lx <= 0 or ly <= 0 or lz <= 0:
                    raise InputError(f"elements[{idx_e}] max_xyz must strictly exceed min_xyz on all axes")
                bx, by, bz = 0.5 * (lo_v[0] + hi_v[0]), 0.5 * (lo_v[1] + hi_v[1]), lo_v[2]
            else:
                lx, ly, lz = (v * in_to_m for v in _finite_vec(el.get("size_xyz"), 3, f"elements[{idx_e}].size_xyz"))
                if lx <= 0 or ly <= 0 or lz <= 0:
                    raise InputError(f"elements[{idx_e}].size_xyz dimensions must be positive")
                if el.get("base_xyz") is not None:
                    bx, by, bz = (v * in_to_m for v in _finite_vec(el["base_xyz"], 3, f"elements[{idx_e}].base_xyz"))
                else:
                    cx, cy, cz = (v * in_to_m for v in _finite_vec(el.get("center_xyz"), 3, f"elements[{idx_e}].center_xyz"))
                    bx, by, bz = cx, cy, cz - 0.5 * lz
            rad = math.radians(rot_deg)
            c_r, s_r = math.cos(rad), math.sin(rad)
            hx = 0.5 * (abs(c_r) * lx + abs(s_r) * ly)
            hy = 0.5 * (abs(s_r) * lx + abs(c_r) * ly)
            aabb = (
                np.array([bx - hx, by - hy, bz], dtype=float),
                np.array([bx + hx, by + hy, bz + lz], dtype=float),
            )
            add_record(
                ifc_class=ifc_cls,
                name=name,
                description=desc,
                object_type=obj_type,
                predefined_type=pred_type,
                tag=tag,
                origin_m=(bx, by, bz),
                axis_z=(0.0, 0.0, 1.0),
                ref_x=(c_r, s_r, 0.0),
                geom={"kind": "rect", "w_m": lx, "h_m": ly, "depth_m": lz},
                container_name=container_name,
                system_name=sys_name,
                psets=psets,
                aabb_m=aabb,
            )
        else:
            raise InputError(f"elements[{idx_e}] unsupported shape {shape!r}; use 'box', 'cylinder', or 'polygon'")

    # 2. Author declarative & auto-routed 3D linear routes
    route_summaries: list[dict[str, Any]] = []
    for idx_r, raw_rt in enumerate(raw_routes):
        rt = mapping(raw_rt, f"routes[{idx_r}]")
        seg_cls = text(rt.get("ifc_class", "IfcPipeSegment"), f"routes[{idx_r}].ifc_class")
        rt_name = text(rt.get("name", f"Route_{idx_r + 1:02d}"), f"routes[{idx_r}].name")
        sys_name = str(rt["system_name"]) if rt.get("system_name") is not None else rt_name
        container_name = str(rt["container"]) if rt.get("container") is not None else None
        obj_type = str(rt["object_type"]) if rt.get("object_type") is not None else None
        pred_type = str(rt["predefined_type"]) if rt.get("predefined_type") is not None else None
        psets = mapping(rt["psets"], f"routes[{idx_r}].psets") if rt.get("psets") is not None else None

        prof_cfg = mapping(rt.get("profile", {}), f"routes[{idx_r}].profile")
        p_shape = str(prof_cfg.get("shape") or ("circle" if ("diameter" in prof_cfg or "radius" in prof_cfg or ("width" not in prof_cfg and "Pipe" in seg_cls)) else "rectangle")).strip().lower()
        if p_shape in ("circle", "circular", "round"):
            p_shape = "circle"
            if prof_cfg.get("radius") is not None:
                r_m = float(number(prof_cfg["radius"], f"routes[{idx_r}].profile.radius")) * in_to_m
            else:
                d_default = 0.1 / in_to_m
                r_m = 0.5 * float(number(prof_cfg.get("diameter", d_default), f"routes[{idx_r}].profile.diameter")) * in_to_m
            if r_m <= 0:
                raise InputError(f"routes[{idx_r}].profile radius/diameter must be positive")
            width_m = height_m = 2.0 * r_m
        elif p_shape in ("rectangle", "rectangular", "rect", "box"):
            p_shape = "rectangle"
            r_m = 0.0
            width_m = float(number(prof_cfg.get("width"), f"routes[{idx_r}].profile.width")) * in_to_m
            height_m = float(number(prof_cfg.get("height"), f"routes[{idx_r}].profile.height")) * in_to_m
            if width_m <= 0 or height_m <= 0:
                raise InputError(f"routes[{idx_r}].profile width and height must be positive")
        else:
            raise InputError(f"routes[{idx_r}].profile unsupported shape {p_shape!r}")

        fit_cls = (
            text(rt["fitting_class"], f"routes[{idx_r}].fitting_class")
            if rt.get("fitting_class") is not None
            else _DEFAULT_FITTING_CLASS.get(seg_cls)
        )
        insert_fittings = bool(rt.get("insert_fittings", rt.get("fitting_class") is not None))
        if insert_fittings and not fit_cls:
            fit_cls = "IfcFlowFitting"
        joint_gap_m = float(signed_number(rt.get("joint_gap_mm", 1.0), f"routes[{idx_r}].joint_gap_mm")) * 0.001
        if joint_gap_m < 0 or joint_gap_m > 0.05:
            raise InputError(f"routes[{idx_r}].joint_gap_mm must be between 0 and 50 mm")

        added_lo_arr = np.vstack(added_obs_lo) if added_obs_lo else np.zeros((0, 3), dtype=float)
        added_hi_arr = np.vstack(added_obs_hi) if added_obs_hi else np.zeros((0, 3), dtype=float)
        cur_obs_lo, cur_obs_hi = current_obstacles()
        clearance_m = 0.05

        chains: list[dict[str, Any]] = []
        if rt.get("auto_route") is not None:
            ar = mapping(rt["auto_route"], f"routes[{idx_r}].auto_route")
            start_m_t = tuple(v * in_to_m for v in _finite_vec(ar.get("start_xyz"), 3, f"routes[{idx_r}].auto_route.start_xyz"))
            via_m = [
                tuple(v * in_to_m for v in _finite_vec(vp, 3, f"routes[{idx_r}].auto_route.via_xyz[{vi}]"))
                for vi, vp in enumerate(sequence(ar.get("via_xyz", []), f"routes[{idx_r}].auto_route.via_xyz"))
            ]
            raw_targets = sequence(ar.get("targets_xyz"), f"routes[{idx_r}].auto_route.targets_xyz")
            if not raw_targets and not via_m:
                raise InputError(f"routes[{idx_r}].auto_route requires non-empty targets_xyz or via_xyz")
            targets_m: list[tuple[float, float, float]] = []
            for ti, item in enumerate(raw_targets):
                if isinstance(item, dict):
                    coords = item.get("xyz") if item.get("xyz") is not None else item.get("xyz_m")
                    pt_t = tuple(v * in_to_m for v in _finite_vec(coords, 3, f"routes[{idx_r}].auto_route.targets_xyz[{ti}].xyz"))
                else:
                    pt_t = tuple(v * in_to_m for v in _finite_vec(item, 3, f"routes[{idx_r}].auto_route.targets_xyz[{ti}]"))
                targets_m.append(pt_t)

            clearance_m = float(signed_number(ar.get("obstacle_clearance", 0.05 / in_to_m), f"routes[{idx_r}].auto_route.obstacle_clearance")) * in_to_m
            clearance_m = max(0.0, clearance_m)
            g_step_m = float(number(ar.get("grid_step", 0.25 / in_to_m), f"routes[{idx_r}].auto_route.grid_step")) * in_to_m
            bounds_m = None
            if ar.get("bounds_xyz") is not None:
                b_seq = sequence(ar["bounds_xyz"], f"routes[{idx_r}].auto_route.bounds_xyz")
                if len(b_seq) != 2:
                    raise InputError(f"routes[{idx_r}].auto_route.bounds_xyz must be [[xmin,ymin,zmin],[xmax,ymax,zmax]]")
                b0 = tuple(v * in_to_m for v in _finite_vec(b_seq[0], 3, "bounds_xyz[0]"))
                b1 = tuple(v * in_to_m for v in _finite_vec(b_seq[1], 3, "bounds_xyz[1]"))
                bounds_m = (b0, b1)
            z_range_m = None
            if ar.get("z_range") is not None:
                zr = _finite_vec(ar["z_range"], 2, f"routes[{idx_r}].auto_route.z_range")
                z_range_m = (min(zr) * in_to_m, max(zr) * in_to_m)
            trunk_z_m = (
                float(signed_number(ar["trunk_z"], f"routes[{idx_r}].auto_route.trunk_z")) * in_to_m
                if ar.get("trunk_z") is not None else None
            )
            add_drops = bool(ar.get("add_drops", True))
            chains = _astar_grid_tree_m(
                start_m_t,
                via_m,
                targets_m,
                obs_mins,
                obs_maxs,
                added_lo_arr,
                added_hi_arr,
                half_w=0.5 * width_m,
                half_h=0.5 * height_m,
                clearance_m=clearance_m,
                grid_step_m=g_step_m,
                bounds_m=bounds_m,
                z_range_m=z_range_m,
                trunk_z_m=trunk_z_m,
                add_drops=add_drops,
            )
        else:
            wp_raw = sequence(rt.get("waypoints_xyz"), f"routes[{idx_r}].waypoints_xyz")
            if len(wp_raw) < 2:
                raise InputError(f"routes[{idx_r}].waypoints_xyz must have at least 2 [x, y, z] points")
            pts_m = [
                tuple(v * in_to_m for v in _finite_vec(pt, 3, f"routes[{idx_r}].waypoints_xyz[{pi}]"))
                for pi, pt in enumerate(wp_raw)
            ]
            chains.append({"points": pts_m, "is_branch_at_start": False, "parent_chain_idx": None})
            for bi, raw_br in enumerate(sequence(rt.get("branches", []), f"routes[{idx_r}].branches")):
                br = mapping(raw_br, f"routes[{idx_r}].branches[{bi}]")
                br_wp = [
                    tuple(v * in_to_m for v in _finite_vec(pt, 3, f"routes[{idx_r}].branches[{bi}].waypoints_xyz[{pi}]"))
                    for pi, pt in enumerate(sequence(br.get("waypoints_xyz"), f"routes[{idx_r}].branches[{bi}].waypoints_xyz"))
                ]
                if len(br_wp) < 2:
                    raise InputError(f"routes[{idx_r}].branches[{bi}].waypoints_xyz needs >= 2 points")
                chains.append({"points": br_wp, "is_branch_at_start": True, "parent_chain_idx": 0})

        chain_first_rec: dict[int, int] = {}
        chain_all_recs: dict[int, list[int]] = {}
        rec_span_m: dict[int, tuple[tuple[float, float, float], tuple[float, float, float]]] = {}
        all_route_segments: list[dict[str, Any]] = []
        seg_count = 0
        fit_count = 0

        for c_i, ch in enumerate(chains):
            parent_ci = ch.get("parent_chain_idx")
            parent_dir: tuple[float, float, float] | None = None
            best_p_rec_for_branch: int | None = None
            if ch["is_branch_at_start"] and parent_ci is not None and parent_ci in chain_all_recs:
                b_start = np.array(ch["points"][0], dtype=float)
                best_d = math.inf
                for cand_rec in chain_all_recs[parent_ci]:
                    sp1, sp2 = rec_span_m[cand_rec]
                    d_val = _point_to_seg_dist_m(b_start, sp1, sp2)
                    if d_val < best_d:
                        best_d = d_val
                        best_p_rec_for_branch = cand_rec
                        dd = (sp2[0] - sp1[0], sp2[1] - sp1[1], sp2[2] - sp1[2])
                        if math.hypot(dd[0], math.hypot(dd[1], dd[2])) > 1e-6:
                            parent_dir = dd

            segs, fits = _resolve_chain_primitives_m(
                ch["points"],
                is_branch_at_start=ch["is_branch_at_start"],
                parent_dir_at_start=parent_dir,
                profile_shape=p_shape,
                width_m=width_m,
                height_m=height_m,
                insert_fittings=insert_fittings,
                joint_gap_m=joint_gap_m,
            )
            fit_by_after = {f["after_seg_idx"]: f for f in fits}
            prev_rec_idx: int | None = None
            recs_in_chain: list[int] = []

            for seg in segs:
                seg_count += 1
                p1, p2 = seg["p1_m"], seg["p2_m"]
                dx, dy, dz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
                w_hat, u_hat = _extrusion_frame((dx, dy, dz))
                geom = (
                    {"kind": "circle", "r_m": 0.5 * width_m, "depth_m": seg["length_m"]}
                    if p_shape == "circle"
                    else {"kind": "rect", "w_m": width_m, "h_m": height_m, "depth_m": seg["length_m"]}
                )
                aabb = _segment_aabb_m(p1, p2, width_m, height_m)
                rec_idx = add_record(
                    ifc_class=seg_cls,
                    name=f"{rt_name}-SEG-{seg_count:03d}",
                    description=None,
                    object_type=obj_type,
                    predefined_type=pred_type,
                    tag=None,
                    origin_m=p1,
                    axis_z=w_hat,
                    ref_x=u_hat,
                    geom=geom,
                    container_name=container_name,
                    system_name=sys_name,
                    psets=psets,
                    aabb_m=aabb,
                )
                recs_in_chain.append(rec_idx)
                rec_span_m[rec_idx] = (p1, p2)
                all_route_segments.append(seg)
                if prev_rec_idx is not None:
                    ctx.connect_elements(created_entities[prev_rec_idx], created_entities[rec_idx])
                    connections.append((prev_rec_idx, rec_idx))
                prev_rec_idx = rec_idx

                fit = fit_by_after.get(seg["orig_seg_idx"])
                if fit is not None and fit_cls is not None:
                    fit_count += 1
                    cx, cy, cz = fit["center_m"]
                    fh = fit["height_m"]
                    fw = fit["width_m"]
                    fgeom = (
                        {"kind": "circle", "r_m": 0.5 * fw, "depth_m": fh}
                        if fit["shape"] == "cylinder"
                        else {"kind": "rect", "w_m": fw, "h_m": fit["depth_m"], "depth_m": fh}
                    )
                    faabb = (
                        np.array([cx - 0.5 * fw, cy - 0.5 * fw, cz - 0.5 * fh], dtype=float),
                        np.array([cx + 0.5 * fw, cy + 0.5 * fw, cz + 0.5 * fh], dtype=float),
                    )
                    f_rec = add_record(
                        ifc_class=fit_cls,
                        name=f"{rt_name}-FIT-{fit_count:03d}",
                        description=None,
                        object_type=obj_type,
                        predefined_type=None,
                        tag=None,
                        origin_m=(cx, cy, cz - 0.5 * fh),
                        axis_z=(0.0, 0.0, 1.0),
                        ref_x=(1.0, 0.0, 0.0),
                        geom=fgeom,
                        container_name=container_name,
                        system_name=sys_name,
                        psets=None,
                        aabb_m=faabb,
                    )
                    recs_in_chain.append(f_rec)
                    rec_span_m[f_rec] = ((cx, cy, cz - 0.5 * fh), (cx, cy, cz + 0.5 * fh))
                    ctx.connect_elements(created_entities[prev_rec_idx], created_entities[f_rec])
                    connections.append((prev_rec_idx, f_rec))
                    prev_rec_idx = f_rec

            if recs_in_chain:
                chain_first_rec[c_i] = recs_in_chain[0]
                chain_all_recs[c_i] = recs_in_chain
                if best_p_rec_for_branch is not None:
                    ctx.connect_elements(created_entities[best_p_rec_for_branch], created_entities[recs_in_chain[0]])
                    connections.append((best_p_rec_for_branch, recs_in_chain[0]))

        sup_count = 0
        if rt.get("supports") is not None:
            # Refresh obstacles after adding this route's segments so hanger rods cannot pierce sibling branches
            cur_obs_lo, cur_obs_hi = current_obstacles()
            sup_cfg = mapping(rt["supports"], f"routes[{idx_r}].supports")
            sup_list = _generate_supports_m(
                all_route_segments,
                width_m=width_m,
                height_m=height_m,
                sup_cfg=sup_cfg,
                in_to_m=in_to_m,
                joint_gap_m=joint_gap_m,
                clearance_m=clearance_m,
                obs_mins=cur_obs_lo,
                obs_maxs=cur_obs_hi,
            )
            for sup in sup_list:
                sup_count += 1
                sp1, sp2 = sup["p1_m"], sup["p2_m"]
                sdx, sdy, sdz = sp2[0] - sp1[0], sp2[1] - sp1[1], sp2[2] - sp1[2]
                slen = math.sqrt(sdx * sdx + sdy * sdy + sdz * sdz)
                sw, su = _extrusion_frame((sdx, sdy, sdz))
                sr = 0.5 * sup["diameter_m"]
                saabb = _segment_aabb_m(sp1, sp2, 2.0 * sr, 2.0 * sr)
                add_record(
                    ifc_class=sup["ifc_class"],
                    name=f"{rt_name}-{sup['name']}",
                    description=None,
                    object_type="HANGER",
                    predefined_type=None,
                    tag=None,
                    origin_m=sp1,
                    axis_z=sw,
                    ref_x=su,
                    geom={"kind": "circle", "r_m": sr, "depth_m": slen},
                    container_name=container_name,
                    system_name=sys_name,
                    psets=None,
                    aabb_m=saabb,
                )

        total_len_m = sum(s["length_m"] for s in all_route_segments)
        route_summaries.append({
            "name": rt_name,
            "system_name": sys_name,
            "ifc_class": seg_cls,
            "chain_count": len(chains),
            "segment_count": seg_count,
            "fitting_count": fit_count,
            "support_count": sup_count,
            "total_length_m": round(total_len_m, 3),
        })

    ifc_bytes = model.to_string().encode("utf-8")

    validation_summary: dict[str, Any] | None = None
    if validate:
        sch = review_ifc_schema(
            {"ifc_path": output_ifc_path, "evidence": "build_ifc_model", "allow_ifc2x3": True},
            ifc_bytes,
        )
        schema_issues = sch["schema_issue_count"]
        uncontained = sch["spatial_containment"]["counts"]["uncontained"]
        missing_rep = sch["geometry_summary"]["elements_without_representation"]
        clash_rep = check_ifc_geometry_candidates(
            {
                "ifc_path": output_ifc_path,
                "all_products": True,
                "overlap_tolerance_mm": 2.0,
                "solid_intersections": True,
                "check_touching": True,
                "evidence": "build_ifc_model built-in clash screen",
            },
            ifc_bytes,
        )
        validation_summary = {
            "schema": ctx.schema_name,
            "schema_issue_count": schema_issues,
            "uncontained_element_count": uncontained,
            "elements_without_representation": missing_rep,
            "aabb_candidate_pair_count": clash_rep["candidate_pair_count"],
            "solid_intersection_count": clash_rep["solid_intersection_count"],
            "solid_intersections_preview": (clash_rep["solid_intersections"] or [])[:10],
            "touching_contact_count": clash_rep.get("touching_contact_count", 0),
            "touching_contacts_preview": (clash_rep.get("touching_contacts") or [])[:10],
        }

    script_text: str | None = None
    if emit_script:
        storeys_meta = []
        for idx, item in enumerate(sequence(spec.get("storeys", []), "storeys")):
            sm = mapping(item, f"storeys[{idx}]")
            storeys_meta.append({
                "name": text(sm.get("name", f"Level {idx + 1}"), "storey.name"),
                "elevation_m": float(signed_number(sm.get("elevation", 0.0), "storey.elevation")) * in_to_m,
            })
        script_text = _emit_standalone_script(
            resolved_records,
            connections,
            {
                "project_name": str(spec.get("project_name", "Project")),
                "site_name": str(spec.get("site_name", "Site")),
                "building_name": str(spec.get("building_name", "Building")),
                "storey_name": str(spec.get("storey_name", "Level 1")),
                "length_unit": str(spec.get("length_unit", "METRE")),
                "storeys_m": storeys_meta,
            },
            base_ifc_path,
            output_ifc_path,
        )

    report = {
        "status": "ok",
        "output_ifc_path": output_ifc_path,
        "schema": ctx.schema_name,
        "model_length_unit": ctx.unit_label,
        "model_unit_scale_m": ctx.model_scale_m,
        "input_scale_to_m": in_to_m,
        "created_entity_count": len(created_entities),
        "connection_count": len(connections),
        "routes": route_summaries,
        "validation": validation_summary,
    }
    return {
        "ifc_bytes": ifc_bytes,
        "script_text": script_text,
        "report": report,
    }
