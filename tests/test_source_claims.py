"""Tests for cross-discipline source claim review and registration."""

import asyncio
import json
import unittest

import yaml

from engineering.common.source_claims import review_source_claims
from engineering.common.validation import InputError
from engineering.structural.source_claims import review_structural_source_claims
from harness import Agent, TOOLS
from harness_tools import DISPATCH


def example():
    return {
        "project_id": "synthetic",
        "required_parameters": ["height", "flow", "missing"],
        "claims": [
            {"parameter": "height", "value": 4, "unit": "ft",
             "source_file": "drawing", "locator": "section", "revision": "A"},
            {"parameter": "height", "value": 5, "unit": "ft",
             "source_file": "specification", "locator": "2.1", "revision": "B"},
            {"parameter": "flow", "value": 300, "unit": "gpm",
             "source_file": "schedule", "locator": "row 4", "revision": "C"},
        ],
    }


class SourceClaimsTests(unittest.TestCase):
    def test_generic_review_and_legacy_equivalence(self):
        result = review_source_claims(example())
        self.assertEqual(result, review_structural_source_claims(example()))
        self.assertEqual([x["comparison"] for x in result["parameters"]],
                         ["different_values", "single_source_unverified", "missing"])
        self.assertEqual(result["status"], "partial")

    def test_invalid_claim_is_not_silently_accepted(self):
        data = example()
        data["claims"][0]["value"] = True
        with self.assertRaisesRegex(InputError, "must be a finite number"):
            review_source_claims(data)

    def test_registry_and_harness_dispatch(self):
        names = [entry["function"]["name"] for entry in TOOLS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names) - {"bash", "read_file", "view_image", "write_file", "edit_file"}, set(DISPATCH))

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "review_source_claims", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("source references and applicability are unverified", result)
        self.assertEqual(json.loads(session.writes["out.json"])["parameters"][0]["comparison"],
                         "different_values")
        result = asyncio.run(Agent(session).run_tool(
            "review_source_claims", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
