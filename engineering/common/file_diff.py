"""Visual and structural revision diff for PDF, IFC, XLSX, DOCX, DXF and text files."""

from __future__ import annotations

import difflib
import hashlib
import io
import json
from pathlib import PurePosixPath
from typing import Any, NamedTuple
from xml.etree import ElementTree as ET
import zipfile

import numpy as np
from openpyxl import load_workbook
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import label as cc_label

from engineering.common.validation import InputError, number, text

MAX_DIFF_BYTES = 25_000_000
MAX_UNPACKED = 150_000_000
MAX_CHANGES_HARD = 1000
_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DiffResult(NamedTuple):
    report: dict[str, Any]
    visual_png: bytes | None
    summary: str


_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"})


def _is_image_bytes(raw: bytes) -> bool:
    return (
        raw.startswith(b"\x89PNG\r\n\x1a\n")
        or raw.startswith(b"\xff\xd8\xff")
        or raw.startswith((b"II*\x00", b"MM\x00*", b"BM"))
        or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
    )


def _detect_kind(path_a: str, path_b: str, bytes_a: bytes, bytes_b: bytes) -> str:
    ext_a = PurePosixPath(path_a).suffix.lower()
    ext_b = PurePosixPath(path_b).suffix.lower()
    if bytes_a.startswith(b"%PDF") and bytes_b.startswith(b"%PDF"):
        return "pdf"
    if ext_a == ".pdf" or ext_b == ".pdf":
        return "pdf"
    if ext_a in _IMAGE_EXTENSIONS or ext_b in _IMAGE_EXTENSIONS or (_is_image_bytes(bytes_a) and _is_image_bytes(bytes_b)):
        return "image"
    if ext_a == ".ifc" or ext_b == ".ifc" or (
        bytes_a.lstrip().startswith(b"ISO-10303-21;") and bytes_b.lstrip().startswith(b"ISO-10303-21;")
    ):
        return "ifc"
    if ext_a in (".xlsx", ".xlsm") and ext_b in (".xlsx", ".xlsm"):
        return "xlsx"
    if ext_a == ".docx" and ext_b == ".docx":
        return "docx"
    if ext_a == ".dxf" and ext_b == ".dxf":
        return "dxf"
    if ext_a == ".json" and ext_b == ".json":
        return "json"
    return "text"


def _compute_visual_diff(
    ga: np.ndarray, gb: np.ndarray, box_a: list[int], view_size_a: list[int],
    header_prefix: str, render_visual: bool,
) -> tuple[dict[str, Any], bytes | None]:
    from engineering.common.visual_geometry.drawing_images import encode_view

    h = max(ga.shape[0], gb.shape[0])
    w = max(ga.shape[1], gb.shape[1])
    if ga.shape != (h, w):
        pa = np.full((h, w), 255, dtype=np.int16)
        pa[:ga.shape[0], :ga.shape[1]] = ga
        ga = pa
    if gb.shape != (h, w):
        pb = np.full((h, w), 255, dtype=np.int16)
        pb[:gb.shape[0], :gb.shape[1]] = gb
        gb = pb

    diff = np.abs(ga - gb) > 25
    removed_px = diff & (ga < gb)
    added_px = diff & (gb < ga)
    unchanged_ink = (~diff) & (ga < 235)

    cell = 24
    gh = (h + cell - 1) // cell
    gw = (w + cell - 1) // cell
    coarse = np.zeros((gh, gw), dtype=bool)
    ys, xs = np.nonzero(diff)
    if len(ys):
        coarse[ys // cell, xs // cell] = True
    labeled, n_regions = cc_label(coarse)
    scale_x = (box_a[2] - box_a[0]) / max(1, view_size_a[0])
    scale_y = (box_a[3] - box_a[1]) / max(1, view_size_a[1])
    regions: list[dict[str, Any]] = []
    for rid in range(1, n_regions + 1):
        ry, rx = np.nonzero(labeled == rid)
        if not len(ry):
            continue
        x0 = box_a[0] + int(rx.min() * cell * scale_x)
        y0 = box_a[1] + int(ry.min() * cell * scale_y)
        x1 = min(box_a[2], box_a[0] + int((rx.max() + 1) * cell * scale_x))
        y1 = min(box_a[3], box_a[1] + int((ry.max() + 1) * cell * scale_y))
        regions.append({"crop_px": [x0, y0, x1, y1], "cells": int(len(ry))})
    regions.sort(key=lambda r: -r["cells"])

    visual_bytes: bytes | None = None
    if render_visual:
        banner_h = 34
        rgb = np.full((h + banner_h, w, 3), 255, dtype=np.uint8)
        canvas = rgb[banner_h:]
        canvas[unchanged_ink] = (172, 176, 182)
        canvas[removed_px] = (220, 42, 42)
        canvas[added_px] = (28, 96, 224)
        img = Image.fromarray(rgb, mode="RGB")
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, w, banner_h - 1], fill=(244, 246, 250), outline=(204, 210, 218))
        header = (
            f"{header_prefix} | "
            f"RED=removed ({int(removed_px.sum())} px)  BLUE=added ({int(added_px.sum())} px)  GRAY=unchanged"
        )
        draw.text((10, 9), header[:140], fill=(30, 38, 52), font=ImageFont.load_default())
        visual_bytes = encode_view(img)

    changed_frac = float(diff.sum()) / max(1, h * w)
    metrics = {
        "identical_pixels": int(diff.sum()) == 0,
        "changed_pixel_count": int(diff.sum()),
        "removed_pixel_count": int(removed_px.sum()),
        "added_pixel_count": int(added_px.sum()),
        "changed_pixel_fraction": round(changed_frac, 6),
        "changed_region_count": len(regions),
        "changed_regions": regions[:30],
    }
    return metrics, visual_bytes


def _diff_image(
    path_a: str, bytes_a: bytes, path_b: str, bytes_b: bytes,
    page_a: int, page_b: int, crop_px: list[int] | None, render_visual: bool,
) -> DiffResult:
    from engineering.common.visual_geometry.drawing_images import (
        MAX_VIEW_PX, _load_verified_image, flatten_alpha, image_box,
    )

    def load_gray(raw: bytes, pnum: int) -> tuple[dict[str, Any], np.ndarray]:
        info, normalized = _load_verified_image(raw, page=pnum)
        w, h = info["source_size_px"]
        box = image_box(crop_px if crop_px is not None else [0, 0, w, h], [w, h], "crop_px")
        rgb = flatten_alpha(normalized.crop(tuple(box)))
        rgb.thumbnail((MAX_VIEW_PX, MAX_VIEW_PX), Image.Resampling.LANCZOS)
        return {**info, "crop_px": box, "view_size_px": list(rgb.size)}, np.asarray(rgb.convert("L"), dtype=np.int16)

    meta_a, ga = load_gray(bytes_a, page_a)
    meta_b, gb = load_gray(bytes_b, page_b)
    header = f"IMAGE DIFF: {PurePosixPath(path_a).name} -> {PurePosixPath(path_b).name}"
    metrics, visual = _compute_visual_diff(ga, gb, meta_a["crop_px"], meta_a["view_size_px"], header, render_visual)
    report = {
        "kind": "image",
        "path_a": path_a, "sha256_a": meta_a["sha256"], "source_size_a": meta_a["source_size_px"],
        "path_b": path_b, "sha256_b": meta_b["sha256"], "source_size_b": meta_b["source_size_px"],
        **metrics,
    }
    summary = (
        f"Image diff ({path_a} -> {path_b}): "
        f"{metrics['changed_pixel_count']} changed px ({metrics['changed_pixel_fraction'] * 100:.2f}%), "
        f"{metrics['changed_region_count']} changed region(s)."
    )
    return DiffResult(report=report, visual_png=visual, summary=summary)


def _diff_pdf(
    path_a: str, bytes_a: bytes, path_b: str, bytes_b: bytes,
    page_a: int, page_b: int, crop_px: list[int] | None, render_visual: bool, max_changes: int,
) -> DiffResult:
    import pypdfium2 as pdfium
    from engineering.common.visual_geometry.drawing_images import MAX_VIEW_PX
    from engineering.common.visual_geometry.drawing_view import PDFIUM
    from engineering.common.visual_geometry.pdf_pages import _open_page, _render, prepare_page_view

    def lossless_gray(raw: bytes, pnum: int, box: list[int]) -> np.ndarray:
        with pdfium.PdfDocument(raw) as doc:
            page, _, _ = _open_page(doc, pnum)
            longest = max(box[2] - box[0], box[3] - box[1])
            img = _render(page, box, min(1.0, MAX_VIEW_PX / max(1, longest)))
            img.thumbnail((MAX_VIEW_PX, MAX_VIEW_PX))
            return np.asarray(img.convert("L"), dtype=np.int16)

    with PDFIUM:
        meta_a, png_a = prepare_page_view(bytes_a, page_number=page_a, crop_px=crop_px, zoom=1)
        meta_b, png_b = prepare_page_view(bytes_b, page_number=page_b, crop_px=crop_px, zoom=1)
        # Re-render losslessly if encode_view fell back to JPEG so compression artifacts never fake diffs.
        if png_a.startswith(b"\xff\xd8"):
            ga = lossless_gray(bytes_a, page_a, meta_a["crop_px"])
        else:
            with Image.open(io.BytesIO(png_a)) as ia:
                ga = np.asarray(ia.convert("L"), dtype=np.int16)
        if png_b.startswith(b"\xff\xd8"):
            gb = lossless_gray(bytes_b, page_b, meta_b["crop_px"])
        else:
            with Image.open(io.BytesIO(png_b)) as ib:
                gb = np.asarray(ib.convert("L"), dtype=np.int16)

    # Stored text diff
    lines_a = [ln[2] for ln in meta_a.get("text_lines", [])]
    lines_b = [ln[2] for ln in meta_b.get("text_lines", [])]
    removed_text: list[str] = []
    added_text: list[str] = []
    sm = difflib.SequenceMatcher(None, lines_a, lines_b)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            removed_text.extend(lines_a[i1:i2])
        if tag in ("replace", "insert"):
            added_text.extend(lines_b[j1:j2])

    header = f"PDF DIFF: {PurePosixPath(path_a).name} p.{page_a} -> {PurePosixPath(path_b).name} p.{page_b}"
    metrics, visual_png = _compute_visual_diff(
        ga, gb, meta_a["crop_px"], meta_a["view_size_px"], header, render_visual,
    )
    report = {
        "kind": "pdf",
        "path_a": path_a, "page_a": page_a, "sha256_a": hashlib.sha256(bytes_a).hexdigest(),
        "path_b": path_b, "page_b": page_b, "sha256_b": hashlib.sha256(bytes_b).hexdigest(),
        **metrics,
        "removed_text_count": len(removed_text),
        "added_text_count": len(added_text),
        "removed_text": removed_text[:max_changes],
        "added_text": added_text[:max_changes],
    }
    summary = (
        f"PDF diff ({path_a} p.{page_a} -> {path_b} p.{page_b}): "
        f"{metrics['changed_pixel_count']} changed px ({metrics['changed_pixel_fraction'] * 100:.2f}%), "
        f"{metrics['changed_region_count']} changed region(s), "
        f"-{len(removed_text)}/+{len(added_text)} stored text lines."
    )
    return DiffResult(report=report, visual_png=visual_png, summary=summary)


def _diff_ifc(
    path_a: str, bytes_a: bytes, path_b: str, bytes_b: bytes,
    tol_mm: float, max_changes: int,
) -> DiffResult:
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element

    def load_ifc(raw: bytes, label: str) -> ifcopenshell.file:
        try:
            content = raw.decode("utf-8")
            if not content.lstrip().startswith("ISO-10303-21;"):
                raise InputError(f"{label}: missing STEP header")
            model = ifcopenshell.file.from_string(content)
            if model is None:
                raise InputError(f"{label}: IFC parsing failed")
            return model
        except (UnicodeDecodeError, ifcopenshell.Error, RuntimeError, ValueError) as exc:
            raise InputError(f"{label}: IFC parsing failed: {exc}") from exc

    ma = load_ifc(bytes_a, path_a)
    mb = load_ifc(bytes_b, path_b)
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)

    def index_products(model: ifcopenshell.file) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for prod in model.by_type("IfcProduct"):
            gid = getattr(prod, "GlobalId", None)
            if not gid:
                continue
            bbox = None
            if prod.Representation is not None:
                try:
                    shape = ifcopenshell.geom.create_shape(settings, prod)
                    verts = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3)
                    if len(verts) and np.all(np.isfinite(verts)):
                        bbox = (verts.min(axis=0), verts.max(axis=0))
                except Exception:
                    bbox = None
            try:
                psets = ifcopenshell.util.element.get_psets(prod)
            except Exception:
                psets = {}
            # strip internal step IDs from psets so unchanged models compare equal
            clean_psets = {
                pname: {k: v for k, v in props.items() if k != "id"}
                for pname, props in psets.items() if isinstance(props, dict)
            }
            out[gid] = {
                "id": gid,
                "ifc_class": prod.is_a(),
                "name": prod.Name or "",
                "object_type": getattr(prod, "ObjectType", None) or "",
                "bbox": bbox,
                "psets": clean_psets,
            }
        return out

    from engineering.common.visual_geometry.ifc_geometry import IFC_GEOM_LOCK

    with IFC_GEOM_LOCK:
        ia = index_products(ma)
        ib = index_products(mb)
    added = sorted(set(ib) - set(ia))
    removed = sorted(set(ia) - set(ib))
    common = sorted(set(ia) & set(ib))

    tol_m = tol_mm / 1000.0
    attr_changes: list[dict[str, Any]] = []
    geom_changes: list[dict[str, Any]] = []
    pset_changes: list[dict[str, Any]] = []
    for gid in common:
        a, b = ia[gid], ib[gid]
        diffs = {}
        for key in ("ifc_class", "name", "object_type"):
            if a[key] != b[key]:
                diffs[key] = {"before": a[key], "after": b[key]}
        if diffs:
            attr_changes.append({"id": gid, "changes": diffs})
        if (a["bbox"] is None) != (b["bbox"] is None):
            geom_changes.append({
                "id": gid, "ifc_class": b["ifc_class"], "name": b["name"],
                "change": "representation_added" if b["bbox"] is not None else "representation_removed",
            })
        elif a["bbox"] is not None and b["bbox"] is not None:
            d_min = np.abs(a["bbox"][0] - b["bbox"][0])
            d_max = np.abs(a["bbox"][1] - b["bbox"][1])
            max_delta_m = float(max(d_min.max(), d_max.max()))
            if max_delta_m > tol_m:
                geom_changes.append({
                    "id": gid, "ifc_class": b["ifc_class"], "name": b["name"],
                    "max_bounds_delta_mm": round(max_delta_m * 1000.0, 3),
                    "before_min_m": [round(float(v), 4) for v in a["bbox"][0]],
                    "after_min_m": [round(float(v), 4) for v in b["bbox"][0]],
                    "before_max_m": [round(float(v), 4) for v in a["bbox"][1]],
                    "after_max_m": [round(float(v), 4) for v in b["bbox"][1]],
                })
        if a["psets"] != b["psets"]:
            changed_keys = []
            for pname in sorted(set(a["psets"]) | set(b["psets"])):
                pa = a["psets"].get(pname, {})
                pb = b["psets"].get(pname, {})
                for k in sorted(set(pa) | set(pb)):
                    if pa.get(k) != pb.get(k):
                        changed_keys.append({"pset": pname, "property": k, "before": pa.get(k), "after": pb.get(k)})
            pset_changes.append({"id": gid, "ifc_class": b["ifc_class"], "name": b["name"], "changes": changed_keys[:25]})

    report = {
        "kind": "ifc",
        "path_a": path_a, "schema_a": str(ma.schema), "product_count_a": len(ia),
        "path_b": path_b, "schema_b": str(mb.schema), "product_count_b": len(ib),
        "tolerance_mm": tol_mm,
        "added_count": len(added),
        "removed_count": len(removed),
        "attribute_change_count": len(attr_changes),
        "geometry_change_count": len(geom_changes),
        "property_change_count": len(pset_changes),
        "added": [{"id": g, "ifc_class": ib[g]["ifc_class"], "name": ib[g]["name"]} for g in added[:max_changes]],
        "removed": [{"id": g, "ifc_class": ia[g]["ifc_class"], "name": ia[g]["name"]} for g in removed[:max_changes]],
        "attribute_changes": attr_changes[:max_changes],
        "geometry_changes": geom_changes[:max_changes],
        "property_changes": pset_changes[:max_changes],
    }
    summary = (
        f"IFC diff ({path_a} -> {path_b}): +{len(added)} added, -{len(removed)} removed, "
        f"{len(geom_changes)} geometry changes (> {tol_mm} mm), "
        f"{len(attr_changes)} attribute changes, {len(pset_changes)} property-set changes."
    )
    return DiffResult(report=report, visual_png=None, summary=summary)


def _diff_xlsx(path_a: str, bytes_a: bytes, path_b: str, bytes_b: bytes, max_changes: int) -> DiffResult:
    for label, payload in ((path_a, bytes_a), (path_b, bytes_b)):
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise InputError(f"{label} exceeds unpacked workbook size limit")

    def read_wb(payload: bytes) -> dict[str, dict[str, tuple[Any, Any]]]:
        wb_val = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
        wb_frm = load_workbook(io.BytesIO(payload), read_only=True, data_only=False)
        out: dict[str, dict[str, tuple[Any, Any]]] = {}
        try:
            for name in wb_val.sheetnames:
                sv, sf = wb_val[name], wb_frm[name]
                sv.reset_dimensions()
                sf.reset_dimensions()
                cells: dict[str, tuple[Any, Any]] = {}
                for r_idx, (rv, rf) in enumerate(zip(sv.iter_rows(values_only=True), sf.iter_rows(values_only=True)), 1):
                    if r_idx > 10_000:
                        break
                    for c_idx, (vv, ff) in enumerate(zip(rv, rf), 1):
                        if vv is not None or ff is not None:
                            n = c_idx
                            letters = []
                            while n > 0:
                                n, rem = divmod(n - 1, 26)
                                letters.append(chr(ord("A") + rem))
                            ref = f"{''.join(reversed(letters))}{r_idx}"
                            cells[ref] = (vv, ff if isinstance(ff, str) and ff.startswith("=") else None)
                out[name] = cells
        finally:
            wb_val.close()
            wb_frm.close()
        return out

    wa, wb = read_wb(bytes_a), read_wb(bytes_b)
    added_sheets = [s for s in wb if s not in wa]
    removed_sheets = [s for s in wa if s not in wb]
    cell_changes: list[dict[str, Any]] = []
    total_cell_changes = 0
    for sheet in [s for s in wa if s in wb]:
        ca, cb = wa[sheet], wb[sheet]
        for ref in sorted(set(ca) | set(cb)):
            va, fa = ca.get(ref, (None, None))
            vb, fb = cb.get(ref, (None, None))
            if va != vb or fa != fb:
                total_cell_changes += 1
                if len(cell_changes) < max_changes:
                    entry: dict[str, Any] = {"cell": f"{sheet}!{ref}", "before": va, "after": vb}
                    if fa != fb:
                        entry["formula_before"] = fa
                        entry["formula_after"] = fb
                    cell_changes.append(entry)
    report = {
        "kind": "xlsx", "path_a": path_a, "path_b": path_b,
        "added_sheets": added_sheets, "removed_sheets": removed_sheets,
        "cell_change_count": total_cell_changes,
        "cell_changes_truncated": total_cell_changes > len(cell_changes),
        "cell_changes": cell_changes,
    }
    summary = (
        f"XLSX diff ({path_a} -> {path_b}): +{len(added_sheets)}/-{len(removed_sheets)} sheets, "
        f"{total_cell_changes} changed cell(s)."
    )
    return DiffResult(report=report, visual_png=None, summary=summary)


def _diff_docx(path_a: str, bytes_a: bytes, path_b: str, bytes_b: bytes, max_changes: int) -> DiffResult:
    def read_docx(payload: bytes) -> list[str]:
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise InputError("DOCX exceeds unpacked limit")
            root = ET.fromstring(z.read("word/document.xml"))
        paras = []
        for p in root.iter(f"{_WORD_NS}p"):
            txt = "".join((n.text or "") for n in p.iter(f"{_WORD_NS}t")).strip()
            if txt:
                paras.append(txt)
        return paras

    pa, pb = read_docx(bytes_a), read_docx(bytes_b)
    changes: list[dict[str, Any]] = []
    sm = difflib.SequenceMatcher(None, pa, pb)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        changes.append({
            "op": tag,
            "before_range": [i1 + 1, i2],
            "after_range": [j1 + 1, j2],
            "before": pa[i1:i2],
            "after": pb[j1:j2],
        })
    report = {
        "kind": "docx", "path_a": path_a, "path_b": path_b,
        "paragraphs_a": len(pa), "paragraphs_b": len(pb),
        "change_block_count": len(changes),
        "changes": changes[:max_changes],
    }
    summary = f"DOCX diff ({path_a} -> {path_b}): {len(changes)} changed paragraph block(s)."
    return DiffResult(report=report, visual_png=None, summary=summary)


def _diff_dxf(path_a: str, bytes_a: bytes, path_b: str, bytes_b: bytes, max_changes: int) -> DiffResult:
    from engineering.common.visual_geometry.dxf_inspect import inspect_dxf_geometry

    ia = inspect_dxf_geometry(path_a, bytes_a, max_text_items=2000, max_inserts=2000)
    ib = inspect_dxf_geometry(path_b, bytes_b, max_text_items=2000, max_inserts=2000)
    la = {x["name"]: x for x in ia["layers"]}
    lb = {x["name"]: x for x in ib["layers"]}
    layer_deltas = []
    for name in sorted(set(la) | set(lb)):
        a, b = la.get(name), lb.get(name)
        if a is None:
            layer_deltas.append({"layer": name, "status": "added", "after": b})
        elif b is None:
            layer_deltas.append({"layer": name, "status": "removed", "before": a})
        elif (
            a["entity_count"] != b["entity_count"]
            or abs(a["total_length"] - b["total_length"]) > 1e-3
            or abs(a["total_area"] - b["total_area"]) > 1e-3
        ):
            layer_deltas.append({
                "layer": name, "status": "modified",
                "entity_count_delta": b["entity_count"] - a["entity_count"],
                "length_delta": round(b["total_length"] - a["total_length"], 4),
                "area_delta": round(b["total_area"] - a["total_area"], 4),
            })
    ba, bb = ia["block_counts"], ib["block_counts"]
    block_deltas = {
        k: {"before": ba.get(k, 0), "after": bb.get(k, 0)}
        for k in sorted(set(ba) | set(bb)) if ba.get(k, 0) != bb.get(k, 0)
    }
    ta = sorted({t["text"] for t in ia["texts"]})
    tb = sorted({t["text"] for t in ib["texts"]})
    removed_texts = sorted(set(ta) - set(tb))
    added_texts = sorted(set(tb) - set(ta))
    report = {
        "kind": "dxf", "path_a": path_a, "path_b": path_b,
        "layer_deltas": layer_deltas[:max_changes],
        "block_count_deltas": block_deltas,
        "removed_texts": removed_texts[:max_changes],
        "added_texts": added_texts[:max_changes],
    }
    summary = (
        f"DXF diff ({path_a} -> {path_b}): {len(layer_deltas)} changed layer(s), "
        f"{len(block_deltas)} block count change(s), -{len(removed_texts)}/+{len(added_texts)} text strings."
    )
    return DiffResult(report=report, visual_png=None, summary=summary)


def _diff_json(path_a: str, bytes_a: bytes, path_b: str, bytes_b: bytes, max_changes: int) -> DiffResult:
    try:
        ja = json.loads(bytes_a.decode("utf-8-sig"))
        jb = json.loads(bytes_b.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"invalid JSON for diff: {exc}") from exc
    changes: list[dict[str, Any]] = []

    def walk(a: Any, b: Any, ptr: str) -> None:
        if type(a) is not type(b):
            changes.append({"path": ptr or "$", "before": a, "after": b})
            return
        if isinstance(a, dict):
            for k in sorted(set(a) | set(b)):
                sub = f"{ptr}.{k}" if ptr else k
                if k not in a:
                    changes.append({"path": sub, "op": "added", "after": b[k]})
                elif k not in b:
                    changes.append({"path": sub, "op": "removed", "before": a[k]})
                else:
                    walk(a[k], b[k], sub)
        elif isinstance(a, list):
            for idx in range(max(len(a), len(b))):
                sub = f"{ptr}[{idx}]"
                if idx >= len(a):
                    changes.append({"path": sub, "op": "added", "after": b[idx]})
                elif idx >= len(b):
                    changes.append({"path": sub, "op": "removed", "before": a[idx]})
                else:
                    walk(a[idx], b[idx], sub)
        elif a != b:
            changes.append({"path": ptr or "$", "op": "changed", "before": a, "after": b})

    walk(ja, jb, "")
    report = {
        "kind": "json", "path_a": path_a, "path_b": path_b,
        "change_count": len(changes), "changes_truncated": len(changes) > max_changes,
        "changes": changes[:max_changes],
    }
    summary = f"JSON diff ({path_a} -> {path_b}): {len(changes)} change(s)."
    return DiffResult(report=report, visual_png=None, summary=summary)


def _diff_text(path_a: str, bytes_a: bytes, path_b: str, bytes_b: bytes, max_changes: int) -> DiffResult:
    la = bytes_a.decode("utf-8-sig", "replace").splitlines()
    lb = bytes_b.decode("utf-8-sig", "replace").splitlines()
    diff_lines = list(difflib.unified_diff(la, lb, fromfile=path_a, tofile=path_b, lineterm=""))
    report = {
        "kind": "text", "path_a": path_a, "path_b": path_b,
        "lines_a": len(la), "lines_b": len(lb),
        "diff_line_count": len(diff_lines),
        "diff_truncated": len(diff_lines) > max_changes,
        "unified_diff": diff_lines[:max_changes],
    }
    summary = f"Text diff ({path_a} -> {path_b}): {len(diff_lines)} unified diff line(s)."
    return DiffResult(report=report, visual_png=None, summary=summary)


def diff_engineering_files(
    path_a: str,
    bytes_a: bytes,
    path_b: str,
    bytes_b: bytes,
    *,
    page_a: int = 1,
    page_b: int | None = None,
    crop_px: list[int] | None = None,
    render_visual: bool = True,
    ifc_tolerance_mm: float = 1.0,
    max_changes: int = 200,
) -> DiffResult:
    """Compare two engineering files visually (PDF) or structurally (IFC, XLSX, DOCX, DXF, JSON, text)."""
    path_a = text(path_a, "path_a")
    path_b = text(path_b, "path_b")
    if len(bytes_a) > MAX_DIFF_BYTES or len(bytes_b) > MAX_DIFF_BYTES:
        raise InputError(f"files exceed {MAX_DIFF_BYTES // 1_000_000} MB diff limit")
    if not isinstance(render_visual, bool):
        raise InputError("render_visual must be a boolean")
    tol_mm = number(ifc_tolerance_mm, "ifc_tolerance_mm", allow_zero=True)
    if isinstance(max_changes, bool) or not isinstance(max_changes, int) or not 1 <= max_changes <= MAX_CHANGES_HARD:
        raise InputError(f"max_changes must be an integer from 1 to {MAX_CHANGES_HARD}")
    if isinstance(page_a, bool) or not isinstance(page_a, int) or page_a < 1:
        raise InputError("page_a must be a positive integer")
    p_b = page_a if page_b is None else page_b
    if isinstance(p_b, bool) or not isinstance(p_b, int) or p_b < 1:
        raise InputError("page_b must be a positive integer")

    kind = _detect_kind(path_a, path_b, bytes_a, bytes_b)
    if kind == "pdf":
        return _diff_pdf(path_a, bytes_a, path_b, bytes_b, page_a, p_b, crop_px, render_visual, max_changes)
    if kind == "image":
        return _diff_image(path_a, bytes_a, path_b, bytes_b, page_a, p_b, crop_px, render_visual)
    if kind == "ifc":
        return _diff_ifc(path_a, bytes_a, path_b, bytes_b, tol_mm, max_changes)
    if kind == "xlsx":
        return _diff_xlsx(path_a, bytes_a, path_b, bytes_b, max_changes)
    if kind == "docx":
        return _diff_docx(path_a, bytes_a, path_b, bytes_b, max_changes)
    if kind == "dxf":
        return _diff_dxf(path_a, bytes_a, path_b, bytes_b, max_changes)
    if kind == "json":
        return _diff_json(path_a, bytes_a, path_b, bytes_b, max_changes)
    return _diff_text(path_a, bytes_a, path_b, bytes_b, max_changes)
