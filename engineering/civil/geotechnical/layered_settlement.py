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


def review_layered_settlement(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "minimum_depth_ft", "width_depth_factor", "step_ft",
            "settlement_limit_in", "angular_distortion_limit", "footings", "pairs"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    min_depth = number(data["minimum_depth_ft"], "minimum_depth_ft")
    factor = number(data["width_depth_factor"], "width_depth_factor")
    step = number(data["step_ft"], "step_ft")
    limit = number(data["settlement_limit_in"], "settlement_limit_in")
    angular_limit = number(data["angular_distortion_limit"], "angular_distortion_limit")
    footings = sequence(data["footings"], "footings")
    if not 1 <= len(footings) <= 100:
        raise InputError("footings must contain 1 to 100 entries")
    results: dict[str, dict[str, Any]] = {}
    seen = set()
    for i, raw in enumerate(footings):
        label = f"footings[{i}]"
        item = mapping(raw, label)
        fields = {"id", "width_ft", "length_ft", "net_service_load_kip", "evidence", "layers"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident.casefold() in seen:
            raise InputError(f"{label}.id must be unique")
        seen.add(ident.casefold())
        width = number(item["width_ft"], f"{label}.width_ft")
        length = number(item["length_ft"], f"{label}.length_ft")
        if width > length:
            raise InputError(f"{label}.width_ft must not exceed length_ft")
        load = number(item["net_service_load_kip"], f"{label}.net_service_load_kip", allow_zero=True)
        source = text(item["evidence"], f"{label}.evidence")
        depth = max(min_depth, factor * width)
        if not math.isfinite(depth) or depth / step > 10000:
            raise InputError(f"{label}: integration exceeds supported depth or step count")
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
        complete = previous_bottom >= depth
        settlement = 0.0
        if complete:
            layer_index = 0
            layer_totals = [0.0] * len(layer_results)
            for n in range(max(1, math.ceil(depth / step))):
                start = n * step
                end = min((n + 1) * step, depth)
                if end <= start:
                    raise InputError(f"{label}: integration step is too small")
                mid = start + (end - start) / 2
                while layer_index < len(layer_results) and mid >= layer_results[layer_index]["bottom_depth_ft"]:
                    layer_index += 1
                if layer_index == len(layer_results):
                    raise InputError(f"{label}: integration midpoint is outside the profile")
                selected = layer_results[layer_index]
                area = (width + mid) * (length + mid)
                if not math.isfinite(area) or area <= 0:
                    raise InputError(f"{label}: loaded area must be finite and positive")
                increment = load / area / selected["modulus_ksf"] * (end - start) * 12
                if not math.isfinite(increment):
                    raise InputError(f"{label}: settlement calculation must be finite")
                settlement += increment
                layer_totals[layer_index] += increment
            for layer, total in zip(layer_results, layer_totals):
                layer["integrated_settlement_in"] = total
        else:
            for layer in layer_results:
                layer["integrated_settlement_in"] = None
        if not math.isfinite(settlement):
            raise InputError(f"{label}: settlement must be finite")
        results[ident] = {
            "id": ident, "evidence": source, "width_ft": width, "length_ft": length,
            "net_service_load_kip": load, "integration_depth_ft": depth, "layers": layer_results,
            "settlement_in": settlement if complete else None,
            "comparison": ("inconclusive_insufficient_profile" if not complete else
                           "meets_supplied_limit" if settlement <= limit else "exceeds_supplied_limit"),
        }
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
                                            "meets_supplied_limit" if distortion <= angular_limit else
                                            "exceeds_supplied_limit")})
    return {
        "status": "partial", "basis_evidence": evidence, "minimum_depth_ft": min_depth,
        "width_depth_factor": factor, "step_ft": step, "settlement_limit_in": limit,
        "angular_distortion_limit": angular_limit, "footings": list(results.values()), "pairs": pair_results,
        "limitations": "Elastic 2:1 stress spreading and midpoint integration only. Supplied net loads, "
        "soil modulus, layer profiles, depths, adjacent pairs and applicability are not verified. "
        "Does not check bearing capacity, groundwater, consolidation, pier treatment, structural design, "
        "other movements, cost or completeness. Not a foundation design or approval.",
    }
