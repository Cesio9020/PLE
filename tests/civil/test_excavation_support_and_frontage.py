"""Focused tests for conditional support and frontage reviews."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.civil.geotechnical.excavation_support import review_excavation_support
from engineering.civil.site_layout.frontage_trees import review_frontage_trees
from engineering.common.validation import InputError
from harness import Agent


def support():
    return {
        "basis_evidence": "synthetic",
        "excavation_elevation_ft": 106,
        "toe_elevation_ft": 99.5,
        "assumed_resistance_layer_bottom_ft": 100,
        "anchor_elevation_ft": 125.5,
        "anchor_angle_deg": 20,
        "free_length_ft": 25,
        "bond_length_ft": 24,
        "anchor_spacing_ft": 6,
        "hole_diameter_in": 6,
        "bond_stress_psi": 20,
        "required_bond_factor_of_safety": 1.5,
        "driving_load_lb_per_ft": 19610,
        "unfactored_passive_load_lb_per_ft": 16211,
        "passive_factor_of_safety": 1.5,
    }


def frontage():
    return {
        "criteria_evidence": "synthetic",
        "spacing_ft": 20,
        "rounding": "aggregate",
        "inventory_complete": True,
        "inventory_evidence": "synthetic",
        "segments": [
            {"id": "A", "length_ft": 21, "trees": 1, "evidence": "synthetic"},
            {"id": "B", "length_ft": 19, "trees": 1, "evidence": "synthetic"},
        ],
    }


class CivilReviewTests(unittest.TestCase):
    def test_support_arithmetic_and_layer_boundary(self):
        data = support()
        result = review_excavation_support(data)
        self.assertAlmostEqual(result["conditional_anchor_load_lb"], 56205.6, delta=0.1)
        self.assertAlmostEqual(result["calculated_bond_capacity_lb"], 108573.4, delta=0.1)
        self.assertEqual(result["penetration_below_assumed_layer_ft"], 0.5)
        self.assertEqual(result["bond_comparison"], "inconclusive_layer_model")
        data["assumed_resistance_layer_bottom_ft"] = 99.5
        self.assertEqual(review_excavation_support(data)["bond_comparison"], "meets_supplied_factor")
        data["required_bond_factor_of_safety"] = 2
        self.assertEqual(review_excavation_support(data)["bond_comparison"], "below_supplied_factor")
        data["unfactored_passive_load_lb_per_ft"] = 100000
        result = review_excavation_support(data)
        self.assertIsNone(result["conditional_bond_factor_of_safety"])
        self.assertEqual(result["bond_comparison"], "no_anchor_reaction_in_supplied_model")
        data["assumed_resistance_layer_bottom_ft"] = 100
        self.assertEqual(review_excavation_support(data)["bond_comparison"], "inconclusive_layer_model")

    def test_support_invalid_and_overflow(self):
        for field, value in (("anchor_angle_deg", 90), ("bond_length_ft", float("inf")),
                             ("anchor_spacing_ft", 1e308), ("assumed_resistance_layer_bottom_ft", 107)):
            with self.subTest(field=field):
                data = support()
                data[field] = value
                with self.assertRaises(InputError):
                    review_excavation_support(data)

    def test_support_missing_loads_preserve_independent_geometry_and_bond_capacity(self):
        data = support()
        data["assumed_resistance_layer_bottom_ft"] = 99.5
        data["unfactored_passive_load_lb_per_ft"] = None
        del data["driving_load_lb_per_ft"]
        report = review_excavation_support(data)
        self.assertEqual(report["missing_inputs"], [
            {
                "path": "driving_load_lb_per_ft",
                "state": "omitted",
                "required_for": "conditional_anchor_load_and_bond_factor_of_safety",
            },
            {
                "path": "unfactored_passive_load_lb_per_ft",
                "state": "null",
                "required_for": "conditional_anchor_load_and_bond_factor_of_safety",
            },
        ])
        self.assertEqual(report["bond_comparison"], "inconclusive_missing_load_inputs")
        self.assertIsNone(report["conditional_anchor_load_lb"])
        self.assertIsNone(report["conditional_bond_factor_of_safety"])
        self.assertAlmostEqual(report["calculated_bond_capacity_lb"], 108573.4, delta=0.1)
        self.assertEqual(report["embedment_ft"], 6.5)
        data["driving_load_lb_per_ft"] = 19610
        data["unfactored_passive_load_lb_per_ft"] = 16211
        report = review_excavation_support(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["bond_comparison"], "meets_supplied_factor")
        del data["driving_load_lb_per_ft"]
        data["assumed_resistance_layer_bottom_ft"] = 100
        self.assertEqual(review_excavation_support(data)["bond_comparison"], "inconclusive_layer_model")
        data["passive_factor_of_safety"] = -1
        with self.assertRaises(InputError):
            review_excavation_support(data)

    def test_support_missing_bond_criteria_preserve_independent_calculations(self):
        data = support()
        data["assumed_resistance_layer_bottom_ft"] = 99.5
        data["bond_stress_psi"] = None
        report = review_excavation_support(data)
        self.assertIn({
            "path": "bond_stress_psi",
            "state": "null",
            "required_for": "bond_capacity_and_factor_of_safety",
        }, report["missing_inputs"])
        self.assertIsNone(report["calculated_bond_capacity_lb"])
        self.assertIsNone(report["conditional_bond_factor_of_safety"])
        self.assertAlmostEqual(report["conditional_anchor_load_lb"], 56205.6, delta=0.1)
        self.assertEqual(report["bond_comparison"], "inconclusive_missing_inputs")

        data = support()
        data["assumed_resistance_layer_bottom_ft"] = 99.5
        del data["required_bond_factor_of_safety"]
        report = review_excavation_support(data)
        self.assertIn({
            "path": "required_bond_factor_of_safety",
            "state": "omitted",
            "required_for": "bond_comparison",
        }, report["missing_inputs"])
        self.assertAlmostEqual(report["calculated_bond_capacity_lb"], 108573.4, delta=0.1)
        self.assertAlmostEqual(report["conditional_bond_factor_of_safety"], 1.932, places=3)
        self.assertEqual(report["bond_comparison"], "inconclusive_missing_inputs")

    def test_support_flags_unexplained_undrained_strength_discrepancy(self):
        data = support()
        data["assumed_resistance_layer_bottom_ft"] = 99
        data["undrained_strength_reference"] = {
            "adopted_psf": 1400, "reference_min_psf": 900, "reference_max_psf": 1100,
            "evidence": "synthetic comparable clay strength records",
        }
        result = review_excavation_support(data)
        self.assertEqual(result["undrained_strength_reference"]["comparison"], "above_supplied_range")
        self.assertEqual(result["bond_comparison"], "inconclusive_strength_basis")
        data["undrained_strength_reference"]["adopted_psf"] = 1100
        result = review_excavation_support(data)
        self.assertEqual(result["undrained_strength_reference"]["comparison"], "within_supplied_range")
        self.assertEqual(result["bond_comparison"], "meets_supplied_factor")
        data["undrained_strength_reference"]["adopted_psf"] = 899
        self.assertEqual(review_excavation_support(data)["undrained_strength_reference"]["comparison"],
                         "below_supplied_range")
        data["assumed_resistance_layer_bottom_ft"] = 100
        self.assertEqual(review_excavation_support(data)["bond_comparison"], "inconclusive_layer_model")

    def test_support_rejects_invalid_strength_range(self):
        data = support()
        data["undrained_strength_reference"] = {
            "adopted_psf": 1400, "reference_min_psf": 1100, "reference_max_psf": 900,
            "evidence": "synthetic",
        }
        with self.assertRaisesRegex(InputError, "reference_min_psf"):
            review_excavation_support(data)

    def test_support_screens_uniform_clay_toe_moment(self):
        data = support()
        data["assumed_resistance_layer_bottom_ft"] = 99.5
        data["undrained_clay_toe_model"] = {
            "shear_strength_psf": 1400, "vertical_overburden_psf": 3106,
            "driving_moment_ft_lb_per_ft": 237293, "required_factor_of_safety": 1.5,
            "evidence": "synthetic uniform clay model",
        }
        toe = review_excavation_support(data)["undrained_clay_toe_model"]
        self.assertEqual(toe["net_pressure_psf"], 2494)
        self.assertEqual(toe["clay_embedment_ft"], 6.5)
        self.assertAlmostEqual(toe["clay_resistance_lb_per_ft"], 16211)
        self.assertAlmostEqual(toe["clay_resisting_moment_ft_lb_per_ft"], 16211 * 22.75)
        self.assertAlmostEqual(toe["clay_moment_ratio"], 16211 * 22.75 / 237293)
        self.assertEqual(toe["comparison"], "meets_supplied_factor_in_model")

        data["assumed_resistance_layer_bottom_ft"] = 100
        toe = review_excavation_support(data)["undrained_clay_toe_model"]
        self.assertEqual(toe["clay_embedment_ft"], 6)
        self.assertAlmostEqual(toe["clay_resisting_moment_ft_lb_per_ft"], 2494 * 6 * 22.5)
        self.assertEqual(toe["comparison"], "inconclusive_additional_stratum")
        data["assumed_resistance_layer_bottom_ft"] = 106
        toe = review_excavation_support(data)["undrained_clay_toe_model"]
        self.assertEqual(toe["comparison"], "inconclusive_no_clay_embedment")
        self.assertIsNone(toe["clay_resistance_lb_per_ft"])

    def test_support_toe_model_rejects_nonpositive_pressure_and_flags_strength(self):
        data = support()
        data["assumed_resistance_layer_bottom_ft"] = 99.5
        data["undrained_clay_toe_model"] = {
            "shear_strength_psf": 700, "vertical_overburden_psf": 3106,
            "driving_moment_ft_lb_per_ft": 237293, "required_factor_of_safety": 1.5,
            "evidence": "synthetic",
        }
        toe = review_excavation_support(data)["undrained_clay_toe_model"]
        self.assertEqual(toe["comparison"], "inconclusive_nonpositive_net_pressure")
        self.assertIsNone(toe["clay_moment_ratio"])
        data["undrained_clay_toe_model"]["shear_strength_psf"] = 1400
        data["undrained_strength_reference"] = {
            "adopted_psf": 1400, "reference_min_psf": 900, "reference_max_psf": 1100,
            "evidence": "synthetic comparable clay strength records",
        }
        self.assertEqual(review_excavation_support(data)["undrained_clay_toe_model"]["comparison"],
                         "inconclusive_strength_basis")
        data["undrained_clay_toe_model"]["shear_strength_psf"] = 1100
        toe = review_excavation_support(data)["undrained_clay_toe_model"]
        self.assertEqual(toe["comparison"], "below_supplied_factor_in_model")
        data["undrained_clay_toe_model"]["driving_moment_ft_lb_per_ft"] = 0
        with self.assertRaises(InputError):
            review_excavation_support(data)

    def test_incomplete_toe_model_keeps_bond_and_known_toe_results(self):
        data = support()
        data["assumed_resistance_layer_bottom_ft"] = 99.5
        data["undrained_clay_toe_model"] = {
            "shear_strength_psf": 1400, "vertical_overburden_psf": 3106,
            "required_factor_of_safety": None, "evidence": "synthetic",
        }
        report = review_excavation_support(data)
        toe = report["undrained_clay_toe_model"]
        expected_toe_missing = [
            {
                "path": "undrained_clay_toe_model.driving_moment_ft_lb_per_ft",
                "state": "omitted",
                "required_for": "clay_toe_moment_ratio",
            },
            {
                "path": "undrained_clay_toe_model.required_factor_of_safety",
                "state": "null",
                "required_for": "clay_toe_comparison",
            },
        ]
        self.assertEqual(report["missing_inputs"], expected_toe_missing)
        self.assertEqual(toe["missing_inputs"], expected_toe_missing)
        self.assertAlmostEqual(toe["clay_resistance_lb_per_ft"], 16211)
        self.assertAlmostEqual(toe["clay_resisting_moment_ft_lb_per_ft"], 16211 * 22.75)
        self.assertIsNone(toe["clay_moment_ratio"])
        self.assertEqual(toe["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(report["bond_comparison"], "meets_supplied_factor")
        data["undrained_clay_toe_model"]["driving_moment_ft_lb_per_ft"] = 237293
        data["undrained_clay_toe_model"]["required_factor_of_safety"] = 1.5
        report = review_excavation_support(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["undrained_clay_toe_model"]["comparison"], "meets_supplied_factor_in_model")
        del data["undrained_clay_toe_model"]["shear_strength_psf"]
        toe = review_excavation_support(data)["undrained_clay_toe_model"]
        self.assertIsNone(toe["net_pressure_psf"])
        self.assertEqual(toe["comparison"], "inconclusive_missing_inputs")
        data["undrained_clay_toe_model"]["vertical_overburden_psf"] = -1
        with self.assertRaises(InputError):
            review_excavation_support(data)

    def test_frontage_rounding_missing_and_boundary(self):
        data = frontage()
        self.assertEqual(review_frontage_trees(data)["comparison"], "count_meets_supplied_ratio")
        data["rounding"] = "per_segment"
        result = review_frontage_trees(data)
        self.assertEqual((result["trees_required"], result["additional_trees"]), (3, 1))
        self.assertEqual(result["comparison"], "count_shortfall")
        data["inventory_complete"] = False
        result = review_frontage_trees(data)
        self.assertEqual(result["comparison"], "inconclusive")
        self.assertIsNone(result["additional_trees"])
        self.assertEqual(result["conditional_count_shortfall"], 1)
        data["segments"][1]["length_ft"] = None
        self.assertIsNone(review_frontage_trees(data)["trees_required"])
        data = frontage()
        data["spacing_ft"] = 0.02
        data["segments"] = [{"id": "A", "length_ft": 0.14, "trees": 7, "evidence": "synthetic"}]
        self.assertEqual(review_frontage_trees(data)["trees_required"], 7)
        data["segments"][0]["length_ft"] = math.nextafter(0.14, math.inf)
        self.assertEqual(review_frontage_trees(data)["trees_required"], 8)

    def test_frontage_invalid_inputs(self):
        data = frontage()
        data["segments"][1]["id"] = "a"
        with self.assertRaisesRegex(InputError, "unique"):
            review_frontage_trees(data)
        for field, value in (("spacing_ft", 0), ("inventory_complete", 1), ("rounding", "nearest")):
            data = frontage()
            data[field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                review_frontage_trees(data)

    def test_missing_frontage_values_are_reported_while_known_segments_are_checked(self):
        data = frontage()
        data["rounding"] = "per_segment"
        del data["segments"][1]["length_ft"]
        data["segments"][1]["trees"] = None
        report = review_frontage_trees(data)
        self.assertEqual(report["missing_inputs"], [
            {"path": "segments[1].length_ft", "state": "omitted", "required_for": "trees_required"},
            {"path": "segments[1].trees", "state": "null", "required_for": "count_shortfall"},
        ])
        self.assertEqual(report["segments"][0]["trees_required"], 2)
        self.assertEqual(report["segments"][0]["conditional_count_shortfall"], 1)
        self.assertEqual(report["known_length_subtotal_ft"], 21)
        self.assertEqual(report["known_trees_subtotal"], 1)
        self.assertIsNone(report["total_length_ft"])
        self.assertIsNone(report["trees_counted"])
        self.assertIsNone(report["additional_trees"])
        self.assertEqual(report["comparison"], "inconclusive")
        data["segments"][1].update(length_ft=19, trees=1)
        report = review_frontage_trees(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["comparison"], "count_shortfall")

    def test_frontage_per_segment_shortfalls_cannot_be_offset_by_other_segments(self):
        data = frontage()
        data["rounding"] = "per_segment"
        data["segments"] = [
            {"id": "A", "length_ft": 40, "trees": 4, "evidence": "synthetic"},
            {"id": "B", "length_ft": 40, "trees": 0, "evidence": "synthetic"},
        ]
        self.assertEqual(review_frontage_trees(data)["comparison"], "count_meets_supplied_ratio")
        data["comparison_scope"] = "per_segment"
        result = review_frontage_trees(data)
        self.assertEqual(result["trees_required"], 4)
        self.assertEqual(result["additional_trees"], 2)
        self.assertEqual(result["segments"][1]["conditional_count_shortfall"], 2)
        self.assertEqual(result["comparison"], "count_shortfall")
        data["irrigation"] = {"gallons_per_tree_year": 1500, "baseline_gallons_per_year": 10000,
                              "evidence": "synthetic"}
        self.assertEqual(review_frontage_trees(data)["irrigation"]["additional_gallons_per_year"], 3000)
        data["inventory_complete"] = False
        result = review_frontage_trees(data)
        self.assertEqual(result["conditional_count_shortfall"], 2)
        self.assertIsNone(result["additional_trees"])
        self.assertEqual(result["comparison"], "inconclusive")
        data["segments"][1]["trees"] = None
        result = review_frontage_trees(data)
        self.assertIsNone(result["segments"][1]["conditional_count_shortfall"])
        self.assertIsNone(result["irrigation"]["additional_gallons_per_year"])

    def test_frontage_segment_scope_requires_segment_rounding(self):
        data = frontage()
        data["comparison_scope"] = "per_segment"
        with self.assertRaisesRegex(InputError, "per_segment"):
            review_frontage_trees(data)

    def test_frontage_irrigation_requires_complete_inventory(self):
        data = frontage()
        data["segments"] = [{"id": "A", "length_ft": 4160, "trees": 58, "evidence": "synthetic"}]
        data["irrigation"] = {"gallons_per_tree_year": 2000, "baseline_gallons_per_year": 1000000,
                              "evidence": "synthetic annual rates"}
        result = review_frontage_trees(data)
        self.assertEqual(result["additional_trees"], 150)
        self.assertEqual(result["irrigation"]["additional_gallons_per_year"], 300000)
        self.assertAlmostEqual(result["irrigation"]["additional_acre_feet_per_year"], 0.920665, places=6)
        self.assertEqual(result["irrigation"]["total_gallons_per_year"], 1300000)
        data["inventory_complete"] = False
        irrigation = review_frontage_trees(data)["irrigation"]
        self.assertIsNone(irrigation["additional_gallons_per_year"])
        self.assertIsNone(irrigation["total_gallons_per_year"])
        data["inventory_complete"] = True
        data["irrigation"]["baseline_gallons_per_year"] = None
        report = review_frontage_trees(data)
        self.assertIsNone(report["irrigation"]["total_gallons_per_year"])
        self.assertIn({
            "path": "irrigation.baseline_gallons_per_year",
            "state": "null",
            "required_for": "total_gallons_per_year",
        }, report["missing_inputs"])
        data["irrigation"]["gallons_per_tree_year"] = -1
        with self.assertRaises(InputError):
            review_frontage_trees(data)
        data["irrigation"]["gallons_per_tree_year"] = 1e308
        with self.assertRaisesRegex(InputError, "must be finite"):
            review_frontage_trees(data)

    def test_missing_irrigation_inputs_preserve_independent_values(self):
        data = frontage()
        data["rounding"] = "per_segment"
        data["irrigation"] = {"gallons_per_tree_year": 1500, "evidence": "synthetic"}
        report = review_frontage_trees(data)
        self.assertEqual(report["irrigation"]["additional_gallons_per_year"], 1500)
        self.assertIsNone(report["irrigation"]["total_gallons_per_year"])
        self.assertIn({
            "path": "irrigation.baseline_gallons_per_year",
            "state": "omitted",
            "required_for": "total_gallons_per_year",
        }, report["missing_inputs"])

        data["irrigation"] = {"baseline_gallons_per_year": 10000, "evidence": "synthetic"}
        report = review_frontage_trees(data)
        self.assertEqual(report["irrigation"]["baseline_gallons_per_year"], 10000)
        self.assertIsNone(report["irrigation"]["additional_gallons_per_year"])
        self.assertIsNone(report["irrigation"]["total_gallons_per_year"])
        self.assertIn({
            "path": "irrigation.gallons_per_tree_year",
            "state": "omitted",
            "required_for": "additional_gallons_per_year",
        }, report["missing_inputs"])

    def test_dispatch_and_input_protection(self):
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

        for name, data, result_key in (
            ("review_excavation_support", support(), "bond_comparison"),
            ("review_frontage_trees", frontage(), "comparison"),
        ):
            with self.subTest(name=name):
                session = Session(data)
                agent = Agent(session)
                result = asyncio.run(agent.run_tool(name, {"input_path": "in.yaml", "output_path": "out.json"}))
                self.assertIn("Partial review", result)
                self.assertIn(result_key, json.loads(session.writes["out.json"]))
                result = asyncio.run(agent.run_tool(name, {"input_path": "in.yaml", "output_path": "./in.yaml"}))
                self.assertIn("must differ", result)

        data = frontage()
        data["rounding"] = "per_segment"
        data["irrigation"] = {"gallons_per_tree_year": 1500, "baseline_gallons_per_year": None,
                              "evidence": "synthetic"}
        session = Session(data)
        asyncio.run(Agent(session).run_tool(
            "review_frontage_trees", {"input_path": "in.yaml", "output_path": "out.json"}))
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["irrigation"]["additional_gallons_per_year"], 1500)
        data = support()
        data["undrained_clay_toe_model"] = {"evidence": "synthetic"}
        session = Session(data)
        asyncio.run(Agent(session).run_tool(
            "review_excavation_support", {"input_path": "in.yaml", "output_path": "out.json"}))
        report = json.loads(session.writes["out.json"])
        self.assertEqual(len(report["undrained_clay_toe_model"]["missing_inputs"]), 4)
        self.assertEqual(report["undrained_clay_toe_model"]["comparison"], "inconclusive_missing_inputs")


if __name__ == "__main__":
    unittest.main()
