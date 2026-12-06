"""Screen explicitly selected IFC products for overlapping world-coordinate bounds."""

from __future__ import annotations

import hashlib
import math
from typing import Any

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.validate

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def check_ifc_geometry_candidates(data: object, source: bytes) -> dict[str, Any]:
    """Return possible clashes between caller-selected products, not solid intersections."""
    data = mapping(data, "input")
    keys = {"ifc_path", "overlap_tolerance_mm", "evidence"}
    check_keys(data, keys, keys | {"product_ids", "ifc_class", "object_type", "solid_intersections"}, "input")
    if ("product_ids" in data) == ("ifc_class" in data):
        raise InputError("provide exactly one of product_ids or ifc_class")
    if "object_type" in data and "ifc_class" not in data:
        raise InputError("object_type requires ifc_class")
    solid_intersections = data.get("solid_intersections", False)
    if not isinstance(solid_intersections, bool):
        raise InputError("solid_intersections must be a boolean")
    path = text(data["ifc_path"], "ifc_path")
    evidence = text(data["evidence"], "evidence")
    tolerance = number(data["overlap_tolerance_mm"], "overlap_tolerance_mm", allow_zero=True) / 1000
    ids = None
    if "product_ids" in data:
        ids = [text(value, "product_ids item") for value in sequence(data["product_ids"], "product_ids")]
        if not 2 <= len(ids) <= 300 or len(ids) != len(set(ids)):
            raise InputError("product_ids must contain 2 to 300 distinct IFC GlobalIds")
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
    except (ifcopenshell.Error, RuntimeError, ValueError) as exc:
        raise InputError(f"IFC parsing failed: {exc}") from exc
    if model is None or model.schema != "IFC4":
        raise InputError("IFC must be a readable IFC4 model")
    if ids is None:
        ifc_class = text(data["ifc_class"], "ifc_class")
        object_type = text(data["object_type"], "object_type") if "object_type" in data else None
        try:
            selected = model.by_type(ifc_class)
        except RuntimeError as exc:
            raise InputError(f"unknown IFC class: {ifc_class}") from exc
        if any(not item.is_a("IfcProduct") for item in selected):
            raise InputError("ifc_class must select IFC products")
        if object_type is not None:
            selected = [item for item in selected if item.ObjectType == object_type]
        if not 2 <= len(selected) <= 300:
            raise InputError("ifc_class selection must contain 2 to 300 products")
        ids = [item.GlobalId for item in selected]
        if any(not isinstance(identifier, str) or not identifier for identifier in ids) or len(set(ids)) != len(ids):
            raise InputError("selected products must have distinct nonempty IFC GlobalIds")
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, logger, express_rules=True)
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    products = []
    entities = []
    shapes = []
    for identifier in ids:
        try:
            product = model.by_guid(identifier)
        except RuntimeError as exc:
            raise InputError(f"IFC product not found: {identifier}") from exc
        if product is None or not product.is_a("IfcProduct") or product.Representation is None:
            raise InputError(f"IFC product has no geometric representation: {identifier}")
        try:
            shape = ifcopenshell.geom.create_shape(settings, product)
        except RuntimeError as exc:
            raise InputError(f"IFC geometry failed for {identifier}: {exc}") from exc
        vertices = shape.geometry.verts
        if not vertices or len(vertices) % 3 or not all(math.isfinite(value) for value in vertices):
            raise InputError(f"IFC geometry has invalid vertices: {identifier}")
        lo = [min(vertices[i::3]) for i in range(3)]
        hi = [max(vertices[i::3]) for i in range(3)]
        products.append({"id": identifier, "ifc_class": product.is_a(),
                         "bounds_min_m": lo, "bounds_max_m": hi})
        if solid_intersections:
            entities.append(product)
            shapes.append(shape)
    candidates = []
    for index, first in enumerate(products):
        for second in products[index + 1:]:
            overlap = [min(first["bounds_max_m"][axis], second["bounds_max_m"][axis])
                       - max(first["bounds_min_m"][axis], second["bounds_min_m"][axis])
                       for axis in range(3)]
            if all(value > tolerance for value in overlap):
                candidates.append({"first": first["id"], "second": second["id"],
                                   "bounds_overlap_mm": [value * 1000 for value in overlap]})
    intersections = None
    if solid_intersections:
        tree = ifcopenshell.geom.tree()
        try:
            for shape in shapes:
                tree.add_element(shape)
            clashes = tree.clash_intersection_many(entities, entities, tolerance, True)
            intersections = [{
                "first": ifcopenshell.entity_instance(clash.a).GlobalId,
                "second": ifcopenshell.entity_instance(clash.b).GlobalId,
                "reported_penetration_mm": clash.distance * 1000,
                "clash_type": clash.clash_type,
            } for clash in clashes]
        except RuntimeError as exc:
            raise InputError(f"IFC intersection screening failed: {exc}") from exc
        if any(not math.isfinite(hit["reported_penetration_mm"]) for hit in intersections):
            raise InputError("IFC intersection screening returned non-finite penetration")
    return {
        "status": "partial", "source_path": path, "source_sha256": hashlib.sha256(source).hexdigest(),
        "evidence": evidence, "overlap_tolerance_mm": tolerance * 1000,
        "schema_issue_count": len(logger.statements),
        "schema_issues": [str(issue["message"]) for issue in logger.statements],
        "products": products, "candidate_pairs": candidates, "solid_intersections": intersections,
        "limitations": (
            "Uses tessellated world-coordinate axis-aligned bounding boxes of only the selected "
            "products. Overlapping boxes are possible clashes, not proof of solid intersection; "
            "touching boxes and overlaps at or below tolerance are excluded. "
            "Optional intersections are reported by IfcOpenShell's geometry engine with the supplied "
            "tolerance, not an independent proof of exact solid geometry or task-specific clash rules. "
            "IFC schema validation does not establish the task-specific modelling contract, correct geometry, connectivity, "
            "code compliance, or completeness of the selected products."
        ),
    }
