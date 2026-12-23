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

    def test_missing_capacity_keeps_force_and_available_comparison(self):
        data = example()
        data["groups"][0]["force_mode"] = "compression"
        del data["groups"][0]["member_capacity_kip"]
        report = review_roof_member_forces(data, model())["groups"][0]
        self.assertEqual(report["missing_inputs"], ["member_capacity_kip"])
        check = report["checks"][1]
        self.assertEqual(check["factored_demand_kip"], 28)
        self.assertEqual(check["member_arithmetic"], "not_evaluated")
        self.assertEqual(check["splice_arithmetic"], "meets_supplied_capacity")
        self.assertEqual(check["comparison"], "inconclusive_missing_capacity")
        data["groups"][0]["splice_capacity_kip"] = 20
        check = review_roof_member_forces(data, model())["groups"][0]["checks"][1]
        self.assertEqual(check["comparison"], "exceeds_supplied_capacity")
        data["groups"][0]["splice_capacity_kip"] = None
        report = review_roof_member_forces(data, model())["groups"][0]
        self.assertEqual(report["missing_inputs"], ["member_capacity_kip", "splice_capacity_kip"])
        self.assertEqual(report["checks"][0]["comparison"], "inconclusive_missing_capacity")
        data["groups"][0]["member_capacity_kip"] = 100
        data["groups"][0]["splice_capacity_kip"] = 58
        report = review_roof_member_forces(data, model())["groups"][0]
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["checks"][1]["comparison"], "meets_supplied_capacities")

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

    def test_missing_case_factor_and_evidence_preserve_independent_results(self):
        data = example()
        del data["groups"][0]["case_factors"][0]["factor"]
        data["groups"][0]["case_factors"][1]["evidence"] = None
        wind, seismic = review_roof_member_forces(data, model())["groups"][0]["checks"]
        self.assertIn("factor", wind["missing_inputs"])
        self.assertEqual(wind["raw_demand_kip"], 10)
        self.assertIsNone(wind["factored_demand_kip"])
        self.assertEqual(wind["comparison"], "inconclusive_missing_factor")
        self.assertIn("evidence", seismic["missing_inputs"])
        self.assertEqual(seismic["factored_demand_kip"], 60)
        self.assertEqual(seismic["splice_arithmetic"], "not_evaluated")
        self.assertEqual(seismic["comparison"], "inconclusive_missing_evidence")
        data["groups"][0]["case_factors"][0]["factor"] = 1
        self.assertEqual(review_roof_member_forces(data, model())["groups"][0]["checks"][0]["comparison"],
                         "meets_supplied_capacities")
        data["groups"][0]["case_factors"][1]["evidence"] = "synthetic"
        self.assertEqual(review_roof_member_forces(data, model())["groups"][0]["checks"][1]["comparison"],
                         "exceeds_supplied_capacity")
        data["groups"][0]["case_factors"][0]["factor"] = -1
        with self.assertRaises(InputError):
            review_roof_member_forces(data, model())

    def test_missing_capacity_or_project_evidence_withholds_comparisons(self):
        data = example()
        data["groups"][0]["capacity_evidence"] = None
        group = review_roof_member_forces(data, model())["groups"][0]
        self.assertIn("capacity_evidence", group["missing_inputs"])
        self.assertEqual(group["checks"][1]["factored_demand_kip"], 60)
        self.assertEqual(group["checks"][1]["comparison"], "inconclusive_missing_evidence")
        data["groups"][0]["capacity_evidence"] = "synthetic"
        del data["evidence"]
        report = review_roof_member_forces(data, model())
        self.assertIn("evidence", report["missing_inputs"])
        self.assertEqual(report["groups"][0]["checks"][0]["comparison"], "inconclusive_missing_evidence")
        data["groups"][0]["capacity_evidence"] = ""
        with self.assertRaises(InputError):
            review_roof_member_forces(data, model())

    def test_missing_model_bars_are_partial_but_bad_case_and_opening_fail(self):
        data = example()
        data["groups"][0]["bar_ids"].append("missing")
        report = review_roof_member_forces(data, model())["groups"][0]["checks"]
        wind, seismic = report
        self.assertEqual(wind["missing_bar_ids"], ["missing"])
        self.assertIsNone(wind["raw_demand_kip"])
        self.assertEqual(wind["known_bar_demand_lower_bound_kip"], 10)
        self.assertEqual(wind["known_factored_demand_lower_bound_kip"], 10)
        self.assertIsNone(wind["factored_demand_kip"])
        self.assertEqual(wind["comparison"], "inconclusive_missing_model_bars")
        self.assertEqual(seismic["known_factored_demand_lower_bound_kip"], 60)
        self.assertEqual(seismic["splice_arithmetic"], "exceeds_supplied_capacity")
        self.assertEqual(seismic["comparison"], "exceeds_supplied_capacity")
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
                self.data = example()

            async def log(self, _message):
                pass

            async def read_file(self, path):
                if path == "in.yaml":
                    return yaml.safe_dump(self.data).encode()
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
        session.data["groups"][0]["case_factors"][0]["factor"] = None
        asyncio.run(agent.run_tool(
            "review_roof_member_forces", {"input_path": "in.yaml", "output_path": "partial.json"}))
        checks = json.loads(session.writes["partial.json"])["groups"][0]["checks"]
        self.assertEqual(checks[0]["comparison"], "inconclusive_missing_factor")
        self.assertEqual(checks[1]["comparison"], "exceeds_supplied_capacity")
        for path in ("./in.yaml", "./model.json"):
            result = asyncio.run(agent.run_tool(
                "review_roof_member_forces", {"input_path": "in.yaml", "output_path": path}))
            self.assertIn("output_path must differ", result)
            self.assertNotIn(path, session.writes)


if __name__ == "__main__":
    unittest.main()
