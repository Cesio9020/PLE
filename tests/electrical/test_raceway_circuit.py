"""Tests for limited raceway ampacity and voltage-drop comparisons."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.raceway_circuit import check_raceway_circuit
from harness import Agent


def example():
    return {
        "circuit": "F1",
        "candidate_evidence": "cable data and equipment schedule",
        "criteria_evidence": "project design basis",
        "load_evidence": "load schedule",
        "design_current_a": 200,
        "vd_load_a": 160,
        "sets": 2,
        "phases": 3,
        "system_voltage_v": 480,
        "one_way_length_ft": 200,
        "power_factor": 0.8,
        "r_ohm_per_kft": 0.1,
        "x_ohm_per_kft": 0.08,
        "reference_ampacity_a_per_set": 200,
        "reference_ambient_c": 30,
        "insulation_rating_c": 90,
        "ambient_c": 45,
        "current_carrying_conductors_per_raceway": 6,
        "termination_limit_a_per_set": 110,
        "upstream_drop_pct": 1.4,
        "upstream_evidence": "upstream circuit calculation on the same voltage base",
        "circuit_vd_limit_pct": 1,
        "cumulative_vd_limit_pct": 2,
    }


class RacewayCircuitTests(unittest.TestCase):
    def test_missing_evidence_keeps_arithmetic_and_independent_upstream_failure(self):
        data = example()
        del data["candidate_evidence"]
        data["load_evidence"] = None
        data["upstream_drop_pct"] = 2.5
        report = check_raceway_circuit(data)
        self.assertIn("candidate_evidence", report["missing_inputs"])
        self.assertIn("load_evidence", report["missing_inputs"])
        self.assertEqual(report["corrected_ampacity_a_total"], 220)
        self.assertGreater(report["drop_v"], 0)
        self.assertEqual(report["ampacity_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["circuit_drop_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["cumulative_drop_comparison"], "fail")
        data["upstream_drop_pct"] = 1.4
        self.assertEqual(check_raceway_circuit(data)["cumulative_drop_comparison"], "not_evaluated_missing_inputs")
        data["candidate_evidence"] = "candidate"
        data["load_evidence"] = "load"
        self.assertEqual(check_raceway_circuit(data)["ampacity_comparison"], "pass")
        data["criteria_evidence"] = None
        self.assertEqual(check_raceway_circuit(data)["circuit_drop_comparison"], "not_evaluated_missing_inputs")
        data["criteria_evidence"] = ""
        with self.assertRaises(InputError):
            check_raceway_circuit(data)

    def test_derating_parallel_and_upstream_budget(self):
        result = check_raceway_circuit(example())
        self.assertAlmostEqual(result["ambient_factor"], math.sqrt(0.75))
        self.assertAlmostEqual(result["grouping_factor"], math.sqrt(0.5))
        self.assertEqual(result["corrected_ampacity_a_per_set"], 110)
        self.assertEqual(result["corrected_ampacity_a_total"], 220)
        self.assertEqual(result["ampacity_comparison"], "pass")
        self.assertAlmostEqual(result["drop_v"], math.sqrt(3) * 160 * 0.2 * 0.128 / 2)
        self.assertEqual(result["circuit_drop_comparison"], "pass")
        self.assertEqual(result["cumulative_drop_comparison"], "fail")

    def test_single_phase_current_and_ampacity_failure(self):
        data = example()
        data.update({
            "sets": 1, "phases": 1, "design_current_a": 111,
            "current_carrying_conductors_per_raceway": 2,
        })
        result = check_raceway_circuit(data)
        self.assertEqual(result["ampacity_comparison"], "fail")
        self.assertEqual(result["grouping_factor"], 1)
        self.assertAlmostEqual(result["drop_v"], 2 * 160 * 0.2 * 0.128)

    def test_equal_limit_passes_and_no_implicit_rounding(self):
        data = example()
        result = check_raceway_circuit(data)
        data["design_current_a"] = result["corrected_ampacity_a_total"]
        data["circuit_vd_limit_pct"] = result["drop_pct"]
        data["cumulative_vd_limit_pct"] = result["cumulative_drop_pct"]
        result = check_raceway_circuit(data)
        self.assertEqual(result["ampacity_comparison"], "pass")
        self.assertEqual(result["circuit_drop_comparison"], "pass")
        self.assertEqual(result["cumulative_drop_comparison"], "pass")
        data["cumulative_vd_limit_pct"] -= 0.001
        self.assertEqual(check_raceway_circuit(data)["cumulative_drop_comparison"], "fail")

    def test_invalid_inputs_are_reported(self):
        for field, value, message in [
            ("ambient_c", 90, "below the insulation"),
            ("sets", 0, "sets must"),
            ("phases", 2, "phases must"),
            ("power_factor", 1.01, "power_factor"),
            ("x_ohm_per_kft", float("nan"), "finite"),
        ]:
            data = example()
            data[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(InputError, message):
                check_raceway_circuit(data)

    def test_missing_ampacity_inputs_preserve_drop_and_known_failure(self):
        data = example()
        del data["ambient_c"]
        report = check_raceway_circuit(data)
        self.assertIn("ambient_c", report["missing_inputs"])
        self.assertIsNone(report["corrected_ampacity_a_total"])
        self.assertEqual(report["ampacity_comparison"], "not_evaluated_missing_inputs")
        self.assertIsNotNone(report["drop_v"])
        self.assertEqual(report["cumulative_drop_comparison"], "fail")
        data["design_current_a"] = 221
        self.assertEqual(check_raceway_circuit(data)["ampacity_comparison"], "fail")
        data["ambient_c"] = 90
        with self.assertRaisesRegex(InputError, "below the insulation"):
            check_raceway_circuit(data)

    def test_missing_drop_or_upstream_evidence_does_not_hide_ampacity(self):
        data = example()
        data["x_ohm_per_kft"] = None
        report = check_raceway_circuit(data)
        self.assertEqual(report["ampacity_comparison"], "pass")
        self.assertIsNone(report["drop_v"])
        self.assertEqual(report["circuit_drop_comparison"], "not_evaluated_missing_inputs")
        data["x_ohm_per_kft"] = 0
        data["upstream_evidence"] = None
        self.assertEqual(check_raceway_circuit(data)["cumulative_drop_comparison"],
                         "not_evaluated_missing_inputs")
        data["cumulative_vd_limit_pct"] = 0.1
        self.assertEqual(check_raceway_circuit(data)["cumulative_drop_comparison"], "fail")
        data.update(vd_load_a=0, upstream_drop_pct=0, upstream_evidence="verified zero")
        result = check_raceway_circuit(data)
        self.assertEqual(result["drop_pct"], 0)
        self.assertEqual(result["cumulative_drop_comparison"], "pass")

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
            "check_raceway_circuit", {"input_path": "circuit.yaml", "output_path": "result.json"},
        ))
        self.assertIn("cumulative voltage drop: fail", message)
        self.assertEqual(json.loads(session.writes["result.json"])["ampacity_comparison"], "pass")
        session.data["candidate_evidence"] = None
        asyncio.run(Agent(session).run_tool(
            "check_raceway_circuit", {"input_path": "circuit.yaml", "output_path": "partial.json"},
        ))
        report = json.loads(session.writes["partial.json"])
        self.assertIn("candidate_evidence", report["missing_inputs"])
        self.assertEqual(report["ampacity_comparison"], "not_evaluated_missing_inputs")
        self.assertIsNotNone(report["drop_v"])


if __name__ == "__main__":
    unittest.main()
