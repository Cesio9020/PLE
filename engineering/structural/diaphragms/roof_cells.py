"""Screen rectangular roof cells against an IFC slab's projected openings."""

from __future__ import annotations

import hashlib
import math
from typing import Any

from shapely.geometry import Polygon, box

from engineering.structural.diaphragms.diaphragm import _signed_number
from engineering.structural.diaphragms.ifc_diaphragm_mesh import _slab_footprint
from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)


def review_roof_cells(data: object, source: bytes) -> dict[str, Any]:
    """Report conservative opening contacts and partially covered perimeter cells."""
    data = _mapping(data, "input")
    keys = {"evidence", "ifc_path", "slab_global_id", "origin_ft",
            "cell_width_ft", "cell_depth_ft", "contact_tolerance_ft"}
    _check_keys(data, keys, keys, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    path = _nonempty_text(data["ifc_path"], "ifc_path")
    guid = _nonempty_text(data["slab_global_id"], "slab_global_id")
    origin = _sequence(data["origin_ft"], "origin_ft")
    if len(origin) != 2:
        raise InputError("origin_ft must contain two coordinates")
    ox, oy = (_signed_number(value, "origin_ft") for value in origin)
    width = _positive_number(data["cell_width_ft"], "cell_width_ft")
    depth = _positive_number(data["cell_depth_ft"], "cell_depth_ft")
    tolerance = _positive_number(data["contact_tolerance_ft"], "contact_tolerance_ft", allow_zero=True)
    if tolerance >= min(width, depth):
        raise InputError("contact_tolerance_ft must be smaller than either cell dimension")
    if not isinstance(source, bytes):
        raise InputError("IFC source bytes were not supplied")
    if len(source) > 25_000_000:
        raise InputError("IFC exceeds the 25 MB local review limit")
    footprint = _slab_footprint(source, guid)
    outer = Polygon(footprint.exterior)
    openings = [Polygon(ring) for ring in footprint.interiors]
    min_x, min_y, max_x, max_y = outer.bounds
    if ox > min_x or oy > min_y:
        raise InputError("origin_ft must not lie above or to the right of the roof bounding minimum")
    nx_float, ny_float = (max_x - ox) / width, (max_y - oy) / depth
    if not math.isfinite(nx_float) or not math.isfinite(ny_float):
        raise InputError("grid dimensions exceed the supported numeric range")
    nx, ny = math.ceil(nx_float), math.ceil(ny_float)
    if nx * ny > 20000:
        raise InputError("grid bounding rectangle exceeds 20000 cells")
    cells = []
    counts = {"opening_excluded": 0, "perimeter_review": 0, "candidate": 0}
    for j in range(ny):
        for i in range(nx):
            x0, y0 = ox + i * width, oy + j * depth
            x1, y1 = x0 + width, y0 + depth
            cell = box(x0, y0, x1, y1)
            if outer.intersection(cell).area <= 0:
                continue
            contacts = []
            for index, opening in enumerate(openings):
                distance = cell.distance(opening)
                if distance <= tolerance:
                    overlap = cell.intersection(opening).area
                    contacts.append({"opening_index": index, "overlap_area_sqft": overlap,
                                     "distance_ft": distance})
            state = ("opening_excluded" if contacts else
                     "candidate" if outer.covers(cell) else "perimeter_review")
            counts[state] += 1
            cells.append({"grid": [i, j], "bounds_ft": [x0, y0, x1, y1],
                          "classification": state, "opening_contacts": contacts})
    if not cells:
        raise InputError("grid does not cover any positive area of the roof")
    return {
        "status": "partial", "evidence": evidence,
        "source": {"path": path, "sha256": hashlib.sha256(source).hexdigest(),
                   "slab_global_id": guid},
        "grid": {"origin_ft": [ox, oy], "cell_width_ft": width, "cell_depth_ft": depth,
                 "contact_tolerance_ft": tolerance},
        "opening_outlines_ft": [list(ring.coords) for ring in footprint.interiors],
        "roof_outline_ft": list(footprint.exterior.coords),
        "net_footprint_area_sqft": footprint.area, "counts": counts, "cells": cells,
        "limitations": (
            "Uses the projected holes in one selected IFC slab; independently verify the model, "
            "units, grid, origin, all opening identities and source completeness. Excludes cells "
            "whose closed boundaries touch or approach an opening within the supplied tolerance, "
            "including edge-only contact; this is conservative and may over-exclude cells. "
            "Partly covered perimeter cells need separate review. Does not verify IFC schema, "
            "deck zones, structural design or code compliance."
        ),
    }
