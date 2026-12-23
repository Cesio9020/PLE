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
    def test_historical_observation_does_not_establish_operation_time_confirmation(self):
        data = example()
        data.update(operation="pto", target_date="2025-08-04")
        row = data["requirements"][0]
        row.update(id="telemetry", state="satisfied", record_date="2025-07-08",
                   record_evidence="historical live telemetry confirmation", owner="SOC supervisor",
                   action="Verify live valid points at issuance", forecast_date=None, forecast_evidence=None,
                   verification={"basis": "at_operation", "verified_through": "2025-07-08",
                                 "evidence": "selected criterion requires issue-time confirmation"})
        result = review_interconnection_readiness(data)
        self.assertEqual(result["comparison"], "inconclusive")
        self.assertEqual(result["deadline_comparison"], "unknown")
        self.assertEqual(result["pending_requirement_ids"], ["telemetry"])
        self.assertEqual(result["requirements"][0]["verification"]["status"], "reconfirmation_required")
        row["verification"]["verified_through"] = "2025-08-04"
        self.assertEqual(review_interconnection_readiness(data)["comparison"], "inconclusive")

    def test_date_bound_verification_boundary_unknown_and_validation(self):
        data = example()
        row = data["requirements"][0]
        row.update(state="satisfied", action="Reconfirm condition", forecast_date=None, forecast_evidence=None,
                   verification={"basis": "date_bound", "verified_through": "2025-07-29",
                                 "evidence": "synthetic date-bound evidence"})
        result = review_interconnection_readiness(data)
        self.assertEqual(result["comparison"], "documented_requirements_satisfied")
        self.assertEqual(result["requirements"][0]["verification"]["status"], "covered_through_target_unverified")
        row["verification"]["verified_through"] = "2025-07-28"
        self.assertEqual(review_interconnection_readiness(data)["comparison"], "inconclusive")
        row["verification"]["verified_through"] = None
        self.assertEqual(review_interconnection_readiness(data)["pending_requirement_ids"], ["inspection"])
        row["action"] = None
        result = review_interconnection_readiness(data)
        self.assertIn("requirements[0].action", result["missing_inputs"])
        self.assertEqual(result["comparison"], "inconclusive")
        row["action"] = "Reconfirm condition"
        row["verification"]["verified_through"] = "2025-07-13"
        with self.assertRaisesRegex(InputError, "precedes the record date"):
            review_interconnection_readiness(data)
        row["state"] = "blocked"
        with self.assertRaisesRegex(InputError, "only to satisfied"):
            review_interconnection_readiness(data)

    def test_forecast_does_not_clear_blocker_and_equal_target_is_included(self):
        data = example()
        result = review_interconnection_readiness(data)
        self.assertEqual(result["comparison"], "blocked_on_record")
        self.assertEqual(result["deadline_comparison"], "forecast_by_target")
        data["requirements"][0]["forecast_date"] = "2025-07-29"
        self.assertEqual(review_interconnection_readiness(data)["deadline_comparison"], "forecast_by_target")
        data["requirements"][0]["forecast_date"] = "2025-07-30"
        self.assertEqual(review_interconnection_readiness(data)["deadline_comparison"], "forecast_after_target")

    def test_partial_forecast_preserves_blocker_without_an_unsupported_deadline(self):
        data = example()
        row = data["requirements"][0]
        del row["forecast_evidence"]
        report = review_interconnection_readiness(data)
        self.assertEqual(report["comparison"], "blocked_on_record")
        self.assertEqual(report["requirements"][0]["forecast_date"], "2025-07-24")
        self.assertEqual(report["deadline_comparison"], "unknown")
        self.assertIn("requirements[0].forecast_evidence", report["missing_inputs"])
        row["forecast_evidence"] = "recorded forecast"
        self.assertEqual(review_interconnection_readiness(data)["deadline_comparison"], "forecast_by_target")
        row["forecast_date"] = None
        report = review_interconnection_readiness(data)
        self.assertEqual(report["deadline_comparison"], "unknown")
        self.assertIn("requirements[0].forecast_date", report["missing_inputs"])
        row["forecast_evidence"] = ""
        with self.assertRaises(InputError):
            review_interconnection_readiness(data)
        row["forecast_date"] = "2025-07-13"
        row["forecast_evidence"] = None
        with self.assertRaises(InputError):
            review_interconnection_readiness(data)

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
        self.assertIn("requirements[0].action", review_interconnection_readiness(data)["missing_inputs"])
        row["action"] = "Review record"
        row["record_date"] = "2025-07-15"
        with self.assertRaisesRegex(InputError, "after the review date"):
            review_interconnection_readiness(data)

    def test_unknown_inventory_and_missing_handoff_details_preserve_blockers(self):
        data = example()
        del data["inventory_complete"]
        data["inventory_evidence"] = None
        del data["requirements"][0]["owner"]
        data["requirements"][0]["action"] = None
        data["prepare_handoff"] = True
        result = review_interconnection_readiness(data)
        self.assertEqual(result["comparison"], "blocked_on_record")
        self.assertEqual(result["deadline_comparison"], "not_established_unknown_inventory")
        self.assertEqual(result["requirements"][0]["deadline_comparison"], "forecast_by_target")
        self.assertEqual(result["missing_inputs"], [
            "inventory_complete", "inventory_evidence", "requirements[0].owner", "requirements[0].action",
        ])
        self.assertIsNone(result["pending_handoff"][0]["owner"])
        self.assertIsNone(result["pending_handoff"][0]["action"])
        data["inventory_complete"] = False
        self.assertEqual(review_interconnection_readiness(data)["deadline_comparison"],
                         "not_established_incomplete_inventory")
        data["inventory_complete"] = "yes"
        with self.assertRaisesRegex(InputError, "boolean or null"):
            review_interconnection_readiness(data)

    def test_missing_inventory_evidence_or_in_scope_owner_cannot_produce_a_pass(self):
        data = example()
        data["requirements"][0].update(state="satisfied", action=None, forecast_date=None, forecast_evidence=None)
        del data["inventory_evidence"]
        result = review_interconnection_readiness(data)
        self.assertEqual(result["comparison"], "inconclusive")
        self.assertEqual(result["deadline_comparison"], "not_established_missing_inventory_evidence")
        data["inventory_evidence"] = "inventory"
        data["requirements"][0]["owner"] = None
        result = review_interconnection_readiness(data)
        self.assertEqual(result["comparison"], "inconclusive")
        self.assertEqual(result["deadline_comparison"], "not_established_missing_inputs")
        data["requirements"][0]["owner"] = "customer"
        self.assertEqual(review_interconnection_readiness(data)["comparison"], "documented_requirements_satisfied")
        data["requirements"][0]["owner"] = ""
        with self.assertRaisesRegex(InputError, "owner must be"):
            review_interconnection_readiness(data)

    def test_reported_ready_and_no_pending_are_checked_against_selected_ledger(self):
        data = example()
        data["reported_determination"] = {
            "decision": "ready", "no_outstanding_items": True, "evidence": "memo recommendation",
        }
        claim = review_interconnection_readiness(data)["reported_determination"]
        self.assertEqual(claim["issues"], [
            "ready_not_supported_by_selected_review", "selected_pending_items_not_reflected",
        ])
        self.assertEqual(claim["pending_requirement_ids"], ["inspection"])
        row = data["requirements"][0]
        row.update(state="satisfied", action=None, forecast_date=None, forecast_evidence=None)
        claim = review_interconnection_readiness(data)["reported_determination"]
        self.assertEqual(claim["issues"], [])
        data["inventory_complete"] = False
        claim = review_interconnection_readiness(data)["reported_determination"]
        self.assertEqual(claim["issues"], ["ready_not_supported_by_selected_review"])
        data["reported_determination"].update(decision="hold", no_outstanding_items=None)
        self.assertEqual(review_interconnection_readiness(data)["reported_determination"]["issues"], [])

    def test_reported_determination_includes_time_sensitive_reconfirmation(self):
        data = example()
        data["requirements"][0].update(
            state="satisfied", action="Confirm at operation", forecast_date=None, forecast_evidence=None,
            verification={"basis": "at_operation", "verified_through": "2025-07-14",
                          "evidence": "operation-time confirmation required"},
        )
        data["reported_determination"] = {
            "decision": "ready", "no_outstanding_items": True, "evidence": "memo",
        }
        result = review_interconnection_readiness(data)
        self.assertEqual(result["reported_determination"]["issue_count"], 2)
        data["reported_determination"]["no_outstanding_items"] = "yes"
        with self.assertRaisesRegex(InputError, "boolean or null"):
            review_interconnection_readiness(data)

    def test_selected_pending_items_missing_from_conditional_letter(self):
        data = example()
        wiring = copy.deepcopy(data["requirements"][0])
        wiring.update(id="wiring", state="unresolved", forecast_date=None, forecast_evidence=None)
        separate = copy.deepcopy(wiring)
        separate.update(id="switching", scope="separate_review")
        data["requirements"].extend([wiring, separate])
        data["reported_determination"] = {
            "decision": "conditional", "no_outstanding_items": False, "evidence": "letter",
            "addressed_requirements": [{"id": "INSPECTION", "evidence": "letter permit paragraph"}],
        }
        claim = review_interconnection_readiness(data)["reported_determination"]
        self.assertEqual(claim["issues"], ["selected_pending_items_not_addressed"])
        self.assertEqual(claim["unaddressed_pending_requirement_ids"], ["wiring"])
        self.assertEqual(claim["addressed_requirements"][0]["id"], "inspection")
        data["reported_determination"]["addressed_requirements"].append(
            {"id": "wiring", "evidence": "letter wiring paragraph"})
        self.assertEqual(review_interconnection_readiness(data)["reported_determination"]["issues"], [])

    def test_addressed_requirements_reject_unknown_and_duplicate_ids(self):
        data = example()
        data["reported_determination"] = {
            "decision": "conditional", "no_outstanding_items": None, "evidence": "letter",
            "addressed_requirements": [{"id": "unknown", "evidence": "letter"}],
        }
        with self.assertRaisesRegex(InputError, "not a requirement ID"):
            review_interconnection_readiness(data)
        data["reported_determination"]["addressed_requirements"] = [
            {"id": "inspection", "evidence": "letter"},
            {"id": "INSPECTION", "evidence": "letter again"},
        ]
        with self.assertRaisesRegex(InputError, "duplicates another"):
            review_interconnection_readiness(data)

    def test_handoff_and_independent_letter_and_work_package_reviews(self):
        data = example()
        wiring = copy.deepcopy(data["requirements"][0])
        wiring.update(id="wiring", state="unresolved", forecast_date=None, forecast_evidence=None)
        separate = copy.deepcopy(wiring)
        separate.update(id="utility", scope="separate_review")
        data["requirements"].extend([wiring, separate])
        data["prepare_handoff"] = True
        data["deliverable_reviews"] = [
            {"id": "letter", "evidence": "reviewed draft",
             "addressed_requirements": [{"id": "inspection", "evidence": "paragraph 1"}]},
            {"id": "work-package", "evidence": "reviewed draft only",
             "addressed_requirements": [{"id": "wiring", "evidence": "draft item 1"}]},
        ]
        result = review_interconnection_readiness(data)
        self.assertEqual([r["id"] for r in result["pending_handoff"]], ["inspection", "wiring"])
        self.assertEqual(result["pending_handoff"][1]["action"], wiring["action"])
        self.assertEqual(result["pending_handoff"][1]["criterion_evidence"], wiring["criterion_evidence"])
        letter, package = result["deliverable_reviews"]
        self.assertEqual(letter["unaddressed_pending_requirement_ids"], ["wiring"])
        self.assertEqual(package["unaddressed_pending_requirement_ids"], ["inspection"])
        data["deliverable_reviews"][1]["addressed_requirements"].append(
            {"id": "inspection", "evidence": "draft item 2"})
        self.assertEqual(review_interconnection_readiness(data)["deliverable_reviews"][1]["comparison"],
                         "selected_items_addressed")
        data["deliverable_reviews"].append(dict(data["deliverable_reviews"][0]))
        with self.assertRaisesRegex(InputError, "duplicates another deliverable"):
            review_interconnection_readiness(data)

    def test_handoff_input_validation_and_legacy_shape(self):
        data = example()
        self.assertNotIn("pending_handoff", review_interconnection_readiness(data))
        data["prepare_handoff"] = "yes"
        with self.assertRaisesRegex(InputError, "must be a boolean"):
            review_interconnection_readiness(data)
        data["prepare_handoff"] = False
        data["deliverable_reviews"] = []
        with self.assertRaisesRegex(InputError, "1 to 20"):
            review_interconnection_readiness(data)

    def test_harness_dispatch_and_input_protection(self):
        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                data = example()
                data["reported_determination"] = {
                    "decision": "ready", "no_outstanding_items": True, "evidence": "memo",
                    "addressed_requirements": [],
                }
                data["prepare_handoff"] = True
                data["deliverable_reviews"] = [
                    {"id": "letter", "evidence": "draft", "addressed_requirements": []},
                    {"id": "work-package", "evidence": "draft only", "addressed_requirements": []},
                ]
                return yaml.safe_dump(data).encode()

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        session = Session()
        agent = Agent(session)
        response = asyncio.run(agent.run_tool("review_interconnection_readiness",
                               {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("not an authorization", response)
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["comparison"], "blocked_on_record")
        self.assertEqual(report["reported_determination"]["issue_count"], 3)
        self.assertEqual(report["pending_handoff"][0]["id"], "inspection")
        self.assertEqual([r["unaddressed_pending_requirement_ids"] for r in report["deliverable_reviews"]],
                         [["inspection"], ["inspection"]])
        response = asyncio.run(agent.run_tool("review_interconnection_readiness",
                               {"input_path": "input.yaml", "output_path": "./input.yaml"}))
        self.assertIn("output_path must differ", response)


if __name__ == "__main__":
    unittest.main()
