"""Tests for evidence-based readiness, exclusions and deadline forecasts."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.interconnection.readiness import review_interconnection_readiness
from harness import Agent


def example():
    return {
        "project_id": "synthetic", "operation": "backfeed", "review_date": "2025-07-14",
        "target_date": "2025-07-29", "inventory_complete": True,
        "inventory_evidence": "synthetic complete review",
        "requirements": [{
            "id": "inspection", "topic": "Customer inspection", "scope": "in_scope",
            "scope_evidence": "synthetic scope", "state": "blocked",
            "criterion_evidence": "synthetic condition", "record_date": "2025-07-14",
            "record_evidence": "inspection pending", "owner": "customer",
            "action": "Obtain approval", "forecast_date": "2025-07-24",
            "forecast_evidence": "booked inspection; approval not guaranteed",
        }],
    }


class ReadinessTests(unittest.TestCase):
    def test_forecast_does_not_clear_blocker_and_equal_target_is_included(self):
        data = example()
        result = review_interconnection_readiness(data)
        self.assertEqual(result["comparison"], "blocked_on_record")
        self.assertEqual(result["deadline_comparison"], "forecast_by_target")
        data["requirements"][0]["forecast_date"] = "2025-07-29"
        self.assertEqual(review_interconnection_readiness(data)["deadline_comparison"], "forecast_by_target")
        data["requirements"][0]["forecast_date"] = "2025-07-30"
        self.assertEqual(review_interconnection_readiness(data)["deadline_comparison"], "forecast_after_target")

    def test_incomplete_inventory_and_separate_reviews_cannot_grant_clearance(self):
        data = example()
        row = data["requirements"][0]
        separate = copy.deepcopy(row)
        separate.update(id="switching", scope="separate_review", forecast_date=None, forecast_evidence=None)
        row.update(state="satisfied", action=None, forecast_date=None, forecast_evidence=None)
        data["requirements"].append(separate)
        data["inventory_complete"] = False
        result = review_interconnection_readiness(data)
        self.assertEqual(result["comparison"], "inconclusive")
        self.assertEqual(result["deadline_comparison"], "not_established_incomplete_inventory")
        self.assertEqual(result["pending_requirement_ids"], [])
        self.assertEqual(result["separately_reviewed_ids"], ["switching"])
        data["inventory_complete"] = True
        self.assertEqual(review_interconnection_readiness(data)["comparison"], "documented_requirements_satisfied")

    def test_unresolved_dates_future_records_and_missing_actions(self):
        data = example()
        row = data["requirements"][0]
        row.update(state="unresolved", forecast_date=None, forecast_evidence=None)
        self.assertEqual(review_interconnection_readiness(data)["deadline_comparison"], "unknown")
        row["action"] = None
        with self.assertRaisesRegex(InputError, "action must be"):
            review_interconnection_readiness(data)
        row["action"] = "Review record"
        row["record_date"] = "2025-07-15"
        with self.assertRaisesRegex(InputError, "after the review date"):
            review_interconnection_readiness(data)

    def test_harness_dispatch_and_input_protection(self):
        class Session:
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

        session = Session()
        agent = Agent(session)
        response = asyncio.run(agent.run_tool("review_interconnection_readiness",
                               {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("not an authorization", response)
        self.assertEqual(json.loads(session.writes["out.json"])["comparison"], "blocked_on_record")
        response = asyncio.run(agent.run_tool("review_interconnection_readiness",
                               {"input_path": "input.yaml", "output_path": "./input.yaml"}))
        self.assertIn("output_path must differ", response)


if __name__ == "__main__":
    unittest.main()
