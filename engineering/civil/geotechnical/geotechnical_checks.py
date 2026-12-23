"""Limited one-dimensional primary consolidation settlement calculation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
import json
import math
from typing import Any

from engineering.common.partial import MissingInputTracker
from engineering.common.validation import (
    InputError,
    check_keys as _check_keys,
    mapping as _mapping,
    number as _number,
    sequence as _sequence,
    signed_number as _signed_number,
    text as _text,
)


COMPRESSION_METHODS = {
    "piecewise",
    "project_virgin_after_preconsolidation",
}

UNIT_FACTORS_TO_BASE = {
    "length": {
        "m": 1.0,
        "meter": 1.0,
        "meters": 1.0,
        "metre": 1.0,
        "metres": 1.0,
        "mm": 0.001,
        "millimeter": 0.001,
        "millimeters": 0.001,
        "millimetre": 0.001,
        "millimetres": 0.001,
        "cm": 0.01,
        "centimeter": 0.01,
        "centimeters": 0.01,
        "centimetre": 0.01,
        "centimetres": 0.01,
        "ft": 0.3048,
        "foot": 0.3048,
        "feet": 0.3048,
        "in": 0.0254,
        "inch": 0.0254,
        "inches": 0.0254,
    },
    "pressure": {
        "pa": 0.001,
        "pascal": 0.001,
        "pascals": 0.001,
        "kpa": 1.0,
        "kilopascal": 1.0,
        "kilopascals": 1.0,
        "mpa": 1000.0,
        "megapascal": 1000.0,
        "megapascals": 1000.0,
        "psf": 0.04788025898033584,
        "lb/ft^2": 0.04788025898033584,
        "lbf/ft^2": 0.04788025898033584,
        "pounds per square foot": 0.04788025898033584,
        "psi": 6.894757293168361,
        "lb/in^2": 6.894757293168361,
        "lbf/in^2": 6.894757293168361,
        "ksf": 47.88025898033584,
        "kip/ft^2": 47.88025898033584,
        "ksi": 6894.757293168361,
        "kip/in^2": 6894.757293168361,
        "kgf/cm^2": 98.0665,
        "bar": 100.0,
    },
    "dimensionless": {
        "dimensionless": 1.0,
        "unitless": 1.0,
        "-": 1.0,
    },
}
CANONICAL_UNIT_GROUPS = {
    "m": "length",
    "mm": "length",
    "kPa": "pressure",
    "dimensionless": "dimensionless",
}
CANONICAL_UNIT_FACTORS = {
    "m": 1.0,
    "mm": 0.001,
    "kPa": 1.0,
    "dimensionless": 1.0,
}


def _unit_factor(unit: str, label: str) -> tuple[str, float]:
    normalized = " ".join(unit.casefold().split())
    for group, factors in UNIT_FACTORS_TO_BASE.items():
        if normalized in factors:
            return group, factors[normalized]
    raise InputError(f"{label} uses unsupported unit {unit!r}")


def _numeric_provenance(
    value: object,
    label: str,
    expected_value: float,
    expected_unit: str,
    *,
    allow_zero: bool = False,
    invert_reported_sign: bool = False,
) -> dict[str, Any]:
    data = _mapping(value, label)
    keys = {
        "source_file",
        "locator",
        "reported_value",
        "reported_unit",
        "used_value",
        "used_unit",
        "conversion",
    }
    _check_keys(data, keys, keys, label)
    source_file = _text(data["source_file"], f"{label}.source_file")
    locator = _text(data["locator"], f"{label}.locator")
    if invert_reported_sign:
        reported_value = _signed_number(
            data["reported_value"], f"{label}.reported_value"
        )
        if reported_value > 0:
            raise InputError(
                f"{label}.reported_value must be non-positive for "
                "negative-downward readings"
            )
    else:
        reported_value = _number(
            data["reported_value"], f"{label}.reported_value", allow_zero=allow_zero
        )
    reported_unit = _text(data["reported_unit"], f"{label}.reported_unit")
    used_value = _number(
        data["used_value"], f"{label}.used_value", allow_zero=allow_zero
    )
    used_unit = _text(data["used_unit"], f"{label}.used_unit")
    conversion = _text(data["conversion"], f"{label}.conversion")

    if used_unit != expected_unit:
        raise InputError(
            f"{label}.used_unit must be {expected_unit!r}, got {used_unit!r}"
        )
    if not math.isclose(used_value, expected_value, rel_tol=1e-9, abs_tol=1e-9):
        raise InputError(
            f"{label}.used_value conflicts with the calculation input"
        )
    reported_group, reported_factor = _unit_factor(
        reported_unit, f"{label}.reported_unit"
    )
    expected_group = CANONICAL_UNIT_GROUPS[expected_unit]
    if reported_group != expected_group:
        raise InputError(
            f"{label}.reported_unit is incompatible with {expected_unit!r}"
        )
    unchanged_units = math.isclose(
        reported_factor,
        CANONICAL_UNIT_FACTORS[expected_unit],
        rel_tol=1e-12,
        abs_tol=1e-12,
    )
    if unchanged_units and not invert_reported_sign:
        if not math.isclose(
            reported_value, used_value, rel_tol=1e-9, abs_tol=1e-9
        ):
            raise InputError(
                f"{label}.reported_value conflicts with used_value in the "
                "same units"
            )
        if conversion.lower() != "none":
            raise InputError(
                f"{label}.conversion must be 'none' when units are unchanged"
            )
    else:
        if conversion.lower() == "none":
            raise InputError(
                f"{label}.conversion must describe the unit or sign conversion"
            )
        converted_value = (
            (-reported_value if invert_reported_sign else reported_value)
            * reported_factor
            / CANONICAL_UNIT_FACTORS[expected_unit]
        )
        if not math.isfinite(converted_value) or not math.isclose(
            converted_value,
            used_value,
            rel_tol=1e-9 if unchanged_units else 1e-3,
            abs_tol=1e-9 if unchanged_units else 1e-6,
        ):
            raise InputError(
                f"{label}.reported_value does not convert to used_value "
                + (
                    f"in {expected_unit}" if unchanged_units
                    else f"within 0.1% in {expected_unit}"
                )
            )

    return {
        "source_file": source_file,
        "locator": locator,
        "reported_value": reported_value,
        "reported_unit": reported_unit,
        "used_value": used_value,
        "used_unit": used_unit,
        "conversion": conversion,
    }


def _numeric_provenance_map(
    value: object,
    label: str,
    expected_values: Mapping[str, float],
    expected_units: Mapping[str, str],
    *,
    allow_zero_fields: frozenset[str] = frozenset(),
    invert_reported_sign_fields: frozenset[str] = frozenset(),
) -> dict[str, dict[str, Any]]:
    data = _mapping(value, label)
    fields = set(expected_values)
    _check_keys(data, fields, fields, label)
    return {
        field: _numeric_provenance(
            data[field],
            f"{label}.{field}",
            expected_values[field],
            expected_units[field],
            allow_zero=field in allow_zero_fields,
            invert_reported_sign=field in invert_reported_sign_fields,
        )
        for field in expected_values
    }


@dataclass(frozen=True)
class ClayLayer:
    layer_id: str
    compression_method: str
    compression_method_evidence: str
    thickness_m: float
    initial_void_ratio: float
    compression_index: float
    recompression_index: float
    initial_effective_stress_kpa: float
    preconsolidation_stress_kpa: float
    stress_increase_kpa: float
    evidence: str
    numeric_provenance: dict[str, dict[str, Any]]


def _layer_from_mapping(value: object, index: int) -> ClayLayer:
    label = f"layers[{index}]"
    data = _mapping(value, label)
    keys = {
        "id",
        "compression_method",
        "compression_method_evidence",
        "thickness_m",
        "initial_void_ratio",
        "compression_index",
        "recompression_index",
        "initial_effective_stress_kpa",
        "preconsolidation_stress_kpa",
        "stress_increase_kpa",
        "evidence",
        "numeric_provenance",
    }
    _check_keys(data, keys, keys, label)
    compression_method = _text(
        data["compression_method"], f"{label}.compression_method"
    )
    if compression_method not in COMPRESSION_METHODS:
        choices = ", ".join(sorted(COMPRESSION_METHODS))
        raise InputError(
            f"{label}.compression_method must be one of: {choices}"
        )
    numeric_values = {
        "thickness_m": _number(data["thickness_m"], f"{label}.thickness_m"),
        "initial_void_ratio": _number(
            data["initial_void_ratio"], f"{label}.initial_void_ratio"
        ),
        "compression_index": _number(
            data["compression_index"], f"{label}.compression_index"
        ),
        "recompression_index": _number(
            data["recompression_index"],
            f"{label}.recompression_index",
            allow_zero=True,
        ),
        "initial_effective_stress_kpa": _number(
            data["initial_effective_stress_kpa"],
            f"{label}.initial_effective_stress_kpa",
        ),
        "preconsolidation_stress_kpa": _number(
            data["preconsolidation_stress_kpa"],
            f"{label}.preconsolidation_stress_kpa",
        ),
        "stress_increase_kpa": _number(
            data["stress_increase_kpa"],
            f"{label}.stress_increase_kpa",
            allow_zero=True,
        ),
    }
    numeric_provenance = _numeric_provenance_map(
        data["numeric_provenance"],
        f"{label}.numeric_provenance",
        numeric_values,
        {
            "thickness_m": "m",
            "initial_void_ratio": "dimensionless",
            "compression_index": "dimensionless",
            "recompression_index": "dimensionless",
            "initial_effective_stress_kpa": "kPa",
            "preconsolidation_stress_kpa": "kPa",
            "stress_increase_kpa": "kPa",
        },
        allow_zero_fields=frozenset(
            {"recompression_index", "stress_increase_kpa"}
        ),
    )
    return ClayLayer(
        layer_id=_text(data["id"], f"{label}.id"),
        compression_method=compression_method,
        compression_method_evidence=_text(
            data["compression_method_evidence"],
            f"{label}.compression_method_evidence",
        ),
        thickness_m=numeric_values["thickness_m"],
        initial_void_ratio=numeric_values["initial_void_ratio"],
        compression_index=numeric_values["compression_index"],
        recompression_index=numeric_values["recompression_index"],
        initial_effective_stress_kpa=numeric_values[
            "initial_effective_stress_kpa"
        ],
        preconsolidation_stress_kpa=numeric_values[
            "preconsolidation_stress_kpa"
        ],
        stress_increase_kpa=numeric_values["stress_increase_kpa"],
        evidence=_text(data["evidence"], f"{label}.evidence"),
        numeric_provenance=numeric_provenance,
    )


def _layer_result(layer: ClayLayer) -> dict[str, Any]:
    initial = layer.initial_effective_stress_kpa
    preconsolidation = layer.preconsolidation_stress_kpa
    final = initial + layer.stress_increase_kpa
    recompression_strain = 0.0
    virgin_strain = 0.0

    if not math.isfinite(final):
        raise InputError(f"layer {layer.layer_id!r} final stress is not finite")
    if final == initial:
        calculation_case = "no_stress_increase"
    elif (
        layer.compression_method == "project_virgin_after_preconsolidation"
        and initial < preconsolidation < final
    ):
        calculation_case = "project_basis_virgin_from_initial"
        virgin_strain = layer.compression_index * math.log10(final / initial)
    elif initial >= preconsolidation:
        calculation_case = "normally_consolidated"
        virgin_strain = layer.compression_index * math.log10(final / initial)
    elif final <= preconsolidation:
        calculation_case = "recompression_only"
        recompression_strain = (
            layer.recompression_index * math.log10(final / initial)
        )
    else:
        calculation_case = "recompression_then_virgin_compression"
        recompression_strain = layer.recompression_index * math.log10(
            preconsolidation / initial
        )
        virgin_strain = layer.compression_index * math.log10(
            final / preconsolidation
        )

    settlement_mm = (
        layer.thickness_m
        * 1000
        * (recompression_strain + virgin_strain)
        / (1 + layer.initial_void_ratio)
    )
    if not math.isfinite(settlement_mm):
        raise InputError(f"layer {layer.layer_id!r} settlement is not finite")

    return {
        "id": layer.layer_id,
        "evidence": layer.evidence,
        "compression_method": layer.compression_method,
        "compression_method_evidence": layer.compression_method_evidence,
        "numeric_provenance": layer.numeric_provenance,
        "initial_effective_stress_kpa": initial,
        "preconsolidation_stress_kpa": preconsolidation,
        "final_effective_stress_kpa": final,
        "calculation_case": calculation_case,
        "recompression_settlement_mm": (
            layer.thickness_m * 1000 * recompression_strain
            / (1 + layer.initial_void_ratio)
        ),
        "virgin_compression_settlement_mm": (
            layer.thickness_m * 1000 * virgin_strain
            / (1 + layer.initial_void_ratio)
        ),
        "primary_consolidation_settlement_mm": settlement_mm,
    }


def calculate_primary_consolidation(data: object) -> dict[str, Any]:
    """Calculate 1-D primary consolidation for supplied clay layers.

    Stress increases are supplied per layer; this function does not calculate
    the foundation-induced stress distribution.
    """
    values = _mapping(data, "input")
    fields = {
        "settlement_limit_mm",
        "settlement_limit_evidence",
        "numeric_provenance",
        "layers",
    }
    _check_keys(values, {"layers"}, fields, "input")
    missing_inputs = MissingInputTracker()
    limit = missing_inputs.optional_number(
        values,
        "settlement_limit_mm",
        path="settlement_limit_mm",
        required_for="primary_component_vs_total_limit",
    )
    evidence_missing = missing_inputs.is_missing(
        values,
        "settlement_limit_evidence",
        path="settlement_limit_evidence",
        required_for="primary_component_vs_total_limit",
    )
    limit_evidence = (
        None if evidence_missing
        else _text(values["settlement_limit_evidence"], "settlement_limit_evidence")
    )
    limit_provenance: dict[str, dict[str, Any]] = {}
    if limit is not None:
        if values.get("numeric_provenance") is None:
            missing_inputs.is_missing(
                values,
                "numeric_provenance",
                path="numeric_provenance.settlement_limit_mm",
                required_for="primary_component_vs_total_limit",
            )
        else:
            provenance = _mapping(values["numeric_provenance"], "numeric_provenance")
            if not missing_inputs.is_missing(
                provenance,
                "settlement_limit_mm",
                path="numeric_provenance.settlement_limit_mm",
                required_for="primary_component_vs_total_limit",
            ):
                limit_provenance = _numeric_provenance_map(
                    provenance,
                    "numeric_provenance",
                    {"settlement_limit_mm": limit},
                    {"settlement_limit_mm": "mm"},
                )
    raw_layers = _sequence(values["layers"], "layers")
    if not raw_layers:
        raise InputError("layers must contain at least one layer")

    layer_results = [
        _layer_result(_layer_from_mapping(layer, index))
        for index, layer in enumerate(raw_layers)
    ]
    total = sum(
        layer["primary_consolidation_settlement_mm"]
        for layer in layer_results
    )
    if not math.isfinite(total):
        raise InputError("total settlement is not finite")

    return {
        "assessment": "1-D primary consolidation settlement only",
        "status": "partial",
        "primary_consolidation_settlement_mm": total,
        "settlement_limit_mm": limit,
        "settlement_limit_evidence": limit_evidence,
        "numeric_provenance": limit_provenance,
        "primary_component_vs_total_limit": (
            "not_assessed_missing_inputs"
            if limit is None or limit_evidence is None or not limit_provenance
            else "exceeds_limit" if total > limit else "does_not_exceed_limit"
        ),
        "missing_inputs": missing_inputs.records,
        "comparison_note": (
            "This compares primary consolidation alone with the supplied "
            "total-settlement limit; it is not a total-settlement check."
        ),
        "layers": layer_results,
        "not_assessed": [
            "Immediate or elastic settlement",
            "Secondary compression",
            "Rate and duration of consolidation",
            "Stress increase distribution beneath the foundation",
            "Differential settlement and overall foundation adequacy",
        ],
        "interpretation": (
            "A result below the supplied limit does not establish total "
            "settlement compliance because other settlement components and "
            "foundation checks are not assessed."
        ),
    }


def calculate_footing_settlement_review(data: object) -> dict[str, Any]:
    """Compare supplied immediate and primary settlement for named footings.

    This function does not derive stress increases, footings, adjacency, or
    monitoring measurements. Missing footing calculations are reported as
    incomplete rather than treated as zero settlement.
    """
    values = _mapping(data, "input")
    required = {
        "footing_schedule_evidence",
        "required_footing_ids",
        "adjacency_schedule_evidence",
        "required_adjacent_pairs",
        "footings",
        "adjacent_pairs",
        "monitoring_schedule_evidence",
        "required_monitoring_point_ids",
        "monitoring_points",
    }
    optional = {
        "total_settlement_limit_mm",
        "total_settlement_limit_evidence",
        "differential_settlement_limit_mm",
        "differential_settlement_limit_evidence",
        "numeric_provenance",
        "angular_distortion_limit",
        "angular_distortion_limit_evidence",
        "monitoring_comparisons",
        "required_monitoring_mappings",
        "staged_load_history",
    }
    _check_keys(values, required, required | optional, "input")
    missing_inputs: list[str] = []

    schedule_evidence = _text(
        values["footing_schedule_evidence"], "footing_schedule_evidence"
    )
    raw_required_ids = _sequence(
        values["required_footing_ids"], "required_footing_ids"
    )
    required_ids = [
        _text(value, f"required_footing_ids[{index}]")
        for index, value in enumerate(raw_required_ids)
    ]
    if not required_ids:
        raise InputError("required_footing_ids must contain at least one ID")
    if len(set(required_ids)) != len(required_ids):
        raise InputError("required_footing_ids contains duplicate IDs")
    required_id_set = set(required_ids)

    adjacency_evidence = _text(
        values["adjacency_schedule_evidence"], "adjacency_schedule_evidence"
    )
    raw_required_pairs = _sequence(
        values["required_adjacent_pairs"], "required_adjacent_pairs"
    )
    required_pairs: dict[frozenset[str], dict[str, str]] = {}
    for index, raw in enumerate(raw_required_pairs):
        label = f"required_adjacent_pairs[{index}]"
        pair = _mapping(raw, label)
        pair_keys = {"footing_a", "footing_b"}
        _check_keys(pair, pair_keys, pair_keys, label)
        footing_a = _text(pair["footing_a"], f"{label}.footing_a")
        footing_b = _text(pair["footing_b"], f"{label}.footing_b")
        if footing_a == footing_b:
            raise InputError(f"{label} must reference two different footings")
        if footing_a not in required_id_set or footing_b not in required_id_set:
            raise InputError(f"{label} references a footing not in the schedule")
        pair_key = frozenset((footing_a, footing_b))
        if pair_key in required_pairs:
            raise InputError(f"{label} duplicates a required adjacent pair")
        required_pairs[pair_key] = {
            "footing_a": footing_a,
            "footing_b": footing_b,
        }

    monitoring_schedule_evidence = _text(
        values["monitoring_schedule_evidence"],
        "monitoring_schedule_evidence",
    )
    raw_required_monitor_ids = _sequence(
        values["required_monitoring_point_ids"],
        "required_monitoring_point_ids",
    )
    required_monitor_ids = [
        _text(value, f"required_monitoring_point_ids[{index}]")
        for index, value in enumerate(raw_required_monitor_ids)
    ]
    if len(set(required_monitor_ids)) != len(required_monitor_ids):
        raise InputError("required_monitoring_point_ids contains duplicate IDs")
    required_monitor_id_set = set(required_monitor_ids)
    expected_mappings: dict[str, dict[str, str]] | None = None
    if "required_monitoring_mappings" in values:
        expected_mappings = {}
        for index, raw in enumerate(_sequence(
            values["required_monitoring_mappings"], "required_monitoring_mappings"
        )):
            label = f"required_monitoring_mappings[{index}]"
            item = _mapping(raw, label)
            keys = {"point_id", "footing_id", "evidence"}
            _check_keys(item, keys, keys, label)
            point_id = _text(item["point_id"], f"{label}.point_id")
            footing_id = _text(item["footing_id"], f"{label}.footing_id")
            if point_id not in required_monitor_id_set:
                raise InputError(f"{label}.point_id is not in required_monitoring_point_ids")
            if footing_id not in required_id_set:
                raise InputError(f"{label}.footing_id is not in required_footing_ids")
            if point_id in expected_mappings:
                raise InputError(f"{label} duplicates a monitoring point mapping")
            expected_mappings[point_id] = {
                "footing_id": footing_id,
                "evidence": _text(item["evidence"], f"{label}.evidence"),
            }

    staged_load_history: dict[str, str] | None = None
    if "staged_load_history" in values:
        history = _mapping(values["staged_load_history"], "staged_load_history")
        history_keys = {"availability", "evidence"}
        _check_keys(history, history_keys, history_keys, "staged_load_history")
        availability = _text(history["availability"], "staged_load_history.availability")
        if availability not in {"qualitative_only", "dated_quantitative", "unknown"}:
            raise InputError("staged_load_history.availability is unsupported")
        staged_load_history = {
            "availability": availability,
            "evidence": _text(history["evidence"], "staged_load_history.evidence"),
        }

    total_limit = (
        _number(values["total_settlement_limit_mm"], "total_settlement_limit_mm")
        if values.get("total_settlement_limit_mm") is not None else None
    )
    total_limit_evidence = (
        _text(values["total_settlement_limit_evidence"], "total_settlement_limit_evidence")
        if values.get("total_settlement_limit_evidence") is not None else None
    )
    differential_limit = (
        _number(values["differential_settlement_limit_mm"], "differential_settlement_limit_mm")
        if values.get("differential_settlement_limit_mm") is not None else None
    )
    differential_limit_evidence = (
        _text(values["differential_settlement_limit_evidence"],
              "differential_settlement_limit_evidence")
        if values.get("differential_settlement_limit_evidence") is not None else None
    )
    for field in (
        "total_settlement_limit_mm",
        "total_settlement_limit_evidence",
        "differential_settlement_limit_mm",
        "differential_settlement_limit_evidence",
    ):
        if values.get(field) is None:
            missing_inputs.append(f"{field} is not supplied")
    angular_limit: float | None = None
    angular_limit_evidence: str | None = None
    has_angular_limit = "angular_distortion_limit" in values
    has_angular_evidence = "angular_distortion_limit_evidence" in values
    if has_angular_limit != has_angular_evidence:
        raise InputError(
            "angular_distortion_limit and its evidence must be supplied together"
        )
    if has_angular_limit:
        angular_limit = _number(
            values["angular_distortion_limit"], "angular_distortion_limit"
        )
        angular_limit_evidence = _text(
            values["angular_distortion_limit_evidence"],
            "angular_distortion_limit_evidence",
        )
    criteria_values: dict[str, float] = {}
    criteria_units: dict[str, str] = {}
    if total_limit is not None:
        criteria_values["total_settlement_limit_mm"] = total_limit
        criteria_units["total_settlement_limit_mm"] = "mm"
    if differential_limit is not None:
        criteria_values["differential_settlement_limit_mm"] = differential_limit
        criteria_units["differential_settlement_limit_mm"] = "mm"
    if angular_limit is not None:
        criteria_values["angular_distortion_limit"] = angular_limit
        criteria_units["angular_distortion_limit"] = "dimensionless"
    supplied_criteria_provenance = (
        _mapping(values["numeric_provenance"], "numeric_provenance")
        if values.get("numeric_provenance") is not None else {}
    )
    unmatched_provenance = set(supplied_criteria_provenance) - set(criteria_values)
    if unmatched_provenance:
        raise InputError(
            "numeric_provenance contains values without supplied criteria: "
            + ", ".join(sorted(unmatched_provenance))
        )
    criteria_provenance: dict[str, dict[str, Any]] = {}
    for field, criterion_value in criteria_values.items():
        if field not in supplied_criteria_provenance:
            missing_inputs.append(f"numeric_provenance.{field} is not supplied")
            continue
        criteria_provenance.update(_numeric_provenance_map(
            {field: supplied_criteria_provenance[field]},
            "numeric_provenance",
            {field: criterion_value},
            {field: criteria_units[field]},
        ))
    total_criterion_ready = (
        total_limit is not None
        and total_limit_evidence is not None
        and "total_settlement_limit_mm" in criteria_provenance
    )
    differential_criterion_ready = (
        differential_limit is not None
        and differential_limit_evidence is not None
        and "differential_settlement_limit_mm" in criteria_provenance
    )
    angular_criterion_ready = (
        angular_limit is not None
        and angular_limit_evidence is not None
        and "angular_distortion_limit" in criteria_provenance
    )

    raw_footings = _sequence(values["footings"], "footings")
    footing_inputs: dict[str, Mapping[str, object]] = {}
    footing_scopes: dict[str, dict[str, str]] = {}
    allowed_footing_keys = {
        "id",
        "evidence",
        "layers",
        "immediate_settlement_mm",
        "immediate_settlement_evidence",
        "numeric_provenance",
        "stress_scope",
    }
    for index, raw in enumerate(raw_footings):
        label = f"footings[{index}]"
        footing = _mapping(raw, label)
        _check_keys(
            footing,
            {"id", "evidence"},
            allowed_footing_keys,
            label,
        )
        footing_id = _text(footing["id"], f"{label}.id")
        if footing_id not in required_id_set:
            raise InputError(
                f"{label}.id {footing_id!r} is not in required_footing_ids"
            )
        if footing_id in footing_inputs:
            raise InputError(f"duplicate footing input for {footing_id!r}")
        _text(footing["evidence"], f"{label}.evidence")
        if "stress_scope" in footing:
            scope_label = f"{label}.stress_scope"
            scope = _mapping(footing["stress_scope"], scope_label)
            common = {"kind", "evidence", "load_basis", "load_basis_evidence"}
            _check_keys(scope, common, common | {"footing_id", "location"}, scope_label)
            kind = _text(scope["kind"], f"{scope_label}.kind")
            if kind not in {"footing", "point"}:
                raise InputError(f"{scope_label}.kind must be 'footing' or 'point'")
            specific = "footing_id" if kind == "footing" else "location"
            _check_keys(scope, common | {specific}, common | {specific}, scope_label)
            scope_value = _text(scope[specific], f"{scope_label}.{specific}")
            if kind == "footing" and scope_value != footing_id:
                raise InputError(f"{scope_label}.footing_id must match {footing_id!r}")
            footing_scopes[footing_id] = {
                "kind": kind,
                specific: scope_value,
                "evidence": _text(scope["evidence"], f"{scope_label}.evidence"),
                "load_basis": _text(scope["load_basis"], f"{scope_label}.load_basis"),
                "load_basis_evidence": _text(
                    scope["load_basis_evidence"], f"{scope_label}.load_basis_evidence"
                ),
            }
        footing_inputs[footing_id] = footing

    if expected_mappings is not None:
        for point_id in required_monitor_ids:
            if point_id not in expected_mappings:
                missing_inputs.append(
                    f"{point_id}: expected monitoring-to-footing mapping is not supplied"
                )
    footing_results: dict[str, dict[str, Any]] = {}
    for footing_id in required_ids:
        footing = footing_inputs.get(footing_id)
        missing: list[str] = []
        primary_mm: float | None = None
        immediate_mm: float | None = None
        immediate_evidence: str | None = None
        immediate_provenance: dict[str, dict[str, Any]] | None = None
        primary_report: dict[str, Any] | None = None
        evidence = ""

        if footing is None:
            missing.append("footing calculation is not supplied")
        else:
            evidence = _text(footing["evidence"], f"{footing_id}.evidence")
            raw_layers = footing.get("layers")
            if raw_layers is None:
                missing.append("verified clay-layer inputs and stress increases")
            else:
                layers = _sequence(raw_layers, f"{footing_id}.layers")
                if not layers:
                    missing.append("verified clay-layer inputs and stress increases")
                else:
                    primary_input: dict[str, Any] = {"layers": layers}
                    if "total_settlement_limit_mm" in values:
                        primary_input["settlement_limit_mm"] = total_limit
                    if "total_settlement_limit_evidence" in values:
                        primary_input["settlement_limit_evidence"] = total_limit_evidence
                    if "total_settlement_limit_mm" in supplied_criteria_provenance:
                        primary_input["numeric_provenance"] = {
                            "settlement_limit_mm":
                                supplied_criteria_provenance["total_settlement_limit_mm"]
                        }
                    candidate_report = calculate_primary_consolidation(
                        primary_input
                    )
                    scope = footing_scopes.get(footing_id)
                    if scope is None:
                        missing.append("stress scope is not supplied")
                    elif scope["kind"] == "point":
                        missing.append(
                            "stress increase is scoped to a separate point, not verified for this footing"
                        )
                    else:
                        primary_report = candidate_report
                        primary_mm = primary_report[
                            "primary_consolidation_settlement_mm"
                        ]

            if (
                "immediate_settlement_mm" not in footing
                or "immediate_settlement_evidence" not in footing
                or "numeric_provenance" not in footing
            ):
                missing.append(
                    "immediate_settlement_mm, its evidence reference, and "
                    "numeric provenance"
                )
            else:
                immediate_mm = _number(
                    footing["immediate_settlement_mm"],
                    f"{footing_id}.immediate_settlement_mm",
                    allow_zero=True,
                )
                immediate_evidence = _text(
                    footing["immediate_settlement_evidence"],
                    f"{footing_id}.immediate_settlement_evidence",
                )
                immediate_provenance = _numeric_provenance_map(
                    footing["numeric_provenance"],
                    f"{footing_id}.numeric_provenance",
                    {"immediate_settlement_mm": immediate_mm},
                    {"immediate_settlement_mm": "mm"},
                    allow_zero_fields=frozenset({"immediate_settlement_mm"}),
                )

        predicted_total_mm = (
            immediate_mm + primary_mm
            if immediate_mm is not None and primary_mm is not None
            else None
        )
        if missing:
            missing_inputs.extend(
                f"{footing_id}: {item}" for item in missing
            )
        footing_results[footing_id] = {
            "id": footing_id,
            "evidence": evidence or None,
            "immediate_settlement_mm": immediate_mm,
            "immediate_settlement_evidence": immediate_evidence,
            "stress_scope": footing_scopes.get(footing_id),
            "numeric_provenance": immediate_provenance,
            "primary_consolidation_settlement_mm": primary_mm,
            "predicted_immediate_plus_primary_mm": predicted_total_mm,
            "predicted_total_vs_limit": (
                "exceeds_limit"
                if predicted_total_mm is not None
                and total_criterion_ready
                and predicted_total_mm > total_limit
                else (
                    "does_not_exceed_limit"
                    if predicted_total_mm is not None and total_criterion_ready
                    else "not_assessed_missing_criteria"
                    if predicted_total_mm is not None
                    else "not_assessed_missing_inputs"
                )
            ),
            "missing_inputs": missing,
            "layer_results": (
                primary_report["layers"] if primary_report is not None else []
            ),
        }

    raw_pairs = _sequence(values["adjacent_pairs"], "adjacent_pairs")
    pair_results: list[dict[str, Any]] = []
    seen_pairs: set[frozenset[str]] = set()
    for index, raw in enumerate(raw_pairs):
        label = f"adjacent_pairs[{index}]"
        pair = _mapping(raw, label)
        pair_keys = {
            "footing_a",
            "footing_b",
            "spacing_m",
            "evidence",
            "numeric_provenance",
        }
        _check_keys(pair, pair_keys, pair_keys, label)
        footing_a = _text(pair["footing_a"], f"{label}.footing_a")
        footing_b = _text(pair["footing_b"], f"{label}.footing_b")
        if footing_a == footing_b:
            raise InputError(f"{label} must reference two different footings")
        if footing_a not in required_id_set or footing_b not in required_id_set:
            raise InputError(f"{label} references a footing not in the schedule")
        pair_key = frozenset((footing_a, footing_b))
        if pair_key in seen_pairs:
            raise InputError(f"{label} duplicates an adjacent footing pair")
        seen_pairs.add(pair_key)
        if pair_key not in required_pairs:
            missing_inputs.append(
                f"adjacent pair {footing_a}-{footing_b} is not in the "
                "expected pair schedule"
            )
        spacing_m = _number(pair["spacing_m"], f"{label}.spacing_m")
        spacing_provenance = _numeric_provenance_map(
            pair["numeric_provenance"],
            f"{label}.numeric_provenance",
            {"spacing_m": spacing_m},
            {"spacing_m": "m"},
        )
        pair_evidence = _text(pair["evidence"], f"{label}.evidence")
        total_a = footing_results[footing_a][
            "predicted_immediate_plus_primary_mm"
        ]
        total_b = footing_results[footing_b][
            "predicted_immediate_plus_primary_mm"
        ]
        if total_a is None or total_b is None:
            differential_mm = None
            angular_distortion = None
            differential_status = "not_assessed_missing_footing_inputs"
            angular_status = "not_assessed_missing_footing_inputs"
            missing_inputs.append(
                f"{footing_a}-{footing_b}: complete settlement inputs are required "
                "for both footings"
            )
        else:
            differential_mm = abs(total_a - total_b)
            angular_distortion = differential_mm / (1000 * spacing_m)
            differential_status = (
                "not_assessed_missing_criteria"
                if not differential_criterion_ready
                else "exceeds_limit"
                if differential_mm > differential_limit
                else "does_not_exceed_limit"
            )
            angular_status = (
                "not_assessed_no_limit"
                if angular_limit is None
                else (
                    "not_assessed_missing_criteria"
                    if not angular_criterion_ready
                    else "exceeds_limit"
                    if angular_distortion > angular_limit
                    else "does_not_exceed_limit"
                )
            )
        pair_results.append(
            {
                "footing_a": footing_a,
                "footing_b": footing_b,
                "spacing_m": spacing_m,
                "numeric_provenance": spacing_provenance,
                "evidence": pair_evidence,
                "differential_settlement_mm": differential_mm,
                "differential_vs_limit": differential_status,
                "angular_distortion_ratio": angular_distortion,
                "angular_distortion_vs_limit": angular_status,
            }
        )
    missing_pairs = [
        pair
        for pair_key, pair in required_pairs.items()
        if pair_key not in seen_pairs
    ]
    for pair in missing_pairs:
        missing_inputs.append(
            "required adjacent pair "
            f"{pair['footing_a']}-{pair['footing_b']} is not supplied"
        )

    raw_monitoring = _sequence(
        values["monitoring_points"], "monitoring_points"
    )
    monitoring_results: list[dict[str, Any]] = []
    seen_monitor_ids: set[str] = set()
    for index, raw in enumerate(raw_monitoring):
        label = f"monitoring_points[{index}]"
        point = _mapping(raw, label)
        point_keys = {"id", "footing_id", "evidence", "readings"}
        _check_keys(point, point_keys, point_keys, label)
        point_id = _text(point["id"], f"{label}.id")
        if point_id in seen_monitor_ids:
            raise InputError(f"duplicate monitoring point {point_id!r}")
        seen_monitor_ids.add(point_id)
        if point_id not in required_monitor_id_set:
            missing_inputs.append(
                f"monitoring point {point_id} is not in the expected point schedule"
            )
        footing_id = _text(point["footing_id"], f"{label}.footing_id")
        if footing_id not in required_id_set:
            raise InputError(
                f"{label}.footing_id is not in required_footing_ids"
            )
        point_evidence = _text(point["evidence"], f"{label}.evidence")
        mapping_review: dict[str, str | None] | None = None
        if expected_mappings is not None:
            expected = expected_mappings.get(point_id)
            if expected is None:
                mapping_review = {
                    "status": "not_assessed_missing_expected_mapping",
                    "expected_footing_id": None,
                    "evidence": None,
                }
            else:
                matches = footing_id == expected["footing_id"]
                mapping_review = {
                    "status": "matches_supplied_mapping" if matches else "mismatch",
                    "expected_footing_id": expected["footing_id"],
                    "evidence": expected["evidence"],
                }
                if not matches:
                    missing_inputs.append(
                        f"{point_id}: supplied footing {footing_id} differs from "
                        f"expected footing {expected['footing_id']}"
                    )
        raw_readings = _sequence(point["readings"], f"{label}.readings")
        readings: list[
            tuple[date, float, dict[str, dict[str, Any]], dict[str, str]]
        ] = []
        for reading_index, raw_reading in enumerate(raw_readings):
            reading_label = f"{label}.readings[{reading_index}]"
            reading = _mapping(raw_reading, reading_label)
            reading_keys = {
                "date",
                "cumulative_downward_settlement_mm",
                "numeric_provenance",
            }
            sign_keys = {"reported_sign_convention", "sign_convention_evidence"}
            _check_keys(reading, reading_keys, reading_keys | sign_keys, reading_label)
            supplied_sign_keys = sign_keys & reading.keys()
            if supplied_sign_keys and supplied_sign_keys != sign_keys:
                raise InputError(
                    f"{reading_label} requires reported_sign_convention and "
                    "sign_convention_evidence"
                )
            sign_info: dict[str, str] = {}
            if supplied_sign_keys:
                convention = _text(
                    reading["reported_sign_convention"],
                    f"{reading_label}.reported_sign_convention",
                )
                if convention not in {"positive_downward", "negative_downward"}:
                    raise InputError(
                        f"{reading_label}.reported_sign_convention is unsupported"
                    )
                sign_info = {
                    "reported_sign_convention": convention,
                    "sign_convention_evidence": _text(
                        reading["sign_convention_evidence"],
                        f"{reading_label}.sign_convention_evidence",
                    ),
                }
            date_text = _text(reading["date"], f"{reading_label}.date")
            try:
                reading_date = date.fromisoformat(date_text)
            except ValueError as exc:
                raise InputError(
                    f"{reading_label}.date must use YYYY-MM-DD format"
                ) from exc
            if reading_date.isoformat() != date_text:
                raise InputError(
                    f"{reading_label}.date must use YYYY-MM-DD format"
                )
            settlement_mm = _number(
                reading["cumulative_downward_settlement_mm"],
                f"{reading_label}.cumulative_downward_settlement_mm",
                allow_zero=True,
            )
            reading_provenance = _numeric_provenance_map(
                reading["numeric_provenance"],
                f"{reading_label}.numeric_provenance",
                {"cumulative_downward_settlement_mm": settlement_mm},
                {"cumulative_downward_settlement_mm": "mm"},
                allow_zero_fields=frozenset(
                    {"cumulative_downward_settlement_mm"}
                ),
                invert_reported_sign_fields=(
                    frozenset({"cumulative_downward_settlement_mm"})
                    if sign_info.get("reported_sign_convention") == "negative_downward"
                    else frozenset()
                ),
            )
            if readings and reading_date <= readings[-1][0]:
                raise InputError(
                    f"{label}.readings must be in strictly increasing date order"
                )
            readings.append(
                (reading_date, settlement_mm, reading_provenance, sign_info)
            )

        intervals = []
        for (start_date, start_mm, _, _), (end_date, end_mm, _, _) in zip(
            readings, readings[1:]
        ):
            elapsed_days = (end_date - start_date).days
            change_mm = end_mm - start_mm
            intervals.append(
                {
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                    "elapsed_days": elapsed_days,
                    "change_mm": change_mm,
                    "rate_mm_per_day": change_mm / elapsed_days,
                }
            )
        if len(readings) < 2:
            missing_inputs.append(
                f"{point_id}: at least two dated readings are needed for a trend"
            )
        monitoring_results.append(
            {
                "id": point_id,
                "footing_id": footing_id,
                "evidence": point_evidence,
                "mapping_review": mapping_review,
                "status": (
                    "summarized"
                    if len(readings) >= 2
                    else "insufficient_readings_for_rate"
                ),
                "readings": [
                    {
                        "date": reading_date.isoformat(),
                        "cumulative_downward_settlement_mm": settlement_mm,
                        "numeric_provenance": provenance,
                        **sign_info,
                    }
                    for reading_date, settlement_mm, provenance, sign_info in readings
                ],
                "first_reading": (
                    {
                        "date": readings[0][0].isoformat(),
                        "cumulative_downward_settlement_mm": readings[0][1],
                        "numeric_provenance": readings[0][2],
                        **readings[0][3],
                    }
                    if readings
                    else None
                ),
                "latest_reading": (
                    {
                        "date": readings[-1][0].isoformat(),
                        "cumulative_downward_settlement_mm": readings[-1][1],
                        "numeric_provenance": readings[-1][2],
                        **readings[-1][3],
                    }
                    if readings
                    else None
                ),
                "interval_rates": intervals,
            }
        )
    missing_monitor_ids = [
        point_id
        for point_id in required_monitor_ids
        if point_id not in seen_monitor_ids
    ]
    for point_id in missing_monitor_ids:
        missing_inputs.append(
            f"required monitoring point {point_id} is not supplied"
        )

    raw_comparisons = _sequence(
        values.get("monitoring_comparisons", []), "monitoring_comparisons"
    )
    if len(raw_comparisons) > 500:
        raise InputError("monitoring_comparisons may contain at most 500 entries")
    points_by_id = {point["id"]: point for point in monitoring_results}
    seen_comparisons: set[tuple[frozenset[str], str]] = set()
    monitoring_comparisons: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_comparisons):
        label = f"monitoring_comparisons[{index}]"
        comparison = _mapping(raw, label)
        keys = {"point_a", "point_b", "date", "pair_evidence", "common_baseline_evidence"}
        _check_keys(comparison, keys, keys, label)
        point_a = _text(comparison["point_a"], f"{label}.point_a")
        point_b = _text(comparison["point_b"], f"{label}.point_b")
        if point_a == point_b or not {point_a, point_b} <= required_monitor_id_set:
            raise InputError(f"{label} must reference two distinct required monitoring points")
        date_text = _text(comparison["date"], f"{label}.date")
        try:
            comparison_date = date.fromisoformat(date_text)
        except ValueError as exc:
            raise InputError(f"{label}.date must use YYYY-MM-DD format") from exc
        if comparison_date.isoformat() != date_text:
            raise InputError(f"{label}.date must use YYYY-MM-DD format")
        pair_key = (frozenset((point_a, point_b)), date_text)
        if pair_key in seen_comparisons:
            raise InputError(f"{label} duplicates a monitoring comparison")
        seen_comparisons.add(pair_key)
        pair_evidence = _text(comparison["pair_evidence"], f"{label}.pair_evidence")
        baseline_evidence = _text(
            comparison["common_baseline_evidence"], f"{label}.common_baseline_evidence"
        )
        selected_readings = []
        for point_id in (point_a, point_b):
            point = points_by_id.get(point_id)
            selected_readings.append(
                next((reading for reading in point["readings"] if reading["date"] == date_text), None)
                if point is not None else None
            )
        reading_a, reading_b = selected_readings
        missing_points = [
            point_id for point_id, reading in zip((point_a, point_b), selected_readings)
            if reading is None
        ]
        if missing_points:
            missing_inputs.append(
                f"{point_a}-{point_b}: missing monitoring readings for {date_text}: "
                + ", ".join(missing_points)
            )
        monitoring_comparisons.append({
            "point_a": point_a,
            "point_b": point_b,
            "date": date_text,
            "pair_evidence": pair_evidence,
            "common_baseline_evidence": baseline_evidence,
            "reading_a": reading_a,
            "reading_b": reading_b,
            "difference_mm": (
                abs(reading_a["cumulative_downward_settlement_mm"]
                    - reading_b["cumulative_downward_settlement_mm"])
                if reading_a is not None and reading_b is not None else None
            ),
            "missing_point_ids": missing_points,
            "status": "not_assessed_missing_readings" if missing_points else "summarized",
        })

    missing_inputs = list(dict.fromkeys(missing_inputs))
    return {
        "assessment": (
            "Supplied immediate and 1-D primary settlement components, "
            "adjacent-footing comparisons, and monitoring rates"
        ),
        "status": "incomplete" if missing_inputs else "partial",
        "disposition": "not_a_full_compliance_finding",
        "footing_schedule_evidence": schedule_evidence,
        "adjacency_schedule_evidence": adjacency_evidence,
        "monitoring_schedule_evidence": monitoring_schedule_evidence,
        "total_settlement_limit_mm": total_limit,
        "total_settlement_limit_evidence": total_limit_evidence,
        "differential_settlement_limit_mm": differential_limit,
        "differential_settlement_limit_evidence": (
            differential_limit_evidence
        ),
        "numeric_provenance": criteria_provenance,
        "angular_distortion_limit": angular_limit,
        "angular_distortion_limit_evidence": angular_limit_evidence,
        "required_footing_ids": required_ids,
        "coverage": {
            "required_footing_ids": required_ids,
            "supplied_footing_ids": list(footing_inputs),
            "missing_footing_ids": [
                footing_id
                for footing_id in required_ids
                if footing_id not in footing_inputs
            ],
            "required_adjacent_pairs": list(required_pairs.values()),
            "supplied_adjacent_pairs": [
                {
                    "footing_a": pair["footing_a"],
                    "footing_b": pair["footing_b"],
                }
                for pair in pair_results
            ],
            "missing_adjacent_pairs": missing_pairs,
            "unexpected_adjacent_pairs": [
                {
                    "footing_a": pair["footing_a"],
                    "footing_b": pair["footing_b"],
                }
                for pair in pair_results
                if frozenset((pair["footing_a"], pair["footing_b"]))
                not in required_pairs
            ],
            "required_monitoring_point_ids": required_monitor_ids,
            "supplied_monitoring_point_ids": [
                point["id"] for point in monitoring_results
            ],
            "missing_monitoring_point_ids": missing_monitor_ids,
            "unexpected_monitoring_point_ids": [
                point["id"]
                for point in monitoring_results
                if point["id"] not in required_monitor_id_set
            ],
        },
        "footings": [footing_results[footing_id] for footing_id in required_ids],
        "adjacent_pairs": pair_results,
        "monitoring": {
            "status": (
                "summarized" if raw_monitoring else "not_provided"
            ),
            "points": monitoring_results,
            "comparisons": monitoring_comparisons,
            "interpretation": (
                "Rates summarize only supplied readings. No stability "
                "judgment is made because no stabilization criterion is applied. "
                "Selected same-date differences are observations since the supplied "
                "baseline, not predicted ultimate settlement or compliance checks. "
                "The cited point relationship and common baseline are not verified."
            ),
        },
        "staged_loading": {
            "source_description": staged_load_history,
            "status": "not_assessed",
            "missing_or_unverified": (
                "Dated quantitative load increments have not been supplied to this tool."
            ),
            "interpretation": (
                "Availability and cited evidence are caller declarations, not independently "
                "verified. This tool does not calculate staged or time-dependent settlement."
            ),
        },
        "missing_inputs": missing_inputs,
        "not_assessed": [
            "Secondary compression",
            "Consolidation time and remaining settlement",
            "Dated staged loads and time-dependent settlement",
            "Foundation-induced stress distribution",
            "Completeness or independent verification of cited source records",
            "Overall foundation adequacy",
        ],
        "interpretation": (
            "Only supplied immediate and primary consolidation components "
            "are combined. Missing footing inputs are not treated as zero. "
            "This report does not clear the foundation or verification item."
        ),
        "combination_assumption": (
            "The supplied immediate settlement is distinct from primary "
            "consolidation and both components use compatible footing, load, "
            "and reference bases; this is not independently verified."
        ),
    }


def report_json(report: Mapping[str, Any]) -> str:
    """Serialize a settlement report as finite JSON."""
    return json.dumps(report, indent=2, allow_nan=False)
