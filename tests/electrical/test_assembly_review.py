"""Tests for explicitly sourced device-assembly capability comparisons."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.device_takeoff.assembly_review import review_device_assembly
from harness import Agent


def example():
    return {
        "type_mark": "R5", "condition": "DAMP", "evidence": "synthetic assembly",
        "items": [
            {"line_item": "receptacle", "per_device": 1, "capabilities": ["WET", "GFCI"],
             "evidence": "synthetic product listing"},
            {"line_item": "ordinary cover", "per_device": 1, "capabilities": ["WHILE-IN-USE"],
             "evidence": "synthetic product listing"},
        ],
        "requirements": [
            {"id": "wet-gfci", "all_of": ["WET", "GFCI"], "minimum_per_device": 1,
             "evidence": "synthetic requirement"},
            {"id": "hood", "all_of": ["WHILE-IN-USE", "EXTRA-DUTY"], "minimum_per_device": 1,
             "evidence": "synthetic requirement"},
        ],
        "forbidden": [{"token": "PLASTER-RING", "evidence": "synthetic restriction"}],
    }


class AssemblyReviewTests(unittest.TestCase):
    def test_missing_hood_is_not_demonstrated(self):
        result = review_device_assembly(example())
        self.assertEqual([r["comparison"] for r in result["requirements"]], ["matched", "not_demonstrated"])
        self.assertEqual(result["requirements"][0]["matching_items"], ["receptacle"])
        self.assertEqual(result["forbidden"][0]["comparison"], "not_present_in_supplied_items")

    def test_properties_on_separate_items_cannot_be_combined(self):
        data = example()
        data["items"][0]["capabilities"] = ["WET"]
        data["items"][1]["capabilities"] = ["GFCI", "PLASTER-RING"]
        result = review_device_assembly(data)
        self.assertEqual(result["requirements"][0]["comparison"], "not_demonstrated")
        self.assertEqual(result["forbidden"][0]["matching_items"], ["ordinary cover"])

    def test_minimum_and_duplicate_items(self):
        data = example()
        data["requirements"][0]["minimum_per_device"] = 2
        self.assertEqual(review_device_assembly(data)["requirements"][0]["comparison"], "not_demonstrated")
        data["items"].append(dict(data["items"][0]))
        with self.assertRaisesRegex(InputError, "duplicates another item"):
            review_device_assembly(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "review_device_assembly", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["requirements"][1]["comparison"], "not_demonstrated")


if __name__ == "__main__":
    unittest.main()
