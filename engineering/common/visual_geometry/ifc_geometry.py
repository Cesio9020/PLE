"""Review IFC schema, spatial containment and selected product geometry."""

from __future__ import annotations

import hashlib
import math
import re
from threading import Lock
from typing import Any

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.unit
import ifcopenshell.validate
import numpy as np
import shapely

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

DEFAULT_EXCLUDE_CLASSES = ("IfcOpeningElement", "IfcFeatureElementSubtraction", "IfcSpace")
DEFAULT_MAX_PRODUCTS = 2000
HARD_MAX_PRODUCTS = 5000
MAX_REPORTED_PAIRS = 5000
PLACEHOLDER_RE = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]{1,40}\}")
# OpenCASCADE / IfcOpenShell geometry tessellation & BVH trees are not thread-safe.
IFC_GEOM_LOCK = Lock()


def _read_ifc(source: bytes, *, require_ifc4: bool = True) -> ifcopenshell.file:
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
    if model is None:
        raise InputError("IFC parsing failed")
    if require_ifc4 and model.schema != "IFC4":
        raise InputError("IFC must be a readable IFC4 model")
    return model


def _read_ifc4(source: bytes) -> ifcopenshell.file:
    return _read_ifc(source, require_ifc4=True)


def _length_unit(model: ifcopenshell.file) -> str:
    try:
        unit = ifcopenshell.util.unit.get_project_unit(model, "LENGTHUNIT")
    except (AttributeError, IndexError, RuntimeError, ValueError):
        return "unspecified"
    if unit is None:
        return "unspecified"
    prefix = getattr(unit, "Prefix", None) or ""
    name = getattr(unit, "Name", None) or unit.is_a()
    return f"{prefix}{name}".lower()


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


def _geometry_summary(model: ifcopenshell.file) -> dict[str, Any]:
    """Count leaf physical elements and buildings with or without geometric representations."""
    def _is_decomposed_assembly(el: Any) -> bool:
        rels = getattr(el, "IsDecomposedBy", None) or ()
        return any(getattr(rel, "RelatedObjects", None) for rel in rels)

    physical = [
        el for el in model.by_type("IfcElement")
        if not el.is_a("IfcOpeningElement")
        and not el.is_a("IfcFeatureElementSubtraction")
        and not el.is_a("IfcVirtualElement")
        and not _is_decomposed_assembly(el)
    ]
    missing_elements = [el.GlobalId or f"#{el.id()}" for el in physical if el.Representation is None]
    buildings = list(model.by_type("IfcBuilding"))
    missing_buildings = [b.GlobalId or f"#{b.id()}" for b in buildings if b.Representation is None]
    return {
        "element_count": len(physical),
        "elements_without_representation": len(missing_elements),
        "missing_representation_ids": missing_elements[:50],
        "building_count": len(buildings),
        "buildings_without_representation": len(missing_buildings),
        "missing_building_representation_ids": missing_buildings[:50],
    }


def _placeholder_names(model: ifcopenshell.file) -> tuple[int, list[dict[str, str]]]:
    """Find uninterpolated format placeholders like '{b_id_str}' in IFC names or string properties."""
    hits: list[dict[str, str]] = []
    total = 0

    def check(entity_label: str, field: str, value: Any) -> None:
        nonlocal total
        if isinstance(value, str) and PLACEHOLDER_RE.search(value):
            total += 1
            if len(hits) < 50:
                hits.append({"entity": entity_label, "field": field, "value": value[:120]})

    for root in model.by_type("IfcRoot"):
        label = root.GlobalId or f"#{root.id()}"
        for attr in ("Name", "Description", "ObjectType", "Tag"):
            check(label, attr, getattr(root, attr, None))
    for prop in model.by_type("IfcPropertySingleValue"):
        label = f"#{prop.id()}"
        check(label, "Name", getattr(prop, "Name", None))
        nominal = getattr(prop, "NominalValue", None)
        if nominal is not None:
            check(label, "NominalValue", getattr(nominal, "wrappedValue", None))
    return total, hits


def review_ifc_schema(data: object, source: bytes) -> dict[str, Any]:
    """Validate an IFC4 (or IFC2x3 with allow_ifc2x3: true) file without requiring a geometry selection."""
    data = mapping(data, "input")
    check_keys(data, {"ifc_path", "evidence"}, {"ifc_path", "evidence", "allow_ifc2x3"}, "input")
    path = text(data["ifc_path"], "ifc_path")
    evidence = text(data["evidence"], "evidence")
    allow_ifc2x3 = data.get("allow_ifc2x3", False)
    if not isinstance(allow_ifc2x3, bool):
        raise InputError("allow_ifc2x3 must be a boolean")
    model = _read_ifc(source, require_ifc4=not allow_ifc2x3)
    logger = ifcopenshell.validate.json_logger()
    schema_validation_skipped = model.schema != "IFC4"
    if not schema_validation_skipped:
        ifcopenshell.validate.validate(model, logger, express_rules=True)
    placeholder_count, placeholder_hits = _placeholder_names(model)
    return {
        "status": "partial",
        "source_path": path,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "evidence": evidence,
        "schema": str(model.schema),
        "schema_validation_skipped": schema_validation_skipped,
        "length_unit": _length_unit(model),
        "schema_issue_count": len(logger.statements),
        "schema_issues": [
            f"{issue.get('attribute') or issue.get('type', 'schema')}: {issue['message']}"
            for issue in logger.statements[:100]
        ],
        "schema_issues_truncated": len(logger.statements) > 100,
        "spatial_containment": _spatial_containment(model),
        "geometry_summary": _geometry_summary(model),
        "placeholder_name_count": placeholder_count,
        "placeholder_names": placeholder_hits,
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
            if not matches and "obb_dimensions_m" in product:
                obb_mm = [d * 1000 for d in product["obb_dimensions_m"]]
                obb_observed = sorted(obb_mm[:2]) + obb_mm[2:]
                for size in sizes:
                    expected = sorted(size["dimensions_mm"][:2]) + size["dimensions_mm"][2:]
                    if all(abs(a - b) <= expectation["size_tolerance_mm"] for a, b in zip(obb_observed, expected)):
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


def _select_group(model: ifcopenshell.file, spec: object, label: str, max_products: int) -> tuple[list[str], int]:
    """Resolve a set_a / set_b selector into distinct GlobalIds and a truncated count."""
    item = mapping(spec, label)
    allowed = {"ifc_class", "ifc_classes", "product_ids", "object_type", "exclude_classes", "all_products"}
    check_keys(item, set(), allowed, label)
    modes = sum(key in item for key in ("ifc_class", "ifc_classes", "product_ids", "all_products"))
    if modes != 1:
        raise InputError(f"{label} requires exactly one of ifc_class, ifc_classes, product_ids or all_products")
    if "object_type" in item and "ifc_class" not in item and "ifc_classes" not in item:
        raise InputError(f"{label}.object_type requires ifc_class or ifc_classes")
    exclude = list(DEFAULT_EXCLUDE_CLASSES)
    if "exclude_classes" in item:
        exclude = [text(v, f"{label}.exclude_classes item") for v in sequence(item["exclude_classes"], f"{label}.exclude_classes")]
    if "product_ids" in item:
        ids = [text(v, f"{label}.product_ids item") for v in sequence(item["product_ids"], f"{label}.product_ids")]
        if not 1 <= len(ids) <= max_products or len(ids) != len(set(ids)):
            raise InputError(f"{label}.product_ids must contain 1 to {max_products} distinct IFC GlobalIds")
        return ids, 0
    if "all_products" in item:
        if item["all_products"] is not True:
            raise InputError(f"{label}.all_products must be true")
        selected = [
            p for p in model.by_type("IfcProduct")
            if p.Representation is not None and not any(p.is_a(cls) for cls in exclude)
        ]
    else:
        classes = (
            [text(item["ifc_class"], f"{label}.ifc_class")]
            if "ifc_class" in item
            else [text(v, f"{label}.ifc_classes item") for v in sequence(item["ifc_classes"], f"{label}.ifc_classes")]
        )
        if not classes:
            raise InputError(f"{label}.ifc_classes must not be empty")
        seen_steps: set[int] = set()
        selected = []
        for cls in classes:
            try:
                found = model.by_type(cls)
            except RuntimeError as exc:
                raise InputError(f"unknown IFC class: {cls}") from exc
            for prod in found:
                if not prod.is_a("IfcProduct"):
                    raise InputError(f"{label} class must select IFC products: {cls}")
                if prod.id() not in seen_steps:
                    seen_steps.add(prod.id())
                    selected.append(prod)
        if "object_type" in item:
            obj_type = text(item["object_type"], f"{label}.object_type")
            selected = [p for p in selected if p.ObjectType == obj_type]
        if "exclude_classes" in item:
            selected = [p for p in selected if not any(p.is_a(cls) for cls in exclude)]
    truncated = max(0, len(selected) - max_products)
    selected = selected[:max_products]
    ids = [p.GlobalId for p in selected]
    if any(not isinstance(gid, str) or not gid for gid in ids) or len(set(ids)) != len(ids):
        raise InputError(f"{label} selected products must have distinct nonempty IFC GlobalIds")
    return ids, truncated


def _plan_obb(vertices: Any, lo: list[float], hi: list[float]) -> tuple[list[float], float]:
    """Compute intrinsic plan-oriented bounding box [length_m, width_m, height_m] and yaw angle in [0, 180) deg."""
    z_span = max(0.0, hi[2] - lo[2])
    pts = np.unique(np.round(np.asarray(vertices, dtype=float).reshape(-1, 3)[:, :2], 6), axis=0)
    if len(pts) < 2:
        return [round(hi[0] - lo[0], 6), round(hi[1] - lo[1], 6), round(z_span, 6)], 0.0
    with np.errstate(divide="ignore", invalid="ignore"):
        mrr = shapely.MultiPoint(pts).minimum_rotated_rectangle
    if isinstance(mrr, shapely.Polygon):
        coords = list(mrr.exterior.coords)
        if len(coords) >= 4:
            dx0, dy0 = coords[1][0] - coords[0][0], coords[1][1] - coords[0][1]
            dx1, dy1 = coords[2][0] - coords[1][0], coords[2][1] - coords[1][1]
            len0, len1 = math.hypot(dx0, dy0), math.hypot(dx1, dy1)
            if len0 >= len1:
                major, minor, mdx, mdy = len0, len1, dx0, dy0
            else:
                major, minor, mdx, mdy = len1, len0, dx1, dy1
            yaw = (math.degrees(math.atan2(mdy, mdx)) % 180.0) if major > 1e-9 else 0.0
            if yaw >= 179.995:
                yaw = 0.0
            return [round(major, 6), round(minor, 6), round(z_span, 6)], round(yaw, 2)
    if isinstance(mrr, shapely.LineString):
        coords = list(mrr.coords)
        dx, dy = coords[-1][0] - coords[0][0], coords[-1][1] - coords[0][1]
        major = math.hypot(dx, dy)
        yaw = (math.degrees(math.atan2(dy, dx)) % 180.0) if major > 1e-9 else 0.0
        return [round(major, 6), 0.0, round(z_span, 6)], round(yaw, 2)
    return [round(hi[0] - lo[0], 6), round(hi[1] - lo[1], 6), round(z_span, 6)], 0.0


def _sweep_aabb_pairs(
    products_a: list[dict[str, Any]],
    products_b: list[dict[str, Any]] | None,
    tolerance: float,
) -> tuple[list[dict[str, Any]], int]:
    """Return overlapping AABB pairs using X-axis sweep-and-prune, capped at MAX_REPORTED_PAIRS."""
    candidates: list[dict[str, Any]] = []
    total = 0
    if products_b is None:
        ordered = sorted(products_a, key=lambda p: p["bounds_min_m"][0])
        for i, first in enumerate(ordered):
            f_max_x = first["bounds_max_m"][0]
            for j in range(i + 1, len(ordered)):
                second = ordered[j]
                if second["bounds_min_m"][0] >= f_max_x - tolerance:
                    break
                overlap = [
                    min(first["bounds_max_m"][axis], second["bounds_max_m"][axis])
                    - max(first["bounds_min_m"][axis], second["bounds_min_m"][axis])
                    for axis in range(3)
                ]
                if all(value > tolerance for value in overlap):
                    total += 1
                    if len(candidates) < MAX_REPORTED_PAIRS:
                        candidates.append({
                            "first": first["id"], "second": second["id"],
                            "bounds_overlap_mm": [value * 1000 for value in overlap],
                        })
        return candidates, total

    ordered_b = sorted(products_b, key=lambda p: p["bounds_min_m"][0])
    seen_pairs: set[tuple[str, str]] = set()
    for first in products_a:
        f_min_x, f_max_x = first["bounds_min_m"][0], first["bounds_max_m"][0]
        for second in ordered_b:
            if second["bounds_min_m"][0] >= f_max_x - tolerance:
                break
            if second["bounds_max_m"][0] <= f_min_x + tolerance or second["id"] == first["id"]:
                continue
            pair_key = (first["id"], second["id"]) if first["id"] < second["id"] else (second["id"], first["id"])
            if pair_key in seen_pairs:
                continue
            overlap = [
                min(first["bounds_max_m"][axis], second["bounds_max_m"][axis])
                - max(first["bounds_min_m"][axis], second["bounds_min_m"][axis])
                for axis in range(3)
            ]
            if all(value > tolerance for value in overlap):
                seen_pairs.add(pair_key)
                total += 1
                if len(candidates) < MAX_REPORTED_PAIRS:
                    candidates.append({
                        "first": first["id"], "second": second["id"],
                        "bounds_overlap_mm": [value * 1000 for value in overlap],
                    })
    return candidates, total


def check_ifc_geometry_candidates(data: object, source: bytes) -> dict[str, Any]:
    """Screen selected product bounds and optionally report geometry-engine intersections."""
    data = mapping(data, "input")
    keys = {"ifc_path", "overlap_tolerance_mm", "evidence"}
    optional = {
        "product_ids", "ifc_class", "object_type", "solid_intersections", "check_touching",
        "min_clearance_mm", "inventory", "all_products", "exclude_classes", "set_a", "set_b",
        "max_products", "skip_unrenderable", "allow_ifc2x3",
    }
    check_keys(data, keys, keys | optional, "input")
    has_sets = "set_a" in data or "set_b" in data
    if has_sets and ("set_a" not in data or "set_b" not in data):
        raise InputError("set_a and set_b must be supplied together")
    has_all = "all_products" in data
    if has_all and data["all_products"] is not True:
        raise InputError("all_products must be true when provided")
    mode_count = sum([
        "product_ids" in data,
        "ifc_class" in data,
        has_all,
        has_sets,
    ])
    if mode_count != 1:
        raise InputError("provide exactly one of product_ids, ifc_class, all_products or set_a+set_b")
    if "object_type" in data and "ifc_class" not in data:
        raise InputError("object_type requires ifc_class")
    if "exclude_classes" in data and not has_all:
        raise InputError("exclude_classes requires all_products")
    if "inventory" in data and (has_all or has_sets):
        raise InputError("inventory requires product_ids or ifc_class")
    solid_intersections = data.get("solid_intersections", False)
    if not isinstance(solid_intersections, bool):
        raise InputError("solid_intersections must be a boolean")
    check_touching = data.get("check_touching", False)
    if not isinstance(check_touching, bool):
        raise InputError("check_touching must be a boolean")
    min_clearance_mm = (
        number(data["min_clearance_mm"], "min_clearance_mm", allow_zero=False)
        if "min_clearance_mm" in data else None
    )
    min_clearance_m = (min_clearance_mm / 1000) if min_clearance_mm is not None else None
    need_tree = solid_intersections or check_touching or (min_clearance_m is not None)
    broad_mode = has_all or has_sets
    allow_ifc2x3 = data.get("allow_ifc2x3", broad_mode)
    if not isinstance(allow_ifc2x3, bool):
        raise InputError("allow_ifc2x3 must be a boolean")
    skip_unrenderable = data.get("skip_unrenderable", broad_mode)
    if not isinstance(skip_unrenderable, bool):
        raise InputError("skip_unrenderable must be a boolean")
    max_products = data.get("max_products", DEFAULT_MAX_PRODUCTS)
    if isinstance(max_products, bool) or not isinstance(max_products, int) or not 1 <= max_products <= HARD_MAX_PRODUCTS:
        raise InputError(f"max_products must be an integer from 1 to {HARD_MAX_PRODUCTS}")
    inventory = _inventory_expectation(data["inventory"]) if "inventory" in data else None
    path = text(data["ifc_path"], "ifc_path")
    evidence = text(data["evidence"], "evidence")
    tolerance = number(data["overlap_tolerance_mm"], "overlap_tolerance_mm", allow_zero=True) / 1000
    model = _read_ifc(source, require_ifc4=not allow_ifc2x3)

    ids_a: list[str] = []
    ids_b: list[str] | None = None
    truncated_product_count = 0
    if "product_ids" in data:
        ids_a = [text(value, "product_ids item") for value in sequence(data["product_ids"], "product_ids")]
        if not 2 <= len(ids_a) <= 300 or len(ids_a) != len(set(ids_a)):
            raise InputError("product_ids must contain 2 to 300 distinct IFC GlobalIds")
    elif "ifc_class" in data:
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
        ids_a = [item.GlobalId for item in selected]
        if any(not isinstance(identifier, str) or not identifier for identifier in ids_a) or len(set(ids_a)) != len(ids_a):
            raise InputError("selected products must have distinct nonempty IFC GlobalIds")
    elif has_all:
        exclude = list(DEFAULT_EXCLUDE_CLASSES)
        if "exclude_classes" in data:
            exclude = [text(v, "exclude_classes item") for v in sequence(data["exclude_classes"], "exclude_classes")]
        selected = [
            p for p in model.by_type("IfcProduct")
            if p.Representation is not None and not any(p.is_a(cls) for cls in exclude)
        ]
        truncated_product_count = max(0, len(selected) - max_products)
        selected = selected[:max_products]
        ids_a = [item.GlobalId for item in selected]
        if any(not isinstance(identifier, str) or not identifier for identifier in ids_a) or len(set(ids_a)) != len(ids_a):
            raise InputError("selected products must have distinct nonempty IFC GlobalIds")
    else:
        ids_a, trunc_a = _select_group(model, data["set_a"], "set_a", max_products)
        ids_b, trunc_b = _select_group(model, data["set_b"], "set_b", max_products)
        truncated_product_count = trunc_a + trunc_b

    logger = ifcopenshell.validate.json_logger()
    schema_validation_skipped = model.schema != "IFC4"
    if not schema_validation_skipped:
        ifcopenshell.validate.validate(model, logger, express_rules=True)
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)

    all_ids = list(dict.fromkeys(ids_a + (ids_b or [])))
    products_by_id: dict[str, dict[str, Any]] = {}
    entities_by_id: dict[str, Any] = {}
    shapes: list[Any] = []
    unscreened: list[dict[str, str]] = []
    with IFC_GEOM_LOCK:
        for identifier in all_ids:
            try:
                product = model.by_guid(identifier)
            except RuntimeError as exc:
                if skip_unrenderable:
                    unscreened.append({"id": identifier, "reason": f"product lookup failed: {exc}"})
                    continue
                raise InputError(f"IFC product not found: {identifier}") from exc
            if product is None or not product.is_a("IfcProduct") or product.Representation is None:
                if skip_unrenderable:
                    unscreened.append({"id": identifier, "reason": "missing geometric representation"})
                    continue
                raise InputError(f"IFC product has no geometric representation: {identifier}")
            try:
                shape = ifcopenshell.geom.create_shape(settings, product)
            except RuntimeError as exc:
                if skip_unrenderable:
                    unscreened.append({"id": identifier, "reason": f"geometry failed: {exc}"})
                    continue
                raise InputError(f"IFC geometry failed for {identifier}: {exc}") from exc
            vertices = shape.geometry.verts
            if not vertices or len(vertices) % 3 or not all(math.isfinite(value) for value in vertices):
                if skip_unrenderable:
                    unscreened.append({"id": identifier, "reason": "empty or invalid vertices"})
                    continue
                raise InputError(f"IFC geometry has invalid vertices: {identifier}")
            lo = [min(vertices[i::3]) for i in range(3)]
            hi = [max(vertices[i::3]) for i in range(3)]
            obb_dims, yaw_deg = _plan_obb(vertices, lo, hi)
            products_by_id[identifier] = {
                "id": identifier, "ifc_class": product.is_a(), "name": product.Name or "",
                "bounds_min_m": lo, "bounds_max_m": hi,
                "obb_dimensions_m": obb_dims, "plan_rotation_deg": yaw_deg,
            }
            if need_tree:
                entities_by_id[identifier] = product
                shapes.append(shape)

    products = list(products_by_id.values())
    products_a = [products_by_id[gid] for gid in ids_a if gid in products_by_id]
    products_b = [products_by_id[gid] for gid in ids_b if gid in products_by_id] if ids_b is not None else None
    candidates, candidate_total = _sweep_aabb_pairs(products_a, products_b, tolerance)

    def _bounds_overlap_mm(first: dict[str, Any], second: dict[str, Any]) -> list[float]:
        return [
            (min(first["bounds_max_m"][axis], second["bounds_max_m"][axis])
             - max(first["bounds_min_m"][axis], second["bounds_min_m"][axis])) * 1000
            for axis in range(3)
        ]

    intersections = None
    intersection_total = 0
    intersection_keys: set[frozenset[str]] = set()
    collision_pairs: dict[frozenset[str], tuple[str, str]] = {}
    touching_contacts = None
    touching_total = 0
    clearance_violations = None
    clearance_total = 0

    with IFC_GEOM_LOCK:
        tree = None
        entities_a: list[Any] = []
        entities_b: list[Any] = []
        if need_tree:
            entities_a = [entities_by_id[gid] for gid in ids_a if gid in entities_by_id]
            entities_b = (
                [entities_by_id[gid] for gid in ids_b if gid in entities_by_id]
                if ids_b is not None
                else entities_a
            )
            enough = (len(entities_a) >= 1 and len(entities_b) >= 1) if ids_b is not None else len(entities_a) >= 2
            if enough and shapes:
                try:
                    tree = ifcopenshell.geom.tree()
                    for shape in shapes:
                        tree.add_element(shape)
                except RuntimeError as exc:
                    raise InputError(f"IFC geometry-engine tree setup failed: {exc}") from exc

        if solid_intersections:
            intersections = []
            all_intersections: list[tuple[str, str, float, int]] = []
            if tree is not None:
                try:
                    clashes = tree.clash_intersection_many(entities_a, entities_b, tolerance, True)
                except RuntimeError as exc:
                    raise InputError(f"IFC intersection screening failed: {exc}") from exc
                for clash in clashes:
                    a_id = ifcopenshell.entity_instance(clash.a).GlobalId
                    b_id = ifcopenshell.entity_instance(clash.b).GlobalId
                    penetration_mm = clash.distance * 1000
                    if not math.isfinite(penetration_mm):
                        raise InputError("IFC intersection screening returned non-finite penetration")
                    if a_id not in products_by_id or b_id not in products_by_id:
                        raise InputError("IFC intersection screening returned an unselected product")
                    if a_id == b_id:
                        continue
                    all_intersections.append((a_id, b_id, penetration_mm, clash.clash_type))
                    intersection_keys.add(frozenset((a_id, b_id)))
                intersection_total = len(all_intersections)
                for a_id, b_id, penetration_mm, clash_type in all_intersections[:MAX_REPORTED_PAIRS]:
                    first, second = products_by_id[a_id], products_by_id[b_id]
                    overlap_mm = _bounds_overlap_mm(first, second)
                    intersections.append({
                        "first": a_id,
                        "first_class": first["ifc_class"],
                        "first_name": first["name"],
                        "second": b_id,
                        "second_class": second["ifc_class"],
                        "second_name": second["name"],
                        "reported_penetration_mm": penetration_mm,
                        "clash_type": clash_type,
                        "tessellated_bounds_overlap_mm": overlap_mm,
                        "tessellated_bounds_exceed_tolerance": all(value > tolerance * 1000 for value in overlap_mm),
                    })

        if tree is not None and (check_touching or min_clearance_m is not None):
            try:
                col_hits = tree.clash_collision_many(entities_a, entities_b, True)
            except RuntimeError as exc:
                raise InputError(f"IFC touching/collision screening failed: {exc}") from exc
            for clash in col_hits:
                a_id = ifcopenshell.entity_instance(clash.a).GlobalId
                b_id = ifcopenshell.entity_instance(clash.b).GlobalId
                if a_id not in products_by_id or b_id not in products_by_id:
                    raise InputError("IFC collision screening returned an unselected product")
                if a_id == b_id:
                    continue
                collision_pairs.setdefault(frozenset((a_id, b_id)), (a_id, b_id))

        if check_touching:
            touching_map: dict[frozenset[str], tuple[str, str, float]] = {}
            if tree is not None:
                try:
                    near_hits = tree.clash_clearance_many(entities_a, entities_b, 1e-5, True)
                except RuntimeError as exc:
                    raise InputError(f"IFC touching screening failed: {exc}") from exc
                for clash in near_hits:
                    a_id = ifcopenshell.entity_instance(clash.a).GlobalId
                    b_id = ifcopenshell.entity_instance(clash.b).GlobalId
                    dist_mm = clash.distance * 1000
                    if not math.isfinite(dist_mm):
                        raise InputError("IFC touching screening returned non-finite distance")
                    if a_id not in products_by_id or b_id not in products_by_id:
                        raise InputError("IFC touching screening returned an unselected product")
                    if a_id == b_id:
                        continue
                    pair_key = frozenset((a_id, b_id))
                    if pair_key not in intersection_keys:
                        touching_map.setdefault(pair_key, (a_id, b_id, dist_mm))
                for pair_key, (a_id, b_id) in collision_pairs.items():
                    if pair_key not in intersection_keys:
                        touching_map.setdefault(pair_key, (a_id, b_id, 0.0))
            touching_rows = []
            for pair_key, (a_id, b_id, dist_mm) in touching_map.items():
                first, second = products_by_id[a_id], products_by_id[b_id]
                overlap_mm = _bounds_overlap_mm(first, second)
                min_ovl = min(overlap_mm)
                touching_rows.append({
                    "first": a_id,
                    "first_class": first["ifc_class"],
                    "first_name": first["name"],
                    "second": b_id,
                    "second_class": second["ifc_class"],
                    "second_name": second["name"],
                    "reported_distance_mm": 0.0 if pair_key in collision_pairs else round(dist_mm, 4),
                    "tessellated_bounds_overlap_mm": [round(value, 4) for value in overlap_mm],
                    "min_axis_overlap_mm": round(min_ovl, 4),
                    "contact_kind": (
                        "sub_tolerance_overlap"
                        if (pair_key in collision_pairs and min_ovl > 0.01)
                        else "touching_or_near_zero"
                    ),
                })
            touching_rows.sort(
                key=lambda row: (-row["min_axis_overlap_mm"], row["first_class"], row["second_class"], row["first"], row["second"])
            )
            touching_total = len(touching_rows)
            touching_contacts = touching_rows[:MAX_REPORTED_PAIRS]

        if min_clearance_m is not None:
            clearance_map: dict[frozenset[str], tuple[str, str, float]] = {}
            if tree is not None:
                try:
                    clear_hits = tree.clash_clearance_many(entities_a, entities_b, min_clearance_m, True)
                except RuntimeError as exc:
                    raise InputError(f"IFC clearance screening failed: {exc}") from exc
                for clash in clear_hits:
                    a_id = ifcopenshell.entity_instance(clash.a).GlobalId
                    b_id = ifcopenshell.entity_instance(clash.b).GlobalId
                    dist_mm = clash.distance * 1000
                    if not math.isfinite(dist_mm):
                        raise InputError("IFC clearance screening returned non-finite distance")
                    if a_id not in products_by_id or b_id not in products_by_id:
                        raise InputError("IFC clearance screening returned an unselected product")
                    if a_id == b_id:
                        continue
                    pair_key = frozenset((a_id, b_id))
                    if pair_key not in intersection_keys:
                        clearance_map.setdefault(pair_key, (a_id, b_id, dist_mm))
                for pair_key, (a_id, b_id) in collision_pairs.items():
                    if pair_key not in intersection_keys:
                        clearance_map[pair_key] = (a_id, b_id, 0.0)
            clearance_rows = []
            for pair_key, (a_id, b_id, dist_mm) in clearance_map.items():
                first, second = products_by_id[a_id], products_by_id[b_id]
                overlap_mm = _bounds_overlap_mm(first, second)
                min_ovl = min(overlap_mm)
                in_contact = (pair_key in collision_pairs) or (dist_mm <= 0.01)
                clearance_rows.append({
                    "first": a_id,
                    "first_class": first["ifc_class"],
                    "first_name": first["name"],
                    "second": b_id,
                    "second_class": second["ifc_class"],
                    "second_name": second["name"],
                    "clearance_mm": 0.0 if in_contact else round(dist_mm, 4),
                    "touching_or_overlapping": in_contact,
                    "tessellated_bounds_overlap_mm": [round(value, 4) for value in overlap_mm],
                    "min_axis_overlap_mm": round(min_ovl, 4),
                })
            clearance_rows.sort(
                key=lambda row: (row["clearance_mm"], -row["min_axis_overlap_mm"], row["first_class"], row["second_class"], row["first"], row["second"])
            )
            clearance_total = len(clearance_rows)
            clearance_violations = clearance_rows[:MAX_REPORTED_PAIRS]

    enclosed_aabb: list[dict[str, Any]] = []
    if solid_intersections and intersections is not None:
        for pair in candidates:
            if frozenset((pair["first"], pair["second"])) in intersection_keys:
                continue
            a, b = products_by_id[pair["first"]], products_by_id[pair["second"]]
            a_in_b = all(a["bounds_min_m"][k] >= b["bounds_min_m"][k] - tolerance and a["bounds_max_m"][k] <= b["bounds_max_m"][k] + tolerance for k in range(3))
            b_in_a = all(b["bounds_min_m"][k] >= a["bounds_min_m"][k] - tolerance and b["bounds_max_m"][k] <= a["bounds_max_m"][k] + tolerance for k in range(3))
            if a_in_b or b_in_a:
                enclosed_aabb.append({**pair, "note": "aabb_enclosed_not_reported_by_engine"})
    return {
        "status": "partial", "source_path": path, "source_sha256": hashlib.sha256(source).hexdigest(),
        "evidence": evidence, "schema": str(model.schema), "length_unit": _length_unit(model),
        "schema_validation_skipped": schema_validation_skipped,
        "overlap_tolerance_mm": tolerance * 1000,
        "schema_issue_count": len(logger.statements),
        "schema_issues": [str(issue["message"]) for issue in logger.statements[:100]],
        "products": products,
        "unscreened_count": len(unscreened),
        "unscreened_products": unscreened[:100],
        "truncated_product_count": truncated_product_count,
        "candidate_pair_count": candidate_total,
        "candidate_pairs_truncated": candidate_total > len(candidates),
        "candidate_pairs": candidates,
        "solid_intersection_count": intersection_total if intersections is not None else None,
        "solid_intersections_truncated": (intersection_total > len(intersections)) if intersections is not None else False,
        "solid_intersections": intersections,
        "enclosed_aabb_candidate_count": len(enclosed_aabb) if solid_intersections else None,
        "enclosed_aabb_candidates": enclosed_aabb[:200] if solid_intersections else None,
        "touching_contact_count": touching_total if check_touching else None,
        "touching_contacts_truncated": (touching_total > len(touching_contacts)) if touching_contacts is not None else False,
        "touching_contacts": touching_contacts,
        "min_clearance_mm": min_clearance_mm,
        "clearance_violation_count": clearance_total if min_clearance_m is not None else None,
        "clearance_violations_truncated": (clearance_total > len(clearance_violations)) if clearance_violations is not None else False,
        "clearance_violations": clearance_violations,
        "inventory": _review_inventory(inventory, products) if inventory is not None else None,
        "limitations": (
            "Uses tessellated world-coordinate axis-aligned bounding boxes of only the selected "
            "products. Overlapping boxes are possible clashes, not proof of solid intersection; "
            "touching boxes and overlaps at or below tolerance are excluded from bounding-box candidates. "
            "Optional solid_intersections, check_touching (0 mm face/edge contacts and sub-tolerance overlaps), "
            "and min_clearance_mm (pairs closer than the requested clearance) use IfcOpenShell's geometry engine "
            "on tessellated meshes and are not independent proofs of exact BRep geometry or task-specific clash rules "
            "(such as exempted same-service butt joints or floor-mounted supports). "
            "Each engine hit includes signed tessellated-bounds overlaps; a bounds discrepancy requires "
            "review and does not invalidate or remove the engine result. "
            "IFC schema validation does not establish the task-specific modelling contract, correct geometry, connectivity, "
            "code compliance, or completeness of the selected products. Inventory compares only caller-supplied counts "
            "and world-axis bounding dimensions; rotated or non-box geometry can produce misleading dimensions. "
            "Row screening uses bounding-box centres and caller-supplied plan regions; it does not verify "
            "actual row geometry, positions, orientation, evidence or equipment type."
        ),
    }
