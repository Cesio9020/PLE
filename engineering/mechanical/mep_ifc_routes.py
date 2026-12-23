"""Screen candidate route networks extracted from selected IFC products."""

from __future__ import annotations

import hashlib
import math
from typing import Any

import ifcopenshell
import numpy as np
import yaml

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text
from engineering.common.visual_geometry.drawing_observations import review_drawing_observations
from engineering.common.visual_geometry.ifc_geometry import _read_ifc4
from engineering.common.visual_geometry.ifc_grid import ifc_grid_intersection
from engineering.common.visual_geometry.ifc_routes import extract_ifc_route_candidates
from engineering.mechanical.mep_routing import _coverage, _parse_rows


def _vector(raw: object, size: int, label: str) -> np.ndarray:
    values = sequence(raw, label)
    if len(values) != size:
        raise InputError(f"{label} must contain {size} coordinates")
    result = np.array([signed_number(value, label) for value in values])
    if np.any(np.abs(result) > 10_000_000):
        raise InputError(f"{label} coordinates must be within 10,000,000")
    return result


def _point_distance(point: np.ndarray, start: np.ndarray, end: np.ndarray) -> float:
    direction = end - start
    squared = float(direction @ direction)
    if squared == 0:
        return float(np.linalg.norm(point - start))
    fraction = min(1.0, max(0.0, float((point - start) @ direction) / squared))
    return float(np.linalg.norm(point - start - fraction * direction))


def _port_axis_review(raw: object, extracted: dict[str, Any], topology: dict[str, Any]) -> dict[str, Any]:
    data = mapping(raw, "port_axis_review")
    fields = {"tolerance_mm", "evidence"}
    check_keys(data, fields, fields, "port_axis_review")
    tolerance = number(data["tolerance_mm"], "port_axis_review.tolerance_mm", allow_zero=True)
    if tolerance > 10_000_000:
        raise InputError("port_axis_review.tolerance_mm must be within 10,000,000 mm")
    evidence = text(data["evidence"], "port_axis_review.evidence")
    by_product: dict[str, list[dict[str, Any]]] = {}
    for segment in extracted["segments"]:
        by_product.setdefault(segment["product_id"], []).append(segment)
    ports_by_owner: dict[str, list[dict[str, Any]]] = {}
    for port in topology["ports"]:
        for owner in port["owner_ids"]:
            ports_by_owner.setdefault(owner, []).append(port)
    unsupported = {item["id"]: item["reason"] for item in extracted["unsupported"]}
    reports = []
    for ident in extracted["selected_product_ids"]:
        segments = by_product.get(ident, [])
        ports = ports_by_owner.get(ident, [])
        if not segments:
            reports.append({"product_id": ident, "status": "inconclusive",
                            "reason": unsupported.get(ident, "route axis unavailable"),
                            "endpoints": [], "ports": [
                                {"id": port["id"], "ownership_ambiguous": port["ownership_ambiguous"],
                                 "position_mm": port["position_mm"], "endpoint_distances_mm": None,
                                 "distance_to_axis_mm": None, "candidate_endpoint_indices": []}
                                for port in ports
                            ]})
            continue
        endpoints = [np.array(segments[0]["start_mm"]), np.array(segments[-1]["end_mm"])]
        closed = float(np.linalg.norm(endpoints[0] - endpoints[1])) <= tolerance
        port_rows = []
        for port in ports:
            if port["position_mm"] is None:
                distances = None
                axis_distance = None
            else:
                point = np.array(port["position_mm"])
                distances = [float(np.linalg.norm(point - endpoint)) for endpoint in endpoints]
                axis_distance = min(_point_distance(point, np.array(segment["start_mm"]),
                                                    np.array(segment["end_mm"])) for segment in segments)
            port_rows.append({
                "id": port["id"], "ownership_ambiguous": port["ownership_ambiguous"],
                "position_mm": port["position_mm"], "endpoint_distances_mm": distances,
                "distance_to_axis_mm": axis_distance,
                "candidate_endpoint_indices": (
                    [index for index, distance in enumerate(distances) if distance <= tolerance]
                    if distances is not None else []
                ),
            })
        endpoint_rows = []
        for index, endpoint in enumerate(endpoints):
            matches = [port["id"] for port in port_rows if index in port["candidate_endpoint_indices"]]
            endpoint_rows.append({"index": index, "position_mm": endpoint.tolist(), "candidate_port_ids": matches})
        unresolved = closed or any(port["ownership_ambiguous"] or port["position_mm"] is None for port in port_rows)
        candidates = [row["candidate_port_ids"] for row in endpoint_rows]
        unique = (all(len(values) == 1 for values in candidates)
                  and candidates[0][0] != candidates[1][0]
                  and all(len(port["candidate_endpoint_indices"]) == 1 for port in port_rows))
        status = "inconclusive" if unresolved else "aligned_candidates" if unique else "review_required"
        reports.append({
            "product_id": ident, "status": status, "closed_or_short_axis": closed,
            "axis_method": segments[0]["method"], "endpoints": endpoint_rows, "ports": port_rows,
        })
    return {
        "tolerance_mm": tolerance, "evidence": evidence, "products": reports,
        "limitations": "Checks selected flow-segment port placements against extracted axis endpoints only. "
        "Midspan taps, extra ports, ambiguous axes, missing geometry and intentionally unported segments require "
        "review, not automatic repair. Inferred body axes may not be flow axes. Alignment is not proof of "
        "a connection, fitting geometry, direction, pressure integrity, insulation or code compliance.",
    }


def _row_coverage(raw: object, segments: list[dict[str, Any]], unsupported: list[dict[str, Any]],
                  topology: dict[str, Any] | None) -> dict[str, Any]:
    data = mapping(raw, "row_coverage")
    keys = {"rows", "reach_mm", "minimum_fraction"}
    check_keys(data, keys, keys, "row_coverage")
    rows = _parse_rows(data["rows"])
    reach = number(data["reach_mm"], "row_coverage.reach_mm", allow_zero=True)
    minimum = number(data["minimum_fraction"], "row_coverage.minimum_fraction", allow_zero=True)
    if reach > 10_000_000 or minimum > 1:
        raise InputError("row_coverage reach must be within 10,000,000 mm and minimum_fraction at most 1")
    planar = []
    skipped = []
    for segment in segments:
        start, end = segment["start_mm"], segment["end_mm"]
        if start[0] != end[0] and start[1] != end[1]:
            skipped.append(segment["id"])
        else:
            planar.append({"id": segment["id"], "product_id": segment["product_id"], "start": start, "end": end})

    reachable_products = None
    if topology is not None and topology["external_gap_screened_reachable_port_ids"] is not None:
        reached = set(topology["external_gap_screened_reachable_port_ids"])
        unambiguous = {port["id"] for port in topology["ports"] if not port["ownership_ambiguous"]}
        reachable_products = {
            product["id"] for product in topology["products"]
            if product["port_ids"] and all(port in reached and port in unambiguous for port in product["port_ids"])
        }
    reachable = ([segment for segment in planar if segment["product_id"] in reachable_products]
                 if reachable_products is not None else None)
    incomplete = bool(unsupported or skipped)
    results = []
    for row in rows:
        covered = _coverage(row, planar, reach)
        reached_covered = _coverage(row, reachable, reach) if reachable is not None else None
        fraction = covered / row["length"]
        reached_fraction = reached_covered / row["length"] if reached_covered is not None else None
        results.append({
            "id": row["id"], "evidence": row["evidence"], "start_mm": row["start"], "end_mm": row["end"],
            "length_mm": row["length"], "extracted_axes_covered_mm": covered,
            "extracted_axes_coverage_fraction": fraction,
            "extracted_axes_meet_fraction": fraction >= minimum if not incomplete else None,
            "gap_screened_axes_covered_mm": reached_covered,
            "gap_screened_axes_coverage_fraction": reached_fraction,
            "gap_screened_axes_meet_fraction": reached_fraction >= minimum
            if reached_fraction is not None and not incomplete else None,
        })
    return {
        "reach_mm": reach, "minimum_fraction": minimum, "rows": results,
        "unsupported_product_ids": [item["id"] for item in unsupported],
        "non_orthogonal_segment_ids": skipped,
        "limitations": (
            "Analytical 2D plan-distance coverage uses only selected, extractable axis candidates and supplied rows; "
            "it ignores elevation, barriers and geometry outside the selection. Gap-screened coverage uses "
            "caller-asserted internal port paths and does not prove a joint, entry location or service delivery. "
            "Inferred axes, row extents, source completeness and applicable criteria are not verified; "
            "neither result establishes compliance."
        ),
    }


def _vertical_envelope(raw: object, extracted: dict[str, Any]) -> dict[str, Any]:
    data = mapping(raw, "vertical_envelope")
    keys = {"lower_z_mm", "upper_z_mm", "tolerance_mm", "evidence"}
    check_keys(data, keys, keys, "vertical_envelope")
    lower = signed_number(data["lower_z_mm"], "vertical_envelope.lower_z_mm")
    upper = signed_number(data["upper_z_mm"], "vertical_envelope.upper_z_mm")
    tolerance = number(data["tolerance_mm"], "vertical_envelope.tolerance_mm", allow_zero=True)
    if lower >= upper or max(abs(lower), abs(upper), tolerance) > 10_000_000:
        raise InputError("vertical_envelope.lower_z_mm must be below upper_z_mm; values must be within 10,000,000 mm")
    evidence = text(data["evidence"], "vertical_envelope.evidence")
    by_id = {segment["product_id"]: segment for segment in extracted["segments"]}
    unsupported = {item["id"]: item["reason"] for item in extracted["unsupported"]}
    products = []
    for ident in extracted["selected_product_ids"]:
        segment = by_id.get(ident)
        minimum = segment["body_bounds_min_mm"] if segment else None
        maximum = segment["body_bounds_max_mm"] if segment else None
        if minimum is None or maximum is None:
            products.append({"product_id": ident, "comparison": "inconclusive",
                             "body_min_z_mm": None, "body_max_z_mm": None,
                             "below_mm": None, "above_mm": None,
                             "reason": unsupported.get(ident, "body bounds unavailable")})
            continue
        below, above = max(0.0, lower - minimum[2]), max(0.0, maximum[2] - upper)
        products.append({"product_id": ident, "comparison": "outside" if max(below, above) > tolerance else "within",
                         "body_min_z_mm": minimum[2], "body_max_z_mm": maximum[2],
                         "below_mm": below, "above_mm": above, "reason": None})
    statuses = {item["comparison"] for item in products}
    comparison = "outside" if "outside" in statuses else "inconclusive" if "inconclusive" in statuses else "within"
    return {
        "lower_z_mm": lower, "upper_z_mm": upper, "tolerance_mm": tolerance,
        "evidence": evidence, "comparison": comparison, "products": products,
        "limitations": (
            "Compares only available selected-product world-aligned body bounds with a caller-supplied vertical "
            "interval in IFC world coordinates. Products with explicit Axis representations and unsupported products "
            "have no body bounds in this extractor and are inconclusive; separate "
            "insulation, omitted products, local obstructions, source interpretation and applicability are not "
            "verified. This does not establish routing, clash, code or design compliance."
        ),
    }


def _segment_distance(p: np.ndarray, q: np.ndarray, r: np.ndarray, s: np.ndarray) -> float:
    distances = [_point_distance(p, r, s), _point_distance(q, r, s),
                 _point_distance(r, p, q), _point_distance(s, p, q)]
    u, v, w = q - p, s - r, p - r
    a, b, c = float(u @ u), float(u @ v), float(v @ v)
    d, e = float(u @ w), float(v @ w)
    denominator = a * c - b * b
    if denominator > 32 * np.finfo(float).eps * a * c:
        first = (b * e - c * d) / denominator
        second = (a * e - b * d) / denominator
        if 0 <= first <= 1 and 0 <= second <= 1:
            distances.append(float(np.linalg.norm(w + first * u - second * v)))
    return min(distances)


def _drawing_entry(raw: object, *, rigid: bool = False, allow_reflection: bool = False) -> dict[str, Any]:
    entry = mapping(raw, "drawing_entry")
    required = {"point", "evidence", "tolerance_mm", "controls", "max_control_residual_mm"}
    check_keys(entry, required, required | {"model_elevation_mm", "elevation_evidence"}, "drawing_entry")
    if ("model_elevation_mm" in entry) != ("elevation_evidence" in entry):
        raise InputError("drawing_entry model_elevation_mm and elevation_evidence must be supplied together")
    point = _vector(entry["point"], 2, "drawing_entry.point")
    tolerance = number(entry["tolerance_mm"], "drawing_entry.tolerance_mm", allow_zero=True)
    limit = number(entry["max_control_residual_mm"], "drawing_entry.max_control_residual_mm", allow_zero=True)
    if max(tolerance, limit) > 10_000_000:
        raise InputError("drawing_entry tolerances must be within 10,000,000 mm")
    controls = sequence(entry["controls"], "drawing_entry.controls")
    if not 3 <= len(controls) <= 30:
        raise InputError("drawing_entry.controls must contain 3 to 30 points")
    drawing, model, records = [], [], []
    for raw_control in controls:
        control = mapping(raw_control, "drawing_entry control")
        fields = {"drawing_point", "model_point_mm", "evidence"}
        check_keys(control, fields, fields, "drawing_entry control")
        source = _vector(control["drawing_point"], 2, "control.drawing_point")
        target = _vector(control["model_point_mm"], 2, "control.model_point_mm")
        drawing.append(source)
        model.append(target)
        records.append({"drawing_point": source.tolist(), "model_point_mm": target.tolist(),
                        "evidence": text(control["evidence"], "control.evidence")})
    drawing_array, model_array = np.array(drawing), np.array(model)
    origin = drawing_array.mean(axis=0)
    centered = drawing_array - origin
    design = np.column_stack((centered, np.ones(len(controls))))
    coefficients, _, rank, _ = np.linalg.lstsq(design, model_array, rcond=None)
    if rank != 3:
        raise InputError("drawing control points must be non-collinear")
    if rigid:
        target_origin = model_array.mean(axis=0)
        u, _, vt = np.linalg.svd(centered.T @ (model_array - target_origin))
        rotation = u @ vt
        if not allow_reflection and np.linalg.det(rotation) < 0:
            u[:, -1] *= -1
            rotation = u @ vt
        coefficients = np.vstack((rotation, target_origin))
    elif np.linalg.matrix_rank(coefficients[:2]) != 2:
        raise InputError("drawing-to-model transform must not collapse an axis")
    predicted = design @ coefficients
    residuals = np.linalg.norm(predicted - model_array, axis=1)
    if float(np.max(residuals)) > limit:
        raise InputError(f"drawing control residual exceeds the supplied {limit:g} mm limit")
    transformed = np.append(point - origin, 1.0) @ coefficients
    for record, residual in zip(records, residuals):
        record["residual_mm"] = float(residual)
    elevation = None
    if "model_elevation_mm" in entry:
        elevation = signed_number(entry["model_elevation_mm"], "drawing_entry.model_elevation_mm")
        if abs(elevation) > 10_000_000:
            raise InputError("drawing_entry.model_elevation_mm is out of range")
    if not np.all(np.isfinite(transformed)) or np.any(np.abs(transformed) > 10_000_000):
        raise InputError("transformed drawing entry is out of range")
    return {
        "drawing_point": point.tolist(), "model_point_mm": transformed.tolist()
        + ([elevation] if elevation is not None else []),
        "evidence": text(entry["evidence"], "drawing_entry.evidence"),
        "elevation_evidence": text(entry["elevation_evidence"], "drawing_entry.elevation_evidence")
        if elevation is not None else None,
        "tolerance_mm": tolerance, "max_control_residual_mm": limit,
        "controls": records, "max_observed_control_residual_mm": float(np.max(residuals)),
        "transform_determinant": float(np.linalg.det(coefficients[:2])),
        "registration": "rigid_2d" if rigid else "affine_2d",
    }


def _drawing_observation_entry(raw: object, observation_source: bytes, image_sources: dict[str, bytes],
                               model: ifcopenshell.file) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    data = mapping(raw, "drawing_observations")
    fields = {"path", "entry", "controls", "tolerance_mm", "max_control_residual_mm", "allow_reflection"}
    check_keys(data, fields, fields | {"elevation"}, "drawing_observations")
    path = text(data["path"], "drawing_observations.path")
    tolerance = number(data["tolerance_mm"], "drawing_observations.tolerance_mm", allow_zero=True)
    residual_limit = number(data["max_control_residual_mm"], "drawing_observations.max_control_residual_mm",
                            allow_zero=True)
    if max(tolerance, residual_limit) > 10_000_000:
        raise InputError("drawing observation tolerances must be within 10,000,000 mm")
    if not isinstance(data["allow_reflection"], bool):
        raise InputError("drawing_observations.allow_reflection must be a boolean")
    try:
        observations = yaml.safe_load(observation_source.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise InputError(f"invalid drawing observations YAML: {exc}") from exc
    report = review_drawing_observations(observations, image_sources)
    by_id = {item["id"]: item for item in report["observations"]}
    comparison_issues: dict[str, list[str]] = {}
    for comparison in report["comparisons"]:
        for ident in comparison["observation_ids"]:
            comparison_issues[ident] = comparison["issues"]
    issues: list[dict[str, Any]] = []
    selected: list[dict[str, Any]] = []

    def issue(role: str, message: str, *, blocks_plan: bool) -> None:
        issues.append({"role": role, "issue": message, "blocks_plan": blocks_plan})

    def resolve(raw_item: object, role: str, *, control: bool = False, elevation: bool = False) -> dict[str, Any]:
        item = mapping(raw_item, f"drawing_observations.{role}")
        common = {"observation_id"}
        geometry = {"point_px", "drawing_point_mm", "coordinate_evidence"}
        model_fields = {"model_evidence"} if control else set()
        if elevation:
            model_fields = {"model_elevation_mm", "model_evidence"}
            geometry = set()
        allowed = common | geometry | model_fields | ({"model_point_mm", "ifc_grid"} if control else set())
        check_keys(item, common | geometry | model_fields, allowed, f"drawing_observations.{role}")
        if control and (("model_point_mm" in item) == ("ifc_grid" in item)):
            raise InputError(f"{role} requires exactly one of model_point_mm or ifc_grid")
        ident = text(item["observation_id"], f"{role}.observation_id")
        if ident not in by_id:
            raise InputError(f"{role} observation not found: {ident}")
        observation = by_id[ident]
        blockers = not elevation
        for problem in observation["issues"] + comparison_issues.get(ident, []):
            issue(role, f"{ident}: {problem}", blocks_plan=blockers)
        record: dict[str, Any] = {
            "role": role, "observation_id": ident, "source_path": observation["source_path"],
            "source_sha256": observation["source_sha256"], "box_px": observation["box_px"],
            "state": observation["state"], "value": observation["value"], "unit": observation["unit"],
            "entity": observation["entity"], "property": observation["property"],
            "location": observation["location"], "unit_basis": observation["unit_basis"],
            "unit_note_box_px": observation["unit_note_box_px"],
        }
        if not elevation:
            for key in ("point_px", "drawing_point_mm"):
                value = item[key]
                if value is None:
                    issue(role, f"{ident}: {key} missing", blocks_plan=True)
                    record[key] = None
                else:
                    record[key] = _vector(value, 2, f"{role}.{key}").tolist()
            point = record["point_px"]
            if point is not None:
                left, top, right, bottom = observation["box_px"]
                if not (left <= point[0] < right and top <= point[1] < bottom):
                    raise InputError(f"{role}.point_px must be inside the observation box")
            value = item["coordinate_evidence"]
            record["coordinate_evidence"] = text(value, f"{role}.coordinate_evidence") if value is not None else None
            if record["coordinate_evidence"] is None:
                issue(role, f"{ident}: coordinate_evidence missing", blocks_plan=True)
        if control or elevation:
            key = "model_elevation_mm" if elevation else "model_point_mm"
            value = item.get(key)
            if control and "ifc_grid" in item:
                try:
                    grid = ifc_grid_intersection(model, item["ifc_grid"])
                    record["ifc_grid"] = grid
                    value = grid["point_mm"]
                except InputError as exc:
                    issue(role, f"{ident}: IFC grid resolution failed: {exc}", blocks_plan=True)
            record[key] = (signed_number(value, f"{role}.{key}") if elevation
                           else _vector(value, 2, f"{role}.{key}").tolist()) if value is not None else None
            evidence = item["model_evidence"]
            record["model_evidence"] = text(evidence, f"{role}.model_evidence") if evidence is not None else None
            if record[key] is None or record["model_evidence"] is None:
                issue(role, f"{ident}: model coordinate or evidence missing", blocks_plan=blockers)
            elif elevation and abs(record[key]) > 10_000_000:
                issue(role, f"{ident}: model elevation is out of range", blocks_plan=False)
        selected.append(record)
        return record

    entry = resolve(data["entry"], "entry")
    raw_controls = sequence(data["controls"], "drawing_observations.controls")
    if len(raw_controls) > 30:
        raise InputError("drawing_observations.controls must contain at most 30 points")
    controls = [resolve(value, f"controls[{index}]", control=True) for index, value in enumerate(raw_controls)]
    if len(controls) < 3:
        issue("controls", "at least three dimensioned controls are required", blocks_plan=True)
    if len({item["observation_id"] for item in controls}) != len(controls):
        raise InputError("drawing control observation IDs must be distinct")
    if any((control["source_path"], control["source_sha256"]) !=
           (entry["source_path"], entry["source_sha256"]) for control in controls):
        issue("controls", "entry and controls must use the same source image", blocks_plan=True)
    elevation = resolve(data["elevation"], "elevation", elevation=True) if "elevation" in data else None
    if elevation is None:
        issue("elevation", "elevation_not_established", blocks_plan=False)
    elif any(problem["role"] == "elevation" for problem in issues):
        issue("elevation", "elevation_not_established", blocks_plan=False)
        elevation = None

    prepared = None
    if not any(problem["blocks_plan"] for problem in issues):
        prepared = {
            "point": entry["drawing_point_mm"], "tolerance_mm": tolerance,
            "max_control_residual_mm": residual_limit,
            "evidence": f"{entry['observation_id']} ({entry['source_path']}): {entry['coordinate_evidence']}",
            "controls": [{
                "drawing_point": control["drawing_point_mm"], "model_point_mm": control["model_point_mm"],
                "evidence": (f"{control['observation_id']} ({control['source_path']}): "
                             f"{control['coordinate_evidence']}; model: {control['model_evidence']}"),
            } for control in controls],
        }
        if elevation is not None:
            prepared["model_elevation_mm"] = elevation["model_elevation_mm"]
            prepared["elevation_evidence"] = (
                f"{elevation['observation_id']} ({elevation['source_path']}): {elevation['model_evidence']}"
            )
    selected_ids = {record["observation_id"] for record in selected}
    comparisons = [comparison for comparison in report["comparisons"]
                   if selected_ids.intersection(comparison["observation_ids"])]
    related_ids = {ident for comparison in comparisons for ident in comparison["observation_ids"]}
    trace = {
        "status": "review_required" if issues else "unverified",
        "observations_path": path, "observations_sha256": hashlib.sha256(observation_source).hexdigest(),
        "allow_reflection": data["allow_reflection"],
        "selected_observations": selected, "matched_comparisons": comparisons,
        "related_observations": [item for item in report["observations"] if item["id"] in related_ids],
        "issues": issues,
        "limitations": "Image hashes and bounds do not verify visual interpretation, source applicability, "
                       "dimension-derived coordinates or model-coordinate evidence. No distances are inferred "
                       "from pixels. Drawing scale, revisions, observation completeness and engineering "
                       "judgment require independent review.",
    }
    return prepared, trace


def review_ifc_mep_routes(data: object, source: bytes, observation_source: bytes | None = None,
                          image_sources: dict[str, bytes] | None = None) -> dict[str, Any]:
    """Screen candidate proximity, not proven physical connectivity."""
    data = mapping(data, "input")
    required = {"ifc_path", "evidence", "connection_tolerance_mm"}
    check_keys(data, required, required | {"ifc_class", "product_ids", "object_type", "drawing_entry",
                                         "drawing_observations", "port_topology", "row_coverage",
                                         "vertical_envelope", "port_axis_review"}, "input")
    if "drawing_entry" in data and "drawing_observations" in data:
        raise InputError("provide drawing_entry or drawing_observations, not both")
    if ("ifc_class" in data) == ("product_ids" in data):
        raise InputError("provide exactly one of ifc_class or product_ids")
    if "object_type" in data and "ifc_class" not in data:
        raise InputError("object_type requires ifc_class")
    path = text(data["ifc_path"], "ifc_path")
    ifc_class = text(data["ifc_class"], "ifc_class") if "ifc_class" in data else None
    product_ids = None
    if "product_ids" in data:
        product_ids = [text(value, "product_ids item") for value in sequence(data["product_ids"], "product_ids")]
        if not 1 <= len(product_ids) <= 300 or len(set(product_ids)) != len(product_ids):
            raise InputError("product_ids must contain 1 to 300 distinct IFC GlobalIds")
    object_type = text(data["object_type"], "object_type") if "object_type" in data else None
    tolerance = number(data["connection_tolerance_mm"], "connection_tolerance_mm", allow_zero=True)
    if tolerance > 10_000_000:
        raise InputError("connection_tolerance_mm must be within 10,000,000 mm")
    evidence = text(data["evidence"], "evidence")
    entry = _drawing_entry(data["drawing_entry"]) if "drawing_entry" in data else None
    drawing_trace = None
    model = _read_ifc4(source)
    if "drawing_observations" in data:
        if observation_source is None or image_sources is None:
            raise InputError("drawing observation YAML and image bytes are required")
        prepared, drawing_trace = _drawing_observation_entry(data["drawing_observations"], observation_source,
                                                              image_sources, model)
        if prepared is not None:
            try:
                entry = _drawing_entry(
                    prepared, rigid=True, allow_reflection=drawing_trace["allow_reflection"],
                )
            except InputError as exc:
                drawing_trace["issues"].append({"role": "registration", "issue": str(exc), "blocks_plan": True})
                drawing_trace["status"] = "review_required"
    extracted = extract_ifc_route_candidates(model, ifc_class, object_type, product_ids)
    port_topology = None
    if "port_topology" in data:
        from engineering.mechanical.ifc_port_topology import review_ifc_port_topology

        port_topology = review_ifc_port_topology(model, extracted["selected_product_ids"], data["port_topology"])
    if "port_axis_review" in data and port_topology is None:
        raise InputError("port_axis_review requires port_topology")
    segments = extracted["segments"]
    points = [(np.array(item["start_mm"]), np.array(item["end_mm"])) for item in segments]
    parent = list(range(len(segments)))
    body_parent = list(range(len(segments)))
    bounds = [
        (np.array(item["body_bounds_min_mm"]), np.array(item["body_bounds_max_mm"]))
        if item["body_bounds_min_mm"] is not None else None
        for item in segments
    ]

    def root(links: list[int], index: int) -> int:
        while links[index] != index:
            links[index] = links[links[index]]
            index = links[index]
        return index

    pairs, pair_count, body_pairs, body_pair_count = [], 0, [], 0
    for i, (start, end) in enumerate(points):
        for j in range(i + 1, len(points)):
            distance = _segment_distance(start, end, *points[j])
            if distance <= tolerance:
                parent[root(parent, j)] = root(parent, i)
                pair_count += 1
                if len(pairs) < 2000:
                    pairs.append({"first": segments[i]["id"], "second": segments[j]["id"],
                                  "distance_mm": distance})
            first, second = bounds[i], bounds[j]
            if first is not None and second is not None:
                gaps = np.maximum(np.maximum(first[0] - second[1], second[0] - first[1]), 0)
                body_distance = float(np.linalg.norm(gaps))
                if body_distance <= tolerance:
                    body_parent[root(body_parent, j)] = root(body_parent, i)
                    body_pair_count += 1
                    if len(body_pairs) < 2000:
                        body_pairs.append({"first": segments[i]["id"], "second": segments[j]["id"],
                                           "bounds_distance_mm": body_distance})
    components: dict[int, list[str]] = {}
    body_components: dict[int, list[str]] = {}
    for index, segment in enumerate(segments):
        components.setdefault(root(parent, index), []).append(segment["id"])
        if bounds[index] is not None:
            body_components.setdefault(root(body_parent, index), []).append(segment["id"])
    entry_report = None
    if entry is not None:
        point = np.array(entry["model_point_mm"])
        dimensions = len(point)
        distances = [_point_distance(point, start[:dimensions], end[:dimensions]) for start, end in points]
        nearby = [index for index, distance in enumerate(distances) if distance <= entry["tolerance_mm"]]
        reachable = {root(parent, index) for index in nearby}
        body_distances = []
        for box in bounds:
            if box is None:
                body_distances.append(None)
            else:
                lo, hi = box
                gaps = np.maximum(np.maximum(lo[:dimensions] - point, point - hi[:dimensions]), 0)
                body_distances.append(float(np.linalg.norm(gaps)))
        available_bodies = [(distance, index) for index, distance in enumerate(body_distances) if distance is not None]
        nearest_body = min(available_bodies) if available_bodies else None
        body_nearby = [index for index, distance in enumerate(body_distances)
                       if distance is not None and distance <= entry["tolerance_mm"]]
        body_reachable = {root(body_parent, index) for index in body_nearby}
        entry_report = {
            **entry, "dimensions_checked": dimensions,
            "nearest_segment": segments[min(range(len(distances)), key=distances.__getitem__)]["id"]
            if distances else None,
            "nearest_distance_mm": min(distances) if distances else None,
            "proximity_candidate_segments": [segments[index]["id"] for index in nearby],
            "candidate_reachable_segments": [segment["id"] for index, segment in enumerate(segments)
                                             if root(parent, index) in reachable],
            "nearest_body_segment": segments[nearest_body[1]]["id"] if nearest_body else None,
            "nearest_body_bounds_distance_mm": nearest_body[0] if nearest_body else None,
            "body_proximity_candidate_segments": [segments[index]["id"] for index in body_nearby],
            "body_candidate_reachable_segments": [segment["id"] for index, segment in enumerate(segments)
                                                  if bounds[index] is not None
                                                  and root(body_parent, index) in body_reachable],
        }
    entry_port_comparison = None
    if port_topology is not None:
        entry_id = port_topology["entry_port_id"]
        if entry_id is None:
            entry_port_comparison = {"status": "unverified", "reason": "no IFC entry port selected"}
        elif entry_report is None:
            entry_port_comparison = {"status": "unverified", "reason": "drawing entry is not established"}
        else:
            port = next(item for item in port_topology["ports"] if item["id"] == entry_id)
            if port["position_mm"] is None:
                entry_port_comparison = {"status": "unverified", "reason": "IFC entry port position unavailable"}
            else:
                dimensions = entry_report["dimensions_checked"]
                distance = float(np.linalg.norm(
                    np.array(port["position_mm"][:dimensions]) - np.array(entry_report["model_point_mm"])
                ))
                entry_port_comparison = {
                    "status": "within_tolerance_candidate" if distance <= entry_report["tolerance_mm"]
                    else "outside_tolerance",
                    "entry_port_id": entry_id, "dimensions_checked": dimensions, "distance_mm": distance,
                    "tolerance_mm": entry_report["tolerance_mm"],
                }
    result = {
        "status": "partial", "source_path": path, "source_sha256": hashlib.sha256(source).hexdigest(),
        "evidence": evidence, "ifc_class": ifc_class, "object_type": object_type, "product_ids": product_ids,
        "connection_tolerance_mm": tolerance, **extracted,
        "proximity_candidate_count": pair_count, "proximity_candidates": pairs,
        "proximity_candidates_truncated": pair_count > len(pairs),
        "candidate_components": list(components.values()),
        "body_proximity_candidate_count": body_pair_count, "body_proximity_candidates": body_pairs,
        "body_proximity_candidates_truncated": body_pair_count > len(body_pairs),
        "body_candidate_components": list(body_components.values()),
        "body_bounds_unavailable_segments": [segment["id"] for index, segment in enumerate(segments)
                                             if bounds[index] is None],
        "drawing_entry": entry_report, "drawing_observation_review": drawing_trace, "port_topology": port_topology,
        "entry_port_comparison": entry_port_comparison,
        "limitations": (
            "Selections and drawing observations are caller-supplied and unverified. Longest dimensions of "
            "rectangular solids and circular extrusion axes are inferred, not IFC-defined flow direction. Proximity is only a "
            "candidate and does not prove a joint, system identity, or connectivity; touching solids may have "
            "separated centerlines, so missing candidates do not prove disconnection. Axis-aligned body "
            "bounds include empty space for rotated solids and are not solid intersections. Unsupported or omitted "
            "products, fittings, ports and terminals are not traced. A 2D entry ignores elevation. Affine "
            "control-point fit does not verify drawing interpretation, revisions or coordinate basis. "
            "IFC schema is not validated. This is not a clash, engineering, completeness or compliance check."
        ),
    }
    if "row_coverage" in data:
        result["row_coverage"] = _row_coverage(data["row_coverage"], segments, extracted["unsupported"],
                                                port_topology)
    if "vertical_envelope" in data:
        result["vertical_envelope"] = _vertical_envelope(data["vertical_envelope"], extracted)
    if "port_axis_review" in data:
        result["port_axis_review"] = _port_axis_review(data["port_axis_review"], extracted, port_topology)
    return result
