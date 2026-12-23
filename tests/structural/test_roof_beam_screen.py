"""Tests for explicitly supplied roof beam and vertical support limits."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.steel_beams.roof_beam_screen import screen_roof_beam
from harness import Agent


def example():
    return {
        "beam_id": "B1", "span_ft": 20, "evidence": "synthetic beam and supports",
        "capacity_basis": "ASD", "capacities": {
            "sagging_moment_kip_ft": 18.75, "hogging_moment_kip_ft": 11.25, "shear_kip": 4,
            "a_bearing_kip": 4, "a_uplift_kip": 1, "b_bearing_kip": 2, "b_uplift_kip": 3,
            "evidence": "synthetic capacities",
        },
        "load_cases": [
            {"id": "D", "evidence": "synthetic dead load", "uniform_kip_per_ft": 0.1,
             "point_loads": [{"id": "tower", "position_ft": 5, "force_kip": 4, "evidence": "synthetic reaction"}]},
            {"id": "W", "evidence": "synthetic uplift", "uniform_kip_per_ft": -0.5, "point_loads": []},
        ],
        "combinations": [
            {"id": "gravity", "basis": "ASD", "factors": {"D": 1, "W": 0}, "evidence": "synthetic"},
            {"id": "uplift", "basis": "ASD", "factors": {"D": 1, "W": 1}, "evidence": "synthetic"},
        ],
    }


class RoofBeamScreenTests(unittest.TestCase):
    def test_gravity_and_signed_uplift(self):
        result = screen_roof_beam(example())
        gravity, uplift = result["combinations"]
        gravity_checks = {c["id"]: c for c in gravity["checks"]}
        uplift_checks = {c["id"]: c for c in uplift["checks"]}
        self.assertAlmostEqual(gravity["support_reactions_kip"]["A"], 4)
        self.assertAlmostEqual(gravity["support_reactions_kip"]["B"], 2)
        self.assertAlmostEqual(gravity_checks["sagging_moment_kip_ft"]["demand"], 18.75)
        self.assertAlmostEqual(gravity_checks["shear_kip"]["demand"], 4)
        self.assertAlmostEqual(uplift["support_reactions_kip"]["A"], -1)
        self.assertAlmostEqual(uplift["support_reactions_kip"]["B"], -3)
        self.assertAlmostEqual(uplift_checks["hogging_moment_kip_ft"]["demand"], 11.25)
        self.assertAlmostEqual(uplift_checks["shear_kip"]["demand"], 3)
        self.assertTrue(all(c["status"] == "pass" for combo in (gravity, uplift) for c in combo["checks"]))

    def test_capacity_exceedances_and_zero_uplift_limit(self):
        data = example()
        data["capacities"]["a_uplift_kip"] = 0
        data["capacities"]["sagging_moment_kip_ft"] = 18
        gravity, uplift = screen_roof_beam(data)["combinations"]
        self.assertEqual(next(c for c in gravity["checks"] if c["id"] == "sagging_moment_kip_ft")["status"], "fail")
        self.assertEqual(next(c for c in uplift["checks"] if c["id"] == "a_uplift_kip")["status"], "fail")

    def test_opposing_point_loads_produce_sagging_and_hogging(self):
        data = example()
        data["load_cases"] = [{
            "id": "mixed", "evidence": "synthetic", "uniform_kip_per_ft": 0,
            "point_loads": [
                {"id": "down", "position_ft": 5, "force_kip": 6, "evidence": "synthetic"},
                {"id": "up", "position_ft": 15, "force_kip": -4, "evidence": "synthetic"},
            ],
        }]
        data["combinations"] = [{"id": "mixed", "basis": "ASD", "factors": {"mixed": 1}, "evidence": "synthetic"}]
        result = screen_roof_beam(data)["combinations"][0]
        checks = {c["id"]: c["demand"] for c in result["checks"]}
        self.assertAlmostEqual(result["support_reactions_kip"]["A"], 3.5)
        self.assertAlmostEqual(result["support_reactions_kip"]["B"], -1.5)
        self.assertAlmostEqual(checks["sagging_moment_kip_ft"], 17.5)
        self.assertAlmostEqual(checks["hogging_moment_kip_ft"], 7.5)
        self.assertAlmostEqual(checks["shear_kip"], 3.5)

    def test_invalid_inputs_and_basis(self):
        for case in ("span", "point_at_support", "basis", "unknown_factor", "duplicate", "nonfinite"):
            data = copy.deepcopy(example())
            if case == "span":
                data["span_ft"] = 0
            elif case == "point_at_support":
                data["load_cases"][0]["point_loads"][0]["position_ft"] = 20
            elif case == "basis":
                data["combinations"][0]["basis"] = "LRFD"
            elif case == "unknown_factor":
                data["combinations"][0]["factors"]["unknown"] = 1
            elif case == "duplicate":
                data["load_cases"][1]["id"] = "D"
            else:
                data["load_cases"][0]["uniform_kip_per_ft"] = float("nan")
            with self.subTest(case=case), self.assertRaises(InputError):
                screen_roof_beam(data)

    def test_missing_capacities_do_not_block_load_combinations(self):
        data = example()
        del data["capacities"]["sagging_moment_kip_ft"]
        data["capacities"]["a_uplift_kip"] = None
        report = screen_roof_beam(data)
        self.assertEqual(report["missing_inputs"], ["capacities.a_uplift_kip", "capacities.sagging_moment_kip_ft"])
        gravity, uplift = report["combinations"]
        checks = {check["id"]: check for check in gravity["checks"]}
        self.assertEqual(checks["sagging_moment_kip_ft"]["demand"], 18.75)
        self.assertEqual(checks["sagging_moment_kip_ft"]["status"], "not_evaluated")
        self.assertEqual(checks["shear_kip"]["status"], "pass")
        self.assertEqual(uplift["support_reactions_kip"]["B"], -3)
        data["capacities"]["sagging_moment_kip_ft"] = 18.75
        data["capacities"]["a_uplift_kip"] = 1
        report = screen_roof_beam(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertTrue(all(check["status"] == "pass" for combo in report["combinations"] for check in combo["checks"]))
        data["capacities"]["a_uplift_kip"] = -1
        with self.assertRaises(InputError):
            screen_roof_beam(data)

    def test_missing_capacity_evidence_keeps_beam_actions(self):
        data = example()
        del data["capacities"]["evidence"]
        report = screen_roof_beam(data)
        self.assertIn("capacities.evidence", report["missing_inputs"])
        self.assertEqual(report["combinations"][0]["support_reactions_kip"]["A"], 4)
        checks = report["combinations"][0]["checks"]
        self.assertEqual(next(c for c in checks if c["id"] == "sagging_moment_kip_ft")["demand"], 18.75)
        self.assertTrue(all(c["status"] == "not_evaluated" for c in checks))
        data["capacities"]["evidence"] = "synthetic"
        self.assertTrue(all(c["status"] == "pass" for c in screen_roof_beam(data)["combinations"][0]["checks"]))
        data["capacities"]["evidence"] = ""
        with self.assertRaises(InputError):
            screen_roof_beam(data)

    def test_missing_combination_factor_withholds_only_affected_combination(self):
        data = example()
        del data["combinations"][1]["factors"]["W"]
        report = screen_roof_beam(data)
        self.assertIn("combinations[1].factors.W", report["missing_inputs"])
        gravity, uplift = report["combinations"]
        self.assertTrue(all(c["status"] == "pass" for c in gravity["checks"]))
        self.assertEqual(uplift["known_combined_uniform_kip_per_ft"], 0.1)
        self.assertIsNone(uplift["combined_uniform_kip_per_ft"])
        self.assertIsNone(uplift["support_reactions_kip"])
        self.assertTrue(all(c["demand"] is None and c["status"] == "not_evaluated" for c in uplift["checks"]))
        data["combinations"][1]["factors"] = None
        uplift = screen_roof_beam(data)["combinations"][1]
        self.assertIsNone(uplift["known_combined_uniform_kip_per_ft"])
        self.assertIsNone(uplift["known_combined_point_loads"])
        data["combinations"][1]["factors"] = {"D": 0, "W": 0}
        with self.assertRaises(InputError):
            screen_roof_beam(data)
        data["combinations"][1]["factors"] = {"D": 1}
        data["combinations"][1]["factors"]["W"] = -1
        with self.assertRaises(InputError):
            screen_roof_beam(data)

    def test_missing_load_evidence_is_scoped_to_nonzero_factors(self):
        data = example()
        del data["load_cases"][1]["evidence"]
        report = screen_roof_beam(data)
        self.assertIn("load_cases[1].evidence", report["missing_inputs"])
        gravity, uplift = report["combinations"]
        self.assertTrue(all(c["status"] == "pass" for c in gravity["checks"]))
        self.assertEqual(uplift["support_reactions_kip"]["B"], -3)
        self.assertTrue(all(c["status"] == "not_evaluated" for c in uplift["checks"]))
        data["load_cases"][1]["evidence"] = "synthetic"
        del data["load_cases"][0]["point_loads"][0]["evidence"]
        self.assertTrue(all(c["status"] == "not_evaluated"
                            for combo in screen_roof_beam(data)["combinations"] for c in combo["checks"]))
        data["load_cases"][0]["point_loads"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            screen_roof_beam(data)

    def test_missing_capacity_inventory_and_combination_evidence_keep_actions(self):
        data = example()
        data["capacities"] = None
        del data["combinations"][0]["evidence"]
        report = screen_roof_beam(data)
        self.assertIn("capacities", report["missing_inputs"])
        self.assertIn("combinations[0].evidence", report["missing_inputs"])
        self.assertEqual(report["combinations"][0]["support_reactions_kip"]["A"], 4)
        self.assertTrue(all(c["status"] == "not_evaluated" for c in report["combinations"][0]["checks"]))
        data = example()
        del data["evidence"]
        report = screen_roof_beam(data)
        self.assertIn("evidence", report["missing_inputs"])
        self.assertTrue(all(c["status"] == "not_evaluated" for combo in report["combinations"] for c in combo["checks"]))

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}
                self.data = example()

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        response = asyncio.run(Agent(session).run_tool(
            "screen_roof_beam", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", response)
        self.assertEqual(json.loads(session.writes["out.json"])["combinations"][1]["support_reactions_kip"]["B"], -3)
        session.data["capacities"]["shear_kip"] = None
        response = asyncio.run(Agent(session).run_tool(
            "screen_roof_beam", {"input_path": "in.yaml", "output_path": "partial.json"}
        ))
        self.assertIn("Checker status: partial", response)
        report = json.loads(session.writes["partial.json"])
        self.assertEqual(report["missing_inputs"], ["capacities.shear_kip"])
        session.data = example()
        session.data["combinations"][1]["factors"]["W"] = None
        asyncio.run(Agent(session).run_tool(
            "screen_roof_beam", {"input_path": "in.yaml", "output_path": "missing-factor.json"}
        ))
        report = json.loads(session.writes["missing-factor.json"])
        self.assertEqual(report["combinations"][0]["support_reactions_kip"]["A"], 4)
        self.assertIsNone(report["combinations"][1]["support_reactions_kip"])


if __name__ == "__main__":
    unittest.main()
