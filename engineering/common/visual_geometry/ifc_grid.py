"""Resolve bounded intersections of explicitly selected IFC grid axes."""

from __future__ import annotations

import ifcopenshell
import ifcopenshell.util.placement
import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, text
from engineering.common.visual_geometry.ifc_routes import ifc_length_scale_mm


def ifc_grid_intersection(model: ifcopenshell.file, raw: object) -> dict[str, object]:
    reference = mapping(raw, "ifc_grid")
    keys = {"grid_id", "u_axis", "v_axis"}
    check_keys(reference, keys, keys, "ifc_grid")
    grid_id = text(reference["grid_id"], "ifc_grid.grid_id")
    tags = [text(reference["u_axis"], "ifc_grid.u_axis"), text(reference["v_axis"], "ifc_grid.v_axis")]
    roots = [root for root in model.by_type("IfcRoot") if root.GlobalId == grid_id]
    if len(roots) != 1 or not roots[0].is_a("IfcGrid"):
        raise InputError("IFC grid ID must match exactly one IfcGrid")
    grid = roots[0]
    if grid.ObjectPlacement is None or not grid.ObjectPlacement.is_a("IfcLocalPlacement"):
        raise InputError("IFC grid requires a local placement")
    try:
        placement = ifcopenshell.util.placement.get_local_placement(grid.ObjectPlacement)
    except (AttributeError, IndexError, TypeError, ValueError, RuntimeError, RecursionError) as exc:
        raise InputError(f"invalid IFC grid placement: {exc}") from exc
    if not np.all(np.isfinite(placement)) or not np.allclose(placement[2, :2], 0, atol=1e-10, rtol=0):
        raise InputError("IFC grid must have a finite, horizontal placement")
    scale = ifc_length_scale_mm(model)
    lines = []
    for collection, tag in zip((grid.UAxes, grid.VAxes), tags):
        axes = [axis for axis in (collection or ()) if axis.AxisTag == tag]
        if len(axes) != 1:
            raise InputError(f"grid axis tag {tag!r} must match exactly once in its axis family")
        curve = axes[0].AxisCurve
        if curve is None or not curve.is_a("IfcPolyline") or len(curve.Points) != 2:
            raise InputError(f"grid axis {tag!r} must be a two-point IfcPolyline")
        coords = [point.Coordinates for point in curve.Points]
        if any(len(point) != 2 for point in coords):
            raise InputError(f"grid axis {tag!r} must use 2D coordinates")
        try:
            line = [(placement @ np.array([*point, 0.0, 1.0], dtype=float))[:2] * scale for point in coords]
        except (TypeError, ValueError, OverflowError) as exc:
            raise InputError(f"grid axis {tag!r} has invalid coordinates: {exc}") from exc
        if any(not np.all(np.isfinite(point)) or np.any(np.abs(point) > 10_000_000) for point in line):
            raise InputError(f"grid axis {tag!r} has invalid world coordinates")
        lines.append(line)
    first, second = lines
    u, v = first[1] - first[0], second[1] - second[0]
    denominator = float(u[0] * v[1] - u[1] * v[0])
    magnitude = float(np.linalg.norm(u) * np.linalg.norm(v))
    if magnitude == 0 or abs(denominator) <= 1e-12 * magnitude:
        raise InputError("IFC grid axes are parallel or degenerate")
    delta = second[0] - first[0]
    a = float((delta[0] * v[1] - delta[1] * v[0]) / denominator)
    b = float((delta[0] * u[1] - delta[1] * u[0]) / denominator)
    if not (-1e-9 <= a <= 1 + 1e-9 and -1e-9 <= b <= 1 + 1e-9):
        raise InputError("IFC grid axes do not intersect within their represented extents")
    point = first[0] + a * u
    if not np.all(np.isfinite(point)) or np.any(np.abs(point) > 10_000_000):
        raise InputError("IFC grid intersection is out of range")
    return {"grid_id": grid_id, "u_axis": tags[0], "v_axis": tags[1], "point_mm": point.tolist()}
