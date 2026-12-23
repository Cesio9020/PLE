"""Measure explicitly selected straight-segment DXF routes in feet."""

from __future__ import annotations

from hashlib import sha256
from io import StringIO
import math
from typing import Any

import ezdxf

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def read_feet_dxf(source_bytes: bytes) -> Any:
    try:
        source_text = source_bytes.decode("utf-8-sig")
        document = ezdxf.read(StringIO(source_text))
    except (UnicodeDecodeError, ezdxf.DXFError, ValueError, IndexError) as exc:
        raise InputError(f"could not read UTF-8 text DXF: {exc}") from exc
    if document.header.get("$INSUNITS", 0) != 2:
        raise InputError("DXF $INSUNITS must explicitly specify feet")
    return document


def open_route_points(matches: list[Any], layer: str) -> list[Any]:
    if len(matches) != 1 or matches[0].dxftype() != "LWPOLYLINE":
        raise InputError(f"layer {layer!r} must contain exactly one modelspace LWPOLYLINE and no other entities")
    entity = matches[0]
    if entity.closed or tuple(entity.dxf.extrusion) != (0.0, 0.0, 1.0):
        raise InputError(f"layer {layer!r} must contain an open, unrotated LWPOLYLINE")
    points = list(entity.get_points("xyb"))
    if not 2 <= len(points) <= 10000:
        raise InputError(f"layer {layer!r} must contain 2 to 10000 vertices")
    if any(not all(math.isfinite(float(value)) for value in point) or point[2] != 0 for point in points):
        raise InputError(f"layer {layer!r} contains a non-finite vertex or curved segment")
    return points


def measure_dxf_routes(data: object, source_bytes: bytes) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {
        "source_path", "source_evidence", "termination_allowance_each_ft",
        "allowance_evidence", "routes",
    }
    check_keys(data, {"source_path", "source_evidence", "routes"}, fields, "input")
    path = text(data["source_path"], "source_path")
    source_evidence = text(data["source_evidence"], "source_evidence")
    allowance = (number(data["termination_allowance_each_ft"], "termination_allowance_each_ft", allow_zero=True)
                 if data.get("termination_allowance_each_ft") is not None else None)
    allowance_evidence = (text(data["allowance_evidence"], "allowance_evidence")
                          if data.get("allowance_evidence") is not None else None)
    missing_inputs = [key for key in ("termination_allowance_each_ft", "allowance_evidence")
                      if data.get(key) is None]
    allowance_total = 2 * allowance if allowance is not None else None
    if allowance_total is not None and not math.isfinite(allowance_total):
        raise InputError("termination allowance total exceeds the supported numeric range")
    raw_routes = sequence(data["routes"], "routes")
    if not raw_routes or len(raw_routes) > 1000:
        raise InputError("routes must contain between 1 and 1000 entries")
    selections = []
    circuits: set[str] = set()
    layers: set[str] = set()
    for index, raw in enumerate(raw_routes):
        label = f"routes[{index}]"
        route = mapping(raw, label)
        route_fields = {"circuit", "layer", "vertical_ft", "vertical_evidence"}
        check_keys(route, {"circuit", "layer"}, route_fields, label)
        circuit = text(route["circuit"], f"{label}.circuit")
        layer = text(route["layer"], f"{label}.layer")
        if circuit.casefold() in circuits or layer.casefold() in layers:
            raise InputError(f"{label} duplicates a circuit or layer")
        circuits.add(circuit.casefold())
        layers.add(layer.casefold())
        missing_inputs.extend(f"{label}.{key}" for key in ("vertical_ft", "vertical_evidence")
                              if route.get(key) is None)
        selections.append({
            "circuit": circuit, "layer": layer,
            "vertical_ft": (number(route["vertical_ft"], f"{label}.vertical_ft", allow_zero=True)
                            if route.get("vertical_ft") is not None else None),
            "vertical_evidence": (text(route["vertical_evidence"], f"{label}.vertical_evidence")
                                  if route.get("vertical_evidence") is not None else None),
        })

    document = read_feet_dxf(source_bytes)

    entities: dict[str, list[Any]] = {layer: [] for layer in layers}
    for entity in document.modelspace():
        key = entity.dxf.layer.casefold()
        if key in entities:
            entities[key].append(entity)

    results = []
    for route in selections:
        matches = entities[route["layer"].casefold()]
        points = open_route_points(matches, route["layer"])
        entity = matches[0]
        segments = []
        for start, end in zip(points, points[1:]):
            length = math.hypot(float(end[0] - start[0]), float(end[1] - start[1]))
            if not math.isfinite(length):
                raise InputError(f"layer {route['layer']!r} has a segment outside the supported numeric range")
            segments.append({
                "start_xy_ft": [float(start[0]), float(start[1])],
                "end_xy_ft": [float(end[0]), float(end[1])],
                "length_ft": length,
            })
        try:
            horizontal = math.fsum(segment["length_ft"] for segment in segments)
        except OverflowError as exc:
            raise InputError(f"layer {route['layer']!r} has a total outside the supported numeric range") from exc
        total = (horizontal + route["vertical_ft"] + allowance_total
                 if route["vertical_ft"] is not None and route["vertical_evidence"] is not None
                 and allowance_total is not None and allowance_evidence is not None else None)
        if total is not None and not math.isfinite(total):
            raise InputError(f"layer {route['layer']!r} has a total outside the supported numeric range")
        results.append({
            **route, "entity_handle": entity.dxf.handle, "segments": segments,
            "horizontal_ft": horizontal, "termination_allowance_total_ft": allowance_total,
            "unrounded_length_ft": total, "length_ft_rounded_up": math.ceil(total) if total is not None else None,
        })
    return {
        "status": "partial", "source_path": path, "source_evidence": source_evidence,
        "sha256": sha256(source_bytes).hexdigest(),
        "termination_allowance_each_ft": allowance, "allowance_evidence": allowance_evidence,
        "routes": results, "missing_inputs": missing_inputs,
        "limitations": (
            "Measures one explicitly selected open straight-segment modelspace LWPOLYLINE per layer "
            "in a UTF-8 text DXF with feet units. Diagonal segments are measured as drawn. "
            "Vertical lengths and allowances are caller supplied; route selection, completeness, "
            "drawing scale, applicability, and engineering compliance are not verified."
        ),
    }
