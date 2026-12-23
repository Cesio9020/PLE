"""Tests for multi-footing settlement comparisons and monitoring summaries."""

import copy
import unittest

from engineering.civil.geotechnical.geotechnical_checks import (
    InputError,
    calculate_footing_settlement_review,
)


def numeric_source(value: float, unit: str) -> dict[str, object]:
    return {
        "source_file": "project-record.pdf",
        "locator": "page 4, table 2",
        "reported_value": value,
        "reported_unit": unit,
        "used_value": value,
        "used_unit": unit,
        "conversion": "none",
    }


def clay_layer(layer_id: str, stress_increase_kpa: float) -> dict[str, object]:
    return {
        "id": layer_id,
        "compression_method": "piecewise",
        "compression_method_evidence": "geotechnical basis, section 5",
        "thickness_m": 1.0,
        "initial_void_ratio": 0.8,
        "compression_index": 0.3,
        "recompression_index": 0.05,
        "initial_effective_stress_kpa": 100.0,
        "preconsolidation_stress_kpa": 200.0,
        "stress_increase_kpa": stress_increase_kpa,
        "evidence": "boring B-1, laboratory sheet 2",
        "numeric_provenance": {
            "thickness_m": numeric_source(1.0, "m"),
            "initial_void_ratio": numeric_source(0.8, "dimensionless"),
            "compression_index": numeric_source(0.3, "dimensionless"),
            "recompression_index": numeric_source(0.05, "dimensionless"),
            "initial_effective_stress_kpa": numeric_source(100.0, "kPa"),
            "preconsolidation_stress_kpa": numeric_source(200.0, "kPa"),
            "stress_increase_kpa": numeric_source(
                stress_increase_kpa, "kPa"
            ),
        },
    }


def sample_review() -> dict[str, object]:
    return {
        "footing_schedule_evidence": "foundation plan, sheet S-101",
        "required_footing_ids": ["F1", "F2"],
        "adjacency_schedule_evidence": "foundation plan, sheet S-101",
        "required_adjacent_pairs": [
            {"footing_a": "F1", "footing_b": "F2"}
        ],
        "monitoring_schedule_evidence": "monitoring schedule, sheet 1",
        "required_monitoring_point_ids": ["MP-1"],
        "total_settlement_limit_mm": 30.0,
        "total_settlement_limit_evidence": "project criteria, section 4",
        "differential_settlement_limit_mm": 15.0,
        "differential_settlement_limit_evidence": "project criteria, section 4",
        "numeric_provenance": {
            "total_settlement_limit_mm": numeric_source(30.0, "mm"),
            "differential_settlement_limit_mm": numeric_source(15.0, "mm"),
            "angular_distortion_limit": numeric_source(
                1 / 500, "dimensionless"
            ),
        },
        "angular_distortion_limit": 1 / 500,
        "angular_distortion_limit_evidence": "project criteria, section 4",
        "footings": [
            {
                "id": "F1",
                "evidence": "foundation calculation, sheet 2",
                "immediate_settlement_mm": 5.0,
                "immediate_settlement_evidence": (
                    "foundation calculation, sheet 3"
                ),
                "numeric_provenance": {
                    "immediate_settlement_mm": numeric_source(5.0, "mm")
                },
                "stress_scope": {
                    "kind": "footing", "footing_id": "F1",
                    "evidence": "synthetic footing stress analysis",
                    "load_basis": "design service", "load_basis_evidence": "synthetic load schedule",
                },
                "layers": [clay_layer("CL-1", 50.0)],
            },
            {
                "id": "F2",
                "evidence": "foundation calculation, sheet 2",
                "immediate_settlement_mm": 6.0,
                "immediate_settlement_evidence": (
                    "foundation calculation, sheet 3"
                ),
                "numeric_provenance": {
                    "immediate_settlement_mm": numeric_source(6.0, "mm")
                },
                "stress_scope": {
                    "kind": "footing", "footing_id": "F2",
                    "evidence": "synthetic footing stress analysis",
                    "load_basis": "design service", "load_basis_evidence": "synthetic load schedule",
                },
                "layers": [clay_layer("CL-1", 80.0)],
            },
        ],
        "adjacent_pairs": [
            {
                "footing_a": "F1",
                "footing_b": "F2",
                "spacing_m": 10.0,
                "evidence": "foundation plan, sheet S-101",
                "numeric_provenance": {
                    "spacing_m": numeric_source(10.0, "m")
                },
            }
        ],
        "monitoring_points": [
            {
                "id": "MP-1",
                "footing_id": "F1",
                "evidence": "monitoring log, sheet 3",
                "readings": [
                    {
                        "date": "2025-01-01",
                        "cumulative_downward_settlement_mm": 0.0,
                        "numeric_provenance": {
                            "cumulative_downward_settlement_mm": (
                                numeric_source(0.0, "mm")
                            )
                        },
                    },
                    {
                        "date": "2025-01-11",
                        "cumulative_downward_settlement_mm": 2.0,
                        "numeric_provenance": {
                            "cumulative_downward_settlement_mm": (
                                numeric_source(2.0, "mm")
                            )
                        },
                    },
                ],
            }
        ],
    }


class FootingSettlementReviewTests(unittest.TestCase):
    def test_missing_total_limit_preserves_settlement_calculations(self) -> None:
        data = sample_review()
        del data["total_settlement_limit_mm"]
        del data["total_settlement_limit_evidence"]
        del data["numeric_provenance"]["total_settlement_limit_mm"]

        report = calculate_footing_settlement_review(data)

        self.assertEqual(report["status"], "incomplete")
        for footing in report["footings"]:
            self.assertIsNotNone(footing["primary_consolidation_settlement_mm"])
            self.assertIsNotNone(footing["predicted_immediate_plus_primary_mm"])
            self.assertEqual(footing["predicted_total_vs_limit"], "not_assessed_missing_criteria")
        self.assertIsNotNone(report["adjacent_pairs"][0]["differential_settlement_mm"])
        self.assertEqual(
            report["adjacent_pairs"][0]["differential_vs_limit"],
            "does_not_exceed_limit",
        )
        self.assertTrue(any("total_settlement_limit_mm" in item for item in report["missing_inputs"]))
        self.assertEqual(report["monitoring"]["points"][0]["status"], "summarized")

    def test_missing_differential_limit_preserves_pair_difference(self) -> None:
        data = sample_review()
        del data["differential_settlement_limit_mm"]
        del data["differential_settlement_limit_evidence"]
        del data["numeric_provenance"]["differential_settlement_limit_mm"]

        report = calculate_footing_settlement_review(data)

        pair = report["adjacent_pairs"][0]
        self.assertEqual(report["status"], "incomplete")
        self.assertIsNotNone(pair["differential_settlement_mm"])
        self.assertEqual(pair["differential_vs_limit"], "not_assessed_missing_criteria")
        self.assertIsNotNone(pair["angular_distortion_ratio"])
        self.assertEqual(pair["angular_distortion_vs_limit"], "does_not_exceed_limit")
        for footing in report["footings"]:
            self.assertEqual(footing["predicted_total_vs_limit"], "does_not_exceed_limit")

    def test_invalid_present_settlement_criterion_is_rejected(self) -> None:
        data = sample_review()
        data["total_settlement_limit_mm"] = -1
        with self.assertRaises(InputError):
            calculate_footing_settlement_review(data)

    def test_missing_criterion_provenance_preserves_numeric_results(self) -> None:
        data = sample_review()
        del data["numeric_provenance"]["total_settlement_limit_mm"]

        report = calculate_footing_settlement_review(data)

        for footing in report["footings"]:
            self.assertIsNotNone(footing["predicted_immediate_plus_primary_mm"])
            self.assertEqual(footing["predicted_total_vs_limit"], "not_assessed_missing_criteria")
        self.assertIsNotNone(report["adjacent_pairs"][0]["differential_settlement_mm"])
        self.assertEqual(
            report["adjacent_pairs"][0]["differential_vs_limit"],
            "does_not_exceed_limit",
        )
        self.assertIn(
            "numeric_provenance.total_settlement_limit_mm is not supplied",
            report["missing_inputs"],
        )

    def test_missing_stress_scope_does_not_produce_footing_results(self) -> None:
        data = sample_review()
        del data["footings"][0]["stress_scope"]
        report = calculate_footing_settlement_review(data)
        first = report["footings"][0]
        self.assertEqual(report["status"], "incomplete")
        self.assertIsNone(first["primary_consolidation_settlement_mm"])
        self.assertIsNone(first["predicted_immediate_plus_primary_mm"])
        self.assertIn("stress scope is not supplied", first["missing_inputs"])
        self.assertEqual(report["adjacent_pairs"][0]["differential_vs_limit"],
                         "not_assessed_missing_footing_inputs")

    def test_stress_at_another_point_is_not_used_as_footing_stress(self) -> None:
        data = sample_review()
        footing = data["footings"][0]
        footing["stress_scope"] = {
            "kind": "point",
            "location": "interior grid centre",
            "evidence": "calculation sheet 2",
            "load_basis": "design service",
            "load_basis_evidence": "calculation sheet 2",
        }
        report = calculate_footing_settlement_review(data)
        first = report["footings"][0]
        self.assertEqual(report["status"], "incomplete")
        self.assertIsNone(first["primary_consolidation_settlement_mm"])
        self.assertIsNone(first["predicted_immediate_plus_primary_mm"])
        self.assertEqual(first["immediate_settlement_mm"], 5.0)
        self.assertEqual(first["stress_scope"]["location"], "interior grid centre")
        self.assertTrue(any("stress" in item for item in first["missing_inputs"]))
        self.assertEqual(
            report["adjacent_pairs"][0]["differential_vs_limit"],
            "not_assessed_missing_footing_inputs",
        )

    def test_scoped_footing_stress_requires_matching_footing(self) -> None:
        data = sample_review()
        footing = data["footings"][0]
        footing["stress_scope"] = {
            "kind": "footing",
            "footing_id": "F2",
            "evidence": "calculation sheet 2",
            "load_basis": "design service",
            "load_basis_evidence": "calculation sheet 2",
        }
        with self.assertRaisesRegex(InputError, "must match"):
            calculate_footing_settlement_review(data)
        footing["stress_scope"]["footing_id"] = "F1"
        report = calculate_footing_settlement_review(data)
        self.assertIsNotNone(report["footings"][0]["primary_consolidation_settlement_mm"])
        self.assertEqual(report["footings"][0]["stress_scope"]["load_basis"], "design service")
        del footing["stress_scope"]["load_basis_evidence"]
        with self.assertRaisesRegex(InputError, "load_basis_evidence"):
            calculate_footing_settlement_review(data)

    def test_monitoring_footing_mapping_is_checked_against_supplied_schedule(self) -> None:
        data = sample_review()
        data["required_monitoring_mappings"] = [{
            "point_id": "MP-1", "footing_id": "F2",
            "evidence": "monitoring schedule, sheet 1",
        }]
        report = calculate_footing_settlement_review(data)
        mapping = report["monitoring"]["points"][0]["mapping_review"]
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(mapping["status"], "mismatch")
        self.assertEqual(mapping["expected_footing_id"], "F2")
        self.assertEqual(mapping["evidence"], "monitoring schedule, sheet 1")
        data["required_monitoring_mappings"][0]["footing_id"] = "F1"
        report = calculate_footing_settlement_review(data)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(
            report["monitoring"]["points"][0]["mapping_review"]["status"],
            "matches_supplied_mapping",
        )

    def test_missing_expected_mapping_is_not_inferred(self) -> None:
        data = sample_review()
        data["required_monitoring_mappings"] = []
        report = calculate_footing_settlement_review(data)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["monitoring"]["points"][0]["mapping_review"]["status"],
                         "not_assessed_missing_expected_mapping")

    def test_staged_load_history_is_recorded_but_not_used_for_prediction(self) -> None:
        data = sample_review()
        data["staged_load_history"] = {
            "availability": "qualitative_only",
            "evidence": "construction timeline, notes",
        }
        staged = calculate_footing_settlement_review(data)["staged_loading"]
        self.assertEqual(staged["status"], "not_assessed")
        self.assertEqual(staged["source_description"]["availability"], "qualitative_only")
        self.assertIn("Dated quantitative load increments", staged["missing_or_unverified"])
        data["staged_load_history"]["availability"] = "dated_quantitative"
        self.assertEqual(
            calculate_footing_settlement_review(data)["staged_loading"]["status"],
            "not_assessed",
        )

    def test_monitoring_mapping_rejects_duplicate_and_unknown_ids(self) -> None:
        data = sample_review()
        mapping = {"point_id": "MP-1", "footing_id": "F1", "evidence": "schedule"}
        data["required_monitoring_mappings"] = [mapping, dict(mapping)]
        with self.assertRaisesRegex(InputError, "duplicates"):
            calculate_footing_settlement_review(data)
        data["required_monitoring_mappings"] = [{**mapping, "footing_id": "F3"}]
        with self.assertRaisesRegex(InputError, "required_footing_ids"):
            calculate_footing_settlement_review(data)

    def test_negative_downward_monitoring_preserves_source_sign(self) -> None:
        data = sample_review()
        points = data["monitoring_points"]
        assert isinstance(points, list)
        readings = points[0]["readings"]
        readings[0].update(
            date="2026-06-12",
            cumulative_downward_settlement_mm=13.716,
            reported_sign_convention="negative_downward",
            sign_convention_evidence="synthetic monitoring log header",
            numeric_provenance={"cumulative_downward_settlement_mm": {
                "source_file": "monitoring.xlsx", "locator": "readings, row 1",
                "reported_value": -0.54, "reported_unit": "in",
                "used_value": 13.716, "used_unit": "mm",
                "conversion": "negative downward inches multiplied by -25.4",
            }},
        )
        readings[1].update(
            date="2026-06-26",
            cumulative_downward_settlement_mm=15.494,
            reported_sign_convention="negative_downward",
            sign_convention_evidence="synthetic monitoring log header",
            numeric_provenance={"cumulative_downward_settlement_mm": {
                "source_file": "monitoring.xlsx", "locator": "readings, row 2",
                "reported_value": -0.61, "reported_unit": "in",
                "used_value": 15.494, "used_unit": "mm",
                "conversion": "negative downward inches multiplied by -25.4",
            }},
        )
        point = calculate_footing_settlement_review(data)["monitoring"]["points"][0]
        self.assertAlmostEqual(point["interval_rates"][0]["rate_mm_per_day"], 0.127)
        self.assertEqual(
            point["latest_reading"]["numeric_provenance"]
            ["cumulative_downward_settlement_mm"]["reported_value"], -0.61
        )
        self.assertEqual(
            point["latest_reading"]["reported_sign_convention"], "negative_downward"
        )
        self.assertEqual(
            point["latest_reading"]["sign_convention_evidence"],
            "synthetic monitoring log header",
        )

    def test_monitoring_sign_conversion_requires_correct_evidence_and_direction(self) -> None:
        data = sample_review()
        points = data["monitoring_points"]
        assert isinstance(points, list)
        reading = points[0]["readings"][1]
        reading["reported_sign_convention"] = "negative_downward"
        with self.assertRaisesRegex(InputError, "sign_convention_evidence"):
            calculate_footing_settlement_review(data)
        reading["sign_convention_evidence"] = "monitoring header"
        with self.assertRaisesRegex(InputError, "non-positive"):
            calculate_footing_settlement_review(data)
        reading["numeric_provenance"]["cumulative_downward_settlement_mm"]["reported_value"] = -2
        with self.assertRaisesRegex(InputError, "conversion must describe"):
            calculate_footing_settlement_review(data)
        reading["numeric_provenance"]["cumulative_downward_settlement_mm"]["conversion"] = "reverse sign"
        self.assertEqual(calculate_footing_settlement_review(data)["status"], "partial")
        reading["numeric_provenance"]["cumulative_downward_settlement_mm"]["reported_value"] = -3
        with self.assertRaisesRegex(InputError, "does not convert"):
            calculate_footing_settlement_review(data)

    def test_negative_downward_baseline_zero_preserves_sign_evidence(self) -> None:
        data = sample_review()
        points = data["monitoring_points"]
        assert isinstance(points, list)
        reading = points[0]["readings"][0]
        reading["reported_sign_convention"] = "negative_downward"
        reading["sign_convention_evidence"] = "monitoring header"
        reading["numeric_provenance"]["cumulative_downward_settlement_mm"][
            "conversion"
        ] = "reverse sign"
        point = calculate_footing_settlement_review(data)["monitoring"]["points"][0]
        self.assertEqual(point["first_reading"]["cumulative_downward_settlement_mm"], 0)
        self.assertEqual(
            point["first_reading"]["reported_sign_convention"], "negative_downward"
        )

    def test_selected_monitoring_points_are_compared_on_requested_date(self) -> None:
        data = sample_review()
        points = data["monitoring_points"]
        required_ids = data["required_monitoring_point_ids"]
        assert isinstance(points, list) and isinstance(required_ids, list)
        point = copy.deepcopy(points[0])
        point["id"] = "MP-2"
        point["footing_id"] = "F2"
        point["readings"][1]["cumulative_downward_settlement_mm"] = 3.5
        point["readings"][1]["numeric_provenance"][
            "cumulative_downward_settlement_mm"
        ] = numeric_source(3.5, "mm")
        points.append(point)
        required_ids.append("MP-2")
        data["monitoring_comparisons"] = [{
            "point_a": "MP-1",
            "point_b": "MP-2",
            "date": "2025-01-11",
            "pair_evidence": "monitoring schedule, sheet 1",
            "common_baseline_evidence": "monitoring log, notes",
        }]

        report = calculate_footing_settlement_review(data)
        comparison = report["monitoring"]["comparisons"][0]
        self.assertEqual(report["status"], "partial")
        self.assertEqual(comparison["status"], "summarized")
        self.assertAlmostEqual(comparison["difference_mm"], 1.5)
        self.assertNotIn("differential_vs_limit", comparison)

    def test_missing_same_date_reading_is_not_treated_as_zero(self) -> None:
        data = sample_review()
        points = data["monitoring_points"]
        required_ids = data["required_monitoring_point_ids"]
        assert isinstance(points, list) and isinstance(required_ids, list)
        point = copy.deepcopy(points[0])
        point["id"] = "MP-2"
        point["footing_id"] = "F2"
        point["readings"][1]["date"] = "2025-01-12"
        points.append(point)
        required_ids.append("MP-2")
        data["monitoring_comparisons"] = [{
            "point_a": "MP-1",
            "point_b": "MP-2",
            "date": "2025-01-11",
            "pair_evidence": "monitoring schedule, sheet 1",
            "common_baseline_evidence": "monitoring log, notes",
        }]

        report = calculate_footing_settlement_review(data)
        comparison = report["monitoring"]["comparisons"][0]
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(comparison["status"], "not_assessed_missing_readings")
        self.assertIsNone(comparison["difference_mm"])
        self.assertEqual(comparison["missing_point_ids"], ["MP-2"])

    def test_monitoring_comparisons_require_common_baseline_evidence(self) -> None:
        data = sample_review()
        data["monitoring_comparisons"] = [{
            "point_a": "MP-1",
            "point_b": "MP-2",
            "date": "2025-01-11",
            "pair_evidence": "monitoring schedule, sheet 1",
        }]
        with self.assertRaisesRegex(InputError, "common_baseline_evidence"):
            calculate_footing_settlement_review(data)

    def test_compares_supplied_footings_and_summarizes_rates(self) -> None:
        report = calculate_footing_settlement_review(sample_review())

        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["disposition"], "not_a_full_compliance_finding")
        self.assertEqual(len(report["footings"]), 2)
        self.assertIsNotNone(
            report["footings"][0]["predicted_immediate_plus_primary_mm"]
        )
        self.assertEqual(
            report["footings"][0]["immediate_settlement_evidence"],
            "foundation calculation, sheet 3",
        )
        pair = report["adjacent_pairs"][0]
        self.assertEqual(
            pair["differential_vs_limit"], "does_not_exceed_limit"
        )
        point = report["monitoring"]["points"][0]
        self.assertEqual(point["status"], "summarized")
        self.assertAlmostEqual(
            point["interval_rates"][0]["rate_mm_per_day"], 0.2
        )
        self.assertEqual(
            point["readings"][0]["numeric_provenance"][
                "cumulative_downward_settlement_mm"
            ]["source_file"],
            "project-record.pdf",
        )
        self.assertIn("No stability judgment", report["monitoring"]["interpretation"])
        self.assertEqual(report["coverage"]["missing_adjacent_pairs"], [])
        self.assertEqual(report["coverage"]["missing_monitoring_point_ids"], [])

    def test_missing_footing_inputs_are_not_treated_as_zero(self) -> None:
        data = sample_review()
        data["footings"] = data["footings"][:1]
        report = calculate_footing_settlement_review(data)

        self.assertEqual(report["status"], "incomplete")
        self.assertIsNone(
            report["footings"][1]["predicted_immediate_plus_primary_mm"]
        )
        self.assertEqual(
            report["footings"][1]["predicted_total_vs_limit"],
            "not_assessed_missing_inputs",
        )
        self.assertIn(
            "F2: footing calculation is not supplied", report["missing_inputs"]
        )
        self.assertEqual(
            report["adjacent_pairs"][0]["differential_vs_limit"],
            "not_assessed_missing_footing_inputs",
        )

    def test_missing_expected_pairs_and_points_are_reported(self) -> None:
        data = sample_review()
        data["adjacent_pairs"] = []
        data["monitoring_points"] = []
        report = calculate_footing_settlement_review(data)

        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(
            report["coverage"]["missing_adjacent_pairs"],
            [{"footing_a": "F1", "footing_b": "F2"}],
        )
        self.assertEqual(
            report["coverage"]["missing_monitoring_point_ids"], ["MP-1"]
        )

    def test_unexpected_pairs_and_points_are_reported(self) -> None:
        data = sample_review()
        data["required_adjacent_pairs"] = []
        data["required_monitoring_point_ids"] = []
        report = calculate_footing_settlement_review(data)

        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(
            report["coverage"]["unexpected_adjacent_pairs"],
            [{"footing_a": "F1", "footing_b": "F2"}],
        )
        self.assertEqual(
            report["coverage"]["unexpected_monitoring_point_ids"], ["MP-1"]
        )

    def test_monitoring_readings_must_be_chronological(self) -> None:
        data = sample_review()
        point = data["monitoring_points"][0]
        assert isinstance(point, dict)
        point["readings"].reverse()

        with self.assertRaisesRegex(InputError, "strictly increasing"):
            calculate_footing_settlement_review(data)

    def test_monitoring_dates_must_use_iso_calendar_format(self) -> None:
        data = sample_review()
        point = data["monitoring_points"][0]
        assert isinstance(point, dict)
        point["readings"][0]["date"] = "20250101"

        with self.assertRaisesRegex(InputError, "YYYY-MM-DD"):
            calculate_footing_settlement_review(data)

    def test_inconsistent_immediate_settlement_provenance_is_rejected(self) -> None:
        data = sample_review()
        provenance = data["footings"][0]["numeric_provenance"]
        provenance["immediate_settlement_mm"]["used_value"] = 5.5

        with self.assertRaisesRegex(InputError, "conflicts"):
            calculate_footing_settlement_review(data)


if __name__ == "__main__":
    unittest.main()
