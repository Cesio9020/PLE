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
    if not math.isfinite(result.area) or result.area <= 0:
        raise InputError(f"{label} area must be finite and positive")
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
    optional_inventories = {"framing_zones", "intakes", "obstructions"}
    optional_clearances = {"intake_clearance_ft", "basin_clearance_ft", "minimum_basin_clearance_ft"}
    optional = optional_inventories | optional_clearances
    check_keys(data, keys - optional, keys, "input")
    missing_inputs = sorted(key for key in optional if data.get(key) is None)
    evidence = text(data["evidence"], "evidence")
    zone = _rectangle(data["equipment_zone_ft"], "equipment_zone_ft")
    intake_clearance = (number(data["intake_clearance_ft"], "intake_clearance_ft", allow_zero=True)
                        if data.get("intake_clearance_ft") is not None else None)
    basin = (number(data["basin_clearance_ft"], "basin_clearance_ft", allow_zero=True)
             if data.get("basin_clearance_ft") is not None else None)
    basin_min = (number(data["minimum_basin_clearance_ft"], "minimum_basin_clearance_ft", allow_zero=True)
                 if data.get("minimum_basin_clearance_ft") is not None else None)

    def parse_entries(raw: object, label: str, keys: set[str], *, required: bool = True,
                      optional: frozenset[str] = frozenset()):
        entries = _items(raw, label) if required else list(sequence(raw, label))
        ids = set()
        result = []
        for i, entry in enumerate(entries):
            name = f"{label}[{i}]"
            item = mapping(entry, name)
            check_keys(item, keys - optional, keys, name)
            ident = text(item["id"], f"{name}.id")
            if ident in ids:
                raise InputError(f"{label} ids must be unique")
            ids.add(ident)
            result.append((name, ident, item, text(item["evidence"], f"{name}.evidence")))
        return result

    framing = []
    for label, ident, item, source in parse_entries(
        data.get("framing_zones") if data.get("framing_zones") is not None else [], "framing_zones",
        {"id", "rectangle_ft", "allowable_psf", "evidence"},
        required=data.get("framing_zones") is not None, optional=frozenset({"allowable_psf"}),
    ):
        geometry = _rectangle(item["rectangle_ft"], f"{label}.rectangle_ft")
        if any(geometry.intersection(other["geometry"]).area > 0 for other in framing):
            raise InputError("framing zones must not overlap in area")
        allowable = (number(item["allowable_psf"], f"{label}.allowable_psf")
                     if item.get("allowable_psf") is not None else None)
        if allowable is None:
            missing_inputs.append(f"framing_zones[{ident}].allowable_psf")
        framing.append({"id": ident, "geometry": geometry, "allowable": allowable,
                        "evidence": source})
    intakes = []
    for label, ident, item, source in parse_entries(
        data.get("intakes") if data.get("intakes") is not None else [], "intakes", {"id", "point_ft", "evidence"},
        required=data.get("intakes") is not None,
    ):
        point = sequence(item["point_ft"], f"{label}.point_ft")
        if len(point) != 2:
            raise InputError(f"{label}.point_ft must contain two coordinates")
        intakes.append({"id": ident, "geometry": Point(*(_finite(v, f"{label}.point_ft") for v in point)),
                        "evidence": source})
    obstacles = []
    for label, ident, item, source in parse_entries(
        data.get("obstructions") if data.get("obstructions") is not None else [],
        "obstructions", {"id", "rectangle_ft", "evidence"}, required=False
    ):
        obstacles.append({"id": ident, "geometry": _rectangle(item["rectangle_ft"], f"{label}.rectangle_ft"),
                          "evidence": source})
    cells = []
    for label, ident, item, source in parse_entries(
        data["cells"], "cells", {"id", "rectangle_ft", "operating_weight_lb", "air_clearance_ft", "evidence"},
        optional=frozenset({"operating_weight_lb", "air_clearance_ft"}),
    ):
        weight = (number(item["operating_weight_lb"], f"{label}.operating_weight_lb")
                  if item.get("operating_weight_lb") is not None else None)
        if weight is None:
            missing_inputs.append(f"cells[{ident}].operating_weight_lb")
        clearance = (number(item["air_clearance_ft"], f"{label}.air_clearance_ft", allow_zero=True)
                     if item.get("air_clearance_ft") is not None else None)
        if clearance is None:
            missing_inputs.append(f"cells[{ident}].air_clearance_ft")
        cells.append({"id": ident, "geometry": _rectangle(item["rectangle_ft"], f"{label}.rectangle_ft"),
                      "weight": weight, "clearance": clearance,
                      "evidence": source})

    results = []
    expanded = []
    margins: list[float] = []
    for cell in cells:
        geom = cell["geometry"]
        clearance = cell["clearance"]
        clearance_geom = None
        if clearance is not None:
            xmin, ymin, xmax, ymax = geom.bounds
            clearance_geom = box(xmin - clearance, ymin - clearance, xmax + clearance, ymax + clearance)
            if not math.isfinite(clearance_geom.area):
                raise InputError(f"cell {cell['id']} clearance area is not finite")
            expanded.append(clearance_geom)
        pressure = cell["weight"] / geom.area if cell["weight"] is not None else None
        if pressure is not None and not math.isfinite(pressure):
            raise InputError(f"cell {cell['id']} support pressure is not finite")
        matching = [frame for frame in framing if frame["geometry"].covers(geom)]
        frame_result: dict[str, Any] = (
            {"status": "not_evaluated", "reason": "Framing zones were not supplied."}
            if data.get("framing_zones") is None else
            {"status": "fail", "reason": "Support is not wholly within one framing zone."}
        )
        if len(matching) == 1:
            frame = matching[0]
            frame_result = {
                "status": "not_evaluated",
                "zone_id": frame["id"], "zone_evidence": frame["evidence"],
                "support_area_sqft": geom.area, "pressure_psf": pressure,
                "allowable_psf": frame["allowable"], "relative_margin": None,
            }
            if pressure is not None and frame["allowable"] is not None:
                margin = (frame["allowable"] - pressure) / frame["allowable"]
                if not math.isfinite(margin):
                    raise InputError(f"cell {cell['id']} support margin is not finite")
                margins.append(margin)
                frame_result.update(status="pass" if pressure <= frame["allowable"] else "fail",
                                    relative_margin=margin)
            else:
                frame_result["reason"] = "Operating weight or framing allowable was not supplied."
        intake_results = [{
            "id": intake["id"], "distance_ft": geom.distance(intake["geometry"]),
            "minimum_ft": intake_clearance,
            "status": ("not_evaluated" if intake_clearance is None else
                       "pass" if geom.distance(intake["geometry"]) >= intake_clearance else "fail"),
            "evidence": intake["evidence"],
        } for intake in intakes]
        obstacle_results = [{
            "id": obstacle["id"], "distance_ft": geom.distance(obstacle["geometry"]),
            "minimum_ft": clearance,
            "status": ("fail" if geom.intersects(obstacle["geometry"]) else
                       "not_evaluated" if clearance is None else
                       "pass" if geom.distance(obstacle["geometry"]) >= clearance else "fail"),
            "evidence": obstacle["evidence"],
        } for obstacle in obstacles]
        results.append({
            "id": cell["id"], "evidence": cell["evidence"], "operating_weight_lb": cell["weight"],
            "rectangle_ft": list(geom.bounds), "air_clearance_ft": clearance,
            "support_area_sqft": geom.area, "support_pressure_psf": pressure,
            "equipment_zone_status": (
                "fail" if not zone.covers(geom) else
                "not_evaluated" if clearance_geom is None else
                "pass" if zone.covers(clearance_geom) else "fail"
            ),
            "framing_zone": frame_result, "intakes": intake_results, "obstructions": obstacle_results,
            "intakes_status": ("not_evaluated" if data.get("intakes") is None or intake_clearance is None
                               else "evaluated"),
            "obstructions_status": ("not_evaluated" if data.get("obstructions") is None or clearance is None
                                    else "evaluated"),
        })
    pairs = []
    for i, first in enumerate(cells):
        for second in cells[i + 1:]:
            distance = first["geometry"].distance(second["geometry"])
            known_clearances = [clearance for clearance in (first["clearance"], second["clearance"])
                                if clearance is not None]
            required = max(known_clearances) if len(known_clearances) == 2 else None
            definitely_fails = (first["geometry"].intersects(second["geometry"]) or
                                any(distance < clearance for clearance in known_clearances))
            pairs.append({"cells": [first["id"], second["id"]], "distance_ft": distance,
                          "minimum_ft": required,
                          "status": ("fail" if definitely_fails else
                                     "not_evaluated" if required is None else "pass")})
    geometry_passes = (
        all(r["equipment_zone_status"] == "pass" for r in results)
        and all(p["status"] == "pass" for p in pairs)
        and all(o["status"] == "pass" for r in results for o in r["obstructions"])
    )
    roof_area: dict[str, Any] = {"status": "not_evaluated", "reason": "Resolve layout clearance failures first."}
    if geometry_passes and data.get("obstructions") is not None:
        occupied = unary_union(expanded).area
        roof_area = {"status": "evaluated", "equipment_zone_sqft": zone.area,
                     "occupied_with_clearance_sqft": occupied,
                     "relative_margin": (zone.area - occupied) / zone.area}
    elif geometry_passes:
        roof_area["reason"] = "Obstruction inventory was not supplied."
    elif any(cell["clearance"] is None for cell in cells):
        roof_area["reason"] = "Cell clearance inputs are missing or layout clearance failures remain."
    structural_margin: dict[str, Any] = {"status": "not_evaluated",
                                         "reason": "Not every cell has a containing zone and complete load inputs."}
    if len(margins) == len(cells):
        structural_margin = {"status": "evaluated", "relative_margin": min(margins)}
    return {
        "status": "partial", "evidence": evidence, "missing_inputs": sorted(missing_inputs),
        "cells": results, "cell_pairs": pairs,
        "basin_clearance": {"value_ft": basin, "minimum_ft": basin_min,
                            "status": ("not_evaluated" if basin is None or basin_min is None else
                                       "pass" if basin >= basin_min else "fail")},
        "roof_area": roof_area, "structural_margin": structural_margin,
        "limitations": (
            "Caller supplies all geometry, dimensions, limits and evidence in a common feet-based plan. "
            "Intakes are points and cell rectangles represent the full source envelope; verify real geometry and elevations. "
            "Clearances use plan distances and rectangular face expansions; shared clearance areas are counted once. "
            "This is not a beam, load-path, connection, wind, seismic, or complete structural analysis or design approval. "
            "Verify all obstructions, sources, equipment, maintenance access and other project requirements."
        ),
    }
