"""Tests for supplied-coefficient equipment wind loads."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.structural.wind.equipment_wind import calculate_equipment_wind
from engineering.structural.steel_beams.beam_checks import InputError
from harness import Agent


def example():
    return {
        "equipment_id": "tower", "evidence": "synthetic equipment",
        "reference_point_ft": [0, 0, 0],
        "velocity": {
            "wind_speed_mph": 100, "kzt": 1, "kd": 1, "ground_elevation_ft": 0,
            "pressure_constant": 0.00256, "kz_coefficient": 1, "kz_reference_height_ft": 10,
            "kz_exponent": 1, "minimum_height_ft": 10, "elevation_coefficient": 0,
            "evidence": "synthetic velocity parameters",
        },
        "cases": [{
            "id": "wind-x", "evidence": "synthetic force coefficients",
            "components": [
                {"id": "lateral", "height_ft": 10, "area_sqft": 10, "force_coefficient": 1,
                 "gust_factor": 1, "direction": [1, 0, 0], "application_point_ft": [0, 0, 10],
                 "evidence": "synthetic projected area and force"},
                {"id": "uplift", "height_ft": 10, "area_sqft": 20, "force_coefficient": 0.5,
                 "gust_factor": 1, "direction": [0, 0, 1], "application_point_ft": [2, 0, 0],
                 "evidence": "synthetic uplift area and force"},
            ],
        }],
    }


class EquipmentWindTests(unittest.TestCase):
    def test_force_and_moment_resultants(self):
        case = calculate_equipment_wind(example())["cases"][0]
        self.assertAlmostEqual(case["components"][0]["velocity_pressure_psf"], 25.6)
        self.assertEqual(case["resultant_force_lb"], [256, 0, 256])
        self.assertEqual(case["resultant_moment_lb_ft"], [0, 2048, 0])

    def test_speed_height_and_force_factors(self):
        data = example()
        data["velocity"]["wind_speed_mph"] = 120
        data["cases"][0]["components"][0]["height_ft"] = 20
        data["cases"][0]["components"][0]["gust_factor"] = 0.5
        data["cases"][0]["components"][0]["direction"] = [-1, 0, 0]
        result = calculate_equipment_wind(data)["cases"][0]
        lateral = result["components"][0]
        self.assertAlmostEqual(lateral["velocity_pressure_psf"], 73.728)
        self.assertAlmostEqual(lateral["force_lb"][0], -368.64)
        self.assertAlmostEqual(lateral["moment_lb_ft"][1], -3686.4)

    def test_reference_point_and_minimum_pressure_height(self):
        data = example()
        data["reference_point_ft"] = [1, 2, 3]
        data["cases"][0]["components"] = [{
            "id": "lateral", "height_ft": 2, "area_sqft": 10, "force_coefficient": 1,
            "gust_factor": 1, "direction": [0, 1, 0], "application_point_ft": [3, 5, 7],
            "evidence": "synthetic",
        }]
        result = calculate_equipment_wind(data)["cases"][0]
        self.assertAlmostEqual(result["components"][0]["velocity_pressure_psf"], 25.6)
        self.assertEqual(result["resultant_moment_lb_ft"], [-1024, 0, 512])

    def test_case_summary_preserves_sign_ties_and_coincident_magnitudes(self):
        data = example()
        original = data["cases"][0]
        reverse = copy.deepcopy(original)
        reverse["id"] = "reverse"
        reverse["components"][0]["direction"] = [-1, 0, 0]
        reverse["components"][1]["force_coefficient"] = 0
        diagonal = copy.deepcopy(original)
        diagonal["id"] = "diagonal"
        diagonal["components"] = [diagonal["components"][0]]
        diagonal["components"][0]["direction"] = [0.6, 0.8, 0]
        diagonal["components"][0]["area_sqft"] = 20
        duplicate = copy.deepcopy(reverse)
        duplicate["id"] = "reverse-tie"
        data["cases"] = [original, reverse, diagonal, duplicate]
        result = calculate_equipment_wind(data)
        summary = result["case_summary"]
        force = summary["component_extremes"]["resultant_force_lb"]
        self.assertEqual(force["x"]["minimum"], {"value": -256, "case_ids": ["reverse", "reverse-tie"]})
        self.assertEqual(force["x"]["maximum"], {"value": 307.2, "case_ids": ["diagonal"]})
        self.assertEqual(force["z"]["maximum"], {"value": 256, "case_ids": ["wind-x"]})
        self.assertEqual(force["z"]["minimum"]["case_ids"], ["reverse", "diagonal", "reverse-tie"])
        self.assertAlmostEqual(summary["maximum_horizontal_force_lb"]["value"], 512)
        self.assertEqual(summary["maximum_horizontal_force_lb"]["case_ids"], ["diagonal"])
        self.assertAlmostEqual(summary["maximum_horizontal_moment_lb_ft"]["value"], 5120)
        self.assertEqual(summary["maximum_horizontal_moment_lb_ft"]["case_ids"], ["diagonal"])
        self.assertIn("different cases", result["limitations"])

    def test_zero_resultant_envelope(self):
        data = example()
        for component in data["cases"][0]["components"]:
            component["force_coefficient"] = 0
        result = calculate_equipment_wind(data)["case_summary"]
        self.assertEqual(result["maximum_horizontal_force_lb"], {"value": 0, "case_ids": ["wind-x"]})
        self.assertEqual(result["component_extremes"]["resultant_moment_lb_ft"]["z"]["minimum"],
                         {"value": 0, "case_ids": ["wind-x"]})

    def test_validation_rejects_bad_directions_and_missing_parameters(self):
        for invalid in ("direction", "area", "duplicate", "nonfinite"):
            data = copy.deepcopy(example())
            component = data["cases"][0]["components"][0]
            if invalid == "direction":
                component["direction"] = [1, 1, 0]
            elif invalid == "area":
                component["area_sqft"] = 0
            elif invalid == "duplicate":
                data["cases"][0]["components"][1]["id"] = "lateral"
            else:
                component["height_ft"] = float("nan")
            with self.subTest(invalid=invalid), self.assertRaises(InputError):
                calculate_equipment_wind(data)

    def test_missing_component_force_inputs_preserve_other_components(self):
        data = example()
        del data["cases"][0]["components"][0]["area_sqft"]
        report = calculate_equipment_wind(data)
        self.assertEqual(report["missing_inputs"], ["cases[wind-x].components[lateral].area_sqft"])
        case = report["cases"][0]
        self.assertAlmostEqual(case["components"][0]["velocity_pressure_psf"], 25.6)
        self.assertEqual(case["components"][0]["force_status"], "not_evaluated")
        self.assertEqual(case["components"][1]["force_lb"], [0, 0, 256])
        self.assertEqual(case["known_resultant_force_lb"], [0, 0, 256])
        self.assertIsNone(case["resultant_force_lb"])
        self.assertIsNone(case["resultant_moment_lb_ft"])
        self.assertEqual(report["case_summary"]["force_status"], "not_evaluated")
        self.assertIsNone(report["case_summary"]["component_extremes"]["resultant_force_lb"])
        data["cases"][0]["components"][0]["area_sqft"] = 10
        report = calculate_equipment_wind(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["cases"][0]["resultant_force_lb"], [256, 0, 256])
        self.assertEqual(report["case_summary"]["force_status"], "evaluated")
        data["cases"][0]["components"][0]["area_sqft"] = -1
        with self.assertRaises(InputError):
            calculate_equipment_wind(data)

    def test_missing_application_point_does_not_block_force_resultant(self):
        data = example()
        data["cases"][0]["components"][0]["application_point_ft"] = None
        report = calculate_equipment_wind(data)
        case = report["cases"][0]
        self.assertEqual(case["resultant_force_lb"], [256, 0, 256])
        self.assertEqual(case["force_status"], "evaluated")
        self.assertEqual(case["moment_status"], "not_evaluated")
        self.assertIsNone(case["resultant_moment_lb_ft"])
        self.assertEqual(report["case_summary"]["force_status"], "evaluated")
        self.assertIsNone(report["case_summary"]["maximum_horizontal_moment_lb_ft"])

    def test_missing_reference_keeps_force_resultants_but_not_moments(self):
        data = example()
        del data["reference_point_ft"]
        report = calculate_equipment_wind(data)
        self.assertIn("reference_point_ft", report["missing_inputs"])
        self.assertEqual(report["cases"][0]["resultant_force_lb"], [256, 0, 256])
        self.assertIsNone(report["cases"][0]["resultant_moment_lb_ft"])
        self.assertEqual(report["case_summary"]["force_status"], "evaluated")
        self.assertEqual(report["case_summary"]["moment_status"], "not_evaluated")
        data["reference_point_ft"] = [0, 0]
        with self.assertRaises(InputError):
            calculate_equipment_wind(data)

    def test_missing_direction_keeps_component_force_magnitude(self):
        data = example()
        data["cases"][0]["components"][0]["direction"] = None
        report = calculate_equipment_wind(data)
        component = report["cases"][0]["components"][0]
        self.assertEqual(component["force_magnitude_lb"], 256)
        self.assertIsNone(component["force_lb"])
        self.assertEqual(report["cases"][0]["known_resultant_force_lb"], [0, 0, 256])
        self.assertIsNone(report["cases"][0]["resultant_force_lb"])

    def test_missing_velocity_parameter_retains_input_inventory_and_validates_other_fields(self):
        data = example()
        del data["velocity"]["kd"]
        report = calculate_equipment_wind(data)
        self.assertIn("velocity.kd", report["missing_inputs"])
        self.assertIsNone(report["velocity"]["kd"])
        self.assertEqual(report["cases"][0]["components"][0]["area_sqft"], 10)
        self.assertIsNone(report["cases"][0]["components"][0]["velocity_pressure_psf"])
        self.assertIsNone(report["cases"][0]["resultant_force_lb"])
        data["cases"][0]["components"][0]["direction"] = [1, 1, 0]
        with self.assertRaises(InputError):
            calculate_equipment_wind(data)
        data["cases"][0]["components"][0]["direction"] = [1, 0, 0]
        data["velocity"]["kd"] = -1
        with self.assertRaises(InputError):
            calculate_equipment_wind(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.data = example()

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "calculate_equipment_wind", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["cases"][0]["resultant_force_lb"], [256, 0, 256])
        session.data["cases"][0]["components"][0]["area_sqft"] = None
        message = asyncio.run(Agent(session).run_tool(
            "calculate_equipment_wind", {"input_path": "in.yaml", "output_path": "partial.json"}
        ))
        self.assertIn("Checker status: partial", message)
        self.assertIsNone(json.loads(session.writes["partial.json"])["cases"][0]["resultant_force_lb"])
        session.data = example()
        session.data["reference_point_ft"] = None
        message = asyncio.run(Agent(session).run_tool(
            "calculate_equipment_wind", {"input_path": "in.yaml", "output_path": "missing-reference.json"}
        ))
        self.assertIn("Checker status: partial", message)
        case = json.loads(session.writes["missing-reference.json"])["cases"][0]
        self.assertEqual(case["resultant_force_lb"], [256, 0, 256])
        self.assertIsNone(case["resultant_moment_lb_ft"])


if __name__ == "__main__":
    unittest.main()
