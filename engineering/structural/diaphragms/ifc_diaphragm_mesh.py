"""Extract a flat IFC slab footprint and create centre-selected square cells."""

from __future__ import annotations

import hashlib
import math
from typing import Any

import ifcopenshell
import ifcopenshell.geom
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number,
)


def _slab_footprint(ifc_bytes: bytes, guid: str) -> Polygon:
    """Project the selected horizontal slab's tessellation into feet."""
    if not isinstance(ifc_bytes, bytes):
        raise InputError("IFC source bytes were not supplied")
    try:
        model = ifcopenshell.file.from_string(ifc_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, RuntimeError) as exc:
        raise InputError(f"IFC could not be read: {exc}") from exc
    slabs = [slab for slab in model.by_type("IfcSlab") if slab.GlobalId == guid]
    if len(slabs) != 1:
        raise InputError("slab_global_id must identify exactly one IfcSlab")
    from engineering.common.visual_geometry.ifc_geometry import IFC_GEOM_LOCK

    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    try:
        with IFC_GEOM_LOCK:
            shape = ifcopenshell.geom.create_shape(settings, slabs[0])
    except RuntimeError as exc:
        raise InputError(f"IFC slab geometry could not be tessellated: {exc}") from exc
    vertices = shape.geometry.verts
    indices = shape.geometry.faces
    if not vertices or not indices or len(vertices) % 3 or len(indices) % 3:
        raise InputError("IFC slab tessellation is empty or malformed")
    points = [(vertices[i] / 0.3048, vertices[i + 1] / 0.3048, vertices[i + 2] / 0.3048)
              for i in range(0, len(vertices), 3)]
    triangles = []
    levels: list[float] = []
    for k in range(0, len(indices), 3):
        tri = [points[indices[k + n]] for n in range(3)]
        if not all(math.isfinite(value) for vertex in tri for value in vertex):
            raise InputError("IFC geometry contains non-finite coordinates")
        polygon = Polygon([(x, y) for x, y, _ in tri])
        if polygon.area <= 1e-10:
            continue
        elevations = [p[2] for p in tri]
        if max(elevations) - min(elevations) > 1e-5:
            raise InputError("sloping slab faces are outside the supported scope")
        level = sum(elevations) / 3
        if not any(abs(level - existing) <= 1e-5 for existing in levels):
            levels.append(level)
        triangles.append(polygon)
    if not triangles or len(levels) > 2:
        raise InputError("slab must have one flat, uniform-depth footprint")
    footprint = unary_union(triangles)
    if footprint.geom_type != "Polygon" or not footprint.is_valid or footprint.area <= 0:
        raise InputError("slab projection must be one valid polygon")
    return footprint


def mesh_ifc_slab(data: object, ifc_bytes: bytes) -> dict[str, Any]:
    """Create grid cells for one caller-selected horizontal IFC slab."""
    data = _mapping(data, "input")
    keys = {"evidence", "ifc_path", "slab_global_id", "mesh_size_ft", "g_prime_kip_per_in"}
    _check_keys(data, keys, keys, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    path = _nonempty_text(data["ifc_path"], "ifc_path")
    guid = _nonempty_text(data["slab_global_id"], "slab_global_id")
    h = _positive_number(data["mesh_size_ft"], "mesh_size_ft")
    stiffness = _positive_number(data["g_prime_kip_per_in"], "g_prime_kip_per_in")
    footprint = _slab_footprint(ifc_bytes, guid)
    min_x, min_y, max_x, max_y = footprint.bounds
    if min_x < -1e-7 or min_y < -1e-7:
        raise InputError("slab footprint must have non-negative grid coordinates")
    if not math.isfinite(max_x / h) or not math.isfinite(max_y / h):
        raise InputError("mesh dimensions exceed the supported numeric range")
    nx, ny = math.ceil(max_x / h), math.ceil(max_y / h)
    if nx * ny > 20000:
        raise InputError("mesh bounding grid exceeds 20000 cells")
    cells = [{"grid": [i, j], "g_prime_kip_per_in": stiffness}
             for j in range(ny) for i in range(nx)
             if footprint.contains(Point((i + 0.5) * h, (j + 0.5) * h))]
    if not cells:
        raise InputError("no cell centres fall inside the selected slab")
    return {
        "status": "partial", "evidence": evidence,
        "source": {"path": path, "sha256": hashlib.sha256(ifc_bytes).hexdigest(),
                   "slab_global_id": guid},
        "mesh_size_ft": h, "footprint_area_sf": footprint.area,
        "outline_ft": list(footprint.exterior.coords),
        "openings_ft": [list(ring.coords) for ring in footprint.interiors],
        "cells": cells,
        "limitations": "Projects one selected, flat IFC slab in world coordinates and selects cells by centre. "
                       "The caller must verify IFC units and coordinates, slab identity, other project geometry, "
                       "deck zones and assigned stiffness. Does not read point clouds, produce pier supports, "
                       "chords, collectors or a complete design. Mesh cells approximate the boundary and openings. "
                       "No construction approval or code compliance is implied.",
    }
