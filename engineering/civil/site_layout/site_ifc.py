"""Serialize explicitly supplied rectangular site layouts as IFC4."""

from __future__ import annotations

import json
import math
import uuid
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _coordinate(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite number")
    return result


def _integer(value: object, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise InputError(f"{label} must be an integer between {minimum} and {maximum}")
    return value


def _step_string(value: str) -> str:
    # Encode non-ASCII and backslash as UTF-16BE STEP escapes.
    result = []
    for char in value:
        if char == "'":
            result.append("''")
        elif 32 <= ord(char) <= 126 and char != "\\":
            result.append(char)
        else:
            result.append("\\X2\\" + char.encode("utf-16-be").hex().upper() + "\\X0\\")
    return "'" + "".join(result) + "'"


def _real(value: float) -> str:
    result = format(value, ".17g").upper()
    if "." not in result and "E" not in result:
        result += "."
    return result


def _guid() -> str:
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
    value = uuid.uuid4().int
    chars = []
    for _ in range(22):
        chars.append(alphabet[value % 64])
        value //= 64
    return "".join(reversed(chars))


IFC_NAMES = ("building_set", "id", "type", "phase", "gross_floor_area", "site_set", "networks")


def ifc_names(data: dict) -> dict[str, str]:
    """Return the property set and property names that the project's IFC requirements call for."""
    names = mapping(data["ifc_names"], "ifc_names")
    check_keys(names, set(IFC_NAMES), set(IFC_NAMES), "ifc_names")
    return {key: text(names[key], f"ifc_names.{key}") for key in IFC_NAMES}


def surface_depth(data: dict) -> float:
    """Return the depth given to buildings without height, such as basins."""
    depth = _coordinate(data["surface_depth_m"], "surface_depth_m")
    if depth <= 0:
        raise InputError("surface_depth_m must be greater than zero")
    return depth


def create_site_ifc(data: object, layout_only: bool = False) -> str:
    """Return a partial IFC representation, without certifying a site design.

    Property names and the depth of uses without height come from the project's IFC
    requirements. With `layout_only`, they may be absent because only the layout is checked.
    """
    data = mapping(data, "input")
    fields = {"project_name", "site_name", "buildings", "networks", "graph"}
    check_keys(data, fields, fields | {"ifc_names", "surface_depth_m"}, "input")
    if "ifc_names" not in data and not layout_only:
        raise InputError("ifc_names is required: take the property set and property names from the project's IFC requirements")
    names = ifc_names(data) if "ifc_names" in data else dict.fromkeys(IFC_NAMES, "unnamed")
    project_name = text(data["project_name"], "project_name")
    site_name = text(data["site_name"], "site_name")
    buildings = sequence(data["buildings"], "buildings")
    if not 1 <= len(buildings) <= 1000:
        raise InputError("buildings must contain between 1 and 1000 entries")
    parsed = []
    identifiers = set()
    for index, raw in enumerate(buildings):
        label = f"buildings[{index}]"
        item = mapping(raw, label)
        keys = {"id", "type", "phase", "footprint", "height_m", "storeys"}
        check_keys(item, keys, keys, label)
        ident = text(item["id"], f"{label}.id")
        if ident in identifiers:
            raise InputError(f"{label}.id duplicates another building")
        identifiers.add(ident)
        kind = text(item["type"], f"{label}.type")
        phase = _integer(item["phase"], f"{label}.phase", 1, 2)
        footprint = mapping(item["footprint"], f"{label}.footprint")
        coords = {"x_min", "y_min", "x_max", "y_max"}
        check_keys(footprint, coords, coords, f"{label}.footprint")
        x1, y1, x2, y2 = (
            _coordinate(footprint[key], f"{label}.footprint.{key}")
            for key in ("x_min", "y_min", "x_max", "y_max")
        )
        if x1 >= x2 or y1 >= y2:
            raise InputError(f"{label}.footprint must have positive width and length")
        area = (x2 - x1) * (y2 - y1)
        if not math.isfinite(area) or area <= 0:
            raise InputError(f"{label}.footprint area must be finite and positive")
        height = number(item["height_m"], f"{label}.height_m", allow_zero=True)
        storeys = _integer(item["storeys"], f"{label}.storeys", 0, 100)
        if height == 0 and storeys:
            raise InputError(f"{label} cannot have storeys at zero height")
        if not math.isfinite(area * storeys):
            raise InputError(f"{label} gross floor area must be finite")
        parsed.append((ident, kind, phase, x1, y1, x2, y2, area, height, storeys))

    networks = sequence(data["networks"], "networks")
    network_ids: dict[str, str] = {}
    normalized_networks: list[dict[str, Any]] = []
    for index, raw in enumerate(networks):
        label = f"networks[{index}]"
        item = mapping(raw, label)
        keys = {"id", "type", "geom", "phase"}
        check_keys(item, keys, keys | {"width_m"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident in network_ids:
            raise InputError(f"{label}.id duplicates another network")
        kind = text(item["type"], f"{label}.type")
        if kind not in ("road", "mv_power"):
            raise InputError(f"{label}.type must be road or mv_power")
        network_ids[ident] = kind
        phase = _integer(item["phase"], f"{label}.phase", 1, 2)
        if kind == "road" and "width_m" not in item:
            raise InputError(f"{label}.width_m is required for roads")
        normalized: dict[str, Any] = {"id": ident, "type": kind, "phase": phase}
        if "width_m" in item:
            normalized["width_m"] = number(item["width_m"], f"{label}.width_m", allow_zero=kind == "mv_power")
        points = sequence(item["geom"], f"{label}.geom")
        if not 2 <= len(points) <= 10000:
            raise InputError(f"{label}.geom must have between 2 and 10000 points")
        previous = None
        normalized_points = []
        for point_index, raw_point in enumerate(points):
            point = sequence(raw_point, f"{label}.geom[{point_index}]")
            if len(point) != 2:
                raise InputError(f"{label}.geom points must have two coordinates")
            current = tuple(_coordinate(v, f"{label}.geom[{point_index}]") for v in point)
            if current == previous:
                raise InputError(f"{label}.geom contains a zero-length segment")
            previous = current
            normalized_points.append(list(current))
        normalized["geom"] = normalized_points
        normalized_networks.append(normalized)

    graph = mapping(data["graph"], "graph")
    check_keys(graph, {"nodes", "edges"}, {"nodes", "edges"}, "graph")
    nodes = [text(node, "graph.nodes") for node in sequence(graph["nodes"], "graph.nodes")]
    if len(set(nodes)) != len(nodes) or not identifiers <= set(nodes):
        raise InputError("graph.nodes must be unique and include all building ids")
    node_set = set(nodes)
    normalized_edges = []
    for index, raw in enumerate(sequence(graph["edges"], "graph.edges")):
        label = f"graph.edges[{index}]"
        edge = mapping(raw, label)
        keys = {"u", "v", "type"}
        check_keys(edge, keys, keys | {"via"}, label)
        u, v = text(edge["u"], f"{label}.u"), text(edge["v"], f"{label}.v")
        if u not in node_set or v not in node_set or u == v:
            raise InputError(f"{label} must connect two distinct listed nodes")
        kind = text(edge["type"], f"{label}.type")
        if kind not in ("power_feed", "utility_feed", "vehicle_access"):
            raise InputError(f"{label}.type is unsupported")
        if kind in ("power_feed", "utility_feed") and "via" not in edge:
            raise InputError(f"{label}.via is required for power edges")
        normalized_edge = {"u": u, "v": v, "type": kind}
        if "via" in edge:
            via = text(edge["via"], f"{label}.via")
            expected = "road" if kind == "vehicle_access" else "mv_power"
            if network_ids.get(via) != expected:
                raise InputError(f"{label}.via must identify a {expected} network")
            normalized_edge["via"] = via
        normalized_edges.append(normalized_edge)

    entities: list[str] = []

    def add(expression: str) -> int:
        entities.append(expression)
        return len(entities)

    length = add("IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.)")
    area_unit = add("IFCSIUNIT(*,.AREAUNIT.,$,.SQUARE_METRE.)")
    volume = add("IFCSIUNIT(*,.VOLUMEUNIT.,$,.CUBIC_METRE.)")
    units = add(f"IFCUNITASSIGNMENT((#{length},#{area_unit},#{volume}))")
    origin = add("IFCCARTESIANPOINT((0.,0.,0.))")
    zdir = add("IFCDIRECTION((0.,0.,1.))")
    xdir = add("IFCDIRECTION((1.,0.,0.))")
    axis = add(f"IFCAXIS2PLACEMENT3D(#{origin},#{zdir},#{xdir})")
    placement = add(f"IFCLOCALPLACEMENT($,#{axis})")
    context = add(f"IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#{axis},$)")
    body = add(f"IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,#{context},$,.MODEL_VIEW.,$)")
    project = add(f"IFCPROJECT('{_guid()}',$,{_step_string(project_name)},$,$,$,$,(#{context}),#{units})")
    site = add(f"IFCSITE('{_guid()}',$,{_step_string(site_name)},$,$,$,$,$,$,$,$,$,$,$)")
    add(f"IFCRELAGGREGATES('{_guid()}',$,$,$,#{project},(#{site}))")

    def property_set(owner: int, name: str, properties: list[int]) -> None:
        refs = ",".join(f"#{prop}" for prop in properties)
        pset = add(f"IFCPROPERTYSET('{_guid()}',$,{_step_string(name)},$,({refs}))")
        add(f"IFCRELDEFINESBYPROPERTIES('{_guid()}',$,$,$,(#{owner}),#{pset})")

    def prop(name: str, value: str) -> int:
        return add(f"IFCPROPERTYSINGLEVALUE({_step_string(name)},$,{value},$)")

    building_refs = []
    for ident, kind, phase, x1, y1, x2, y2, area, height, storeys in parsed:
        points = []
        for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2)):
            points.append(add(f"IFCCARTESIANPOINT(({_real(x)},{_real(y)}))"))
        refs = ",".join(f"#{point}" for point in points + points[:1])
        polyline = add(f"IFCPOLYLINE(({refs}))")
        profile = add(f"IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,#{polyline})")
        if height == 0 and "surface_depth_m" not in data and not layout_only:
            raise InputError("surface_depth_m is required for buildings with height_m 0")
        bottom = -(surface_depth(data) if "surface_depth_m" in data else 1.0) if height == 0 else 0.0
        position = axis
        if bottom:
            base = add(f"IFCCARTESIANPOINT((0.,0.,{_real(bottom)}))")
            position = add(f"IFCAXIS2PLACEMENT3D(#{base},#{zdir},#{xdir})")
        depth = height if height else -bottom
        solid = add(f"IFCEXTRUDEDAREASOLID(#{profile},#{position},#{zdir},{_real(depth)})")
        shape = add(f"IFCSHAPEREPRESENTATION(#{body},'Body','SweptSolid',(#{solid}))")
        representation = add(f"IFCPRODUCTDEFINITIONSHAPE($,$,(#{shape}))")
        building = add(f"IFCBUILDING('{_guid()}',$,{_step_string(ident)},$,$,#{placement},#{representation},$,$,$,$,$)")
        building_refs.append(building)
        properties = [
            prop(names["id"], f"IFCTEXT({_step_string(ident)})"),
            prop(names["type"], f"IFCTEXT({_step_string(kind)})"),
            prop(names["phase"], f"IFCINTEGER({phase})"),
        ]
        if storeys:
            properties.append(prop(names["gross_floor_area"], f"IFCREAL({_real(area * storeys)})"))
            refs = []
            previous_elevation = -1.0
            for floor in range(storeys):
                elevation = height * (floor / storeys)
                if elevation <= previous_elevation or elevation >= height:
                    raise InputError(f"{ident} storey elevations cannot be represented distinctly inside its height")
                previous_elevation = elevation
                refs.append(add(f"IFCBUILDINGSTOREY('{_guid()}',$,{_step_string(ident + '_S' + str(floor + 1))},$,$,$,$,$,$,{_real(elevation)})"))
            joined = ",".join(f"#{ref}" for ref in refs)
            add(f"IFCRELAGGREGATES('{_guid()}',$,$,$,#{building},({joined}))")
        property_set(building, names["building_set"], properties)
    refs = ",".join(f"#{ref}" for ref in building_refs)
    add(f"IFCRELAGGREGATES('{_guid()}',$,$,$,#{site},({refs}))")
    payload = json.dumps(
        {"networks": normalized_networks, "graph": {"nodes": nodes, "edges": normalized_edges}},
        ensure_ascii=True, allow_nan=False, separators=(",", ":"),
    )
    property_set(site, names["site_set"], [prop(names["networks"], f"IFCTEXT({_step_string(payload)})")])
    lines = "\n".join(f"#{i}={entity};" for i, entity in enumerate(entities, 1))
    return ("ISO-10303-21;\nHEADER;\n"
            "FILE_DESCRIPTION(('ViewDefinition[DesignTransferView]'),'2;1');\n"
            "FILE_NAME('site.ifc','',(''),(''),'PLE harness','PLE harness','');\n"
            "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n" + lines +
            "\nENDSEC;\nEND-ISO-10303-21;\n")
