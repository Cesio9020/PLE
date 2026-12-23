"""Tests for the SRP-3 Screen D wrapper and prior memo comparison."""

import asyncio
from datetime import datetime, timedelta
import io
import json
import unittest

from openpyxl import Workbook
import yaml

from engineering.common.validation import InputError
from engineering.electrical.interconnection.solar_review import review_solar_minimum
from harness import Agent


def example():
    return {
        "method": "SRP-3 Rev 3 Screen D", "review_date": "2025-07-14",
        "review_criteria": {
            "evidence": "synthetic procedure", "months": 12, "cadence_minutes": 15,
            "window_start": "10:00", "window_end": "16:00",
            "end_at_review_month": True,
            "study_on_failure": ["E"], "study_on_inconclusive": True,
        },
        "interval_review": {
            "xlsx_path": "ami.xlsx", "sheet_name": "Intervals", "timestamp_column": "A",
            "load_column": "B", "first_data_row": 1, "last_data_row": 35040,
            "source_evidence": "synthetic intervals", "criteria_evidence": "synthetic SRP-3",
            "period_start": "2024-07-01T00:00:00", "period_end_exclusive": "2025-07-01T00:00:00",
            "cadence_minutes": 15, "window_start": "10:00", "window_end": "16:00",
            "window_end_inclusive": True, "capacity_kw": 1800, "capacity_evidence": "synthetic",
            "exclusions": [], "exclusions_confirmed": True, "exclusions_review_evidence": "synthetic review",
        },
        "prior_memo": {"id": "old", "minimum_load_kw": 1100, "cadence_minutes": 60,
                       "countersigned": True, "evidence": "synthetic old memo"},
    }


def workbook():
    w = Workbook(write_only=True)
    s = w.create_sheet("Intervals")
    start = datetime(2024, 7, 1)
    for i in range(35040):
        stamp = start + timedelta(minutes=15 * i)
        s.append([stamp, 1100 if stamp.hour == 3 else 2400])
    output = io.BytesIO()
    w.save(output)
    w.close()
    return output.getvalue()


class SolarReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = workbook()

    def test_daytime_recomputation_requires_supersession_despite_countersign(self):
        result = review_solar_minimum(example(), self.source)
        self.assertEqual(result["screen_d"]["minimum_load_kw"], 2400)
        self.assertEqual(result["screen_d"]["comparison"], "pass")
        self.assertEqual(result["screen_d"]["selected_interval_count"], 9125)
        self.assertEqual(result["prior_memo_action"], "supersede_prior_screen_d")
        self.assertTrue(result["prior_memo"]["countersigned"])

    def test_selected_procedure_supplies_window_and_study_criteria(self):
        data = example()
        data["method"] = "synthetic alternate procedure"
        data["review_criteria"]["study_on_failure"] = ["A"]
        data["supplemental_review"] = {
            "other_screens": [
                {"screen": name, "result": "fail" if name == "A" else "pass", "evidence": "source"}
                for name in "ABCE"
            ],
        }
        result = review_solar_minimum(data, self.source)
        self.assertEqual(result["supplemental_review"]["assessment"], "study_agreement_indicated")
        data["review_criteria"]["window_start"] = "11:00"
        with self.assertRaisesRegex(InputError, "window"):
            review_solar_minimum(data, self.source)

    def test_missing_prior_memo_or_minimum_does_not_block_interval_screen(self):
        data = example()
        del data["prior_memo"]
        report = review_solar_minimum(data, self.source)
        self.assertEqual(report["screen_d"]["minimum_load_kw"], 2400)
        self.assertEqual(report["screen_d"]["comparison"], "pass")
        self.assertEqual(report["missing_inputs"], ["prior_memo"])
        self.assertIsNone(report["minimum_differs"])
        self.assertEqual(report["prior_memo_action"], "not_evaluated_missing_prior_minimum")
        data = example()
        data["prior_memo"]["minimum_load_kw"] = None
        report = review_solar_minimum(data, self.source)
        self.assertEqual(report["missing_inputs"], ["prior_memo.minimum_load_kw"])
        self.assertIsNone(report["minimum_differs"])
        data["prior_memo"]["minimum_load_kw"] = 1100
        report = review_solar_minimum(data, self.source)
        self.assertEqual(report["missing_inputs"], [])
        self.assertTrue(report["minimum_differs"])
        self.assertEqual(report["prior_memo_action"], "supersede_prior_screen_d")

    def test_unconfirmed_exclusions_and_wrong_window_are_not_final_results(self):
        data = example()
        data["interval_review"]["exclusions_confirmed"] = False
        self.assertEqual(review_solar_minimum(data, self.source)["prior_memo_action"], "recompute_review_required")
        data["interval_review"]["cadence_minutes"] = 60
        with self.assertRaisesRegex(InputError, "cadence must match"):
            review_solar_minimum(data, self.source)
        data = example()
        data["interval_review"]["period_end_exclusive"] = "2025-06-01T00:00:00"
        with self.assertRaisesRegex(InputError, "review month"):
            review_solar_minimum(data, self.source)

    def test_incomplete_interval_minimum_cannot_supersede_prior_memo(self):
        data = example()
        data["interval_review"]["last_data_row"] -= 1
        data["interval_review"]["capacity_kw"] = 2500
        result = review_solar_minimum(data, self.source)
        self.assertEqual(result["screen_d"]["comparison"], "fail")
        self.assertFalse(result["screen_d"]["minimum_complete"])
        self.assertIsNone(result["minimum_differs"])
        self.assertEqual(result["prior_memo_action"], "recompute_review_required")

    def test_missing_interval_capacity_propagates_to_solar_review(self):
        data = example()
        del data["interval_review"]["capacity_kw"]
        result = review_solar_minimum(data, self.source)
        self.assertEqual(result["screen_d"]["minimum_load_kw"], 2400)
        self.assertEqual(result["screen_d"]["comparison"], "inconclusive")
        self.assertIn("interval_review.capacity_kw", result["missing_inputs"])
        self.assertEqual(result["prior_memo_action"], "recompute_review_required")

    def test_missing_interval_source_evidence_does_not_support_memo_comparison(self):
        data = example()
        del data["interval_review"]["source_evidence"]
        result = review_solar_minimum(data, self.source)
        self.assertEqual(result["screen_d"]["minimum_load_kw"], 2400)
        self.assertFalse(result["screen_d"]["minimum_complete"])
        self.assertIsNone(result["minimum_differs"])
        self.assertEqual(result["prior_memo_action"], "recompute_review_required")
        self.assertIn("interval_review.source_evidence", result["missing_inputs"])

    def test_supplemental_disposition_uses_all_selected_screens(self):
        data = example()
        data["supplemental_review"] = {
            "other_screens": [
                {"screen": name, "result": "pass", "evidence": "selected source"} for name in "ABCE"
            ],
            "reported_disposition": {"value": "advance_without_study", "evidence": "memo"},
        }
        review = review_solar_minimum(data, self.source)["supplemental_review"]
        self.assertEqual(review["assessment"], "all_applicable_screens_passed")
        self.assertEqual(review["reported_disposition"]["issues"], [])
        data["supplemental_review"]["other_screens"][0]["result"] = "inconclusive"
        review = review_solar_minimum(data, self.source)["supplemental_review"]
        self.assertEqual(review["assessment"], "study_agreement_indicated")
        self.assertEqual(review["inconclusive_screens"], ["A"])
        self.assertEqual(review["reported_disposition"]["issues"],
                         ["advance_without_study_not_supported_by_selected_screens"])
        data["supplemental_review"]["other_screens"][0]["result"] = "fail"
        review = review_solar_minimum(data, self.source)["supplemental_review"]
        self.assertEqual(review["assessment"], "study_agreement_candidate")
        data["supplemental_review"]["other_screens"][-1]["result"] = "fail"
        self.assertEqual(review_solar_minimum(data, self.source)["supplemental_review"]["assessment"],
                         "study_agreement_indicated")

    def test_missing_screens_and_inconclusive_screen_d_are_not_a_pass(self):
        data = example()
        data["supplemental_review"] = {
            "other_screens": [],
            "reported_disposition": {"value": "advance_without_study", "evidence": "memo"},
        }
        review = review_solar_minimum(data, self.source)["supplemental_review"]
        self.assertEqual(review["assessment"], "screen_review_incomplete")
        self.assertEqual(review["not_reviewed"], list("ABCE"))
        self.assertEqual(review["screen_results"]["D"]["result"], "pass")
        self.assertTrue(review["reported_disposition"]["issues"])
        data["interval_review"]["exclusions_confirmed"] = False
        review = review_solar_minimum(data, self.source)["supplemental_review"]
        self.assertEqual(review["assessment"], "study_agreement_indicated")
        self.assertEqual(review["inconclusive_screens"], ["D"])
        self.assertEqual(review["not_reviewed"], list("ABCE"))

    def test_invalid_or_duplicate_other_screens_are_rejected(self):
        data = example()
        screen = {"screen": "A", "result": "pass", "evidence": "source"}
        data["supplemental_review"] = {"other_screens": [screen, dict(screen)]}
        with self.assertRaisesRegex(InputError, "duplicates another screen"):
            review_solar_minimum(data, self.source)
        data["supplemental_review"]["other_screens"] = [{"screen": "D", "result": "pass", "evidence": "source"}]
        with self.assertRaisesRegex(InputError, "must be A, B, C or E"):
            review_solar_minimum(data, self.source)

    def test_dispatch_protects_workbook(self):
        source = self.source
        data = example()
        data["supplemental_review"] = {"other_screens": []}

        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return source if path == "ami.xlsx" else yaml.safe_dump(data).encode()

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool("review_solar_minimum",
                             {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("Screen D: pass", result)
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["screen_d"]["minimum_load_kw"], 2400)
        self.assertEqual(report["supplemental_review"]["assessment"], "screen_review_incomplete")
        del data["prior_memo"]
        result = asyncio.run(agent.run_tool("review_solar_minimum",
                             {"input_path": "input.yaml", "output_path": "missing-prior.json"}))
        self.assertIn("Screen D: pass", result)
        report = json.loads(session.writes["missing-prior.json"])
        self.assertEqual(report["missing_inputs"], ["prior_memo"])
        self.assertIsNone(report["minimum_differs"])
        result = asyncio.run(agent.run_tool("review_solar_minimum",
                             {"input_path": "input.yaml", "output_path": "./ami.xlsx"}))
        self.assertIn("output_path must differ", result)


if __name__ == "__main__":
    unittest.main()
