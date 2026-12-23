"""Focused tests for civil strategy, estimate and spillway screens."""

import asyncio
import copy
import json
import math
import unittest

import yaml

from engineering.civil.estimate_review import review_estimate
from engineering.civil.geotechnical.layered_settlement import review_layered_settlement
from engineering.civil.geotechnical.wall_footing_stability import review_wall_footing_stability
from engineering.civil.spillway_review import review_spillway
from engineering.common.validation import InputError
from harness import Agent


def wall_stability_input():
    return {
        "basis_evidence": "synthetic load cases and criteria",
        "width_ft": 12,
        "sliding": {
            "normal_force_kip": 100, "horizontal_force_kip": 50,
            "friction_angle_deg": 45, "available_passive_force_kip": 100,
            "passive_fraction": 0.5, "minimum_fs": 2, "evidence": "synthetic sliding case",
        },
        "uplift": {
            "dead_load_kip": 100, "footing_weight_kip": 40, "soil_weight_kip": 60,
            "resistance_factor": 0.6, "upward_force_kip": 40, "minimum_fs": 2,
            "evidence": "synthetic uplift case",
        },
        "eccentricity": {
            "vertical_force_kip": 120, "net_moment_kip_ft": 240,
            "maximum_width_fraction": 1 / 6, "evidence": "synthetic service case",
        },
    }


class WallFootingStabilityTests(unittest.TestCase):
    def test_separate_load_cases_and_limit(self):
        result = review_wall_footing_stability(wall_stability_input())
        self.assertAlmostEqual(result["sliding"]["factor_of_safety"], 3)
        self.assertAlmostEqual(result["sliding"]["passive_credit_kip"], 50)
        self.assertAlmostEqual(result["uplift"]["factor_of_safety"], 3)
        self.assertEqual(result["eccentricity"]["comparison"], "meets_supplied_limit")
        data = wall_stability_input()
        data["sliding"]["horizontal_force_kip"] = 100
        data["uplift"]["upward_force_kip"] = 80
        data["eccentricity"]["net_moment_kip_ft"] = 241
        result = review_wall_footing_stability(data)
        self.assertEqual(result["sliding"]["comparison"], "below_supplied_minimum")
        self.assertEqual(result["uplift"]["comparison"], "below_supplied_minimum")
        self.assertEqual(result["eccentricity"]["comparison"], "exceeds_supplied_limit")

    def test_zero_demands_are_not_infinite_factors(self):
        data = wall_stability_input()
        data["sliding"]["horizontal_force_kip"] = 0
        data["uplift"]["upward_force_kip"] = 0
        result = review_wall_footing_stability(data)
        for case in ("sliding", "uplift"):
            self.assertIsNone(result[case]["factor_of_safety"])
            self.assertEqual(result[case]["comparison"], "no_supplied_demand")

    def test_invalid_loads_or_resistance_assumptions_fail(self):
        for section, key, value in (
            ("sliding", "friction_angle_deg", 90),
            ("sliding", "passive_fraction", 1.01),
            ("uplift", "dead_load_kip", -1),
            ("eccentricity", "vertical_force_kip", 0),
        ):
            data = wall_stability_input()
            data[section][key] = value
            with self.subTest(section=section, key=key), self.assertRaises(InputError):
                review_wall_footing_stability(data)

    def test_missing_case_and_inputs_preserve_independent_results(self):
        data = wall_stability_input()
        del data["sliding"]["available_passive_force_kip"]
        data["uplift"] = None
        data["width_ft"] = None
        result = review_wall_footing_stability(data)
        self.assertEqual(result["missing_inputs"], [
            {
                "path": "sliding.available_passive_force_kip",
                "state": "omitted",
                "required_for": "sliding_passive_credit_and_resistance",
            },
            {"path": "uplift", "state": "null", "required_for": "uplift_case"},
            {
                "path": "width_ft",
                "state": "null",
                "required_for": "eccentricity_limit_and_comparison",
            },
        ])
        self.assertAlmostEqual(result["sliding"]["friction_resistance_kip"], 100)
        self.assertIsNone(result["sliding"]["resistance_kip"])
        self.assertEqual(result["sliding"]["comparison"], "not_evaluated")
        self.assertEqual(result["uplift"]["comparison"], "not_evaluated")
        self.assertEqual(result["eccentricity"]["eccentricity_ft"], 2)
        self.assertEqual(result["eccentricity"]["comparison"], "not_evaluated")
        data["sliding"]["horizontal_force_kip"] = 0
        self.assertEqual(review_wall_footing_stability(data)["sliding"]["comparison"], "no_supplied_demand")
        data["sliding"]["horizontal_force_kip"] = 50
        data["sliding"]["available_passive_force_kip"] = 100
        data["uplift"] = wall_stability_input()["uplift"]
        data["width_ft"] = 12
        result = review_wall_footing_stability(data)
        self.assertEqual(result["missing_inputs"], [])
        self.assertEqual(result["sliding"]["comparison"], "meets_supplied_minimum")
        self.assertEqual(result["uplift"]["comparison"], "meets_supplied_minimum")
        self.assertEqual(result["eccentricity"]["comparison"], "meets_supplied_limit")
        data["sliding"]["available_passive_force_kip"] = "unknown"
        with self.assertRaises(InputError):
            review_wall_footing_stability(data)

    def test_partial_resistance_subtotals_do_not_become_complete_resistance(self):
        data = wall_stability_input()
        del data["sliding"]["available_passive_force_kip"]
        del data["uplift"]["soil_weight_kip"]

        result = review_wall_footing_stability(data)

        self.assertAlmostEqual(result["sliding"]["known_resistance_subtotal_kip"], 100)
        self.assertIsNone(result["sliding"]["resistance_kip"])
        self.assertIsNone(result["sliding"]["factor_of_safety"])
        self.assertAlmostEqual(result["uplift"]["known_resistance_subtotal_kip"], 84)
        self.assertIsNone(result["uplift"]["resistance_kip"])
        self.assertIsNone(result["uplift"]["factor_of_safety"])
        self.assertEqual(result["uplift"]["comparison"], "not_evaluated")


def settlement_input():
    return {
        "basis_evidence": "synthetic",
        "minimum_depth_ft": 2,
        "width_depth_factor": 1,
        "step_ft": 1,
        "settlement_limit_in": 1,
        "angular_distortion_limit": 0.002,
        "footings": [
            {"id": "F1", "width_ft": 2, "length_ft": 4, "net_service_load_kip": 100,
             "evidence": "synthetic", "layers": [
                 {"bottom_depth_ft": 1.5, "modulus_ksf": 100, "evidence": "synthetic"},
                 {"bottom_depth_ft": 2, "modulus_ksf": 200, "evidence": "synthetic"}]},
            {"id": "F2", "width_ft": 2, "length_ft": 4, "net_service_load_kip": 0,
             "evidence": "synthetic", "layers": [
                 {"bottom_depth_ft": 2, "modulus_ksf": 100, "evidence": "synthetic"}]},
        ],
        "pairs": [{"first": "F1", "second": "F2", "spacing_ft": 10, "evidence": "synthetic"}],
    }


def estimate_input():
    return {
        "basis_evidence": "synthetic",
        "extension_rounding": "cent",
        "rows": [
            {"id": "pipe", "unit": "ft", "original_quantity": 90, "original_unit_price": 10,
             "original_amount": 900, "planned_quantity": 100.2, "quantity_rounding": "ceil_ft",
             "price_mode": "unit_rate", "scheduled_unit_price": 12,
             "plan_evidence": "sheet C-1", "price_evidence": "schedule"},
            {"id": "allowance", "unit": "each", "original_quantity": 1, "original_unit_price": None,
             "original_amount": 350, "planned_quantity": None, "quantity_rounding": "none",
             "price_mode": "actual", "scheduled_unit_price": None,
             "plan_evidence": "undimensioned", "price_evidence": "schedule Actual"},
        ],
        "bond": {"other_sections_total": 5000, "multiplier": 1.1, "rounding_increment": 1000,
                 "rounding": "up", "evidence": "synthetic"},
    }


def spillway_input():
    return {"basis_evidence": "synthetic", "crest_elevation_ft": 100, "berm_elevation_ft": 102,
            "crest_length_ft": 20, "weir_coefficient": 3, "required_freeboard_ft": 1,
            "routed_wsel_ft": 101, "design_flow_cfs": 60,
            "flow_basis": "spillway_discharge", "flow_basis_evidence": "synthetic routed spillway discharge"}


class StrategyEstimateSpillwayTests(unittest.TestCase):
    def test_pier_treatment_calculates_stress_and_two_zone_settlement(self):
        data = settlement_input()
        data["footings"][0]["improvement"] = {
            "pier_count": 2, "pier_diameter_in": 12, "treatment_depth_ft": 1,
            "stress_concentration_ratio": 10, "stiffness_pci": 100,
            "minimum_area_ratio": 0.2, "maximum_pier_stress_psf": 18000,
            "evidence": "synthetic pier and criteria",
        }
        result = review_layered_settlement(data)
        footing = result["footings"][0]
        pier = footing["improvement"]
        ratio = (2 * math.pi * 0.5**2) / 8
        stress_psf = (100 / 8) * 1000 / (ratio + (1 - ratio) / 10)
        lower = 12 * 100 * 0.5 * (1 / (3.25 * 5.25 * 100) +
                                  1 / (3.75 * 5.75 * 200))
        self.assertAlmostEqual(pier["area_replacement_ratio"], ratio)
        self.assertAlmostEqual(pier["top_of_pier_stress_psf"], stress_psf)
        self.assertAlmostEqual(pier["upper_zone_settlement_in"], stress_psf / 144 / 100)
        self.assertAlmostEqual(pier["lower_zone_settlement_in"], lower)
        self.assertAlmostEqual(footing["settlement_in"], stress_psf / 144 / 100 + lower)
        self.assertEqual(pier["area_comparison"], "below_supplied_minimum")
        self.assertEqual(pier["stress_comparison"], "exceeds_supplied_maximum")
        self.assertAlmostEqual(result["pairs"][0]["angular_distortion"], footing["settlement_in"] / 120)

    def test_pier_treatment_incomplete_profile_and_invalid_inputs(self):
        data = settlement_input()
        improvement = {
            "pier_count": 2, "pier_diameter_in": 12, "treatment_depth_ft": 1,
            "stress_concentration_ratio": 10, "stiffness_pci": 100,
            "minimum_area_ratio": 0.1, "maximum_pier_stress_psf": 50000,
            "evidence": "synthetic",
        }
        data["footings"][0]["improvement"] = improvement
        data["footings"][0]["layers"].pop()
        result = review_layered_settlement(data)
        self.assertIsNone(result["footings"][0]["settlement_in"])
        self.assertIsNone(result["footings"][0]["improvement"]["lower_zone_settlement_in"])
        self.assertGreater(result["footings"][0]["improvement"]["lower_zone_settlement_lower_bound_in"], 0)
        self.assertGreater(result["footings"][0]["settlement_lower_bound_in"],
                           result["footings"][0]["improvement"]["upper_zone_settlement_in"])
        self.assertEqual(result["pairs"][0]["comparison"], "inconclusive")
        for field, value in (("pier_count", True), ("pier_count", 0), ("treatment_depth_ft", 3),
                             ("minimum_area_ratio", 1.1), ("pier_diameter_in", 1000),
                             ("stiffness_pci", float("inf")), ("stress_concentration_ratio", 0)):
            invalid = settlement_input()
            invalid["footings"][0]["improvement"] = {**improvement, field: value}
            with self.subTest(field=field, value=value), self.assertRaises(InputError):
                review_layered_settlement(invalid)

    def test_pier_treatment_partial_and_full_depth(self):
        data = settlement_input()
        improvement = {
            "pier_count": 2, "pier_diameter_in": 12, "treatment_depth_ft": 0.5,
            "stress_concentration_ratio": 10, "stiffness_pci": 100,
            "minimum_area_ratio": 0, "maximum_pier_stress_psf": 100000,
            "evidence": "synthetic",
        }
        data["footings"][0]["improvement"] = improvement
        result = review_layered_settlement(data)
        pier = result["footings"][0]["improvement"]
        lower = 12 * 100 * (0.5 / (2.75 * 4.75 * 100) +
                            0.5 / (3.25 * 5.25 * 100) +
                            0.5 / (3.75 * 5.75 * 200))
        self.assertAlmostEqual(pier["lower_zone_settlement_in"], lower)
        self.assertEqual(pier["area_comparison"], "meets_supplied_minimum")
        self.assertEqual(pier["stress_comparison"], "meets_supplied_maximum")
        improvement["treatment_depth_ft"] = 2
        result = review_layered_settlement(data)
        self.assertEqual(result["footings"][0]["improvement"]["lower_zone_settlement_in"], 0)
        self.assertAlmostEqual(result["footings"][0]["settlement_in"],
                               result["footings"][0]["improvement"]["upper_zone_settlement_in"])

    def test_layer_boundaries_and_pair(self):
        result = review_layered_settlement(settlement_input())
        expected = 12 * 100 * (1 / (2.5 * 4.5 * 100) +
                                0.5 / (3.25 * 5.25 * 100) +
                                0.5 / (3.75 * 5.75 * 200))
        self.assertAlmostEqual(result["footings"][0]["settlement_in"], expected)
        self.assertAlmostEqual(result["pairs"][0]["angular_distortion"], expected / 120)
        self.assertEqual(result["pairs"][0]["comparison"], "exceeds_supplied_limit")

    def test_missing_settlement_and_distortion_limits_preserve_calculations(self):
        baseline = review_layered_settlement(settlement_input())
        data = settlement_input()
        del data["settlement_limit_in"]
        data["angular_distortion_limit"] = None
        report = review_layered_settlement(data)
        self.assertEqual(report["missing_inputs"], ["angular_distortion_limit", "settlement_limit_in"])
        self.assertEqual(report["footings"][0]["settlement_in"], baseline["footings"][0]["settlement_in"])
        self.assertEqual(report["pairs"][0]["angular_distortion"], baseline["pairs"][0]["angular_distortion"])
        self.assertEqual(report["footings"][0]["comparison"], "not_evaluated_missing_limit")
        self.assertEqual(report["pairs"][0]["comparison"], "not_evaluated_missing_limit")

        data["angular_distortion_limit"] = 0.002
        report = review_layered_settlement(data)
        self.assertEqual(report["pairs"][0]["comparison"], baseline["pairs"][0]["comparison"])
        data["footings"][0]["layers"].pop()
        report = review_layered_settlement(data)
        self.assertIsNone(report["footings"][0]["settlement_in"])
        self.assertGreater(report["footings"][0]["settlement_lower_bound_in"], 0)
        self.assertEqual(report["footings"][0]["comparison"], "not_evaluated_missing_limit")
        self.assertEqual(report["pairs"][0]["comparison"], "inconclusive")
        data["settlement_limit_in"] = -1
        with self.assertRaises(InputError):
            review_layered_settlement(data)

    def test_missing_pier_criteria_preserve_independent_results(self):
        data = settlement_input()
        improvement = {
            "pier_count": 2, "pier_diameter_in": 12, "treatment_depth_ft": 1,
            "stress_concentration_ratio": 10, "stiffness_pci": 100,
            "minimum_area_ratio": 0, "maximum_pier_stress_psf": 18000,
            "evidence": "synthetic",
        }
        data["footings"][0]["improvement"] = improvement
        baseline = review_layered_settlement(data)["footings"][0]
        del improvement["minimum_area_ratio"]
        improvement["maximum_pier_stress_psf"] = None
        report = review_layered_settlement(data)
        footing = report["footings"][0]
        self.assertEqual(report["missing_inputs"], [
            "footings[0].improvement.maximum_pier_stress_psf",
            "footings[0].improvement.minimum_area_ratio",
        ])
        self.assertEqual(footing["settlement_in"], baseline["settlement_in"])
        self.assertEqual(footing["improvement"]["top_of_pier_stress_psf"],
                         baseline["improvement"]["top_of_pier_stress_psf"])
        self.assertEqual(footing["improvement"]["area_comparison"], "not_evaluated_missing_limit")
        self.assertEqual(footing["improvement"]["stress_comparison"], "not_evaluated_missing_limit")
        self.assertEqual(footing["comparison"], baseline["comparison"])
        improvement["minimum_area_ratio"] = 0
        report = review_layered_settlement(data)
        self.assertEqual(report["footings"][0]["improvement"]["area_comparison"], "meets_supplied_minimum")
        self.assertEqual(report["footings"][0]["improvement"]["stress_comparison"], "not_evaluated_missing_limit")
        self.assertNotIn("footings[0].improvement.minimum_area_ratio", report["missing_inputs"])
        improvement["maximum_pier_stress_psf"] = -1
        with self.assertRaises(InputError):
            review_layered_settlement(data)

    def test_missing_one_footing_load_preserves_other_settlements(self):
        data = settlement_input()
        baseline = review_layered_settlement(data)
        improvement = {
            "pier_count": 2, "pier_diameter_in": 12, "treatment_depth_ft": 1,
            "stress_concentration_ratio": 10, "stiffness_pci": 100,
            "minimum_area_ratio": 0.1, "maximum_pier_stress_psf": 20000,
            "evidence": "synthetic",
        }
        data["footings"][0]["improvement"] = improvement
        data["footings"][0]["net_service_load_kip"] = None
        third = copy.deepcopy(data["footings"][1])
        third.update(id="F3", net_service_load_kip=50)
        data["footings"].append(third)
        data["pairs"].append(
            {"first": "F2", "second": "F3", "spacing_ft": 10, "evidence": "synthetic"}
        )

        report = review_layered_settlement(data)
        first, second, third_result = report["footings"]
        self.assertEqual(report["missing_inputs"], ["footings[0].net_service_load_kip"])
        self.assertIsNone(first["settlement_in"])
        self.assertIsNone(first["settlement_lower_bound_in"])
        self.assertTrue(all(layer["integrated_settlement_in"] is None for layer in first["layers"]))
        self.assertEqual(first["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(first["improvement"]["area_comparison"], "meets_supplied_minimum")
        self.assertIsNone(first["improvement"]["top_of_pier_stress_psf"])
        self.assertEqual(first["improvement"]["stress_comparison"], "not_evaluated_missing_input")
        self.assertEqual(second["settlement_in"], baseline["footings"][1]["settlement_in"])
        self.assertGreater(third_result["settlement_in"], 0)
        self.assertEqual(report["pairs"][0]["comparison"], "inconclusive")
        self.assertIsNotNone(report["pairs"][1]["angular_distortion"])
        self.assertNotEqual(report["pairs"][1]["comparison"], "inconclusive")

        data["footings"][0]["net_service_load_kip"] = -1
        with self.assertRaises(InputError):
            review_layered_settlement(data)

    def test_integration_splits_steps_at_layer_boundaries(self):
        data = settlement_input()
        data["pairs"] = []
        data["footings"] = [data["footings"][0]]
        footing = data["footings"][0]
        footing["layers"][0]["bottom_depth_ft"] = 0.6

        def part(start, end, modulus):
            mid = (start + end) / 2
            return 12 * 100 * (end - start) / ((2 + mid) * (4 + mid) * modulus)

        result = review_layered_settlement(data)["footings"][0]
        self.assertAlmostEqual(result["layers"][0]["integrated_settlement_in"], part(0, 0.6, 100))
        self.assertAlmostEqual(result["layers"][1]["integrated_settlement_in"],
                               part(0.6, 1, 200) + part(1, 2, 200))

        footing["improvement"] = {
            "pier_count": 2, "pier_diameter_in": 12, "treatment_depth_ft": 0.25,
            "stress_concentration_ratio": 10, "stiffness_pci": 100,
            "minimum_area_ratio": 0, "maximum_pier_stress_psf": 100000,
            "evidence": "synthetic",
        }
        treated = review_layered_settlement(data)["footings"][0]
        expected = part(0.25, 0.6, 100) + part(0.6, 1, 200) + part(1, 2, 200)
        self.assertAlmostEqual(treated["improvement"]["lower_zone_settlement_in"], expected)

    def test_layer_boundary_result_converges_to_independent_integral(self):
        data = settlement_input()
        data.update(step_ft=0.001, pairs=[])
        data["footings"] = [data["footings"][0]]
        data["footings"][0]["layers"][0]["bottom_depth_ft"] = 0.6003

        def exact(start, end, modulus):
            return 12 * 100 / (2 * modulus) * math.log(
                ((2 + end) / (4 + end)) / ((2 + start) / (4 + start))
            )

        expected = exact(0, 0.6003, 100) + exact(0.6003, 2, 200)
        actual = review_layered_settlement(data)["footings"][0]["settlement_in"]
        self.assertAlmostEqual(actual, expected, delta=1e-7)

    def test_incomplete_profile_and_invalid_settlement(self):
        data = settlement_input()
        data["footings"][0]["layers"].pop()
        result = review_layered_settlement(data)
        self.assertIsNone(result["footings"][0]["settlement_in"])
        self.assertGreater(result["footings"][0]["settlement_lower_bound_in"], 0)
        self.assertEqual(result["footings"][0]["comparison_basis"], "known_lower_bound")
        self.assertEqual(result["pairs"][0]["comparison"], "inconclusive")
        data["settlement_limit_in"] = 0.1
        result = review_layered_settlement(data)
        self.assertEqual(result["footings"][0]["comparison"], "exceeds_supplied_limit")
        self.assertEqual(result["footings"][0]["comparison_basis"], "known_lower_bound")
        for field, value in (("step_ft", 0), ("minimum_depth_ft", float("inf"))):
            data = settlement_input()
            data[field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                review_layered_settlement(data)
        data = settlement_input()
        data["pairs"][0]["second"] = "missing"
        with self.assertRaises(InputError):
            review_layered_settlement(data)

    def test_uniform_square_converges_to_integral(self):
        data = settlement_input()
        data.update(minimum_depth_ft=4, step_ft=0.001, pairs=[])
        data["footings"] = [data["footings"][0]]
        footing = data["footings"][0]
        footing["length_ft"] = 2
        footing["layers"] = [{"bottom_depth_ft": 4, "modulus_ksf": 100, "evidence": "synthetic"}]
        result = review_layered_settlement(data)
        analytic = 12 * (100 / 100) * (1 / 2 - 1 / 6)
        self.assertAlmostEqual(result["footings"][0]["settlement_in"], analytic, delta=2e-7)

    def test_tiny_depth_still_integrates(self):
        data = settlement_input()
        data.update(minimum_depth_ft=1e-300, width_depth_factor=1e-300, step_ft=1e100, pairs=[])
        data["footings"] = [data["footings"][0]]
        footing = data["footings"][0]
        footing.update(width_ft=1, length_ft=1, net_service_load_kip=1,
                       layers=[{"bottom_depth_ft": 1e-300, "modulus_ksf": 1, "evidence": "synthetic"}])
        self.assertGreater(review_layered_settlement(data)["footings"][0]["settlement_in"], 0)

    def test_estimate_rounding_actual_and_bond(self):
        result = review_estimate(estimate_input())
        self.assertEqual(result["rows"][0]["reconciled_quantity"], "101")
        self.assertEqual(result["rows"][0]["amount_change"], "312.00")
        self.assertEqual(result["rows"][1]["reconciled_amount"], "350.0")
        self.assertEqual(result["reconciled_subtotal"], "1562.00")
        self.assertEqual(result["bond"]["rounded"], "8000.0")
        self.assertFalse(result["rows"][1]["schedule_flag"])

    def test_unmatched_and_new_missing_price(self):
        data = estimate_input()
        data["rows"][1]["price_mode"] = "unmatched"
        result = review_estimate(data)
        self.assertTrue(result["rows"][1]["schedule_flag"])
        self.assertEqual(result["reconciled_subtotal"], "1562.00")
        row = copy.deepcopy(data["rows"][1])
        row.update(id="new", original_quantity=None, original_amount=None, planned_quantity=1)
        data["rows"].append(row)
        result = review_estimate(data)
        self.assertTrue(result["rows"][2]["unresolved"])
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["unresolved_row_ids"], ["new"])
        self.assertEqual(result["known_amounts_subtotal"], "1562.00")
        self.assertIsNone(result["reconciled_subtotal"])
        self.assertIsNone(result["bond"]["rounded"])

    def test_estimate_all_unpriced_rows_have_no_known_subtotal(self):
        data = estimate_input()
        row = data["rows"][1]
        row.update(id="new", original_quantity=None, original_amount=None,
                   original_unit_price=None, planned_quantity=1, price_mode="unmatched")
        data["rows"] = [row]

        result = review_estimate(data)

        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["unresolved_row_ids"], ["new"])
        self.assertIsNone(result["known_amounts_subtotal"])
        self.assertIsNone(result["reconciled_subtotal"])

    def test_estimate_missing_unit_rate_preserves_known_rows(self):
        data = estimate_input()
        del data["rows"][0]["scheduled_unit_price"]
        report = review_estimate(data)
        self.assertEqual(report["unresolved_row_ids"], ["pipe"])
        self.assertEqual(report["missing_unit_rate_row_ids"], ["pipe"])
        self.assertEqual(report["rows"][0]["reconciled_quantity"], "101")
        self.assertIsNone(report["rows"][0]["reconciled_amount"])
        self.assertEqual(report["known_amounts_subtotal"], "350.0")
        self.assertIsNone(report["reconciled_subtotal"])
        self.assertIsNone(report["bond"]["unrounded"])
        self.assertEqual(report["status"], "incomplete")
        data["rows"][0]["scheduled_unit_price"] = None
        self.assertEqual(review_estimate(data)["missing_unit_rate_row_ids"], ["pipe"])
        data["rows"][0]["scheduled_unit_price"] = 0
        report = review_estimate(data)
        self.assertEqual(report["unresolved_row_ids"], [])
        self.assertEqual(report["missing_unit_rate_row_ids"], [])
        self.assertEqual(report["rows"][0]["reconciled_amount"], "0.00")
        data["rows"][0]["scheduled_unit_price"] = "unknown"
        with self.assertRaises(InputError):
            review_estimate(data)

    def test_estimate_missing_bond_inputs_preserve_independent_results(self):
        data = estimate_input()
        del data["bond"]["rounding_increment"]
        data["bond"]["rounding"] = None
        report = review_estimate(data)
        self.assertEqual(report["reconciled_subtotal"], "1562.00")
        self.assertEqual(report["bond"]["unrounded"], "7218.200")
        self.assertIsNone(report["bond"]["rounded"])
        self.assertEqual(report["missing_bond_inputs"], ["bond.rounding", "bond.rounding_increment"])
        self.assertEqual(report["status"], "incomplete")
        data["bond"]["multiplier"] = None
        report = review_estimate(data)
        self.assertIsNone(report["bond"]["unrounded"])
        self.assertEqual(report["reconciled_subtotal"], "1562.00")
        data["bond"]["rounding_increment"] = -1
        with self.assertRaises(InputError):
            review_estimate(data)

    def test_estimate_rejects_bad_price_or_quantity_mode(self):
        data = estimate_input()
        data["rows"][1]["scheduled_unit_price"] = 10
        with self.assertRaises(InputError):
            review_estimate(data)
        data = estimate_input()
        data["rows"][0]["unit"] = "each"
        with self.assertRaises(InputError):
            review_estimate(data)

    def test_estimate_dollar_extension_and_lf(self):
        data = estimate_input()
        data["extension_rounding"] = "dollar"
        data["rows"][0]["unit"] = "LF"
        data["rows"][0]["scheduled_unit_price"] = 12.255
        result = review_estimate(data)
        self.assertEqual(result["rows"][0]["reconciled_amount"], "1238")

    def test_spillway_stage_boundary_and_missing(self):
        result = review_spillway(spillway_input())
        self.assertEqual(result["conditional_weir_capacity_cfs"], 60)
        self.assertEqual(result["freeboard_comparison"], "meets_supplied_freeboard")
        self.assertEqual(result["flow_comparison"], "meets_supplied_flow_at_stage")
        data = spillway_input()
        data.update(crest_elevation_ft=2858.5, berm_elevation_ft=2859.2,
                    routed_wsel_ft=2858.2, required_freeboard_ft=1)
        self.assertEqual(review_spillway(data)["freeboard_comparison"], "meets_supplied_freeboard")
        data = spillway_input()
        data["routed_wsel_ft"] = math.nextafter(101, math.inf)
        self.assertEqual(review_spillway(data)["freeboard_comparison"], "below_supplied_freeboard")
        data["routed_wsel_ft"] = None
        data["berm_elevation_ft"] = 100.7
        result = review_spillway(data)
        self.assertFalse(result["positive_flow_freeboard_possible"])
        self.assertEqual(result["freeboard_comparison"], "inconclusive_no_routed_stage")
        self.assertIsNone(result["conditional_weir_capacity_cfs"])

    def test_spillway_invalid(self):
        for field, value in (("crest_length_ft", 0), ("berm_elevation_ft", 99),
                             ("weir_coefficient", float("nan"))):
            data = spillway_input()
            data[field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                review_spillway(data)

    def test_spillway_missing_limits_do_not_block_independent_stage_geometry(self):
        data = spillway_input()
        del data["weir_coefficient"]
        data["required_freeboard_ft"] = None
        report = review_spillway(data)
        self.assertEqual(report["missing_inputs"], [
            {"path": "required_freeboard_ft", "state": "null", "required_for": "freeboard_comparison"},
            {"path": "weir_coefficient", "state": "omitted",
             "required_for": "conditional_weir_capacity_cfs"},
        ])
        self.assertEqual(report["available_freeboard_ft"], 1)
        self.assertEqual(report["routed_head_ft"], 1)
        self.assertIsNone(report["conditional_weir_capacity_cfs"])
        self.assertIsNone(report["positive_flow_freeboard_possible"])
        self.assertEqual(report["freeboard_comparison"], "inconclusive_missing_freeboard_requirement")
        self.assertEqual(report["flow_comparison"], "inconclusive")
        data["weir_coefficient"] = 3
        data["required_freeboard_ft"] = 1
        report = review_spillway(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["flow_comparison"], "meets_supplied_flow_at_stage")

    def test_spillway_does_not_compare_basin_inflow_as_spillway_discharge(self):
        data = spillway_input()
        data["flow_basis"] = "basin_inflow"
        data["design_flow_cfs"] = 100

        result = review_spillway(data)

        self.assertEqual(result["conditional_weir_capacity_cfs"], 60)
        self.assertEqual(result["flow_comparison"], "inconclusive_flow_basis_not_spillway_discharge")
        self.assertEqual(result["flow_basis"], "basin_inflow")

    def test_partial_flow_basis_preserves_capacity_but_withholds_comparison(self):
        data = spillway_input()
        del data["flow_basis_evidence"]
        report = review_spillway(data)
        self.assertIn({
            "path": "flow_basis_evidence", "state": "omitted", "required_for": "flow_comparison",
        }, report["missing_inputs"])
        self.assertEqual(report["conditional_weir_capacity_cfs"], 60)
        self.assertEqual(report["flow_comparison"], "inconclusive_missing_flow_basis_evidence")

        data = spillway_input()
        del data["flow_basis"]
        report = review_spillway(data)
        self.assertIn({
            "path": "flow_basis", "state": "omitted", "required_for": "flow_comparison",
        }, report["missing_inputs"])
        self.assertEqual(report["flow_basis"], "unknown")
        self.assertEqual(report["flow_comparison"], "inconclusive_flow_basis_not_spillway_discharge")

        data = spillway_input()
        data["flow_basis"] = None
        data["flow_basis_evidence"] = None
        report = review_spillway(data)
        self.assertEqual(report["missing_inputs"], [
            {"path": "flow_basis", "state": "null", "required_for": "flow_comparison"},
            {"path": "flow_basis_evidence", "state": "null", "required_for": "flow_comparison"},
        ])
        self.assertEqual(report["flow_comparison"], "inconclusive_flow_basis_not_spillway_discharge")

    def test_inflow_above_weir_capacity_does_not_establish_overtopping(self):
        data = spillway_input()
        data.update(crest_elevation_ft=2858.5, berm_elevation_ft=2859.2,
                    routed_wsel_ft=2857.91, design_flow_cfs=88.4,
                    flow_basis="basin_inflow", flow_basis_evidence="supplied inflow")

        result = review_spillway(data)

        self.assertEqual(result["routed_head_ft"], 0)
        self.assertEqual(result["conditional_weir_capacity_cfs"], 0)
        self.assertEqual(result["freeboard_comparison"], "meets_supplied_freeboard")
        self.assertEqual(result["flow_comparison"],
                         "inconclusive_flow_basis_not_spillway_discharge")

    def test_spillway_missing_or_invalid_flow_basis_is_not_treated_as_outflow(self):
        data = spillway_input()
        del data["flow_basis"]
        del data["flow_basis_evidence"]
        self.assertEqual(review_spillway(data)["flow_comparison"],
                         "inconclusive_flow_basis_not_spillway_discharge")
        data["flow_basis"] = "spillway_discharge"
        report = review_spillway(data)
        self.assertIn({
            "path": "flow_basis_evidence", "state": "omitted", "required_for": "flow_comparison",
        }, report["missing_inputs"])
        self.assertEqual(report["flow_comparison"], "inconclusive_missing_flow_basis_evidence")
        data["flow_basis_evidence"] = "synthetic"
        data["flow_basis"] = "unsupported"
        with self.assertRaisesRegex(InputError, "flow_basis"):
            review_spillway(data)

    def test_dispatch_and_protection_for_all_tools(self):
        class Session:
            workdir = "/work"

            def __init__(self, data):
                self.data = data
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        treated = settlement_input()
        treated["footings"][0]["improvement"] = {
            "pier_count": 2, "pier_diameter_in": 12, "treatment_depth_ft": 1,
            "stress_concentration_ratio": 10, "stiffness_pci": 100,
            "minimum_area_ratio": 0.2, "maximum_pier_stress_psf": 18000,
            "evidence": "synthetic",
        }
        partial_wall = wall_stability_input()
        partial_wall["uplift"] = None
        partial_spillway = spillway_input()
        del partial_spillway["weir_coefficient"]
        for name, data in (("review_layered_settlement", settlement_input()),
                           ("review_layered_settlement", treated),
                           ("review_wall_footing_stability", wall_stability_input()),
                           ("review_wall_footing_stability", partial_wall),
                           ("review_estimate", estimate_input()), ("review_spillway", spillway_input()),
                           ("review_spillway", partial_spillway)):
            with self.subTest(name=name):
                session = Session(data)
                agent = Agent(session)
                result = asyncio.run(agent.run_tool(name, {"input_path": "in.yaml", "output_path": "out.json"}))
                self.assertIn("Partial review", result)
                report = json.loads(session.writes["out.json"])
                self.assertEqual(report["status"], "partial")
                if data is treated:
                    self.assertGreater(report["footings"][0]["improvement"]["top_of_pier_stress_psf"], 18000)
                if data is partial_wall:
                    self.assertEqual(report["missing_inputs"], [
                        {"path": "uplift", "state": "null", "required_for": "uplift_case"},
                    ])
                    self.assertEqual(report["uplift"]["comparison"], "not_evaluated")
                if data is partial_spillway:
                    self.assertEqual(report["missing_inputs"], [{
                        "path": "weir_coefficient",
                        "state": "omitted",
                        "required_for": "conditional_weir_capacity_cfs",
                    }])
                    self.assertIsNone(report["conditional_weir_capacity_cfs"])
                result = asyncio.run(agent.run_tool(name, {"input_path": "in.yaml", "output_path": "./in.yaml"}))
                self.assertIn("must differ", result)


if __name__ == "__main__":
    unittest.main()
