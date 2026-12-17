"""Tests for selected numeric JSON record comparisons."""

import asyncio
import json
import unittest

import yaml

from engineering.common.numeric_record_review import review_numeric_records
from engineering.common.validation import InputError
from harness import Agent


def example():
    return {
        "source_path": "geometry.json", "collection_path": ["groups", "*", "items", "*"],
        "evidence": "synthetic schedule",
        "comparisons": [{"name": "bearing", "value_field": "demand", "maximum_field": "capacity",
                         "unit": "ksf", "evidence": "supplied values"}],
        "increments": [{"name": "width", "value_field": "width", "increment": 3,
                        "unit": "in", "evidence": "specified increment"}],
    }


class NumericRecordReviewTests(unittest.TestCase):
    def test_detects_exceedance_and_off_increment(self):
        source = json.dumps({"groups": {
            "A": {"items": {"F1": {"demand": 8, "capacity": 5, "width": 137},
                            "F2": {"demand": 5, "capacity": 5, "width": 138}}},
        }}).encode()
        report = review_numeric_records(example(), source)
        self.assertEqual(report["record_count"], 2)
        self.assertEqual(report["summary"], {"exceeds_maximum": 1, "incorrect_increment": 1,
                                             "inconclusive": 0})
        self.assertEqual(report["records"][0]["path"], ["groups", "A", "items", "F1"])
        self.assertEqual(report["records"][1]["checks"][0]["comparison"], "meets_supplied_maximum")

    def test_missing_and_invalid_values_are_inconclusive(self):
        source = b'{"groups":{"A":{"items":{"F1":{"demand":true,"width":null}}}}}'
        report = review_numeric_records(example(), source)
        self.assertEqual(report["summary"]["inconclusive"], 2)
        self.assertTrue(all(check["comparison"] == "inconclusive_invalid_or_missing_value"
                            for check in report["records"][0]["checks"]))

    def test_invalid_source_and_incomplete_selection_fail_explicitly(self):
        for source in (b'{"groups":{},"groups":{}}', b'{"groups":NaN}'):
            with self.assertRaisesRegex(InputError, "JSON source is invalid"):
                review_numeric_records(example(), source)
        with self.assertRaisesRegex(InputError, "missing field"):
            review_numeric_records(example(), b'{"groups":{"A":{}}}')
        with self.assertRaisesRegex(InputError, "empty object"):
            review_numeric_records(example(), b'{"groups":{"A":{"items":{}}}}')
        data = example()
        data["increments"][0]["increment"] = 0
        with self.assertRaisesRegex(InputError, "positive"):
            review_numeric_records(data, b'{}')

    def test_decimal_increment_and_harness_source_protection(self):
        data = example()
        data["increments"][0]["increment"] = 0.1
        source = b'{"groups":{"A":{"items":{"F1":{"demand":1,"capacity":2,"width":0.3}}}}}'
        self.assertEqual(review_numeric_records(data, source)["summary"]["incorrect_increment"], 0)

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return source if path == "geometry.json" else yaml.safe_dump(data).encode()

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "review_numeric_records", {"input_path": "input.yaml", "output_path": "report.json"}))
        self.assertIn("Partial review of 1 records", result)
        self.assertEqual(json.loads(session.writes["report.json"])["record_count"], 1)
        for target in ("./input.yaml", "./geometry.json"):
            result = asyncio.run(Agent(session).run_tool(
                "review_numeric_records", {"input_path": "input.yaml", "output_path": target}))
            self.assertIn("output_path must differ", result)
            self.assertNotIn(target, session.writes)


if __name__ == "__main__":
    unittest.main()
