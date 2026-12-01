"""Tests for explicitly reviewed device observations."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.device_takeoff.device_counts import aggregate_device_observations
from harness import Agent


def example():
    return {
        "evidence": "synthetic drawing review",
        "legend": [
            {"type_mark": "R1", "description": "duplex", "evidence": "synthetic legend"},
            {"type_mark": "R2", "description": "quad", "evidence": "synthetic legend"},
        ],
        "observations": [
            {"id": "a", "sheet": "E-1", "grid_bay": "A1", "type_mark": "R1",
             "condition": "DRY-STUD", "count": 2, "disposition": "counted", "evidence": "plan"},
            {"id": "b", "sheet": "E-1", "grid_bay": "A1", "type_mark": "R1",
             "condition": "DRY-STUD", "count": 3, "disposition": "counted", "evidence": "keyed note"},
            {"id": "c", "sheet": "E-2", "grid_bay": "A1", "type_mark": "R1",
             "condition": None, "count": 2, "disposition": "reference", "evidence": "match line"},
            {"id": "d", "sheet": "E-1", "grid_bay": "A1", "type_mark": "R1",
             "condition": None, "count": 1, "disposition": "deleted", "evidence": "addendum"},
            {"id": "e", "sheet": "E-1", "grid_bay": "B1", "type_mark": None,
             "condition": None, "count": 1, "disposition": "unresolved", "evidence": "plan",
             "symbol_description": "unrecognized triangle"},
        ],
    }


class DeviceObservationTests(unittest.TestCase):
    def test_aggregate_zero_marks_exclusions_and_unknown_symbols(self):
        result = aggregate_device_observations(example())
        self.assertEqual([row["quantity"] for row in result["takeoff_rows"]], [5, 0])
        self.assertEqual(result["location_rows"], [{
            "sheet": "E-1", "type_mark": "R1", "grid_bay": "A1",
            "condition": "DRY-STUD", "count": 5,
        }])
        self.assertEqual(len(result["excluded_observations"]), 2)
        self.assertEqual(result["unresolved_symbols"][0]["grid_bay"], "B1")
        self.assertEqual(result["condition_totals"][0]["count"], 5)

    def test_unknown_type_and_duplicate_observation_are_rejected(self):
        data = example()
        data["observations"][0]["type_mark"] = "UNKNOWN"
        with self.assertRaisesRegex(InputError, "not in the supplied legend"):
            aggregate_device_observations(data)
        data = example()
        data["observations"][1]["id"] = "a"
        with self.assertRaisesRegex(InputError, "duplicates another observation"):
            aggregate_device_observations(data)

    def test_unresolved_symbol_cannot_be_credited_to_a_mark(self):
        data = example()
        data["observations"][-1]["type_mark"] = "R1"
        with self.assertRaisesRegex(InputError, "must not have a type mark"):
            aggregate_device_observations(data)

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
            "aggregate_device_observations", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["takeoff_rows"][0]["quantity"], 5)


if __name__ == "__main__":
    unittest.main()
