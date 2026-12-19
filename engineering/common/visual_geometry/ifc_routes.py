"""Extract limited IFC route-axis candidates in world coordinates."""

from __future__ import annotations

import math
from typing import Any

import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

from engineering.common.validation import InputError


def ifc_length_scale_mm(model: ifcopenshell.file) -> float:
    if ifcopenshell.util.unit.get_project_unit(model, "LENGTHUNIT") is None:
        raise InputError("IFC project must declare a length unit")
    scale = ifcopenshell.util.unit.calculate_unit_scale(model) * 1000
    if not math.isfinite(scale) or scale <= 0:
        raise InputError("IFC length unit has an invalid scale")
    return scale


def extract_ifc_route_candidates(model: ifcopenshell.file, ifc_class: str | None, object_type: str | None,
                                 product_ids: list[str] | None) -> dict[str, Any]:
    """Extract explicit 3D polylines or inferred axes of supported single solids."""
    scale = ifc_length_scale_mm(model)
    if product_ids is not None:
        products = []
        for ident in product_ids:
            try:
                product = model.by_guid(ident)
            except RuntimeError as exc:
                raise InputError(f"IFC product not found: {ident}") from exc
            if product is None:
                raise InputError(f"IFC product not found: {ident}")
            products.append(product)
    elif ifc_class is not None:
        try:
            products = model.by_type(ifc_class)
        except RuntimeError as exc:
            raise InputError(f"unknown IFC class: {ifc_class}") from exc
    else:
        raise InputError("an IFC class or product IDs are required")
    if any(not product.is_a("IfcFlowSegment") for product in products):
        raise InputError("IFC class must select only IfcFlowSegment products")
    if object_type is not None:
        products = [product for product in products if product.ObjectType == object_type]
    if not 1 <= len(products) <= 300:
        raise InputError("IFC selection must contain 1 to 300 products")
    ids = [product.GlobalId for product in products]
    if any(not isinstance(ident, str) or not ident for ident in ids) or len(set(ids)) != len(ids):
        raise InputError("selected IFC products must have distinct nonempty GlobalIds")

    segments, unsupported = [], []
    for product in products:
        ident = product.GlobalId
        if product.ObjectPlacement is None or not product.ObjectPlacement.is_a("IfcLocalPlacement"):
            unsupported.append({"id": ident, "reason": "missing or unsupported local placement"})
            continue
        if product.Representation is None:
            unsupported.append({"id": ident, "reason": "missing representation"})
            continue
        try:
            placement = ifcopenshell.util.placement.get_local_placement(product.ObjectPlacement)
            representations = product.Representation.Representations
            axes = [rep for rep in representations if (rep.RepresentationIdentifier or "").casefold() == "axis"]
            points: list[np.ndarray] = []
            method = ""
            bounds = None
            if axes:
                if len(axes) != 1 or len(axes[0].Items) != 1 or not axes[0].Items[0].is_a("IfcPolyline"):
                    unsupported.append({"id": ident, "reason": "unsupported or multiple Axis representations"})
                    continue
                coords = [point.Coordinates for point in axes[0].Items[0].Points]
                if not 2 <= len(coords) <= 501 or any(len(point) != 3 for point in coords):
                    unsupported.append({"id": ident, "reason": "Axis must be a 3D polyline with 2 to 501 points"})
                    continue
                points = [np.array([*coord, 1.0], dtype=float) for coord in coords]
                method = "ifc_axis_polyline"
            else:
                bodies = [rep for rep in representations if (rep.RepresentationIdentifier or "").casefold() == "body"]
                if len(bodies) != 1 or len(bodies[0].Items) != 1:
                    unsupported.append({"id": ident, "reason": "requires one Body representation with one item"})
                    continue
                solid = bodies[0].Items[0]
                if (not solid.is_a("IfcExtrudedAreaSolid") or
                        solid.SweptArea.is_a() not in {
                            "IfcRectangleProfileDef", "IfcCircleProfileDef", "IfcCircleHollowProfileDef"}):
                    unsupported.append({"id": ident, "reason": "unsupported Body; expected a rectangular or circular extrusion"})
                    continue
                direction = np.asarray(solid.ExtrudedDirection.DirectionRatios, dtype=float)
                length = np.linalg.norm(direction)
                if direction.shape != (3,) or not math.isfinite(float(length)) or length == 0 or not np.allclose(
                        direction / length, [0, 0, 1], atol=1e-9, rtol=0):
                    unsupported.append({"id": ident, "reason": "unsupported extrusion direction"})
                    continue
                profile = (ifcopenshell.util.placement.get_axis2placement(solid.SweptArea.Position)
                           if solid.SweptArea.Position else np.eye(4))
                solid_placement = (ifcopenshell.util.placement.get_axis2placement(solid.Position)
                                   if solid.Position else np.eye(4))
                if solid.SweptArea.is_a() in {"IfcCircleProfileDef", "IfcCircleHollowProfileDef"}:
                    radius, depth = float(solid.SweptArea.Radius), float(solid.Depth)
                    if not all(math.isfinite(value) and value > 0 for value in (radius, depth)):
                        unsupported.append({"id": ident, "reason": "invalid circular extrusion dimensions"})
                        continue
                    hollow = solid.SweptArea.is_a() == "IfcCircleHollowProfileDef"
                    if hollow:
                        wall = float(solid.SweptArea.WallThickness)
                        if not math.isfinite(wall) or not 0 < wall < radius:
                            unsupported.append({"id": ident, "reason": "invalid hollow circular wall thickness"})
                            continue
                    if depth <= 2 * radius or math.isclose(depth, 2 * radius, rel_tol=1e-9):
                        unsupported.append({"id": ident, "reason": "circular extrusion length must exceed its diameter"})
                        continue
                    for z in (0, depth):
                        point = profile @ np.array([0.0, 0.0, 0.0, 1.0])
                        point[2] = z
                        points.append(solid_placement @ point)
                    endpoints = np.array([(placement @ point)[:3] * scale for point in points])
                    rotation = (placement @ solid_placement @ profile)[:3, :2]
                    extents = radius * np.linalg.norm(rotation, axis=1) * scale
                    limits = (endpoints.min(axis=0) - extents, endpoints.max(axis=0) + extents)
                    method = ("inferred_hollow_circular_extrusion_axis" if hollow
                              else "inferred_circular_extrusion_axis")
                else:
                    dims = [float(solid.SweptArea.XDim), float(solid.SweptArea.YDim), float(solid.Depth)]
                    if not all(math.isfinite(value) and value > 0 for value in dims):
                        unsupported.append({"id": ident, "reason": "invalid rectangular extrusion dimensions"})
                        continue
                    axis = max(range(3), key=dims.__getitem__)
                    if any(math.isclose(dims[axis], value, rel_tol=1e-9) for index, value in enumerate(dims) if index != axis):
                        unsupported.append({"id": ident, "reason": "longest solid dimension is ambiguous"})
                        continue
                    for end in (-1, 1):
                        point = np.array([0.0, 0.0, 0.0, 1.0])
                        if axis < 2:
                            point[axis] = end * dims[axis] / 2
                        point = profile @ point
                        point[2] = dims[2] / 2 if axis < 2 else (0 if end == -1 else dims[2])
                        points.append(solid_placement @ point)
                    corners = []
                    for x in (-dims[0] / 2, dims[0] / 2):
                        for y in (-dims[1] / 2, dims[1] / 2):
                            for z in (0, dims[2]):
                                point = profile @ np.array([x, y, 0.0, 1.0])
                                point[2] = z
                                corners.append((placement @ solid_placement @ point)[:3] * scale)
                    limits = (np.min(corners, axis=0), np.max(corners, axis=0))
                    method = "inferred_longest_rectangular_dimension"
                if any(not np.all(np.isfinite(point)) or np.any(np.abs(point) > 10_000_000) for point in limits):
                    unsupported.append({"id": ident, "reason": "invalid or out-of-range solid bounds"})
                    continue
                bounds = (limits[0].tolist(), limits[1].tolist())
            world = [(placement @ point)[:3] * scale for point in points]
            if any(not np.all(np.isfinite(point)) or np.any(np.abs(point) > 10_000_000) for point in world):
                unsupported.append({"id": ident, "reason": "invalid or out-of-range world coordinates"})
                continue
            if any(np.linalg.norm(end - start) <= 1e-9 for start, end in zip(world, world[1:])):
                unsupported.append({"id": ident, "reason": "route axis has zero-length segments"})
                continue
            segments.extend({
                "id": f"{ident}:{index}", "product_id": ident, "ifc_class": product.is_a(),
                "name": product.Name, "method": method,
                "start_mm": start.tolist(), "end_mm": end.tolist(),
                "body_bounds_min_mm": bounds[0] if bounds else None,
                "body_bounds_max_mm": bounds[1] if bounds else None,
            } for index, (start, end) in enumerate(zip(world, world[1:])))
        except (AttributeError, IndexError, TypeError, ValueError, RuntimeError, RecursionError) as exc:
            unsupported.append({"id": ident, "reason": f"invalid IFC placement or representation: {exc}"})
    if len(segments) > 500:
        raise InputError("IFC selection produces more than 500 route segments")
    return {"selected_product_count": len(products), "selected_product_ids": ids,
            "segments": segments, "unsupported": unsupported}
