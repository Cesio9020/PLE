"""Extract IFC spaces, fixture placements and explicit conduit centerlines."""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import math
from typing import Any

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


_METRES_PER_FOOT = 0.3048


def _placement(entity: Any, scale: float) -> tuple[list[float], list[list[float]]]:
    if entity.ObjectPlacement is None or not entity.ObjectPlacement.is_a("IfcLocalPlacement"):
        raise ValueError("missing or unsupported local placement")
    matrix = ifcopenshell.util.placement.get_local_placement(entity.ObjectPlacement)
    if not all(math.isfinite(float(value)) for row in matrix for value in row):
        raise ValueError("nonfinite placement")
    return ([float(matrix[i, 3]) * scale / _METRES_PER_FOOT for i in range(3)],
            [[float(matrix[i, j]) for j in range(3)] for i in range(3)])


def _space_geometry(entity: Any, settings: Any) -> tuple[Any, float, float]:
    from engineering.common.visual_geometry.ifc_geometry import IFC_GEOM_LOCK

    with IFC_GEOM_LOCK:
        shape = ifcopenshell.geom.create_shape(settings, entity)
    verts = shape.geometry.verts
    faces = shape.geometry.faces
    if len(verts) < 9 or len(faces) < 3 or len(verts) % 3 or len(faces) % 3:
        raise ValueError("empty or unsupported tessellation")
    points = [tuple(float(verts[i + j]) for j in range(3)) for i in range(0, len(verts), 3)]
    if not all(math.isfinite(v) for point in points for v in point):
        raise ValueError("nonfinite tessellation")
    triangles = []
    for i in range(0, len(faces), 3):
        triangle = Polygon([(points[faces[i + j]][0], points[faces[i + j]][1]) for j in range(3)])
        if triangle.area > 1e-12:
            triangles.append(triangle)
    footprint = unary_union(triangles)
    if footprint.is_empty or not footprint.is_valid or footprint.geom_type != "Polygon":
        raise ValueError("space footprint is empty, invalid or not a single polygon")
    return footprint, min(p[2] for p in points), max(p[2] for p in points)


def _axis(entity: Any, scale: float) -> list[list[float]]:
    representation = entity.Representation
    axes = [r for r in representation.Representations if r.RepresentationIdentifier == "Axis"] if representation else []
    if len(axes) != 1 or len(axes[0].Items) != 1 or not axes[0].Items[0].is_a("IfcPolyline"):
        raise ValueError("requires exactly one Axis representation containing one IfcPolyline")
    if entity.ObjectPlacement is None or not entity.ObjectPlacement.is_a("IfcLocalPlacement"):
        raise ValueError("missing or unsupported local placement")
    matrix = ifcopenshell.util.placement.get_local_placement(entity.ObjectPlacement)
    points = []
    for point in axes[0].Items[0].Points:
        coordinates = list(point.Coordinates)
        if len(coordinates) not in (2, 3):
            raise ValueError("unsupported polyline point dimension")
        coordinates += [0.0] * (3 - len(coordinates))
        world = [sum(float(matrix[i, j]) * float(coordinates[j]) for j in range(3))
                 + float(matrix[i, 3]) for i in range(3)]
        if not all(math.isfinite(value) for value in world):
            raise ValueError("nonfinite axis coordinate")
        points.append([value * scale / _METRES_PER_FOOT for value in world])
    if len(points) < 2:
        raise ValueError("axis has fewer than two points")
    if any(math.dist(a, b) <= 1e-12 for a, b in zip(points, points[1:])):
        raise ValueError("axis contains a zero-length segment")
    return points


def extract_electrical_ifc(data: object, source: bytes) -> dict:
    data = mapping(data, "input")
    fields = {"source_path", "source_evidence"}
    check_keys(data, {"source_path"}, fields | {"routes"}, "input")
    path = text(data["source_path"], "source_path")
    evidence = text(data["source_evidence"], "source_evidence") if data.get("source_evidence") is not None else None
    missing_inputs = ["source_evidence"] if evidence is None else []
    if len(source) > 25_000_000:
        raise InputError("IFC exceeds the 25 MB local review limit")
    try:
        content = source.decode("utf-8")
        model = ifcopenshell.file.from_string(content)
    except (UnicodeDecodeError, ifcopenshell.Error, RuntimeError, ValueError) as exc:
        raise InputError(f"IFC parsing failed: {exc}") from exc
    if model is None or model.schema != "IFC4":
        raise InputError("an IFC4 model is required")
    projects = model.by_type("IfcProject")
    if len(projects) != 1 or projects[0].UnitsInContext is None:
        raise InputError("model must have one project with declared units")
    units = [u for u in projects[0].UnitsInContext.Units if getattr(u, "UnitType", None) == "LENGTHUNIT"]
    if len(units) != 1:
        raise InputError("model must have exactly one length unit")
    if not units[0].is_a("IfcSIUnit") or units[0].Name != "METRE":
        raise InputError("only SI metre-based project length units are supported")
    scale = ifcopenshell.util.unit.calculate_unit_scale(model)
    if not math.isfinite(scale) or scale <= 0:
        raise InputError("invalid project length unit")

    issues = []
    spaces = []
    geometries = []
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    for entity in model.by_type("IfcSpace"):
        try:
            footprint, z_min, z_max = _space_geometry(entity, settings)
        except (RuntimeError, ValueError, IndexError) as exc:
            issues.append(f"IfcSpace {entity.GlobalId}: {exc}")
            continue
        storeys = [relation.RelatingObject for relation in entity.Decomposes
                   if relation.is_a("IfcRelAggregates") and relation.RelatingObject.is_a("IfcBuildingStorey")]
        if len(storeys) > 1:
            issues.append(f"IfcSpace {entity.GlobalId}: multiple aggregate storeys")
        storey_guid = storeys[0].GlobalId if len(storeys) == 1 else None
        geometries.append((entity.GlobalId, footprint, z_min, z_max, storey_guid))
        spaces.append({"guid": entity.GlobalId, "name": entity.Name, "long_name": entity.LongName,
                       "storey_guid": storey_guid,
                       "footprint_ft": [[x / _METRES_PER_FOOT, y / _METRES_PER_FOOT]
                                        for x, y in footprint.exterior.coords],
                       "holes_ft": [[[x / _METRES_PER_FOOT, y / _METRES_PER_FOOT] for x, y in ring.coords]
                                    for ring in footprint.interiors],
                       "area_ft2": footprint.area / _METRES_PER_FOOT ** 2,
                       "z_extent_ft": [z_min / _METRES_PER_FOOT, z_max / _METRES_PER_FOOT]})

    fixtures = []
    unresolved_fixtures = []
    model_fixtures = model.by_type("IfcLightFixture")
    fixture_ids = [entity.GlobalId for entity in model_fixtures]
    if any(not isinstance(guid, str) or not guid.strip() for guid in fixture_ids) or len(set(fixture_ids)) != len(fixture_ids):
        raise InputError("fixture GlobalIds must be present and unique")
    for entity in model_fixtures:
        try:
            position, rotation = _placement(entity, scale)
        except (RuntimeError, ValueError) as exc:
            issues.append(f"IfcLightFixture {entity.GlobalId}: {exc}")
            unresolved_fixtures.append({"guid": entity.GlobalId, "reasons": ["unsupported_placement"]})
            continue
        xyz = [value * _METRES_PER_FOOT for value in position]
        candidates = [guid for guid, footprint, low, high, _ in geometries
                      if low - 1e-6 <= xyz[2] <= high + 1e-6
                      and footprint.buffer(1e-6).covers(Point(xyz[0], xyz[1]))]
        containers = [relation.RelatingStructure for relation in entity.ContainedInStructure
                      if relation.is_a("IfcRelContainedInSpatialStructure")]
        storey = containers[0] if len(containers) == 1 and containers[0].is_a("IfcBuildingStorey") else None
        if len(containers) > 1:
            issues.append(f"IfcLightFixture {entity.GlobalId}: multiple spatial containers")
        eligible = [] if len(containers) > 1 else candidates
        if len(containers) == 1 and containers[0].is_a("IfcSpace"):
            eligible = [guid for guid in candidates if guid == containers[0].GlobalId]
        elif storey is not None:
            eligible = [guid for guid, _, _, _, space_storey in geometries
                        if guid in candidates and space_storey == storey.GlobalId]
        if len(eligible) != 1:
            issues.append(f"IfcLightFixture {entity.GlobalId}: {len(eligible)} eligible space candidates")
        psets = ifcopenshell.util.element.get_psets(entity)
        common = psets.get("Pset_LightFixtureTypeCommon", {})
        raw_reference = common.get("Reference")
        reference = raw_reference.strip() if isinstance(raw_reference, str) and raw_reference.strip() else None
        fixtures.append({"guid": entity.GlobalId, "name": entity.Name, "object_type": entity.ObjectType,
                         "tag": entity.Tag, "position_ft": position, "rotation": rotation,
                         "geometric_space_candidates": candidates,
                         "storey_guid": storey.GlobalId if storey else None,
                         "container_guid": containers[0].GlobalId if len(containers) == 1 else None,
                         "eligible_space_candidates": eligible,
                         "reference": reference,
                         "photometric_file": common.get("PhotometricFile"),
                         "total_wattage": common.get("TotalWattage")})

    inventory: dict[tuple[str, str], list[str]] = defaultdict(list)
    for fixture in fixtures:
        reasons = []
        if fixture["reference"] is None:
            reasons.append("missing_or_invalid_reference")
        if len(fixture["eligible_space_candidates"]) != 1:
            reasons.append("space_assignment_not_unique")
        if reasons:
            unresolved_fixtures.append({"guid": fixture["guid"], "reasons": reasons})
        else:
            inventory[(fixture["eligible_space_candidates"][0], fixture["reference"])].append(fixture["guid"])
    fixture_inventory = [
        {"space_guid": space, "reference": reference, "quantity": len(guids), "fixture_guids": guids}
        for (space, reference), guids in sorted(inventory.items())
    ]

    groups: dict[int, list[str]] = {}
    for relation in model.by_type("IfcRelAssignsToGroup"):
        if relation.RelatingGroup.is_a("IfcDistributionSystem"):
            group = relation.RelatingGroup
            for entity in relation.RelatedObjects:
                groups.setdefault(entity.id(), []).append(f"{group.Name or ''} ({group.GlobalId})")
    raceways = []
    for entity in model.by_type("IfcCableCarrierSegment"):
        try:
            points = _axis(entity, scale)
        except (RuntimeError, ValueError) as exc:
            issues.append(f"IfcCableCarrierSegment {entity.GlobalId}: {exc}")
            continue
        psets = ifcopenshell.util.element.get_psets(entity)
        conduit_pset = psets.get("Pset_CableCarrierSegmentTypeConduitSegment", {})
        diameter = conduit_pset.get("NominalDiameter")
        if diameter is not None:
            pset_entity = model.by_id(conduit_pset["id"])
            properties = [prop for prop in pset_entity.HasProperties if prop.Name == "NominalDiameter"]
            if (len(properties) != 1 or not properties[0].is_a("IfcPropertySingleValue")
                    or properties[0].Unit is not None or properties[0].NominalValue is None
                    or properties[0].NominalValue.is_a() not in ("IfcLengthMeasure", "IfcPositiveLengthMeasure")
                    or isinstance(diameter, bool) or not isinstance(diameter, (int, float))
                    or not math.isfinite(diameter) or diameter <= 0):
                issues.append(f"IfcCableCarrierSegment {entity.GlobalId}: invalid nominal diameter")
                diameter = None
            else:
                diameter = diameter * scale / 0.0254
        raceways.append({"guid": entity.GlobalId, "name": entity.Name, "tag": entity.Tag,
                         "systems": sorted(groups.get(entity.id(), [])), "axis_points_ft": points,
                         "axis_length_ft": math.fsum(math.dist(a, b) for a, b in zip(points, points[1:])),
                         "nominal_diameter_in": diameter})
    by_guid = {row["guid"]: row for row in raceways}
    if len(by_guid) != len(raceways):
        raise InputError("raceway GlobalIds are not unique")
    routes = []
    route_ids = set()
    used = set()
    routes_known = "routes" not in data or data["routes"] is not None
    if not routes_known:
        missing_inputs.append("routes")
    raw_routes = sequence(data["routes"], "routes") if data.get("routes") is not None else []
    for index, raw in enumerate(raw_routes):
        label = f"routes[{index}]"
        row = mapping(raw, label)
        keys = {"id", "segment_guids", "evidence"}
        check_keys(row, {"id"}, keys, label)
        route_id = text(row["id"], f"{label}.id")
        if route_id in route_ids:
            raise InputError(f"duplicate route ID {route_id}")
        route_ids.add(route_id)
        route_evidence = text(row["evidence"], f"{label}.evidence") if row.get("evidence") is not None else None
        route_missing = [key for key in ("segment_guids", "evidence") if row.get(key) is None]
        missing_inputs.extend(f"{label}.{key}" for key in route_missing)
        if row.get("segment_guids") is None:
            routes.append({"id": route_id, "segment_guids": None, "length_ft": None, "evidence": route_evidence})
            continue
        selected = [text(value, f"{label}.segment_guids") for value in sequence(row["segment_guids"], label)]
        if not selected:
            raise InputError(f"{label} must contain at least one segment")
        for guid in selected:
            if guid not in by_guid:
                raise InputError(f"{label}: segment {guid} missing or unsupported")
            if guid in used:
                raise InputError(f"{label}: segment {guid} selected more than once")
            used.add(guid)
        first = by_guid[selected[0]]["axis_points_ft"]
        possible_ends = {tuple(first[0]), tuple(first[-1])}
        for guid in selected[1:]:
            axis = by_guid[guid]["axis_points_ft"]
            ends = set()
            for endpoint in possible_ends:
                if math.dist(endpoint, axis[0]) <= 1e-5:
                    ends.add(tuple(axis[-1]))
                if math.dist(endpoint, axis[-1]) <= 1e-5:
                    ends.add(tuple(axis[0]))
            if not ends:
                raise InputError(f"{label}: selected segments are disconnected or out of order")
            possible_ends = ends
        length = math.fsum(by_guid[guid]["axis_length_ft"] for guid in selected)
        supported = evidence is not None and route_evidence is not None
        routes.append({"id": route_id, "segment_guids": selected,
                       "length_ft": length if supported else None,
                       **({"conditional_length_ft": length} if not supported else {}),
                       "evidence": route_evidence})
    return {"status": "partial", "source_path": path, "source_evidence": evidence,
            "sha256": sha256(source).hexdigest(), "project_length_unit_metres": scale,
            "spaces": spaces, "fixtures": fixtures, "raceway_segments": raceways,
            "routes": routes if routes_known else None, "missing_inputs": missing_inputs,
            "fixture_inventory": fixture_inventory, "unresolved_fixtures": unresolved_fixtures,
            "model_fixture_count": len(model_fixtures),
            "issues": issues,
            "limitations": "Space footprints are horizontal projections of tessellated solids; z extents are not "
            "verified ceiling heights. Fixture-space candidates are geometric and, when available, filtered "
            "by explicit storey relationships; they are not IFC room-containment assignments. "
            "Fixture inventory groups only unique candidates and nonempty reference properties; it does not "
            "verify room assignments, references, fixture scope or model completeness. "
            "Only explicit IfcPolyline axes are measured; grouping segments into individual routes, selecting "
            "feeders, validating diameters, openings, fixtures, model revision and design remain manual."}
