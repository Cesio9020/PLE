"""Review IFC schema, spatial containment and selected product geometry."""

from __future__ import annotations

import hashlib
import math
from typing import Any

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.validate

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _read_ifc4(source: bytes) -> ifcopenshell.file:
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
    return model


def _spatial_containment(model: ifcopenshell.file) -> dict[str, Any]:
    counts = {"direct": 0, "inherited": 0, "uncontained": 0, "ambiguous": 0, "cyclic": 0}
    unresolved = []
    elements = model.by_type("IfcElement")
    for element in elements:
        current = element
        seen = set()
        while current is not None:
            if current.id() in seen:
                status = "cyclic"
                break
            seen.add(current.id())
            relations = getattr(current, "ContainedInStructure", ())
            if len(relations) > 1:
                status = "ambiguous"
                break
            if relations:
                status = "direct" if current == element else "inherited"
                break
            current = ifcopenshell.util.element.get_parent(current)
            if current is not None and current.is_a("IfcSpatialElement"):
                status = "inherited"
                break
        else:
            status = "uncontained"
        counts[status] += 1
        if status in {"uncontained", "ambiguous", "cyclic"} and len(unresolved) < 200:
            unresolved.append({
                "id": element.GlobalId or f"#{element.id()}",
                "ifc_class": element.is_a(),
                "status": status,
            })
    return {
        "element_count": len(elements),
        "counts": counts,
        "unresolved": unresolved,
        "unresolved_truncated": sum(counts[key] for key in ("uncontained", "ambiguous", "cyclic")) > len(unresolved),
    }


def review_ifc_schema(data: object, source: bytes) -> dict[str, Any]:
    """Validate an IFC4 file without requiring a product or geometry selection."""
    data = mapping(data, "input")
    check_keys(data, {"ifc_path", "evidence"}, {"ifc_path", "evidence"}, "input")
    path = text(data["ifc_path"], "ifc_path")
    evidence = text(data["evidence"], "evidence")
    model = _read_ifc4(source)
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, logger, express_rules=True)
    return {
        "status": "partial",
        "source_path": path,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "evidence": evidence,
        "schema_issue_count": len(logger.statements),
        "schema_issues": [
            f"{issue.get('attribute') or issue.get('type', 'schema')}: {issue['message']}"
            for issue in logger.statements[:100]
        ],
        "schema_issues_truncated": len(logger.statements) > 100,
        "spatial_containment": _spatial_containment(model),
        "limitations": (
            "IFC4 EXPRESS validation does not establish task-specific modelling requirements, "
            "geometry, connectivity, engineering correctness or compliance. Containment follows "
            "IfcOpenShell parent links and must be reviewed against the intended spatial contract; "
            "it does not check every possible relationship or the correctness of a container."
        ),
    }


def _inventory_expectation(value: object) -> dict[str, Any]:
    inventory = mapping(value, "inventory")
    check_keys(inventory, {"expected_count"}, {"expected_count", "size_tolerance_mm", "sizes", "rows"}, "inventory")

    def count(value: object, label: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 300:
            raise InputError(f"{label} must be an integer from 0 to 300")
        return value

    expected_count = count(inventory["expected_count"], "inventory.expected_count")
    rows = None
    if "rows" in inventory:
        entries = sequence(inventory["rows"], "inventory.rows")
        if not 1 <= len(entries) <= 300:
            raise InputError("inventory.rows must contain 1 to 300 entries")
        rows = []
        names = set()
        for raw in entries:
            entry = mapping(raw, "inventory.rows item")
            fields = {"name", "bounds_min_mm", "bounds_max_mm", "count"}
            check_keys(entry, fields, fields | {"size_counts"}, "inventory.rows item")
            name = text(entry["name"], "inventory.rows name")
            if name in names:
                raise InputError("inventory.rows names must be distinct")
            names.add(name)
            bounds = []
            for key in ("bounds_min_mm", "bounds_max_mm"):
                values = sequence(entry[key], f"inventory.rows {key}")
                if len(values) != 2:
                    raise InputError(f"inventory.rows {key} must contain x and y")
                bounds.append([signed_number(value, f"inventory.rows {key}") for value in values])
            if any(lo >= hi for lo, hi in zip(*bounds)):
                raise InputError("inventory.rows minimum bounds must be less than maximum bounds")
            rows.append({"name": name, "bounds_min_mm": bounds[0], "bounds_max_mm": bounds[1],
                         "expected_count": count(entry["count"], "row count")})
            if "size_counts" in entry:
                row_sizes = mapping(entry["size_counts"], "inventory.rows size_counts")
                rows[-1]["size_counts"] = {
                    key: count(value, f"inventory.rows size_counts {key}") for key, value in row_sizes.items()
                }
        if sum(row["expected_count"] for row in rows) != expected_count:
            raise InputError("inventory row counts must sum to inventory.expected_count")
    if "sizes" not in inventory:
        if "size_tolerance_mm" in inventory:
            raise InputError("inventory.size_tolerance_mm requires sizes")
        if rows and any("size_counts" in row for row in rows):
            raise InputError("inventory.rows size_counts requires sizes")
        return {"expected_count": expected_count, "sizes": None, "size_tolerance_mm": None, "rows": rows}
    if "size_tolerance_mm" not in inventory:
        raise InputError("inventory.size_tolerance_mm is required with sizes")
    tolerance = number(inventory["size_tolerance_mm"], "inventory.size_tolerance_mm", allow_zero=True)
    entries = sequence(inventory["sizes"], "inventory.sizes")
    if not 1 <= len(entries) <= 300:
        raise InputError("inventory.sizes must contain 1 to 300 entries")
    sizes = []
    names = set()
    for raw in entries:
        entry = mapping(raw, "inventory.sizes item")
        check_keys(entry, {"name", "dimensions_mm", "count"}, {"name", "dimensions_mm", "count"},
                   "inventory.sizes item")
        name = text(entry["name"], "inventory.sizes name")
        if name in names:
            raise InputError("inventory.sizes names must be distinct")
        names.add(name)
        dimensions = sequence(entry["dimensions_mm"], "inventory.sizes dimensions_mm")
        if len(dimensions) != 3:
            raise InputError("inventory.sizes dimensions_mm must contain width, depth and height")
        dims = [number(value, "inventory.sizes dimension") for value in dimensions]
        sizes.append({"name": name, "dimensions_mm": dims, "expected_count": count(entry["count"], "size count")})
    if sum(item["expected_count"] for item in sizes) != expected_count:
        raise InputError("inventory size counts must sum to inventory.expected_count")
    if rows:
        specified = [row for row in rows if "size_counts" in row]
        for row in specified:
            if set(row["size_counts"]) != names:
                raise InputError("inventory.rows size_counts must contain exactly the inventory size names")
            if sum(row["size_counts"].values()) != row["expected_count"]:
                raise InputError("inventory row size counts must sum to the row count")
        for size in sizes:
            total = sum(row["size_counts"][size["name"]] for row in specified)
            if total > size["expected_count"] or (len(specified) == len(rows) and total != size["expected_count"]):
                raise InputError("inventory row size totals conflict with inventory size counts")
    return {"expected_count": expected_count, "sizes": sizes, "size_tolerance_mm": tolerance, "rows": rows}


def _review_inventory(expectation: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    sizes = expectation["sizes"]
    result: dict[str, Any] = {
        "expected_count": expectation["expected_count"], "observed_count": len(products),
        "count_matches": len(products) == expectation["expected_count"],
        "size_tolerance_mm": expectation["size_tolerance_mm"],
        "sizes": None, "unmatched_ids": [], "ambiguous_ids": [], "rows": None,
    }
    product_sizes: dict[str, list[str]] = {}
    if sizes is not None:
        counts = {size["name"]: 0 for size in sizes}
        for product in products:
            dimensions = [(hi - lo) * 1000 for lo, hi in zip(product["bounds_min_m"], product["bounds_max_m"])]
            if not all(math.isfinite(value) for value in dimensions):
                raise InputError(f"IFC geometry has invalid bounds: {product['id']}")
            observed = sorted(dimensions[:2]) + dimensions[2:]
            matches = []
            for size in sizes:
                expected = sorted(size["dimensions_mm"][:2]) + size["dimensions_mm"][2:]
                if all(abs(a - b) <= expectation["size_tolerance_mm"] for a, b in zip(observed, expected)):
                    matches.append(size["name"])
            product_sizes[product["id"]] = matches
            if len(matches) == 1:
                counts[matches[0]] += 1
            elif not matches:
                result["unmatched_ids"].append(product["id"])
            else:
                result["ambiguous_ids"].append(product["id"])
        result["sizes"] = [
            {**size, "observed_count": counts[size["name"]],
             "count_matches": counts[size["name"]] == size["expected_count"]}
            for size in sizes
        ]
    if expectation["rows"] is not None:
        counts = {row["name"]: 0 for row in expectation["rows"]}
        row_products: dict[str, list[str]] = {row["name"]: [] for row in expectation["rows"]}
        outside_ids, ambiguous_ids = [], []
        for product in products:
            centre = [lo / 2 + hi / 2 for lo, hi in
                      zip(product["bounds_min_m"][:2], product["bounds_max_m"][:2])]
            matches = [
                row["name"] for row in expectation["rows"]
                if all(lo / 1000 <= coord <= hi / 1000
                       for lo, coord, hi in zip(row["bounds_min_mm"], centre, row["bounds_max_mm"]))
            ]
            if len(matches) == 1:
                counts[matches[0]] += 1
                row_products[matches[0]].append(product["id"])
            elif not matches:
                outside_ids.append(product["id"])
            else:
                ambiguous_ids.append(product["id"])
        regions = [
            {**row, "observed_count": counts[row["name"]],
             "count_matches": counts[row["name"]] == row["expected_count"]}
            for row in expectation["rows"]
        ]
        for row in regions:
            if "size_counts" not in row:
                continue
            row_ids = row_products[row["name"]]
            row["unmatched_size_ids"] = [identifier for identifier in row_ids if not product_sizes[identifier]]
            row["ambiguous_size_ids"] = [
                identifier for identifier in row_ids if len(product_sizes[identifier]) > 1
            ]
            row["sizes"] = []
            for name, expected in row["size_counts"].items():
                observed = sum(product_sizes[identifier] == [name] for identifier in row_ids)
                row["sizes"].append({
                    "name": name, "expected_count": expected, "observed_count": observed,
                    "count_matches": observed == expected,
                })
            row["size_counts_match"] = (
                not row["unmatched_size_ids"] and not row["ambiguous_size_ids"]
                and all(size["count_matches"] for size in row["sizes"])
            )
        result["rows"] = {
            "regions": regions, "outside_ids": outside_ids, "ambiguous_ids": ambiguous_ids,
            "matches": (not outside_ids and not ambiguous_ids
                        and all(row["count_matches"] and row.get("size_counts_match", True) for row in regions)),
        }
    return result


def check_ifc_geometry_candidates(data: object, source: bytes) -> dict[str, Any]:
    """Screen selected product bounds and optionally report geometry-engine intersections."""
    data = mapping(data, "input")
    keys = {"ifc_path", "overlap_tolerance_mm", "evidence"}
    check_keys(data, keys, keys | {"product_ids", "ifc_class", "object_type", "solid_intersections", "inventory"}, "input")
    if ("product_ids" in data) == ("ifc_class" in data):
        raise InputError("provide exactly one of product_ids or ifc_class")
    if "object_type" in data and "ifc_class" not in data:
        raise InputError("object_type requires ifc_class")
    solid_intersections = data.get("solid_intersections", False)
    if not isinstance(solid_intersections, bool):
        raise InputError("solid_intersections must be a boolean")
    inventory = _inventory_expectation(data["inventory"]) if "inventory" in data else None
    path = text(data["ifc_path"], "ifc_path")
    evidence = text(data["evidence"], "evidence")
    tolerance = number(data["overlap_tolerance_mm"], "overlap_tolerance_mm", allow_zero=True) / 1000
    ids = None
    if "product_ids" in data:
        ids = [text(value, "product_ids item") for value in sequence(data["product_ids"], "product_ids")]
        if not 2 <= len(ids) <= 300 or len(ids) != len(set(ids)):
            raise InputError("product_ids must contain 2 to 300 distinct IFC GlobalIds")
    model = _read_ifc4(source)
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
        minimum = 0 if inventory is not None else 2
        if not minimum <= len(selected) <= 300:
            raise InputError(f"ifc_class selection must contain {minimum} to 300 products")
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
        intersections = []
        try:
            if len(shapes) >= 2:
                tree = ifcopenshell.geom.tree()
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
        by_id = {product["id"]: product for product in products}
        for hit in intersections:
            if hit["first"] not in by_id or hit["second"] not in by_id:
                raise InputError("IFC intersection screening returned an unselected product")
            first, second = by_id[hit["first"]], by_id[hit["second"]]
            overlap = [min(first["bounds_max_m"][axis], second["bounds_max_m"][axis])
                       - max(first["bounds_min_m"][axis], second["bounds_min_m"][axis])
                       for axis in range(3)]
            hit["tessellated_bounds_overlap_mm"] = [value * 1000 for value in overlap]
            hit["tessellated_bounds_exceed_tolerance"] = all(value > tolerance for value in overlap)
    return {
        "status": "partial", "source_path": path, "source_sha256": hashlib.sha256(source).hexdigest(),
        "evidence": evidence, "overlap_tolerance_mm": tolerance * 1000,
        "schema_issue_count": len(logger.statements),
        "schema_issues": [str(issue["message"]) for issue in logger.statements],
        "products": products, "candidate_pairs": candidates, "solid_intersections": intersections,
        "inventory": _review_inventory(inventory, products) if inventory is not None else None,
        "limitations": (
            "Uses tessellated world-coordinate axis-aligned bounding boxes of only the selected "
            "products. Overlapping boxes are possible clashes, not proof of solid intersection; "
            "touching boxes and overlaps at or below tolerance are excluded. "
            "Optional intersections are reported by IfcOpenShell's geometry engine with the supplied "
            "tolerance, not an independent proof of exact solid geometry or task-specific clash rules. "
            "Each engine hit includes signed tessellated-bounds overlaps; a bounds discrepancy requires "
            "review and does not invalidate or remove the engine result. "
            "IFC schema validation does not establish the task-specific modelling contract, correct geometry, connectivity, "
            "code compliance, or completeness of the selected products. Inventory compares only caller-supplied counts "
            "and world-axis bounding dimensions; rotated or non-box geometry can produce misleading dimensions. "
            "Row screening uses bounding-box centres and caller-supplied plan regions; it does not verify "
            "actual row geometry, positions, orientation, evidence or equipment type."
        ),
    }
