"""Tests for selected-candidate geometry and grounding comparisons."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.cable_constraints import check_cable_constraints
from engineering.electrical.cable_design.cable_constraints import check_common_cable_constraints
from engineering.electrical.cable_design.cable_cost import calculate_cable_cost
from engineering.electrical.cable_design.cable_selection import screen_raceway_candidates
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

        cost = {
            "evidence": "price list", "inventory_complete": True,
            "quantity_break_ft": 100, "conductor_discount_fraction": 0.06,
            "lines": [
                {"id": "phase", "category": "conductor", "quantity": 100,
                 "material_usd_per_unit": 1, "labor_usd_per_unit": 1, "evidence": "price"},
            ],
        }
        for name, data, key in [
            ("check_cable_constraints", example(), "egc_area_comparison"),
            ("calculate_cable_cost", cost, "quantity_break"),
            ("check_common_cable_constraints",
             {key: value for key, value in example().items() if key != "raceway"},
             "egc_area_comparison"),
        ]:
            session = FakeSession(data)
            message = asyncio.run(Agent(session).run_tool(
                name, {"input_path": "in.yaml", "output_path": "out.json"},
            ))
            self.assertIn("Checker status: partial", message)
            self.assertIn(key, json.loads(session.writes["out.json"]))

    def test_common_constraints_do_not_require_raceway(self):
        data = example()
        del data["raceway"]
        result = check_common_cable_constraints(data)
        self.assertEqual(result["egc_required_area_cmil"], 20000)
        self.assertEqual(result["terminals"][1]["count_comparison"], "pass")
        data["terminals"][1]["maximum_conductor_area_cmil"] = 200000
        self.assertEqual(check_common_cable_constraints(data)["terminals"][1]["size_comparison"], "fail")


class CableCostTests(unittest.TestCase):
    def test_quantity_break_applies_only_to_conductors(self):
        data = {
            "evidence": "price list", "inventory_complete": True,
            "quantity_break_ft": 100, "conductor_discount_fraction": 0.06,
            "lines": [
                {"id": "phase", "category": "conductor", "quantity": 90,
                 "material_usd_per_unit": 1, "labor_usd_per_unit": 1, "evidence": "price"},
                {"id": "ground", "category": "conductor", "quantity": 10,
                 "material_usd_per_unit": 1, "labor_usd_per_unit": 1, "evidence": "price"},
                {"id": "ends", "category": "termination", "quantity": 2,
                 "material_usd_per_unit": 10, "labor_usd_per_unit": 5, "evidence": "price"},
            ],
        }
        result = calculate_cable_cost(data)
        self.assertEqual(result["quantity_break"], "applies")
        self.assertEqual(result["listed_installed_usd"], "218.00")
        data["inventory_complete"] = False
        data["lines"][1]["quantity"] = 9
        result = calculate_cable_cost(data)
        self.assertEqual(result["quantity_break"], "inconclusive")
        self.assertFalse(result["complete_project_total"])
        self.assertEqual(result["listed_installed_usd"], "228")


def selection_example():
    constraints = example()
    constraints["raceway"]["inside_diameter_in"] = 4
    constraints["raceway"]["inside_area_sq_in"] = 12.5
    electrical = {
        "circuit": "F1", "candidate_evidence": "data", "criteria_evidence": "criteria",
        "load_evidence": "schedule", "design_current_a": 200, "vd_load_a": 160,
        "sets": 2, "phases": 3, "system_voltage_v": 480, "one_way_length_ft": 200,
        "power_factor": 0.8, "r_ohm_per_kft": 0.1, "x_ohm_per_kft": 0.08,
        "reference_ampacity_a_per_set": 200, "reference_ambient_c": 30,
        "insulation_rating_c": 90, "ambient_c": 45,
        "current_carrying_conductors_per_raceway": 3, "termination_limit_a_per_set": 110,
        "upstream_drop_pct": 1.4, "upstream_evidence": "upstream on same voltage base",
        "circuit_vd_limit_pct": 1, "cumulative_vd_limit_pct": 3,
    }
    return {
        "evidence": "candidate inventory",
        "candidates": [
            {"id": "higher", "raceway_check": electrical, "constraints": constraints,
             "installed_cost_usd": 200, "cost_evidence": "ledger"},
            {"id": "lower", "raceway_check": copy.deepcopy(electrical),
             "constraints": copy.deepcopy(constraints), "installed_cost_usd": 100,
             "cost_evidence": "ledger"},
        ],
    }


class CandidateScreenTests(unittest.TestCase):
    def test_selects_only_supplied_passing_options(self):
        data = selection_example()
        self.assertEqual(screen_raceway_candidates(data)["lowest_cost_passing_candidate"], "lower")
        data["candidates"][1]["constraints"]["raceway"]["inventory_complete"] = False
        result = screen_raceway_candidates(data)
        self.assertEqual(result["candidates"][1]["implemented_checks"], "inconclusive")
        self.assertEqual(result["lowest_cost_passing_candidate"], "higher")
        data["candidates"][0]["raceway_check"]["design_current_a"] = 500
        with self.assertRaisesRegex(InputError, "same circuit"):
            screen_raceway_candidates(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(selection_example()).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "screen_raceway_candidates", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["lowest_cost_passing_candidate"], "lower")


if __name__ == "__main__":
    unittest.main()
