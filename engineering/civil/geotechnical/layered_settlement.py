"""Screen rectangular footings using a supplied layered elastic 2:1 model."""

from __future__ import annotations

import math
from typing import Any, TypedDict

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


class _LayerResult(TypedDict):
    top_depth_ft: float
    bottom_depth_ft: float
    modulus_ksf: float
    evidence: str
    integrated_settlement_in: float | None


def _review_piers(value: object, label: str, width: float, length: float,
                  load: float | None, depth: float, missing_inputs: list[str]) -> dict[str, Any]:
    item = mapping(value, label)
    fields = {"pier_count", "pier_diameter_in", "treatment_depth_ft", "stress_concentration_ratio",
              "stiffness_pci", "minimum_area_ratio", "maximum_pier_stress_psf", "evidence"}
    criteria = {"minimum_area_ratio", "maximum_pier_stress_psf"}
    check_keys(item, fields - criteria, fields, label)
    count = item["pier_count"]
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 100000:
        raise InputError(f"{label}.pier_count must be an integer from 1 to 100000")
    diameter = number(item["pier_diameter_in"], f"{label}.pier_diameter_in")
    treatment = number(item["treatment_depth_ft"], f"{label}.treatment_depth_ft")
    if treatment > depth:
        raise InputError(f"{label}.treatment_depth_ft must not exceed the integration depth")
    stress_ratio = number(item["stress_concentration_ratio"], f"{label}.stress_concentration_ratio")
    stiffness = number(item["stiffness_pci"], f"{label}.stiffness_pci")
    minimum_ratio = (number(item["minimum_area_ratio"], f"{label}.minimum_area_ratio", allow_zero=True)
                     if item.get("minimum_area_ratio") is not None else None)
    maximum_stress = (number(item["maximum_pier_stress_psf"], f"{label}.maximum_pier_stress_psf")
                      if item.get("maximum_pier_stress_psf") is not None else None)
    missing_inputs.extend(f"{label}.{field}" for field in sorted(criteria) if item.get(field) is None)
    evidence = text(item["evidence"], f"{label}.evidence")
    if minimum_ratio is not None and minimum_ratio > 1:
        raise InputError(f"{label}.minimum_area_ratio must not exceed 1")
    footing_area = width * length
    pier_area = count * math.pi * (diameter / 24) * (diameter / 24)
    if (not math.isfinite(footing_area) or footing_area <= 0 or
            not math.isfinite(pier_area) or pier_area <= 0 or pier_area > footing_area):
        raise InputError(f"{label}: pier and footing areas must be finite, positive and physically bounded")
    ratio = pier_area / footing_area
    divisor = ratio + (1 - ratio) / stress_ratio
    if not math.isfinite(divisor) or divisor <= 0:
        raise InputError(f"{label}: stress distribution must be finite")
    stress = (load / footing_area) / divisor * 1000 if load is not None else None
    upper = stress / 144 / stiffness if stress is not None else None
    if not all(math.isfinite(value) for value in (stress, upper) if value is not None):
        raise InputError(f"{label}: pier stress and upper settlement must be finite")
    return {
        "evidence": evidence, "pier_count": count, "pier_diameter_in": diameter,
        "treatment_depth_ft": treatment, "stress_concentration_ratio": stress_ratio,
        "stiffness_pci": stiffness, "area_replacement_ratio": ratio,
        "minimum_area_ratio": minimum_ratio, "maximum_pier_stress_psf": maximum_stress,
        "top_of_pier_stress_psf": stress, "upper_zone_settlement_in": upper,
        "lower_zone_settlement_in": None,
        "area_comparison": ("not_evaluated_missing_limit" if minimum_ratio is None else
                            "meets_supplied_minimum" if ratio >= minimum_ratio else "below_supplied_minimum"),
        "stress_comparison": ("not_evaluated_missing_limit" if maximum_stress is None else
                              "not_evaluated_missing_input" if stress is None else
                              "meets_supplied_maximum" if stress <= maximum_stress else
                              "exceeds_supplied_maximum"),
    }


def review_layered_settlement(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "minimum_depth_ft", "width_depth_factor", "step_ft",
            "settlement_limit_in", "angular_distortion_limit", "footings", "pairs"}
    criteria = {"settlement_limit_in", "angular_distortion_limit"}
    check_keys(data, keys - criteria, keys, "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    min_depth = number(data["minimum_depth_ft"], "minimum_depth_ft")
    factor = number(data["width_depth_factor"], "width_depth_factor")
    step = number(data["step_ft"], "step_ft")
    limit = (number(data["settlement_limit_in"], "settlement_limit_in")
             if data.get("settlement_limit_in") is not None else None)
    angular_limit = (number(data["angular_distortion_limit"], "angular_distortion_limit")
                     if data.get("angular_distortion_limit") is not None else None)
    missing_inputs = [field for field in sorted(criteria) if data.get(field) is None]
    footings = sequence(data["footings"], "footings")
    if not 1 <= len(footings) <= 100:
        raise InputError("footings must contain 1 to 100 entries")
    results: dict[str, dict[str, Any]] = {}
    seen = set()
    for i, raw in enumerate(footings):
        label = f"footings[{i}]"
        item = mapping(raw, label)
        fields = {"id", "width_ft", "length_ft", "net_service_load_kip", "evidence", "layers"}
        check_keys(item, fields - {"net_service_load_kip"}, fields | {"improvement"}, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in seen:
            raise InputError(f"{label}.id must be unique")
        seen.add(ident.casefold())
        width = number(item["width_ft"], f"{label}.width_ft")
        length = number(item["length_ft"], f"{label}.length_ft")
        if width > length:
            raise InputError(f"{label}.width_ft must not exceed length_ft")
        load = (number(item["net_service_load_kip"], f"{label}.net_service_load_kip", allow_zero=True)
                if item.get("net_service_load_kip") is not None else None)
        if load is None:
            missing_inputs.append(f"{label}.net_service_load_kip")
        source = text(item["evidence"], f"{label}.evidence")
        depth = max(min_depth, factor * width)
        if not math.isfinite(depth) or depth / step > 10000:
            raise InputError(f"{label}: integration exceeds supported depth or step count")
        improvement = (_review_piers(item["improvement"], f"{label}.improvement",
                                     width, length, load, depth, missing_inputs) if "improvement" in item else None)
        layers = sequence(item["layers"], f"{label}.layers")
        if len(layers) > 100:
            raise InputError(f"{label}.layers may contain at most 100 entries")
        previous_bottom = 0.0
        layer_results: list[_LayerResult] = []
        for j, raw_layer in enumerate(layers):
            layer = mapping(raw_layer, f"{label}.layers[{j}]")
            fields = {"bottom_depth_ft", "modulus_ksf", "evidence"}
            check_keys(layer, fields, fields, f"{label}.layers[{j}]")
            bottom = number(layer["bottom_depth_ft"], f"{label}.layers[{j}].bottom_depth_ft")
            modulus = number(layer["modulus_ksf"], f"{label}.layers[{j}].modulus_ksf")
            layer_source = text(layer["evidence"], f"{label}.layers[{j}].evidence")
            if bottom <= previous_bottom:
                raise InputError(f"{label}.layers must have strictly increasing bottom depths")
            layer_results.append({"top_depth_ft": previous_bottom, "bottom_depth_ft": bottom,
                                  "modulus_ksf": modulus, "evidence": layer_source,
                                  "integrated_settlement_in": 0.0})
            previous_bottom = bottom
        profile_depth = min(previous_bottom, depth)
        complete = previous_bottom >= depth
        settlement: float | None = 0.0 if load is not None else None
        layer_index = 0
        layer_totals = [0.0] * len(layer_results)
        if load is not None:
            for n in range(max(1, math.ceil(profile_depth / step)) if profile_depth > 0 else 0):
                start = n * step
                end = min((n + 1) * step, profile_depth)
                if end <= start:
                    raise InputError(f"{label}: integration step is too small")
                if improvement is not None:
                    start = max(start, improvement["treatment_depth_ft"])
                    if start >= end:
                        continue
                while start < end:
                    while (layer_index < len(layer_results) and
                           start >= layer_results[layer_index]["bottom_depth_ft"]):
                        layer_index += 1
                    if layer_index == len(layer_results):
                        raise InputError(f"{label}: integration interval is outside the profile")
                    selected = layer_results[layer_index]
                    segment_end = min(end, selected["bottom_depth_ft"])
                    mid = start + (segment_end - start) / 2
                    area = (width + mid) * (length + mid)
                    if not math.isfinite(area) or area <= 0:
                        raise InputError(f"{label}: loaded area must be finite and positive")
                    increment = load / area / selected["modulus_ksf"] * (segment_end - start) * 12
                    if not math.isfinite(increment):
                        raise InputError(f"{label}: settlement calculation must be finite")
                    settlement += increment
                    layer_totals[layer_index] += increment
                    start = segment_end
        for layer, total in zip(layer_results, layer_totals):
            layer["integrated_settlement_in"] = total if load is not None else None
        settlement_lower_bound = settlement
        if improvement is not None:
            improvement["lower_zone_settlement_lower_bound_in"] = settlement
            improvement["lower_zone_settlement_in"] = settlement if complete and load is not None else None
            upper = improvement["upper_zone_settlement_in"]
            if settlement is not None and upper is not None:
                settlement += upper
                settlement_lower_bound = settlement
        if settlement is not None and not math.isfinite(settlement):
            raise InputError(f"{label}: settlement must be finite")
        if limit is None:
            comparison = "not_evaluated_missing_limit"
        elif settlement is None:
            comparison = "inconclusive_missing_inputs"
        elif complete:
            comparison = "meets_supplied_limit" if settlement <= limit else "exceeds_supplied_limit"
        else:
            comparison = ("exceeds_supplied_limit" if settlement_lower_bound > limit
                          else "inconclusive_insufficient_profile")
        results[ident] = {
            "id": ident, "evidence": source, "width_ft": width, "length_ft": length,
            "net_service_load_kip": load, "integration_depth_ft": depth, "layers": layer_results,
            "settlement_in": settlement if complete and load is not None else None,
            "profile_coverage_depth_ft": profile_depth,
            "settlement_lower_bound_in": (
                settlement_lower_bound
                if settlement_lower_bound is not None and (complete or profile_depth > 0 or improvement is not None)
                else None
            ),
            "comparison": comparison,
            "comparison_basis": (
                "complete_profile" if complete and load is not None else
                "known_lower_bound" if settlement_lower_bound is not None else "incomplete_inputs"
            ),
        }
        if improvement is not None:
            results[ident]["improvement"] = improvement
    pairs = sequence(data["pairs"], "pairs")
    if len(pairs) > 500:
        raise InputError("pairs may contain at most 500 entries")
    pair_results = []
    seen_pairs = set()
    for i, raw in enumerate(pairs):
        label = f"pairs[{i}]"
        pair = mapping(raw, label)
        fields = {"first", "second", "spacing_ft", "evidence"}
        check_keys(pair, fields, fields, label)
        a = text(pair["first"], f"{label}.first")
        b = text(pair["second"], f"{label}.second")
        if a not in results or b not in results or a == b:
            raise InputError(f"{label} must reference two distinct supplied footings")
        key = frozenset((a, b))
        if key in seen_pairs:
            raise InputError(f"{label} duplicates a pair")
        seen_pairs.add(key)
        spacing = number(pair["spacing_ft"], f"{label}.spacing_ft")
        source = text(pair["evidence"], f"{label}.evidence")
        sa, sb = results[a]["settlement_in"], results[b]["settlement_in"]
        if not math.isfinite(12 * spacing):
            raise InputError(f"{label}: spacing must be representable in inches")
        distortion = None if sa is None or sb is None else abs(sa - sb) / (12 * spacing)
        if distortion is not None and not math.isfinite(distortion):
            raise InputError(f"{label}: angular distortion must be finite")
        pair_results.append({"first": a, "second": b, "spacing_ft": spacing, "evidence": source,
                             "angular_distortion": distortion,
                             "comparison": ("inconclusive" if distortion is None else
                                            "not_evaluated_missing_limit" if angular_limit is None else
                                            "meets_supplied_limit" if distortion <= angular_limit else
                                            "exceeds_supplied_limit")})
    return {
        "status": "partial", "basis_evidence": evidence, "minimum_depth_ft": min_depth,
        "width_depth_factor": factor, "step_ft": step, "settlement_limit_in": limit,
        "angular_distortion_limit": angular_limit, "footings": list(results.values()), "pairs": pair_results,
        "missing_inputs": sorted(missing_inputs),
        "limitations": "Elastic 2:1 stress spreading and midpoint integration only. Pier upper-zone settlement "
        "uses the supplied stress ratio and stiffness; lower-zone integration stops at the supplied depth. "
        "Pier area assumes all supplied piers lie wholly within the footprint without overlap. Supplied net loads, "
        "soil modulus, layer profiles, pier geometry, criteria, adjacent pairs and applicability are not verified. "
        "Does not check pier layout, spacing, treatment depth criteria, bearing capacity, groundwater, "
        "consolidation, structural design, other movements, cost or completeness. Not a foundation design or approval.",
    }
