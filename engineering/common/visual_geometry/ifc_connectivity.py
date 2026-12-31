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

from engineering.common.validation import InputError, number, sequence, text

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
    max_elements: int = 2000,
) -> dict[str, Any]:
    """Audit 3D IFC element connectivity, disconnected islands, open ends, slopes, elevations and property sets."""
    ifc_path = text(ifc_path, "ifc_path")
    gap_mm = number(gap_tolerance_mm, "gap_tolerance_mm", allow_zero=True)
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

    model = _read_ifc(source)
    schema = str(model.schema)
    unit = _unit_name(model)
    known_schema = ifcopenshell.schema_by_name(schema)
    for cls in classes:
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
            if el.Representation is not None:
                try:
                    shape = ifcopenshell.geom.create_shape(settings, el)
                    verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
                    if len(verts) and np.all(np.isfinite(verts)):
                        lo = verts.min(axis=0)
                        hi = verts.max(axis=0)
                        center = 0.5 * (lo + hi)
                        axis_metrics = _principal_axis_metrics(verts)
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

    # Slope analysis on linear elements
    linear_segments: list[dict[str, Any]] = []
    slope_outliers: list[dict[str, Any]] = []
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
        if (min_slope_pct is not None and (sp is None or sp < min_slope_pct)) or (
            max_slope_pct is not None and (sp is None or sp > max_slope_pct)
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
        "port_or_rel_connection_count": len(explicit_edges),
        "geometric_connection_count": len(geom_edges),
        "component_count": len(components),
        "components": components[:MAX_REPORTED],
        "isolated_count": len(isolated),
        "isolated_elements": isolated[:MAX_REPORTED],
        "open_end_count": len(open_ends),
        "open_ends": open_ends[:MAX_REPORTED],
        "linear_segment_count": len(linear_segments),
        "slope_outlier_count": len(slope_outliers) if (min_slope_pct is not None or max_slope_pct is not None) else None,
        "slope_outliers": slope_outliers[:MAX_REPORTED] if (min_slope_pct is not None or max_slope_pct is not None) else None,
        "linear_segments_sample": linear_segments[:50],
        "pset_coverage": dict(pset_coverage.most_common(50)),
        "property_audit": property_audit,
    }
