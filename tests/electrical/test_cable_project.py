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
