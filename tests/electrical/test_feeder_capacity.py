"""Tests for conditional, source-traceable feeder capacity screening."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.interconnection.feeder_capacity import review_feeder_capacity
from harness import Agent


def example():
    def project(identifier, treatment, capacity, queue_date):
        return {
            "id": identifier, "treatment": treatment,
            "treatment_evidence": "planning study and queue review",
            "selected_observation": "queue",
            "differences_review_evidence": None,
            "observations": [{
                "id": "queue", "as_of": "2025-07-14", "queue_date": queue_date,
                "feeder": "F-1", "capacity_kw": capacity, "status": "active",
                "evidence": "queue workbook row",
            }],
        }

    return {
        "feeder": "F-1", "review_date": "2025-07-14",
        "baseline": {
            "capacity_kw": 1800, "as_of": "2024-10-15",
            "evidence": "planning study", "scope_evidence": "study section 3",
        },
        "queue": {
            "as_of": "2025-07-14", "evidence": "queue export",
            "inventory_complete": True, "inventory_evidence": "review of all queue records",
        },
        "requested_kw": 3000, "request_evidence": "request page 1",
        "projects": [
            project("A", "already_in_baseline", 1200, "2024-09-18"),
            project("B", "deduct", 1000, "2025-02-06"),
        ],
    }


class FeederCapacityTests(unittest.TestCase):
    def test_baseline_membership_prevents_double_counting(self):
        report = review_feeder_capacity(example())
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["deducted_kw"], 1000)
        self.assertEqual(report["candidate_kw"], 800)
        self.assertEqual(report["comparison"], "above_candidate")
        self.assertEqual(report["projects"][0]["observations"][0]["queue_date"], "2024-09-18")
        data = example()
        data["requested_kw"] = 800
        self.assertEqual(review_feeder_capacity(data)["comparison"], "within_candidate")

    def test_incomplete_stale_unresolved_and_differences_are_inconclusive(self):
        for change in ("incomplete", "stale", "unresolved", "different"):
            with self.subTest(change=change):
                data = example()
                if change == "incomplete":
                    data["queue"]["inventory_complete"] = False
                elif change == "stale":
                    data["review_date"] = "2025-07-15"
                elif change == "unresolved":
                    data["projects"][0]["treatment"] = "unresolved"
                else:
                    other = copy.deepcopy(data["projects"][1]["observations"][0])
                    other.update(id="other", capacity_kw=900, evidence="application")
                    data["projects"][1]["observations"].append(other)
                report = review_feeder_capacity(data)
                self.assertEqual(report["comparison"], "inconclusive")
                self.assertTrue(report["issues"])
        data["projects"][1]["differences_review_evidence"] = "reconciled against application amendment"
        report = review_feeder_capacity(data)
        self.assertEqual(report["comparison"], "above_candidate")
        self.assertEqual(report["projects"][1]["differing_fields"], ["capacity_kw"])

    def test_explicit_date_exclusion_is_not_baseline_membership(self):
        data = example()
        data["projects"][0]["treatment"] = "exclude_by_date"
        data["adjustment_cutoff"] = {
            "excluded_through": "2024-09-18",
            "evidence": "published adjustment rule",
        }
        report = review_feeder_capacity(data)
        self.assertEqual(report["candidate_kw"], 800)
        self.assertEqual(report["projects"][0]["treatment"], "exclude_by_date")
        self.assertEqual(report["adjustment_cutoff"]["excluded_through"], "2024-09-18")
        data["adjustment_cutoff"]["excluded_through"] = "2024-09-17"
        with self.assertRaisesRegex(InputError, "queue_date is after"):
            review_feeder_capacity(data)
        data["projects"][0]["observations"][0]["queue_date"] = None
        with self.assertRaisesRegex(InputError, "needs a selected queue_date"):
            review_feeder_capacity(data)
        del data["adjustment_cutoff"]
        with self.assertRaisesRegex(InputError, "requires adjustment_cutoff"):
            review_feeder_capacity(data)

    def test_rejects_duplicate_wrong_feeder_missing_capacity_and_future_dates(self):
        data = example()
        data["projects"].append(copy.deepcopy(data["projects"][0]))
        with self.assertRaisesRegex(InputError, "duplicates another project"):
            review_feeder_capacity(data)
        data = example()
        obs = data["projects"][1]["observations"][0]
        obs["feeder"] = "F-2"
        with self.assertRaisesRegex(InputError, "different feeder"):
            review_feeder_capacity(data)
        obs["feeder"], obs["capacity_kw"] = "F-1", None
        with self.assertRaisesRegex(InputError, "selected capacity"):
            review_feeder_capacity(data)
        obs["capacity_kw"], obs["queue_date"] = 1000, "2025-07-15"
        with self.assertRaisesRegex(InputError, "queue_date must not be after"):
            review_feeder_capacity(data)
        obs["queue_date"], obs["as_of"] = "2025-02-06", "2025-07-15"
        with self.assertRaisesRegex(InputError, "as_of must not be after review_date"):
            review_feeder_capacity(data)

    def test_harness_dispatch_and_input_protection(self):
        class FakeSession:
            workdir = "/work"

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
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "review_feeder_capacity", {"input_path": "config.yaml", "output_path": "report.json"},
        ))
        self.assertIn("Comparison: above_candidate", result)
        self.assertEqual(json.loads(session.writes["report.json"])["candidate_kw"], 800)
        result = asyncio.run(agent.run_tool(
            "review_feeder_capacity", {"input_path": "config.yaml", "output_path": "/work/config.yaml"},
        ))
        self.assertIn("output_path must differ", result)


if __name__ == "__main__":
    unittest.main()
