"""Focused tests for conditional support and frontage reviews."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.civil.geotechnical.excavation_support import review_excavation_support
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

        session = Session(support())
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "review_excavation_support", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Partial review", result)
        self.assertIn("bond_comparison", json.loads(session.writes["out.json"]))
        result = asyncio.run(agent.run_tool(
            "review_excavation_support", {"input_path": "in.yaml", "output_path": "./in.yaml"},
        ))
        self.assertIn("must differ", result)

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
