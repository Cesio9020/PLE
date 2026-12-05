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

    def test_unconfirmed_exclusions_and_wrong_window_are_not_final_results(self):
        data = example()
        data["interval_review"]["exclusions_confirmed"] = False
        self.assertEqual(review_solar_minimum(data, self.source)["prior_memo_action"], "recompute_review_required")
        data["interval_review"]["cadence_minutes"] = 60
        with self.assertRaisesRegex(InputError, "15 minutes"):
            review_solar_minimum(data, self.source)
        data = example()
        data["interval_review"]["period_end_exclusive"] = "2025-06-01T00:00:00"
        with self.assertRaisesRegex(InputError, "review month"):
            review_solar_minimum(data, self.source)

    def test_dispatch_protects_workbook(self):
        source = self.source

        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return source if path == "ami.xlsx" else yaml.safe_dump(example()).encode()

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool("review_solar_minimum",
                             {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("Screen D: pass", result)
        self.assertEqual(json.loads(session.writes["out.json"])["screen_d"]["minimum_load_kw"], 2400)
        result = asyncio.run(agent.run_tool("review_solar_minimum",
                             {"input_path": "input.yaml", "output_path": "./ami.xlsx"}))
        self.assertIn("output_path must differ", result)


if __name__ == "__main__":
    unittest.main()
