"""Tests for segmented voltage-drop calculations and load cases."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.voltage_drop import check_voltage_drop_circuit
from harness import Agent


def example():
    return {
        "circuit": "F1", "evidence": "synthetic circuit", "sets": 2, "phases": 3,
        "system_voltage_v": 480,
        "segments": [
            {"id": "steel", "one_way_length_ft": 100, "r_ohm_per_kft": 0.1,
             "x_ohm_per_kft": 0.08, "evidence": "synthetic"},
            {"id": "pvc", "one_way_length_ft": 50, "r_ohm_per_kft": 0.1,
             "x_ohm_per_kft": 0.04, "evidence": "synthetic"},
        ],
        "cases": [
            {"id": "running", "vd_load_a": 160, "power_factor": 0.8,
             "circuit_limit_pct": 3, "evidence": "synthetic"},
            {"id": "locked", "vd_load_a": 600, "power_factor": 0.5,
             "circuit_limit_pct": 15, "evidence": "synthetic"},
        ],
    }


class VoltageDropTests(unittest.TestCase):
    def test_segmented_three_phase_and_locked_rotor_cases(self):
        result = check_voltage_drop_circuit(example())
        running, locked = result["cases"]
        expected = math.sqrt(3) * 160 / 2 * (
            0.1 * (0.1 * 0.8 + 0.08 * 0.6)
            + 0.05 * (0.1 * 0.8 + 0.04 * 0.6)
        )
        self.assertAlmostEqual(running["drop_v"], expected)
        self.assertAlmostEqual(running["drop_pct"], 100 * expected / 480)
        expected_locked = math.sqrt(3) * 600 / 2 * (
            0.1 * (0.1 * 0.5 + 0.08 * math.sqrt(0.75))
            + 0.05 * (0.1 * 0.5 + 0.04 * math.sqrt(0.75))
        )
        self.assertAlmostEqual(locked["drop_v"], expected_locked)
        self.assertGreater(locked["drop_pct"], running["drop_pct"])

    def test_single_phase_zero_load_and_invalid_power_factor(self):
        data = example()
        data["phases"] = 1
        data["cases"][0]["vd_load_a"] = 0
        self.assertEqual(check_voltage_drop_circuit(data)["cases"][0]["drop_pct"], 0)
        data["cases"][0]["vd_load_a"] = 100
        single = check_voltage_drop_circuit(data)["cases"][0]["drop_v"]
        data["phases"] = 3
        three = check_voltage_drop_circuit(data)["cases"][0]["drop_v"]
        self.assertAlmostEqual(single / three, 2 / math.sqrt(3))
        data["cases"][0]["power_factor"] = 1.01
        with self.assertRaisesRegex(InputError, "power_factor"):
            check_voltage_drop_circuit(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_voltage_drop_circuit", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(len(json.loads(session.writes["out.json"])["cases"]), 2)


if __name__ == "__main__":
    unittest.main()
