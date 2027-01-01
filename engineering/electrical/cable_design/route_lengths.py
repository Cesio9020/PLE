"""Measure explicitly selected straight-segment DXF routes in feet."""

from __future__ import annotations

from hashlib import sha256
from io import StringIO
import math
from typing import Any

import ezdxf

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


_INSUNITS_TO_FT: dict[int, tuple[str, float]] = {
    1: ("inches", 1.0 / 12.0),
    2: ("feet", 1.0),
    4: ("millimeters", 1.0 / 304.8),
    5: ("centimeters", 1.0 / 30.48),
    6: ("meters", 1.0 / 0.3048),
}
_ANNOTATION_DXFTYPES = {"TEXT", "MTEXT", "DIMENSION", "LEADER", "MLEADER", "POINT"}


def read_feet_dxf(
    source_bytes: bytes,
    *,
    allow_unit_conversion: bool = False,
    unit_scale_to_ft: float | None = None,
) -> tuple[Any, float, str]:
    try:
        source_text = source_bytes.decode("utf-8-sig")
        document = ezdxf.read(StringIO(source_text))
    except (UnicodeDecodeError, ezdxf.DXFError, ValueError, IndexError) as exc:
        raise InputError(f"could not read UTF-8 text DXF: {exc}") from exc
    insunits = int(document.header.get("$INSUNITS", 0))
    if not allow_unit_conversion:
        if insunits != 2:
            raise InputError("DXF $INSUNITS must explicitly specify feet")
        return document, 1.0, "feet"
    if unit_scale_to_ft is not None:
        return document, unit_scale_to_ft, f"custom_scale_insunits_{insunits}"
    if insunits not in _INSUNITS_TO_FT:
        raise InputError(
            f"DXF $INSUNITS={insunits} has no automatic feet conversion; supply unit_scale_to_ft with allow_unit_conversion: true"
        )
    uname, scale = _INSUNITS_TO_FT[insunits]
    return document, scale, uname


def open_route_points(matches: list[Any], layer: str, *, allow_layer_annotations: bool = False) -> tuple[Any, list[Any]]:
    filtered = (
        [m for m in matches if m.dxftype() not in _ANNOTATION_DXFTYPES]
        if allow_layer_annotations else matches
    )
    if len(filtered) != 1 or filtered[0].dxftype() != "LWPOLYLINE":
        raise InputError(f"layer {layer!r} must contain exactly one modelspace LWPOLYLINE and no other entities")
    entity = filtered[0]
    if entity.closed or tuple(entity.dxf.extrusion) != (0.0, 0.0, 1.0):
        raise InputError(f"layer {layer!r} must contain an open, unrotated LWPOLYLINE")
    points = list(entity.get_points("xyb"))
    if not 2 <= len(points) <= 10000:
        raise InputError(f"layer {layer!r} must contain 2 to 10000 vertices")
    if any(not all(math.isfinite(float(value)) for value in point) or point[2] != 0 for point in points):
        raise InputError(f"layer {layer!r} contains a non-finite vertex or curved segment")
    return entity, points


def measure_dxf_routes(data: object, source_bytes: bytes) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {
        "source_path", "source_evidence", "termination_allowance_each_ft",
        "allowance_evidence", "routes",
        "allow_unit_conversion", "unit_scale_to_ft", "allow_layer_annotations",
    }
    check_keys(data, {"source_path", "source_evidence", "routes"}, fields, "input")
    allow_conv = data.get("allow_unit_conversion", False)
    if not isinstance(allow_conv, bool):
        raise InputError("allow_unit_conversion must be a boolean")
    allow_annot = data.get("allow_layer_annotations", False)
    if not isinstance(allow_annot, bool):
        raise InputError("allow_layer_annotations must be a boolean")
    u_scale = number(data["unit_scale_to_ft"], "unit_scale_to_ft") if data.get("unit_scale_to_ft") is not None else None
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

    document, scale_ft, unit_name = read_feet_dxf(
        source_bytes, allow_unit_conversion=allow_conv, unit_scale_to_ft=u_scale,
    )

    entities: dict[str, list[Any]] = {layer: [] for layer in layers}
    for entity in document.modelspace():
        key = entity.dxf.layer.casefold()
        if key in entities:
            entities[key].append(entity)

    results = []
    for route in selections:
        matches = entities[route["layer"].casefold()]
        entity, points = open_route_points(matches, route["layer"], allow_layer_annotations=allow_annot)
        segments = []
        for start, end in zip(points, points[1:]):
            sx, sy = float(start[0]) * scale_ft, float(start[1]) * scale_ft
            ex, ey = float(end[0]) * scale_ft, float(end[1]) * scale_ft
            length = math.hypot(ex - sx, ey - sy)
            if not math.isfinite(length):
                raise InputError(f"layer {route['layer']!r} has a segment outside the supported numeric range")
            segments.append({
                "start_xy_ft": [sx, sy],
                "end_xy_ft": [ex, ey],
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
    out_dict: dict[str, Any] = {
        "status": "partial", "source_path": path, "source_evidence": source_evidence,
        "sha256": sha256(source_bytes).hexdigest(),
        "termination_allowance_each_ft": allowance, "allowance_evidence": allowance_evidence,
        "routes": results, "missing_inputs": missing_inputs,
        "limitations": (
            "Measures one explicitly selected open straight-segment modelspace LWPOLYLINE per layer "
            "in a UTF-8 text DXF with feet units (or explicit unit conversion when allow_unit_conversion is true). "
            "Diagonal segments are measured as drawn. "
            "Vertical lengths and allowances are caller supplied; route selection, completeness, "
            "drawing scale, applicability, and engineering compliance are not verified."
        ),
    }
    if allow_conv:
        out_dict["dxf_units"] = unit_name
        out_dict["unit_scale_to_ft"] = scale_ft
    return out_dict
