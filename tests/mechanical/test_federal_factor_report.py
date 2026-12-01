"""Tests for factor reporting and tool dispatch."""

import asyncio
from io import BytesIO
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.common.economics.federal_factor_report import calculate_federal_factor_report
from harness import Agent
from tests.mechanical.test_federal_present_value import _synthetic_workbook


def request():
    return {
        "workbook_path": "tables.xlsx",
        "evidence": "selected DOE data release",
        "start_year": 2,
        "end_year": 3,
        "energy_selectors": {
            "release_year": 2099, "case": "case-a", "region": "Region X",
            "division": "Division X", "sector": "Sector X", "fuel_type": "Fuel X",
        },
        "water_nominal_escalation_rate": 0.041,
        "single_cost_years": [2, 3],
    }


def workbook_bytes():
    output = BytesIO()
    workbook = _synthetic_workbook()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


class FederalFactorReportTests(unittest.TestCase):
    def test_report_and_invalid_interval(self):
        data = request()
        result = calculate_federal_factor_report(data, workbook_bytes())
        self.assertAlmostEqual(result["energy_factor"], 1.5)
        self.assertAlmostEqual(result["nonfuel_factor"], 1 / 1.037**2 + 1 / 1.037**3)
        water_rate = 1.041 / 1.012 - 1
        self.assertAlmostEqual(result["water_real_escalation_rate"], water_rate)
        self.assertAlmostEqual(
            result["water_factor"], sum(((1 + water_rate) / 1.037) ** year for year in (2, 3))
        )
        self.assertAlmostEqual(result["single_cost_factors"][0]["factor"], 1 / 1.037**2)
        data["start_year"] = 0
        with self.assertRaisesRegex(InputError, "start_year"):
            calculate_federal_factor_report(data, b"")

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(request()).encode() if path == "in.yaml" else workbook_bytes()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "calculate_federal_factors", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", message)
        report = json.loads(session.writes["out.json"])
        self.assertAlmostEqual(report["energy_factor"], 1.5)
        self.assertEqual(report["source"]["workbook_path"], "tables.xlsx")

    def test_bad_workbook_does_not_write_report(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(request()).encode() if path == "in.yaml" else b"not a workbook"

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "calculate_federal_factors", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})


if __name__ == "__main__":
    unittest.main()
