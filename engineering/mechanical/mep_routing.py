"""Screen supplied orthogonal MEP centerlines and axis-aligned obstacle bounds."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _point(raw: object, size: int, label: str) -> tuple[float, ...]:
    values = sequence(raw, label)
    if len(values) != size:
        raise InputError(f"{label} must contain {size} coordinates in mm")
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InputError(f"{label} coordinates must be finite numbers")
        try:
            numeric = float(value)
        except OverflowError as exc:
            raise InputError(f"{label} coordinates are out of range") from exc
        if not math.isfinite(numeric) or abs(numeric) > 10_000_000:
            raise InputError(f"{label} coordinates must be finite and within 10,000,000 mm")
        result.append(numeric)
    return tuple(result)


def _gap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(a0 - b1, b0 - a1, 0)


def _segment_distance(first: dict[str, Any], second: dict[str, Any]) -> float:
    return math.hypot(*(
        _gap(min(first["start"][axis], first["end"][axis]), max(first["start"][axis], first["end"][axis]),
             min(second["start"][axis], second["end"][axis]), max(second["start"][axis], second["end"][axis]))
        for axis in range(3)
    ))


def _coverage(row: dict[str, Any], segments: list[dict[str, Any]], reach: float) -> float:
    axis = row["axis"]
    across = 1 - axis
    low, high = sorted((row["start"][axis], row["end"][axis]))
    intervals = []
    for segment in segments:
        a, b = segment["start"], segment["end"]
        distance = _gap(row["start"][across], row["start"][across],
                        min(a[across], b[across]), max(a[across], b[across]))
        if distance <= reach:
            extension = math.sqrt(max(0.0, reach * reach - distance * distance))
            left = max(low, min(a[axis], b[axis]) - extension)
            right = min(high, max(a[axis], b[axis]) + extension)
            if left < right:
                intervals.append((left, right))
    intervals.sort()
    covered = 0.0
    if intervals:
        start, end = intervals[0]
        for left, right in intervals[1:]:
            if left <= end:
                end = max(end, right)
            else:
                covered += end - start
                start, end = left, right
        covered += end - start
    return covered


def _parse_rows(raw: object) -> list[dict[str, Any]]:
    rows = []
    row_ids = set()
    for i, raw_row in enumerate(sequence(raw, "rows")):
        label = f"rows[{i}]"
        item = mapping(raw_row, label)
        check_keys(item, {"id", "start_mm", "end_mm", "evidence"},
                   {"id", "start_mm", "end_mm", "evidence"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in row_ids:
            raise InputError(f"{label}.id duplicates another row")
        row_ids.add(ident.casefold())
        start, end = _point(item["start_mm"], 2, label), _point(item["end_mm"], 2, label)
        axes = [axis for axis in range(2) if start[axis] != end[axis]]
        if len(axes) != 1:
            raise InputError(f"{label} must be a nonzero axis-aligned row")
        rows.append({"id": ident, "start": start, "end": end, "axis": axes[0],
                     "length": abs(end[axes[0]] - start[axes[0]]),
                     "evidence": text(item["evidence"], f"{label}.evidence")})
    if not 1 <= len(rows) <= 1000:
        raise InputError("rows must contain 1 to 1000 entries")
    return rows


def _bands(segment: dict[str, Any], floor: float, clear_height: float) -> dict[str, float]:
    length = segment["length"]
    z0, z1 = segment["start"][2], segment["end"][2]
    if z0 == z1:
        name = "below_floor" if z0 < floor else "clear_band" if z0 < floor + clear_height else "above_clear_band"
        return {key: length if key == name else 0.0
                for key in ("below_floor", "clear_band", "above_clear_band")}
    lo, hi = sorted((z0, z1))
    lower = max(0.0, min(hi, floor) - lo)
    middle = max(0.0, min(hi, floor + clear_height) - max(lo, floor))
    upper = max(0.0, hi - max(lo, floor + clear_height))
    return {"below_floor": lower, "clear_band": middle, "above_clear_band": upper}


def _review_coordination(raw: object, services: list[dict[str, Any]], reports: list[dict[str, Any]],
                         floor: float, clear_height: float) -> dict[str, Any]:
    data = mapping(raw, "coordination")
    check_keys(data, set(), {"headroom_services", "crah", "separation", "pdus", "sprinklers"}, "coordination")
    by_id = {service["id"]: service for service in services}
    connected = {report["id"]: set(report["connected_segments"]) for report in reports}

    def service_id(value: object, label: str) -> str:
        ident = text(value, label)
        if ident not in by_id:
            raise InputError(f"{label} must identify a supplied service")
        return ident

    def service_list(value: object, label: str) -> list[str]:
        identifiers = [service_id(item, label) for item in sequence(value, label)]
        if not identifiers or len(set(identifiers)) != len(identifiers):
            raise InputError(f"{label} must contain distinct service IDs")
        return identifiers

    def items(value: object, label: str) -> list[object]:
        result = list(sequence(value, label))
        if not 1 <= len(result) <= 1000:
            raise InputError(f"{label} must contain 1 to 1000 entries")
        return result

    def item_id(item: Any, label: str, seen: set[str]) -> str:
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in seen:
            raise InputError(f"{label}.id duplicates another entry")
        seen.add(ident.casefold())
        return ident

    result: dict[str, Any] = {}
    if "headroom_services" in data:
        checks = []
        for ident in service_list(data["headroom_services"], "coordination.headroom_services"):
            for segment in by_id[ident]["segments"]:
                if segment["min"][2] < floor + clear_height and segment["max"][2] > floor:
                    checks.append({"service": ident, "segment": segment["id"],
                                   "bounds_min_z_mm": segment["min"][2], "bounds_max_z_mm": segment["max"][2]})
        result["headroom_band_candidates"] = checks

    if "crah" in data:
        block = mapping(data["crah"], "coordination.crah")
        keys = {"service", "max_plan_distance_mm", "units"}
        check_keys(block, keys, keys, "coordination.crah")
        ident = service_id(block["service"], "coordination.crah.service")
        reach = number(block["max_plan_distance_mm"], "coordination.crah.max_plan_distance_mm", allow_zero=True)
        if reach > 10_000_000:
            raise InputError("coordination.crah.max_plan_distance_mm is out of range")
        segments = [s for s in by_id[ident]["segments"] if s["id"] in connected[ident]]
        units, seen = [], set()
        for raw_unit in items(block["units"], "coordination.crah.units"):
            unit = mapping(raw_unit, "coordination.crah unit")
            fields = {"id", "point_mm", "evidence"}
            check_keys(unit, fields, fields, "coordination.crah unit")
            name = item_id(unit, "coordination.crah unit", seen)
            point = _point(unit["point_mm"], 2, f"{name}.point_mm")
            nearest = min((math.hypot(*(_gap(point[k], point[k], min(s["start"][k], s["end"][k]),
                                             max(s["start"][k], s["end"][k])) for k in range(2))),
                           s["id"]) for s in segments) if segments else None
            units.append({"id": name, "point_mm": point, "evidence": text(unit["evidence"], f"{name}.evidence"),
                          "nearest_connected_segment": nearest[1] if nearest else None,
                          "distance_mm": nearest[0] if nearest else None,
                          "within_supplied_distance": nearest[0] <= reach if nearest else False})
        result["crah"] = {"service": ident, "max_plan_distance_mm": reach, "units": units}

    if "separation" in data:
        block = mapping(data["separation"], "coordination.separation")
        keys = {"first_service", "second_service", "minimum_mm", "evidence"}
        check_keys(block, keys, keys, "coordination.separation")
        first = service_id(block["first_service"], "coordination.separation.first_service")
        second = service_id(block["second_service"], "coordination.separation.second_service")
        if first == second:
            raise InputError("coordination.separation requires distinct services")
        minimum = number(block["minimum_mm"], "coordination.separation.minimum_mm", allow_zero=True)
        if minimum > 10_000_000:
            raise InputError("coordination.separation.minimum_mm is out of range")
        worst = None
        violations = 0
        for a in by_id[first]["segments"]:
            for b in by_id[second]["segments"]:
                gaps = [_gap(a["min"][k], a["max"][k], b["min"][k], b["max"][k]) for k in range(3)]
                separation = max(gaps)
                violations += separation < minimum
                if worst is None or separation < worst["separation_mm"]:
                    worst = {"first_segment": a["id"], "second_segment": b["id"],
                             "axis_gaps_mm": gaps, "separation_mm": separation}
        result["separation"] = {"first_service": first, "second_service": second,
                                "minimum_mm": minimum, "evidence": text(block["evidence"], "separation.evidence"),
                                "violating_pair_count": violations, "worst_pair": worst}

    if "pdus" in data:
        block = mapping(data["pdus"], "coordination.pdus")
        keys = {"service", "dedicated_height_mm", "units"}
        check_keys(block, keys, keys, "coordination.pdus")
        ident = service_id(block["service"], "coordination.pdus.service")
        height = number(block["dedicated_height_mm"], "coordination.pdus.dedicated_height_mm")
        if height > 10_000_000:
            raise InputError("coordination.pdus.dedicated_height_mm is out of range")
        units, seen = [], set()
        for raw_unit in items(block["units"], "coordination.pdus.units"):
            unit = mapping(raw_unit, "coordination.pdus unit")
            fields = {"id", "min_mm", "max_mm", "evidence"}
            check_keys(unit, fields, fields, "coordination.pdus unit")
            name = item_id(unit, "coordination.pdus unit", seen)
            lo, hi = _point(unit["min_mm"], 3, name), _point(unit["max_mm"], 3, name)
            if any(lo[k] >= hi[k] for k in range(3)):
                raise InputError(f"{name} bounds must have positive extent")
            zone_min = (lo[0], lo[1], hi[2])
            zone_max = (hi[0], hi[1], hi[2] + height)
            matches = [s["id"] for s in by_id[ident]["segments"]
                       if all(min(s["max"][k], zone_max[k]) > max(s["min"][k], zone_min[k]) for k in range(3))]
            units.append({"id": name, "evidence": text(unit["evidence"], f"{name}.evidence"),
                          "zone_min_mm": zone_min, "zone_max_mm": zone_max,
                          "overlapping_segments": matches})
        result["pdus"] = {"service": ident, "dedicated_height_mm": height, "units": units}

    if "sprinklers" in data:
        block = mapping(data["sprinklers"], "coordination.sprinklers")
        keys = {"services", "clearance_mm", "heads"}
        check_keys(block, keys, keys, "coordination.sprinklers")
        identifiers = service_list(block["services"], "coordination.sprinklers.services")
        clearance = number(block["clearance_mm"], "coordination.sprinklers.clearance_mm", allow_zero=True)
        if clearance > 10_000_000:
            raise InputError("coordination.sprinklers.clearance_mm is out of range")
        heads, seen = [], set()
        for raw_head in items(block["heads"], "coordination.sprinklers.heads"):
            head = mapping(raw_head, "coordination.sprinkler head")
            fields = {"id", "point_mm", "evidence"}
            check_keys(head, fields, fields, "coordination.sprinkler head")
            name = item_id(head, "coordination.sprinkler head", seen)
            point = _point(head["point_mm"], 3, name)
            checks = []
            for ident in identifiers:
                options = [(point[2] - segment["max"][2], segment["id"])
                           for segment in by_id[ident]["segments"]
                           if segment["min"][2] < point[2] and
                           all(segment["min"][k] <= point[k] <= segment["max"][k] for k in range(2))]
                worst = min(options) if options else None
                checks.append({"service": ident, "segment": worst[1] if worst else None,
                               "vertical_clearance_mm": worst[0] if worst else None,
                               "below_supplied_clearance": worst[0] < clearance if worst else None})
            heads.append({"id": name, "point_mm": point, "evidence": text(head["evidence"], f"{name}.evidence"),
                          "services": checks})
        result["sprinklers"] = {"clearance_mm": clearance, "heads": heads}
    return result


def review_mep_routes(data: object) -> dict[str, Any]:
    """Review explicitly supplied routes; all geometry and criteria require verification."""
    data = mapping(data, "input")
    keys = {"evidence", "connection_tolerance_mm", "overlap_tolerance_mm", "row_reach_mm",
            "minimum_row_fraction", "finished_floor_mm", "clear_height_mm", "services", "rows", "obstacles"}
    check_keys(data, keys, keys | {"coordination"}, "input")
    connection_tolerance = number(data["connection_tolerance_mm"], "connection_tolerance_mm", allow_zero=True)
    overlap_tolerance = number(data["overlap_tolerance_mm"], "overlap_tolerance_mm", allow_zero=True)
    reach = number(data["row_reach_mm"], "row_reach_mm", allow_zero=True)
    minimum = number(data["minimum_row_fraction"], "minimum_row_fraction", allow_zero=True)
    if minimum > 1:
        raise InputError("minimum_row_fraction must be at most 1")
    floor = _point([data["finished_floor_mm"]], 1, "finished_floor_mm")[0]
    clear_height = number(data["clear_height_mm"], "clear_height_mm")
    if any(value > 10_000_000 for value in (connection_tolerance, overlap_tolerance, reach, clear_height)):
        raise InputError("distances must be at most 10,000,000 mm")
    rows = _parse_rows(data["rows"])
    obstacles = []
    obstacle_ids = set()
    for i, raw in enumerate(sequence(data["obstacles"], "obstacles")):
        label = f"obstacles[{i}]"
        item = mapping(raw, label)
        keys = {"id", "min_mm", "max_mm", "evidence"}
        check_keys(item, keys, keys, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in obstacle_ids:
            raise InputError(f"{label}.id duplicates another obstacle")
        obstacle_ids.add(ident.casefold())
        lo, hi = _point(item["min_mm"], 3, label), _point(item["max_mm"], 3, label)
        if any(lo[axis] >= hi[axis] for axis in range(3)):
            raise InputError(f"{label} bounds must have positive extent on all axes")
        obstacles.append({"id": ident, "min": lo, "max": hi,
                          "evidence": text(item["evidence"], f"{label}.evidence")})
    if len(obstacles) > 1000:
        raise InputError("obstacles must contain at most 1000 entries")
    raw_services = sequence(data["services"], "services")
    if not 1 <= len(raw_services) <= 20:
        raise InputError("services must contain 1 to 20 entries")
    services = []
    all_segments = []
    service_ids = set()
    for i, raw in enumerate(raw_services):
        label = f"services[{i}]"
        item = mapping(raw, label)
        check_keys(item, {"id", "entry_mm", "segments", "evidence"},
                   {"id", "entry_mm", "segments", "evidence", "drawing_entry"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in service_ids:
            raise InputError(f"{label}.id duplicates another service")
        service_ids.add(ident.casefold())
        entry = _point(item["entry_mm"], 3, f"{label}.entry_mm")
        drawing_entry = None
        if "drawing_entry" in item:
            observation = mapping(item["drawing_entry"], f"{label}.drawing_entry")
            fields = {"point_mm", "tolerance_mm", "evidence"}
            check_keys(observation, fields, fields, f"{label}.drawing_entry")
            coords = sequence(observation["point_mm"], f"{label}.drawing_entry.point_mm")
            if len(coords) not in (2, 3):
                raise InputError(f"{label}.drawing_entry.point_mm must contain 2 or 3 coordinates in mm")
            point = _point(coords, len(coords), f"{label}.drawing_entry.point_mm")
            tolerance = number(observation["tolerance_mm"], f"{label}.drawing_entry.tolerance_mm", allow_zero=True)
            if tolerance > 10_000_000:
                raise InputError(f"{label}.drawing_entry.tolerance_mm is out of range")
            drawing_entry = {
                "point_mm": point, "tolerance_mm": tolerance,
                "evidence": text(observation["evidence"], f"{label}.drawing_entry.evidence"),
            }
        segments = []
        segment_ids = set()
        for j, raw_segment in enumerate(sequence(item["segments"], f"{label}.segments")):
            seg_label = f"{label}.segments[{j}]"
            segment = mapping(raw_segment, seg_label)
            fields = {"id", "start_mm", "end_mm", "half_extents_mm"}
            check_keys(segment, fields, fields, seg_label)
            seg_id = text(segment["id"], f"{seg_label}.id")
            if seg_id.casefold() in segment_ids:
                raise InputError(f"{seg_label}.id duplicates another segment in the service")
            segment_ids.add(seg_id.casefold())
            start = _point(segment["start_mm"], 3, seg_label)
            end = _point(segment["end_mm"], 3, seg_label)
            extents = _point(segment["half_extents_mm"], 3, seg_label)
            axes = [axis for axis in range(3) if start[axis] != end[axis]]
            if len(axes) != 1:
                raise InputError(f"{seg_label} must be a nonzero axis-aligned segment")
            axis = axes[0]
            if extents[axis] != 0 or any(extents[k] <= 0 for k in range(3) if k != axis):
                raise InputError(f"{seg_label} half extents must be zero along the segment and positive across it")
            box_min = tuple(min(start[k], end[k]) - extents[k] for k in range(3))
            box_max = tuple(max(start[k], end[k]) + extents[k] for k in range(3))
            parsed = {"id": seg_id, "service": ident, "start": start, "end": end, "axis": axis,
                      "length": abs(end[axis] - start[axis]), "half_extents": extents,
                      "min": box_min, "max": box_max}
            segments.append(parsed)
            all_segments.append(parsed)
        if not segments:
            raise InputError(f"{label}.segments must not be empty")
        services.append({"id": ident, "entry": entry, "segments": segments, "drawing_entry": drawing_entry,
                         "evidence": text(item["evidence"], f"{label}.evidence")})
    if len(all_segments) > 1000:
        raise InputError("services must contain at most 1000 segments in total")

    reports = []
    for service in services:
        segments = service["segments"]
        drawing_report = None
        if service["drawing_entry"] is not None:
            observation = service["drawing_entry"]
            point = observation["point_mm"]
            dimensions = len(point)
            route_distance, nearest_segment = min(
                (math.hypot(*(
                    _gap(point[axis], point[axis], min(segment["start"][axis], segment["end"][axis]),
                         max(segment["start"][axis], segment["end"][axis]))
                    for axis in range(dimensions)
                )), segment["id"])
                for segment in segments
            )
            endpoint_distance, endpoint_segment, endpoint_side = min(
                (math.dist(point, segment[side][:dimensions]), segment["id"], side)
                for segment in segments for side in ("start", "end")
            )
            entry_distance = math.dist(point, service["entry"][:dimensions])
            tolerance = observation["tolerance_mm"]
            drawing_report = {
                **observation, "dimensions_checked": dimensions,
                "entry_distance_mm": entry_distance,
                "entry_within_tolerance": entry_distance <= tolerance,
                "nearest_segment": nearest_segment, "route_distance_mm": route_distance,
                "route_within_tolerance": route_distance <= tolerance,
                "nearest_endpoint": {"segment": endpoint_segment, "side": endpoint_side,
                                     "distance_mm": endpoint_distance},
            }
        point_segment = {"start": service["entry"], "end": service["entry"]}
        connected = {i for i, seg in enumerate(segments)
                     if _segment_distance(point_segment, seg) <= connection_tolerance}
        pending = list(connected)
        while pending:
            current = pending.pop()
            for i, segment in enumerate(segments):
                if i not in connected and _segment_distance(segments[current], segment) <= connection_tolerance:
                    connected.add(i)
                    pending.append(i)
        connected_segments = [segment for i, segment in enumerate(segments) if i in connected]
        row_reports = []
        for row in rows:
            covered_all = _coverage(row, segments, reach)
            covered_connected = _coverage(row, connected_segments, reach)
            fraction = covered_connected / row["length"]
            row_reports.append({"id": row["id"], "evidence": row["evidence"],
                                "start_mm": row["start"], "end_mm": row["end"], "length_mm": row["length"],
                                "covered_by_any_mm": covered_all, "covered_by_entry_network_mm": covered_connected,
                                "connected_coverage_fraction": fraction,
                                "meets_supplied_fraction": fraction >= minimum})
        bands = {"below_floor": 0.0, "clear_band": 0.0, "above_clear_band": 0.0}
        for segment in segments:
            for key, value in _bands(segment, floor, clear_height).items():
                bands[key] += value
        reports.append({"id": service["id"], "evidence": service["evidence"],
                        "entry_mm": service["entry"],
                        "drawing_entry": drawing_report,
                        "entry_attached": bool(connected), "segment_count": len(segments),
                        "segments": [{"id": segment["id"], "start_mm": segment["start"],
                                      "end_mm": segment["end"], "half_extents_mm": segment["half_extents"],
                                      "bounds_min_mm": segment["min"], "bounds_max_mm": segment["max"],
                                      "length_mm": segment["length"]} for segment in segments],
                        "connected_segments": [segments[i]["id"] for i in sorted(connected)],
                        "disconnected_segments": [segment["id"] for i, segment in enumerate(segments) if i not in connected],
                        "total_centerline_length_mm": sum(segment["length"] for segment in segments),
                        "centerline_band_lengths_mm": bands, "rows": row_reports})
    candidates = []
    obstacle_count = 0
    for segment in all_segments:
        for obstacle in obstacles:
            overlap = [min(segment["max"][axis], obstacle["max"][axis]) -
                       max(segment["min"][axis], obstacle["min"][axis]) for axis in range(3)]
            if all(value > overlap_tolerance for value in overlap):
                obstacle_count += 1
                if len(candidates) < 10000:
                    candidates.append({"service": segment["service"], "segment": segment["id"],
                                       "obstacle": obstacle["id"], "obstacle_evidence": obstacle["evidence"],
                                       "bounds_overlap_mm": overlap})
    service_candidates = []
    service_count = 0
    for i, first in enumerate(all_segments):
        for second in all_segments[i + 1:]:
            if first["service"] == second["service"]:
                continue
            overlap = [min(first["max"][axis], second["max"][axis]) -
                       max(first["min"][axis], second["min"][axis]) for axis in range(3)]
            if all(value > overlap_tolerance for value in overlap):
                service_count += 1
                if len(service_candidates) < 10000:
                    service_candidates.append({"first": [first["service"], first["id"]],
                                               "second": [second["service"], second["id"]],
                                               "bounds_overlap_mm": overlap})
    coordination = (_review_coordination(data["coordination"], services, reports, floor, clear_height)
                    if "coordination" in data else None)
    return {"status": "partial", "evidence": text(data["evidence"], "evidence"),
            "connection_tolerance_mm": connection_tolerance, "overlap_tolerance_mm": overlap_tolerance,
            "row_reach_mm": reach, "minimum_row_fraction": minimum,
            "finished_floor_mm": floor, "clear_height_mm": clear_height,
            "services": reports, "obstacle_candidates": candidates, "obstacle_candidate_count": obstacle_count,
            "service_candidates": service_candidates, "service_candidate_count": service_count,
            "candidates_truncated": obstacle_count > len(candidates) or service_count > len(service_candidates),
            "coordination": coordination,
            "limitations":             "All inputs, drawing observations, source selection, dimensions and inventories are caller-supplied "
            "and unverified. A two-dimensional entry check ignores elevation. "
            "Centerline proximity within the connection tolerance is not proof of a physical joint. "
            "Row coverage uses 2D Euclidean plan distance to centerlines and ignores elevation and barriers. "
            "AABB overlaps are candidates, not solid clash tests; same-service overlaps are excluded. "
            "Include insulation in supplied extents. Elevation bands use centerlines, not full profiles. "
            "Optional coordination checks use supplied points and bounding boxes only; they do not prove "
            "CRAH service, sprinkler obstruction compliance, headroom, physical clearances, IFC or completeness."}
