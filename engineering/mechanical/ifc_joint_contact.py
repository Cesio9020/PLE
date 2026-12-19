"""Screen selected IFC port connections for local coplanar mesh-face overlap."""

from __future__ import annotations

from typing import Any

import ifcopenshell
import ifcopenshell.geom
import numpy as np
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def review_joint_contacts(model: ifcopenshell.file, raw: object, ports: list[dict[str, Any]],
                          connections: list[dict[str, Any]]) -> dict[str, Any]:
    data = mapping(raw, "contact_review")
    keys = {"plane_tolerance_mm", "max_port_gap_mm", "joints"}
    check_keys(data, keys, keys, "contact_review")
    tolerance = number(data["plane_tolerance_mm"], "contact_review.plane_tolerance_mm", allow_zero=True)
    max_gap = number(data["max_port_gap_mm"], "contact_review.max_port_gap_mm", allow_zero=True)
    if max(tolerance, max_gap) > 10_000_000:
        raise InputError("contact_review tolerances must be within 10,000,000 mm")
    joints = sequence(data["joints"], "contact_review.joints")
    if not 1 <= len(joints) <= 100:
        raise InputError("contact_review.joints must contain 1 to 100 entries")
    port_map = {port["id"]: port for port in ports}
    pairs = {tuple(sorted(item["ports"])): item for item in connections}
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    meshes: dict[str, tuple[np.ndarray | None, str | None]] = {}

    def mesh(ident: str) -> tuple[np.ndarray | None, str | None]:
        if ident not in meshes:
            try:
                shape = ifcopenshell.geom.create_shape(settings, model.by_guid(ident))
                vertices = np.asarray(shape.geometry.verts, dtype=float).reshape(-1, 3).copy() * 1000
                faces = np.asarray(shape.geometry.faces, dtype=int).reshape(-1, 3).copy()
                if not len(vertices) or not len(faces) or len(faces) > 20000:
                    meshes[ident] = (None, "mesh empty or exceeds 20000 triangles")
                elif not np.all(np.isfinite(vertices)):
                    meshes[ident] = (None, "mesh contains nonfinite coordinates")
                else:
                    meshes[ident] = (vertices[faces], None)
            except (RuntimeError, ValueError, TypeError, IndexError, AttributeError) as exc:
                meshes[ident] = (None, f"mesh extraction failed: {exc}")
        return meshes[ident]

    def faces_on_plane(triangles: np.ndarray, axis: int, plane: float, window: Any) -> Any:
        selected = triangles[np.all(np.abs(triangles[:, :, axis] - plane) <= tolerance, axis=1)]
        other = [index for index in range(3) if index != axis]
        polygons = []
        for triangle in selected:
            polygon = Polygon(triangle[:, other])
            if polygon.is_valid and polygon.area > 0:
                polygons.append(polygon)
        return unary_union(polygons).intersection(window)

    results = []
    seen: set[tuple[tuple[str, ...], str]] = set()
    for index, value in enumerate(joints):
        label = f"contact_review.joints[{index}]"
        item = mapping(value, label)
        fields = {"port_ids", "plane_axis", "window_radius_mm", "minimum_area_mm2", "evidence"}
        check_keys(item, fields, fields, label)
        ids = [text(ident, f"{label}.port_ids") for ident in sequence(item["port_ids"], f"{label}.port_ids")]
        if len(ids) != 2 or ids[0] == ids[1] or any(ident not in port_map for ident in ids):
            raise InputError(f"{label}.port_ids must identify two distinct selected ports")
        axis_name = text(item["plane_axis"], f"{label}.plane_axis")
        if axis_name not in {"x", "y", "z"}:
            raise InputError(f"{label}.plane_axis must be x, y or z")
        key = (tuple(sorted(ids)), axis_name)
        if key in seen:
            raise InputError(f"{label} duplicates another port pair and plane axis")
        seen.add(key)
        connection = pairs.get(key[0])
        if connection is None:
            raise InputError(f"{label}.port_ids do not identify a modeled port connection")
        radius = number(item["window_radius_mm"], f"{label}.window_radius_mm")
        minimum_area = number(item["minimum_area_mm2"], f"{label}.minimum_area_mm2")
        if radius > 10_000_000 or minimum_area > 1e14:
            raise InputError(f"{label} window or area is out of range")
        record: dict[str, Any] = {
            "port_ids": ids, "plane_axis": axis_name, "window_radius_mm": radius,
            "minimum_area_mm2": minimum_area, "evidence": text(item["evidence"], f"{label}.evidence"),
            "contact_area_mm2": None, "status": "inconclusive", "issues": [],
        }
        issues = record["issues"]
        if not connection["both_selected"] or connection["issues"]:
            issues.append("port_connection_or_ownership_unresolved")
        positions = [port_map[ident]["position_mm"] for ident in ids]
        if any(position is None for position in positions):
            issues.append("port_position_unavailable")
        if connection["gap_mm"] is None or connection["gap_mm"] > max_gap:
            issues.append("port_gap_unavailable_or_exceeds_limit")
        owners = [port_map[ident]["owner_ids"] for ident in ids]
        if any(len(owner) != 1 for owner in owners) or owners[0] == owners[1]:
            issues.append("owners_not_distinct_and_unambiguous")
        if not issues:
            first, second = (mesh(owner[0]) for owner in owners)
            for owner, (_, problem) in zip(owners, (first, second)):
                if problem:
                    issues.append(f"{owner[0]}: {problem}")
            if not issues and first[0] is not None and second[0] is not None:
                center = (np.asarray(positions[0]) + np.asarray(positions[1])) / 2
                axis = {"x": 0, "y": 1, "z": 2}[axis_name]
                other = [i for i in range(3) if i != axis]
                window = box(center[other[0]] - radius, center[other[1]] - radius,
                             center[other[0]] + radius, center[other[1]] + radius)
                area = float(faces_on_plane(first[0], axis, float(center[axis]), window).intersection(
                    faces_on_plane(second[0], axis, float(center[axis]), window)).area)
                record["contact_area_mm2"] = area
                record["status"] = "area_at_or_above_minimum" if area >= minimum_area else "area_below_minimum"
        results.append(record)
    return {
        "plane_tolerance_mm": tolerance, "max_port_gap_mm": max_gap, "joints": results,
        "limitations": (
            "Only caller-selected axis-aligned planes and square windows around modeled ports are screened. "
            "Area is a 2D overlap of triangulated faces within the supplied plane tolerance, not proof of "
            "coplanarity, direct contact, sealing, a hollow flow path, pressure rating or constructibility. "
            "Meshes, port placements, selected thresholds and IFC representations require independent review. "
            "Unselected joints, oblique interfaces and non-face contact are not assessed."
        ),
    }
