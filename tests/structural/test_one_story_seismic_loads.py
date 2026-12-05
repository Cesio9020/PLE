"""Tests for the partial one-story seismic load arithmetic."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.seismic.one_story_loads import calculate_one_story_seismic_loads
from harness import Agent


def fema_example():
    return {
        "project_id": "FEMA P-2192-V1 section 7.6.1 example",
        "evidence": "FEMA P-2192-V1 section 7.6.1, pp. 285-287",
        "coefficient_evidence": "FEMA P-2192-V1 section 7.6.1, pp. 286-287",
        "cs": 0.25, "sds": 1.0, "ie": 1.0,
        "weights": [
            {"id": "roof", "role": "roof", "weight_kip": 4320, "evidence": "FEMA example"},
            {"id": "longitudinal", "role": "wall_x", "weight_kip": 2526, "evidence": "FEMA example"},
            {"id": "transverse", "role": "wall_y", "weight_kip": 1516, "evidence": "FEMA example"},
        ],
    }


class OneStorySeismicLoadsTests(unittest.TestCase):
    def test_published_one_story_example(self):
        report = calculate_one_story_seismic_loads(fema_example())
        self.assertEqual(report["total_weight_kip"], 8362)
        self.assertEqual(report["base_shear_kip"], 2090.5)
        x, y = report["directions"]["x"], report["directions"]["y"]
        self.assertEqual(x["diaphragm_tributary_weight_kip"], 5836)
        self.assertEqual(y["diaphragm_tributary_weight_kip"], 6846)
        self.assertEqual(x["parallel_wall_weight_kip"], 2526)
        self.assertEqual(x["force_terms"]["eq_12_10_1_kip"], 1459)
        self.assertEqual(y["force_terms"]["eq_12_10_1_kip"], 1711.5)
        self.assertAlmostEqual(y["force_terms"]["eq_12_10_2_spectral_term_kip"], 1369.2)
        self.assertAlmostEqual(y["force_terms"]["eq_12_10_3_spectral_term_kip"], 2738.4)
        self.assertIn("not a selected design force", report["limitations"])

    def test_missing_duplicate_and_nonfinite_inputs_are_rejected(self):
        data = fema_example()
        data["weights"].pop()
        with self.assertRaisesRegex(InputError, "roof, wall_x and wall_y"):
            calculate_one_story_seismic_loads(data)
        data = fema_example()
        data["weights"].append(copy.deepcopy(data["weights"][0]))
        with self.assertRaisesRegex(InputError, "duplicate weight id"):
            calculate_one_story_seismic_loads(data)
        data = fema_example()
        data["weights"][0]["weight_kip"] = float("inf")
        with self.assertRaisesRegex(InputError, "finite"):
            calculate_one_story_seismic_loads(data)
        data = fema_example()
        data["cs"] = 1e308
        with self.assertRaisesRegex(InputError, "base shear"):
            calculate_one_story_seismic_loads(data)

    def test_harness_dispatch_and_overwrite_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(fema_example()).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "calculate_one_story_seismic_loads", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("diaphragm design force is not selected", result)
        self.assertEqual(json.loads(session.writes["out.json"])["total_weight_kip"], 8362)
        result = asyncio.run(agent.run_tool(
            "calculate_one_story_seismic_loads", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
