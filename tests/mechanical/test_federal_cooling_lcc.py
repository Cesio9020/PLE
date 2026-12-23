"""Tests for pricing annual cooling scenarios with federal factors."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.federal_cooling_lcc import calculate_federal_cooling_lcc
from engineering.mechanical.cooling_towers.york_tower_annual import calculate_york_tower_annual
from harness import Agent
from tests.mechanical.test_federal_factor_report import request as factor_request, workbook_bytes
from tests.mechanical.test_york_tower import idf
from tests.mechanical.test_york_tower_annual import example as annual_request


def inputs():
    factors = factor_request()
    del factors["single_cost_years"]
    return {
        "evidence": "economic criteria",
        "annual_hours": 8760,
        "water_method": "SATURATED-EXIT",
        "water_method_evidence": "synthetic criteria",
        "factor_request": factors,
        "tariff": {
            "evidence": "tariff and treatment agreement",
            "electricity_usd_per_kwh": 0.1,
            "demand_usd_per_kw_month": 2,
            "billing_months": 12,
            "makeup_usd_per_1000_gal": 1.94,
            "blowdown_usd_per_1000_gal": 3.2,
            "treatment_usd_per_1000_gal": 0.42,
        },
        "basic_alternative_id": "basic",
        "alternatives": [
            {
                "id": "basic", "evidence": "basic design pricing", "annual_report_path": "basic.json",
                "initial_cost_usd": 1000, "annual_maintenance_usd": 100,
                "events": [
                    {"year": 2, "kind": "replacement", "amount_usd": 200, "evidence": "replacement"},
                    {"year": 3, "kind": "salvage", "amount_usd": 50, "evidence": "remaining life"},
                ],
            },
            {
                "id": "option", "evidence": "alternative pricing", "annual_report_path": "option.json",
                "initial_cost_usd": 900, "annual_maintenance_usd": 100, "events": [],
            },
        ],
    }


def reports():
    data = annual_request()
    data["water_balance"] = {
        "method": "SATURATED-EXIT", "cycles_of_concentration": 3,
        "drift_percent_of_design_flow": 0.1, "barometric_pressure_pa": 90000,
        "design_air_cfm_per_cell": 10000, "evidence": "synthetic input sources",
    }
    report = calculate_york_tower_annual(data, idf([10] + [0] * 26))
    return {"basic.json": report, "option.json": copy.deepcopy(report)}


class FederalCoolingLccTests(unittest.TestCase):
    def test_prices_explicitly_selected_loss_factor_without_assuming_project_method(self):
        data = inputs()
        data["water_method"] = "LOSS-FACTOR"
        data["water_method_evidence"] = "synthetic criteria"
        request = annual_request()
        request["water_balance"] = {
            "method": "LOSS-FACTOR", "cycles_of_concentration": 3,
            "drift_percent_of_design_flow": 0.1, "evidence": "synthetic water inputs",
        }
        annual = calculate_york_tower_annual(request, idf([10] + [0] * 26))
        report = calculate_federal_cooling_lcc(
            data, workbook_bytes(), {"basic.json": annual, "option.json": copy.deepcopy(annual)},
        )
        self.assertEqual(report["water_method"], "LOSS-FACTOR")
        self.assertEqual(report["alternatives"][0]["water_limitations"],
                         annual["water_balance"]["limitations"])

    def test_integrated_tariffs_factors_and_net_savings(self):
        source = reports()
        report = calculate_federal_cooling_lcc(inputs(), workbook_bytes(), source)
        basic, option = report["alternatives"]
        simulation = source["basic.json"]
        water = simulation["water_balance"]
        energy_cost = simulation["annual_plant_kwh"] * 0.1
        demand_cost = simulation["peak_coincident_kw"] * 2 * 12
        makeup_cost = water["annual_makeup_gal"] / 1000 * 1.94
        blowdown_cost = water["annual_blowdown_gal"] / 1000 * 3.2
        treatment_cost = water["annual_makeup_gal"] / 1000 * 0.42
        water_ratio = (1.041 / 1.012) / 1.037
        water_factor = water_ratio**2 + water_ratio**3
        nonfuel_factor = 1 / 1.037**2 + 1 / 1.037**3
        events = 200 / 1.037**2 - 50 / 1.037**3
        expected = (
            1000 + (energy_cost + demand_cost) * 1.5
            + (makeup_cost + blowdown_cost) * water_factor
            + (treatment_cost + 100) * nonfuel_factor + events
        )
        self.assertAlmostEqual(float(basic["present_value_usd"]), expected)
        self.assertAlmostEqual(float(basic["annual_costs_usd"]["electricity_demand"]), demand_cost)
        self.assertAlmostEqual(float(basic["annual_costs_usd"]["treatment"]), treatment_cost)
        self.assertAlmostEqual(float(option["net_savings_usd"]), 100 + events)
        self.assertEqual(float(basic["net_savings_usd"]), 0)
        self.assertEqual(report["factor_report"]["start_year"], 2)
        self.assertEqual([event["year"] for event in basic["events"]], [2, 3])
        self.assertEqual(basic["water_warnings"]["humidity_fallback_scenarios"], [])

    def test_upstream_water_warnings_are_preserved(self):
        source = reports()
        source["option.json"]["water_balance"]["unattainable_target_scenarios"] = ["full"]
        report = calculate_federal_cooling_lcc(inputs(), workbook_bytes(), source)
        self.assertEqual(report["alternatives"][1]["water_warnings"]["unattainable_target_scenarios"], ["full"])
        self.assertEqual(report["status"], "partial")

    def test_missing_annual_reports_preserve_other_costs_without_inventing_savings(self):
        data, source = inputs(), reports()
        data["alternatives"][0]["annual_report_path"] = None
        data["alternatives"][0]["annual_report_missing_reason"] = "reference simulation unresolved"
        report = calculate_federal_cooling_lcc(data, workbook_bytes(), source)
        basic, option = report["alternatives"]
        self.assertEqual(basic["cost_calculation"], "not_evaluated")
        self.assertEqual(basic["missing_inputs"], ["annual_report_path"])
        self.assertEqual(basic["reason"], "reference simulation unresolved")
        self.assertIsNone(basic["present_value_usd"])
        self.assertEqual(option["cost_calculation"], "calculated")
        self.assertIsNotNone(option["present_value_usd"])
        self.assertTrue(all(row["net_savings_calculation"] == "not_evaluated"
                            and row["net_savings_usd"] is None for row in (basic, option)))
        self.assertEqual(option["net_savings_missing_inputs"],
                         [{"alternative_id": "basic", "field": "annual_report_path"}])
        data["alternatives"][0]["annual_report_path"] = "basic.json"
        del data["alternatives"][0]["annual_report_missing_reason"]
        completed = calculate_federal_cooling_lcc(data, workbook_bytes(), source)["alternatives"]
        self.assertTrue(all(row["cost_calculation"] == "calculated"
                            and row["net_savings_calculation"] == "calculated" for row in completed))

        data, source = inputs(), reports()
        del data["alternatives"][1]["annual_report_path"]
        basic, option = calculate_federal_cooling_lcc(data, workbook_bytes(), source)["alternatives"]
        self.assertEqual(float(basic["net_savings_usd"]), 0)
        self.assertEqual(option["cost_calculation"], "not_evaluated")
        self.assertIsNone(option["net_savings_usd"])
        self.assertEqual(option["net_savings_missing_inputs"],
                         [{"alternative_id": "option", "field": "annual_report_path"}])
        data["alternatives"][1]["annual_report_path"] = "unavailable.json"
        with self.assertRaisesRegex(InputError, "annual report was not supplied"):
            calculate_federal_cooling_lcc(data, workbook_bytes(), source)

    def test_rejects_wrong_water_method_hours_events_and_baseline(self):
        data, source = inputs(), reports()
        for scenario in ("method", "hours", "warnings", "event", "baseline"):
            bad_data, bad_source = copy.deepcopy(data), copy.deepcopy(source)
            if scenario == "method":
                bad_source["basic.json"]["water_balance"]["method"] = "LOSS-FACTOR"
            elif scenario == "hours":
                bad_source["basic.json"]["hours"] = 8000
            elif scenario == "warnings":
                del bad_source["basic.json"]["water_balance"]["humidity_fallback_scenarios"]
            elif scenario == "event":
                bad_data["alternatives"][0]["events"][0]["year"] = 4
            else:
                bad_data["basic_alternative_id"] = "missing"
            with self.subTest(scenario=scenario), self.assertRaises(InputError):
                calculate_federal_cooling_lcc(bad_data, workbook_bytes(), bad_source)

    def test_harness_dispatch_and_invalid_input_does_not_write(self):
        data, source = inputs(), reports()

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                if path == "in.yaml":
                    return yaml.safe_dump(data).encode()
                if path == "tables.xlsx":
                    return workbook_bytes()
                return json.dumps(source[path]).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "calculate_federal_cooling_lcc", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["basic_alternative_id"], "basic")
        session.writes.clear()
        source["option.json"]["water_balance"]["method"] = "LOSS-FACTOR"
        message = asyncio.run(Agent(session).run_tool(
            "calculate_federal_cooling_lcc", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})

    def test_harness_dispatch_runs_available_alternative_and_protects_sources(self):
        data, source = inputs(), reports()
        data["alternatives"][0]["annual_report_path"] = None

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                if path == "in.yaml":
                    return yaml.safe_dump(data).encode()
                if path == "tables.xlsx":
                    return workbook_bytes()
                return json.dumps(source[path]).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "calculate_federal_cooling_lcc", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", result)
        basic, option = json.loads(session.writes["out.json"])["alternatives"]
        self.assertEqual(basic["cost_calculation"], "not_evaluated")
        self.assertEqual(option["cost_calculation"], "calculated")
        for path in ("./in.yaml", "./tables.xlsx", "./option.json"):
            result = asyncio.run(agent.run_tool(
                "calculate_federal_cooling_lcc", {"input_path": "in.yaml", "output_path": path}
            ))
            self.assertIn("output_path must differ", result)
            self.assertNotIn(path, session.writes)


if __name__ == "__main__":
    unittest.main()
