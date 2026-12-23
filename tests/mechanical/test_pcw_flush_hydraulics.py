"""Focused tests for partial PCW flushing hydraulics."""

import asyncio
import copy
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.pcw_flushing.hydraulics import check_pcw_flush_hydraulics
from harness import Agent


def example():
    skid = {
        "id": "S1", "evidence": "synthetic pump curve",
        "curve": [{"flow_gpm": 0, "head_ft": 200}, {"flow_gpm": 1000, "head_ft": 100}],
        "hose": {"inside_diameter_in": 8, "length_ft": 300, "equivalent_ld": 0,
                 "roughness_ft": 0.0008, "evidence": "synthetic hose"},
        "strainer": {"rated_flow_gpm": 600, "rated_head_ft": 11, "evidence": "synthetic strainer"},
    }
    return {
        "circuit_id": "C1", "circuit_evidence": "reviewed synthetic drawing",
        "flow_gpm": 1000, "minimum_velocity_fps": 2, "criteria_evidence": "synthetic standard",
        "viscosity_ft2_s": 1.08e-5, "static_lift_ft": 25, "static_lift_evidence": "synthetic isometric",
        "lines": [
            {"id": "main", "inside_diameter_in": 10, "length_per_leg_ft": 100,
             "parallel_legs": 1, "equivalent_ld": 20, "roughness_ft": 0.00015,
             "evidence": "synthetic schedule row"},
            {"id": "branches", "inside_diameter_in": 4, "length_per_leg_ft": 100,
             "parallel_legs": 4, "equivalent_ld": 30, "roughness_ft": 0.00015,
             "evidence": "synthetic schedule row"},
        ],
        "components": [
            {"id": "tank", "volume_gal": 300, "bypassed": False, "rated_flow_gpm": 500,
             "rated_head_ft": 5, "max_head_ft": 30, "evidence": "synthetic equipment schedule"},
            {"id": "hx", "volume_gal": 200, "bypassed": True, "evidence": "synthetic bypass"},
        ],
        "skids": [skid, dict(copy.deepcopy(skid), id="S2")],
    }


class FlushHydraulicsTests(unittest.TestCase):
    def test_equal_legs_head_and_volumes(self):
        report = check_pcw_flush_hydraulics(example())
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["hydraulic_screen"], "pass")
        self.assertEqual(report["governing_line"], "main")
        self.assertEqual(report["lines"][1]["flow_per_leg_gpm"], 250)
        main, branch = report["lines"]
        gallon_ft3 = 231 / 1728
        expected_velocity = 1000 * gallon_ft3 / 60 / (math.pi * (10 / 12) ** 2 / 4)
        self.assertAlmostEqual(main["velocity_fps"], expected_velocity)
        self.assertAlmostEqual(main["head_ft"], main["darcy_friction_factor"]
                               * (100 / (10 / 12) + 20) * expected_velocity ** 2 / (2 * 32.174))
        volume = (math.pi * (10 / 12) ** 2 / 4 * 100
                  + 4 * math.pi * (4 / 12) ** 2 / 4 * 100) / gallon_ft3
        self.assertAlmostEqual(report["pipe_volume_gal"], volume)
        self.assertAlmostEqual(report["flush_volume_gal"], volume + 300)
        self.assertAlmostEqual(report["system_volume_gal"], volume + 500)
        self.assertAlmostEqual(report["common_head_ft"], 25 + main["head_ft"] + 20)
        self.assertGreater(branch["head_ft"], 0)
        for skid in report["skids"]:
            self.assertEqual(skid["flow_gpm"], 500)
            self.assertEqual(skid["available_head_ft"], 150)
            self.assertAlmostEqual(skid["strainer_head_ft"], 11 * (500 / 600) ** 2)
            self.assertAlmostEqual(skid["required_head_ft"],
                                   report["common_head_ft"] + skid["hose"]["head_ft"] + skid["strainer_head_ft"])
        self.assertAlmostEqual(report["minimum_flow_for_velocity_gpm"],
                               2 * math.pi * (10 / 12) ** 2 / 4 * 60 / gallon_ft3)

    def test_colebrook_residual_and_laminar_relation(self):
        data = example()
        line = check_pcw_flush_hydraulics(data)["lines"][0]
        f, re = line["darcy_friction_factor"], line["reynolds"]
        residual = 1 / math.sqrt(f) + 2 * math.log10(
            (0.00015 / (10 / 12)) / 3.7 + 2.51 / (re * math.sqrt(f)))
        self.assertAlmostEqual(residual, 0, places=10)
        data["flow_gpm"] = 1
        line = check_pcw_flush_hydraulics(data)["lines"][0]
        self.assertLess(line["reynolds"], 2000)
        self.assertAlmostEqual(line["darcy_friction_factor"], 64 / line["reynolds"])

    def test_failure_and_no_curve_extrapolation(self):
        data = example()
        data["minimum_velocity_fps"] = 20
        self.assertEqual(check_pcw_flush_hydraulics(data)["hydraulic_screen"], "fail")
        data = example()
        data["components"][0]["max_head_ft"] = 19
        self.assertEqual(check_pcw_flush_hydraulics(data)["components"][0]["head_check"], "fail")
        data = example()
        for skid in data["skids"]:
            skid["curve"][-1]["flow_gpm"] = 400
        report = check_pcw_flush_hydraulics(data)
        self.assertEqual(report["hydraulic_screen"], "inconclusive")
        self.assertIsNone(report["skids"][0]["available_head_ft"])
        data = example()
        for skid in data["skids"]:
            skid["curve"][0]["head_ft"] = 1
            skid["curve"][1]["head_ft"] = 1
        self.assertEqual(check_pcw_flush_hydraulics(data)["hydraulic_screen"], "fail")

    def test_missing_source_references_preserve_calculations_but_withhold_pass(self):
        data = example()
        del data["circuit_evidence"]
        data["lines"][0]["evidence"] = None
        data["skids"][0]["hose"].pop("evidence")
        report = check_pcw_flush_hydraulics(data)
        self.assertEqual(report["calculation_screen"], "pass")
        self.assertEqual(report["hydraulic_screen"], "inconclusive")
        self.assertEqual(report["missing_inputs"], [
            "input.circuit_evidence", "lines[0].evidence", "skids[0].hose.evidence",
        ])
        self.assertIsNone(report["circuit_evidence"])
        self.assertIsNone(report["lines"][0]["evidence"])
        self.assertGreater(report["lines"][0]["velocity_fps"], 0)
        data["minimum_velocity_fps"] = 20
        report = check_pcw_flush_hydraulics(data)
        self.assertEqual(report["calculation_screen"], "fail")
        self.assertEqual(report["hydraulic_screen"], "fail")

    def test_pump_curve_endpoints(self):
        data = example()
        data["skids"][0]["curve"] = [
            {"flow_gpm": 500, "head_ft": 180}, {"flow_gpm": 800, "head_ft": 130}]
        data["skids"][1]["curve"] = [
            {"flow_gpm": 0, "head_ft": 200}, {"flow_gpm": 500, "head_ft": 150}]
        report = check_pcw_flush_hydraulics(data)
        self.assertEqual([skid["available_head_ft"] for skid in report["skids"]], [180, 150])

    def test_invalid_input_is_rejected(self):
        data = example()
        data["lines"][1]["id"] = "MAIN"
        with self.assertRaisesRegex(InputError, "duplicates another line"):
            check_pcw_flush_hydraulics(data)
        data = example()
        data["lines"][0]["parallel_legs"] = True
        with self.assertRaisesRegex(InputError, "must be an integer"):
            check_pcw_flush_hydraulics(data)
        data = example()
        data["skids"][0]["curve"][1]["flow_gpm"] = 0
        with self.assertRaisesRegex(InputError, "strictly increasing"):
            check_pcw_flush_hydraulics(data)

    def test_harness_dispatch(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "check_pcw_flush_hydraulics", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Hydraulic screen: pass", result)
        self.assertEqual(json.loads(session.writes["out.json"])["governing_line"], "main")
        result = asyncio.run(Agent(session).run_tool(
            "check_pcw_flush_hydraulics", {"input_path": "in.yaml", "output_path": "./in.yaml"},
        ))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
