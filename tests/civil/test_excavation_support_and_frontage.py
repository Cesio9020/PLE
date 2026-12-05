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


if __name__ == "__main__":
    unittest.main()
