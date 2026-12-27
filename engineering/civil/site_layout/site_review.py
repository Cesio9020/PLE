"""Partial checks of supplied phased site layouts; not a design approval."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, Point, Polygon, box

from engineering.civil.site_layout.site_ifc import _coordinate, create_site_ifc
from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _point(raw: object, label: str) -> tuple[float, float]:
    values = sequence(raw, label)
    if len(values) != 2:
        raise InputError(f"{label} must contain two coordinates")
    point = tuple(_coordinate(value, label) for value in values)
    if any(abs(value) > 1e7 for value in point):
        raise InputError(f"{label} coordinates must be within 10,000,000 metres of origin")
    return point[0], point[1]


def _polygon(raw: object, label: str) -> Polygon:
    points = [_point(point, label) for point in sequence(raw, label)]
    if not 3 <= len(points) <= 10000:
        raise InputError(f"{label} must contain between 3 and 10000 points")
    result = Polygon(points)
    if not result.is_valid or result.area <= 0:
        raise InputError(f"{label} must be a valid simple polygon with positive area")
    return result


def _boolean(raw: object, label: str) -> bool:
    if not isinstance(raw, bool):
        raise InputError(f"{label} must be a boolean")
    return raw


def _comparison(passed: bool) -> str:
    return "pass" if passed else "fail"


def _blocks_line(
    source: tuple[float, float], source_height: float,
    receiver: tuple[float, float], receiver_height: float,
    footprint: Polygon, height: float,
) -> bool:
    if height <= 0 or source == receiver:
        return False
    line = LineString([source, receiver])
    if not line.relate_pattern(footprint, "T********"):
        return False
    intersection = line.intersection(footprint)
    if intersection.is_empty or intersection.length <= 0:
        return False
    # A rectangle intersects a straight line in at most one segment.
    if intersection.geom_type != "LineString":
        raise InputError("barrier intersection cannot be evaluated")
    start, end = Point(intersection.coords[0]), Point(intersection.coords[-1])
    if footprint.contains(Point(source)) or footprint.contains(Point(receiver)):
        raise InputError("a source or receiver lies inside a different barrier footprint")
    fractions = (line.project(start, normalized=True), line.project(end, normalized=True))
    heights = [source_height + fraction * (receiver_height - source_height) for fraction in fractions]
    return min(heights) < height and max(heights) > 0


def check_site_layout(data: object) -> dict[str, Any]:
    """Compare selected criteria against both active phase snapshots."""
    data = mapping(data, "input")
    check_keys(data, {"layout", "criteria"}, {"layout", "criteria"}, "input")
    layout = mapping(data["layout"], "layout")
    create_site_ifc(layout, layout_only=True)
    criteria = mapping(data["criteria"], "criteria")
    keys = {
        "evidence", "parcel", "setback_m", "setback_exempt_types",
        "wetlands", "wetlands_complete", "expected_buildings_by_phase",
        "noise",
    }
    check_keys(criteria, keys, keys, "criteria")
    evidence = text(criteria["evidence"], "criteria.evidence")
    parcel = _polygon(criteria["parcel"], "criteria.parcel")
    setback = number(criteria["setback_m"], "criteria.setback_m", allow_zero=True)
    exempt = {text(value, "criteria.setback_exempt_types") for value in
              sequence(criteria["setback_exempt_types"], "criteria.setback_exempt_types")}
    wetlands_complete = _boolean(criteria["wetlands_complete"], "criteria.wetlands_complete")
    wetlands = []
    wetland_ids = set()
    for index, raw in enumerate(sequence(criteria["wetlands"], "criteria.wetlands")):
        label = f"criteria.wetlands[{index}]"
        item = mapping(raw, label)
        fields = {"id", "polygon", "building_buffer_m", "road_buffer_m", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in wetland_ids:
            raise InputError(f"{label}.id duplicates another wetland")
        wetland_ids.add(ident)
        wetlands.append({
            "id": ident, "geometry": _polygon(item["polygon"], f"{label}.polygon"),
            "building_buffer": number(item["building_buffer_m"], f"{label}.building_buffer_m", allow_zero=True),
            "road_buffer": number(item["road_buffer_m"], f"{label}.road_buffer_m", allow_zero=True),
            "evidence": text(item["evidence"], f"{label}.evidence"),
        })

    buildings: dict[str, dict[str, Any]] = {}
    for raw in sequence(layout["buildings"], "layout.buildings"):
        item = mapping(raw, "layout.buildings")
        ident = text(item["id"], "building.id")
        footprint = mapping(item["footprint"], f"{ident}.footprint")
        _point([footprint["x_min"], footprint["y_min"]], f"{ident}.footprint")
        _point([footprint["x_max"], footprint["y_max"]], f"{ident}.footprint")
        buildings[ident] = {
            "id": ident, "type": text(item["type"], f"{ident}.type"),
            "phase": item["phase"], "height": float(item["height_m"]),
            "geometry": box(footprint["x_min"], footprint["y_min"], footprint["x_max"], footprint["y_max"]),
        }
    networks = []
    for raw in sequence(layout["networks"], "layout.networks"):
        item = mapping(raw, "layout.networks")
        ident = text(item["id"], "network.id")
        networks.append({
            "id": ident, "type": text(item["type"], f"{ident}.type"),
            "phase": item["phase"], "geometry": LineString([_point(p, ident) for p in item["geom"]]),
            "width": float(item["width_m"]) if "width_m" in item else 0.0,
        })
    expected = mapping(criteria["expected_buildings_by_phase"], "criteria.expected_buildings_by_phase")
    check_keys(expected, {"1", "2"}, {"1", "2"}, "criteria.expected_buildings_by_phase")
    expected_ids = {}
    for phase in (1, 2):
        names = [text(x, f"expected_buildings_by_phase.{phase}") for x in
                 sequence(expected[str(phase)], f"expected_buildings_by_phase.{phase}")]
        if len(set(names)) != len(names):
            raise InputError(f"expected_buildings_by_phase.{phase} contains duplicates")
        expected_ids[phase] = set(names)
    if not expected_ids[1] <= expected_ids[2]:
        raise InputError("Phase 2 expected buildings must include all Phase 1 expected buildings")

    noise = mapping(criteria["noise"], "criteria.noise")
    noise_keys = {"inventory_complete", "sources", "receptors", "barrier_building_ids", "barrier_attenuation_db", "evidence"}
    check_keys(noise, noise_keys, noise_keys, "criteria.noise")
    noise_complete = _boolean(noise["inventory_complete"], "criteria.noise.inventory_complete")
    noise_evidence = text(noise["evidence"], "criteria.noise.evidence")
    attenuation = number(noise["barrier_attenuation_db"], "criteria.noise.barrier_attenuation_db", allow_zero=True)
    if attenuation > 1000:
        raise InputError("barrier attenuation must not exceed 1000 dB")
    barrier_ids = [text(x, "barrier_building_ids") for x in sequence(noise["barrier_building_ids"], "barrier_building_ids")]
    if len(set(barrier_ids)) != len(barrier_ids) or not set(barrier_ids) <= buildings.keys():
        raise InputError("barrier_building_ids must uniquely identify listed buildings")
    sources = []
    source_ids = set()
    for index, raw in enumerate(sequence(noise["sources"], "criteria.noise.sources")):
        label = f"criteria.noise.sources[{index}]"
        item = mapping(raw, label)
        fields = {"building_id", "sound_power_db", "source_height_m", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["building_id"], f"{label}.building_id")
        if ident not in buildings or ident in source_ids:
            raise InputError(f"{label}.building_id must uniquely identify a listed building")
        source_ids.add(ident)
        power = _coordinate(item["sound_power_db"], f"{label}.sound_power_db")
        if not -1000 <= power <= 1000:
            raise InputError(f"{label}.sound_power_db must be between -1000 and 1000")
        height = number(item["source_height_m"], f"{label}.source_height_m")
        sources.append({"building_id": ident, "power": power, "height": height,
                        "evidence": text(item["evidence"], f"{label}.evidence")})
    receptors = []
    receptor_ids = set()
    for index, raw in enumerate(sequence(noise["receptors"], "criteria.noise.receptors")):
        label = f"criteria.noise.receptors[{index}]"
        item = mapping(raw, label)
        fields = {"id", "point", "height_m", "limit_db", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in receptor_ids:
            raise InputError(f"{label}.id duplicates another receptor")
        receptor_ids.add(ident)
        limit = _coordinate(item["limit_db"], f"{label}.limit_db")
        if not -1000 <= limit <= 1000:
            raise InputError(f"{label}.limit_db must be between -1000 and 1000")
        receptors.append({"id": ident, "point": _point(item["point"], f"{label}.point"),
                          "height": number(item["height_m"], f"{label}.height_m"),
                          "limit": limit, "evidence": text(item["evidence"], f"{label}.evidence")})

    phases = []
    for phase in (1, 2):
        active = {ident: b for ident, b in buildings.items() if b["phase"] <= phase}
        active_networks = [n for n in networks if n["phase"] <= phase]
        building_reports = []
        for building in active.values():
            geom = building["geometry"]
            inside = parcel.covers(geom)
            distance = geom.distance(parcel.boundary) if inside else None
            setback_result = (
                "fail" if not inside else "not_applicable" if building["type"] in exempt
                else _comparison(distance >= setback)
            )
            wetland_reports = []
            for wetland in wetlands:
                clearance = geom.distance(wetland["geometry"])
                passed = geom.disjoint(wetland["geometry"]) and clearance >= wetland["building_buffer"]
                wetland_reports.append({"id": wetland["id"], "clearance_m": clearance,
                                        "required_m": wetland["building_buffer"],
                                        "comparison": _comparison(passed), "evidence": wetland["evidence"]})
            building_reports.append({"id": building["id"], "parcel_comparison": _comparison(inside),
                                     "setback_distance_m": distance, "setback_comparison": setback_result,
                                     "wetlands": wetland_reports})

        road_reports = []
        for road in active_networks:
            if road["type"] != "road":
                continue
            checks = []
            for wetland in wetlands:
                clearance = road["geometry"].distance(wetland["geometry"])
                required = road["width"] / 2 + wetland["road_buffer"]
                checks.append({"id": wetland["id"], "centerline_distance_m": clearance,
                               "required_centerline_distance_m": required,
                               "comparison": _comparison(clearance > required), "evidence": wetland["evidence"]})
            road_reports.append({"id": road["id"], "wetlands": checks})

        conflicts = []
        for network in active_networks:
            if network["type"] != "mv_power":
                continue
            for building in active.values():
                if network["phase"] != building["phase"] and network["geometry"].relate_pattern(building["geometry"], "T********"):
                    conflicts.append({"network_id": network["id"], "building_id": building["id"]})
        actual = set(active)
        program = {"missing": sorted(expected_ids[phase] - actual),
                   "unexpected": sorted(actual - expected_ids[phase])}
        program["comparison"] = _comparison(not program["missing"] and not program["unexpected"])

        noise_reports = []
        for receptor in receptors:
            contributions = []
            for source in sources:
                building = active.get(source["building_id"])
                if building is None:
                    continue
                center = building["geometry"].centroid
                point = (center.x, center.y)
                distance = math.dist((point[0], point[1], source["height"]),
                                     (receptor["point"][0], receptor["point"][1], receptor["height"]))
                if distance <= 0 or not math.isfinite(distance):
                    raise InputError("noise source and receptor must have a finite nonzero 3D separation")
                blockers = [
                    ident for ident in barrier_ids if ident in active and ident != source["building_id"]
                    and _blocks_line(point, source["height"], receptor["point"], receptor["height"],
                                     active[ident]["geometry"], active[ident]["height"])
                ]
                level = source["power"] - 20 * math.log10(distance) - 11 - (attenuation if blockers else 0)
                contributions.append({"building_id": source["building_id"], "distance_m": distance,
                                      "level_db": level, "blocking_building_ids": blockers,
                                      "evidence": source["evidence"]})
            if contributions:
                maximum = max(item["level_db"] for item in contributions)
                total = maximum + 10 * math.log10(sum(10 ** ((item["level_db"] - maximum) / 10) for item in contributions))
                comparison = _comparison(total <= receptor["limit"]) if noise_complete else "inconclusive"
            else:
                total, comparison = None, "inconclusive"
            noise_reports.append({"id": receptor["id"], "limit_db": receptor["limit"],
                                  "total_db": total, "comparison": comparison,
                                  "contributions": contributions, "evidence": receptor["evidence"]})
        phases.append({
            "phase": phase, "program": program, "buildings": building_reports,
            "roads": road_reports, "wetland_inventory": "confirmed" if wetlands_complete else "incomplete",
            "cross_phase_mv_conflicts": conflicts,
            "cross_phase_mv_comparison": _comparison(not conflicts),
            "noise": noise_reports,
            "noise_inventory": "confirmed" if noise_complete and receptors and sources else "incomplete",
        })
    return {
        "status": "partial", "evidence": evidence, "noise_evidence": noise_evidence,
        "inputs": dict(data), "phases": phases,
        "limitations": (
            "Checks only the supplied rectangles, criteria and phase snapshots; it does not read or validate the IFC, "
            "source evidence, inventory completeness, or applicable rules. It does not check network connectivity, "
            "access, road parcel limits, wetland buffers for MV lines, visual screening, program areas, height, "
            "retention, collisions and setbacks between buildings, fire separation, phase cost or full phase independence. "
            "Noise uses caller-selected point-source heights and rectangular barriers, not an acoustic survey. "
            "A partial check is not site feasibility, code compliance or engineering approval."
        ),
    }
