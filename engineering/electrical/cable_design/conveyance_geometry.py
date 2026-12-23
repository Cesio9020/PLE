"""Derive tangent lengths for a selected plan polyline and supplied riser elbows."""

from __future__ import annotations

from hashlib import sha256
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.route_lengths import open_route_points, read_feet_dxf


def analyze_conveyance_geometry(data: object, source_bytes: bytes) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"source_path", "source_evidence", "layer", "vertices", "riser_elbows"}
    check_keys(data, keys, keys, "input")
    path = text(data["source_path"], "source_path")
    evidence = text(data["source_evidence"], "source_evidence")
    layer = text(data["layer"], "layer")
    document = read_feet_dxf(source_bytes)
    matches = [entity for entity in document.modelspace() if entity.dxf.layer.casefold() == layer.casefold()]
    raw_points = open_route_points(matches, layer)
    points = [(float(p[0]), float(p[1])) for p in raw_points]
    vectors = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])]
    lengths = [math.hypot(*vector) for vector in vectors]
    if any(not math.isfinite(length) or length <= 0 for length in lengths):
        raise InputError("route must have finite, nonzero plan segments")
    unit = [(vector[0] / length, vector[1] / length) for vector, length in zip(vectors, lengths)]
    raw_vertices = sequence(data["vertices"], "vertices")
    if len(raw_vertices) != len(points) - 2:
        raise InputError("vertices must explicitly classify every interior polyline vertex in order")
    trims: list[float | None] = [0.0] * len(points)
    missing_inputs: list[str] = []
    bends = []
    classifications = []
    for i, raw in enumerate(raw_vertices, start=1):
        label = f"vertices[{i - 1}]"
        item = mapping(raw, label)
        kind = text(item.get("kind"), f"{label}.kind")
        allowed = {"kind", "evidence", "radius_ft"} if kind == "bend" else {"kind", "evidence"}
        if kind not in {"bend", "structure", "straight"}:
            raise InputError(f"{label}.kind must be bend, structure or straight")
        check_keys(item, {"kind", "evidence"}, allowed, label)
        vertex_evidence = text(item["evidence"], f"{label}.evidence")
        a, b = unit[i - 1], unit[i]
        angle = math.atan2(abs(a[0] * b[1] - a[1] * b[0]), a[0] * b[0] + a[1] * b[1])
        if kind == "straight" and angle > 1e-10:
            raise InputError(f"{label} is not a straight-through vertex")
        if kind == "bend":
            if angle <= 1e-10 or math.pi - angle <= 1e-10:
                raise InputError(f"{label} bend must have a deflection strictly between 0 and 180 degrees")
            radius = number(item["radius_ft"], f"{label}.radius_ft") if item.get("radius_ft") is not None else None
            if radius is None:
                missing_inputs.append(f"{label}.radius_ft")
            tangent = radius * math.tan(angle / 2) if radius is not None else None
            arc_length = radius * angle if radius is not None else None
            if (tangent is not None and not math.isfinite(tangent)) or (
                    arc_length is not None and not math.isfinite(arc_length)):
                raise InputError(f"{label} tangent exceeds the supported numeric range")
            trims[i] = tangent
            bends.append({"vertex_index": i, "point_ft": list(points[i]), "angle_deg": math.degrees(angle),
                          "radius_ft": radius, "tangent_ft": tangent, "arc_length_ft": arc_length,
                          "entry_ft": ([points[i][j] - a[j] * tangent for j in (0, 1)]
                                       if tangent is not None else None),
                          "exit_ft": ([points[i][j] + b[j] * tangent for j in (0, 1)]
                                      if tangent is not None else None),
                          "evidence": vertex_evidence})
        classifications.append({"vertex_index": i, "kind": kind, "evidence": vertex_evidence})

    risers = []
    ends: set[str] = set()
    for index, raw in enumerate(sequence(data["riser_elbows"], "riser_elbows")):
        label = f"riser_elbows[{index}]"
        item = mapping(raw, label)
        fields = {"end", "radius_ft", "vertical_straight_ft", "evidence"}
        check_keys(item, fields - {"vertical_straight_ft"}, fields, label)
        end = text(item["end"], f"{label}.end")
        if end not in {"start", "end"} or end in ends:
            raise InputError(f"{label}.end must uniquely be start or end")
        ends.add(end)
        radius = number(item["radius_ft"], f"{label}.radius_ft")
        trims[0 if end == "start" else -1] = radius
        arc_length = radius * (math.pi / 2)
        if not math.isfinite(arc_length):
            raise InputError(f"{label} arc length exceeds the supported numeric range")
        vertical = (number(item["vertical_straight_ft"], f"{label}.vertical_straight_ft", allow_zero=True)
                    if item.get("vertical_straight_ft") is not None else None)
        if vertical is None:
            missing_inputs.append(f"{label}.vertical_straight_ft")
        risers.append({"end": end, "radius_ft": radius, "angle_deg": 90, "horizontal_tangent_ft": radius,
                       "arc_length_ft": arc_length, "vertical_straight_ft": vertical,
                       "evidence": text(item["evidence"], f"{label}.evidence")})

    straights = []
    for i, length in enumerate(lengths):
        start_trim, end_trim = trims[i], trims[i + 1]
        known_trims = (start_trim if start_trim is not None else 0) + (end_trim if end_trim is not None else 0)
        if length - known_trims < -1e-9:
            raise InputError(f"plan segment {i + 1} cannot accommodate adjacent bend tangencies")
        remaining = (max(0.0, length - known_trims)
                     if start_trim is not None and end_trim is not None else None)
        straights.append({"segment_no": i + 1, "length_ft": remaining,
                          "start_ft": ([points[i][j] + unit[i][j] * start_trim for j in (0, 1)]
                                       if start_trim is not None else None),
                          "end_ft": ([points[i + 1][j] - unit[i][j] * end_trim for j in (0, 1)]
                                     if end_trim is not None else None)})
    try:
        total = (math.fsum([*(item["length_ft"] for item in straights),
                            *(item["arc_length_ft"] for item in bends),
                            *(item["arc_length_ft"] + item["vertical_straight_ft"] for item in risers)])
                 if not missing_inputs else None)
    except OverflowError as exc:
        raise InputError("route length exceeds the supported numeric range") from exc
    if total is not None and not math.isfinite(total):
        raise InputError("route length exceeds the supported numeric range")
    return {"status": "partial", "source_path": path, "source_evidence": evidence,
            "sha256": sha256(source_bytes).hexdigest(), "layer": layer,
            "entity_handle": matches[0].dxf.handle, "vertices": classifications,
            "plan_straights": straights, "plan_bends": bends, "riser_elbows": risers,
            "centerline_length_ft": total, "missing_inputs": missing_inputs,
            "limitations": "Selected polyline vertices represent sharp theoretical intersections, not existing curved "
            "segments. Riser elbows are 90 degrees with caller-supplied vertical straight lengths measured beyond "
            "their vertical tangencies. Structures and radii are caller classified. Route selection, source scale, "
            "clearance of the actual arcs, elevations, other fittings, construction and pulling feasibility are not verified."}
