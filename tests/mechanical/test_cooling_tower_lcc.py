"""Tests for the explicitly supplied cooling-system cash-flow ledger."""

import asyncio
import copy
from decimal import Decimal
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.cooling_tower_lcc import calculate_cooling_tower_lcc
from harness import Agent


def example():
    return {
        "study_years": 2,
        "discount_rate": 0.1,
        "dollar_basis": "nominal",
        "evidence": "economic basis, page 1",
        "alternatives": [{
            "id": "A",
            "evidence": "vendor estimate, page 2",
            "initial_cost_usd": 1000,
            "periods": [{
                "start_year": 1,
                "end_year": 2,
                "electricity_kwh": 100,
                "electricity_usd_per_kwh": 1,
                "water_m3": 2,
                "water_usd_per_m3": 5,
                "maintenance_usd": 0,
                "other_usd": 0,
                "evidence": "operating estimate, page 4",
            }],
            "events": [
                {"year": 2, "kind": "replacement", "amount_usd": 11, "evidence": "estimate, page 5"},
                {"year": 2, "kind": "salvage", "amount_usd": 12.1, "evidence": "estimate, page 6"},
            ],
        }],
    }


class CoolingTowerLccTests(unittest.TestCase):
    def test_present_value_and_end_of_year_events(self):
        result = calculate_cooling_tower_lcc(example())
        alternative = result["alternatives"][0]
        self.assertEqual(result["status"], "partial")
        self.assertEqual(Decimal(alternative["annual_cash_flows"][0]["net_cost_usd"]), Decimal("110"))
        self.assertEqual(Decimal(alternative["annual_cash_flows"][1]["net_cost_usd"]), Decimal("108.9"))
        self.assertEqual(Decimal(alternative["annual_cash_flows"][0]["electricity_kwh"]), Decimal("100"))
        self.assertEqual(Decimal(alternative["annual_cash_flows"][0]["water_usd_per_m3"]), Decimal("5"))
        self.assertEqual(Decimal(alternative["present_value_usd"]), Decimal("1190"))
        self.assertEqual(alternative["annual_cash_flows"][1]["events"][1]["evidence"], "estimate, page 6")

    def test_multiple_periods_and_zero_or_negative_rate(self):
        data = example()
        alternative = data["alternatives"][0]
        alternative["events"] = []
        alternative["periods"][0]["end_year"] = 1
        second = copy.deepcopy(alternative["periods"][0])
        second.update(start_year=2, end_year=2, electricity_usd_per_kwh=2)
        alternative["periods"].append(second)
        data["discount_rate"] = 0
        self.assertEqual(Decimal(calculate_cooling_tower_lcc(data)["alternatives"][0]["present_value_usd"]), Decimal("1320"))
        data["discount_rate"] = -0.5
        self.assertEqual(Decimal(calculate_cooling_tower_lcc(data)["alternatives"][0]["present_value_usd"]), Decimal("2060"))

    def test_alternatives_are_calculated_independently(self):
        data = example()
        second = copy.deepcopy(data["alternatives"][0])
        second.update(id="B", initial_cost_usd=2000)
        data["alternatives"].append(second)
        alternatives = calculate_cooling_tower_lcc(data)["alternatives"]
        self.assertEqual([item["id"] for item in alternatives], ["A", "B"])
        self.assertEqual(Decimal(alternatives[1]["present_value_usd"]), Decimal("2190"))

    def test_25_year_study_uses_all_years_and_terminal_salvage(self):
        data = example()
        data["study_years"] = 25
        data["discount_rate"] = 0.05
        alternative = data["alternatives"][0]
        alternative["periods"][0]["end_year"] = 25
        alternative["events"] = [
            {"year": 25, "kind": "salvage", "amount_usd": 100, "evidence": "estimate"}
        ]
        result = calculate_cooling_tower_lcc(data)["alternatives"][0]
        expected = 1000 + 110 * (1 - 1.05 ** -25) / 0.05 - 100 / 1.05 ** 25
        self.assertEqual(len(result["annual_cash_flows"]), 25)
        self.assertAlmostEqual(float(result["present_value_usd"]), expected, places=7)

    def test_wastewater_and_phased_investment_and_disposal(self):
        data = example()
        alternative = data["alternatives"][0]
        period = alternative["periods"][0]
        period["end_year"] = 1
        second = copy.deepcopy(period)
        second.update(start_year=2, end_year=2)
        alternative["periods"].append(second)
        period.update(wastewater_m3=2, wastewater_usd_per_m3=5.5)
        alternative["events"].extend([
            {"year": 1, "kind": "investment", "amount_usd": 11, "evidence": "estimate"},
            {"year": 1, "kind": "disposal", "amount_usd": 11, "evidence": "estimate"},
        ])
        result = calculate_cooling_tower_lcc(data)["alternatives"][0]
        self.assertEqual(Decimal(result["present_value_usd"]), Decimal("1220"))
        self.assertEqual(Decimal(result["annual_cash_flows"][0]["wastewater_usd"]), Decimal("11"))
        self.assertIsNone(result["annual_cash_flows"][1]["wastewater_usd"])
        self.assertEqual(result["wastewater_not_separately_provided_years"], [2])
        del period["wastewater_usd_per_m3"]
        result = calculate_cooling_tower_lcc(data)
        alternative = result["alternatives"][0]
        self.assertEqual(result["missing_inputs"],
                         ["alternatives[0].periods[0].wastewater_usd_per_m3"])
        self.assertIsNone(alternative["annual_cash_flows"][0]["wastewater_usd"])
        self.assertIsNone(alternative["annual_cash_flows"][0]["net_cost_usd"])
        self.assertEqual(alternative["annual_cash_flows"][0]["known_net_cost_usd"], "132")
        self.assertIsNone(alternative["present_value_usd"])
        self.assertEqual(alternative["wastewater_incomplete_years"], [1])
        self.assertIsNone(alternative["present_value_components_usd"]["wastewater"])

    def test_delayed_service_demand_and_baseline_comparison(self):
        data = example()
        data.update(study_years=3, basic_alternative_id="basic")
        option = data["alternatives"][0]
        construction = option["periods"][0]
        construction.update(
            end_year=1, electricity_kwh=0, water_m3=0,
            peak_demand_kw=0, demand_usd_per_kw_month=2, billing_months=0,
            wastewater_m3=0, wastewater_usd_per_m3=3,
        )
        service = copy.deepcopy(construction)
        service.update(
            start_year=2, end_year=3, electricity_kwh=1000,
            electricity_usd_per_kwh=0.1, water_m3=2, wastewater_m3=1,
            maintenance_usd=7, peak_demand_kw=10, billing_months=12,
        )
        option["periods"].append(service)
        option["events"] = [
            {"year": 2, "kind": "replacement", "amount_usd": 121, "evidence": "estimate"},
            {"year": 3, "kind": "salvage", "amount_usd": 133.1, "evidence": "estimate"},
        ]
        basic = copy.deepcopy(option)
        basic.update(id="basic", initial_cost_usd=1220)
        data["alternatives"].append(basic)
        higher_cost = copy.deepcopy(basic)
        higher_cost.update(id="higher-cost", initial_cost_usd=1320)
        data["alternatives"].append(higher_cost)
        result = calculate_cooling_tower_lcc(data)
        actual = result["alternatives"][0]
        self.assertEqual(Decimal(actual["annual_cash_flows"][0]["net_cost_usd"]), 0)
        self.assertEqual(Decimal(actual["annual_cash_flows"][1]["demand_usd"]), 240)
        self.assertEqual(Decimal(actual["annual_cash_flows"][1]["net_cost_usd"]), 481)
        self.assertAlmostEqual(float(actual["present_value_usd"]), 1000 + 360 / 1.1**2 + 360 / 1.1**3, places=8)
        components = actual["present_value_components_usd"]
        self.assertAlmostEqual(float(components["demand"]), 240 / 1.1**2 + 240 / 1.1**3, places=8)
        self.assertAlmostEqual(float(components["replacement"]), 100, places=8)
        self.assertAlmostEqual(float(components["salvage"]), 100, places=8)
        self.assertAlmostEqual(float(actual["net_savings_usd"]), 220, places=8)
        self.assertEqual(Decimal(result["alternatives"][1]["net_savings_usd"]), 0)
        self.assertAlmostEqual(float(result["alternatives"][2]["net_savings_usd"]), -100, places=8)
        self.assertEqual(actual["demand_not_separately_provided_years"], [])

    def test_invalid_demand_and_baseline_inputs_are_rejected(self):
        data = example()
        period = data["alternatives"][0]["periods"][0]
        self.assertEqual(calculate_cooling_tower_lcc(data)["alternatives"][0]["demand_not_separately_provided_years"], [1, 2])
        period["peak_demand_kw"] = 10
        result = calculate_cooling_tower_lcc(data)
        self.assertEqual(result["missing_inputs"], [
            "alternatives[0].periods[0].billing_months",
            "alternatives[0].periods[0].demand_usd_per_kw_month",
        ])
        self.assertIsNone(result["alternatives"][0]["present_value_usd"])
        self.assertEqual(result["alternatives"][0]["demand_incomplete_years"], [1, 2])
        period.update(demand_usd_per_kw_month=2, billing_months=12)
        period["billing_months"] = None
        result = calculate_cooling_tower_lcc(data)
        self.assertIn("alternatives[0].periods[0].billing_months", result["missing_inputs"])
        for months in (True, 13, -1, 1.5):
            with self.subTest(months=months):
                period["billing_months"] = months
                with self.assertRaisesRegex(InputError, "billing_months"):
                    calculate_cooling_tower_lcc(data)
        period["billing_months"] = 12
        data["basic_alternative_id"] = "missing"
        with self.assertRaisesRegex(InputError, "does not match"):
            calculate_cooling_tower_lcc(data)

    def test_period_gaps_and_overlaps_are_rejected(self):
        data = example()
        data["alternatives"][0]["periods"][0]["end_year"] = 1
        with self.assertRaisesRegex(InputError, "do not cover years: 2"):
            calculate_cooling_tower_lcc(data)
        period = data["alternatives"][0]["periods"][0]
        data["alternatives"][0]["periods"].append(copy.deepcopy(period))
        with self.assertRaisesRegex(InputError, "overlap in year 1"):
            calculate_cooling_tower_lcc(data)

    def test_invalid_rate_event_and_duplicate_alternative_are_rejected(self):
        data = example()
        for rate in (-1, float("nan"), True, 10**400):
            with self.subTest(rate=rate):
                data["discount_rate"] = rate
                with self.assertRaisesRegex(InputError, "discount_rate"):
                    calculate_cooling_tower_lcc(data)
        data = example()
        data["alternatives"][0]["events"][0]["year"] = 3
        with self.assertRaisesRegex(InputError, "events\\[0\\].year"):
            calculate_cooling_tower_lcc(data)
        data = example()
        data["alternatives"].append(copy.deepcopy(data["alternatives"][0]))
        with self.assertRaisesRegex(InputError, "duplicates"):
            calculate_cooling_tower_lcc(data)

    def test_partial_optional_costs_preserve_known_totals_not_savings(self):
        data = example()
        data["basic_alternative_id"] = "A"
        data["alternatives"][0]["periods"][0]["wastewater_m3"] = 3
        data["alternatives"][0]["periods"][0]["peak_demand_kw"] = 10
        data["alternatives"][0]["periods"][0]["demand_usd_per_kw_month"] = 2
        data["alternatives"][0]["periods"][0]["billing_months"] = 12
        second = copy.deepcopy(data["alternatives"][0])
        second["id"] = "B"
        second["periods"][0]["wastewater_m3"] = 2
        data["alternatives"].append(second)
        result = calculate_cooling_tower_lcc(data)
        self.assertEqual(len(result["missing_inputs"]), 2)
        for alternative in result["alternatives"]:
            self.assertIsNone(alternative["present_value_usd"])
            self.assertIsNone(alternative["net_savings_usd"])
            self.assertIsNotNone(alternative["known_present_value_usd"])
        first_flow = result["alternatives"][0]["annual_cash_flows"][0]
        self.assertEqual(first_flow["demand_usd"], "240")
        self.assertIsNone(first_flow["wastewater_usd"])
        self.assertEqual(Decimal(first_flow["known_net_cost_usd"]), Decimal("350"))
        data["alternatives"][0]["periods"][0]["wastewater_usd_per_m3"] = 5
        data["alternatives"][1]["periods"][0]["wastewater_usd_per_m3"] = 5
        complete = calculate_cooling_tower_lcc(data)
        self.assertEqual(complete["missing_inputs"], [])
        self.assertEqual(Decimal(complete["alternatives"][0]["net_savings_usd"]), 0)

    def test_harness_dispatch_and_invalid_input(self):
        class FakeSession:
            def __init__(self):
                self.data = example()
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        agent = Agent(session)
        args = {"input_path": "in.yaml", "output_path": "out.json"}
        message = asyncio.run(agent.run_tool("calculate_cooling_tower_lcc", args))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(Decimal(json.loads(session.writes["out.json"])["alternatives"][0]["present_value_usd"]), Decimal("1190"))
        session.data["alternatives"][0]["periods"] = []
        session.writes.clear()
        message = asyncio.run(agent.run_tool("calculate_cooling_tower_lcc", args))
        self.assertIn("do not cover years", message)
        self.assertEqual(session.writes, {})


if __name__ == "__main__":
    unittest.main()
