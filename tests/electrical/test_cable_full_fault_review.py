"""Review selected cable ampacity and full per-set fault duty."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.ampacity_floor import review_cable_full_fault
from harness import Agent


def example():
    return {
        "circuit": "synthetic",
        "sets": 3,
        "reported_design_current_a": 560,
        "reported_evidence": "synthetic draft",
        "required_current_a": 640,
        "protection_evidence": "synthetic current schedule",
        "corrected_ampacity_per_set_a": 198.645,
        "ampacity_evidence": "synthetic corrected table",
        "fault_current_ka": 16.5,
        "clearing_time_s": 0.5,
        "fault_evidence": "synthetic fault and clearing time",
        "full_fault_per_set_evidence": "synthetic full-duty criterion",
        "withstand_ratings": [
            {"duration_s": 0.25, "withstand_ka": 19.9, "evidence": "synthetic table"},
            {"duration_s": 0.5, "withstand_ka": 14.1, "evidence": "synthetic table"},
            {"duration_s": 1.0, "withstand_ka": 10, "evidence": "synthetic table"},
        ],
    }


class CableFullFaultTests(unittest.TestCase):
    def test_missing_evidence_preserves_numerical_results_and_independent_checks(self):
        data = example()
        del data["ampacity_evidence"]
        data["withstand_ratings"][0]["evidence"] = None
        report = review_cable_full_fault(data)
        self.assertAlmostEqual(report["total_ampacity_a"], 595.935)
        self.assertEqual(report["reported_current_comparison"], "mismatch")
        self.assertEqual(report["selected_rating"]["duration_s"], 0.5)
        self.assertEqual(report["ampacity_comparison"], "not_evaluated")
        self.assertEqual(report["fault_comparison"], "not_evaluated")
        self.assertEqual(report["missing_inputs"], ["ampacity_evidence", "withstand_ratings[0].evidence"])
        data["withstand_ratings"][0]["evidence"] = "table"
        report = review_cable_full_fault(data)
        self.assertEqual(report["fault_comparison"], "fail")
        self.assertEqual(report["ampacity_comparison"], "not_evaluated")
        data["ampacity_evidence"] = "table"
        self.assertEqual(review_cable_full_fault(data)["ampacity_comparison"], "fail")
        data["withstand_ratings"][1]["evidence"] = None
        self.assertEqual(review_cable_full_fault(data)["fault_comparison"], "not_evaluated")
        data["withstand_ratings"][1]["evidence"] = "table"
        data["full_fault_per_set_evidence"] = None
        self.assertEqual(review_cable_full_fault(data)["fault_comparison"], "not_evaluated")
        data["full_fault_per_set_evidence"] = "criterion"
        data["protection_evidence"] = None
        report = review_cable_full_fault(data)
        self.assertEqual(report["reported_current_comparison"], "not_evaluated")
        self.assertEqual(report["ampacity_comparison"], "not_evaluated")
        self.assertEqual(report["fault_comparison"], "fail")
        data["protection_evidence"] = ""
        with self.assertRaises(InputError):
            review_cable_full_fault(data)

    def test_detects_mismatched_pickup_and_full_fault_per_set(self):
        result = review_cable_full_fault(example())
        self.assertEqual(result["reported_current_comparison"], "mismatch")
        self.assertEqual(result["ampacity_comparison"], "fail")
        self.assertEqual(result["fault_comparison"], "fail")
        self.assertAlmostEqual(result["total_ampacity_a"], 595.935)
        self.assertEqual(result["selected_rating"]["withstand_ka"], 14.1)

    def test_selects_next_longer_rating_and_does_not_infer_missing_rating(self):
        data = example()
        data["clearing_time_s"] = 0.26
        data["withstand_ratings"][1]["withstand_ka"] = 16.5
        data["corrected_ampacity_per_set_a"] = 640 / 3
        data["reported_design_current_a"] = 640
        result = review_cable_full_fault(data)
        self.assertEqual(result["fault_comparison"], "pass")
        self.assertEqual(result["selected_rating"]["duration_s"], 0.5)
        self.assertEqual(result["ampacity_comparison"], "pass")
        self.assertEqual(result["reported_current_comparison"], "match")
        data["clearing_time_s"] = 2
        result = review_cable_full_fault(data)
        self.assertEqual(result["fault_comparison"], "inconclusive")
        self.assertIsNone(result["selected_rating"])
        data["withstand_ratings"] = []
        self.assertEqual(review_cable_full_fault(data)["fault_comparison"], "inconclusive")

    def test_rejects_duplicate_durations(self):
        data = example()
        data["withstand_ratings"].append(data["withstand_ratings"][0])
        with self.assertRaisesRegex(InputError, "duplicate"):
            review_cable_full_fault(data)

    def test_partial_inputs_keep_independent_fault_and_ampacity_checks(self):
        data = example()
        del data["required_current_a"]
        report = review_cable_full_fault(data)
        self.assertEqual(report["missing_inputs"], ["required_current_a"])
        self.assertAlmostEqual(report["total_ampacity_a"], 595.935)
        self.assertEqual(report["reported_current_comparison"], "not_evaluated")
        self.assertEqual(report["ampacity_comparison"], "not_evaluated")
        self.assertEqual(report["fault_comparison"], "fail")
        data["required_current_a"] = 640
        data["withstand_ratings"][0]["duration_s"] = None
        report = review_cable_full_fault(data)
        self.assertEqual(report["missing_inputs"], ["withstand_ratings[0].duration_s"])
        self.assertEqual(report["ampacity_comparison"], "fail")
        self.assertIsNone(report["selected_rating"])
        self.assertEqual(report["fault_comparison"], "not_evaluated")
        data["withstand_ratings"][0]["duration_s"] = 0.25
        del data["withstand_ratings"][1]["withstand_ka"]
        report = review_cable_full_fault(data)
        self.assertEqual(report["selected_rating"]["duration_s"], 0.5)
        self.assertEqual(report["fault_comparison"], "not_evaluated")
        data["withstand_ratings"][1]["withstand_ka"] = 14.1
        self.assertEqual(review_cable_full_fault(data)["missing_inputs"], [])
        data["sets"] = None
        data["fault_current_ka"] = None
        report = review_cable_full_fault(data)
        self.assertIsNone(report["total_ampacity_a"])
        self.assertEqual(report["ampacity_comparison"], "not_evaluated")
        self.assertEqual(report["selected_rating"]["duration_s"], 0.5)
        self.assertEqual(report["fault_comparison"], "not_evaluated")
        data["fault_current_ka"] = -1
        with self.assertRaises(InputError):
            review_cable_full_fault(data)

    def test_missing_rating_inventory_differs_from_empty_inventory(self):
        data = example()
        del data["withstand_ratings"]
        report = review_cable_full_fault(data)
        self.assertIn("withstand_ratings", report["missing_inputs"])
        self.assertEqual(report["fault_comparison"], "not_evaluated")
        data["withstand_ratings"] = []
        report = review_cable_full_fault(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["fault_comparison"], "inconclusive")

    def test_harness_dispatches_review(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.data = example()

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

            async def log(self, _text):
                pass

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "review_cable_full_fault", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["fault_comparison"], "fail")
        session.data["withstand_ratings"][0]["duration_s"] = None
        asyncio.run(Agent(session).run_tool(
            "review_cable_full_fault", {"input_path": "in.yaml", "output_path": "partial.json"}))
        report = json.loads(session.writes["partial.json"])
        self.assertEqual(report["ampacity_comparison"], "fail")
        self.assertEqual(report["fault_comparison"], "not_evaluated")
        session.data["withstand_ratings"][0]["duration_s"] = 0.25
        del session.data["fault_evidence"]
        asyncio.run(Agent(session).run_tool(
            "review_cable_full_fault", {"input_path": "in.yaml", "output_path": "missing-evidence.json"}))
        report = json.loads(session.writes["missing-evidence.json"])
        self.assertIn("fault_evidence", report["missing_inputs"])
        self.assertEqual(report["fault_comparison"], "not_evaluated")
        self.assertEqual(report["ampacity_comparison"], "fail")
