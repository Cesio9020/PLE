"""Tests for the project-specific single-face snow-drift screen."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.snow.roof_drift import calculate_roof_snow_drift
from harness import Agent


def example():
    return {
        "obstruction_id": "synthetic enclosure",
        "evidence": "synthetic geometry and project criteria",
        "method": "EOR-DC-RD-01 Rev 2 sections 5.3-5.5",
        "face_type": "windward", "fetch_ft": 60,
        "obstruction_height_ft": 12, "ground_snow_psf": 63,
        "flat_roof_snow_psf": 43.66, "snow_density_pcf": 22.19,
    }


class RoofSnowDriftTests(unittest.TestCase):
    def test_full_height_windward_and_fetch_minimum(self):
        data = example()
        result = calculate_roof_snow_drift(data)
        self.assertEqual(result["shape"], "full_height")
        self.assertAlmostEqual(result["drift_height_ft"], 2.5654346346403845)
        self.assertAlmostEqual(result["drift_width_ft"], 10.261738538561538)
        self.assertAlmostEqual(result["peak_surcharge_psf"], 56.92699454267014)
        self.assertAlmostEqual(result["peak_snow_load_psf"], 100.58699454267014)
        data["fetch_ft"] = 5
        short = calculate_roof_snow_drift(data)
        data["fetch_ft"] = 20
        minimum = calculate_roof_snow_drift(data)
        self.assertEqual(short["effective_fetch_ft"], 20)
        self.assertEqual(short["drift_width_ft"], minimum["drift_width_ft"])

    def test_truncation_cap_and_sheltered_face(self):
        data = example()
        data.update({"face_type": "parapet", "fetch_ft": 180, "obstruction_height_ft": 3.5})
        result = calculate_roof_snow_drift(data)
        self.assertEqual(result["shape"], "truncated")
        self.assertAlmostEqual(result["drift_width_ft"], 12.259576385759352)
        self.assertAlmostEqual(result["peak_surcharge_psf"], 34.005)
        data.update({"face_type": "sheltered", "obstruction_height_ft": 43.66 / 22.19 + 5})
        result = calculate_roof_snow_drift(data)
        expected_height = 0.43 * 180 ** (1 / 3) * 73 ** (1 / 4) - 1.5
        self.assertEqual(result["shape"], "truncated")
        self.assertAlmostEqual(result["drift_width_ft"], 4 * expected_height ** 2 / 5)
        self.assertLess(result["drift_width_ft"], 40)

    def test_threshold_missing_and_nonfinite_data(self):
        data = example()
        data.update({"flat_roof_snow_psf": 20, "snow_density_pcf": 20, "obstruction_height_ft": 3})
        result = calculate_roof_snow_drift(data)
        self.assertEqual(result["calculation"], "not_evaluated")
        self.assertNotIn("peak_surcharge_psf", result)
        data["face_type"] = "parapet"
        self.assertEqual(calculate_roof_snow_drift(data)["calculation"], "calculated")
        data["obstruction_height_ft"] = 1
        self.assertEqual(calculate_roof_snow_drift(data)["calculation"], "not_evaluated")
        data = example()
        data["fetch_ft"] = math.inf
        with self.assertRaisesRegex(InputError, "finite"):
            calculate_roof_snow_drift(data)
        data = example()
        data["method"] = "ASCE"
        with self.assertRaisesRegex(InputError, "explicitly select"):
            calculate_roof_snow_drift(data)

    def test_harness_dispatch_and_overwrite_protection(self):
        class FakeSession:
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

        session = FakeSession()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "calculate_roof_snow_drift", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("calculation: calculated", result)
        self.assertEqual(json.loads(session.writes["out.json"])["shape"], "full_height")
        result = asyncio.run(agent.run_tool(
            "calculate_roof_snow_drift", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
