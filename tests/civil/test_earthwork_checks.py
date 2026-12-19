"""Synthetic tests for limited fill-compaction acceptance checks."""

import unittest

from engineering.civil.earthworks.earthwork_checks import (
    calculate_fill_compaction_acceptance,
)
from engineering.common.validation import InputError


def sample_review() -> dict[str, object]:
    return {
        "test_schedule_evidence": "density test register, sheet 1",
        "required_tests": [
            {
                "id": "T-01",
                "lot_id": "LOT-A",
                "lift_id": "LIFT-2",
                "location": "Grid A-1, lift 2",
            },
            {
                "id": "T-02",
                "lot_id": "LOT-A",
                "lift_id": "LIFT-2",
                "location": "Grid A-2, lift 2",
            },
            {
                "id": "T-03",
                "lot_id": "LOT-A",
                "lift_id": "LIFT-2",
                "location": "Grid A-3, lift 2",
            },
        ],
        "lot_schedule_evidence": "earthwork plan, sheet C-101",
        "required_lot_ids": ["LOT-A"],
        "testing_frequency": {
            "maximum_area_sqft_per_test": 5000.0,
            "maximum_area_evidence": "earthwork specification, section 3.4.B",
            "minimum_tests_per_lift": 3,
            "minimum_tests_evidence": (
                "earthwork specification, section 3.6.A"
            ),
        },
        "lots": [
            {
                "id": "LOT-A",
                "material_source": "Larchwood Pit",
                "material_source_evidence": (
                    "approved borrow-source submittal, page 1"
                ),
                "reference_proctor_method": "ASTM D1557",
                "reference_proctor_evidence": (
                    "approved Proctor report, page 2"
                ),
                "maximum_dry_density": 120.0,
                "density_unit": "pcf",
                "maximum_dry_density_evidence": (
                    "approved Proctor report, page 3"
                ),
                "minimum_relative_compaction_percent": 95.0,
                "compaction_criterion_evidence": (
                    "earthwork specification, section 31 20 00"
                ),
                "minimum_moisture_percent": 8.0,
                "maximum_moisture_percent": 12.0,
                "moisture_criterion_evidence": (
                    "earthwork specification, section 31 20 00"
                ),
                "allowed_field_test_methods": ["ASTM D6938"],
                "field_method_criterion_evidence": (
                    "earthwork specification, section 31 20 00"
                ),
                "lifts": [
                    {
                        "id": "LIFT-2",
                        "area_sqft": 10000.0,
                        "evidence": "earthwork plan, sheet C-101",
                    }
                ],
            }
        ],
        "tests": [
            {
                "id": "T-01",
                "lot_id": "LOT-A",
                "lift_id": "LIFT-2",
                "material_source": "Larchwood Pit",
                "location": "Grid A-1, lift 2",
                "date": "2025-01-10",
                "field_test_method": "ASTM D6938",
                "reference_proctor_method": "ASTM D1557",
                "field_dry_density": 114.0,
                "density_unit": "pcf",
                "moisture_percent": 10.0,
                "evidence": "field test report, page 1",
            },
            {
                "id": "T-02",
                "lot_id": "LOT-A",
                "lift_id": "LIFT-2",
                "material_source": "Larchwood Pit",
                "location": "Grid A-2, lift 2",
                "date": "2025-01-11",
                "field_test_method": "ASTM D6938",
                "reference_proctor_method": "ASTM D1557",
                "field_dry_density": 110.0,
                "density_unit": "pcf",
                "moisture_percent": 13.0,
                "evidence": "field test report, page 2",
            },
            {
                "id": "T-03",
                "lot_id": "LOT-A",
                "lift_id": "LIFT-2",
                "material_source": "Larchwood Pit",
                "location": "Grid A-3, lift 2",
                "date": "2025-01-12",
                "field_test_method": "ASTM D6938",
                "reference_proctor_method": "ASTM D1557",
                "field_dry_density": 116.0,
                "density_unit": "pcf",
                "moisture_percent": 11.0,
                "evidence": "field test report, page 3",
            },
        ],
    }


class FillCompactionAcceptanceTests(unittest.TestCase):
    def test_computes_relative_compaction_and_checks_recorded_criteria(self) -> None:
        report = calculate_fill_compaction_acceptance(sample_review())

        self.assertEqual(report["status"], "partial")
        self.assertEqual(
            report["criteria_outcome"], "does_not_meet_recorded_criteria"
        )
        self.assertEqual(
            report["lots"][0]["outcome"],
            "does_not_meet_recorded_criteria",
        )
        self.assertEqual(report["disposition"], "not_a_formal_material_acceptance")
        self.assertAlmostEqual(
            report["tests"][0]["relative_compaction_percent"], 95.0
        )
        self.assertEqual(
            report["tests"][0]["outcome"], "meets_recorded_criteria"
        )
        self.assertEqual(
            report["tests"][1]["compaction_status"], "below_minimum"
        )
        self.assertEqual(
            report["tests"][1]["moisture_status"], "outside_recorded_range"
        )

    def test_missing_and_unexpected_schedule_entries_are_reported(self) -> None:
        data = sample_review()
        data["required_tests"] = [
            {
                "id": "T-01",
                "lot_id": "LOT-A",
                "lift_id": "LIFT-2",
                "location": "Grid A-1, lift 2",
            },
            {
                "id": "T-03",
                "lot_id": "LOT-B",
                "lift_id": "LIFT-2",
                "location": "Grid B-1, lift 2",
            },
        ]
        data["required_lot_ids"] = ["LOT-A", "LOT-B"]
        data["tests"] = [data["tests"][0]]
        data["tests"][0]["id"] = "T-UNLISTED"

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(
            report["coverage"]["missing_test_ids"], ["T-01", "T-03"]
        )
        self.assertEqual(
            report["coverage"]["unexpected_test_ids"], ["T-UNLISTED"]
        )
        self.assertEqual(report["coverage"]["missing_lot_ids"], ["LOT-B"])
        self.assertEqual(report["coverage"]["lots_without_tests"], ["LOT-B"])

    def test_test_frequency_is_checked_per_lift(self) -> None:
        report = calculate_fill_compaction_acceptance(sample_review())

        sampling = report["coverage"]["lift_sampling"][0]
        self.assertEqual(sampling["required_test_count"], 3)
        self.assertEqual(sampling["qualifying_test_record_count"], 3)
        self.assertEqual(sampling["distinct_qualifying_location_count"], 3)
        self.assertEqual(sampling["status"], "meets_recorded_frequency")

    def test_passing_tests_cannot_assess_lot_without_lift_schedule(self) -> None:
        data = sample_review()
        data["lots"][0]["lifts"] = []
        data["tests"][1]["field_dry_density"] = 115.0
        data["tests"][1]["moisture_percent"] = 10.0

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["criteria_outcome"], "not_assessed")
        self.assertEqual(report["lots"][0]["outcome"], "not_assessed")

    def test_passing_test_on_unlisted_lift_does_not_pass_lot(self) -> None:
        data = sample_review()
        data["tests"][1]["field_dry_density"] = 115.0
        data["tests"][1]["moisture_percent"] = 10.0
        data["required_tests"].append(
            {
                "id": "T-04",
                "lot_id": "LOT-A",
                "lift_id": "LIFT-3",
                "location": "Grid A-4, lift 3",
            }
        )
        test = dict(data["tests"][0])
        test.update(id="T-04", lift_id="LIFT-3", location="Grid A-4, lift 3")
        data["tests"].append(test)

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["lots"][0]["outcome"], "not_assessed")

    def test_repeated_test_location_does_not_increase_sampling_coverage(self) -> None:
        data = sample_review()
        data["required_tests"][2]["location"] = "Grid A-2, lift 2"
        data["tests"][2]["location"] = "Grid A-2, lift 2"

        report = calculate_fill_compaction_acceptance(data)

        sampling = report["coverage"]["lift_sampling"][0]
        self.assertEqual(sampling["qualifying_test_record_count"], 3)
        self.assertEqual(sampling["distinct_qualifying_location_count"], 2)
        self.assertEqual(sampling["status"], "insufficient_test_count")

    def test_moisture_offsets_are_applied_to_the_proctor_optimum(self) -> None:
        data = sample_review()
        lot = data["lots"][0]
        lot.pop("minimum_moisture_percent")
        lot.pop("maximum_moisture_percent")
        lot["optimum_moisture_percent"] = 10.0
        lot["optimum_moisture_evidence"] = "Proctor report, page 2"
        lot["moisture_tolerance_below_optimum_percent"] = 2.0
        lot["moisture_tolerance_above_optimum_percent"] = 1.0

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(
            report["lots"][0]["moisture_limit_basis"],
            "relative_to_proctor_optimum",
        )
        self.assertEqual(
            report["lots"][0]["minimum_moisture_percent"], 8.0
        )
        self.assertEqual(
            report["lots"][0]["maximum_moisture_percent"], 11.0
        )
        self.assertEqual(
            report["tests"][1]["moisture_status"], "outside_recorded_range"
        )

    def test_minimum_tests_per_lift_works_without_area_rule(self) -> None:
        data = sample_review()
        data["testing_frequency"] = {
            "minimum_tests_per_lift": 3,
            "minimum_tests_evidence": "earthwork specification, section 3.6.A",
        }

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(
            report["coverage"]["lift_sampling"][0]["required_test_count"], 3
        )
        self.assertEqual(
            report["coverage"]["lift_sampling"][0]["status"],
            "meets_recorded_frequency",
        )

    def test_insufficient_tests_for_lift_fail_frequency_criterion(self) -> None:
        data = sample_review()
        data["tests"] = data["tests"][:2]

        report = calculate_fill_compaction_acceptance(data)

        sampling = report["coverage"]["lift_sampling"][0]
        self.assertEqual(sampling["distinct_qualifying_location_count"], 2)
        self.assertEqual(sampling["status"], "insufficient_test_count")
        self.assertEqual(
            report["criteria_outcome"], "does_not_meet_recorded_criteria"
        )
        self.assertEqual(
            report["lots"][0]["outcome"],
            "does_not_meet_recorded_criteria",
        )

    def test_missing_expected_schedule_is_not_counted_as_unexpected_tests(self) -> None:
        data = sample_review()
        data["required_tests"] = []

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(report["coverage"]["unexpected_test_ids"], [])
        self.assertEqual(
            report["tests"][0]["schedule_status"],
            "not_assessed_missing_expected_schedule",
        )
        self.assertEqual(
            report["coverage"]["lift_sampling"][0]["status"],
            "not_assessed_missing_test_schedule",
        )

    def test_material_source_mismatch_prevents_compaction_comparison(self) -> None:
        data = sample_review()
        data["tests"][0]["material_source"] = "Different Borrow Area"
        data["tests"][0]["moisture_percent"] = 1.0

        report = calculate_fill_compaction_acceptance(data)

        self.assertIsNone(report["tests"][0]["relative_compaction_percent"])
        self.assertEqual(
            report["tests"][0]["material_source_status"],
            "does_not_match_lot_reference",
        )
        self.assertEqual(
            report["tests"][0]["moisture_status"],
            "not_assessed_material_source_mismatch_or_missing",
        )
        self.assertEqual(report["tests"][0]["outcome"], "not_assessed")

    def test_test_lot_and_location_must_match_schedule(self) -> None:
        data = sample_review()
        data["tests"][0]["location"] = "Grid A-9, lift 2"

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(
            report["tests"][0]["schedule_status"],
            "conflicts_with_expected_schedule",
        )
        self.assertEqual(
            report["coverage"]["test_schedule_mismatches"][0][
                "expected_location"
            ],
            "Grid A-1, lift 2",
        )

    def test_test_lift_must_match_schedule(self) -> None:
        data = sample_review()
        data["tests"][0]["lift_id"] = "LIFT-1"

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(
            report["tests"][0]["schedule_status"],
            "conflicts_with_expected_schedule",
        )
        self.assertEqual(
            report["coverage"]["test_schedule_mismatches"][0][
                "expected_lift_id"
            ],
            "LIFT-2",
        )

    def test_test_lot_must_match_schedule(self) -> None:
        data = sample_review()
        data["required_lot_ids"] = ["LOT-A", "LOT-B"]
        data["required_tests"][0]["lot_id"] = "LOT-B"

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(
            report["coverage"]["test_schedule_mismatches"][0][
                "expected_lot_id"
            ],
            "LOT-B",
        )
        self.assertEqual(
            report["coverage"]["test_schedule_mismatches"][0][
                "actual_lot_id"
            ],
            "LOT-A",
        )

    def test_disallowed_field_test_method_fails_recorded_criterion(self) -> None:
        data = sample_review()
        data["tests"][0]["field_test_method"] = "ASTM D1556"

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(
            report["tests"][0]["test_method_status"],
            "not_in_allowed_field_test_methods",
        )
        self.assertEqual(
            report["tests"][0]["outcome"],
            "does_not_meet_recorded_criteria",
        )

    def test_proctor_mismatch_prevents_relative_compaction_comparison(self) -> None:
        data = sample_review()
        data["tests"][0]["reference_proctor_method"] = "ASTM D698"

        report = calculate_fill_compaction_acceptance(data)

        self.assertIsNone(report["tests"][0]["relative_compaction_percent"])
        self.assertEqual(
            report["tests"][0]["compaction_status"],
            "not_assessed_proctor_method_mismatch",
        )
        self.assertEqual(
            report["tests"][0]["proctor_method_status"],
            "does_not_match_lot_reference",
        )

    def test_explicit_reassessment_uses_lot_reference_without_erasing_mismatch(self) -> None:
        data = sample_review()
        data["tests"][0]["reference_proctor_method"] = "ASTM D698"
        data["tests"][0]["reassessment_evidence"] = (
            "Raw field density and source verified against the lot's D1557 report"
        )

        report = calculate_fill_compaction_acceptance(data)
        test = report["tests"][0]

        self.assertAlmostEqual(test["relative_compaction_percent"], 95.0)
        self.assertEqual(test["proctor_method_status"], "does_not_match_lot_reference")
        self.assertEqual(test["comparison_basis"], "reassessed_against_lot_reference")
        self.assertEqual(report["status"], "incomplete")
        self.assertTrue(any("Proctor method does not match" in item for item in report["missing_inputs"]))

    def test_reassessment_does_not_override_source_or_unit_mismatch(self) -> None:
        for field, value in (("material_source", "Other source"), ("density_unit", "kg/m3")):
            with self.subTest(field=field):
                data = sample_review()
                data["tests"][0]["reference_proctor_method"] = "ASTM D698"
                data["tests"][0]["reassessment_evidence"] = "Verified raw field reading"
                data["tests"][0][field] = value
                report = calculate_fill_compaction_acceptance(data)
                self.assertIsNone(report["tests"][0]["relative_compaction_percent"])

    def test_passing_reassessment_does_not_clear_report_mismatch(self) -> None:
        data = sample_review()
        data["tests"][1]["field_dry_density"] = 115.0
        data["tests"][1]["moisture_percent"] = 10.0
        data["tests"][0]["reference_proctor_method"] = "ASTM D698"
        data["tests"][0]["reassessment_evidence"] = "Verified source and raw density"

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(report["tests"][0]["outcome"], "meets_recorded_criteria")
        self.assertEqual(report["lots"][0]["outcome"], "not_assessed")
        self.assertEqual(report["criteria_outcome"], "not_assessed")
        self.assertEqual(report["status"], "incomplete")

    def test_reassessment_requires_nonempty_evidence(self) -> None:
        data = sample_review()
        data["tests"][0]["reassessment_evidence"] = ""

        with self.assertRaisesRegex(InputError, "reassessment_evidence"):
            calculate_fill_compaction_acceptance(data)

    def test_density_unit_mismatch_prevents_ratio_calculation(self) -> None:
        data = sample_review()
        data["tests"][0]["density_unit"] = "kg/m3"

        report = calculate_fill_compaction_acceptance(data)

        self.assertEqual(report["status"], "incomplete")
        self.assertIsNone(report["tests"][0]["relative_compaction_percent"])
        self.assertEqual(
            report["tests"][0]["density_unit_status"],
            "does_not_match_lot_reference",
        )

    def test_invalid_moisture_range_is_rejected(self) -> None:
        data = sample_review()
        data["lots"][0]["minimum_moisture_percent"] = 13.0

        with self.assertRaisesRegex(InputError, "must not exceed"):
            calculate_fill_compaction_acceptance(data)


if __name__ == "__main__":
    unittest.main()
