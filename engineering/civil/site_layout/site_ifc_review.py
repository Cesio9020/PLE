"""Compare an IFC4 file's extracted site data with a supplied layout."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
import ifcopenshell.validate
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from engineering.civil.site_layout.site_ifc import create_site_ifc, ifc_names, surface_depth
from engineering.common.validation import InputError, mapping, sequence, text


def _pset(entity: Any, name: str) -> dict[str, Any] | None:
    matching = []
    for relation in entity.IsDefinedBy:
        if relation.is_a("IfcRelDefinesByProperties"):
            prop = relation.RelatingPropertyDefinition
            if prop.is_a("IfcPropertySet") and prop.Name == name:
                matching.append(prop)
    if len(matching) != 1:
        return None
    result = {}
    for prop in matching[0].HasProperties:
        if not prop.is_a("IfcPropertySingleValue") or prop.Name in result or prop.NominalValue is None:
            return None
        result[prop.Name] = prop.NominalValue.wrappedValue
    return result


def _children(parent: Any) -> list[Any]:
    return [child for relation in parent.IsDecomposedBy
            if relation.is_a("IfcRelAggregates") for child in relation.RelatedObjects]


def _property_types(entity: Any, name: str) -> dict[str, str]:
    result = {}
    for relation in entity.IsDefinedBy:
        if relation.is_a("IfcRelDefinesByProperties"):
            prop = relation.RelatingPropertyDefinition
            if prop.is_a("IfcPropertySet") and prop.Name == name:
                for item in prop.HasProperties:
                    if item.is_a("IfcPropertySingleValue") and item.NominalValue is not None:
                        result[item.Name] = item.NominalValue.is_a()
    return result


def check_site_ifc(layout: object, source: bytes) -> dict[str, Any]:
    """Compare tessellated IFC solids and embedded data to an explicit layout."""
    layout = mapping(layout, "layout")
    expected_text = create_site_ifc(layout)
    names = ifc_names(mapping(layout, "layout"))
    if len(source) > 25_000_000:
        raise InputError("IFC exceeds the 25 MB local review limit")
    try:
        content = source.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError("IFC must be UTF-8 STEP text") from exc
    if not content.lstrip().startswith("ISO-10303-21;"):
        raise InputError("IFC parsing failed: missing STEP file header")
    try:
        model = ifcopenshell.file.from_string(content)
        expected = ifcopenshell.file.from_string(expected_text)
    except (ifcopenshell.Error, RuntimeError, ValueError) as exc:
        raise InputError(f"IFC parsing failed: {exc}") from exc
    if model is None or expected is None:
        raise InputError("IFC parsing failed")
    issues: list[str] = []
    if model.schema != "IFC4":
        issues.append("IFC schema is not IFC4")
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, logger, express_rules=True)
    if logger.statements:
        issues.append(f"IFC schema validation reported {len(logger.statements)} issue(s)")
    projects = model.by_type("IfcProject")
    sites = model.by_type("IfcSite")
    if len(projects) != 1 or len(sites) != 1:
        issues.append("IFC must contain exactly one project and one site")
    if len(projects) == 1:
        project = projects[0]
        units = project.UnitsInContext
        length_units = [unit for unit in units.Units if getattr(unit, "UnitType", None) == "LENGTHUNIT"] if units else []
        if (len(length_units) != 1 or not length_units[0].is_a("IfcSIUnit")
                or length_units[0].Name != "METRE" or length_units[0].Prefix is not None):
            issues.append("project length unit must be SI metre without prefix")
        if len(sites) == 1 and sites[0] not in _children(project):
            issues.append("site is not aggregated under project")
    expected_buildings = {
        text(mapping(item, "building")["id"], "building.id"): mapping(item, "building")
        for item in sequence(layout["buildings"], "layout.buildings")
    }
    found = model.by_type("IfcBuilding")
    found_ids: dict[str, Any] = {}
    for building in found:
        props = _pset(building, names["building_set"])
        ident = props.get(names["id"]) if props else None
        if not isinstance(ident, str) or not ident or ident in found_ids:
            issues.append(f"building #{building.id()} has missing or duplicate layout identity")
        else:
            found_ids[ident] = building
    if set(found_ids) != set(expected_buildings):
        issues.append("IFC building IDs differ from layout")
    if len(sites) == 1:
        children = _children(sites[0])
        if any(building not in children for building in found):
            issues.append("not every building is aggregated under the site")
        props = _pset(sites[0], names["site_set"])
        if _property_types(sites[0], names["site_set"]).get(names["networks"]) != "IfcText":
            issues.append("IFC network JSON property must be IfcText")
        expected_props = _pset(expected.by_type("IfcSite")[0], names["site_set"])
        try:
            actual_network = json.loads(props[names["networks"]]) if props and isinstance(props.get(names["networks"]), str) else None
            expected_network = json.loads(expected_props[names["networks"]]) if expected_props else None
        except (json.JSONDecodeError, KeyError) as exc:
            raise InputError(f"IFC network JSON is invalid: {exc}") from exc
        if actual_network is None or actual_network != expected_network:
            issues.append("IFC network JSON differs from the layout")
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    reports = []
    for ident, expected_item in expected_buildings.items():
        if ident not in found_ids:
            continue
        building = found_ids[ident]
        local_issues = []
        props = _pset(building, names["building_set"])
        types = _property_types(building, names["building_set"])
        expected_types = {names["id"]: "IfcText", names["type"]: "IfcText", names["phase"]: "IfcInteger"}
        if expected_item["storeys"]:
            expected_types[names["gross_floor_area"]] = "IfcReal"
        if any(types.get(key) != value for key, value in expected_types.items()):
            local_issues.append("layout property types differ from required types")
        if (not props or props.get(names["type"]) != text(expected_item["type"], "building.type")
                or type(props.get(names["phase"])) is not int or props.get(names["phase"]) != expected_item["phase"]):
            local_issues.append("layout identity, type or phase differs")
        if building.Name != ident:
            local_issues.append("building name differs from layout ID")
        representation = building.Representation
        if representation is None or not any(
            item.RepresentationIdentifier == "Body" for item in representation.Representations
        ) or any(
            item.RepresentationIdentifier == "Box" or item.RepresentationType == "BoundingBox"
            for item in representation.Representations
        ):
            local_issues.append("missing representation or forbidden bounding box")
        storeys = [child for child in _children(building) if child.is_a("IfcBuildingStorey")]
        count = expected_item["storeys"]
        if len(storeys) != count:
            local_issues.append("storey count differs from layout")
        height = float(expected_item["height_m"])
        elevations = sorted(storey.Elevation for storey in storeys if storey.Elevation is not None)
        expected_elevations = [height * (i / count) for i in range(count)] if count else []
        if len(elevations) != len(expected_elevations) or any(
            not math.isclose(a, b, rel_tol=0, abs_tol=1e-7)
            for a, b in zip(elevations, expected_elevations)
        ):
            local_issues.append("storey elevations differ from layout")
        footprint = mapping(expected_item["footprint"], "footprint")
        desired = box(footprint["x_min"], footprint["y_min"], footprint["x_max"], footprint["y_max"])
        if count and (not props or isinstance(props.get(names["gross_floor_area"]), bool)
                      or not isinstance(props.get(names["gross_floor_area"]), (int, float))
                      or not math.isclose(props[names["gross_floor_area"]], desired.area * count, rel_tol=1e-9, abs_tol=1e-7)):
            local_issues.append("gross floor area property differs from layout")
        try:
            shape = ifcopenshell.geom.create_shape(settings, building)
            geometry = shape.geometry
            vertices, faces = geometry.verts, geometry.faces
            points = [vertices[i:i + 3] for i in range(0, len(vertices), 3)]
            triangles = []
            for i in range(0, len(faces), 3):
                triangle = Polygon([(points[faces[i + j]][0], points[faces[i + j]][1]) for j in range(3)])
                if triangle.area > 0:
                    triangles.append(triangle)
            projection = unary_union(triangles)
            volume = ifcopenshell.util.shape.get_volume(geometry)
            bottom = -surface_depth(layout) if height == 0 else 0
            expected_volume = desired.area * (height if height else -bottom)
            if (not points or projection.geom_type != "Polygon" or len(projection.interiors) != 0
                    or not projection.equals(desired)
                    or not math.isclose(min(p[2] for p in points), bottom, rel_tol=0, abs_tol=1e-7)
                    or not math.isclose(max(p[2] for p in points), height, rel_tol=0, abs_tol=1e-7)
                    or not math.isclose(volume, expected_volume, rel_tol=1e-8, abs_tol=1e-7)):
                local_issues.append("tessellated footprint, height or volume differs from layout")
        except RuntimeError as exc:
            local_issues.append(f"IFC geometry could not be tessellated: {exc}")
        reports.append({"id": ident, "comparison": "fail" if local_issues else "pass", "issues": local_issues})
    if any(item["comparison"] == "fail" for item in reports):
        issues.append("one or more building checks failed")
    return {
        "status": "partial", "sha256": hashlib.sha256(source).hexdigest(),
        "comparison": "fail" if issues else "pass", "issues": issues, "buildings": reports,
        "schema_validation_issue_count": len(logger.statements),
        "limitations": (
            "Compares selected IFC4 structure, units, tessellated building geometry, storeys, properties and "
            "network JSON with the supplied rectangular layout. It does not independently verify the layout, "
            "all semantic gates, engineering requirements, valid source evidence or site feasibility."
        ),
    }
