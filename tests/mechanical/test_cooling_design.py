"""Focused tests for partial cooling design checks."""

import asyncio
import copy
import itertools
import json
import unittest
from unittest.mock import patch

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.design_checks import check_cooling_design
from harness import Agent
from tests.mechanical.test_york_tower import idf
from tests.mechanical.test_york_tower_annual import coupled_files


def request():
    return {
        "coefficient_path": "tower.idf", "object_name": "Test Tower",
        "chiller_path": "chiller.idf", "chiller_name": "Example", "evidence": "synthetic inputs",
        "chillers_installed": 2, "cells_installed": 4,
        "design_flow_gpm": 400, "nominal_cell_flow_gpm": 100,
        "minimum_cell_flow_gpm": 80, "maximum_cell_flow_gpm": 150,
        "minimum_chiller_flow_gpm": 180, "maximum_chiller_flow_gpm": 220,
        "design_load_tons": 400, "leaving_chilled_water_f": 41,
        "scheduled_supply_f": 60, "minimum_entering_f": 40, "maximum_entering_f": 90,
        "design_wet_bulb_f": 35.6, "failure_wet_bulb_f": 39.2, "small_load_w": 0.001,
        "supports": [
            {"id": str(i), "operating_weight_lb": 1000, "support_area_sqft": 20,
             "allowable_psf": 50, "evidence": "synthetic roof and equipment"}
            for i in range(4)
        ],
    }


class CoolingDesignTests(unittest.TestCase):
    def test_coupled_actual_temperature_and_capacity(self):
        tower, chiller = coupled_files()
        result = check_cooling_design(request(), tower, chiller)
        self.assertEqual(result["status"], "partial")
        for condition in (result["design"], result["one_cell_out"]):
            self.assertEqual(condition["status"], "evaluated")
            self.assertEqual(condition["temperature_status"], "pass")
            self.assertEqual(condition["available_capacity_status"], "pass")
            self.assertLessEqual(abs(condition["residual_f"]), 1e-5)
        failure = result["one_cell_out"]
        self.assertEqual(failure["cells_in_service"], 3)
        self.assertAlmostEqual(failure["per_cell_flow_gpm"], 400 / 3)
        self.assertAlmostEqual(
            failure["available_capacity_tons"],
            2 * failure["chiller"]["available_capacity_w"] * 3.412141633 / 12000,
        )
        self.assertAlmostEqual(failure["maximum_plr_load_tons"] / failure["available_capacity_tons"], 1.2)
        self.assertNotEqual(failure["chiller"]["available_capacity_w"], result["scheduled_chiller"]["available_capacity_w"])
        self.assertAlmostEqual(
            failure["chiller"]["curves"]["capacity"]["inputs"][1],
            (failure["tower"]["supply_f"] - 32) * 5 / 9,
        )
        self.assertEqual(result["structural_relative_margin"], 0)
        self.assertTrue(all(item["status"] == "pass" for item in result["supports"]))

    def test_flow_failures_and_support_overload(self):
        data = request()
        data["maximum_cell_flow_gpm"] = 120
        data["supports"][2]["operating_weight_lb"] = 1001
        tower, chiller = coupled_files()
        result = check_cooling_design(data, tower, chiller)
        self.assertEqual(result["design"]["status"], "evaluated")
        self.assertEqual(result["one_cell_out"]["equipment_flow_status"], "fail")
        self.assertEqual(result["one_cell_out"]["status"], "not_evaluated")
        self.assertNotIn("available_capacity_tons", result["one_cell_out"])
        self.assertEqual(result["supports"][2]["status"], "fail")
        self.assertLess(result["structural_relative_margin"], 0)
        data["maximum_cell_flow_gpm"] = 200
        narrow_tower = tower.replace(b"0.5,\n2,", b"0.5,\n1.2,")
        result = check_cooling_design(data, narrow_tower, chiller)
        self.assertEqual(result["one_cell_out"]["model_flow_status"], "fail")
        self.assertEqual(result["one_cell_out"]["status"], "not_evaluated")

    def test_limit_equality_and_chiller_flow_failure(self):
        tower, chiller = coupled_files()
        data = request()
        data["minimum_chiller_flow_gpm"] = 200
        data["maximum_chiller_flow_gpm"] = 200
        data["maximum_cell_flow_gpm"] = 400 / 3
        result = check_cooling_design(data, tower, chiller)
        checks = {item["id"]: item for item in result["checks"]}
        self.assertEqual(checks["chiller_flow"]["status"], "pass")
        self.assertEqual(result["one_cell_out"]["equipment_flow_status"], "pass")
        data["maximum_chiller_flow_gpm"] = 199
        data["minimum_chiller_flow_gpm"] = 180
        result = check_cooling_design(data, tower, chiller)
        checks = {item["id"]: item for item in result["checks"]}
        self.assertEqual(checks["chiller_flow"]["status"], "fail")

    def test_capacity_and_temperature_failures_and_staging(self):
        tower, chiller = coupled_files()
        data = request()
        data["scheduled_supply_f"] = 45
        data["maximum_entering_f"] = 45
        result = check_cooling_design(data, tower, chiller)
        self.assertEqual(result["design"]["temperature_status"], "fail")
        self.assertEqual(result["one_cell_out"]["temperature_status"], "fail")
        data = request()
        data["design_load_tons"] = 700
        result = check_cooling_design(data, tower, chiller)
        checks = {item["id"]: item for item in result["checks"]}
        self.assertEqual(checks["scheduled_available_capacity"]["status"], "fail")
        self.assertEqual(checks["scheduled_maximum_plr_load"]["status"], "pass")
        data["design_load_tons"] = 800
        result = check_cooling_design(data, tower, chiller)
        checks = {item["id"]: item for item in result["checks"]}
        self.assertEqual(checks["scheduled_maximum_plr_load"]["status"], "fail")
        self.assertEqual(result["design"]["status"], "not_evaluated")
        self.assertIn("maximum PLR", result["design"]["reason"])
        data = request()
        data["minimum_cell_flow_gpm"] = 110
        result = check_cooling_design(data, tower, chiller)
        self.assertEqual(result["design"]["cells_in_service"], 3)

    def test_envelope_and_nonconvergence_are_not_passes(self):
        tower, chiller = coupled_files()
        result = check_cooling_design(request(), idf([0.1] + [0] * 26), chiller)
        self.assertEqual(result["design"]["status"], "not_evaluated")
        self.assertIn("approach", result["design"]["reason"])
        values = itertools.cycle((40, 80))
        with patch(
            "engineering.mechanical.cooling_towers.design_checks._calculate_point",
            side_effect=lambda *args: {"supply_f": next(values)},
        ):
            result = check_cooling_design(request(), tower, chiller)
        self.assertEqual(result["design"]["status"], "not_evaluated")
        self.assertIn("did not converge", result["design"]["reason"])

    def test_invalid_inputs_and_harness_dispatch(self):
        tower, chiller = coupled_files()
        bad = request()
        bad["supports"][0]["support_area_sqft"] = 0
        with self.assertRaises(InputError):
            check_cooling_design(bad, tower, chiller)
        bad = copy.deepcopy(request())
        bad["supports"][1]["id"] = bad["supports"][0]["id"]
        with self.assertRaises(InputError):
            check_cooling_design(bad, tower, chiller)

        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.data = request()

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return {"in.yaml": yaml.safe_dump(self.data).encode(), "tower.idf": tower,
                        "chiller.idf": chiller}[path]

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_cooling_design", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["one_cell_out"]["status"], "evaluated")
        session.data["supports"] = None
        message = asyncio.run(Agent(session).run_tool(
            "check_cooling_design", {"input_path": "in.yaml", "output_path": "partial.json"}
        ))
        self.assertIn("Checker status: partial", message)
        report = json.loads(session.writes["partial.json"])
        self.assertEqual(report["missing_inputs"], ["supports"])
        self.assertEqual(report["structural_status"], "not_evaluated")
        self.assertEqual(report["one_cell_out"]["status"], "evaluated")

    def test_missing_support_data_does_not_block_cooling_checks(self):
        tower, chiller = coupled_files()
        data = request()
        del data["supports"][0]["allowable_psf"]
        data["supports"][1]["operating_weight_lb"] = None
        report = check_cooling_design(data, tower, chiller)
        self.assertEqual(report["missing_inputs"],
                         ["supports[0].allowable_psf", "supports[1].operating_weight_lb"])
        self.assertEqual(report["supports"][0]["pressure_psf"], 50)
        self.assertEqual(report["supports"][0]["status"], "not_evaluated")
        self.assertIsNone(report["supports"][1]["pressure_psf"])
        self.assertEqual(report["supports"][2]["status"], "pass")
        self.assertEqual(report["structural_status"], "not_evaluated")
        self.assertIsNone(report["structural_relative_margin"])
        self.assertEqual(report["design"]["status"], "evaluated")
        data["supports"][0]["allowable_psf"] = 50
        data["supports"][1]["operating_weight_lb"] = 1000
        report = check_cooling_design(data, tower, chiller)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["structural_status"], "evaluated")
        self.assertEqual(report["structural_relative_margin"], 0)
        del data["supports"]
        report = check_cooling_design(data, tower, chiller)
        self.assertEqual(report["missing_inputs"], ["supports"])
        self.assertEqual(report["design"]["status"], "evaluated")
        self.assertEqual(report["structural_status"], "not_evaluated")


if __name__ == "__main__":
    unittest.main()
