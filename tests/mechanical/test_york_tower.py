"""Tests for fixed-load YorkCalc cooling-tower points."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.york_tower import calculate_york_tower_point
from harness import Agent


def idf(coefficients):
    values = [-5, 20, 1, 25, 1, 200, 0.5, 2, 8, *coefficients]
    return ("CoolingTowerPerformance:YorkCalc,\n test tower,\n" + ",\n".join(map(str, values)) + ";\n").encode()


def inputs():
    return {
        "coefficient_path": "curves.idf",
        "object_name": "Test Tower",
        "evidence": "selected equipment and performance object",
        "wet_bulb_f": 35.6,
        "heat_rejection_btuh": 180000,
        "water_flow_gpm": 100,
        "nominal_cell_flow_gpm": 100,
        "cells_in_service": 1,
        "air_flow_ratio": 1,
    }


class YorkTowerTests(unittest.TestCase):
    def test_missing_heat_or_wet_bulb_preserves_independent_flow_results(self):
        data = inputs()
        del data["heat_rejection_btuh"]
        data["wet_bulb_f"] = None
        data["evidence"] = None
        result = calculate_york_tower_point(data, idf([10] + [0] * 26))
        self.assertEqual(set(result["missing_inputs"]), {"heat_rejection_btuh", "wet_bulb_f", "evidence"})
        self.assertEqual(result["water_flow_gpm_per_cell"], 100)
        self.assertEqual(result["water_flow_ratio"], 1)
        self.assertEqual(result["liquid_to_gas_ratio"], 1)
        self.assertIsNone(result["range_f"])
        self.assertIsNone(result["supply_f"])
        self.assertIsNone(result["wet_bulb_clamped"])
        data["air_flow_ratio"] = 0
        with self.assertRaises(InputError):
            calculate_york_tower_point(data, idf([10] + [0] * 26))

    def test_missing_airflow_preserves_range_and_independent_envelope_failures(self):
        data = inputs()
        data["air_flow_ratio"] = None
        result = calculate_york_tower_point(data, idf([10] + [0] * 26))
        self.assertEqual(result["missing_inputs"], ["air_flow_ratio"])
        self.assertAlmostEqual(result["range_f"], 3.6)
        self.assertEqual(result["water_flow_ratio"], 1)
        self.assertIsNone(result["liquid_to_gas_ratio"])
        self.assertIsNone(result["supply_f"])
        data["heat_rejection_btuh"] = 100
        with self.assertRaisesRegex(InputError, "temperature range"):
            calculate_york_tower_point(data, idf([10] + [0] * 26))
        data["heat_rejection_btuh"] = 180000
        data["water_flow_gpm"] = 300
        with self.assertRaisesRegex(InputError, "water flow ratio"):
            calculate_york_tower_point(data, idf([10] + [0] * 26))

    def test_missing_flow_or_cell_count_retains_independent_wet_bulb(self):
        data = inputs()
        data["water_flow_gpm"] = None
        data["cells_in_service"] = None
        result = calculate_york_tower_point(data, idf([10] + [0] * 26))
        self.assertAlmostEqual(result["model_wet_bulb_f"], 35.6)
        self.assertIsNone(result["water_flow_ratio"])
        self.assertIsNone(result["range_f"])
        self.assertIsNone(result["return_f"])
        data["nominal_cell_flow_gpm"] = -1
        with self.assertRaises(InputError):
            calculate_york_tower_point(data, idf([10] + [0] * 26))

    def test_tensor_polynomial_and_heat_balance(self):
        result = calculate_york_tower_point(inputs(), idf([0.1] * 27))
        # 0.1 * (1 + 2 + 2^2)^2 * (1 + 1 + 1) = 14.7 deg C.
        self.assertAlmostEqual(result["model_approach_f"], 26.46)
        self.assertAlmostEqual(result["range_f"], 3.6)
        self.assertAlmostEqual(result["supply_f"], 62.06)
        self.assertAlmostEqual(result["return_f"], 65.66)
        self.assertFalse(result["wet_bulb_clamped"])

    def test_clamped_wet_bulb_and_actual_approach_are_distinct(self):
        data = inputs()
        data["wet_bulb_f"] = 71.6
        result = calculate_york_tower_point(data, idf([10] + [0] * 26))
        self.assertTrue(result["wet_bulb_clamped"])
        self.assertAlmostEqual(result["model_wet_bulb_f"], 68)
        self.assertAlmostEqual(result["model_approach_f"], 18)
        self.assertAlmostEqual(result["approach_f"], 14.4)
        self.assertAlmostEqual(result["supply_f"], 86)

    def test_coefficient_order_and_airflow_dependence(self):
        coefficients = [0.0] * 27
        coefficients[0] = 10
        coefficients[5] = 0.2
        coefficients[26] = 0.1
        data = inputs()
        full = calculate_york_tower_point(data, idf(coefficients))
        data["air_flow_ratio"] = 0.5
        reduced = calculate_york_tower_point(data, idf(coefficients))
        self.assertAlmostEqual(full["model_approach_f"] / 1.8, 13.2)
        self.assertAlmostEqual(reduced["model_approach_f"] / 1.8, 18)

    def test_invalid_operating_envelope_is_not_clamped(self):
        for field, value, message in (
            ("water_flow_gpm", 300, "water flow ratio"),
            ("heat_rejection_btuh", 100, "temperature range"),
            ("air_flow_ratio", 0.1, "liquid-to-gas"),
            ("wet_bulb_f", 100, "actual approach"),
        ):
            data = inputs()
            data[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(InputError, message):
                calculate_york_tower_point(data, idf([10] + [0] * 26))

    def test_bad_object_and_input_are_rejected(self):
        data = inputs()
        for content in (b"", idf([1] * 26), idf([1] * 27) * 2):
            with self.subTest(content=content[:15]), self.assertRaises(InputError):
                calculate_york_tower_point(data, content)
        for field, value in (("cells_in_service", True), ("air_flow_ratio", 0), ("wet_bulb_f", float("nan"))):
            bad = copy.deepcopy(data)
            bad[field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                calculate_york_tower_point(bad, idf([10] + [0] * 26))

    def test_harness_dispatch_reads_object_and_writes_report(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(inputs()).encode() if path == "in.yaml" else idf([10] + [0] * 26)

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "calculate_york_tower_point", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", message)
        self.assertAlmostEqual(json.loads(session.writes["out.json"])["supply_f"], 53.6)


if __name__ == "__main__":
    unittest.main()
