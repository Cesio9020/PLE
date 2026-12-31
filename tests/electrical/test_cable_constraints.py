"""Tests for selected-candidate geometry and grounding comparisons."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.cable_constraints import check_cable_constraints
from harness import Agent


def example():
    return {
        "circuit": "F1", "evidence": "design criteria and schedules",
        "sets": 2, "maximum_sets": 6, "phase_area_cmil": 250000,
        "minimum_parallel_phase_area_cmil": 105534,
        "ampacity_only_phase_area_cmil": 125000,
        "base_egc_area_cmil": 10000, "selected_egc_area_cmil": 20000,
        "egc_material": "copper",
        "terminals": [
            {"name": "source", "maximum_conductor_area_cmil": 300000,
             "terminals_per_phase": 2, "evidence": "source schedule"},
            {"name": "load", "maximum_conductor_area_cmil": 250000,
             "terminals_per_phase": 2, "evidence": "load schedule"},
        ],
        "raceway": {
            "evidence": "vendor and design criteria", "inside_diameter_in": 3,
            "inside_area_sq_in": 7, "fill_limit_fraction": 0.4,
            "installed_trade_rank": 4, "reference_trade_rank": 3,
            "inventory_complete": True, "jam_lower_ratio": 2.8, "jam_upper_ratio": 3.2,
            "conductors": [
                {"description": "phases", "count": 3, "diameter_in": 1,
                 "area_sq_in": 0.8, "evidence": "vendor data"},
            ],
        },
    }


class CableConstraintTests(unittest.TestCase):
    def test_missing_common_or_terminal_evidence_preserves_independent_geometry(self):
        data = example()
        del data["terminals"][0]["evidence"]
        report = check_cable_constraints(data)
        self.assertIn("terminals[0].evidence", report["missing_inputs"])
        self.assertEqual(report["egc_required_area_cmil"], 20000)
        self.assertEqual(report["egc_area_comparison"], "pass")
        self.assertEqual(report["terminals"][0]["size_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["terminals"][1]["size_comparison"], "pass")
        self.assertEqual(report["jam_comparison"], "fail")
        data["terminals"][0]["evidence"] = "schedule"
        data["evidence"] = None
        report = check_cable_constraints(data)
        self.assertEqual(report["egc_required_area_cmil"], 20000)
        self.assertEqual(report["egc_area_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["terminals"][0]["size_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["jam_comparison"], "fail")
        data["evidence"] = ""
        with self.assertRaises(InputError):
            check_cable_constraints(data)

    def test_missing_raceway_conductor_evidence_preserves_known_supported_failures(self):
        data = example()
        data["raceway"]["conductors"][0]["evidence"] = None
        report = check_cable_constraints(data)
        self.assertAlmostEqual(report["raceway_fill_fraction"], 2.4 / 7)
        self.assertEqual(report["jam_ratio"], 3)
        self.assertEqual(report["jam_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["raceway_fill_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["raceway_reference_size_comparison"], "pass")
        self.assertEqual(report["egc_area_comparison"], "pass")
        data["raceway"]["conductors"][0].update(diameter_in=4, area_sq_in=4)
        report = check_cable_constraints(data)
        self.assertEqual(report["raceway_fill_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["individual_conductor_fit_comparison"], "not_evaluated_missing_inputs")
        data["raceway"]["conductors"][0].update(diameter_in=1, area_sq_in=0.8)
        data["raceway"]["conductors"].append({
            "description": "verified oversize", "count": 1, "diameter_in": 4,
            "area_sq_in": 4, "evidence": "verified data",
        })
        report = check_cable_constraints(data)
        self.assertEqual(report["raceway_fill_comparison"], "fail")
        self.assertEqual(report["individual_conductor_fit_comparison"], "fail")
        data["raceway"]["evidence"] = None
        report = check_cable_constraints(data)
        self.assertEqual(report["raceway_fill_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["individual_conductor_fit_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["egc_area_comparison"], "pass")
        data["raceway"]["evidence"] = ""
        with self.assertRaises(InputError):
            check_cable_constraints(data)
        data["raceway"]["evidence"] = "rule"
        data["raceway"]["conductors"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            check_cable_constraints(data)

    def test_grounding_terminals_and_jam(self):
        data = example()
        result = check_cable_constraints(data)
        self.assertEqual(result["egc_required_area_cmil"], 20000)
        self.assertEqual(result["egc_area_comparison"], "pass")
        self.assertEqual(result["terminals"][1]["size_comparison"], "pass")
        self.assertEqual(result["jam_comparison"], "fail")
        self.assertEqual(result["jam_ratio"], 3)
        data["selected_egc_area_cmil"] = 19999
        data["terminals"][1]["terminals_per_phase"] = 1
        self.assertEqual(check_cable_constraints(data)["egc_area_comparison"], "fail")
        self.assertEqual(check_cable_constraints(data)["terminals"][1]["count_comparison"], "fail")

    def test_incomplete_or_mixed_diameter_does_not_pass_jam(self):
        data = example()
        data["raceway"]["inventory_complete"] = False
        self.assertEqual(check_cable_constraints(data)["raceway_fill_comparison"], "inconclusive")
        self.assertEqual(check_cable_constraints(data)["jam_comparison"], "inconclusive")
        data["raceway"]["inventory_complete"] = True
        data["raceway"]["conductors"][0]["count"] = 2
        data["raceway"]["conductors"].append({
            "description": "ground", "count": 1, "diameter_in": 0.3,
            "area_sq_in": 0.07, "evidence": "vendor data",
        })
        self.assertEqual(check_cable_constraints(data)["jam_comparison"], "inconclusive")

    def test_parallel_limit_and_non_copper_ground(self):
        data = example()
        data["phase_area_cmil"] = 50000
        data["egc_material"] = "aluminum"
        result = check_cable_constraints(data)
        self.assertEqual(result["parallel_size_comparison"], "fail")
        self.assertEqual(result["egc_material_comparison"], "fail")
        self.assertEqual(result["egc_required_area_cmil"], 10000)

    def test_invalid_break_inputs_rejected(self):
        data = example()
        data["raceway"]["jam_upper_ratio"] = 2.7
        with self.assertRaises(InputError):
            check_cable_constraints(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self, data):
                self.data = data
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession(example())
        message = asyncio.run(Agent(session).run_tool(
            "check_cable_constraints", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertIn("egc_area_comparison", json.loads(session.writes["out.json"]))

    def test_partial_raceway_does_not_treat_known_fill_as_complete(self):
        data = example()
        data["raceway"]["conductors"][0]["area_sq_in"] = None
        data["raceway"]["conductors"].append({
            "description": "extra", "count": 1, "diameter_in": 4,
            "area_sq_in": 4, "evidence": "vendor",
        })
        result = check_cable_constraints(data)
        self.assertIsNone(result["raceway_fill_fraction"])
        self.assertAlmostEqual(result["known_raceway_fill_fraction"], 4 / 7)
        self.assertEqual(result["raceway_fill_comparison"], "fail")
        self.assertEqual(result["individual_conductor_fit_comparison"], "fail")
        self.assertEqual(result["egc_area_comparison"], "pass")
        data["raceway"]["fill_limit_fraction"] = None
        self.assertEqual(check_cable_constraints(data)["raceway_fill_comparison"], "not_evaluated_missing_inputs")
        del data["raceway"]
        result = check_cable_constraints(data)
        self.assertIn("raceway", result["missing_inputs"])
        self.assertEqual(result["egc_area_comparison"], "pass")
        self.assertEqual(result["jam_comparison"], "not_evaluated_missing_inputs")


if __name__ == "__main__":
    unittest.main()
