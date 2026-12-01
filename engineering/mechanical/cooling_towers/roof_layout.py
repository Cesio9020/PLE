"""Partial checks of supplied cooling-tower roof layout geometry."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import Point, box
from shapely.ops import unary_union

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.mechanical.cooling_towers.york_tower import _finite


def _rectangle(value: object, label: str):
    values = sequence(value, label)
    if len(values) != 4:
        raise InputError(f"{label} must contain [xmin, ymin, xmax, ymax] in feet")
    xmin, ymin, xmax, ymax = (_finite(v, label) for v in values)
    if xmin >= xmax or ymin >= ymax:
        raise InputError(f"{label} must have positive width and height")
    result = box(xmin, ymin, xmax, ymax)
    if not math.isfinite(result.area):
        raise InputError(f"{label} area must be finite")
    return result


def _items(value: object, label: str) -> list:
    items = list(sequence(value, label))
    if not items:
        raise InputError(f"{label} must not be empty")
    return items


def check_cooling_roof_layout(data: object) -> dict[str, Any]:
    """Compare axis-aligned support rectangles with supplied layout criteria."""
    data = mapping(data, "input")
    keys = {"evidence", "equipment_zone_ft", "framing_zones", "intakes", "obstructions", "cells",
            "intake_clearance_ft", "basin_clearance_ft", "minimum_basin_clearance_ft"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["evidence"], "evidence")
    zone = _rectangle(data["equipment_zone_ft"], "equipment_zone_ft")
    intake_clearance = number(data["intake_clearance_ft"], "intake_clearance_ft", allow_zero=True)
    basin = number(data["basin_clearance_ft"], "basin_clearance_ft", allow_zero=True)
    basin_min = number(data["minimum_basin_clearance_ft"], "minimum_basin_clearance_ft", allow_zero=True)

    def parse_entries(raw: object, label: str, keys: set[str], *, required: bool = True):
        entries = _items(raw, label) if required else list(sequence(raw, label))
        ids = set()
        result = []
        for i, entry in enumerate(entries):
            name = f"{label}[{i}]"
            item = mapping(entry, name)
            check_keys(item, keys, keys, name)
            ident = text(item["id"], f"{name}.id")
            if ident in ids:
                raise InputError(f"{label} ids must be unique")
            ids.add(ident)
            result.append((name, ident, item, text(item["evidence"], f"{name}.evidence")))
        return result

    framing = []
    for label, ident, item, source in parse_entries(
        data["framing_zones"], "framing_zones", {"id", "rectangle_ft", "allowable_psf", "evidence"}
    ):
        geometry = _rectangle(item["rectangle_ft"], f"{label}.rectangle_ft")
        if any(geometry.intersection(other["geometry"]).area > 0 for other in framing):
            raise InputError("framing zones must not overlap in area")
        framing.append({"id": ident, "geometry": geometry,
                        "allowable": number(item["allowable_psf"], f"{label}.allowable_psf"),
                        "evidence": source})
    intakes = []
    for label, ident, item, source in parse_entries(
        data["intakes"], "intakes", {"id", "point_ft", "evidence"}
    ):
        point = sequence(item["point_ft"], f"{label}.point_ft")
        if len(point) != 2:
            raise InputError(f"{label}.point_ft must contain two coordinates")
        intakes.append({"id": ident, "geometry": Point(*(_finite(v, f"{label}.point_ft") for v in point)),
                        "evidence": source})
    obstacles = []
    for label, ident, item, source in parse_entries(
        data["obstructions"], "obstructions", {"id", "rectangle_ft", "evidence"}, required=False
    ):
        obstacles.append({"id": ident, "geometry": _rectangle(item["rectangle_ft"], f"{label}.rectangle_ft"),
                          "evidence": source})
    cells = []
    for label, ident, item, source in parse_entries(
        data["cells"], "cells", {"id", "rectangle_ft", "operating_weight_lb", "air_clearance_ft", "evidence"}
    ):
        cells.append({"id": ident, "geometry": _rectangle(item["rectangle_ft"], f"{label}.rectangle_ft"),
                      "weight": number(item["operating_weight_lb"], f"{label}.operating_weight_lb"),
                      "clearance": number(item["air_clearance_ft"], f"{label}.air_clearance_ft", allow_zero=True),
                      "evidence": source})

    results = []
    expanded = []
    margins: list[float] = []
    for cell in cells:
        geom = cell["geometry"]
        clearance = cell["clearance"]
        xmin, ymin, xmax, ymax = geom.bounds
        clearance_geom = box(xmin - clearance, ymin - clearance, xmax + clearance, ymax + clearance)
        if not math.isfinite(clearance_geom.area):
            raise InputError(f"cell {cell['id']} clearance area is not finite")
        expanded.append(clearance_geom)
        matching = [frame for frame in framing if frame["geometry"].covers(geom)]
        frame_result: dict[str, Any] = {"status": "fail", "reason": "Support is not wholly within one framing zone."}
        if len(matching) == 1:
            frame = matching[0]
            pressure = cell["weight"] / geom.area
            margin = (frame["allowable"] - pressure) / frame["allowable"]
            if not math.isfinite(pressure) or not math.isfinite(margin):
                raise InputError(f"cell {cell['id']} support pressure or margin is not finite")
            margins.append(margin)
            frame_result = {
                "status": "pass" if pressure <= frame["allowable"] else "fail",
                "zone_id": frame["id"], "zone_evidence": frame["evidence"],
                "support_area_sqft": geom.area, "pressure_psf": pressure,
                "allowable_psf": frame["allowable"], "relative_margin": margin,
            }
        intake_results = [{
            "id": intake["id"], "distance_ft": geom.distance(intake["geometry"]),
            "minimum_ft": intake_clearance,
            "status": "pass" if geom.distance(intake["geometry"]) >= intake_clearance else "fail",
            "evidence": intake["evidence"],
        } for intake in intakes]
        obstacle_results = [{
            "id": obstacle["id"], "distance_ft": geom.distance(obstacle["geometry"]),
            "minimum_ft": clearance,
            "status": "pass" if not geom.intersects(obstacle["geometry"]) and
            geom.distance(obstacle["geometry"]) >= clearance else "fail",
            "evidence": obstacle["evidence"],
        } for obstacle in obstacles]
        results.append({
            "id": cell["id"], "evidence": cell["evidence"], "operating_weight_lb": cell["weight"],
            "rectangle_ft": list(geom.bounds), "air_clearance_ft": clearance,
            "equipment_zone_status": "pass" if zone.covers(clearance_geom) else "fail",
            "framing_zone": frame_result, "intakes": intake_results, "obstructions": obstacle_results,
        })
    pairs = []
    for i, first in enumerate(cells):
        for second in cells[i + 1:]:
            distance = first["geometry"].distance(second["geometry"])
            required = max(first["clearance"], second["clearance"])
            pairs.append({"cells": [first["id"], second["id"]], "distance_ft": distance,
                          "minimum_ft": required,
                          "status": "pass" if not first["geometry"].intersects(second["geometry"])
                          and distance >= required else "fail"})
    geometry_passes = (
        all(r["equipment_zone_status"] == "pass" for r in results)
        and all(p["status"] == "pass" for p in pairs)
        and all(o["status"] == "pass" for r in results for o in r["obstructions"])
    )
    roof_area: dict[str, Any] = {"status": "not_evaluated", "reason": "Resolve layout clearance failures first."}
    if geometry_passes:
        occupied = unary_union(expanded).area
        roof_area = {"status": "evaluated", "equipment_zone_sqft": zone.area,
                     "occupied_with_clearance_sqft": occupied,
                     "relative_margin": (zone.area - occupied) / zone.area}
    structural_margin: dict[str, Any] = {"status": "not_evaluated", "reason": "At least one support is not wholly in a framing zone."}
    if len(margins) == len(cells):
        structural_margin = {"status": "evaluated", "relative_margin": min(margins)}
    return {
        "status": "partial", "evidence": evidence, "cells": results, "cell_pairs": pairs,
        "basin_clearance": {"value_ft": basin, "minimum_ft": basin_min,
                            "status": "pass" if basin >= basin_min else "fail"},
        "roof_area": roof_area, "structural_margin": structural_margin,
        "limitations": (
            "Caller supplies all geometry, dimensions, limits and evidence in a common feet-based plan. "
            "Intakes are points and cell rectangles represent the full source envelope; verify real geometry and elevations. "
            "Clearances use plan distances and rectangular face expansions; shared clearance areas are counted once. "
            "This is not a beam, load-path, connection, wind, seismic, or complete structural analysis or design approval. "
            "Verify all obstructions, sources, equipment, maintenance access and other project requirements."
        ),
    }
