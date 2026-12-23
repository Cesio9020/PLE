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
    keys = {"evidence", "segments", "trees", "excavations", "route_criteria"}
    check_keys(data, keys, keys | {"utility_checks"}, "input")
    evidence = text(data["evidence"], "evidence")
    criteria = mapping(data["route_criteria"], "route_criteria")
    missing_inputs: list[str] = []
    criteria_fields = {"evidence", "tree_radius_ft_per_dbh_in", "excavation_tree_zone", "methods"}
    check_keys(criteria, criteria_fields, criteria_fields, "route_criteria")
    criteria_evidence = text(criteria["evidence"], "route_criteria.evidence")
    radius_factor = number(criteria["tree_radius_ft_per_dbh_in"], "route_criteria.tree_radius_ft_per_dbh_in")
    excavation_rule = text(criteria["excavation_tree_zone"], "route_criteria.excavation_tree_zone")
    if excavation_rule not in {"prohibited", "inconclusive"}:
        raise InputError("route_criteria.excavation_tree_zone must be prohibited or inconclusive")
    raw_methods = mapping(criteria["methods"], "route_criteria.methods")
    if not raw_methods or len(raw_methods) > 100:
        raise InputError("route_criteria.methods must contain 1 to 100 methods")
    methods: dict[str, dict[str, Any]] = {}
    for raw_name, raw_rule in raw_methods.items():
        name = text(raw_name, "route method")
        if name in methods:
            raise InputError("route method names must be distinct")
        label = f"route_criteria.methods.{name}"
        rule = mapping(raw_rule, label)
        fields = {"location", "excavation_width_required", "tree_zone", "evidence"}
        check_keys(rule, fields, fields | {"minimum_cover_in"}, label)
        location = text(rule["location"], f"{label}.location")
        if location not in {"overhead", "underground"}:
            raise InputError(f"{label}.location must be overhead or underground")
        width_required = rule["excavation_width_required"]
        if not isinstance(width_required, bool):
            raise InputError(f"{label}.excavation_width_required must be a boolean")
        tree_rule = text(rule["tree_zone"], f"{label}.tree_zone")
        if tree_rule not in {"prohibited", "minimum_cover", "inconclusive", "not_evaluated"}:
            raise InputError(f"{label}.tree_zone is not supported")
        if location == "overhead" and tree_rule != "not_evaluated":
            raise InputError(f"{label}: overhead tree interactions must be not_evaluated")
        if tree_rule == "minimum_cover":
            minimum_cover = (number(rule["minimum_cover_in"], f"{label}.minimum_cover_in")
                             if rule.get("minimum_cover_in") is not None else None)
            if minimum_cover is None:
                missing_inputs.append(f"{label}.minimum_cover_in")
        else:
            check_keys(rule, fields, fields, label)
            minimum_cover = None
        methods[name] = {"location": location, "excavation_width_required": width_required,
                         "tree_zone": tree_rule, "minimum_cover_in": minimum_cover,
                         "evidence": text(rule["evidence"], f"{label}.evidence")}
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
        radius = number(number(tree["dbh_in"], f"{label}.dbh_in") * radius_factor, f"{label} protection radius")
        trees.append({"id": ident, "point": Point(_point(tree["point_ft"], f"{label}.point_ft")),
                      "radius_ft": radius,
                      "status": status, "evidence": text(tree["evidence"], f"{label}.evidence")})

    segments = []
    route_lines: dict[str, LineString] = {}
    route_locations: dict[str, str] = {}
    previous = None
    ids = set()
    for index, raw in enumerate(sequence(data["segments"], "segments")):
        label = f"segments[{index}]"
        item = mapping(raw, label)
        fields = {"id", "method", "points_ft", "excavation_width_ft", "cover_in", "evidence"}
        check_keys(item, fields - {"cover_in"}, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"{label}.id duplicates another segment")
        ids.add(ident)
        method = text(item["method"], f"{label}.method")
        if method not in methods:
            raise InputError(f"{label}.method is not declared in route_criteria.methods")
        rule = methods[method]
        points = [_point(p, f"{label}.points_ft") for p in sequence(item["points_ft"], f"{label}.points_ft")]
        if not 2 <= len(points) <= 10000 or any(a == b for a, b in zip(points, points[1:])):
            raise InputError(f"{label}.points_ft needs 2 to 10000 points with no consecutive duplicates")
        width = number(item["excavation_width_ft"], f"{label}.excavation_width_ft", allow_zero=True)
        if rule["excavation_width_required"] and width == 0:
            raise InputError(f"{label}.excavation_width_ft must be positive for this method")
        cover = (number(item["cover_in"], f"{label}.cover_in", allow_zero=True)
                 if item.get("cover_in") is not None else None)
        if rule["location"] == "underground" and cover is None:
            missing_inputs.append(f"{label}.cover_in")
        line = LineString(points)
        route_lines[ident] = line
        route_locations[ident] = rule["location"]
        interactions = []
        for tree in trees:
            if tree["status"] != "retained" or rule["location"] == "overhead":
                continue
            distance = line.distance(tree["point"])
            if distance >= tree["radius_ft"] + width / 2:
                continue
            if rule["tree_zone"] == "prohibited":
                comparison = "fail"
            elif rule["tree_zone"] == "minimum_cover":
                comparison = ("inconclusive_missing_inputs" if cover is None or rule["minimum_cover_in"] is None
                              else "pass" if cover >= rule["minimum_cover_in"] else "fail")
            else:
                comparison = "inconclusive"
            interactions.append({"tree_id": tree["id"], "centerline_distance_ft": distance,
                                 "protection_radius_ft": tree["radius_ft"], "comparison": comparison,
                                 "tree_evidence": tree["evidence"], "criteria_evidence": rule["evidence"]})
        segments.append({"id": ident, "method": method, "length_ft": line.length,
                         "tree_zone_screen": ("not_evaluated" if rule["location"] == "overhead"
                                              or rule["tree_zone"] == "not_evaluated" else "partial"),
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
                  "route_top_depth_in", "utility_diameter_in", "utility_top_depth_in", "evidence",
                  "criteria_evidence"}
        required = {"id", "segment_id", "relation", "points_ft", "evidence"}
        check_keys(item, required, fields | {"minimum_clearance_ft", "minimum_clearance_in"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"{label}.id duplicates another utility check")
        ids.add(ident)
        segment_id = text(item["segment_id"], f"{label}.segment_id")
        if segment_id not in route_lines:
            raise InputError(f"{label}.segment_id must reference a supplied segment")
        if route_locations[segment_id] == "overhead":
            raise InputError(f"{label}.segment_id must reference an underground segment")
        relation = text(item["relation"], f"{label}.relation")
        if relation not in {"parallel", "crossing"}:
            raise InputError(f"{label}.relation must be parallel or crossing")
        clearance_field = "minimum_clearance_ft" if relation == "parallel" else "minimum_clearance_in"
        check_keys(item, required, fields | {clearance_field}, label)
        minimum_clearance = (number(item[clearance_field], f"{label}.{clearance_field}")
                             if item.get(clearance_field) is not None else None)
        clearance_evidence = (text(item["criteria_evidence"], f"{label}.criteria_evidence")
                              if item.get("criteria_evidence") is not None else None)
        points = [_point(p, f"{label}.points_ft") for p in sequence(item["points_ft"], f"{label}.points_ft")]
        if not 2 <= len(points) <= 10000 or any(a == b for a, b in zip(points, points[1:])):
            raise InputError(f"{label}.points_ft needs 2 to 10000 points with no consecutive duplicates")
        line = LineString(points)
        route = route_lines[segment_id]
        dimensions = {
            key: (number(item[key], f"{label}.{key}", allow_zero=key.endswith("_top_depth_in"))
                  if item.get(key) is not None else None)
            for key in ("route_width_in", "route_height_in", "route_top_depth_in",
                        "utility_diameter_in", "utility_top_depth_in")
        }
        needed = (("route_width_in", "utility_diameter_in") if relation == "parallel" else
                  ("route_height_in", "route_top_depth_in", "utility_diameter_in", "utility_top_depth_in"))
        missing_inputs.extend(f"{label}.{key}" for key in (*needed, clearance_field, "criteria_evidence")
                              if item.get(key) is None)
        if relation == "parallel":
            centerline_distance = route.distance(line)
            width, diameter = dimensions["route_width_in"], dimensions["utility_diameter_in"]
            clearance = (max(0.0, centerline_distance - width / 24 - diameter / 24)
                         if width is not None and diameter is not None else None)
            measured = {"centerline_distance_ft": centerline_distance, "horizontal_edge_clearance_ft": clearance}
        else:
            intersection = route.intersection(line)
            if intersection.geom_type != "Point" or intersection.is_empty:
                raise InputError(f"{label} crossing must intersect at exactly one point")
            height, route_top = dimensions["route_height_in"], dimensions["route_top_depth_in"]
            diameter, utility_top = dimensions["utility_diameter_in"], dimensions["utility_top_depth_in"]
            clearance = (max(0.0, (route_top - utility_top) - diameter, (utility_top - route_top) - height)
                         if height is not None and route_top is not None
                         and diameter is not None and utility_top is not None else None)
            measured = {"vertical_edge_clearance_in": clearance}
        measured["comparison"] = ("not_evaluated_missing_inputs"
                                  if clearance is None or minimum_clearance is None or clearance_evidence is None
                                  else "pass" if clearance >= minimum_clearance else "fail")
        utilities.append({"id": ident, "segment_id": segment_id, "relation": relation,
                          "evidence": text(item["evidence"], f"{label}.evidence"),
                          clearance_field: minimum_clearance, "criteria_evidence": clearance_evidence, **measured})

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
        interactions = [{"tree_id": tree["id"], "comparison": "fail" if excavation_rule == "prohibited" else "inconclusive",
                         "center_distance_ft": point.distance(tree["point"]),
                         "tree_evidence": tree["evidence"]}
                        for tree in trees if tree["status"] == "retained"
                        and point.distance(tree["point"]) < tree["radius_ft"] + radius]
        excavations.append({"id": ident, "tree_interactions": interactions,
                            "evidence": text(item["evidence"], f"{label}.evidence")})
    return {"status": "partial", "evidence": evidence, "route_criteria": dict(criteria),
            "criteria_evidence": criteria_evidence, "segments": segments, "excavations": excavations,
            "utility_checks": utilities, "missing_inputs": missing_inputs,
            "length_ft": sum(segment["length_ft"] for segment in segments),
            "limitations": "Screens only supplied geometry and tree inventory under the selected installation rules. "
            "Bore cover is the caller-supplied minimum through the zone; entry and exit pits must be supplied as "
            "excavations. Caller-supplied tree and clearance criteria are not independently verified. "
            "Overhead tree clearance is not evaluated. Utility classifications, constant dimensions and "
            "crossing depths are supplied by the caller; inventory completeness, other utilities, road crossings, "
            "other clearances, endpoint connections, construction limits, cover profiles and design approval are not checked."}
