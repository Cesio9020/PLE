"""Tests for the limited layered-clay primary consolidation calculation."""

import math
import unittest

from engineering.civil.geotechnical.geotechnical_checks import (
    InputError,
    calculate_primary_consolidation,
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


def sample_input() -> dict[str, object]:
    return {
        "settlement_limit_mm": 25.0,
        "settlement_limit_evidence": "project criteria, page 4",
        "numeric_provenance": {
            "settlement_limit_mm": numeric_source(25.0, "mm")
        },
        "layers": [
            {
                "id": "CL-1",
                "compression_method": "piecewise",
                "compression_method_evidence": "geotechnical report, section 5",
                "thickness_m": 2.0,
                "initial_void_ratio": 0.8,
                "compression_index": 0.3,
                "recompression_index": 0.05,
                "initial_effective_stress_kpa": 100.0,
                "preconsolidation_stress_kpa": 200.0,
                "stress_increase_kpa": 50.0,
                "evidence": "boring B-1, lab sheet 2",
                "numeric_provenance": {
                    "thickness_m": numeric_source(2.0, "m"),
                    "initial_void_ratio": numeric_source(
                        0.8, "dimensionless"
                    ),
                    "compression_index": numeric_source(
                        0.3, "dimensionless"
                    ),
                    "recompression_index": numeric_source(
                        0.05, "dimensionless"
                    ),
                    "initial_effective_stress_kpa": numeric_source(
                        100.0, "kPa"
                    ),
                    "preconsolidation_stress_kpa": numeric_source(
                        200.0, "kPa"
                    ),
                    "stress_increase_kpa": numeric_source(50.0, "kPa"),
                },
            }
        ],
    }


class PrimaryConsolidationTests(unittest.TestCase):
    def test_recompression_below_preconsolidation_stress(self) -> None:
        report = calculate_primary_consolidation(sample_input())
        expected_mm = 2000 * 0.05 * math.log10(1.5) / 1.8

        self.assertAlmostEqual(
            report["primary_consolidation_settlement_mm"], expected_mm
        )
        self.assertEqual(
            report["layers"][0]["calculation_case"], "recompression_only"
        )
        self.assertEqual(report["status"], "partial")
        self.assertEqual(
            report["primary_component_vs_total_limit"],
            "does_not_exceed_limit",
        )

    def test_crossing_preconsolidation_stress_sums_both_segments(self) -> None:
        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        layer["stress_increase_kpa"] = 150.0
        provenance = layer["numeric_provenance"]
        assert isinstance(provenance, dict)
        provenance["stress_increase_kpa"] = numeric_source(150.0, "kPa")
        report = calculate_primary_consolidation(data)
        expected_mm = (
            2000
            * (
                0.05 * math.log10(200 / 100)
                + 0.3 * math.log10(250 / 200)
            )
            / 1.8
        )

        self.assertAlmostEqual(
            report["primary_consolidation_settlement_mm"], expected_mm
        )
        self.assertEqual(
            report["layers"][0]["calculation_case"],
            "recompression_then_virgin_compression",
        )

    def test_normally_consolidated_uses_compression_index(self) -> None:
        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        layer["preconsolidation_stress_kpa"] = 80.0
        provenance = layer["numeric_provenance"]
        assert isinstance(provenance, dict)
        provenance["preconsolidation_stress_kpa"] = numeric_source(
            80.0, "kPa"
        )
        report = calculate_primary_consolidation(data)
        expected_mm = 2000 * 0.3 * math.log10(150 / 100) / 1.8

        self.assertAlmostEqual(
            report["primary_consolidation_settlement_mm"], expected_mm
        )
        self.assertEqual(
            report["layers"][0]["calculation_case"], "normally_consolidated"
        )

    def test_project_method_uses_virgin_index_from_initial_stress(self) -> None:
        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        layer["preconsolidation_stress_kpa"] = 120.0
        layer["stress_increase_kpa"] = 50.0
        layer["compression_method"] = "project_virgin_after_preconsolidation"
        layer["compression_method_evidence"] = "geotechnical report, section 8"
        provenance = layer["numeric_provenance"]
        assert isinstance(provenance, dict)
        provenance["preconsolidation_stress_kpa"] = numeric_source(
            120.0, "kPa"
        )
        report = calculate_primary_consolidation(data)
        expected_mm = 2000 * 0.3 * math.log10(150 / 100) / 1.8

        self.assertAlmostEqual(
            report["primary_consolidation_settlement_mm"], expected_mm
        )
        self.assertEqual(
            report["layers"][0]["calculation_case"],
            "project_basis_virgin_from_initial",
        )
        self.assertEqual(
            report["layers"][0]["compression_method"],
            "project_virgin_after_preconsolidation",
        )
        self.assertEqual(
            report["layers"][0]["recompression_settlement_mm"], 0
        )

    def test_exceeding_limit_is_reported_without_claiming_full_assessment(self) -> None:
        data = sample_input()
        data["settlement_limit_mm"] = 1.0
        provenance = data["numeric_provenance"]
        assert isinstance(provenance, dict)
        provenance["settlement_limit_mm"] = numeric_source(1.0, "mm")
        report = calculate_primary_consolidation(data)

        self.assertEqual(
            report["primary_component_vs_total_limit"], "exceeds_limit"
        )
        self.assertIn("primary consolidation alone", report["comparison_note"])
        self.assertEqual(report["status"], "partial")

    def test_missing_limit_preserves_primary_settlement_without_comparison(self) -> None:
        expected = calculate_primary_consolidation(sample_input())[
            "primary_consolidation_settlement_mm"
        ]
        data = sample_input()
        del data["settlement_limit_mm"]
        del data["settlement_limit_evidence"]
        provenance = data["numeric_provenance"]
        assert isinstance(provenance, dict)
        del provenance["settlement_limit_mm"]

        report = calculate_primary_consolidation(data)
        self.assertEqual(report["primary_consolidation_settlement_mm"], expected)
        self.assertIsNone(report["settlement_limit_mm"])
        self.assertEqual(report["primary_component_vs_total_limit"], "not_assessed_missing_inputs")
        self.assertEqual(report["missing_inputs"], [
            {"path": "settlement_limit_evidence", "state": "omitted",
             "required_for": "primary_component_vs_total_limit"},
            {"path": "settlement_limit_mm", "state": "omitted",
             "required_for": "primary_component_vs_total_limit"},
        ])

        data = sample_input()
        del data["numeric_provenance"]
        report = calculate_primary_consolidation(data)
        self.assertEqual(report["primary_consolidation_settlement_mm"], expected)
        self.assertEqual(report["primary_component_vs_total_limit"], "not_assessed_missing_inputs")
        self.assertEqual(report["missing_inputs"], [{
            "path": "numeric_provenance.settlement_limit_mm",
            "state": "omitted",
            "required_for": "primary_component_vs_total_limit",
        }])

    def test_invalid_or_incomplete_inputs_are_rejected(self) -> None:
        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        layer["stress_increase_kpa"] = -1.0
        with self.assertRaisesRegex(InputError, "stress_increase_kpa"):
            calculate_primary_consolidation(data)

        data = sample_input()
        data["layers"] = []
        with self.assertRaisesRegex(InputError, "at least one layer"):
            calculate_primary_consolidation(data)

        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        layer["compression_method"] = "automatic"
        with self.assertRaisesRegex(InputError, "compression_method"):
            calculate_primary_consolidation(data)

    def test_numeric_provenance_must_match_calculation_input(self) -> None:
        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        provenance = layer["numeric_provenance"]
        assert isinstance(provenance, dict)
        provenance["thickness_m"]["used_value"] = 2.1

        with self.assertRaisesRegex(InputError, "conflicts"):
            calculate_primary_consolidation(data)

    def test_same_unit_source_value_must_match_used_value(self) -> None:
        data = sample_input()
        provenance = data["numeric_provenance"]
        assert isinstance(provenance, dict)
        limit_provenance = provenance["settlement_limit_mm"]
        assert isinstance(limit_provenance, dict)
        limit_provenance["reported_value"] = 24.0

        with self.assertRaisesRegex(InputError, "same units"):
            calculate_primary_consolidation(data)

    def test_used_unit_must_match_calculator_unit(self) -> None:
        data = sample_input()
        provenance = data["numeric_provenance"]
        assert isinstance(provenance, dict)
        limit_provenance = provenance["settlement_limit_mm"]
        assert isinstance(limit_provenance, dict)
        limit_provenance["used_unit"] = "in"

        with self.assertRaisesRegex(InputError, "used_unit"):
            calculate_primary_consolidation(data)

    def test_unit_conversion_is_preserved_in_report(self) -> None:
        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        layer["thickness_m"] = 3.6576
        provenance = layer["numeric_provenance"]
        assert isinstance(provenance, dict)
        provenance["thickness_m"] = {
            "source_file": "project-record.pdf",
            "locator": "page 4, table 2",
            "reported_value": 12.0,
            "reported_unit": "ft",
            "used_value": 3.6576,
            "used_unit": "m",
            "conversion": "12 ft * 0.3048 = 3.6576 m",
        }

        report = calculate_primary_consolidation(data)

        self.assertEqual(
            report["layers"][0]["numeric_provenance"]["thickness_m"][
                "conversion"
            ],
            "12 ft * 0.3048 = 3.6576 m",
        )

    def test_supported_pressure_conversion_is_checked(self) -> None:
        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        layer["stress_increase_kpa"] = 43.0923
        provenance = layer["numeric_provenance"]
        assert isinstance(provenance, dict)
        provenance["stress_increase_kpa"] = {
            "source_file": "project-record.pdf",
            "locator": "page 4, table 2",
            "reported_value": 900.0,
            "reported_unit": "psf",
            "used_value": 43.0923,
            "used_unit": "kPa",
            "conversion": "900 psf * 0.0478803 = 43.0923 kPa",
        }

        report = calculate_primary_consolidation(data)

        self.assertEqual(
            report["layers"][0]["numeric_provenance"][
                "stress_increase_kpa"
            ]["reported_unit"],
            "psf",
        )

    def test_incorrect_conversion_arithmetic_is_rejected(self) -> None:
        data = sample_input()
        layer = data["layers"][0]
        assert isinstance(layer, dict)
        layer["thickness_m"] = 3.6
        provenance = layer["numeric_provenance"]
        assert isinstance(provenance, dict)
        provenance["thickness_m"] = {
            "source_file": "project-record.pdf",
            "locator": "page 4, table 2",
            "reported_value": 12.0,
            "reported_unit": "ft",
            "used_value": 3.6,
            "used_unit": "m",
            "conversion": "12 ft * 0.3 = 3.6 m",
        }

        with self.assertRaisesRegex(InputError, "does not convert"):
            calculate_primary_consolidation(data)

    def test_unsupported_source_unit_is_rejected(self) -> None:
        data = sample_input()
        provenance = data["numeric_provenance"]
        assert isinstance(provenance, dict)
        limit_provenance = provenance["settlement_limit_mm"]
        assert isinstance(limit_provenance, dict)
        limit_provenance["reported_unit"] = "furlong"

        with self.assertRaisesRegex(InputError, "unsupported unit"):
            calculate_primary_consolidation(data)


if __name__ == "__main__":
    unittest.main()
