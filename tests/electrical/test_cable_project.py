"""Tests for explicitly supplied project-wide rules and voltage-drop paths."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.cable_project import check_cable_project
from harness import Agent


def example():
    return {
        "evidence": "design standard and circuit schedule",
        "inventory_complete": True, "count_above_cmil": 83692,
        "maximum_distinct_sizes": 1, "maximum_sets": 6,
        "circuits": [
            {"id": "F1", "phase_size": "1/0", "phase_area_cmil": 105534,
             "sets": 1, "evidence": "schedule"},
            {"id": "F2", "phase_size": "1/0", "phase_area_cmil": 105534,
             "sets": 1, "evidence": "schedule"},
        ],
        "paths": [{
            "id": "load", "evidence": "source-to-load path", "initial_voltage_v": 480,
            "initial_upstream_pct": 0.4,
            "segments": [
                {"circuit": "F1", "voltage_v": 480, "drop_pct": 1,
                 "circuit_limit_pct": 3, "cumulative_limit_pct": 2,
                 "reset_before": False, "evidence": "feeder calc"},
                {"circuit": "F2", "voltage_v": 208, "drop_pct": 2,
                 "circuit_limit_pct": 3, "cumulative_limit_pct": 3,
                 "reset_before": True, "evidence": "transformer reset and branch calc"},
            ],
        }],
    }


class ProjectCableTests(unittest.TestCase):
    def test_accumulation_reset_and_voltage_base(self):
        data = example()
        result = check_cable_project(data)
        self.assertAlmostEqual(result["paths"][0]["segments"][0]["cumulative_drop_pct"], 1.4)
        self.assertEqual(result["paths"][0]["segments"][1]["cumulative_drop_pct"], 2)
        data["paths"][0]["segments"][1]["reset_before"] = False
        with self.assertRaisesRegex(InputError, "voltage base"):
            check_cable_project(data)

    def test_standardization_and_incomplete_inventory(self):
        data = example()
        self.assertEqual(check_cable_project(data)["size_standardization_comparison"], "pass")
        data["inventory_complete"] = False
        self.assertEqual(check_cable_project(data)["size_standardization_comparison"], "inconclusive")
        data["circuits"][1]["phase_size"] = "2/0"
        data["circuits"][1]["phase_area_cmil"] = 133076
        self.assertEqual(check_cable_project(data)["size_standardization_comparison"], "fail")

    def test_duplicate_size_names_cannot_hide_violations(self):
        data = example()
        data["circuits"][1]["phase_size"] = "alternate name"
        with self.assertRaisesRegex(InputError, "canonical label"):
            check_cable_project(data)

    def test_missing_inventory_criteria_or_paths_preserve_independent_results(self):
        data = example()
        del data["maximum_sets"]
        data["maximum_distinct_sizes"] = None
        data["inventory_complete"] = None
        data["circuits"][0]["sets"] = None
        result = check_cable_project(data)
        self.assertEqual(result["size_count"], 1)
        self.assertEqual(result["size_standardization_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(result["circuits"][0]["sets_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(result["paths"][0]["segments"][0]["cumulative_drop_pct"], 1.4)
        self.assertIn("circuits[0].sets", result["missing_inputs"])
        data["maximum_distinct_sizes"] = 1
        data["circuits"][1].update(phase_size="2/0", phase_area_cmil=133076)
        self.assertEqual(check_cable_project(data)["size_standardization_comparison"], "fail")
        del data["count_above_cmil"]
        del data["paths"]
        result = check_cable_project(data)
        self.assertIsNone(result["size_count"])
        self.assertIsNone(result["paths"])
        self.assertIn("paths", result["missing_inputs"])
        data["paths"] = []
        with self.assertRaisesRegex(InputError, "paths must contain"):
            check_cable_project(data)

    def test_missing_drop_propagates_until_reset_but_known_failure_remains(self):
        data = example()
        first, second = data["paths"][0]["segments"]
        first["drop_pct"] = None
        first["cumulative_limit_pct"] = 0.3
        del second["circuit_limit_pct"]
        report = check_cable_project(data)
        first_result, second_result = report["paths"][0]["segments"]
        self.assertIsNone(first_result["cumulative_drop_pct"])
        self.assertEqual(first_result["cumulative_drop_lower_bound_pct"], 0.4)
        self.assertEqual(first_result["cumulative_comparison"], "fail")
        self.assertEqual(first_result["circuit_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(second_result["cumulative_drop_pct"], 2)
        self.assertEqual(second_result["cumulative_comparison"], "pass")
        self.assertEqual(second_result["circuit_comparison"], "not_evaluated_missing_inputs")
        first["cumulative_limit_pct"] = 2
        self.assertEqual(check_cable_project(data)["paths"][0]["segments"][0]["cumulative_comparison"],
                         "inconclusive_missing_inputs")
        data["paths"][0]["initial_upstream_pct"] = None
        first["drop_pct"] = 1
        result = check_cable_project(data)["paths"][0]["segments"]
        self.assertEqual(result[0]["cumulative_drop_lower_bound_pct"], 1)
        self.assertIsNone(result[0]["cumulative_drop_pct"])
        self.assertEqual(result[1]["cumulative_drop_pct"], 2)
        first["drop_pct"] = -1
        with self.assertRaises(InputError):
            check_cable_project(data)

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
            "check_cable_project", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["size_count"], 1)


if __name__ == "__main__":
    unittest.main()
