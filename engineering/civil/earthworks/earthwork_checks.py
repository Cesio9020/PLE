"""Limited-scope review of documented fill-compaction test records."""

from __future__ import annotations

from datetime import date
import math
from typing import Any

from engineering.common.validation import (
    InputError,
    check_keys,
    mapping,
    number,
    sequence,
    text,
)


def _id_list(value: object, label: str) -> list[str]:
    result = [
        text(item, f"{label}[{index}]")
        for index, item in enumerate(sequence(value, label))
    ]
    if len(set(result)) != len(result):
        raise InputError(f"{label} contains duplicate IDs")
    return result


def _method_key(value: str) -> str:
    return " ".join(value.casefold().split())


def _date(value: object, label: str) -> str:
    value_text = text(value, label)
    try:
        parsed = date.fromisoformat(value_text)
    except ValueError as exc:
        raise InputError(f"{label} must use YYYY-MM-DD format") from exc
    if parsed.isoformat() != value_text:
        raise InputError(f"{label} must use YYYY-MM-DD format")
    return value_text


def calculate_fill_compaction_acceptance(data: object) -> dict[str, Any]:
    """Compare field tests with explicitly supplied project criteria.

    The function does not infer acceptance thresholds, convert density units,
    or issue a formal material acceptance.
    """
    values = mapping(data, "input")
    required = {
        "test_schedule_evidence",
        "required_tests",
        "lot_schedule_evidence",
        "required_lot_ids",
        "lots",
        "tests",
    }
    optional = {"testing_frequency"}
    check_keys(values, required, required | optional, "input")

    test_schedule_evidence = text(
        values["test_schedule_evidence"], "test_schedule_evidence"
    )
    lot_schedule_evidence = text(
        values["lot_schedule_evidence"], "lot_schedule_evidence"
    )
    required_lot_ids = _id_list(values["required_lot_ids"], "required_lot_ids")
    if not required_lot_ids:
        raise InputError("required_lot_ids must contain at least one ID")
    required_lot_id_set = set(required_lot_ids)
    raw_required_tests = sequence(values["required_tests"], "required_tests")
    required_tests: dict[str, dict[str, str]] = {}
    required_test_keys = {"id", "lot_id", "lift_id", "location"}
    for index, raw_required_test in enumerate(raw_required_tests):
        label = f"required_tests[{index}]"
        required_test = mapping(raw_required_test, label)
        check_keys(required_test, required_test_keys, required_test_keys, label)
        test_id = text(required_test["id"], f"{label}.id")
        if test_id in required_tests:
            raise InputError(f"required_tests contains duplicate ID {test_id!r}")
        lot_id = text(required_test["lot_id"], f"{label}.lot_id")
        if lot_id not in required_lot_id_set:
            raise InputError(
                f"{label}.lot_id is not in required_lot_ids"
            )
        required_tests[test_id] = {
            "id": test_id,
            "lot_id": lot_id,
            "lift_id": text(required_test["lift_id"], f"{label}.lift_id"),
            "location": text(required_test["location"], f"{label}.location"),
        }
    required_test_ids = list(required_tests)
    required_test_id_set = set(required_test_ids)
    testing_frequency: dict[str, Any] | None = None
    raw_frequency = values.get("testing_frequency")
    if raw_frequency is not None:
        frequency = mapping(raw_frequency, "testing_frequency")
        frequency_rule_keys = {
            "maximum_area_sqft_per_test",
            "maximum_area_evidence",
            "minimum_tests_per_lift",
            "minimum_tests_evidence",
        }
        check_keys(
            frequency,
            set(),
            frequency_rule_keys,
            "testing_frequency",
        )
        has_area_limit = "maximum_area_sqft_per_test" in frequency
        has_area_evidence = "maximum_area_evidence" in frequency
        has_minimum_count = "minimum_tests_per_lift" in frequency
        has_minimum_evidence = "minimum_tests_evidence" in frequency
        if not has_area_limit and not has_minimum_count:
            raise InputError(
                "testing_frequency must include an area limit or a minimum "
                "tests-per-lift criterion"
            )
        if has_area_limit != has_area_evidence:
            raise InputError(
                "maximum_area_sqft_per_test and its evidence must be supplied "
                "together"
            )
        if has_minimum_count != has_minimum_evidence:
            raise InputError(
                "minimum_tests_per_lift and its evidence must be supplied "
                "together"
            )
        maximum_area = (
            number(
                frequency["maximum_area_sqft_per_test"],
                "testing_frequency.maximum_area_sqft_per_test",
            )
            if has_area_limit
            else None
        )
        maximum_area_evidence = (
            text(
                frequency["maximum_area_evidence"],
                "testing_frequency.maximum_area_evidence",
            )
            if has_area_evidence
            else None
        )
        minimum_count: int | None = None
        minimum_count_evidence: str | None = None
        if has_minimum_count:
            raw_minimum_count = number(
                frequency["minimum_tests_per_lift"],
                "testing_frequency.minimum_tests_per_lift",
            )
            if not raw_minimum_count.is_integer():
                raise InputError(
                    "testing_frequency.minimum_tests_per_lift must be an "
                    "integer"
                )
            minimum_count = int(raw_minimum_count)
            if minimum_count < 1:
                raise InputError(
                    "testing_frequency.minimum_tests_per_lift must be "
                    "greater than zero"
                )
            minimum_count_evidence = text(
                frequency["minimum_tests_evidence"],
                "testing_frequency.minimum_tests_evidence",
            )
        testing_frequency = {
            "maximum_area_sqft_per_test": maximum_area,
            "maximum_area_evidence": maximum_area_evidence,
            "minimum_tests_per_lift": minimum_count,
            "minimum_tests_evidence": minimum_count_evidence,
        }

    missing_inputs: list[str] = []
    raw_lots = sequence(values["lots"], "lots")
    lot_criteria: dict[str, dict[str, Any]] = {}
    lot_keys = {
        "id",
        "material_source",
        "material_source_evidence",
        "reference_proctor_method",
        "reference_proctor_evidence",
        "maximum_dry_density",
        "density_unit",
        "maximum_dry_density_evidence",
        "minimum_relative_compaction_percent",
        "compaction_criterion_evidence",
        "moisture_criterion_evidence",
        "allowed_field_test_methods",
        "field_method_criterion_evidence",
        "lifts",
    }
    moisture_keys = {
        "minimum_moisture_percent",
        "maximum_moisture_percent",
        "optimum_moisture_percent",
        "optimum_moisture_evidence",
        "moisture_tolerance_below_optimum_percent",
        "moisture_tolerance_above_optimum_percent",
    }
    for index, raw_lot in enumerate(raw_lots):
        label = f"lots[{index}]"
        lot = mapping(raw_lot, label)
        check_keys(lot, lot_keys, lot_keys | moisture_keys, label)
        lot_id = text(lot["id"], f"{label}.id")
        if lot_id in lot_criteria:
            raise InputError(f"duplicate lot criteria for {lot_id!r}")

        material_source = (
            text(lot["material_source"], f"{label}.material_source")
            if lot["material_source"] is not None
            else None
        )
        material_source_evidence = text(
            lot["material_source_evidence"],
            f"{label}.material_source_evidence",
        )
        if material_source is None:
            missing_inputs.append(
                f"{lot_id}: the Proctor reference material source is not "
                "established"
            )
        reference_method = text(
            lot["reference_proctor_method"],
            f"{label}.reference_proctor_method",
        )
        reference_evidence = text(
            lot["reference_proctor_evidence"],
            f"{label}.reference_proctor_evidence",
        )
        maximum_density = number(
            lot["maximum_dry_density"], f"{label}.maximum_dry_density"
        )
        density_unit = text(lot["density_unit"], f"{label}.density_unit")
        maximum_density_evidence = text(
            lot["maximum_dry_density_evidence"],
            f"{label}.maximum_dry_density_evidence",
        )
        minimum_compaction = number(
            lot["minimum_relative_compaction_percent"],
            f"{label}.minimum_relative_compaction_percent",
        )
        compaction_evidence = text(
            lot["compaction_criterion_evidence"],
            f"{label}.compaction_criterion_evidence",
        )
        moisture_evidence = text(
            lot["moisture_criterion_evidence"],
            f"{label}.moisture_criterion_evidence",
        )
        absolute_moisture_keys = {
            "minimum_moisture_percent",
            "maximum_moisture_percent",
        }
        relative_moisture_keys = {
            "optimum_moisture_percent",
            "optimum_moisture_evidence",
            "moisture_tolerance_below_optimum_percent",
            "moisture_tolerance_above_optimum_percent",
        }
        has_absolute_limits = bool(absolute_moisture_keys & lot.keys())
        has_relative_limits = bool(relative_moisture_keys & lot.keys())
        if has_absolute_limits == has_relative_limits:
            raise InputError(
                f"{label} must provide either absolute moisture limits or "
                "tolerances relative to the Proctor optimum, but not both"
            )
        if has_absolute_limits:
            if not absolute_moisture_keys.issubset(lot.keys()):
                raise InputError(
                    f"{label} must provide both minimum_moisture_percent "
                    "and maximum_moisture_percent"
                )
            minimum_moisture = number(
                lot["minimum_moisture_percent"],
                f"{label}.minimum_moisture_percent",
                allow_zero=True,
            )
            maximum_moisture = number(
                lot["maximum_moisture_percent"],
                f"{label}.maximum_moisture_percent",
                allow_zero=True,
            )
            if minimum_moisture > maximum_moisture:
                raise InputError(
                    f"{label}.minimum_moisture_percent must not exceed "
                    "maximum_moisture_percent"
                )
            optimum_moisture = None
            optimum_moisture_evidence = None
            tolerance_below_optimum = None
            tolerance_above_optimum = None
            moisture_limit_basis = "absolute"
        else:
            if not relative_moisture_keys.issubset(lot.keys()):
                raise InputError(
                    f"{label} must provide Proctor optimum, its evidence, "
                    "and both moisture tolerances"
                )
            optimum_moisture = number(
                lot["optimum_moisture_percent"],
                f"{label}.optimum_moisture_percent",
                allow_zero=True,
            )
            optimum_moisture_evidence = text(
                lot["optimum_moisture_evidence"],
                f"{label}.optimum_moisture_evidence",
            )
            tolerance_below_optimum = number(
                lot["moisture_tolerance_below_optimum_percent"],
                f"{label}.moisture_tolerance_below_optimum_percent",
                allow_zero=True,
            )
            tolerance_above_optimum = number(
                lot["moisture_tolerance_above_optimum_percent"],
                f"{label}.moisture_tolerance_above_optimum_percent",
                allow_zero=True,
            )
            minimum_moisture = optimum_moisture - tolerance_below_optimum
            maximum_moisture = optimum_moisture + tolerance_above_optimum
            moisture_limit_basis = "relative_to_proctor_optimum"
        raw_methods = sequence(
            lot["allowed_field_test_methods"],
            f"{label}.allowed_field_test_methods",
        )
        allowed_methods = [
            text(method, f"{label}.allowed_field_test_methods[{method_index}]")
            for method_index, method in enumerate(raw_methods)
        ]
        if not allowed_methods:
            raise InputError(
                f"{label}.allowed_field_test_methods must contain at least "
                "one method"
            )
        if len({_method_key(method) for method in allowed_methods}) != len(
            allowed_methods
        ):
            raise InputError(
                f"{label}.allowed_field_test_methods contains duplicates"
            )
        field_method_evidence = text(
            lot["field_method_criterion_evidence"],
            f"{label}.field_method_criterion_evidence",
        )
        raw_lifts = sequence(lot["lifts"], f"{label}.lifts")
        lifts: list[dict[str, Any]] = []
        seen_lift_ids: set[str] = set()
        for lift_index, raw_lift in enumerate(raw_lifts):
            lift_label = f"{label}.lifts[{lift_index}]"
            lift = mapping(raw_lift, lift_label)
            lift_keys = {"id", "area_sqft", "evidence"}
            check_keys(lift, lift_keys, lift_keys, lift_label)
            lift_id = text(lift["id"], f"{lift_label}.id")
            if lift_id in seen_lift_ids:
                raise InputError(f"{label}.lifts contains duplicate ID {lift_id!r}")
            seen_lift_ids.add(lift_id)
            lifts.append(
                {
                    "id": lift_id,
                    "area_sqft": number(
                        lift["area_sqft"], f"{lift_label}.area_sqft"
                    ),
                    "evidence": text(
                        lift["evidence"], f"{lift_label}.evidence"
                    ),
                }
            )
        lot_criteria[lot_id] = {
            "id": lot_id,
            "material_source": material_source,
            "material_source_evidence": material_source_evidence,
            "reference_proctor_method": reference_method,
            "reference_proctor_evidence": reference_evidence,
            "maximum_dry_density": maximum_density,
            "density_unit": density_unit,
            "maximum_dry_density_evidence": maximum_density_evidence,
            "minimum_relative_compaction_percent": minimum_compaction,
            "compaction_criterion_evidence": compaction_evidence,
            "minimum_moisture_percent": minimum_moisture,
            "maximum_moisture_percent": maximum_moisture,
            "moisture_limit_basis": moisture_limit_basis,
            "optimum_moisture_percent": optimum_moisture,
            "optimum_moisture_evidence": optimum_moisture_evidence,
            "moisture_tolerance_below_optimum_percent": (
                tolerance_below_optimum
            ),
            "moisture_tolerance_above_optimum_percent": (
                tolerance_above_optimum
            ),
            "moisture_criterion_evidence": moisture_evidence,
            "allowed_field_test_methods": allowed_methods,
            "field_method_criterion_evidence": field_method_evidence,
            "lifts": lifts,
            "lift_ids": seen_lift_ids,
        }

    supplied_lot_ids = set(lot_criteria)
    missing_lot_ids = [
        lot_id for lot_id in required_lot_ids if lot_id not in supplied_lot_ids
    ]
    unexpected_lot_ids = [
        lot_id for lot_id in lot_criteria if lot_id not in required_lot_id_set
    ]
    for lot_id in missing_lot_ids:
        missing_inputs.append(f"{lot_id}: lot acceptance criteria are not supplied")
    for lot_id in unexpected_lot_ids:
        missing_inputs.append(
            f"{lot_id}: lot criteria are not in the expected lot schedule"
        )
    if testing_frequency is None:
        missing_inputs.append(
            "project testing-frequency criteria are not supplied"
        )
    for lot_id, criteria in lot_criteria.items():
        if not criteria["lifts"]:
            missing_inputs.append(f"{lot_id}: lift area schedule is not supplied")
    if not required_tests:
        missing_inputs.append(
            "expected test schedule is not supplied; test coverage is not assessed"
        )
    for test_id, expected_test in required_tests.items():
        criteria = lot_criteria.get(expected_test["lot_id"])
        if criteria is not None and expected_test["lift_id"] not in criteria["lift_ids"]:
            missing_inputs.append(
                f"{test_id}: scheduled lift is absent from the lot lift schedule"
            )

    raw_tests = sequence(values["tests"], "tests")
    tests: list[dict[str, Any]] = []
    seen_test_ids: set[str] = set()
    tests_by_lot: dict[str, list[str]] = {}
    qualifying_tests_by_lift: dict[tuple[str, str], list[str]] = {}
    qualifying_locations_by_lift: dict[tuple[str, str], set[str]] = {}
    test_schedule_mismatches: list[dict[str, str]] = []
    for index, raw_test in enumerate(raw_tests):
        label = f"tests[{index}]"
        test = mapping(raw_test, label)
        test_keys = {
            "id",
            "lot_id",
            "lift_id",
            "location",
            "date",
            "field_test_method",
            "reference_proctor_method",
            "field_dry_density",
            "density_unit",
            "moisture_percent",
            "evidence",
        }
        check_keys(
            test, test_keys, test_keys | {"material_source", "reassessment_evidence"}, label
        )
        test_id = text(test["id"], f"{label}.id")
        if test_id in seen_test_ids:
            raise InputError(f"duplicate test record {test_id!r}")
        seen_test_ids.add(test_id)
        lot_id = text(test["lot_id"], f"{label}.lot_id")
        lift_id = text(test["lift_id"], f"{label}.lift_id")
        material_source = (
            text(test["material_source"], f"{label}.material_source")
            if test.get("material_source") is not None
            else None
        )
        location = text(test["location"], f"{label}.location")
        test_date = _date(test["date"], f"{label}.date")
        field_method = text(test["field_test_method"], f"{label}.field_test_method")
        used_reference_method = text(
            test["reference_proctor_method"],
            f"{label}.reference_proctor_method",
        )
        field_density = number(
            test["field_dry_density"], f"{label}.field_dry_density"
        )
        test_density_unit = text(
            test["density_unit"], f"{label}.density_unit"
        )
        moisture = number(
            test["moisture_percent"],
            f"{label}.moisture_percent",
            allow_zero=True,
        )
        evidence = text(test["evidence"], f"{label}.evidence")
        reassessment_evidence = (
            text(test["reassessment_evidence"], f"{label}.reassessment_evidence")
            if "reassessment_evidence" in test
            else None
        )

        if not required_tests:
            test_schedule_status = "not_assessed_missing_expected_schedule"
        elif test_id not in required_test_id_set:
            missing_inputs.append(
                f"{test_id}: test record is not in the expected test schedule"
            )
            test_schedule_status = "not_in_expected_schedule"
        else:
            expected_test = required_tests[test_id]
            location_matches = (
                " ".join(location.casefold().split())
                == " ".join(expected_test["location"].casefold().split())
            )
            lot_matches = lot_id == expected_test["lot_id"]
            lift_matches = lift_id == expected_test["lift_id"]
            if not location_matches or not lot_matches or not lift_matches:
                schedule_mismatch = {
                    "id": test_id,
                    "expected_lot_id": expected_test["lot_id"],
                    "actual_lot_id": lot_id,
                    "expected_lift_id": expected_test["lift_id"],
                    "actual_lift_id": lift_id,
                    "expected_location": expected_test["location"],
                    "actual_location": location,
                }
                test_schedule_mismatches.append(schedule_mismatch)
                missing_inputs.append(
                    f"{test_id}: recorded lot, lift, or location conflicts "
                    "with the expected test schedule"
                )
                test_schedule_status = "conflicts_with_expected_schedule"
            else:
                test_schedule_status = "matches_expected_schedule"
        tests_by_lot.setdefault(lot_id, []).append(test_id)
        criteria = lot_criteria.get(lot_id)
        if criteria is None:
            missing_inputs.append(
                f"{test_id}: acceptance criteria for lot {lot_id} are not supplied"
            )
            tests.append(
                {
                    "id": test_id,
                    "lot_id": lot_id,
                    "lift_id": lift_id,
                    "material_source": material_source,
                    "location": location,
                    "schedule_status": test_schedule_status,
                    "date": test_date,
                    "field_test_method": field_method,
                    "reference_proctor_method": used_reference_method,
                    "field_dry_density": field_density,
                    "density_unit": test_density_unit,
                    "moisture_percent": moisture,
                    "evidence": evidence,
                    "relative_compaction_percent": None,
                    "comparison_basis": "not_assessed",
                    "reassessment_evidence": reassessment_evidence,
                    "test_method_status": "not_assessed_missing_lot_criteria",
                    "proctor_method_status": "not_assessed_missing_lot_criteria",
                    "density_unit_status": "not_assessed_missing_lot_criteria",
                    "compaction_status": "not_assessed_missing_lot_criteria",
                    "moisture_status": "not_assessed_missing_lot_criteria",
                    "outcome": "not_assessed",
                }
            )
            continue

        method_is_allowed = _method_key(field_method) in {
            _method_key(method)
            for method in criteria["allowed_field_test_methods"]
        }
        if (
            test_schedule_status == "matches_expected_schedule"
            and method_is_allowed
            and lift_id in criteria["lift_ids"]
        ):
            qualifying_tests_by_lift.setdefault(
                (lot_id, lift_id), []
            ).append(test_id)
            qualifying_locations_by_lift.setdefault(
                (lot_id, lift_id), set()
            ).add(_method_key(location))
        test_method_status = (
            "meets_recorded_method_criteria"
            if method_is_allowed
            else "not_in_allowed_field_test_methods"
        )
        proctor_matches = (
            _method_key(used_reference_method)
            == _method_key(criteria["reference_proctor_method"])
        )
        proctor_status = (
            "matches_lot_reference"
            if proctor_matches
            else "does_not_match_lot_reference"
        )
        density_units_match = (
            test_density_unit.casefold()
            == criteria["density_unit"].casefold()
        )
        density_unit_status = (
            "matches_lot_reference"
            if density_units_match
            else "does_not_match_lot_reference"
        )
        if criteria["material_source"] is None:
            material_source_status = "not_assessed_lot_source_not_established"
            material_source_matches = False
        elif material_source is None:
            material_source_status = "not_reported"
            material_source_matches = False
        else:
            material_source_matches = (
                _method_key(material_source)
                == _method_key(criteria["material_source"])
            )
            material_source_status = (
                "matches_lot_reference"
                if material_source_matches
                else "does_not_match_lot_reference"
            )
        relative_compaction: float | None = None
        comparison_basis = "not_assessed"
        if not material_source_matches:
            compaction_status = "not_assessed_material_source_mismatch_or_missing"
        elif not proctor_matches and reassessment_evidence is None:
            compaction_status = "not_assessed_proctor_method_mismatch"
        elif not density_units_match:
            compaction_status = "not_assessed_density_unit_mismatch"
        else:
            relative_compaction = (
                field_density / criteria["maximum_dry_density"] * 100
            )
            if not math.isfinite(relative_compaction):
                raise InputError(f"{label} relative compaction is not finite")
            comparison_basis = (
                "reported_lot_reference"
                if proctor_matches
                else "reassessed_against_lot_reference"
            )
            compaction_status = (
                "meets_recorded_criterion"
                if relative_compaction
                >= criteria["minimum_relative_compaction_percent"]
                else "below_minimum"
            )
        moisture_status = (
            "not_assessed_material_source_mismatch_or_missing"
            if not material_source_matches
            else (
                "within_recorded_range"
                if criteria["minimum_moisture_percent"]
                <= moisture
                <= criteria["maximum_moisture_percent"]
                else "outside_recorded_range"
            )
        )

        has_failure = (
            not method_is_allowed
            or (
                density_units_match
                and relative_compaction is not None
                and relative_compaction
                < criteria["minimum_relative_compaction_percent"]
            )
            or moisture_status == "outside_recorded_range"
        )
        has_unassessed = relative_compaction is None
        outcome = (
            "does_not_meet_recorded_criteria"
            if has_failure
            else "not_assessed"
            if has_unassessed
            else "meets_recorded_criteria"
        )
        if not density_units_match:
            missing_inputs.append(
                f"{test_id}: field and reference density units differ"
            )
        if not proctor_matches:
            missing_inputs.append(
                f"{test_id}: reference Proctor method does not match lot criteria"
            )
        if not material_source_matches:
            missing_inputs.append(
                f"{test_id}: material source is missing or does not match "
                "the lot's Proctor reference"
            )
        if lift_id not in criteria["lift_ids"]:
            missing_inputs.append(
                f"{test_id}: recorded lift is absent from the lot lift schedule"
            )

        tests.append(
            {
                "id": test_id,
                "lot_id": lot_id,
                "lift_id": lift_id,
                "material_source": material_source,
                "location": location,
                "schedule_status": test_schedule_status,
                "date": test_date,
                "field_test_method": field_method,
                "reference_proctor_method": used_reference_method,
                "field_dry_density": field_density,
                "density_unit": test_density_unit,
                "moisture_percent": moisture,
                "evidence": evidence,
                "relative_compaction_percent": relative_compaction,
                "comparison_basis": comparison_basis,
                "reassessment_evidence": reassessment_evidence,
                "test_method_status": test_method_status,
                "proctor_method_status": proctor_status,
                "density_unit_status": density_unit_status,
                "material_source_status": material_source_status,
                "compaction_status": compaction_status,
                "moisture_status": moisture_status,
                "outcome": outcome,
            }
        )

    missing_test_ids = [
        test_id
        for test_id in required_test_ids
        if test_id not in seen_test_ids
    ]
    for test_id in missing_test_ids:
        missing_inputs.append(f"{test_id}: required test record is not supplied")

    lots_without_tests = [
        lot_id
        for lot_id in required_lot_ids
        if not tests_by_lot.get(lot_id)
    ]
    for lot_id in lots_without_tests:
        missing_inputs.append(f"{lot_id}: no test records are supplied")

    lift_sampling: list[dict[str, Any]] = []
    frequency_failure = False
    for lot_id, criteria in lot_criteria.items():
        for lift in criteria["lifts"]:
            sampling: dict[str, Any] = {
                "lot_id": lot_id,
                "lift_id": lift["id"],
                "area_sqft": lift["area_sqft"],
                "area_evidence": lift["evidence"],
                "test_ids": qualifying_tests_by_lift.get(
                    (lot_id, lift["id"]), []
                ),
                "qualifying_test_record_count": len(
                    qualifying_tests_by_lift.get((lot_id, lift["id"]), [])
                ),
                "distinct_qualifying_location_count": len(
                    qualifying_locations_by_lift.get(
                        (lot_id, lift["id"]), set()
                    )
                ),
                "required_test_count": None,
                "frequency_evidence": None,
                "status": "not_assessed",
            }
            if testing_frequency is None:
                sampling["status"] = "not_assessed_missing_frequency_criteria"
            elif not required_tests:
                sampling["status"] = "not_assessed_missing_test_schedule"
            else:
                area_based_count = 0
                if testing_frequency["maximum_area_sqft_per_test"] is not None:
                    area_test_ratio = lift["area_sqft"] / testing_frequency[
                        "maximum_area_sqft_per_test"
                    ]
                    if not math.isfinite(area_test_ratio):
                        raise InputError(
                            f"{lot_id}/{lift['id']} required test count is "
                            "not finite"
                        )
                    area_based_count = math.ceil(area_test_ratio)
                required_count = max(
                    area_based_count,
                    testing_frequency["minimum_tests_per_lift"] or 0,
                )
                sampling["required_test_count"] = required_count
                sampling["frequency_evidence"] = {
                    "area_rule": testing_frequency["maximum_area_evidence"],
                    "minimum_count_rule": testing_frequency[
                        "minimum_tests_evidence"
                    ],
                }
                if (
                    sampling["distinct_qualifying_location_count"]
                    < required_count
                ):
                    sampling["status"] = "insufficient_test_count"
                    frequency_failure = True
                else:
                    sampling["status"] = "meets_recorded_frequency"
            lift_sampling.append(sampling)

    missing_inputs = list(dict.fromkeys(missing_inputs))
    test_outcomes = [test["outcome"] for test in tests]
    if frequency_failure or any(
        outcome == "does_not_meet_recorded_criteria"
        for outcome in test_outcomes
    ):
        criteria_outcome = "does_not_meet_recorded_criteria"
    elif missing_inputs or any(
        outcome == "not_assessed" for outcome in test_outcomes
    ):
        criteria_outcome = "not_assessed"
    else:
        criteria_outcome = "all_supplied_tests_meet_recorded_criteria"

    lot_results = []
    for lot_id, criteria in lot_criteria.items():
        lot_tests = [
            test for test in tests if test["lot_id"] == lot_id
        ]
        lot_sampling = [
            sampling
            for sampling in lift_sampling
            if sampling["lot_id"] == lot_id
        ]
        lot_outcomes = [test["outcome"] for test in lot_tests]
        if (
            "does_not_meet_recorded_criteria" in lot_outcomes
            or any(
                sampling["status"] == "insufficient_test_count"
                for sampling in lot_sampling
            )
        ):
            lot_outcome = "does_not_meet_recorded_criteria"
        elif not lot_outcomes:
            lot_outcome = "not_assessed_no_test_records"
        elif (
            bool(lot_sampling)
            and all(
                test["lift_id"] in criteria["lift_ids"]
                for test in lot_tests
            )
            and all(outcome == "meets_recorded_criteria" for outcome in lot_outcomes)
            and all(
                test["proctor_method_status"] == "matches_lot_reference"
                for test in lot_tests
            )
            and all(
                sampling["status"] == "meets_recorded_frequency"
                for sampling in lot_sampling
            )
        ):
            lot_outcome = "all_supplied_tests_meet_recorded_criteria"
        else:
            lot_outcome = "not_assessed"
        lot_results.append(
            {
                **{
                    key: value
                    for key, value in criteria.items()
                    if key != "lift_ids"
                },
                "test_ids": [test["id"] for test in lot_tests],
                "lift_sampling": lot_sampling,
                "outcome": lot_outcome,
            }
        )

    return {
        "assessment": (
            "Supplied fill-compaction field tests against recorded lot "
            "criteria"
        ),
        "status": "incomplete" if missing_inputs else "partial",
        "criteria_outcome": criteria_outcome,
        "disposition": "not_a_formal_material_acceptance",
        "test_schedule_evidence": test_schedule_evidence,
        "lot_schedule_evidence": lot_schedule_evidence,
        "testing_frequency": testing_frequency,
        "required_test_ids": required_test_ids,
        "required_tests": list(required_tests.values()),
        "required_lot_ids": required_lot_ids,
        "coverage": {
            "required_test_ids": required_test_ids,
            "supplied_test_ids": [
                test["id"] for test in tests
            ],
            "missing_test_ids": missing_test_ids,
            "unexpected_test_ids": [
                test["id"]
                for test in tests
                if required_tests and test["id"] not in required_test_id_set
            ],
            "test_schedule_mismatches": test_schedule_mismatches,
            "required_lot_ids": required_lot_ids,
            "supplied_lot_ids": list(lot_criteria),
            "missing_lot_ids": missing_lot_ids,
            "unexpected_lot_ids": unexpected_lot_ids,
            "lots_without_tests": lots_without_tests,
            "lift_sampling": lift_sampling,
        },
        "lots": lot_results,
        "tests": tests,
        "missing_inputs": missing_inputs,
        "not_assessed": [
            "Spatial coverage beyond the supplied scheduled test locations",
            "Test frequency when its criteria, lift areas, or independent test "
            "schedule are unavailable",
            "Required test-strip approval, prior-lift acceptance, lift "
            "thickness, proof-rolling, subgrade preparation, and other "
            "construction hold points",
            "Whether cited source documents or test results are authentic",
            "Formal material acceptance or engineering approval",
        ],
        "interpretation": (
            "Results compare only the supplied field test values and "
            "project-provided criteria. A test meeting these recorded "
            "criteria is not, by itself, formal acceptance of the fill."
        ),
    }
