"""Tests for thermal grounding-baseline and ampacity-floor comparisons."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.ampacity_floor import check_ampacity_floor
from engineering.electrical.cable_design.grounding_baseline import check_grounding_baseline
from harness import Agent
from tests.electrical.test_thermal_installations import duct_config


def baseline_example():
    bank = duct_config()
    bank["ducts"][0]["conductor"]["rac_ohm_per_m"] = 0.00015
    for duct in bank["ducts"]:
        duct["conductor"]["design_current_a"] = 248
        duct["conductor"]["termination_limit_a"] = 1000
    def candidate(ident, area, resistance):
        return {
            "id": ident, "phase_area_cmil": area, "bare_diameter_m": 0.015,
            "insulated_diameter_m": 0.025, "rac_ohm_per_m": resistance,
            "admissibility": "pass", "evidence": "synthetic candidate review",
            "termination_limits": [{"kind": "bank", "group_id": "DB", "limit_a_per_set": 1000}],
        }
    return {
        "circuit": "F1", "material": "copper", "sets": 1,
        "selected_phase_area_cmil": 250000, "proposed_baseline_area_cmil": 250000,
        "candidate_inventory_complete": True, "evidence": "synthetic source",
        "duct_banks": [{"id": "DB", "config": bank}], "trays": [],
        "candidates": [candidate("smaller", 150000, 0.0003), candidate("larger", 250000, 0.00015)],
    }


class GroundingBaselineTests(unittest.TestCase):
    def test_missing_thermal_evidence_does_not_make_candidates_fail(self):
        data = baseline_example()
        data["duct_banks"][0]["config"]["evidence"] = None
        report = check_grounding_baseline(data)
        self.assertEqual(report["baseline_comparison"], "inconclusive")
        self.assertIn("duct_banks[0].config.evidence", report["missing_inputs"])
        self.assertEqual([row["thermal_comparison"] for row in report["candidates"]],
                         ["inconclusive", "inconclusive"])
        data["candidates"][0]["insulated_diameter_m"] = 0.1
        report = check_grounding_baseline(data)
        self.assertEqual(report["candidates"][0]["thermal_comparison"], "inconclusive")

    def test_baseline_changes_with_neighbour_heating(self):
        data = baseline_example()
        result = check_grounding_baseline(data)
        self.assertEqual(result["candidates"][0]["thermal_comparison"], "fail")
        self.assertEqual(result["baseline_comparison"], "pass")
        data["duct_banks"][0]["config"]["ducts"][1]["conductor"]["operating_current_a"] = 0
        result = check_grounding_baseline(data)
        self.assertEqual(result["candidates"][0]["thermal_comparison"], "pass")
        self.assertEqual(result["baseline_comparison"], "fail")
        self.assertEqual(result["smallest_passing_candidate_area_cmil"], 150000)

    def test_incomplete_or_unreviewed_alternatives_are_inconclusive(self):
        data = baseline_example()
        data["candidate_inventory_complete"] = False
        self.assertEqual(check_grounding_baseline(data)["baseline_comparison"], "inconclusive")
        data["candidate_inventory_complete"] = True
        data["duct_banks"][0]["config"]["ducts"][1]["conductor"]["operating_current_a"] = 0
        data["candidates"][0]["admissibility"] = "inconclusive"
        self.assertEqual(check_grounding_baseline(data)["baseline_comparison"], "inconclusive")

    def test_incomplete_inventory_cannot_disprove_baseline_from_one_failed_candidate(self):
        data = baseline_example()
        data["candidate_inventory_complete"] = False
        data["candidates"][1]["admissibility"] = "fail"
        self.assertEqual(check_grounding_baseline(data)["baseline_comparison"], "inconclusive")
        data["candidate_inventory_complete"] = True
        self.assertEqual(check_grounding_baseline(data)["baseline_comparison"], "fail")

    def test_rejects_inconsistent_parallel_target_data(self):
        data = baseline_example()
        data["sets"] = 2
        with self.assertRaisesRegex(InputError, "one occupied duct per selected set"):
            check_grounding_baseline(data)


class AmpacityFloorTests(unittest.TestCase):
    def test_missing_evidence_preserves_independent_floor_and_schedule_results(self):
        data = {
            "circuit": "F1", "design_current_a": 125, "corrected_ampacity_a": 140,
            "device_rating_a": 200, "device_floor_applies": True,
            "load_evidence": "load", "device_evidence": None,
            "reported_design_current": {"value_a": 125, "sets": 1, "tolerance_a": 0.01},
        }
        report = check_ampacity_floor(data)
        self.assertEqual(report["required_ampacity_a"], 200)
        self.assertEqual(report["load_comparison"], "pass")
        self.assertEqual(report["device_floor_comparison"], "not_evaluated")
        self.assertEqual(report["ampacity_comparison"], "not_evaluated")
        self.assertEqual(report["reported_design_current_review"]["load_comparison"], "not_evaluated")
        self.assertEqual(report["missing_inputs"], [
            "device_evidence", "applicability_evidence", "reported_design_current.evidence",
        ])
        data["applicability_evidence"] = "rule"
        data["reported_design_current"]["evidence"] = "schedule"
        report = check_ampacity_floor(data)
        self.assertEqual(report["reported_design_current_review"]["load_comparison"], "matches")
        self.assertEqual(report["reported_design_current_review"]["required_comparison"], "not_evaluated")
        data["device_evidence"] = "device"
        report = check_ampacity_floor(data)
        self.assertEqual(report["device_floor_comparison"], "fail")
        self.assertEqual(report["reported_design_current_review"]["required_comparison"], "below")
        data["load_evidence"] = None
        report = check_ampacity_floor(data)
        self.assertEqual(report["ampacity_comparison"], "fail")
        self.assertEqual(report["load_comparison"], "not_evaluated")
        self.assertIsNone(report["reported_design_current_review"]["matches_load_per_set"])
        data["load_evidence"] = "load"
        data["device_floor_applies"] = False
        data["applicability_evidence"] = None
        self.assertEqual(check_ampacity_floor(data)["device_floor_comparison"], "not_evaluated")
        data["load_evidence"] = ""
        with self.assertRaises(InputError):
            check_ampacity_floor(data)

    def test_partial_inputs_keep_independent_comparisons(self):
        data = {
            "circuit": "F1", "design_current_a": 125, "corrected_ampacity_a": 140,
            "device_rating_a": None, "device_floor_applies": True,
            "load_evidence": "synthetic load", "device_evidence": "synthetic device",
            "applicability_evidence": "synthetic criteria",
        }
        result = check_ampacity_floor(data)
        self.assertEqual(result["missing_inputs"], ["device_rating_a"])
        self.assertEqual(result["load_comparison"], "pass")
        self.assertEqual(result["device_floor_comparison"], "not_evaluated")
        self.assertEqual(result["ampacity_comparison"], "not_evaluated")
        data["device_floor_applies"] = False
        result = check_ampacity_floor(data)
        self.assertEqual(result["required_ampacity_a"], 125)
        self.assertEqual(result["device_floor_comparison"], "not_applicable")
        self.assertEqual(result["ampacity_comparison"], "pass")
        data["device_floor_applies"] = None
        self.assertEqual(check_ampacity_floor(data)["ampacity_comparison"], "not_evaluated")
        data["corrected_ampacity_a"] = 100
        self.assertEqual(check_ampacity_floor(data)["ampacity_comparison"], "fail")
        data.update(design_current_a=None, corrected_ampacity_a=140, device_rating_a=200, device_floor_applies=True)
        result = check_ampacity_floor(data)
        self.assertEqual(result["load_comparison"], "not_evaluated")
        self.assertEqual(result["device_floor_comparison"], "fail")
        self.assertEqual(result["ampacity_comparison"], "fail")
        data.update(design_current_a=125, device_rating_a=200)
        self.assertEqual(check_ampacity_floor(data)["missing_inputs"], [])
        data["design_current_a"] = None
        data["device_rating_a"] = 0
        with self.assertRaises(InputError):
            check_ampacity_floor(data)

    def test_incomplete_reported_current_review(self):
        data = {
            "circuit": "F1", "design_current_a": 540, "corrected_ampacity_a": 650.64,
            "device_rating_a": 600, "device_floor_applies": True,
            "load_evidence": "synthetic load", "device_evidence": "synthetic device",
            "applicability_evidence": "synthetic rule",
            "reported_design_current": {"value_a": 270, "sets": None, "tolerance_a": 0.01,
                                        "evidence": "synthetic schedule"},
        }
        result = check_ampacity_floor(data)
        review = result["reported_design_current_review"]
        self.assertEqual(result["missing_inputs"], ["reported_design_current.sets"])
        self.assertEqual(review["load_comparison"], "below")
        self.assertEqual(review["required_comparison"], "below")
        self.assertIsNone(review["matches_load_per_set"])
        data["reported_design_current"]["sets"] = 2
        self.assertTrue(check_ampacity_floor(data)["reported_design_current_review"]["matches_load_per_set"])
        data["reported_design_current"]["value_a"] = None
        review = check_ampacity_floor(data)["reported_design_current_review"]
        self.assertEqual(review["load_comparison"], "not_evaluated")
        self.assertIsNone(review["matches_load_per_set"])
        data["reported_design_current"] = None
        result = check_ampacity_floor(data)
        self.assertIn("reported_design_current", result["missing_inputs"])
        self.assertIsNone(result["reported_design_current_review"])

    def test_applicable_device_floor_and_motor_exception(self):
        data = {
            "circuit": "F1", "design_current_a": 125, "corrected_ampacity_a": 140,
            "device_rating_a": 200, "device_floor_applies": True,
            "load_evidence": "synthetic load", "device_evidence": "synthetic device",
            "applicability_evidence": "synthetic criteria",
        }
        self.assertEqual(check_ampacity_floor(data)["ampacity_comparison"], "fail")
        data["device_floor_applies"] = False
        result = check_ampacity_floor(data)
        self.assertEqual(result["device_floor_comparison"], "not_applicable")
        self.assertEqual(result["ampacity_comparison"], "pass")
        data["corrected_ampacity_a"] = 300
        self.assertEqual(check_ampacity_floor(data)["device_floor_comparison"], "not_applicable")

    def test_reported_current_is_compared_to_circuit_load_and_device_floor(self):
        data = {
            "circuit": "F1", "design_current_a": 540, "corrected_ampacity_a": 650.64,
            "device_rating_a": 600, "device_floor_applies": True,
            "load_evidence": "synthetic load", "device_evidence": "synthetic device",
            "applicability_evidence": "synthetic rule",
            "reported_design_current": {
                "value_a": 270, "sets": 2, "tolerance_a": 0.01,
                "evidence": "synthetic schedule",
            },
        }
        review = check_ampacity_floor(data)["reported_design_current_review"]
        self.assertEqual(review["load_comparison"], "below")
        self.assertEqual(review["required_comparison"], "below")
        self.assertTrue(review["matches_load_per_set"])
        data["reported_design_current"]["value_a"] = 600
        review = check_ampacity_floor(data)["reported_design_current_review"]
        self.assertEqual(review["load_comparison"], "above")
        self.assertEqual(review["required_comparison"], "matches")
        self.assertFalse(review["matches_load_per_set"])

    def test_reported_current_tolerance_and_invalid_inputs(self):
        data = {
            "circuit": "F1", "design_current_a": 125, "corrected_ampacity_a": 140,
            "device_rating_a": 200, "device_floor_applies": False,
            "load_evidence": "synthetic load", "device_evidence": "synthetic device",
            "applicability_evidence": "synthetic rule",
            "reported_design_current": {
                "value_a": 125.004, "sets": 1, "tolerance_a": 0.01,
                "evidence": "synthetic schedule",
            },
        }
        review = check_ampacity_floor(data)["reported_design_current_review"]
        self.assertEqual(review["required_comparison"], "matches")
        self.assertFalse(review["matches_load_per_set"])
        data["reported_design_current"]["sets"] = 0
        with self.assertRaises(InputError):
            check_ampacity_floor(data)
        data["reported_design_current"]["sets"] = 1
        data["reported_design_current"]["tolerance_a"] = -1
        with self.assertRaises(InputError):
            check_ampacity_floor(data)

    def test_reported_current_through_harness(self):
        data = {
            "circuit": "F1", "design_current_a": 540, "corrected_ampacity_a": 650.64,
            "device_rating_a": 600, "device_floor_applies": True,
            "load_evidence": "synthetic load", "device_evidence": "synthetic device",
            "applicability_evidence": "synthetic rule",
            "reported_design_current": {
                "value_a": 270, "sets": 2, "tolerance_a": 0.01,
                "evidence": "synthetic schedule",
            },
        }

        class FakeSession:
            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(data).encode()

            async def write_file(self, _path, content):
                self.content = content
                return len(content)

        session = FakeSession()
        asyncio.run(Agent(session).run_tool(
            "check_ampacity_floor", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        review = json.loads(session.content)["reported_design_current_review"]
        self.assertEqual(review["required_comparison"], "below")
        self.assertTrue(review["matches_load_per_set"])
        data["device_floor_applies"] = None
        asyncio.run(Agent(session).run_tool(
            "check_ampacity_floor", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        report = json.loads(session.content)
        self.assertEqual(report["ampacity_comparison"], "not_evaluated")
        self.assertEqual(report["load_comparison"], "pass")


if __name__ == "__main__":
    unittest.main()
