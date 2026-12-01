"""Screen supplied conveyance segments and tree-zone interactions in site feet."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, Point

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _point(raw: object, label: str) -> tuple[float, float]:
    values = sequence(raw, label)
    if len(values) != 2:
        raise InputError(f"{label} must contain two coordinates")
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InputError(f"{label} coordinates must be finite numbers")
        try:
            coordinate = float(value)
        except OverflowError as exc:
            raise InputError(f"{label} coordinates must be finite numbers") from exc
        if not math.isfinite(coordinate) or abs(coordinate) > 1e7:
            raise InputError(f"{label} coordinates must be finite and within 10,000,000 ft")
        result.append(coordinate)
    return result[0], result[1]


def check_conveyance_route(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"evidence", "segments", "trees", "excavations"}
    check_keys(data, keys, keys | {"utility_checks"}, "input")
    evidence = text(data["evidence"], "evidence")
    trees = []
    ids: set[str] = set()
    for index, raw in enumerate(sequence(data["trees"], "trees")):
        label = f"trees[{index}]"
        tree = mapping(raw, label)
        fields = {"id", "point_ft", "dbh_in", "status", "evidence"}
        check_keys(tree, fields, fields, label)
        ident = text(tree["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"{label}.id duplicates another tree")
        ids.add(ident)
        status = text(tree["status"], f"{label}.status")
        if status not in {"retained", "removed"}:
            raise InputError(f"{label}.status must be retained or removed")
        trees.append({"id": ident, "point": Point(_point(tree["point_ft"], f"{label}.point_ft")),
                      "radius_ft": number(tree["dbh_in"], f"{label}.dbh_in"),
                      "status": status, "evidence": text(tree["evidence"], f"{label}.evidence")})

    segments = []
    route_lines: dict[str, LineString] = {}
    route_methods: dict[str, str] = {}
    previous = None
    ids = set()
    for index, raw in enumerate(sequence(data["segments"], "segments")):
        label = f"segments[{index}]"
        item = mapping(raw, label)
        fields = {"id", "method", "points_ft", "excavation_width_ft", "cover_in", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"{label}.id duplicates another segment")
        ids.add(ident)
        method = text(item["method"], f"{label}.method")
        if method not in {"CE", "UE", "DB", "HDD", "JB", "JS", "OH"}:
            raise InputError(f"{label}.method is not a supported site method")
        points = [_point(p, f"{label}.points_ft") for p in sequence(item["points_ft"], f"{label}.points_ft")]
        if not 2 <= len(points) <= 10000 or any(a == b for a, b in zip(points, points[1:])):
            raise InputError(f"{label}.points_ft needs 2 to 10000 points with no consecutive duplicates")
        width = number(item["excavation_width_ft"], f"{label}.excavation_width_ft", allow_zero=True)
        if method in {"CE", "UE", "DB"} and width == 0:
            raise InputError(f"{label}.excavation_width_ft must be positive for a trench")
        cover = None if item["cover_in"] is None else number(item["cover_in"], f"{label}.cover_in", allow_zero=True)
        if method != "OH" and cover is None:
            raise InputError(f"{label}.cover_in is required for underground segments")
        line = LineString(points)
        route_lines[ident] = line
        route_methods[ident] = method
        interactions = []
        for tree in trees:
            if tree["status"] != "retained" or method == "OH":
                continue
            distance = line.distance(tree["point"])
            if distance >= tree["radius_ft"] + width / 2:
                continue
            if method in {"HDD", "JB"}:
                comparison = "pass" if cover is not None and cover >= 48 else "fail"
            elif method == "JS":
                comparison = "inconclusive"
            else:
                comparison = "fail"
            interactions.append({"tree_id": tree["id"], "centerline_distance_ft": distance,
                                 "protection_radius_ft": tree["radius_ft"], "comparison": comparison,
                                 "tree_evidence": tree["evidence"]})
        segments.append({"id": ident, "method": method, "length_ft": line.length,
                         "continuous_from_previous": previous is None or previous == points[0],
                         "tree_interactions": interactions, "evidence": text(item["evidence"], f"{label}.evidence")})
        previous = points[-1]
    if not segments:
        raise InputError("segments must not be empty")

    utilities = []
    ids = set()
    for index, raw in enumerate(sequence(data.get("utility_checks", []), "utility_checks")):
        label = f"utility_checks[{index}]"
        item = mapping(raw, label)
        fields = {"id", "segment_id", "relation", "points_ft", "route_width_in", "route_height_in",
                  "route_top_depth_in", "utility_diameter_in", "utility_top_depth_in", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"{label}.id duplicates another utility check")
        ids.add(ident)
        segment_id = text(item["segment_id"], f"{label}.segment_id")
        if segment_id not in route_lines:
            raise InputError(f"{label}.segment_id must reference a supplied segment")
        if route_methods[segment_id] == "OH":
            raise InputError(f"{label}.segment_id must reference an underground segment")
        relation = text(item["relation"], f"{label}.relation")
        if relation not in {"parallel", "crossing"}:
            raise InputError(f"{label}.relation must be parallel or crossing")
        points = [_point(p, f"{label}.points_ft") for p in sequence(item["points_ft"], f"{label}.points_ft")]
        if not 2 <= len(points) <= 10000 or any(a == b for a, b in zip(points, points[1:])):
            raise InputError(f"{label}.points_ft needs 2 to 10000 points with no consecutive duplicates")
        line = LineString(points)
        route = route_lines[segment_id]
        width = number(item["route_width_in"], f"{label}.route_width_in")
        height = number(item["route_height_in"], f"{label}.route_height_in")
        route_top = number(item["route_top_depth_in"], f"{label}.route_top_depth_in", allow_zero=True)
        diameter = number(item["utility_diameter_in"], f"{label}.utility_diameter_in")
        utility_top = number(item["utility_top_depth_in"], f"{label}.utility_top_depth_in", allow_zero=True)
        if relation == "parallel":
            clearance_ft = max(0.0, route.distance(line) - (width + diameter) / 24)
            measured = {"horizontal_edge_clearance_ft": clearance_ft,
                        "comparison": "pass" if clearance_ft >= 5 else "fail"}
        else:
            intersection = route.intersection(line)
            if intersection.geom_type != "Point" or intersection.is_empty:
                raise InputError(f"{label} crossing must intersect at exactly one point")
            clearance_in = max(0.0, route_top - (utility_top + diameter), utility_top - (route_top + height))
            measured = {"vertical_edge_clearance_in": clearance_in,
                        "comparison": "pass" if clearance_in >= 12 else "fail"}
        utilities.append({"id": ident, "segment_id": segment_id, "relation": relation,
                          "evidence": text(item["evidence"], f"{label}.evidence"), **measured})

    excavations = []
    ids = set()
    for index, raw in enumerate(sequence(data["excavations"], "excavations")):
        label = f"excavations[{index}]"
        item = mapping(raw, label)
        fields = {"id", "point_ft", "radius_ft", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"{label}.id duplicates another excavation")
        ids.add(ident)
        point = Point(_point(item["point_ft"], f"{label}.point_ft"))
        radius = number(item["radius_ft"], f"{label}.radius_ft", allow_zero=True)
        interactions = [{"tree_id": tree["id"], "comparison": "fail",
                         "center_distance_ft": point.distance(tree["point"]),
                         "tree_evidence": tree["evidence"]}
                        for tree in trees if tree["status"] == "retained"
                        and point.distance(tree["point"]) < tree["radius_ft"] + radius]
        excavations.append({"id": ident, "tree_interactions": interactions,
                            "evidence": text(item["evidence"], f"{label}.evidence")})
    return {"status": "partial", "evidence": evidence, "segments": segments, "excavations": excavations,
            "utility_checks": utilities,
            "length_ft": sum(segment["length_ft"] for segment in segments),
            "limitations": "Screens only supplied geometry and tree inventory under the selected installation rules. "
            "Bore cover is the caller-supplied minimum through the zone; entry and exit pits must be supplied as "
            "excavations. JS in a tree zone is inconclusive. Utility classifications, constant dimensions and "
            "crossing depths are supplied by the caller; inventory completeness, other utilities, road crossings, "
            "other clearances, endpoint connections, construction limits, cover profiles and design approval are not checked."}
