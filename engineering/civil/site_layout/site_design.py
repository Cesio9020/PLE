"""Additional partial checks for phased site networks and design criteria."""

from __future__ import annotations

from collections import deque
import math
from typing import Any

from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from engineering.civil.site_layout.site_ifc import create_site_ifc
from engineering.civil.site_layout.site_review import _blocks_line, _boolean, _comparison, _point
from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _ids(raw: object, label: str, available: set[str], *, allow_empty: bool = True) -> list[str]:
    result = [text(value, label) for value in sequence(raw, label)]
    if len(set(result)) != len(result) or not set(result) <= available or (not result and not allow_empty):
        raise InputError(f"{label} must contain {'one or more ' if not allow_empty else ''}unique listed building IDs")
    return result


def check_site_design(data: object) -> dict[str, Any]:
    """Compare explicit connectivity, area, separation, cost and sightline inputs."""
    data = mapping(data, "input")
    check_keys(data, {"layout", "criteria"}, {"layout", "criteria"}, "input")
    layout = mapping(data["layout"], "layout")
    create_site_ifc(layout, layout_only=True)
    criteria = mapping(data["criteria"], "criteria")
    keys = {"evidence", "inventory_complete", "connectivity", "separation", "retention", "cost", "sightlines"}
    check_keys(criteria, keys, keys, "criteria")
    evidence = text(criteria["evidence"], "criteria.evidence")
    complete = _boolean(criteria["inventory_complete"], "criteria.inventory_complete")

    def result(passed: bool) -> str:
        return _comparison(passed) if complete else "inconclusive"

    buildings: dict[str, dict[str, Any]] = {}
    for raw in sequence(layout["buildings"], "layout.buildings"):
        item = mapping(raw, "layout.buildings")
        ident = text(item["id"], "building.id")
        footprint = mapping(item["footprint"], "building.footprint")
        _point([footprint["x_min"], footprint["y_min"]], "building.footprint")
        _point([footprint["x_max"], footprint["y_max"]], "building.footprint")
        buildings[ident] = {
            "id": ident, "phase": item["phase"], "height": float(item["height_m"]),
            "geometry": box(footprint["x_min"], footprint["y_min"], footprint["x_max"], footprint["y_max"]),
        }
    available = set(buildings)
    networks = []
    for raw in sequence(layout["networks"], "layout.networks"):
        item = mapping(raw, "layout.networks")
        networks.append({
            "id": text(item["id"], "network.id"), "phase": item["phase"],
            "type": text(item["type"], "network.type"),
            "geometry": LineString([_point(p, "network.geom") for p in item["geom"]]),
            "width": float(item["width_m"]) if "width_m" in item else 0.0,
        })

    conn = mapping(criteria["connectivity"], "criteria.connectivity")
    fields = {
        "entrance", "utility_entry", "utility_node_id", "substation_id",
        "join_tolerance_m", "entrance_tolerance_m", "utility_tolerance_m",
        "building_connection_tolerance_m", "road_access_limit_m", "minimum_road_width_m",
        "road_building_ids", "powered_building_ids", "evidence",
    }
    check_keys(conn, fields, fields, "criteria.connectivity")
    conn_evidence = text(conn["evidence"], "criteria.connectivity.evidence")
    entry = Point(_point(conn["entrance"], "connectivity.entrance"))
    utility = Point(_point(conn["utility_entry"], "connectivity.utility_entry"))
    utility_node = text(conn["utility_node_id"], "connectivity.utility_node_id")
    substation = text(conn["substation_id"], "connectivity.substation_id")
    if substation not in buildings or utility_node not in layout["graph"]["nodes"] or utility_node in buildings:
        raise InputError("connectivity requires a listed substation and a non-building utility graph node")
    tol = number(conn["join_tolerance_m"], "connectivity.join_tolerance_m", allow_zero=True)
    entry_tol = number(conn["entrance_tolerance_m"], "connectivity.entrance_tolerance_m", allow_zero=True)
    utility_tol = number(conn["utility_tolerance_m"], "connectivity.utility_tolerance_m", allow_zero=True)
    endpoint_tol = number(conn["building_connection_tolerance_m"], "connectivity.building_connection_tolerance_m", allow_zero=True)
    access_limit = number(conn["road_access_limit_m"], "connectivity.road_access_limit_m", allow_zero=True)
    min_width = number(conn["minimum_road_width_m"], "connectivity.minimum_road_width_m")
    road_ids = _ids(conn["road_building_ids"], "connectivity.road_building_ids", available, allow_empty=False)
    power_ids = _ids(conn["powered_building_ids"], "connectivity.powered_building_ids", available, allow_empty=False)
    if substation in power_ids:
        raise InputError("substation_id cannot also be a powered_building_id")

    separation = mapping(criteria["separation"], "criteria.separation")
    fields = {"hazard_building_ids", "occupied_building_ids", "minimum_m", "evidence"}
    check_keys(separation, fields, fields, "criteria.separation")
    hazard = _ids(separation["hazard_building_ids"], "separation.hazard_building_ids", available)
    occupied = _ids(separation["occupied_building_ids"], "separation.occupied_building_ids", available)
    if set(hazard) & set(occupied):
        raise InputError("hazard and occupied building IDs must not overlap")
    separation_min = number(separation["minimum_m"], "separation.minimum_m", allow_zero=True)
    separation_evidence = text(separation["evidence"], "separation.evidence")
    retention = mapping(criteria["retention"], "criteria.retention")
    fields = {"roof_building_ids", "retention_building_ids", "required_fraction", "evidence"}
    check_keys(retention, fields, fields, "criteria.retention")
    roofs = _ids(retention["roof_building_ids"], "retention.roof_building_ids", available)
    basins = _ids(retention["retention_building_ids"], "retention.retention_building_ids", available, allow_empty=False)
    if set(roofs) & set(basins):
        raise InputError("roof and retention building IDs must not overlap")
    fraction = number(retention["required_fraction"], "retention.required_fraction", allow_zero=True)
    if fraction > 1:
        raise InputError("retention.required_fraction must not exceed 1")
    retention_evidence = text(retention["evidence"], "retention.evidence")
    cost = mapping(criteria["cost"], "criteria.cost")
    fields = {"mv_weight", "road_weight", "phase_caps", "evidence"}
    check_keys(cost, fields, fields, "criteria.cost")
    mv_weight = number(cost["mv_weight"], "cost.mv_weight", allow_zero=True)
    road_weight = number(cost["road_weight"], "cost.road_weight", allow_zero=True)
    caps = mapping(cost["phase_caps"], "cost.phase_caps")
    check_keys(caps, {"1", "2"}, {"1", "2"}, "cost.phase_caps")
    caps = {p: number(caps[str(p)], f"cost.phase_caps.{p}", allow_zero=True) for p in (1, 2)}
    cost_evidence = text(cost["evidence"], "cost.evidence")
    sightlines = []
    for index, raw in enumerate(sequence(criteria["sightlines"], "criteria.sightlines")):
        label = f"sightlines[{index}]"
        item = mapping(raw, label)
        fields = {"id", "target_building_id", "target_point", "target_height_m",
                  "viewer_point", "viewer_height_m", "barrier_building_ids", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        target = text(item["target_building_id"], f"{label}.target_building_id")
        if target not in buildings or any(x["id"] == ident for x in sightlines):
            raise InputError(f"{label} must identify a unique sightline and a listed target")
        point = _point(item["target_point"], f"{label}.target_point")
        if not buildings[target]["geometry"].covers(Point(point)):
            raise InputError(f"{label}.target_point must lie on the target footprint")
        height = number(item["target_height_m"], f"{label}.target_height_m", allow_zero=True)
        if height > buildings[target]["height"]:
            raise InputError(f"{label}.target_height_m exceeds the target height")
        barriers = _ids(item["barrier_building_ids"], f"{label}.barrier_building_ids", available)
        if target in barriers:
            raise InputError(f"{label} cannot use the target as its own barrier")
        sightlines.append({"id": ident, "target": target, "point": point, "height": height,
                           "viewer": _point(item["viewer_point"], f"{label}.viewer_point"),
                           "viewer_height": number(item["viewer_height_m"], f"{label}.viewer_height_m"),
                           "barriers": barriers, "evidence": text(item["evidence"], f"{label}.evidence")})

    def connected(lines: list[dict[str, Any]], start: Point, start_tol: float, bus: Any = None) -> set[str]:
        seeds = [line["id"] for line in lines if line["geometry"].distance(start) <= start_tol]
        reached = {seeds[0]} if seeds else set()
        by_id = {line["id"]: line for line in lines}
        bus_ids = set()
        if bus is not None:
            for line in lines:
                coords = line["geometry"].coords
                if min(Point(coords[0]).distance(bus), Point(coords[-1]).distance(bus)) <= endpoint_tol:
                    bus_ids.add(line["id"])
        pending = deque(reached)
        while pending:
            current_id = pending.popleft()
            current = by_id[current_id]
            for other in lines:
                if other["id"] in reached:
                    continue
                if (current["geometry"].distance(other["geometry"]) <= tol
                        or (current_id in bus_ids and other["id"] in bus_ids)):
                    reached.add(other["id"])
                    pending.append(other["id"])
        return reached

    def endpoint_distance(line: dict[str, Any], geom: Any) -> float:
        coords = line["geometry"].coords
        return min(Point(coords[0]).distance(geom), Point(coords[-1]).distance(geom))

    edges = sequence(mapping(layout["graph"], "layout.graph")["edges"], "layout.graph.edges")
    phases = []
    for phase in (1, 2):
        active = {ident: item for ident, item in buildings.items() if item["phase"] <= phase}
        active_networks = [n for n in networks if n["phase"] <= phase]
        roads = [n for n in active_networks if n["type"] == "road"]
        conforming_roads = [r for r in roads if r["width"] >= min_width]
        reached_roads = connected(conforming_roads, entry, entry_tol)
        road_disconnected = [r["id"] for r in roads if r["id"] not in reached_roads]
        road_access = []
        for ident in road_ids:
            if ident not in active:
                continue
            candidates = [
                r["geometry"].buffer(r["width"] / 2, cap_style="flat", join_style="mitre").distance(active[ident]["geometry"])
                for r in conforming_roads if r["id"] in reached_roads
            ]
            distance = min(candidates) if candidates else None
            road_access.append({"building_id": ident, "distance_m": distance,
                                "comparison": result(distance is not None and distance <= access_limit)})
        mv = [n for n in active_networks if n["type"] == "mv_power"]
        reached_mv = connected(mv, utility, utility_tol, active[substation]["geometry"] if substation in active else None)
        reached_lines = [n for n in mv if n["id"] in reached_mv]
        by_id = {n["id"]: n for n in reached_lines}
        disconnected_mv = [n["id"] for n in mv if n["id"] not in reached_mv]
        sub_connected = substation in active and any(
            endpoint_distance(n, active[substation]["geometry"]) <= endpoint_tol for n in reached_lines
        )

        def edge_comparison(u: str, v: str, kind: str) -> str:
            unresolved = False
            for raw in edges:
                edge = mapping(raw, "graph.edges")
                if edge["type"] != kind or {text(edge["u"], "edge.u"), text(edge["v"], "edge.v")} != {u, v}:
                    continue
                via = text(edge.get("via"), "edge.via")
                if via not in by_id:
                    continue
                ends = (u, v)
                if all(
                    endpoint_distance(by_id[via], utility) <= utility_tol if endpoint == utility_node
                    else endpoint in active and endpoint_distance(by_id[via], active[endpoint]["geometry"]) <= endpoint_tol
                    for endpoint in ends
                ):
                    return result(True)
                unresolved = True
            return "inconclusive" if unresolved or not complete else "fail"

        utility_graph = edge_comparison(utility_node, substation, "utility_feed")
        power_reports = []
        for ident in power_ids:
            if ident not in active:
                continue
            connected_hall = sub_connected and any(
                endpoint_distance(n, active[ident]["geometry"]) <= endpoint_tol for n in reached_lines
            )
            power_reports.append({
                "building_id": ident, "physical_comparison": result(connected_hall),
                "graph_comparison": edge_comparison(substation, ident, "power_feed"),
            })
        separation_reports = []
        for h in hazard:
            for o in occupied:
                if h in active and o in active:
                    distance = active[h]["geometry"].distance(active[o]["geometry"])
                    separation_reports.append({"hazard": h, "occupied": o, "distance_m": distance,
                                               "comparison": result(distance >= separation_min and active[h]["geometry"].disjoint(active[o]["geometry"]))})
        road_surfaces = [r["geometry"].buffer(r["width"] / 2, cap_style="flat", join_style="mitre") for r in roads]
        roof_surfaces = [active[ident]["geometry"] for ident in roofs if ident in active]
        basin_surfaces = [active[ident]["geometry"] for ident in basins if ident in active]
        impervious = unary_union(road_surfaces + roof_surfaces)
        basin = unary_union(basin_surfaces)
        required_area = impervious.area * fraction
        basin_overlap = not basin.is_empty and basin.intersection(impervious).area > 0
        retention_result = result(bool(basin_surfaces) and basin.area >= required_area and not basin_overlap)
        road_length = sum(r["geometry"].length for r in roads)
        mv_length = sum(n["geometry"].length for n in mv)
        weighted = road_weight * road_length + mv_weight * mv_length
        if not math.isfinite(weighted):
            raise InputError("weighted network quantity is not finite")
        samples = []
        for sightline in sightlines:
            if sightline["target"] not in active:
                continue
            blockers = [
                ident for ident in sightline["barriers"] if ident in active and _blocks_line(
                    sightline["point"], sightline["height"], sightline["viewer"], sightline["viewer_height"],
                    active[ident]["geometry"], active[ident]["height"],
                )
            ]
            samples.append({"id": sightline["id"], "target_building_id": sightline["target"],
                            "blocked": bool(blockers), "blocking_building_ids": blockers,
                            "evidence": sightline["evidence"]})
        phases.append({
            "phase": phase,
            "connectivity": {
                "evidence": conn_evidence, "connected_road_ids": sorted(reached_roads),
                "disconnected_or_narrow_road_ids": road_disconnected,
                "road_network_comparison": result(bool(roads) and not road_disconnected),
                "road_access": road_access, "connected_mv_ids": sorted(reached_mv),
                "disconnected_mv_ids": disconnected_mv,
                "mv_network_comparison": result(bool(mv) and not disconnected_mv),
                "substation_connection_comparison": result(sub_connected),
                "utility_graph_comparison": utility_graph, "powered_buildings": power_reports,
            },
            "separation": {"evidence": separation_evidence, "minimum_m": separation_min, "pairs": separation_reports},
            "retention": {"evidence": retention_evidence, "impervious_area_m2": impervious.area,
                          "retention_area_m2": basin.area, "required_area_m2": required_area,
                          "overlaps_impervious": basin_overlap, "comparison": retention_result},
            "cost": {"evidence": cost_evidence, "road_length_m": road_length, "mv_length_m": mv_length,
                     "weighted_quantity": weighted, "cap": caps[phase], "comparison": result(weighted <= caps[phase])},
            "visual_sightlines": samples,
            "full_visual_screening_comparison": "inconclusive",
        })
    return {
        "status": "partial", "inventory_complete": complete, "evidence": evidence,
        "inputs": dict(data), "phases": phases,
        "limitations": (
            "Reviews supplied geometry and criteria only, not IFC, source authenticity, inventory completeness or "
            "overall feasibility. Network connections use distance tolerances, not constructibility or electrical "
            "capacity. Graph edges pass only when their via line directly touches both endpoints; a connected via "
            "that requires other segments is inconclusive, not a full graph or routing audit. Road ends use flat buffers and mitred joins for "
            "access and impervious union. Entrance location, frontage, additional curb cuts and road width rules "
            "must be independently established. Retention uses geometric area only, not hydraulic capacity. "
            "Visual observations cover supplied points only, not the entire target. Other criteria remain unchecked."
        ),
    }
