"""Focused tests for partial roof-member force review."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.diaphragms.roof_member_review import review_roof_member_forces
from engineering.structural.diaphragms.roof_shear_model import solve_roof_shear_model
from harness import Agent
from tests.structural.test_roof_shear_model import example as roof_example


def example():
    return {
        "evidence": "synthetic criteria", "model_path": "model.json",
        "groups": [{
            "id": "collector", "bar_ids": ["a", "b"], "force_mode": "tension",
            "member_capacity_kip": 100, "splice_capacity_kip": 58,
            "capacity_evidence": "synthetic member and splice capacities",
            "case_factors": [{"case_name": "wind", "factor": 1, "evidence": "synthetic wind"},
                             {"case_name": "seismic", "factor": 2, "evidence": "synthetic factor"}],
        }],
    }


def model():
    return {
        "opening_review": {"status": "not_checked", "conflicts": []},
        "load_cases": [
            {"name": name, "load_path_status": "within_2_percent_screen",
             "regularization_fraction_of_applied_force": 0.001, "unsupported_loaded_dofs": [],
             "bar_axial_forces": [{"id": "a", "axial_force_kip": a},
                                  {"id": "b", "axial_force_kip": b}]}
            for name, a, b in (("wind", 10, -12), ("seismic", 30, -14))
        ],
    }


class RoofMemberReviewTests(unittest.TestCase):
    def test_explicit_amplification_and_splice_capacity(self):
        result = review_roof_member_forces(example(), model())
        wind, seismic = result["groups"][0]["checks"]
        self.assertEqual(wind["factored_demand_kip"], 10)
        self.assertEqual(wind["comparison"], "meets_supplied_capacities")
        self.assertEqual(seismic["factored_demand_kip"], 60)
        self.assertEqual(seismic["governing_bars"], ["a"])
        self.assertEqual(seismic["member_arithmetic"], "meets_supplied_capacity")
        self.assertEqual(seismic["splice_arithmetic"], "exceeds_supplied_capacity")
        self.assertEqual(seismic["comparison"], "exceeds_supplied_capacity")

    def test_compression_and_exact_capacity(self):
        data = example()
        data["groups"][0]["force_mode"] = "compression"
        data["groups"][0]["splice_capacity_kip"] = 28
        result = review_roof_member_forces(data, model())["groups"][0]["checks"][1]
        self.assertEqual(result["factored_demand_kip"], 28)
        self.assertEqual(result["governing_bars"], ["b"])
        self.assertEqual(result["comparison"], "meets_supplied_capacities")

    def test_absolute_mode_can_govern_on_compression_and_member(self):
        data = example()
        data["groups"][0]["force_mode"] = "absolute"
        data["groups"][0]["member_capacity_kip"] = 11
        result = review_roof_member_forces(data, model())["groups"][0]["checks"][0]
        self.assertEqual(result["factored_demand_kip"], 12)
        self.assertEqual(result["governing_bars"], ["b"])
        self.assertEqual(result["member_arithmetic"], "exceeds_supplied_capacity")
        self.assertEqual(result["splice_arithmetic"], "meets_supplied_capacity")

    def test_model_warnings_prevent_a_pass(self):
        for warning in ("status", "unsupported", "regularization", "opening"):
            report = model()
            if warning == "status":
                report["load_cases"][0]["load_path_status"] = "review_required"
            elif warning == "unsupported":
                report["load_cases"][0]["unsupported_loaded_dofs"] = [{"node": [0, 0]}]
            elif warning == "regularization":
                report["load_cases"][0]["regularization_fraction_of_applied_force"] = 0.021
            else:
                report["opening_review"]["status"] = "review_required"
                report["opening_review"]["conflicts"] = [{"kind": "active_panel"}]
            with self.subTest(warning=warning):
                result = review_roof_member_forces(example(), report)["groups"][0]["checks"][0]
                self.assertEqual(result["comparison"], "inconclusive_model_review_required")

    def test_missing_bar_case_and_inconsistent_opening_are_rejected(self):
        data = example()
        data["groups"][0]["bar_ids"].append("missing")
        with self.assertRaisesRegex(InputError, "missing selected bars"):
            review_roof_member_forces(data, model())
        data = example()
        data["groups"][0]["case_factors"][0]["case_name"] = "missing"
        with self.assertRaisesRegex(InputError, "absent from the model"):
            review_roof_member_forces(data, model())
        report = model()
        report["opening_review"]["conflicts"] = [{"kind": "active_panel"}]
        with self.assertRaisesRegex(InputError, "conflicts with"):
            review_roof_member_forces(example(), report)

    def test_accepts_real_solver_report(self):
        report = solve_roof_shear_model(roof_example())
        data = example()
        data["groups"][0]["bar_ids"] = ["bottom", "top"]
        data["groups"][0]["case_factors"] = [
            {"case_name": "x-area", "factor": 1, "evidence": "synthetic"}]
        check = review_roof_member_forces(data, report)["groups"][0]["checks"][0]
        self.assertGreaterEqual(check["raw_demand_kip"], 0)
        self.assertEqual(check["load_path_status"], report["load_cases"][0]["load_path_status"])

    def test_dispatch_preserves_model_and_configuration(self):
        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                if path == "in.yaml":
                    return yaml.safe_dump(example()).encode()
                if path == "model.json":
                    return json.dumps(model()).encode()
                raise AssertionError(path)

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "review_roof_member_forces", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", result)
        self.assertEqual(json.loads(session.writes["out.json"])["groups"][0]["checks"][1]
                         ["splice_arithmetic"], "exceeds_supplied_capacity")
        for path in ("./in.yaml", "./model.json"):
            result = asyncio.run(agent.run_tool(
                "review_roof_member_forces", {"input_path": "in.yaml", "output_path": path}))
            self.assertIn("output_path must differ", result)
            self.assertNotIn(path, session.writes)


if __name__ == "__main__":
    unittest.main()
