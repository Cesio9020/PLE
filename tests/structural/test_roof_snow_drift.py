"""Tests for the project-specific single-face snow-drift screen."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.snow.roof_drift import calculate_roof_snow_drift
from harness import Agent


def criteria():
    return {
        "evidence": "synthetic drift coefficients",
        "minimum_fetch_ft": 20,
        "clear_height_thresholds_ft": {"windward": 2, "sheltered": 2, "parapet": 0},
        "height_coefficient": 0.43, "fetch_exponent": 1 / 3,
        "ground_snow_offset_psf": 10, "ground_exponent": 1 / 4,
        "height_offset_ft": 1.5,
        "face_factors": {"windward": 0.75, "sheltered": 1, "parapet": 0.75},
        "full_width_factor": 4, "truncated_width_cap_factor": 8,
    }


def example():
    return {
        "obstruction_id": "synthetic enclosure",
        "evidence": "synthetic geometry and project criteria",
        "method": "synthetic drift method", "criteria": criteria(),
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
        del data["criteria"]
        with self.assertRaisesRegex(InputError, "criteria"):
            calculate_roof_snow_drift(data)

    def test_source_backed_coefficients_change_the_screen(self):
        data = example()
        data["criteria"]["minimum_fetch_ft"] = 80
        data["criteria"]["face_factors"]["windward"] = 0.5
        result = calculate_roof_snow_drift(data)
        expected = (0.43 * 80 ** (1 / 3) * 73 ** (1 / 4) - 1.5) * 0.5
        self.assertAlmostEqual(result["drift_height_ft"], expected)
        self.assertEqual(result["criteria_evidence"], "synthetic drift coefficients")
        data["criteria"]["clear_height_thresholds_ft"]["windward"] = 20
        self.assertEqual(calculate_roof_snow_drift(data)["calculation"], "not_evaluated")
        del data["criteria"]["face_factors"]["parapet"]
        self.assertEqual(calculate_roof_snow_drift(data)["calculation"], "not_evaluated")
        data = example()
        data["criteria"]["truncated_width_cap_factor"] = 2
        with self.assertRaisesRegex(InputError, "truncated-width cap"):
            calculate_roof_snow_drift(data)

    def test_missing_fetch_and_ground_load_preserve_height_screen(self):
        data = example()
        del data["fetch_ft"]
        data["ground_snow_psf"] = None
        report = calculate_roof_snow_drift(data)
        self.assertEqual(report["missing_inputs"], ["fetch_ft", "ground_snow_psf"])
        self.assertGreater(report["clear_height_ft"], 0)
        self.assertIsNone(report["effective_fetch_ft"])
        self.assertEqual(report["calculation"], "not_evaluated")
        data["fetch_ft"] = 60
        data["ground_snow_psf"] = 63
        report = calculate_roof_snow_drift(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["calculation"], "calculated")
        data["fetch_ft"] = "unknown"
        with self.assertRaises(InputError):
            calculate_roof_snow_drift(data)

    def test_missing_selected_face_inputs_do_not_block_other_faces(self):
        data = example()
        del data["criteria"]["face_factors"]["parapet"]
        report = calculate_roof_snow_drift(data)
        self.assertEqual(report["calculation"], "calculated")
        self.assertEqual(report["missing_inputs"], [])
        data["face_type"] = "parapet"
        report = calculate_roof_snow_drift(data)
        self.assertIn("criteria.face_factors.parapet", report["missing_inputs"])
        self.assertEqual(report["calculation"], "not_evaluated")
        self.assertGreater(report["clear_height_ft"], 0)
        data["criteria"]["face_factors"]["parapet"] = ""
        with self.assertRaises(InputError):
            calculate_roof_snow_drift(data)

    def test_partial_geometry_and_formula_dependencies(self):
        data = example()
        data["snow_density_pcf"] = None
        data["obstruction_height_ft"] = None
        report = calculate_roof_snow_drift(data)
        self.assertEqual(report["missing_inputs"], ["obstruction_height_ft", "snow_density_pcf"])
        self.assertIsNone(report["balanced_depth_ft"])
        self.assertIsNone(report["clear_height_ft"])
        self.assertEqual(report["effective_fetch_ft"], 60)
        self.assertEqual(report["calculation"], "not_evaluated")
        data = example()
        del data["criteria"]["truncated_width_cap_factor"]
        report = calculate_roof_snow_drift(data)
        self.assertEqual(report["calculation"], "calculated")
        self.assertEqual(report["shape"], "full_height")
        self.assertIn("criteria.truncated_width_cap_factor", report["missing_inputs"])
        data["obstruction_height_ft"] = 3.5
        data["face_type"] = "parapet"
        report = calculate_roof_snow_drift(data)
        self.assertEqual(report["calculation"], "not_evaluated")
        self.assertEqual(report["shape"], "truncated")
        self.assertGreater(report["peak_surcharge_psf"], 0)
        self.assertIsNone(report["drift_width_ft"])
        data = example()
        data["criteria"]["clear_height_thresholds_ft"] = None
        data["criteria"]["height_coefficient"] = None
        report = calculate_roof_snow_drift(data)
        self.assertIn("criteria.clear_height_thresholds_ft.windward", report["missing_inputs"])
        self.assertIn("criteria.height_coefficient", report["missing_inputs"])
        self.assertIsNotNone(report["clear_height_ft"])
        self.assertEqual(report["calculation"], "not_evaluated")
        data["criteria"]["fetch_exponent"] = 6
        with self.assertRaises(InputError):
            calculate_roof_snow_drift(data)

    def test_harness_dispatch_and_overwrite_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}
                self.data = example()

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "calculate_roof_snow_drift", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("calculation: calculated", result)
        self.assertEqual(json.loads(session.writes["out.json"])["shape"], "full_height")
        session.data["fetch_ft"] = None
        result = asyncio.run(agent.run_tool(
            "calculate_roof_snow_drift", {"input_path": "in.yaml", "output_path": "partial.json"}))
        self.assertIn("calculation: not_evaluated", result)
        self.assertEqual(json.loads(session.writes["partial.json"])["missing_inputs"], ["fetch_ft"])
        result = asyncio.run(agent.run_tool(
            "calculate_roof_snow_drift", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
