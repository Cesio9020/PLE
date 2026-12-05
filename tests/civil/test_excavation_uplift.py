"""Tests for a limited confined-water plug uplift screen."""

import asyncio
import copy
import json
import math
import unittest

import yaml

from engineering.civil.geotechnical.excavation_uplift import review_excavation_uplift
from engineering.common.validation import InputError
from harness import Agent


def example():
    return {
        "basis_evidence": "synthetic elevations and project criteria",
        "excavation_elevation_ft": 106,
        "aquifer_top_elevation_ft": 100,
        "plug_unit_weight_pcf": 120,
        "water_unit_weight_pcf": 62.4,
        "resistance_factor": 0.9,
        "required_factor_of_safety": 1.5,
        "scenarios": [
            {"id": "design", "head_elevation_ft": 106.5, "evidence": "synthetic design"},
            {"id": "trigger", "head_elevation_ft": 107, "evidence": "synthetic trigger"},
            {"id": "unknown", "head_elevation_ft": None, "evidence": "not established"},
        ],
    }


class ExcavationUpliftTests(unittest.TestCase):
    def test_scenario_and_trigger_distinction(self):
        result = review_excavation_uplift(example())
        self.assertEqual(result["plug_weight_psf"], 720)
        self.assertEqual(result["factored_resistance_psf"], 648)
        self.assertAlmostEqual(result["limiting_head_elevation_ft"], 100 + 648 / (62.4 * 1.5))
        design, trigger, unknown = result["scenarios"]
        self.assertAlmostEqual(design["uplift_psf"], 405.6)
        self.assertAlmostEqual(design["factor_of_safety"], 648 / 405.6)
        self.assertEqual(design["comparison"], "meets_supplied_factor")
        self.assertAlmostEqual(trigger["factor_of_safety"], 648 / (7 * 62.4))
        self.assertEqual(trigger["comparison"], "below_supplied_factor")
        self.assertEqual(unknown["comparison"], "inconclusive")
        self.assertIsNone(unknown["factor_of_safety"])

    def test_boundary_and_zero_pressure(self):
        data = example()
        limit = review_excavation_uplift(data)["limiting_head_elevation_ft"]
        data["scenarios"] = [
            {"id": "at-limit", "head_elevation_ft": limit, "evidence": "synthetic"},
            {"id": "above-limit", "head_elevation_ft": math.nextafter(limit, math.inf), "evidence": "synthetic"},
            {"id": "below-aquifer", "head_elevation_ft": 99, "evidence": "synthetic"},
        ]
        result = review_excavation_uplift(data)["scenarios"]
        self.assertEqual([row["comparison"] for row in result], [
            "meets_supplied_factor", "below_supplied_factor", "no_upward_pressure_in_model",
        ])
        self.assertIsNone(result[2]["factor_of_safety"])

    def test_invalid_inputs_are_not_treated_as_passes(self):
        for field, value in (("excavation_elevation_ft", 100), ("resistance_factor", 1.1),
                             ("water_unit_weight_pcf", 0), ("plug_unit_weight_pcf", float("inf"))):
            with self.subTest(field=field):
                data = example()
                data[field] = value
                with self.assertRaises(InputError):
                    review_excavation_uplift(data)
        data = example()
        data["scenarios"].append(copy.deepcopy(data["scenarios"][0]))
        with self.assertRaisesRegex(InputError, "unique"):
            review_excavation_uplift(data)

    def test_harness_dispatch_and_input_protection(self):
        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool("review_excavation_uplift", {
            "input_path": "in.yaml", "output_path": "out.json",
        }))
        self.assertIn("not an excavation authorization", result)
        self.assertEqual(json.loads(session.writes["out.json"])["scenarios"][1]["comparison"],
                         "below_supplied_factor")
        result = asyncio.run(agent.run_tool("review_excavation_uplift", {
            "input_path": "in.yaml", "output_path": "./in.yaml",
        }))
        self.assertIn("must differ", result)


if __name__ == "__main__":
    unittest.main()
