"""General 2D DXF geometry, layer, block-insert, text and Shapely spatial inspector."""

from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import math
from pathlib import Path
import re
import tempfile
from typing import Any

import ezdxf
from ezdxf import path as ezdxf_path, recover, units as dxf_units
from ezdxf.tools.text import plain_mtext
import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import nearest_points, unary_union

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

MAX_DXF_BYTES = 25_000_000
MAX_SPATIAL_PAIRS = 200
MAX_BLOCK_DEPTH = 6


def _load_dxf(source: bytes) -> ezdxf.document.Drawing:
    if len(source) > MAX_DXF_BYTES:
        raise InputError(f"DXF exceeds {MAX_DXF_BYTES // 1_000_000} MB limit")
    with tempfile.TemporaryDirectory() as folder:
        p = Path(folder, "drawing.dxf")
        p.write_bytes(source)
        try:
            doc, _ = recover.readfile(p)
        except (OSError, ezdxf.DXFError) as exc:
            raise InputError(f"could not open DXF: {exc}") from exc
    return doc


def _adaptive_sagitta(path_obj: Any) -> float:
    """Scale curve flattening tolerance with entity extent across mm, ft and m drawings."""
    try:
        ctrl = list(path_obj.control_vertices())
    except Exception:
        ctrl = []
    if len(ctrl) < 2:
        return 1e-4
    xs = [float(v.x) for v in ctrl]
    ys = [float(v.y) for v in ctrl]
    spread = max(max(xs) - min(xs), max(ys) - min(ys), 1e-6)
    return max(min(spread / 500.0, 0.05), 1e-5)


def _vxy(v: Any) -> tuple[float, float]:
    if hasattr(v, "x") and hasattr(v, "y"):
        return (float(v.x), float(v.y))
    return (float(v[0]), float(v[1]))


def _entity_to_shapely(entity: Any) -> list[Any]:
    """Convert a DXF geometric entity to 2D Shapely geometry objects."""
    dxftype = entity.dxftype()
    if dxftype == "POINT":
        loc = entity.dxf.location
        return [Point(float(loc.x), float(loc.y))]
    if dxftype == "LINE":
        s, e = entity.dxf.start, entity.dxf.end
        if math.hypot(e.x - s.x, e.y - s.y) <= 1e-12:
            return [Point(float(s.x), float(s.y))]
        return [LineString([(float(s.x), float(s.y)), (float(e.x), float(e.y))])]
    if dxftype == "CIRCLE":
        c = entity.dxf.center
        r = float(entity.dxf.radius)
        if r <= 0:
            return []
        return [Point(float(c.x), float(c.y)).buffer(r, quad_segs=64)]
    if dxftype in ("SOLID", "3DFACE", "TRACE"):
        pts = [(float(v.x), float(v.y)) for v in entity.wcs_vertices()]
        if len(pts) >= 3:
            poly = Polygon(pts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if not poly.is_empty:
                return [poly]
        return []
    if dxftype == "LEADER":
        pts = [_vxy(v) for v in getattr(entity, "vertices", ())]
        if len(pts) >= 2:
            return [LineString(pts)]
        return []
    if dxftype in ("MLEADER", "MULTILEADER"):
        geoms_ml: list[Any] = []
        ctx = getattr(entity, "context", None)
        for leader in getattr(ctx, "leaders", ()) or ():
            for lline in getattr(leader, "lines", ()) or ():
                pts = [_vxy(v) for v in getattr(lline, "vertices", ()) or ()]
                if len(pts) >= 2:
                    geoms_ml.append(LineString(pts))
        return geoms_ml
    if dxftype == "HATCH":
        geoms: list[Any] = []
        try:
            for p in ezdxf_path.from_hatch(entity):
                pts = [(float(v.x), float(v.y)) for v in p.flattening(_adaptive_sagitta(p))]
                if len(pts) >= 3:
                    poly = Polygon(pts)
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    if not poly.is_empty:
                        geoms.append(poly)
        except Exception:
            pass
        return geoms
    if dxftype in ("LWPOLYLINE", "POLYLINE", "ARC", "ELLIPSE", "SPLINE"):
        try:
            p = ezdxf_path.make_path(entity)
            pts = [(float(v.x), float(v.y)) for v in p.flattening(_adaptive_sagitta(p))]
        except Exception:
            return []
        if len(pts) < 2:
            return []
        is_closed = bool(getattr(entity, "closed", False) or getattr(entity, "is_closed", False))
        if not is_closed and len(pts) >= 4 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-6:
            is_closed = True
        if is_closed and len(pts) >= 3:
            poly = Polygon(pts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if not poly.is_empty:
                return [poly]
        return [LineString(pts)]
    return []


def _decode_dxf_codes(val: str) -> str:
    return (
        re.sub(r"%%c", "\u00d8", val, flags=re.I)
        .replace("%%d", "\u00b0").replace("%%D", "\u00b0")
        .replace("%%p", "\u00b1").replace("%%P", "\u00b1")
    )


def _clean_text(entity: Any) -> tuple[str, tuple[float, float], tuple[float, float] | None] | None:
    dxftype = entity.dxftype()
    if dxftype == "TEXT":
        val = _decode_dxf_codes(" ".join((entity.dxf.text or "").split()))
        pos = entity.dxf.insert
        return (val, (float(pos.x), float(pos.y)), None) if val else None
    if dxftype == "MTEXT":
        try:
            raw = entity.plain_text()
        except Exception:
            raw = getattr(entity, "text", "") or ""
        val = _decode_dxf_codes(" ".join(raw.split()))
        pos = entity.dxf.insert
        return (val, (float(pos.x), float(pos.y)), None) if val else None
    if dxftype in ("MLEADER", "MULTILEADER"):
        ctx = getattr(entity, "context", None)
        mtext_data = getattr(ctx, "mtext", None) if ctx is not None else None
        raw = getattr(mtext_data, "default_content", "") if mtext_data is not None else ""
        val = _decode_dxf_codes(" ".join(plain_mtext(raw).split())) if raw else ""
        if not val:
            return None
        ins = getattr(mtext_data, "insert", None) or getattr(ctx, "base_point", None)
        xy = _vxy(ins) if ins is not None else (0.0, 0.0)
        target_xy: tuple[float, float] | None = None
        for leader in getattr(ctx, "leaders", ()) or ():
            for lline in getattr(leader, "lines", ()) or ():
                verts = list(getattr(lline, "vertices", ()) or ())
                if verts:
                    target_xy = _vxy(verts[0])
                    break
            if target_xy is not None:
                break
        return val, xy, target_xy
    if dxftype == "DIMENSION":
        override = (entity.dxf.text or "").strip()
        try:
            meas = entity.get_measurement()
        except Exception:
            meas = None
        if override and override != "<>":
            val = _decode_dxf_codes(" ".join(override.split()))
        elif isinstance(meas, (int, float)) and math.isfinite(meas):
            val = f"{meas:.4g}"
        else:
            return None
        pos = getattr(entity.dxf, "text_midpoint", None) or getattr(entity.dxf, "defpoint", None)
        xy = (float(pos.x), float(pos.y)) if pos is not None else (0.0, 0.0)
        return val, xy, None
    return None


def _run_spatial_check(
    spec: dict[str, Any],
    geoms_by_layer: dict[str, list[tuple[str, str, Any]]],
    idx: int,
) -> dict[str, Any]:
    label = f"spatial_checks[{idx}]"
    item = mapping(spec, label)
    check_keys(item, {"layer_a", "layer_b", "mode"}, {"layer_a", "layer_b", "mode", "min_clearance", "tolerance", "name"}, label)
    mode = text(item["mode"], f"{label}.mode")
    if mode not in ("overlap", "touch", "clearance", "containment"):
        raise InputError(f"{label}.mode must be overlap, touch, clearance or containment")
    tol = number(item["tolerance"], f"{label}.tolerance", allow_zero=True) if "tolerance" in item else 1e-6
    min_clear = (
        number(item["min_clearance"], f"{label}.min_clearance", allow_zero=False)
        if mode == "clearance" else None
    )

    def resolve_layers(val: object, field: str) -> list[str]:
        if isinstance(val, str):
            return [text(val, field)]
        return [text(v, f"{field} item") for v in sequence(val, field)]

    layers_a = resolve_layers(item["layer_a"], f"{label}.layer_a")
    layers_b = resolve_layers(item["layer_b"], f"{label}.layer_b")
    items_a = [entry for lyr in layers_a for entry in geoms_by_layer.get(lyr, [])]
    items_b = [entry for lyr in layers_b for entry in geoms_by_layer.get(lyr, [])]
    same_set = set(layers_a) == set(layers_b)

    name = text(item["name"], f"{label}.name") if "name" in item else f"{'+'.join(layers_a)} vs {'+'.join(layers_b)} ({mode})"

    if mode == "containment":
        polys_b = [g for _, _, g in items_b if isinstance(g, (Polygon, MultiPolygon)) and not g.is_empty]
        if not polys_b:
            return {
                "name": name, "mode": mode, "layers_a": layers_a, "layers_b": layers_b,
                "checked_a": len(items_a), "container_polygons_b": 0,
                "inside_count": 0, "outside_count": len(items_a),
                "note": "layer_b contains no closed polygon geometry",
                "outside": [{"handle": h, "layer": lyr} for h, lyr, _ in items_a[:MAX_SPATIAL_PAIRS]],
            }
        container = unary_union(polys_b).buffer(tol)
        inside, outside = 0, []
        for h, lyr, g in items_a:
            if container.covers(g):
                inside += 1
            else:
                c = g.centroid
                outside.append({
                    "handle": h, "layer": lyr,
                    "xy": [round(float(c.x), 4), round(float(c.y), 4)],
                    "distance_outside": round(float(g.distance(container)), 4),
                    "partially_inside": bool(g.intersects(container)),
                })
        return {
            "name": name, "mode": mode, "layers_a": layers_a, "layers_b": layers_b,
            "checked_a": len(items_a), "container_polygons_b": len(polys_b),
            "inside_count": inside, "outside_count": len(outside),
            "outside_truncated": len(outside) > MAX_SPATIAL_PAIRS,
            "outside": outside[:MAX_SPATIAL_PAIRS],
        }

    hits: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    total_hits = 0
    min_dist_observed: float | None = None
    closest_pair_info: dict[str, Any] | None = None
    pad = min_clear if min_clear is not None else tol

    if items_a and items_b:
        geoms_b = [g for _, _, g in items_b]
        tree_b = shapely.STRtree(geoms_b)
        for i, (ha, la, ga) in enumerate(items_a):
            cand_indices = tree_b.query(ga, predicate="dwithin", distance=pad)
            for raw_j in cand_indices:
                j = int(raw_j)
                if same_set and j <= i:
                    continue
                hb, lb, gb = items_b[j]
                if same_set and ha == hb and i == j:
                    continue
                pk = (f"{ha}:{i}", f"{hb}:{j}") if not same_set else tuple(sorted((f"{ha}:{i}", f"{hb}:{j}")))
                if pk in seen_pairs:
                    continue
                dist = float(ga.distance(gb))
                if min_dist_observed is None or dist < min_dist_observed:
                    min_dist_observed = dist
                    pa, pb = nearest_points(ga, gb)
                    closest_pair_info = {
                        "handle_a": ha, "layer_a": la, "handle_b": hb, "layer_b": lb,
                        "distance": round(dist, 6),
                        "xy_a": [round(float(pa.x), 4), round(float(pa.y), 4)],
                        "xy_b": [round(float(pb.x), 4), round(float(pb.y), 4)],
                    }
                if mode == "overlap":
                    inter = ga.intersection(gb)
                    has_overlap = (
                        (inter.area > tol * tol)
                        or (inter.length > tol)
                        or (isinstance(ga, LineString) and isinstance(gb, LineString) and not inter.is_empty and not ga.touches(gb))
                    )
                    if not has_overlap:
                        continue
                    seen_pairs.add(pk)
                    total_hits += 1
                    if len(hits) < MAX_SPATIAL_PAIRS:
                        pt = inter.centroid
                        hits.append({
                            "handle_a": ha, "layer_a": la, "handle_b": hb, "layer_b": lb,
                            "overlap_area": round(float(inter.area), 6),
                            "overlap_length": round(float(inter.length), 6),
                            "xy": [round(float(pt.x), 4), round(float(pt.y), 4)],
                        })
                elif mode == "touch":
                    if dist > tol:
                        continue
                    seen_pairs.add(pk)
                    total_hits += 1
                    if len(hits) < MAX_SPATIAL_PAIRS:
                        inter = ga.intersection(gb)
                        pt = inter.centroid if not inter.is_empty else ga.centroid
                        hits.append({
                            "handle_a": ha, "layer_a": la, "handle_b": hb, "layer_b": lb,
                            "distance": round(dist, 6),
                            "overlap_area": round(float(inter.area), 6),
                            "xy": [round(float(pt.x), 4), round(float(pt.y), 4)],
                        })
                else:  # clearance
                    if min_clear is None or dist >= min_clear:
                        continue
                    seen_pairs.add(pk)
                    total_hits += 1
                    if len(hits) < MAX_SPATIAL_PAIRS:
                        pt = ga.centroid
                        hits.append({
                            "handle_a": ha, "layer_a": la, "handle_b": hb, "layer_b": lb,
                            "distance": round(dist, 6),
                            "touching_or_overlapping": dist <= tol,
                            "xy": [round(float(pt.x), 4), round(float(pt.y), 4)],
                        })

        # Even when 0 hits occur within `pad`, compute true minimum separation across distinct sets for margin reporting.
        if min_dist_observed is None and not same_set and mode in ("clearance", "touch"):
            idx_pairs, dists = tree_b.query_nearest([g for _, _, g in items_a], return_distance=True, all_matches=False)
            if len(dists):
                best_k = int(min(range(len(dists)), key=lambda k: float(dists[k])))
                ia = int(idx_pairs[0, best_k])
                ib = int(idx_pairs[1, best_k])
                ha, la, ga = items_a[ia]
                hb, lb, gb = items_b[ib]
                min_dist_observed = float(dists[best_k])
                pa, pb = nearest_points(ga, gb)
                closest_pair_info = {
                    "handle_a": ha, "layer_a": la, "handle_b": hb, "layer_b": lb,
                    "distance": round(min_dist_observed, 6),
                    "xy_a": [round(float(pa.x), 4), round(float(pa.y), 4)],
                    "xy_b": [round(float(pb.x), 4), round(float(pb.y), 4)],
                }

    return {
        "name": name, "mode": mode, "layers_a": layers_a, "layers_b": layers_b,
        "checked_a": len(items_a), "checked_b": len(items_b),
        **({"min_clearance": min_clear} if min_clear is not None else {}),
        **({"min_distance": round(min_dist_observed, 6), "closest_pair": closest_pair_info}
           if min_dist_observed is not None else {}),
        "hit_count": total_hits,
        "hits_truncated": total_hits > len(hits),
        "hits": hits,
    }


def inspect_dxf_geometry(
    dxf_path: str,
    source: bytes,
    *,
    layout: str = "Model",
    layers: list[str] | None = None,
    include_off_layers: bool = False,
    explode_blocks: bool = True,
    spatial_checks: list[dict[str, Any]] | None = None,
    max_text_items: int = 200,
    max_inserts: int = 200,
) -> dict[str, Any]:
    """Inspect a DXF layout's layers, units, extents, block inserts, cleaned text, lengths/areas and 2D spatial checks."""
    dxf_path = text(dxf_path, "dxf_path")
    layout = text(layout, "layout")
    if not isinstance(include_off_layers, bool):
        raise InputError("include_off_layers must be a boolean")
    if not isinstance(explode_blocks, bool):
        raise InputError("explode_blocks must be a boolean")
    if isinstance(max_text_items, bool) or not isinstance(max_text_items, int) or not 1 <= max_text_items <= 2000:
        raise InputError("max_text_items must be an integer from 1 to 2000")
    if isinstance(max_inserts, bool) or not isinstance(max_inserts, int) or not 1 <= max_inserts <= 2000:
        raise InputError("max_inserts must be an integer from 1 to 2000")
    layer_filter: set[str] | None = None
    if layers is not None:
        layer_filter = {text(v, "layers item") for v in sequence(layers, "layers")}
        if not layer_filter:
            raise InputError("layers must not be empty when provided")

    doc = _load_dxf(source)
    available_layouts = list(doc.layouts.names_in_taborder())
    if layout not in available_layouts:
        raise InputError(f"layout {layout!r} not found; available layouts: {', '.join(available_layouts)}")
    space = doc.layouts.get(layout)

    insunits = int(doc.header.get("$INSUNITS", 0) or 0)
    unit_name = dxf_units.unit_name(insunits) if insunits else "unspecified"
    unit_to_meters: float | None = None
    if insunits:
        try:
            unit_to_meters = float(dxf_units.conversion_factor(insunits, dxf_units.M))
        except Exception:
            unit_to_meters = None

    layer_states: dict[str, dict[str, bool]] = {}
    for lyr in doc.layers:
        layer_states[lyr.dxf.name] = {
            "on": bool(lyr.is_on()),
            "frozen": bool(lyr.is_frozen()),
        }

    def layer_active(name: str) -> bool:
        if layer_filter is not None and name not in layer_filter:
            return False
        if include_off_layers:
            return True
        st = layer_states.get(name)
        return True if st is None else (st["on"] and not st["frozen"])

    layer_counts: dict[str, Counter[str]] = defaultdict(Counter)
    layer_length: dict[str, float] = defaultdict(float)
    layer_area: dict[str, float] = defaultdict(float)
    geoms_by_layer: dict[str, list[tuple[str, str, Any]]] = defaultdict(list)
    block_counts: Counter[str] = Counter()
    inserts: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []
    viewports: list[dict[str, Any]] = []
    min_x, min_y, max_x, max_y = math.inf, math.inf, -math.inf, -math.inf

    def update_extents(g: Any) -> None:
        nonlocal min_x, min_y, max_x, max_y
        if g.is_empty:
            return
        x0, y0, x1, y1 = g.bounds
        min_x, min_y = min(min_x, x0), min(min_y, y0)
        max_x, max_y = max(max_x, x1), max(max_y, y1)

    def visit(entity: Any, depth: int, parent_layer: str | None = None) -> None:
        raw_layer = getattr(entity.dxf, "layer", "0") or "0"
        lyr = parent_layer if (parent_layer and raw_layer == "0") else raw_layer
        dxftype = entity.dxftype()
        if depth == 0:
            layer_counts[lyr][dxftype] += 1
        if dxftype == "VIEWPORT" and depth == 0:
            vp_id = int(getattr(entity.dxf, "id", 0) or 0)
            vp_w = float(getattr(entity.dxf, "width", 0.0) or 0.0)
            vp_h = float(getattr(entity.dxf, "height", 0.0) or 0.0)
            vh_model = float(getattr(entity.dxf, "view_height", 0.0) or 0.0)
            if vp_id != 1 and vp_w > 0 and vp_h > 0 and vh_model > 0:
                pc = entity.dxf.center
                mc = getattr(entity.dxf, "view_center_point", None)
                viewports.append({
                    "id": vp_id,
                    "layer": lyr,
                    "paper_center_xy": [round(float(pc.x), 4), round(float(pc.y), 4)],
                    "paper_size_xy": [round(vp_w, 4), round(vp_h, 4)],
                    "model_view_center_xy": [round(float(mc.x), 4), round(float(mc.y), 4)] if mc is not None else [0.0, 0.0],
                    "model_view_height": round(vh_model, 4),
                    "paper_to_model_scale": round(vp_h / vh_model, 6),
                })
            return
        if not layer_active(lyr):
            return

        if dxftype == "INSERT":
            bname = entity.dxf.name
            if (depth == 0 or explode_blocks) and not bname.startswith("*"):
                mcount = max(1, int(getattr(entity, "mcount", 1) or 1))
                block_counts[bname] += mcount
                attribs = {}
                for att in getattr(entity, "attribs", []):
                    tag = (att.dxf.tag or "").strip()
                    val = _decode_dxf_codes(" ".join((att.dxf.text or "").split()))
                    if tag and val:
                        attribs[tag] = val
                        if len(texts) < max_text_items:
                            pos = att.dxf.insert
                            texts.append({
                                "layer": att.dxf.layer or lyr, "type": "ATTRIB",
                                "tag": tag, "block": bname, "text": val,
                                "xy": [round(float(pos.x), 4), round(float(pos.y), 4)],
                            })
                if len(inserts) < max_inserts:
                    pos = entity.dxf.insert
                    array_meta = {}
                    if mcount > 1:
                        array_meta = {
                            "count": mcount,
                            "row_count": int(getattr(entity.dxf, "row_count", 1) or 1),
                            "col_count": int(getattr(entity.dxf, "column_count", 1) or 1),
                            "row_spacing": round(float(getattr(entity.dxf, "row_spacing", 0.0) or 0.0), 4),
                            "col_spacing": round(float(getattr(entity.dxf, "column_spacing", 0.0) or 0.0), 4),
                        }
                    inserts.append({
                        "name": bname, "layer": lyr, "handle": entity.dxf.handle,
                        "xy": [round(float(pos.x), 4), round(float(pos.y), 4)],
                        "rotation_deg": round(float(getattr(entity.dxf, "rotation", 0.0) or 0.0), 3),
                        "scale": [
                            round(float(getattr(entity.dxf, "xscale", 1.0) or 1.0), 4),
                            round(float(getattr(entity.dxf, "yscale", 1.0) or 1.0), 4),
                        ],
                        **({"nested_depth": depth} if depth > 0 else {}),
                        **array_meta,
                        **({"attribs": attribs} if attribs else {}),
                    })
            if explode_blocks and depth < MAX_BLOCK_DEPTH:
                try:
                    for sub in entity.virtual_entities():
                        visit(sub, depth + 1, parent_layer=lyr)
                except Exception:
                    pass
            return

        cleaned = _clean_text(entity)
        if cleaned is not None:
            val, xy, target_xy = cleaned
            if len(texts) < max_text_items:
                texts.append({
                    "layer": lyr, "type": dxftype, "text": val,
                    "xy": [round(xy[0], 4), round(xy[1], 4)],
                    **({"target_xy": [round(target_xy[0], 4), round(target_xy[1], 4)]} if target_xy is not None else {}),
                })
        # Note: MLEADER also contributes leader line segments below when present.
        if cleaned is not None and dxftype not in ("MLEADER", "MULTILEADER"):
            return

        handle = getattr(entity.dxf, "handle", "") or ""
        for g in _entity_to_shapely(entity):
            update_extents(g)
            geoms_by_layer[lyr].append((handle, lyr, g))
            if isinstance(g, (Polygon, MultiPolygon)):
                layer_area[lyr] += float(g.area)
                layer_length[lyr] += float(g.exterior.length) if isinstance(g, Polygon) else float(g.length)
            elif isinstance(g, LineString):
                layer_length[lyr] += float(g.length)

    for entity in space:
        visit(entity, 0)

    all_layer_names = sorted(set(layer_states) | set(layer_counts) | set(geoms_by_layer))
    layer_summary = []
    for name in all_layer_names:
        if layer_filter is not None and name not in layer_filter:
            continue
        st = layer_states.get(name, {"on": True, "frozen": False})
        counts = layer_counts.get(name, Counter())
        layer_summary.append({
            "name": name,
            "on": st["on"],
            "frozen": st["frozen"],
            "entity_count": sum(counts.values()),
            "entity_types": dict(sorted(counts.items())),
            "total_length": round(layer_length.get(name, 0.0), 4),
            "total_area": round(layer_area.get(name, 0.0), 4),
        })

    spatial_results = []
    if spatial_checks is not None:
        for idx, spec in enumerate(sequence(spatial_checks, "spatial_checks")):
            spatial_results.append(_run_spatial_check(spec, geoms_by_layer, idx))

    extents = None
    if math.isfinite(min_x):
        extents = {
            "min_xy": [round(min_x, 4), round(min_y, 4)],
            "max_xy": [round(max_x, 4), round(max_y, 4)],
            "size_xy": [round(max_x - min_x, 4), round(max_y - min_y, 4)],
        }

    return {
        "source_path": dxf_path,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "layout": layout,
        "available_layouts": available_layouts,
        "units": unit_name,
        "unit_to_meters": unit_to_meters,
        "extents": extents,
        "layer_count": len(layer_summary),
        "layers": layer_summary,
        "block_counts": dict(block_counts.most_common(100)),
        "insert_count": sum(block_counts.values()),
        "inserts": inserts,
        "text_count": len(texts),
        "texts": texts,
        **({"viewports": viewports} if viewports else {}),
        "spatial_results": spatial_results,
    }
