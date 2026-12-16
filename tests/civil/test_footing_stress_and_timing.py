"""Tests for partial footing stress and staged consolidation screens."""

import asyncio
import copy
import json
import math
import unittest

from scipy.integrate import dblquad
import yaml

from engineering.civil.geotechnical.footing_stress import review_footing_stress
from engineering.civil.geotechnical.staged_consolidation import review_staged_consolidation
from engineering.common.validation import InputError
from harness import Agent


def stress_input():
    return {
        "basis_evidence": "synthetic half-space model",
        "footing_schedule_evidence": "synthetic footing plan",
        "load_basis": "design service net",
        "load_basis_evidence": "synthetic load schedule",
        "required_footing_ids": ["F1", "F2"],
        "footings": [
            {"id": "F1", "center_x_ft": 0, "center_y_ft": 0,
             "width_ft": 10, "length_ft": 8, "net_pressure_psf": 3000,
             "evidence": "synthetic schedule"},
            {"id": "F2", "center_x_ft": 20, "center_y_ft": 0,
             "width_ft": 8, "length_ft": 10, "net_pressure_psf": 2500,
             "evidence": "synthetic schedule"},
        ],
        "points": [
            {"id": "beneath F1", "x_ft": 0, "y_ft": 0,
             "depth_below_base_ft": 12, "evidence": "synthetic point"},
            {"id": "between", "x_ft": 10, "y_ft": 0,
             "depth_below_base_ft": 12, "evidence": "synthetic point"},
        ],
    }


def timing_input():
    return {
        "model_evidence": "synthetic constant linear model",
        "layer_thickness_m": 2,
        "coefficient_of_consolidation_m2_per_day": 0.00848,
        "soil_evidence": "synthetic soil values",
        "drainage": "double",
        "drainage_evidence": "synthetic boundary",
        "history_basis": "design_scenario",
        "history_evidence": "synthetic schedule",
        "history_complete": True,
        "required_stage_ids": ["S1", "S2"],
        "stages": [
            {"id": "S1", "date": "2025-01-01", "stress_increase_kpa": 10,
             "stress_evidence": "synthetic", "ultimate_primary_increment_mm": 10,
             "increment_evidence": "synthetic"},
            {"id": "S2", "date": "2025-02-20", "stress_increase_kpa": 4,
             "stress_evidence": "synthetic", "ultimate_primary_increment_mm": 4,
             "increment_evidence": "synthetic"},
        ],
        "assessment_dates": ["2025-01-01", "2025-04-11"],
    }


class FootingStressTests(unittest.TestCase):
    def test_rectangles_match_independent_point_load_integration(self):
        data = stress_input()
        report = review_footing_stress(data)
        for point, calculated in zip(data["points"], report["points"]):
            expected = []
            for footing in data["footings"]:
                z = point["depth_below_base_ft"]
                def kernel(y, x):
                    r2 = (x - point["x_ft"])**2 + (y - point["y_ft"])**2 + z*z
                    return footing["net_pressure_psf"] * 3*z**3 / (2*math.pi*r2**2.5)
                expected.append(dblquad(
                    kernel,
                    footing["center_x_ft"] - footing["width_ft"] / 2,
                    footing["center_x_ft"] + footing["width_ft"] / 2,
                    footing["center_y_ft"] - footing["length_ft"] / 2,
                    footing["center_y_ft"] + footing["length_ft"] / 2,
                )[0])
            self.assertAlmostEqual(calculated["total_stress_psf"], sum(expected), places=8)
            for actual, value in zip(calculated["contributions"], expected):
                self.assertAlmostEqual(actual["stress_psf"], value, places=8)
        self.assertEqual(report["status"], "partial")

    def test_missing_footing_has_no_total(self):
        data = stress_input()
        data["footings"].pop()
        report = review_footing_stress(data)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["missing_footing_ids"], ["F2"])
        self.assertIsNone(report["points"][0]["total_stress_psf"])
        self.assertEqual(len(report["points"][0]["contributions"]), 1)

    def test_explicit_zero_pressure_is_a_valid_supplied_load(self):
        data = stress_input()
        data["footings"][0]["net_pressure_psf"] = 0
        report = review_footing_stress(data)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["points"][0]["contributions"][0]["stress_psf"], 0)
        self.assertGreater(report["points"][0]["total_stress_psf"], 0)

    def test_invalid_or_unstable_geometry_fails(self):
        data = stress_input()
        data["footings"][1]["center_x_ft"] = 1
        with self.assertRaisesRegex(InputError, "overlap"):
            review_footing_stress(data)
        data = stress_input()
        data["points"][0]["depth_below_base_ft"] = 0
        with self.assertRaises(InputError):
            review_footing_stress(data)
        data = stress_input()
        data["points"][0]["x_ft"] = 1e15
        with self.assertRaisesRegex(InputError, "numerical range"):
            review_footing_stress(data)


class StagedConsolidationTests(unittest.TestCase):
    def test_step_time_and_single_vs_double_drainage(self):
        data = timing_input()
        report = review_staged_consolidation(data)
        self.assertEqual(report["drainage_path_m"], 1)
        first, later = report["assessment_dates"]
        self.assertEqual(first["primary_settlement_mm"], 0)
        self.assertEqual(first["contributions"][1]["status"], "not_yet_applied")
        self.assertAlmostEqual(later["contributions"][0]["time_factor"], 0.848)
        self.assertAlmostEqual(later["contributions"][0]["degree_of_consolidation"], 0.9, places=3)
        self.assertGreater(later["primary_settlement_mm"], 9)
        self.assertLess(later["primary_settlement_mm"], 14)
        data["drainage"] = "single"
        single = review_staged_consolidation(data)
        self.assertEqual(single["drainage_path_m"], 2)
        self.assertLess(single["assessment_dates"][1]["primary_settlement_mm"],
                        later["primary_settlement_mm"])

    def test_missing_or_unconfirmed_history_never_predicts(self):
        data = timing_input()
        data["stages"].pop()
        report = review_staged_consolidation(data)
        self.assertEqual(report["missing_stage_ids"], ["S2"])
        self.assertIsNone(report["assessment_dates"][1]["primary_settlement_mm"])
        data = timing_input()
        data["history_complete"] = False
        report = review_staged_consolidation(data)
        self.assertEqual(report["status"], "incomplete")
        self.assertIsNone(report["assessment_dates"][1]["primary_settlement_mm"])
        data.update(history_basis="unknown", required_stage_ids=[], stages=[])
        report = review_staged_consolidation(data)
        self.assertEqual(report["history_basis"], "unknown")
        self.assertIsNone(report["assessment_dates"][1]["primary_settlement_mm"])

    def test_very_early_and_late_stage_response(self):
        data = timing_input()
        data["required_stage_ids"] = ["S1"]
        data["stages"] = data["stages"][:1]
        data["coefficient_of_consolidation_m2_per_day"] = 1e-6
        data["assessment_dates"] = ["2025-01-02"]
        early = review_staged_consolidation(data)["assessment_dates"][0]
        self.assertAlmostEqual(
            early["contributions"][0]["degree_of_consolidation"],
            2 * math.sqrt(1e-6 / math.pi), places=12,
        )
        data["coefficient_of_consolidation_m2_per_day"] = 5e-324
        self.assertGreater(
            review_staged_consolidation(data)["assessment_dates"][0]["primary_settlement_mm"],
            0,
        )
        data["coefficient_of_consolidation_m2_per_day"] = 1
        data["assessment_dates"] = ["2030-01-01"]
        self.assertAlmostEqual(
            review_staged_consolidation(data)["assessment_dates"][0]["primary_settlement_mm"],
            10,
        )

    def test_invalid_stage_and_basis_fail(self):
        for mutate in (
            lambda d: d["stages"][0].update(stress_increase_kpa=-1),
            lambda d: d["stages"][0].update(date="20250101"),
            lambda d: d["stages"][1].update(ultimate_primary_increment_mm=5),
            lambda d: d.update(history_basis="unknown"),
            lambda d: d.update(history_complete="true"),
        ):
            data = timing_input()
            mutate(data)
            with self.subTest(data=data), self.assertRaises(InputError):
                review_staged_consolidation(data)


class DispatchTests(unittest.TestCase):
    def test_tools_dispatch_and_protect_input(self):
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

        for name, data in (
            ("review_footing_stress", stress_input()),
            ("review_staged_consolidation", timing_input()),
        ):
            with self.subTest(name=name):
                session = Session(copy.deepcopy(data))
                agent = Agent(session)
                result = asyncio.run(agent.run_tool(name, {"input_path": "in.yaml", "output_path": "out.json"}))
                self.assertIn("Partial review", result)
                self.assertEqual(json.loads(session.writes["out.json"])["status"], "partial")
                result = asyncio.run(agent.run_tool(name, {"input_path": "in.yaml", "output_path": "./in.yaml"}))
                self.assertIn("must differ", result)
