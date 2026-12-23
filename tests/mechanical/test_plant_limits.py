"""Tests for partial water and electrical cooling-plant limit comparisons."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.plant_limits import check_cooling_plant_limits
from engineering.mechanical.cooling_towers.york_tower_annual import calculate_york_tower_annual
from harness import Agent
from tests.mechanical.test_york_tower import idf
from tests.mechanical.test_york_tower_annual import example


def simulations(method="LOSS-FACTOR"):
    data = example()
    data["water_balance"] = {
        "method": method,
        "cycles_of_concentration": 3,
        "drift_percent_of_design_flow": 0.1,
        "evidence": "synthetic equipment",
    }
    if method == "SATURATED-EXIT":
        data["water_balance"].update(
            method=method, barometric_pressure_pa=90000, design_air_cfm_per_cell=10000,
        )
    coefficients = idf([10] + [0] * 26)
    annual = calculate_york_tower_annual(data, coefficients)
    day_data = copy.deepcopy(data)
    day_data["expected_hours"] = 24
    day_data["scenarios"] = [day_data["scenarios"][1]]
    day_data["scenarios"][0]["hours"] = 24
    day = calculate_york_tower_annual(day_data, coefficients)
    return annual, day


def request():
    return {
        "annual_report_path": "annual.json",
        "design_day_report_path": "day.json",
        "expected_annual_hours": 8760,
        "evidence": "synthetic scenario basis",
        "limits": {
            "annual_makeup_gal": 900000,
            "peak_day_makeup_gal": 3200,
            "daily_blowdown_gal": 500,
            "peak_coincident_kw": 200,
            "evidence": "synthetic allocation and electrical capacity",
        },
    }


class PlantLimitsTests(unittest.TestCase):
    def test_partial_checks_and_separate_design_day(self):
        annual, day = simulations()
        result = check_cooling_plant_limits(request(), annual, day)
        checks = {item["id"]: item for item in result["checks"]}
        self.assertEqual(result["status"], "partial")
        self.assertTrue(all(item["status"] == "pass" for item in checks.values()))
        self.assertAlmostEqual(checks["annual_makeup_gal"]["value"], 876096)
        self.assertAlmostEqual(checks["peak_day_makeup_gal"]["value"], 3110.4)
        self.assertAlmostEqual(checks["daily_blowdown_gal"]["value"], 460.8)
        self.assertEqual(checks["annual_makeup_gal"]["unit"], "gal/year")
        self.assertEqual(checks["daily_blowdown_gal"]["unit"], "gal/day")
        self.assertEqual(checks["peak_coincident_kw"]["value"], annual["peak_coincident_kw"])
        self.assertAlmostEqual(checks["annual_makeup_gal"]["relative_margin"], (900000 - 876096) / 900000)
        self.assertEqual(result["design_day_scenario_id"], "full")
        self.assertIn("not design approval", result["limitations"])

    def test_equality_passes_and_each_exceedance_fails(self):
        annual, day = simulations()
        data = request()
        values = {
            "annual_makeup_gal": annual["water_balance"]["annual_makeup_gal"],
            "peak_day_makeup_gal": day["water_balance"]["annual_makeup_gal"],
            "daily_blowdown_gal": day["water_balance"]["annual_blowdown_gal"],
            "peak_coincident_kw": annual["peak_coincident_kw"],
        }
        data["limits"].update(values)
        checks = check_cooling_plant_limits(data, annual, day)["checks"]
        self.assertTrue(all(item["status"] == "pass" and item["relative_margin"] == 0 for item in checks))
        for key in values:
            failing = copy.deepcopy(data)
            failing["limits"][key] *= 0.99
            checks = {item["id"]: item for item in check_cooling_plant_limits(failing, annual, day)["checks"]}
            self.assertEqual(checks[key]["status"], "fail")
            self.assertLess(checks[key]["relative_margin"], 0)

    def test_invalid_or_mismatched_reports_are_rejected(self):
        annual, day = simulations()
        for case in ("annual_hours", "day_hours", "multiple_bins", "method", "drift", "model", "day_total"):
            bad_annual, bad_day = copy.deepcopy(annual), copy.deepcopy(day)
            if case == "annual_hours":
                bad_annual["hours"] = 24
            elif case == "day_hours":
                bad_day["hours"] = 23
            elif case == "multiple_bins":
                bad_day["scenarios"].append(copy.deepcopy(bad_day["scenarios"][0]))
            elif case == "method":
                bad_day["water_balance"]["method"] = "SATURATED-EXIT"
            elif case == "drift":
                bad_day["water_balance"]["drift_percent_of_design_flow"] = 0.2
            elif case == "model":
                bad_day["source"]["object_name"] = "different"
            else:
                bad_day["water_balance"]["annual_blowdown_gal"] += 1
            with self.subTest(case=case), self.assertRaises(InputError):
                check_cooling_plant_limits(request(), bad_annual, bad_day)

    def test_missing_limits_preserve_values_and_independent_comparisons(self):
        annual, day = simulations()
        data = request()
        del data["limits"]["annual_makeup_gal"]
        data["limits"]["daily_blowdown_gal"] = None
        report = check_cooling_plant_limits(data, annual, day)
        self.assertEqual(report["missing_inputs"], ["limits.annual_makeup_gal", "limits.daily_blowdown_gal"])
        checks = {item["id"]: item for item in report["checks"]}
        self.assertAlmostEqual(checks["annual_makeup_gal"]["value"], 876096)
        self.assertIsNone(checks["annual_makeup_gal"]["relative_margin"])
        self.assertEqual(checks["annual_makeup_gal"]["status"], "not_evaluated")
        self.assertEqual(checks["peak_day_makeup_gal"]["status"], "pass")
        data["limits"]["annual_makeup_gal"] = 900000
        data["limits"]["daily_blowdown_gal"] = 500
        report = check_cooling_plant_limits(data, annual, day)
        self.assertEqual(report["missing_inputs"], [])
        self.assertTrue(all(item["status"] == "pass" for item in report["checks"]))
        data["limits"]["daily_blowdown_gal"] = -1
        with self.assertRaises(InputError):
            check_cooling_plant_limits(data, annual, day)

    def test_saturated_exit_warnings_and_air_inputs(self):
        annual, day = simulations("SATURATED-EXIT")
        annual["water_balance"]["humidity_fallback_scenarios"] = ["part"]
        result = check_cooling_plant_limits(request(), annual, day)
        self.assertEqual(result["water_warnings"]["annual"]["humidity_fallback_scenarios"], ["part"])
        day["water_balance"]["design_air_cfm_per_cell"] = 10001
        with self.assertRaisesRegex(InputError, "design_air_cfm_per_cell"):
            check_cooling_plant_limits(request(), annual, day)

    def test_harness_dispatch_and_invalid_input_does_not_write(self):
        annual, day = simulations()

        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.data = request()

            async def log(self, _text):
                pass

            async def read_file(self, path):
                if path == "in.yaml":
                    return yaml.safe_dump(self.data).encode()
                return json.dumps({"annual.json": annual, "day.json": day}[path]).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_cooling_plant_limits", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(len(json.loads(session.writes["out.json"])["checks"]), 4)
        session.data["limits"]["annual_makeup_gal"] = None
        message = asyncio.run(Agent(session).run_tool(
            "check_cooling_plant_limits", {"input_path": "in.yaml", "output_path": "partial.json"}
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["partial.json"])["missing_inputs"], ["limits.annual_makeup_gal"])
        session.writes.clear()
        day["hours"] = 23
        message = asyncio.run(Agent(session).run_tool(
            "check_cooling_plant_limits", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})


if __name__ == "__main__":
    unittest.main()
