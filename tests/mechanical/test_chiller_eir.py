import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.hvac.chiller_eir import calculate_chiller_eir
from harness import Agent


IDF = b"""
Chiller:Electric:EIR,
  Example, 1000, 4, 5, 25, 0.1, 0.1,
  cap, temp, part, 0.2, 1.2, 1, 0.4,
  e-in, e-out, c-in, c-out, WaterCooled, , 0.8, 2, ConstantFlow, 0;
Curve:Biquadratic, cap, 1, 0.01, 0, 0.001, 0, 0, 0, 10, 10, 30;
Curve:Biquadratic, temp, 0.5, 0, 0, 0.01, 0, 0, 0, 10, 10, 30;
Curve:Quadratic, part, 0.2, 0.8, 0, 0, 1.2;
"""


def point(load, data=IDF, **kwargs):
    return calculate_chiller_eir(data, "example", 5, 50, load, **kwargs)


class ChillerEIRTests(unittest.TestCase):
    def test_cycling_false_load_and_clamped_temperatures(self):
        result = point(108, small_load_w=0.1)
        self.assertAlmostEqual(result["available_capacity_w"], 1080)
        self.assertAlmostEqual(result["maximum_load_w"], 1296)
        self.assertAlmostEqual(result["load_part_load_ratio"], 0.1)
        self.assertAlmostEqual(result["operating_part_load_ratio"], 0.4)
        self.assertAlmostEqual(result["cycling_ratio"], 0.5)
        self.assertAlmostEqual(result["false_load_w"], 108)
        self.assertAlmostEqual(result["compressor_power_w"], 56.16)
        self.assertAlmostEqual(result["condenser_heat_rejection_w"], 260.928)
        self.assertEqual(result["curves"]["capacity"]["used_inputs"], (5, 30))
        self.assertTrue(any("input was clamped" in warning for warning in result["warnings"]))

    def test_normal_load_and_zero_load(self):
        result = point(540)
        self.assertAlmostEqual(result["compressor_power_w"], 129.6)
        self.assertAlmostEqual(result["condenser_heat_rejection_w"], 643.68)
        self.assertEqual(result["false_load_w"], 0)
        self.assertEqual(result["missing_inputs"], [])
        off = point(0)
        self.assertEqual(off["compressor_power_w"], 0)
        self.assertEqual(off["cycling_ratio"], 0)
        self.assertEqual(off["condenser_heat_rejection_w"], 0)
        self.assertAlmostEqual(off["available_capacity_w"], 1080)

    def test_small_load_threshold_is_source_input(self):
        result = point(108)
        self.assertIn("small_load_w", result["missing_inputs"])
        self.assertAlmostEqual(result["available_capacity_w"], 1080)
        self.assertAlmostEqual(result["compressor_power_w"], 56.16)
        self.assertAlmostEqual(result["potential_false_load_w"], 108)
        self.assertIsNone(result["false_load_w"])
        self.assertIsNone(result["condenser_heat_rejection_w"])
        self.assertEqual(point(108, small_load_w=109)["false_load_w"], 0)
        self.assertEqual(point(108, small_load_w=108)["false_load_w"], 108)
        with self.assertRaises(InputError):
            point(108, small_load_w=-1)

    def test_curve_output_limits_and_negative_modifier(self):
        data = IDF.replace(b"0, 10, 10, 30;", b"0, 10, 10, 30, , 0.75;", 1)
        result = point(540, data)
        self.assertEqual(result["available_capacity_w"], 750)
        self.assertTrue(result["curves"]["capacity"]["output_limited"])
        data = IDF.replace(b"0.5, 0, 0, 0.01", b"-1, 0, 0, 0")
        result = point(540, data)
        self.assertEqual(result["compressor_power_w"], 0)
        self.assertTrue(any("Negative temperature EIR" in warning for warning in result["warnings"]))

    def test_part_load_curve_clamping(self):
        data = IDF.replace(b"0.2, 0.8, 0, 0, 1.2;", b"0.2, 0.8, 0, 0.6, 1.2;")
        result = point(540, data)
        self.assertEqual(result["curves"]["eir_part_load"]["used_inputs"], (0.6,))
        self.assertAlmostEqual(result["compressor_power_w"], 146.88)

    def test_missing_duplicate_and_bad_inputs_fail_explicitly(self):
        for data in (b"", IDF.replace(b"Curve:Quadratic, part", b"Curve:Quadratic, missing"),
                     IDF + b"Curve:Quadratic, part, 1, 1, 1, 0, 1;",
                     IDF + b"Curve:Cubic, part, 1, 1, 1, 1, 0, 1;"):
            with self.subTest(data=data[:20]), self.assertRaises(InputError):
                point(540, data)
        for load in (-1, float("nan"), True, 1297):
            with self.subTest(load=load), self.assertRaises(InputError):
                point(load)
        with self.assertRaises(InputError):
            calculate_chiller_eir(IDF, "example", 1, 25, 10)
        with self.assertRaises(InputError):
            point(540, IDF.replace(b"ConstantFlow, 0;", b"ConstantFlow, 0.1;"))
        with self.assertRaises(InputError):
            point(540, IDF.replace(b"WaterCooled", b"AirCooled"))
        with self.assertRaises(InputError):
            point(540, IDF + b"Bad, incomplete")
        with self.assertRaises(InputError):
            point(540, IDF.replace(b"0, 10, 10, 30;", b"10, 0, 10, 30;", 1))
        with self.assertRaises(InputError):
            point(540, IDF.replace(b"1, 0.01, 0, 0.001", b"-1, 0, 0, 0"))

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.load = 540

            async def log(self, _text):
                pass

            async def read_file(self, path):
                if path == "in.yaml":
                    return yaml.safe_dump({
                        "idf_path": "chiller.idf", "object_name": "Example",
                        "leaving_chilled_water_c": 5, "entering_condenser_water_c": 50,
                        "load_w": self.load,
                    }).encode()
                return IDF

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "calculate_chiller_eir", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", message)
        self.assertAlmostEqual(json.loads(session.writes["out.json"])["compressor_power_w"], 129.6)
        session.load = 108
        asyncio.run(Agent(session).run_tool(
            "calculate_chiller_eir", {"input_path": "in.yaml", "output_path": "partial.json"}
        ))
        partial = json.loads(session.writes["partial.json"])
        self.assertAlmostEqual(partial["compressor_power_w"], 56.16)
        self.assertIsNone(partial["condenser_heat_rejection_w"])
        self.assertEqual(partial["missing_inputs"], ["small_load_w"])


if __name__ == "__main__":
    unittest.main()
