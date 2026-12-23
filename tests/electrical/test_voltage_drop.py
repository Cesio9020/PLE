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
    def test_missing_evidence_preserves_numerical_drops_but_withholds_comparisons(self):
        data = example()
        del data["segments"][0]["evidence"]
        data["cases"][1]["evidence"] = None
        report = check_voltage_drop_circuit(data)
        self.assertEqual(report["missing_inputs"], ["cases[locked].evidence", "segments[steel].evidence"])
        self.assertGreater(report["cases"][0]["segments"][0]["drop_v"], 0)
        self.assertGreater(report["cases"][0]["drop_pct"], 0)
        self.assertEqual([case["circuit_comparison"] for case in report["cases"]],
                         ["not_evaluated", "not_evaluated"])
        data["segments"][0]["evidence"] = "segment"
        report = check_voltage_drop_circuit(data)
        self.assertEqual([case["circuit_comparison"] for case in report["cases"]],
                         ["pass", "not_evaluated"])
        data["cases"][1]["evidence"] = "case"
        self.assertEqual(check_voltage_drop_circuit(data)["cases"][1]["circuit_comparison"], "pass")
        data["evidence"] = None
        self.assertEqual(check_voltage_drop_circuit(data)["cases"][0]["circuit_comparison"], "not_evaluated")
        data["evidence"] = ""
        with self.assertRaises(InputError):
            check_voltage_drop_circuit(data)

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

    def test_missing_segment_values_keep_independent_parts_and_cases(self):
        data = example()
        del data["segments"][0]["r_ohm_per_kft"]
        data["cases"][1]["circuit_limit_pct"] = None
        report = check_voltage_drop_circuit(data)
        self.assertEqual(report["missing_inputs"],
                         ["cases[locked].circuit_limit_pct", "segments[steel].r_ohm_per_kft"])
        running = report["cases"][0]
        self.assertIsNone(running["segments"][0]["drop_v"])
        self.assertGreater(running["segments"][1]["drop_v"], 0)
        self.assertEqual(running["known_segment_drop_v"], running["segments"][1]["drop_v"])
        self.assertIsNone(running["drop_v"])
        self.assertIsNone(running["drop_pct"])
        self.assertEqual(running["circuit_comparison"], "not_evaluated")
        data["segments"][0]["r_ohm_per_kft"] = 0.1
        report = check_voltage_drop_circuit(data)
        self.assertEqual(report["cases"][0]["circuit_comparison"], "pass")
        self.assertGreater(report["cases"][1]["drop_pct"], 0)
        self.assertEqual(report["cases"][1]["circuit_comparison"], "not_evaluated")
        data["cases"][1]["circuit_limit_pct"] = 15
        self.assertEqual(check_voltage_drop_circuit(data)["missing_inputs"], [])
        data["segments"][0]["r_ohm_per_kft"] = -1
        with self.assertRaises(InputError):
            check_voltage_drop_circuit(data)

    def test_missing_case_or_voltage_does_not_block_independent_arithmetic(self):
        data = example()
        data["cases"][0]["power_factor"] = None
        report = check_voltage_drop_circuit(data)
        self.assertIsNone(report["cases"][0]["known_segment_drop_v"])
        self.assertEqual(report["cases"][0]["circuit_comparison"], "not_evaluated")
        self.assertEqual(report["cases"][1]["circuit_comparison"], "pass")
        data["cases"][0]["power_factor"] = 0.8
        del data["system_voltage_v"]
        report = check_voltage_drop_circuit(data)
        self.assertGreater(report["cases"][0]["drop_v"], 0)
        self.assertIsNone(report["cases"][0]["drop_pct"])
        self.assertEqual(report["cases"][0]["circuit_comparison"], "not_evaluated")

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.data = example()

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_voltage_drop_circuit", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(len(json.loads(session.writes["out.json"])["cases"]), 2)
        session.data["segments"][0]["x_ohm_per_kft"] = None
        message = asyncio.run(Agent(session).run_tool(
            "check_voltage_drop_circuit", {"input_path": "in.yaml", "output_path": "partial.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["partial.json"])["missing_inputs"],
                         ["segments[steel].x_ohm_per_kft"])


if __name__ == "__main__":
    unittest.main()
