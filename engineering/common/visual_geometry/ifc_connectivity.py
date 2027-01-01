"""General 3D IFC routing connectivity, slope/elevation and property-set auditor."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
import hashlib
import math
from typing import Any

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np
from shapely.geometry import MultiPoint

from engineering.common.validation import InputError, mapping, number, sequence, text

MAX_IFC_BYTES = 25_000_000
DEFAULT_CLASSES = ("IfcDistributionElement",)
HARD_MAX_ELEMENTS = 5000
MAX_REPORTED = 200


def _read_ifc(source: bytes) -> ifcopenshell.file:
    if len(source) > MAX_IFC_BYTES:
        raise InputError(f"IFC exceeds {MAX_IFC_BYTES // 1_000_000} MB limit")
    try:
        content = source.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError("IFC must be UTF-8 STEP text") from exc
    if not content.lstrip().startswith("ISO-10303-21;"):
        raise InputError("IFC parsing failed: missing STEP header")
    try:
        model = ifcopenshell.file.from_string(content)
    except (ifcopenshell.Error, RuntimeError, ValueError) as exc:
        raise InputError(f"IFC parsing failed: {exc}") from exc
    if model is None:
        raise InputError("IFC parsing failed")
    return model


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


def _mesh_sample_points(verts: np.ndarray, tris: np.ndarray, max_pts: int = 96) -> np.ndarray:
    """Sample mesh vertices plus interior points along long triangle edges so long spans have dense query points."""
    pts_list = [verts]
    if len(tris):
        for a, b in ((0, 1), (1, 2), (2, 0)):
            p0, p1 = tris[:, a, :], tris[:, b, :]
            lengths = np.linalg.norm(p1 - p0, axis=1)
            long_mask = lengths > 0.5
            if np.any(long_mask):
                lp0, lp1 = p0[long_mask], p1[long_mask]
                for frac in (0.25, 0.5, 0.75):
                    pts_list.append(lp0 + frac * (lp1 - lp0))
    all_pts = np.concatenate(pts_list, axis=0)
    if len(all_pts) > max_pts:
        stride = max(1, len(all_pts) // max_pts)
        all_pts = all_pts[::stride][:max_pts]
    return all_pts


def _points_to_triangles_min_dist(pts: np.ndarray, tris: np.ndarray) -> float:
    """Exact 3D Euclidean minimum distance from K query points (K, D) to T triangles (T, 3, D)."""
    if not len(pts) or not len(tris):
        return math.inf
    p = pts[:, None, :]          # (K, 1, D)
    a = tris[None, :, 0, :]      # (1, T, D)
    b = tris[None, :, 1, :]
    c = tris[None, :, 2, :]
    ab = b - a
    ac = c - a
    ap = p - a
    d1 = np.sum(ab * ap, axis=2)
    d2 = np.sum(ac * ap, axis=2)

    bp = p - b
    d3 = np.sum(ab * bp, axis=2)
    d4 = np.sum(ac * bp, axis=2)

    cp = p - c
    d5 = np.sum(ab * cp, axis=2)
    d6 = np.sum(ac * cp, axis=2)

    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    # Default: face interior barycentric projection (for degenerate 0-area triangles, e.g. vertical faces in 2D XY,
    # fall back to minimum distance across all three edges AB, BC, CA).
    area_den = va + vb + vc
    degen = np.abs(area_den) <= 1e-18
    denom = np.where(~degen, area_den, 1.0)
    v_face = (vb / denom)[:, :, None]
    w_face = (vc / denom)[:, :, None]
    closest = a + ab * v_face + ac * w_face

    if np.any(degen):
        def _seg_closest(s0: np.ndarray, s1: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            sv = s1 - s0
            sl2 = np.sum(sv * sv, axis=2)
            t = np.where(sl2 > 1e-18, np.sum((p - s0) * sv, axis=2) / np.where(sl2 > 1e-18, sl2, 1.0), 0.0)
            t = np.clip(t, 0.0, 1.0)
            cp_seg = s0 + sv * t[:, :, None]
            return cp_seg, np.sum((p - cp_seg) ** 2, axis=2)

        c_ab, d_ab = _seg_closest(a, b)
        c_bc, d_bc = _seg_closest(b, c)
        c_ca, d_ca = _seg_closest(c, a)
        best_c = np.where((d_bc < d_ab)[:, :, None], c_bc, c_ab)
        best_d = np.minimum(d_ab, d_bc)
        best_c = np.where((d_ca < best_d)[:, :, None], c_ca, best_c)
        closest = np.where(degen[:, :, None], best_c, closest)

    # Edge BC
    m_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    bc_den = np.where(((d4 - d3) + (d5 - d6)) > 1e-18, (d4 - d3) + (d5 - d6), 1.0)
    w_bc = ((d4 - d3) / bc_den)[:, :, None]
    closest = np.where(m_bc[:, :, None], b + w_bc * (c - b), closest)

    # Edge AC
    m_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    ac_den = np.where((d2 - d6) > 1e-18, d2 - d6, 1.0)
    w_ac = (d2 / ac_den)[:, :, None]
    closest = np.where(m_ac[:, :, None], a + w_ac * ac, closest)

    # Edge AB
    m_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    ab_den = np.where((d1 - d3) > 1e-18, d1 - d3, 1.0)
    v_ab = (d1 / ab_den)[:, :, None]
    closest = np.where(m_ab[:, :, None], a + v_ab * ab, closest)

    # Vertex regions C, B, A
    m_c = (d6 >= 0.0) & (d5 <= d6)
    closest = np.where(m_c[:, :, None], c, closest)
    m_b = (d3 >= 0.0) & (d4 <= d3)
    closest = np.where(m_b[:, :, None], b, closest)
    m_a = (d1 <= 0.0) & (d2 <= 0.0)
    closest = np.where(m_a[:, :, None], a, closest)

    diff = p - closest
    return float(np.sqrt(np.min(np.sum(diff * diff, axis=2))))


def _principal_axis_metrics(verts: np.ndarray) -> dict[str, Any]:
    """Compute approximate length, rise, horizontal run and slope along the mesh's principal axis."""
    mean = verts.mean(axis=0)
    centered = verts - mean
    # SVD on (N, 3) centered vertices gives principal axis directions.
    _, _, vt = np.linalg.svd(centered, full_matrices=False)
    proj = centered @ vt.T
    spans = proj.max(axis=0) - proj.min(axis=0)
    length = float(spans[0])
    cross = float(max(spans[1], spans[2])) if len(spans) >= 3 else 0.0
    p_min = mean + float(proj[:, 0].min()) * vt[0]
    p_max = mean + float(proj[:, 0].max()) * vt[0]
    dv = p_max - p_min
    horiz = float(math.hypot(dv[0], dv[1]))
    rise = float(abs(dv[2]))
    slope_pct = (rise / horiz * 100.0) if horiz > 1e-4 else None
    slope_deg = math.degrees(math.atan2(rise, horiz)) if (horiz > 1e-6 or rise > 1e-6) else 0.0
    return {
        "length_m": round(length, 4),
        "cross_size_m": round(cross, 4),
        "aspect_ratio": round(length / max(cross, 1e-6), 3),
        "horizontal_run_m": round(horiz, 4),
        "vertical_rise_m": round(rise, 4),
        "slope_pct": round(slope_pct, 4) if slope_pct is not None else None,
        "slope_deg": round(slope_deg, 3),
        "end_a_m": [round(float(v), 4) for v in p_min],
        "end_b_m": [round(float(v), 4) for v in p_max],
    }


def _port_owner_map(model: ifcopenshell.file) -> dict[int, int]:
    """Map IfcPort step ID -> owning IfcElement step ID across IFC2x3 and IFC4."""
    owner: dict[int, int] = {}
    for rel in model.by_type("IfcRelNests"):
        relating = getattr(rel, "RelatingObject", None)
        if relating is None or not relating.is_a("IfcElement"):
            continue
        for obj in getattr(rel, "RelatedObjects", None) or ():
            if obj.is_a("IfcPort"):
                owner[obj.id()] = relating.id()
    try:
        rels = model.by_type("IfcRelConnectsPortToElement")
    except RuntimeError:
        rels = []
    for rel in rels:
        port = getattr(rel, "RelatingPort", None)
        elem = getattr(rel, "RelatedElement", None)
        if port is not None and elem is not None:
            owner[port.id()] = elem.id()
    return owner


def check_ifc_connectivity(
    ifc_path: str,
    source: bytes,
    *,
    ifc_classes: list[str] | None = None,
    system_name: str | None = None,
    gap_tolerance_mm: float = 10.0,
    use_solid_distance: bool = True,
    required_psets: list[str] | None = None,
    min_slope_pct: float | None = None,
    max_slope_pct: float | None = None,
    forbidden_z_band_m: list[float] | None = None,
    min_vertical_stack_gap_mm: float | None = None,
    target_classes: list[str] | None = None,
    target_points_m: list[dict[str, Any]] | None = None,
    max_reach_mm: float = 2500.0,
    max_elements: int = 2000,
) -> dict[str, Any]:
    """Audit 3D IFC element connectivity, disconnected islands, open ends, slopes, elevations, vertical stacking headroom, target reach and property sets."""
    ifc_path = text(ifc_path, "ifc_path")
    gap_mm = number(gap_tolerance_mm, "gap_tolerance_mm", allow_zero=True)
    reach_mm = number(max_reach_mm, "max_reach_mm", allow_zero=False)
    req_stack_mm = (
        number(min_vertical_stack_gap_mm, "min_vertical_stack_gap_mm", allow_zero=True)
        if min_vertical_stack_gap_mm is not None else None
    )
    if not isinstance(use_solid_distance, bool):
        raise InputError("use_solid_distance must be a boolean")
    if isinstance(max_elements, bool) or not isinstance(max_elements, int) or not 1 <= max_elements <= HARD_MAX_ELEMENTS:
        raise InputError(f"max_elements must be an integer from 1 to {HARD_MAX_ELEMENTS}")
    if min_slope_pct is not None:
        min_slope_pct = number(min_slope_pct, "min_slope_pct", allow_zero=True)
    if max_slope_pct is not None:
        max_slope_pct = number(max_slope_pct, "max_slope_pct", allow_zero=True)
    if min_slope_pct is not None and max_slope_pct is not None and min_slope_pct > max_slope_pct:
        raise InputError("min_slope_pct must not exceed max_slope_pct")
    z_band: tuple[float, float] | None = None
    if forbidden_z_band_m is not None:
        raw_band = sequence(forbidden_z_band_m, "forbidden_z_band_m")
        if len(raw_band) != 2 or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v))
            for v in raw_band
        ):
            raise InputError("forbidden_z_band_m must be [z_low_m, z_high_m] with two finite numbers")
        z_lo, z_hi = float(raw_band[0]), float(raw_band[1])
        if z_lo >= z_hi:
            raise InputError("forbidden_z_band_m requires z_low_m < z_high_m")
        z_band = (z_lo, z_hi)
    classes = (
        [text(v, "ifc_classes item") for v in sequence(ifc_classes, "ifc_classes")]
        if ifc_classes is not None else list(DEFAULT_CLASSES)
    )
    if not classes:
        raise InputError("ifc_classes must not be empty when provided")
    req_props: list[str] = (
        [text(v, "required_psets item") for v in sequence(required_psets, "required_psets")]
        if required_psets is not None else []
    )
    tgt_classes: list[str] = (
        [text(v, "target_classes item") for v in sequence(target_classes, "target_classes")]
        if target_classes is not None else []
    )
    tgt_points: list[tuple[str, np.ndarray]] = []
    if target_points_m is not None:
        for idx_p, raw_pt in enumerate(sequence(target_points_m, "target_points_m")):
            pt_obj = mapping(raw_pt, f"target_points_m[{idx_p}]")
            pt_name = text(pt_obj.get("name", f"point_{idx_p + 1}"), f"target_points_m[{idx_p}].name")
            coords = sequence(pt_obj.get("xyz_m"), f"target_points_m[{idx_p}].xyz_m")
            if len(coords) not in (2, 3) or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v))
                for v in coords
            ):
                raise InputError(f"target_points_m[{idx_p}].xyz_m must be [x, y] or [x, y, z] in meters")
            tgt_points.append((pt_name, np.array([float(v) for v in coords], dtype=float)))

    model = _read_ifc(source)
    schema = str(model.schema)
    unit = _unit_name(model)
    known_schema = ifcopenshell.schema_by_name(schema)
    for cls in (*classes, *tgt_classes):
        try:
            known_schema.declaration_by_name(cls)
        except RuntimeError as exc:
            raise InputError(f"unknown IFC class: {cls}") from exc

    # Optional system membership filter
    allowed_system_steps: set[int] | None = None
    if system_name is not None:
        sys_needle = text(system_name, "system_name").lower()
        allowed_system_steps = set()
        for rel in model.by_type("IfcRelAssignsToGroup"):
            grp = getattr(rel, "RelatingGroup", None)
            if grp is not None and grp.is_a("IfcSystem") and sys_needle in (grp.Name or "").lower():
                for obj in getattr(rel, "RelatedObjects", None) or ():
                    allowed_system_steps.add(obj.id())

    seen_steps: set[int] = set()
    selected: list[Any] = []
    for cls in classes:
        for el in model.by_type(cls):
            if el.id() in seen_steps:
                continue
            if allowed_system_steps is not None and el.id() not in allowed_system_steps:
                continue
            seen_steps.add(el.id())
            selected.append(el)

    truncated_count = max(0, len(selected) - max_elements)
    selected = selected[:max_elements]
    step_to_gid: dict[int, str] = {}
    info: dict[str, dict[str, Any]] = {}
    entities_by_gid: dict[str, Any] = {}
    shapes: list[Any] = []
    unrenderable: list[dict[str, str]] = []

    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)

    from engineering.common.visual_geometry.ifc_geometry import IFC_GEOM_LOCK

    pset_coverage: Counter[str] = Counter()
    element_psets: dict[str, dict[str, dict[str, Any]]] = {}

    network_meshes: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    with IFC_GEOM_LOCK:
        for el in selected:
            gid = el.GlobalId or f"#{el.id()}"
            step_to_gid[el.id()] = gid
            try:
                raw_psets = ifcopenshell.util.element.get_psets(el)
            except Exception:
                raw_psets = {}
            clean_psets = {
                pname: {k: v for k, v in props.items() if k != "id"}
                for pname, props in raw_psets.items() if isinstance(props, dict)
            }
            element_psets[gid] = clean_psets
            for pname in clean_psets:
                pset_coverage[pname] += 1

            lo = hi = center = None
            axis_metrics = None
            xy_hull = None
            if el.Representation is not None:
                try:
                    shape = ifcopenshell.geom.create_shape(settings, el)
                    verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
                    if len(verts) and np.all(np.isfinite(verts)):
                        lo = verts.min(axis=0)
                        hi = verts.max(axis=0)
                        center = 0.5 * (lo + hi)
                        axis_metrics = _principal_axis_metrics(verts)
                        try:
                            hull_pts = verts[::max(1, len(verts) // 128), :2]
                            xy_hull = MultiPoint(hull_pts).convex_hull
                        except Exception:  # pylint: disable=broad-exception-caught
                            xy_hull = None
                        if tgt_classes or tgt_points:
                            faces = np.asarray(shape.geometry.faces, dtype=int).reshape(-1, 3)
                            if len(faces) > 2048:
                                faces = faces[::max(1, len(faces) // 2048)][:2048]
                            tris = verts[faces] if len(faces) else np.empty((0, 3, 3), dtype=float)
                            network_meshes[gid] = (_mesh_sample_points(verts, tris, max_pts=160), tris)
                        entities_by_gid[gid] = el
                        shapes.append(shape)
                    else:
                        unrenderable.append({"id": gid, "ifc_class": el.is_a(), "reason": "empty or non-finite vertices"})
                except RuntimeError as exc:
                    unrenderable.append({"id": gid, "ifc_class": el.is_a(), "reason": str(exc)[:120]})
            else:
                unrenderable.append({"id": gid, "ifc_class": el.is_a(), "reason": "missing geometric representation"})

            info[gid] = {
                "id": gid,
                "ifc_class": el.is_a(),
                "name": el.Name or "",
                "lo": lo,
                "hi": hi,
                "center_m": [round(float(v), 4) for v in center] if center is not None else None,
                "metrics": axis_metrics,
                "xy_hull": xy_hull,
            }

    # Build graph edges: explicit IFC port/element connections + geometric proximity.
    adj: dict[str, set[str]] = {gid: set() for gid in info}
    explicit_edges: set[tuple[str, str]] = set()
    geom_edges: set[tuple[str, str]] = set()

    port_owner = _port_owner_map(model)
    for rel in model.by_type("IfcRelConnectsPorts"):
        pa = getattr(rel, "RelatingPort", None)
        pb = getattr(rel, "RelatedPort", None)
        if pa is None or pb is None:
            continue
        ea = port_owner.get(pa.id())
        eb = port_owner.get(pb.id())
        if ea in step_to_gid and eb in step_to_gid and ea != eb:
            ga, gb = step_to_gid[ea], step_to_gid[eb]
            edge = (ga, gb) if ga < gb else (gb, ga)
            explicit_edges.add(edge)
            adj[ga].add(gb)
            adj[gb].add(ga)

    for rel in model.by_type("IfcRelConnectsElements"):
        ea = getattr(rel, "RelatingElement", None)
        eb = getattr(rel, "RelatedElement", None)
        if ea is not None and eb is not None and ea.id() in step_to_gid and eb.id() in step_to_gid and ea.id() != eb.id():
            ga, gb = step_to_gid[ea.id()], step_to_gid[eb.id()]
            edge = (ga, gb) if ga < gb else (gb, ga)
            explicit_edges.add(edge)
            adj[ga].add(gb)
            adj[gb].add(ga)

    # Geometric connectivity via IfcOpenShell BVH tree (or AABB fallback)
    gap_m = gap_mm / 1000.0
    if len(entities_by_gid) >= 2 and shapes:
        if use_solid_distance:
            with IFC_GEOM_LOCK:
                tree = ifcopenshell.geom.tree()
                for shape in shapes:
                    tree.add_element(shape)
                ent_list = list(entities_by_gid.values())
                for hit in tree.clash_collision_many(ent_list, ent_list, True):
                    ga = ifcopenshell.entity_instance(hit.a).GlobalId
                    gb = ifcopenshell.entity_instance(hit.b).GlobalId
                    if ga in adj and gb in adj and ga != gb:
                        edge = (ga, gb) if ga < gb else (gb, ga)
                        if edge not in explicit_edges:
                            geom_edges.add(edge)
                        adj[ga].add(gb)
                        adj[gb].add(ga)
                for hit in tree.clash_clearance_many(ent_list, ent_list, max(gap_m, 1e-5), True):
                    ga = ifcopenshell.entity_instance(hit.a).GlobalId
                    gb = ifcopenshell.entity_instance(hit.b).GlobalId
                    if ga in adj and gb in adj and ga != gb:
                        edge = (ga, gb) if ga < gb else (gb, ga)
                        if edge not in explicit_edges:
                            geom_edges.add(edge)
                        adj[ga].add(gb)
                        adj[gb].add(ga)
        else:
            rendered = [item for item in info.values() if item["lo"] is not None]
            rendered.sort(key=lambda it: float(it["lo"][0]))
            for i, a in enumerate(rendered):
                for j in range(i + 1, len(rendered)):
                    b = rendered[j]
                    if float(b["lo"][0]) > float(a["hi"][0]) + gap_m:
                        break
                    if all(
                        float(a["lo"][k]) <= float(b["hi"][k]) + gap_m
                        and float(b["lo"][k]) <= float(a["hi"][k]) + gap_m
                        for k in range(3)
                    ):
                        ga, gb = a["id"], b["id"]
                        edge = (ga, gb) if ga < gb else (gb, ga)
                        if edge not in explicit_edges:
                            geom_edges.add(edge)
                        adj[ga].add(gb)
                        adj[gb].add(ga)

    # Connected components
    visited: set[str] = set()
    components: list[dict[str, Any]] = []
    for gid in sorted(adj):
        if gid in visited:
            continue
        q: deque[str] = deque([gid])
        visited.add(gid)
        members: list[str] = []
        while q:
            cur = q.popleft()
            members.append(cur)
            for nxt in sorted(adj[cur]):
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
        cls_counts = Counter(info[m]["ifc_class"] for m in members)
        z_los = [float(info[m]["lo"][2]) for m in members if info[m]["lo"] is not None]
        z_his = [float(info[m]["hi"][2]) for m in members if info[m]["hi"] is not None]
        tot_len = sum(
            info[m]["metrics"]["length_m"]
            for m in members
            if info[m]["metrics"] is not None and (
                info[m]["ifc_class"].endswith("Segment") or info[m]["metrics"]["aspect_ratio"] >= 2.0
            )
        )
        comp_open = [m for m in members if len(adj[m]) == 1]
        components.append({
            "element_count": len(members),
            "classes": dict(sorted(cls_counts.items())),
            "total_linear_length_m": round(tot_len, 4),
            "z_range_m": [round(min(z_los), 4), round(max(z_his), 4)] if z_los else None,
            "open_end_count": len(comp_open),
            "open_end_ids": comp_open[:25],
            "sample_ids": members[:15],
        })
    components.sort(key=lambda c: (-c["element_count"], c["sample_ids"][0]))
    for idx, comp in enumerate(components, 1):
        comp["component_id"] = idx

    isolated = [
        {"id": gid, "ifc_class": info[gid]["ifc_class"], "name": info[gid]["name"], "center_m": info[gid]["center_m"]}
        for gid in sorted(adj) if len(adj[gid]) == 0
    ]
    open_ends = [
        {"id": gid, "ifc_class": info[gid]["ifc_class"], "name": info[gid]["name"], "center_m": info[gid]["center_m"]}
        for gid in sorted(adj) if len(adj[gid]) == 1
    ]

    # Slope analysis on linear elements (vertical risers/drops >= 75 deg reported separately from horizontal grade outliers)
    linear_segments: list[dict[str, Any]] = []
    slope_outliers: list[dict[str, Any]] = []
    vertical_risers: list[dict[str, Any]] = []
    for gid in sorted(info):
        m = info[gid]["metrics"]
        if m is None:
            continue
        is_linear = info[gid]["ifc_class"].endswith("Segment") or m["aspect_ratio"] >= 2.5
        if not is_linear:
            continue
        row = {
            "id": gid, "ifc_class": info[gid]["ifc_class"], "name": info[gid]["name"],
            "length_m": m["length_m"], "horizontal_run_m": m["horizontal_run_m"],
            "vertical_rise_m": m["vertical_rise_m"], "slope_pct": m["slope_pct"],
            "slope_deg": m["slope_deg"],
        }
        linear_segments.append(row)
        sp = m["slope_pct"]
        if sp is None or m["slope_deg"] >= 75.0:
            vertical_risers.append(row)
            continue
        if (min_slope_pct is not None and sp < min_slope_pct) or (
            max_slope_pct is not None and sp > max_slope_pct
        ):
            slope_outliers.append(row)

    # Property-set audit
    property_audit: list[dict[str, Any]] = []
    for spec in req_props:
        if "." in spec:
            pset_name, prop_name = spec.split(".", 1)
            present, null_ids, missing_ids = 0, [], []
            for gid in sorted(element_psets):
                props = element_psets[gid].get(pset_name)
                if props is None or prop_name not in props:
                    missing_ids.append(gid)
                elif props[prop_name] is None or (isinstance(props[prop_name], str) and not props[prop_name].strip()):
                    null_ids.append(gid)
                else:
                    present += 1
            property_audit.append({
                "requirement": spec, "present_count": present,
                "null_or_empty_count": len(null_ids), "missing_count": len(missing_ids),
                "null_or_empty_ids": null_ids[:100], "missing_ids": missing_ids[:100],
            })
        else:
            missing_ids = [gid for gid in sorted(element_psets) if spec not in element_psets[gid]]
            property_audit.append({
                "requirement": spec, "present_count": len(element_psets) - len(missing_ids),
                "missing_count": len(missing_ids), "missing_ids": missing_ids[:100],
            })

    # Per-class world-Z elevation summary and optional forbidden clear-height band audit
    class_z_bounds: dict[str, list[float]] = {}
    z_band_violations: list[dict[str, Any]] = []
    z_band_by_class: Counter[str] = Counter()
    for item in info.values():
        if item["lo"] is None or item["hi"] is None:
            continue
        cls_name = item["ifc_class"]
        z0, z1 = float(item["lo"][2]), float(item["hi"][2])
        if cls_name not in class_z_bounds:
            class_z_bounds[cls_name] = [1.0, z0, z1]
        else:
            class_z_bounds[cls_name][0] += 1.0
            class_z_bounds[cls_name][1] = min(class_z_bounds[cls_name][1], z0)
            class_z_bounds[cls_name][2] = max(class_z_bounds[cls_name][2], z1)
        if z_band is not None and z0 < z_band[1] - 1e-4 and z1 > z_band[0] + 1e-4:
            z_band_by_class[cls_name] += 1
            z_band_violations.append({
                "id": item["id"],
                "ifc_class": cls_name,
                "name": item["name"],
                "z_min_m": round(z0, 4),
                "z_max_m": round(z1, 4),
            })
    elevation_by_class = {
        cls_name: {
            "count": int(vals[0]),
            "z_min_m": round(vals[1], 4),
            "z_max_m": round(vals[2], 4),
        }
        for cls_name, vals in sorted(class_z_bounds.items())
    }

    # Vertical stacking access headroom between plan-overlapping non-adjacent horizontal segments
    horiz_Linear = [
        info[gid] for gid in sorted(info)
        if info[gid]["lo"] is not None
        and info[gid]["metrics"] is not None
        and (info[gid]["ifc_class"].endswith("Segment") or info[gid]["metrics"]["aspect_ratio"] >= 2.5)
        and info[gid]["metrics"]["slope_deg"] < 75.0
    ]
    horiz_Linear.sort(key=lambda it: float(it["lo"][0]))
    stacked_pairs: list[dict[str, Any]] = []
    for idx_a, seg_a in enumerate(horiz_Linear):
        alo, ahi = seg_a["lo"], seg_a["hi"]
        ga = seg_a["id"]
        for idx_b in range(idx_a + 1, len(horiz_Linear)):
            seg_b = horiz_Linear[idx_b]
            blo, bhi = seg_b["lo"], seg_b["hi"]
            if float(blo[0]) >= float(ahi[0]) - 0.01:
                break
            gb = seg_b["id"]
            if gb in adj.get(ga, ()) or (adj.get(ga, set()) & adj.get(gb, set())):
                continue
            dx_ov = min(float(ahi[0]), float(bhi[0])) - max(float(alo[0]), float(blo[0]))
            dy_ov = min(float(ahi[1]), float(bhi[1])) - max(float(alo[1]), float(blo[1]))
            if dx_ov <= 0.01 or dy_ov <= 0.01:
                continue
            mid_za = 0.5 * (float(alo[2]) + float(ahi[2]))
            mid_zb = 0.5 * (float(blo[2]) + float(bhi[2]))
            lower, upper = (seg_a, seg_b) if mid_za <= mid_zb else (seg_b, seg_a)
            v_gap_mm = round((float(upper["lo"][2]) - float(lower["hi"][2])) * 1000.0, 1)
            # Only vertically stacked non-intersecting runs (upper above lower); solid overlaps belong to clash checks.
            if v_gap_mm < -0.5:
                continue
            ha, hb = seg_a.get("xy_hull"), seg_b.get("xy_hull")
            if ha is not None and hb is not None:
                try:
                    if not ha.intersects(hb) or ha.intersection(hb).area <= 1e-4:
                        continue
                except Exception:  # pylint: disable=broad-exception-caught
                    pass
            stacked_pairs.append({
                "lower_id": lower["id"],
                "lower_name": lower["name"],
                "lower_class": lower["ifc_class"],
                "lower_z_max_m": round(float(lower["hi"][2]), 4),
                "upper_id": upper["id"],
                "upper_name": upper["name"],
                "upper_class": upper["ifc_class"],
                "upper_z_min_m": round(float(upper["lo"][2]), 4),
                "vertical_gap_mm": v_gap_mm,
            })
    stacked_pairs.sort(key=lambda r: (r["vertical_gap_mm"], r["lower_id"], r["upper_id"]))
    min_achieved_stack_mm = stacked_pairs[0]["vertical_gap_mm"] if stacked_pairs else None
    stack_violations = (
        [p for p in stacked_pairs if p["vertical_gap_mm"] < req_stack_mm - 0.05]
        if req_stack_mm is not None else None
    )

    # Optional 3D consumer / service-entry reach audit
    reach_audit: dict[str, Any] | None = None
    if tgt_classes or tgt_points:
        reach_m = reach_mm / 1000.0
        net_items = [
            (gid, info[gid]["lo"], info[gid]["hi"], network_meshes.get(gid))
            for gid in sorted(info)
            if info[gid]["lo"] is not None and info[gid]["hi"] is not None
        ]

        def _nearest_network_dist_m(
            t_lo: np.ndarray, t_hi: np.ndarray,
            t_pts: np.ndarray | None, t_tris: np.ndarray | None,
            two_d: bool = False,
        ) -> tuple[float, str]:
            best_d = math.inf
            best_id = ""
            axes = 2 if two_d else 3
            for ngid, nlo, nhi, nmesh in net_items:
                gaps = [max(0.0, float(t_lo[a] - nhi[a]), float(nlo[a] - t_hi[a])) for a in range(axes)]
                aabb_d = math.sqrt(sum(g * g for g in gaps))
                if aabb_d >= best_d:
                    continue
                d_val = aabb_d
                if nmesh is not None and t_pts is not None and len(t_pts):
                    n_pts, n_tris = nmesh
                    cand_dists: list[float] = []
                    if len(n_tris):
                        cand_dists.append(_points_to_triangles_min_dist(t_pts[:, :axes], n_tris[:, :, :axes]))
                    if t_tris is not None and len(t_tris) and len(n_pts):
                        cand_dists.append(_points_to_triangles_min_dist(n_pts[:, :axes], t_tris[:, :, :axes]))
                    if cand_dists:
                        d_val = max(aabb_d, min(cand_dists))
                if d_val < best_d:
                    best_d = d_val
                    best_id = ngid
            return best_d, best_id

        target_results: list[dict[str, Any]] = []
        unreached: list[dict[str, Any]] = []
        seen_tgt_steps: set[int] = set(seen_steps)
        with IFC_GEOM_LOCK:
            for tcls in tgt_classes:
                for tel in model.by_type(tcls):
                    if tel.id() in seen_tgt_steps or tel.Representation is None:
                        continue
                    seen_tgt_steps.add(tel.id())
                    tgid = tel.GlobalId or f"#{tel.id()}"
                    tname = tel.Name or tgid
                    try:
                        tshape = ifcopenshell.geom.create_shape(settings, tel)
                        tverts = np.asarray(tshape.geometry.verts, dtype=float).reshape(-1, 3)
                        if not len(tverts) or not np.all(np.isfinite(tverts)):
                            continue
                        tfaces = np.asarray(tshape.geometry.faces, dtype=int).reshape(-1, 3)
                    except RuntimeError:
                        continue
                    if len(tfaces) > 1024:
                        tfaces = tfaces[::max(1, len(tfaces) // 1024)][:1024]
                    ttris = tverts[tfaces] if len(tfaces) else np.empty((0, 3, 3), dtype=float)
                    tpts = _mesh_sample_points(tverts, ttris, max_pts=96)
                    tlo, thi = tverts.min(axis=0), tverts.max(axis=0)
                    dist_m, near_id = _nearest_network_dist_m(tlo, thi, tpts, ttris, two_d=False)
                    rec = {
                        "target": tname,
                        "id": tgid,
                        "kind": tel.is_a(),
                        "distance_mm": round(dist_m * 1000.0, 1) if math.isfinite(dist_m) else None,
                        "nearest_element_id": near_id or None,
                        "reached": bool(dist_m <= reach_m),
                    }
                    target_results.append(rec)
                    if not rec["reached"]:
                        unreached.append(rec)

        for pt_name, coords in tgt_points:
            two_d = len(coords) == 2
            pt3 = np.array([coords[0], coords[1], 0.0 if two_d else coords[2]], dtype=float)
            dist_m, near_id = _nearest_network_dist_m(pt3, pt3, pt3.reshape(1, 3), None, two_d=two_d)
            rec = {
                "target": pt_name,
                "kind": "point_2d" if two_d else "point_3d",
                "xyz_m": [round(float(v), 4) for v in coords],
                "distance_mm": round(dist_m * 1000.0, 1) if math.isfinite(dist_m) else None,
                "nearest_element_id": near_id or None,
                "reached": bool(dist_m <= reach_m),
            }
            target_results.append(rec)
            if not rec["reached"]:
                unreached.append(rec)

        reach_audit = {
            "max_reach_mm": reach_mm,
            "target_count": len(target_results),
            "reached_count": len(target_results) - len(unreached),
            "unreached_count": len(unreached),
            "unreached_targets": unreached[:MAX_REPORTED],
            "targets": target_results[:MAX_REPORTED],
        }

    return {
        "source_path": ifc_path,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "schema": schema,
        "length_unit": unit,
        "selected_classes": classes,
        "system_name_filter": system_name,
        "gap_tolerance_mm": gap_mm,
        "element_count": len(info),
        "truncated_count": truncated_count,
        "unrenderable_count": len(unrenderable),
        "unrenderable": unrenderable[:100],
        "elevation_by_class": elevation_by_class,
        "forbidden_z_band_m": list(z_band) if z_band is not None else None,
        "z_band_violation_count": len(z_band_violations) if z_band is not None else None,
        "z_band_violations_by_class": dict(z_band_by_class) if z_band is not None else None,
        "z_band_violations": z_band_violations[:MAX_REPORTED] if z_band is not None else None,
        "stacked_pair_count": len(stacked_pairs),
        "min_achieved_vertical_stack_gap_mm": min_achieved_stack_mm,
        "tightest_stacked_pairs": [p for p in stacked_pairs if p["vertical_gap_mm"] <= 1000.0][:15],
        "min_vertical_stack_gap_mm": req_stack_mm,
        "vertical_stack_violation_count": len(stack_violations) if stack_violations is not None else None,
        "vertical_stack_violations": stack_violations[:MAX_REPORTED] if stack_violations is not None else None,
        "reach_audit": reach_audit,
        "port_or_rel_connection_count": len(explicit_edges),
        "geometric_connection_count": len(geom_edges),
        "component_count": len(components),
        "components": components[:MAX_REPORTED],
        "isolated_count": len(isolated),
        "isolated_elements": isolated[:MAX_REPORTED],
        "open_end_count": len(open_ends),
        "open_ends": open_ends[:MAX_REPORTED],
        "linear_segment_count": len(linear_segments),
        "vertical_riser_count": len(vertical_risers),
        "slope_outlier_count": len(slope_outliers) if (min_slope_pct is not None or max_slope_pct is not None) else None,
        "slope_outliers": slope_outliers[:MAX_REPORTED] if (min_slope_pct is not None or max_slope_pct is not None) else None,
        "linear_segments_sample": linear_segments[:50],
        "pset_coverage": dict(pset_coverage.most_common(50)),
        "property_audit": property_audit,
    }
