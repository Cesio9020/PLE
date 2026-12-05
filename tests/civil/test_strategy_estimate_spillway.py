"""Focused tests for civil strategy, estimate and spillway screens."""

import asyncio
import copy
import json
import math
import unittest

import yaml

from engineering.civil.estimate_review import review_estimate
from engineering.civil.geotechnical.layered_settlement import review_layered_settlement
from engineering.civil.spillway_review import review_spillway
from engineering.common.validation import InputError
from harness import Agent


def settlement_input():
    return {
        "basis_evidence": "synthetic",
        "minimum_depth_ft": 2,
        "width_depth_factor": 1,
        "step_ft": 1,
        "settlement_limit_in": 1,
        "angular_distortion_limit": 0.002,
        "footings": [
            {"id": "F1", "width_ft": 2, "length_ft": 4, "net_service_load_kip": 100,
             "evidence": "synthetic", "layers": [
                 {"bottom_depth_ft": 1.5, "modulus_ksf": 100, "evidence": "synthetic"},
                 {"bottom_depth_ft": 2, "modulus_ksf": 200, "evidence": "synthetic"}]},
            {"id": "F2", "width_ft": 2, "length_ft": 4, "net_service_load_kip": 0,
             "evidence": "synthetic", "layers": [
                 {"bottom_depth_ft": 2, "modulus_ksf": 100, "evidence": "synthetic"}]},
        ],
        "pairs": [{"first": "F1", "second": "F2", "spacing_ft": 10, "evidence": "synthetic"}],
    }


def estimate_input():
    return {
        "basis_evidence": "synthetic",
        "extension_rounding": "cent",
        "rows": [
            {"id": "pipe", "unit": "ft", "original_quantity": 90, "original_unit_price": 10,
             "original_amount": 900, "planned_quantity": 100.2, "quantity_rounding": "ceil_ft",
             "price_mode": "unit_rate", "scheduled_unit_price": 12,
             "plan_evidence": "sheet C-1", "price_evidence": "schedule"},
            {"id": "allowance", "unit": "each", "original_quantity": 1, "original_unit_price": None,
             "original_amount": 350, "planned_quantity": None, "quantity_rounding": "none",
             "price_mode": "actual", "scheduled_unit_price": None,
             "plan_evidence": "undimensioned", "price_evidence": "schedule Actual"},
        ],
        "bond": {"other_sections_total": 5000, "multiplier": 1.1, "rounding_increment": 1000,
                 "rounding": "up", "evidence": "synthetic"},
    }


def spillway_input():
    return {"basis_evidence": "synthetic", "crest_elevation_ft": 100, "berm_elevation_ft": 102,
            "crest_length_ft": 20, "weir_coefficient": 3, "required_freeboard_ft": 1,
            "routed_wsel_ft": 101, "design_flow_cfs": 60}


class StrategyEstimateSpillwayTests(unittest.TestCase):
    def test_layer_boundaries_and_pair(self):
        result = review_layered_settlement(settlement_input())
        expected = 12 * (100 / (2.5 * 4.5) / 100 +
                         100 / (3.5 * 5.5) / 200)
        self.assertAlmostEqual(result["footings"][0]["settlement_in"], expected)
        self.assertAlmostEqual(result["pairs"][0]["angular_distortion"], expected / 120)
        self.assertEqual(result["pairs"][0]["comparison"], "exceeds_supplied_limit")

    def test_incomplete_profile_and_invalid_settlement(self):
        data = settlement_input()
        data["footings"][0]["layers"].pop()
        result = review_layered_settlement(data)
        self.assertIsNone(result["footings"][0]["settlement_in"])
        self.assertEqual(result["pairs"][0]["comparison"], "inconclusive")
        for field, value in (("step_ft", 0), ("minimum_depth_ft", float("inf"))):
            data = settlement_input()
            data[field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                review_layered_settlement(data)
        data = settlement_input()
        data["pairs"][0]["second"] = "missing"
        with self.assertRaises(InputError):
            review_layered_settlement(data)

    def test_uniform_square_converges_to_integral(self):
        data = settlement_input()
        data.update(minimum_depth_ft=4, step_ft=0.001, pairs=[])
        data["footings"] = [data["footings"][0]]
        footing = data["footings"][0]
        footing["length_ft"] = 2
        footing["layers"] = [{"bottom_depth_ft": 4, "modulus_ksf": 100, "evidence": "synthetic"}]
        result = review_layered_settlement(data)
        analytic = 12 * (100 / 100) * (1 / 2 - 1 / 6)
        self.assertAlmostEqual(result["footings"][0]["settlement_in"], analytic, delta=2e-7)

    def test_tiny_depth_still_integrates(self):
        data = settlement_input()
        data.update(minimum_depth_ft=1e-300, width_depth_factor=1e-300, step_ft=1e100, pairs=[])
        data["footings"] = [data["footings"][0]]
        footing = data["footings"][0]
        footing.update(width_ft=1, length_ft=1, net_service_load_kip=1,
                       layers=[{"bottom_depth_ft": 1e-300, "modulus_ksf": 1, "evidence": "synthetic"}])
        self.assertGreater(review_layered_settlement(data)["footings"][0]["settlement_in"], 0)

    def test_estimate_rounding_actual_and_bond(self):
        result = review_estimate(estimate_input())
        self.assertEqual(result["rows"][0]["reconciled_quantity"], "101")
        self.assertEqual(result["rows"][0]["amount_change"], "312.00")
        self.assertEqual(result["rows"][1]["reconciled_amount"], "350.0")
        self.assertEqual(result["reconciled_subtotal"], "1562.00")
        self.assertEqual(result["bond"]["rounded"], "8000.0")
        self.assertFalse(result["rows"][1]["schedule_flag"])

    def test_unmatched_and_new_missing_price(self):
        data = estimate_input()
        data["rows"][1]["price_mode"] = "unmatched"
        result = review_estimate(data)
        self.assertTrue(result["rows"][1]["schedule_flag"])
        self.assertEqual(result["reconciled_subtotal"], "1562.00")
        row = copy.deepcopy(data["rows"][1])
        row.update(id="new", original_quantity=None, original_amount=None, planned_quantity=1)
        data["rows"].append(row)
        result = review_estimate(data)
        self.assertTrue(result["rows"][2]["unresolved"])
        self.assertIsNone(result["reconciled_subtotal"])
        self.assertIsNone(result["bond"]["rounded"])

    def test_estimate_rejects_bad_price_or_quantity_mode(self):
        data = estimate_input()
        data["rows"][0]["scheduled_unit_price"] = None
        with self.assertRaises(InputError):
            review_estimate(data)
        data = estimate_input()
        data["rows"][0]["unit"] = "each"
        with self.assertRaises(InputError):
            review_estimate(data)

    def test_estimate_dollar_extension_and_lf(self):
        data = estimate_input()
        data["extension_rounding"] = "dollar"
        data["rows"][0]["unit"] = "LF"
        data["rows"][0]["scheduled_unit_price"] = 12.255
        result = review_estimate(data)
        self.assertEqual(result["rows"][0]["reconciled_amount"], "1238")

    def test_spillway_stage_boundary_and_missing(self):
        result = review_spillway(spillway_input())
        self.assertEqual(result["conditional_weir_capacity_cfs"], 60)
        self.assertEqual(result["freeboard_comparison"], "meets_supplied_freeboard")
        self.assertEqual(result["flow_comparison"], "meets_supplied_flow_at_stage")
        data = spillway_input()
        data.update(crest_elevation_ft=2858.5, berm_elevation_ft=2859.2,
                    routed_wsel_ft=2858.2, required_freeboard_ft=1)
        self.assertEqual(review_spillway(data)["freeboard_comparison"], "meets_supplied_freeboard")
        data = spillway_input()
        data["routed_wsel_ft"] = math.nextafter(101, math.inf)
        self.assertEqual(review_spillway(data)["freeboard_comparison"], "below_supplied_freeboard")
        data["routed_wsel_ft"] = None
        data["berm_elevation_ft"] = 100.7
        result = review_spillway(data)
        self.assertFalse(result["positive_flow_freeboard_possible"])
        self.assertEqual(result["freeboard_comparison"], "inconclusive_no_routed_stage")
        self.assertIsNone(result["conditional_weir_capacity_cfs"])

    def test_spillway_invalid(self):
        for field, value in (("crest_length_ft", 0), ("berm_elevation_ft", 99),
                             ("weir_coefficient", float("nan"))):
            data = spillway_input()
            data[field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                review_spillway(data)

    def test_dispatch_and_protection_for_all_tools(self):
        class Session:
            workdir = "/work"

            def __init__(self, data):
                self.data = data
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        for name, data in (("review_layered_settlement", settlement_input()),
                           ("review_estimate", estimate_input()), ("review_spillway", spillway_input())):
            with self.subTest(name=name):
                session = Session(data)
                agent = Agent(session)
                result = asyncio.run(agent.run_tool(name, {"input_path": "in.yaml", "output_path": "out.json"}))
                self.assertIn("Partial review", result)
                self.assertEqual(json.loads(session.writes["out.json"])["status"], "partial")
                result = asyncio.run(agent.run_tool(name, {"input_path": "in.yaml", "output_path": "./in.yaml"}))
                self.assertIn("must differ", result)


if __name__ == "__main__":
    unittest.main()
