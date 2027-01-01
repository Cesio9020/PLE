"""Declarative 2D DXF drawing builder and template-preserving editor via ezdxf."""

from __future__ import annotations

import math
from pathlib import Path
import tempfile
from typing import Any

import ezdxf
from ezdxf import recover, units as dxf_units
from ezdxf.enums import TextEntityAlignment

from engineering.common.validation import InputError, mapping, number, sequence, signed_number, text
from engineering.common.visual_geometry.dxf_inspect import MAX_DXF_BYTES, inspect_dxf_geometry

_UNIT_MAP: dict[str, int] = {
    "UNITLESS": 0,
    "NONE": 0,
    "IN": dxf_units.IN,
    "INCH": dxf_units.IN,
    "INCHES": dxf_units.IN,
    "FT": dxf_units.FT,
    "FOOT": dxf_units.FT,
    "FEET": dxf_units.FT,
    "MM": dxf_units.MM,
    "MILLIMETER": dxf_units.MM,
    "MILLIMETERS": dxf_units.MM,
    "MILLIMETRE": dxf_units.MM,
    "MILLIMETRES": dxf_units.MM,
    "CM": dxf_units.CM,
    "M": dxf_units.M,
    "METER": dxf_units.M,
    "METERS": dxf_units.M,
    "METRE": dxf_units.M,
    "METRES": dxf_units.M,
}

_TEXT_ALIGN_MAP: dict[tuple[str, str], TextEntityAlignment] = {
    ("LEFT", "BASELINE"): TextEntityAlignment.LEFT,
    ("CENTER", "BASELINE"): TextEntityAlignment.CENTER,
    ("RIGHT", "BASELINE"): TextEntityAlignment.RIGHT,
    ("LEFT", "BOTTOM"): TextEntityAlignment.BOTTOM_LEFT,
    ("CENTER", "BOTTOM"): TextEntityAlignment.BOTTOM_CENTER,
    ("RIGHT", "BOTTOM"): TextEntityAlignment.BOTTOM_RIGHT,
    ("LEFT", "MIDDLE"): TextEntityAlignment.MIDDLE_LEFT,
    ("CENTER", "MIDDLE"): TextEntityAlignment.MIDDLE_CENTER,
    ("RIGHT", "MIDDLE"): TextEntityAlignment.MIDDLE_RIGHT,
    ("LEFT", "TOP"): TextEntityAlignment.TOP_LEFT,
    ("CENTER", "TOP"): TextEntityAlignment.TOP_CENTER,
    ("RIGHT", "TOP"): TextEntityAlignment.TOP_RIGHT,
}

_MTEXT_ATTACH_MAP: dict[tuple[str, str], int] = {
    ("LEFT", "TOP"): 1,
    ("CENTER", "TOP"): 2,
    ("RIGHT", "TOP"): 3,
    ("LEFT", "MIDDLE"): 4,
    ("CENTER", "MIDDLE"): 5,
    ("RIGHT", "MIDDLE"): 6,
    ("LEFT", "BOTTOM"): 7,
    ("CENTER", "BOTTOM"): 8,
    ("RIGHT", "BOTTOM"): 9,
    ("LEFT", "BASELINE"): 7,
    ("CENTER", "BASELINE"): 8,
    ("RIGHT", "BASELINE"): 9,
}


def _xy(raw: Any, label: str) -> tuple[float, float]:
    seq = sequence(raw, label)
    if len(seq) < 2:
        raise InputError(f"{label} must be [x, y]")
    return (
        float(signed_number(seq[0], f"{label}[0]")),
        float(signed_number(seq[1], f"{label}[1]")),
    )


def _ensure_layer(
    doc: ezdxf.document.Drawing,
    layer_name: str,
    *,
    color: int | None = None,
    linetype: str | None = None,
    missing_linetypes: set[str] | None = None,
) -> None:
    if not layer_name:
        return
    if layer_name not in doc.layers:
        kw: dict[str, Any] = {}
        if color is not None:
            kw["color"] = int(color)
        if linetype is not None:
            if linetype in doc.linetypes:
                kw["linetype"] = linetype
            elif missing_linetypes is not None:
                missing_linetypes.add(linetype)
        doc.layers.add(layer_name, **kw)
    else:
        lyr = doc.layers.get(layer_name)
        if color is not None:
            lyr.color = int(color)
        if linetype is not None:
            if linetype in doc.linetypes:
                lyr.dxf.linetype = linetype
            elif missing_linetypes is not None:
                missing_linetypes.add(linetype)


def _dxf_attribs(
    doc: ezdxf.document.Drawing,
    item: dict[str, Any],
    default_layer: str,
    missing_linetypes: set[str] | None = None,
) -> dict[str, Any]:
    layer = str(item.get("layer") or default_layer or "0").strip() or "0"
    _ensure_layer(doc, layer)
    attrs: dict[str, Any] = {"layer": layer}
    if item.get("color") is not None:
        attrs["color"] = int(number(item["color"], "color"))
    if item.get("linetype") is not None:
        lt = str(item["linetype"]).strip()
        if lt in doc.linetypes:
            attrs["linetype"] = lt
        elif missing_linetypes is not None and lt:
            missing_linetypes.add(lt)
    return attrs


def _add_text_item(doc: ezdxf.document.Drawing, space: Any, item: dict[str, Any], default_layer: str, label: str) -> None:
    content = str(item.get("text", ""))
    if not content:
        return
    pos = _xy(item.get("xy"), f"{label}.xy")
    height = float(number(item.get("height", 2.5), f"{label}.height"))
    rot = float(signed_number(item.get("rotation_deg", 0.0), f"{label}.rotation_deg"))
    halign = str(item.get("halign", "LEFT")).strip().upper()
    valign = str(item.get("valign", "BASELINE")).strip().upper()
    attrs = _dxf_attribs(doc, item, default_layer)
    if item.get("style") is not None and str(item["style"]) in doc.styles:
        attrs["style"] = str(item["style"])

    use_mtext = bool(item.get("mtext", "\n" in content))
    if use_mtext:
        mt_attrs = dict(attrs)
        mt_attrs["char_height"] = height
        mt_attrs["attachment_point"] = _MTEXT_ATTACH_MAP.get((halign, valign), 1)
        if rot:
            mt_attrs["rotation"] = rot
        if item.get("width") is not None:
            mt_attrs["width"] = float(number(item["width"], f"{label}.width"))
        mt = space.add_mtext(content.replace("\n", "\\P"), dxfattribs=mt_attrs)
        mt.dxf.insert = (pos[0], pos[1], 0.0)
    else:
        t_attrs = dict(attrs)
        t_attrs["height"] = height
        if rot:
            t_attrs["rotation"] = rot
        align_enum = _TEXT_ALIGN_MAP.get((halign, valign), TextEntityAlignment.LEFT)
        txt = space.add_text(content, dxfattribs=t_attrs)
        txt.set_placement(pos, align=align_enum)


def _rect_points(item: dict[str, Any], label: str) -> list[tuple[float, float]]:
    if item.get("min_xy") is not None and item.get("max_xy") is not None:
        x0, y0 = _xy(item["min_xy"], f"{label}.min_xy")
        x1, y1 = _xy(item["max_xy"], f"{label}.max_xy")
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    cx, cy = _xy(item.get("center_xy"), f"{label}.center_xy")
    w, h = _xy(item.get("size_xy"), f"{label}.size_xy")
    if w <= 0 or h <= 0:
        raise InputError(f"{label}.size_xy width and height must be positive")
    rot = math.radians(float(signed_number(item.get("rotation_deg", 0.0), f"{label}.rotation_deg")))
    c_r, s_r = math.cos(rot), math.sin(rot)
    hw, hh = 0.5 * w, 0.5 * h
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return [(cx + dx * c_r - dy * s_r, cy + dx * s_r + dy * c_r) for dx, dy in corners]


def _populate_geometry(doc: ezdxf.document.Drawing, space: Any, spec: dict[str, Any], default_layer: str, prefix: str = "") -> dict[str, int]:
    counts = {
        "lines": 0,
        "polylines": 0,
        "rectangles": 0,
        "circles": 0,
        "arcs": 0,
        "hatches": 0,
        "texts": 0,
        "schedule_cells": 0,
        "leaders": 0,
        "dimensions": 0,
        "block_inserts": 0,
    }

    for i, raw in enumerate(sequence(spec.get("lines", []), f"{prefix}lines")):
        it = mapping(raw, f"{prefix}lines[{i}]")
        p1 = _xy(it.get("start_xy"), f"{prefix}lines[{i}].start_xy")
        p2 = _xy(it.get("end_xy"), f"{prefix}lines[{i}].end_xy")
        space.add_line(p1, p2, dxfattribs=_dxf_attribs(doc, it, default_layer))
        counts["lines"] += 1

    for i, raw in enumerate(sequence(spec.get("polylines", []), f"{prefix}polylines")):
        it = mapping(raw, f"{prefix}polylines[{i}]")
        pts_raw = sequence(it.get("points_xy"), f"{prefix}polylines[{i}].points_xy")
        if len(pts_raw) < 2:
            raise InputError(f"{prefix}polylines[{i}].points_xy requires at least 2 vertices")
        has_bulge = any(len(sequence(p, "vertex")) >= 3 for p in pts_raw)
        attrs = _dxf_attribs(doc, it, default_layer)
        if it.get("const_width") is not None:
            attrs["const_width"] = float(number(it["const_width"], f"{prefix}polylines[{i}].const_width"))
        closed = bool(it.get("closed", False))
        if has_bulge:
            pts_b = []
            for vi, p in enumerate(pts_raw):
                ps = sequence(p, f"{prefix}polylines[{i}].points_xy[{vi}]")
                x = float(signed_number(ps[0], "x"))
                y = float(signed_number(ps[1], "y"))
                b = float(signed_number(ps[2], "bulge")) if len(ps) >= 3 else 0.0
                pts_b.append((x, y, 0.0, 0.0, b))
            space.add_lwpolyline(pts_b, format="xyseb", close=closed, dxfattribs=attrs)
        else:
            pts_2 = [_xy(p, f"{prefix}polylines[{i}].points_xy[{vi}]") for vi, p in enumerate(pts_raw)]
            space.add_lwpolyline(pts_2, close=closed, dxfattribs=attrs)
        counts["polylines"] += 1

    for i, raw in enumerate(sequence(spec.get("rectangles", []), f"{prefix}rectangles")):
        it = mapping(raw, f"{prefix}rectangles[{i}]")
        pts = _rect_points(it, f"{prefix}rectangles[{i}]")
        attrs = _dxf_attribs(doc, it, default_layer)
        if it.get("const_width") is not None:
            attrs["const_width"] = float(number(it["const_width"], f"{prefix}rectangles[{i}].const_width"))
        space.add_lwpolyline(pts, close=True, dxfattribs=attrs)
        counts["rectangles"] += 1

    for i, raw in enumerate(sequence(spec.get("circles", []), f"{prefix}circles")):
        it = mapping(raw, f"{prefix}circles[{i}]")
        c = _xy(it.get("center_xy"), f"{prefix}circles[{i}].center_xy")
        if it.get("radius") is not None:
            r = float(number(it["radius"], f"{prefix}circles[{i}].radius"))
        else:
            r = 0.5 * float(number(it.get("diameter"), f"{prefix}circles[{i}].diameter"))
        if r <= 0:
            raise InputError(f"{prefix}circles[{i}] radius must be positive")
        space.add_circle(c, r, dxfattribs=_dxf_attribs(doc, it, default_layer))
        counts["circles"] += 1

    for i, raw in enumerate(sequence(spec.get("arcs", []), f"{prefix}arcs")):
        it = mapping(raw, f"{prefix}arcs[{i}]")
        c = _xy(it.get("center_xy"), f"{prefix}arcs[{i}].center_xy")
        r = float(number(it.get("radius"), f"{prefix}arcs[{i}].radius"))
        a0 = float(signed_number(it.get("start_angle_deg"), f"{prefix}arcs[{i}].start_angle_deg"))
        a1 = float(signed_number(it.get("end_angle_deg"), f"{prefix}arcs[{i}].end_angle_deg"))
        ccw = bool(it.get("ccw", True))
        space.add_arc(c, r, a0, a1, is_counter_clockwise=ccw, dxfattribs=_dxf_attribs(doc, it, default_layer))
        counts["arcs"] += 1

    for i, raw in enumerate(sequence(spec.get("hatches", []), f"{prefix}hatches")):
        it = mapping(raw, f"{prefix}hatches[{i}]")
        b_pts = [_xy(p, f"{prefix}hatches[{i}].boundary_xy[{vi}]") for vi, p in enumerate(sequence(it.get("boundary_xy"), f"{prefix}hatches[{i}].boundary_xy"))]
        if len(b_pts) < 3:
            raise InputError(f"{prefix}hatches[{i}].boundary_xy requires >= 3 vertices")
        hatch = space.add_hatch(dxfattribs=_dxf_attribs(doc, it, default_layer))
        pat = str(it.get("pattern", "SOLID")).strip().upper()
        if pat != "SOLID":
            sc = float(number(it.get("scale", 1.0), f"{prefix}hatches[{i}].scale"))
            ang = float(signed_number(it.get("angle_deg", 0.0), f"{prefix}hatches[{i}].angle_deg"))
            hatch.set_pattern_fill(pat, scale=sc, angle=ang)
        hatch.paths.add_polyline_path(b_pts, is_closed=True)
        counts["hatches"] += 1

    for i, raw in enumerate(sequence(spec.get("texts", []), f"{prefix}texts")):
        it = mapping(raw, f"{prefix}texts[{i}]")
        _add_text_item(doc, space, it, default_layer, f"{prefix}texts[{i}]")
        counts["texts"] += 1

    for i, raw in enumerate(sequence(spec.get("schedule_tables", []), f"{prefix}schedule_tables")):
        st = mapping(raw, f"{prefix}schedule_tables[{i}]")
        st_layer = str(st.get("layer") or default_layer or "0").strip() or "0"
        _ensure_layer(doc, st_layer)
        ox, oy = _xy(st.get("origin_xy", [0.0, 0.0]), f"{prefix}schedule_tables[{i}].origin_xy")
        th = float(number(st.get("text_height", 2.5), f"{prefix}schedule_tables[{i}].text_height"))
        mode = str(st.get("mode") or ("lines" if ("lines" in st or "records" in st) else "grid")).strip().lower()

        if mode in ("lines", "tag_key_value", "kv"):
            step_y = float(signed_number(st.get("row_step_y", -2.0 * th), f"{prefix}schedule_tables[{i}].row_step_y"))
            if step_y == 0:
                step_y = -2.0 * th
            use_mt = bool(st.get("mtext", False))
            line_strs: list[str] = []
            for ln in sequence(st.get("lines", []), f"{prefix}schedule_tables[{i}].lines"):
                if str(ln).strip():
                    line_strs.append(str(ln).strip())
            for r_i, rec_raw in enumerate(sequence(st.get("records", []), f"{prefix}schedule_tables[{i}].records")):
                rec = mapping(rec_raw, f"{prefix}schedule_tables[{i}].records[{r_i}]")
                r_tag = text(rec.get("tag"), f"{prefix}schedule_tables[{i}].records[{r_i}].tag")
                vals = mapping(rec.get("values"), f"{prefix}schedule_tables[{i}].records[{r_i}].values")
                for k, v in vals.items():
                    if v is not None:
                        line_strs.append(f"{r_tag} {k} {v}")
            for l_idx, s_val in enumerate(line_strs):
                _add_text_item(
                    doc,
                    space,
                    {"layer": st_layer, "text": s_val, "xy": [ox, oy + l_idx * step_y], "height": th, "mtext": use_mt},
                    st_layer,
                    f"schedule_tables[{i}].line[{l_idx}]",
                )
                counts["schedule_cells"] += 1
        elif mode == "grid":
            headers = [str(h) for h in sequence(st.get("headers", []), f"{prefix}schedule_tables[{i}].headers")]
            rows = [
                [("" if c is None else str(c)) for c in sequence(r, f"{prefix}schedule_tables[{i}].rows[{ri}]")]
                for ri, r in enumerate(sequence(st.get("rows", []), f"{prefix}schedule_tables[{i}].rows"))
            ]
            n_cols = max([len(headers), *[len(r) for r in rows], 0])
            if n_cols == 0:
                continue
            row_h = float(number(st.get("row_height", 2.2 * th), f"{prefix}schedule_tables[{i}].row_height"))
            pad_x = 0.6 * th
            if st.get("col_widths") is not None:
                col_w = [float(number(w, "col_width")) for w in sequence(st["col_widths"], f"{prefix}schedule_tables[{i}].col_widths")]
                if len(col_w) < n_cols:
                    col_w.extend([col_w[-1] if col_w else 12.0 * th] * (n_cols - len(col_w)))
            else:
                col_w = []
                for c_idx in range(n_cols):
                    max_chars = max(
                        [len(headers[c_idx]) if c_idx < len(headers) else 4]
                        + [len(r[c_idx]) if c_idx < len(r) else 0 for r in rows]
                    )
                    col_w.append(max(max_chars * 0.85 * th + 2.0 * pad_x, 5.0 * th))

            total_w = sum(col_w[:n_cols])
            border_layer = str(st.get("border_layer") or st_layer).strip() or st_layer
            _ensure_layer(doc, border_layer)
            draw_borders = bool(st.get("draw_borders", True))

            cur_y = oy
            title = str(st.get("title") or "").strip()
            if title:
                title_h = 1.25 * row_h
                if draw_borders:
                    space.add_lwpolyline(
                        [(ox, cur_y), (ox + total_w, cur_y), (ox + total_w, cur_y - title_h), (ox, cur_y - title_h)],
                        close=True,
                        dxfattribs={"layer": border_layer},
                    )
                _add_text_item(
                    doc,
                    space,
                    {
                        "layer": st_layer,
                        "text": title,
                        "xy": [ox + 0.5 * total_w, cur_y - 0.5 * title_h],
                        "height": 1.15 * th,
                        "halign": "CENTER",
                        "valign": "MIDDLE",
                    },
                    st_layer,
                    f"schedule_tables[{i}].title",
                )
                counts["schedule_cells"] += 1
                cur_y -= title_h

            all_grid_rows: list[list[str]] = []
            if headers:
                all_grid_rows.append(headers)
            all_grid_rows.extend(rows)
            n_grid_rows = len(all_grid_rows)
            total_h = n_grid_rows * row_h

            if draw_borders and n_grid_rows > 0:
                space.add_lwpolyline(
                    [(ox, cur_y), (ox + total_w, cur_y), (ox + total_w, cur_y - total_h), (ox, cur_y - total_h)],
                    close=True,
                    dxfattribs={"layer": border_layer},
                )
                for r_idx in range(1, n_grid_rows):
                    ry = cur_y - r_idx * row_h
                    space.add_line((ox, ry), (ox + total_w, ry), dxfattribs={"layer": border_layer})
                cx_acc = ox
                for c_idx in range(n_cols - 1):
                    cx_acc += col_w[c_idx]
                    space.add_line((cx_acc, cur_y), (cx_acc, cur_y - total_h), dxfattribs={"layer": border_layer})

            for r_idx, r_cells in enumerate(all_grid_rows):
                cy_mid = cur_y - (r_idx + 0.5) * row_h
                cx_acc = ox
                for c_idx in range(n_cols):
                    cell_txt = r_cells[c_idx].strip() if c_idx < len(r_cells) else ""
                    if cell_txt:
                        _add_text_item(
                            doc,
                            space,
                            {
                                "layer": st_layer,
                                "text": cell_txt,
                                "xy": [cx_acc + pad_x, cy_mid],
                                "height": th,
                                "halign": "LEFT",
                                "valign": "MIDDLE",
                            },
                            st_layer,
                            f"schedule_tables[{i}].r{r_idx}c{c_idx}",
                        )
                        counts["schedule_cells"] += 1
                    cx_acc += col_w[c_idx]
        else:
            raise InputError(f"{prefix}schedule_tables[{i}] unsupported mode {mode!r}; use 'grid' or 'lines'")

    for i, raw in enumerate(sequence(spec.get("leaders", []), f"{prefix}leaders")):
        it = mapping(raw, f"{prefix}leaders[{i}]")
        if it.get("points_xy") is not None:
            pts = [_xy(p, f"{prefix}leaders[{i}].points_xy[{vi}]") for vi, p in enumerate(sequence(it["points_xy"], f"{prefix}leaders[{i}].points_xy"))]
        else:
            pts = [
                _xy(it.get("target_xy"), f"{prefix}leaders[{i}].target_xy"),
                _xy(it.get("landing_xy"), f"{prefix}leaders[{i}].landing_xy"),
            ]
        if len(pts) < 2:
            raise InputError(f"{prefix}leaders[{i}] requires at least 2 vertices")
        attrs = _dxf_attribs(doc, it, default_layer)
        space.add_leader(pts, dxfattribs=attrs)
        note = str(it.get("text") or "").strip()
        if note:
            th = float(number(it.get("text_height", 2.5), f"{prefix}leaders[{i}].text_height"))
            dx = pts[-1][0] - pts[-2][0]
            halign = "LEFT" if dx >= 0 else "RIGHT"
            offset = (0.5 * th) if dx >= 0 else (-0.5 * th)
            _add_text_item(
                doc,
                space,
                {
                    "layer": attrs["layer"],
                    "text": note,
                    "xy": [pts[-1][0] + offset, pts[-1][1]],
                    "height": th,
                    "halign": halign,
                    "valign": "MIDDLE",
                    "mtext": True,
                },
                attrs["layer"],
                f"{prefix}leaders[{i}].text",
            )
        counts["leaders"] += 1

    for i, raw in enumerate(sequence(spec.get("dimensions", []), f"{prefix}dimensions")):
        it = mapping(raw, f"{prefix}dimensions[{i}]")
        p1 = _xy(it.get("p1_xy"), f"{prefix}dimensions[{i}].p1_xy")
        p2 = _xy(it.get("p2_xy"), f"{prefix}dimensions[{i}].p2_xy")
        attrs = _dxf_attribs(doc, it, default_layer)
        override: dict[str, Any] = {}
        if it.get("text_height") is not None:
            override["dimtxt"] = float(number(it["text_height"], f"{prefix}dimensions[{i}].text_height"))
            override["dimasz"] = 0.8 * override["dimtxt"]
        dim_text = str(it["text"]) if it.get("text") is not None else "<>"
        if it.get("distance") is not None:
            dist = float(signed_number(it["distance"], f"{prefix}dimensions[{i}].distance"))
            dim = space.add_aligned_dim(p1=p1, p2=p2, distance=dist, text=dim_text, override=override, dxfattribs=attrs)
        else:
            base = _xy(it.get("base_xy"), f"{prefix}dimensions[{i}].base_xy")
            ang = float(signed_number(it.get("angle_deg", 0.0), f"{prefix}dimensions[{i}].angle_deg"))
            dim = space.add_linear_dim(base=base, p1=p1, p2=p2, angle=ang, text=dim_text, override=override, dxfattribs=attrs)
        dim.render()
        counts["dimensions"] += 1

    for i, raw in enumerate(sequence(spec.get("block_inserts", []), f"{prefix}block_inserts")):
        it = mapping(raw, f"{prefix}block_inserts[{i}]")
        bname = text(it.get("name"), f"{prefix}block_inserts[{i}].name")
        if bname not in doc.blocks:
            raise InputError(f"block {bname!r} is not defined in DXF (define it in block_definitions or use a template block)")
        pos = _xy(it.get("xy"), f"{prefix}block_inserts[{i}].xy")
        attrs = _dxf_attribs(doc, it, default_layer)
        sc = float(number(it.get("scale", 1.0), f"{prefix}block_inserts[{i}].scale"))
        attrs["xscale"] = float(number(it.get("xscale", sc), f"{prefix}block_inserts[{i}].xscale"))
        attrs["yscale"] = float(number(it.get("yscale", sc), f"{prefix}block_inserts[{i}].yscale"))
        attrs["rotation"] = float(signed_number(it.get("rotation_deg", 0.0), f"{prefix}block_inserts[{i}].rotation_deg"))
        ins = space.add_blockref(bname, pos, dxfattribs=attrs)
        if it.get("attribs") is not None:
            att_map = {str(k): str(v) for k, v in mapping(it["attribs"], f"{prefix}block_inserts[{i}].attribs").items() if v is not None}
            if att_map:
                # Match existing ATTDEF tags case-insensitively before invoking add_auto_attribs
                blk_def = doc.blocks.get(bname)
                tag_case = {
                    ad.dxf.tag.upper(): ad.dxf.tag
                    for ad in (blk_def.query("ATTDEF") if blk_def is not None else ())
                }
                canon_map = {tag_case.get(k.upper(), k): v for k, v in att_map.items()}
                ins.add_auto_attribs(canon_map)
                existing_tags = {a.dxf.tag.upper() for a in ins.attribs}
                for tag_k, val_v in canon_map.items():
                    if tag_k.upper() not in existing_tags:
                        ins.add_attrib(tag_k, val_v, insert=pos, dxfattribs={"layer": attrs["layer"], "height": 2.0})
        counts["block_inserts"] += 1

    return counts


def build_dxf_drawing(
    spec_data: Any,
    *,
    template_dxf_bytes: bytes | None = None,
    output_dxf_path: str = "drawing.dxf",
) -> dict[str, Any]:
    """Create a new R2010+ DXF or edit an existing DXF template declaratively and verify readback."""
    spec = mapping(spec_data, "spec")
    template_nondefault_layers: set[str] = set()

    if template_dxf_bytes is not None:
        if len(template_dxf_bytes) > MAX_DXF_BYTES:
            raise InputError(f"template_dxf_path exceeds {MAX_DXF_BYTES // 1_000_000} MB limit")
        with tempfile.TemporaryDirectory() as folder:
            tp = Path(folder, "template.dxf")
            tp.write_bytes(template_dxf_bytes)
            try:
                doc, _ = recover.readfile(tp)
            except (OSError, ezdxf.DXFError) as exc:
                raise InputError(f"could not open template_dxf_path: {exc}") from exc
        template_nondefault_layers = {
            lyr.dxf.name for lyr in doc.layers
            if lyr.dxf.name.upper() not in ("0", "DEFPOINTS")
        }
    else:
        ver = str(spec.get("dxf_version", "R2010")).strip().upper()
        try:
            doc = ezdxf.new(dxfversion=ver, setup=True)
        except ezdxf.DXFValueError as exc:
            raise InputError(f"unsupported dxf_version {ver!r}: {exc}") from exc

    if spec.get("units") is not None:
        u_key = str(spec["units"]).strip().upper()
        if u_key not in _UNIT_MAP:
            raise InputError(f"unsupported DXF units {u_key!r}; use one of {sorted(_UNIT_MAP)}")
        doc.units = _UNIT_MAP[u_key]

    # 1. Layer definitions
    missing_linetypes: set[str] = set()
    for i, raw_lyr in enumerate(sequence(spec.get("layers", []), "layers")):
        if isinstance(raw_lyr, str):
            _ensure_layer(doc, raw_lyr.strip())
        else:
            lm = mapping(raw_lyr, f"layers[{i}]")
            lname = text(lm.get("name"), f"layers[{i}].name")
            col = int(number(lm["color"], f"layers[{i}].color")) if lm.get("color") is not None else None
            lt = str(lm["linetype"]).strip() if lm.get("linetype") is not None else None
            _ensure_layer(doc, lname, color=col, linetype=lt, missing_linetypes=missing_linetypes)
            if lm.get("off") is True:
                doc.layers.get(lname).off()
            elif lm.get("off") is False:
                doc.layers.get(lname).on()

    # 2. Custom block definitions
    for i, raw_blk in enumerate(sequence(spec.get("block_definitions", []), "block_definitions")):
        bm = mapping(raw_blk, f"block_definitions[{i}]")
        bname = text(bm.get("name"), f"block_definitions[{i}].name")
        base_pt = _xy(bm.get("base_xy", [0.0, 0.0]), f"block_definitions[{i}].base_xy")
        if bname in doc.blocks:
            if not bool(bm.get("overwrite", False)):
                raise InputError(f"block {bname!r} already exists in DXF; set overwrite: true to replace")
            doc.blocks.delete_block(bname, safe=False)
        blk = doc.blocks.new(name=bname, base_point=base_pt)
        _populate_geometry(doc, blk, bm, str(bm.get("layer", "0")), prefix=f"block_definitions[{i}].")
        for ai, raw_ad in enumerate(sequence(bm.get("attdefs", []), f"block_definitions[{i}].attdefs")):
            ad = mapping(raw_ad, f"block_definitions[{i}].attdefs[{ai}]")
            atag = text(ad.get("tag"), f"block_definitions[{i}].attdefs[{ai}].tag")
            axy = _xy(ad.get("xy", [0.0, 0.0]), f"block_definitions[{i}].attdefs[{ai}].xy")
            ah = float(number(ad.get("height", 2.0), f"block_definitions[{i}].attdefs[{ai}].height"))
            adef = str(ad.get("default", ""))
            blk.add_attdef(atag, insert=axy, text=adef, dxfattribs={"height": ah, "layer": str(ad.get("layer", "0"))})

    # 3. Select target layout
    layout_name = str(spec.get("layout", "Model")).strip() or "Model"
    if layout_name.lower() == "model":
        space = doc.modelspace()
        actual_layout_name = "Model"
    else:
        matched_layout = None
        for lyt in doc.layouts:
            if lyt.name == layout_name or lyt.name.lower() == layout_name.lower():
                matched_layout = lyt
                break
        if matched_layout is None:
            raise InputError(f"layout {layout_name!r} not found; available: {[l.name for l in doc.layouts]}")
        space = matched_layout
        actual_layout_name = matched_layout.name

    # 4. Optional layer clearing on target layout
    cleared_count = 0
    clear_layers = {text(c, "clear_layers item") for c in sequence(spec.get("clear_layers", []), "clear_layers")}
    if clear_layers:
        to_delete = [ent for ent in space if getattr(ent.dxf, "layer", "0") in clear_layers]
        for ent in to_delete:
            space.delete_entity(ent)
            cleared_count += 1

    # 5. Update existing INSERT ATTRIBs (e.g. title blocks across Model and Paper Space)
    updated_attribs = 0
    raw_ua = spec.get("update_attribs")
    if raw_ua is not None:
        rules: list[dict[str, Any]] = []
        if isinstance(raw_ua, dict):
            for k, v in raw_ua.items():
                if v is not None:
                    rules.append({"tag": str(k), "value": str(v)})
        else:
            for ui, item in enumerate(sequence(raw_ua, "update_attribs")):
                um = mapping(item, f"update_attribs[{ui}]")
                rules.append({
                    "tag": text(um.get("tag"), f"update_attribs[{ui}].tag"),
                    "value": str(um.get("value", "")),
                    "block_name": str(um["block_name"]).strip() if um.get("block_name") is not None else None,
                    "layout": str(um["layout"]).strip() if um.get("layout") is not None else None,
                })
        for lyt in doc.layouts:
            for ins in lyt.query("INSERT"):
                for rule in rules:
                    if rule.get("layout") and lyt.name.lower() != rule["layout"].lower():
                        continue
                    if rule.get("block_name") and ins.dxf.name.lower() != rule["block_name"].lower():
                        continue
                    for att in ins.attribs:
                        if att.dxf.tag.upper() == rule["tag"].upper():
                            att.dxf.text = rule["value"]
                            updated_attribs += 1

    # 6. Replace existing TEXT / MTEXT content
    replaced_texts = 0
    for ri, raw_rep in enumerate(sequence(spec.get("replace_texts", []), "replace_texts")):
        rm = mapping(raw_rep, f"replace_texts[{ri}]")
        needle = text(rm.get("find"), f"replace_texts[{ri}].find")
        repl = str(rm.get("replace", ""))
        exact = bool(rm.get("exact", False))
        lyr_filter = str(rm["layer"]).strip() if rm.get("layer") is not None else None
        for lyt in doc.layouts:
            for ent in lyt.query("TEXT MTEXT"):
                if lyr_filter and getattr(ent.dxf, "layer", "0") != lyr_filter:
                    continue
                if ent.dxftype() == "TEXT":
                    cur = ent.dxf.text or ""
                    if (cur == needle) if exact else (needle in cur):
                        ent.dxf.text = repl if exact else cur.replace(needle, repl)
                        replaced_texts += 1
                else:
                    cur = ent.text or ""
                    plain = ent.plain_text()
                    if exact and plain.strip() == needle.strip():
                        ent.text = repl.replace("\n", "\\P")
                        replaced_texts += 1
                    elif not exact and needle in cur:
                        ent.text = cur.replace(needle, repl)
                        replaced_texts += 1
                    elif not exact and needle in plain:
                        ent.text = plain.replace(needle, repl).replace("\n", "\\P")
                        replaced_texts += 1

    # 7. Populate new geometry, schedules, dimensions, leaders, and block inserts
    default_layer = str(spec.get("default_layer", "0")).strip() or "0"
    added_counts = _populate_geometry(doc, space, spec, default_layer)

    with tempfile.TemporaryDirectory() as folder:
        out_p = Path(folder, "out.dxf")
        doc.saveas(out_p)
        dxf_bytes = out_p.read_bytes()

    inspection = inspect_dxf_geometry(
        output_dxf_path,
        dxf_bytes,
        layout=actual_layout_name,
        max_text_items=50,
        max_inserts=50,
    )
    present_layers = {lyr.dxf.name for lyr in doc.layers}
    missing_template_layers = sorted(template_nondefault_layers - present_layers)
    populated_nondefault_layers = sorted(
        lyr["name"] for lyr in inspection["layers"]
        if lyr["name"].upper() not in ("0", "DEFPOINTS") and lyr["entity_count"] > 0
    )

    report = {
        "status": "ok",
        "output_dxf_path": output_dxf_path,
        "dxf_version": doc.dxfversion,
        "layout": actual_layout_name,
        "units": inspection["units"],
        "added_counts": added_counts,
        "cleared_entity_count": cleared_count,
        "updated_attrib_count": updated_attribs,
        "replaced_text_count": replaced_texts,
        "total_entity_count": sum(lyr["entity_count"] for lyr in inspection["layers"]),
        "total_text_count": inspection["text_count"],
        "total_insert_count": inspection["insert_count"],
        "extents": inspection["extents"],
        "populated_nondefault_layers": populated_nondefault_layers,
        "missing_template_layers": missing_template_layers,
        **({"missing_linetypes": sorted(missing_linetypes)} if missing_linetypes else {}),
    }
    return {
        "dxf_bytes": dxf_bytes,
        "report": report,
    }
