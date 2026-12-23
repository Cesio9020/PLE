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
    def test_missing_criterion_evidence_preserves_other_reviews(self):
        data = example()
        del data["requirements"][0]["evidence"]
        data["forbidden"][0]["evidence"] = None
        report = review_device_assembly(data)
        self.assertIn("requirements[0].evidence", report["missing_inputs"])
        self.assertIn("forbidden[0].evidence", report["missing_inputs"])
        self.assertEqual(report["requirements"][0]["matching_items"], ["receptacle"])
        self.assertEqual(report["requirements"][0]["comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["requirements"][1]["comparison"], "not_demonstrated")
        self.assertEqual(report["forbidden"][0]["comparison"], "not_evaluated_missing_inputs")
        data["requirements"][0]["evidence"] = "rule"
        data["forbidden"][0]["evidence"] = "restriction"
        self.assertEqual(review_device_assembly(data)["requirements"][0]["comparison"], "matched")
        data["evidence"] = None
        report = review_device_assembly(data)
        self.assertTrue(all(row["comparison"] == "not_evaluated_missing_inputs" for row in report["requirements"]))
        self.assertEqual(report["forbidden"][0]["comparison"], "not_evaluated_missing_inputs")
        data["evidence"] = ""
        with self.assertRaises(InputError):
            review_device_assembly(data)

    def test_unverified_item_tags_cannot_prove_absence_or_presence(self):
        data = example()
        data["items"][1]["capabilities"].append("PLASTER-RING")
        data["items"][1]["evidence"] = None
        report = review_device_assembly(data)
        self.assertEqual(report["requirements"][1]["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(report["forbidden"][0]["comparison"], "inconclusive_missing_inputs")
        data["items"][0]["capabilities"].append("PLASTER-RING")
        self.assertEqual(review_device_assembly(data)["forbidden"][0]["comparison"], "present")
        data["items"][0]["capabilities"].remove("PLASTER-RING")
        data["items"][1]["evidence"] = "listing"
        self.assertEqual(review_device_assembly(data)["forbidden"][0]["comparison"], "present")
        data["items"][1]["per_device"] = None
        self.assertEqual(review_device_assembly(data)["forbidden"][0]["comparison"], "inconclusive_missing_inputs")
        data["items"][1]["capabilities"].remove("PLASTER-RING")
        self.assertEqual(review_device_assembly(data)["forbidden"][0]["comparison"], "not_present_in_supplied_items")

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

    def test_missing_capabilities_and_quantities_remain_inconclusive(self):
        data = example()
        data["items"][0]["capabilities"] = None
        result = review_device_assembly(data)
        self.assertEqual(result["missing_inputs"], ["items[0].capabilities"])
        self.assertEqual(result["requirements"][0]["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(result["forbidden"][0]["comparison"], "inconclusive_missing_inputs")
        data["items"][1]["capabilities"].append("PLASTER-RING")
        self.assertEqual(review_device_assembly(data)["forbidden"][0]["comparison"], "present")
        data["items"][0]["capabilities"] = ["WET", "GFCI"]
        data["items"][1]["per_device"] = None
        result = review_device_assembly(data)
        self.assertEqual(result["requirements"][0]["comparison"], "matched")
        self.assertEqual(result["requirements"][1]["comparison"], "not_demonstrated")
        data["items"][1]["capabilities"].append("EXTRA-DUTY")
        self.assertEqual(review_device_assembly(data)["requirements"][1]["comparison"], "inconclusive_missing_inputs")
        data["items"][1]["per_device"] = 1
        self.assertEqual(review_device_assembly(data)["requirements"][1]["comparison"], "matched")
        data["items"][1]["evidence"] = None
        self.assertEqual(review_device_assembly(data)["requirements"][1]["comparison"], "inconclusive_missing_inputs")
        data["items"][1]["evidence"] = "synthetic product listing"
        data["items"][1]["per_device"] = 0
        data["items"][0]["capabilities"] = None
        with self.assertRaises(InputError):
            review_device_assembly(data)

    def test_missing_inventories_and_requirement_inputs_are_distinct_from_empty(self):
        data = example()
        data["requirements"][0]["minimum_per_device"] = None
        result = review_device_assembly(data)
        self.assertEqual(result["requirements"][0]["comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(result["requirements"][1]["comparison"], "not_demonstrated")
        data["requirements"][0]["minimum_per_device"] = 1
        del data["items"]
        result = review_device_assembly(data)
        self.assertIsNone(result["items"])
        self.assertEqual(result["requirements"][0]["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(result["forbidden"][0]["comparison"], "inconclusive_missing_inputs")
        data = example()
        data["requirements"] = None
        data["forbidden"] = []
        result = review_device_assembly(data)
        self.assertIsNone(result["requirements"])
        self.assertEqual(result["forbidden"], [])
        self.assertEqual(result["missing_inputs"], ["requirements"])
        data["requirements"] = []
        with self.assertRaises(InputError):
            review_device_assembly(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.data = example()

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "review_device_assembly", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["requirements"][1]["comparison"], "not_demonstrated")
        session.data["items"][0]["capabilities"] = None
        asyncio.run(Agent(session).run_tool(
            "review_device_assembly", {"input_path": "in.yaml", "output_path": "partial.json"},
        ))
        report = json.loads(session.writes["partial.json"])
        self.assertEqual(report["requirements"][0]["comparison"], "inconclusive_missing_inputs")


if __name__ == "__main__":
    unittest.main()
