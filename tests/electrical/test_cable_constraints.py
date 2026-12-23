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
from engineering.electrical.cable_design.cable_selection import _candidate_status, screen_raceway_candidates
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
        cost["lines"][0]["material_usd_per_unit"] = None
        session = FakeSession(cost)
        asyncio.run(Agent(session).run_tool(
            "calculate_cable_cost", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        report = json.loads(session.writes["out.json"])
        self.assertIn("lines[0].material_usd_per_unit", report["missing_inputs"])
        self.assertIsNone(report["listed_installed_usd"])

    def test_common_constraints_do_not_require_raceway(self):
        data = example()
        del data["raceway"]
        result = check_common_cable_constraints(data)
        self.assertEqual(result["egc_required_area_cmil"], 20000)
        self.assertEqual(result["terminals"][1]["count_comparison"], "pass")
        data["terminals"][1]["maximum_conductor_area_cmil"] = 200000
        self.assertEqual(check_common_cable_constraints(data)["terminals"][1]["size_comparison"], "fail")

    def test_missing_grounding_and_terminal_inputs_preserve_independent_results(self):
        data = example()
        del data["raceway"]
        data["ampacity_only_phase_area_cmil"] = None
        del data["terminals"][0]["maximum_conductor_area_cmil"]
        result = check_common_cable_constraints(data)
        self.assertIsNone(result["egc_required_area_cmil"])
        self.assertEqual(result["egc_area_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(result["terminals"][0]["size_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(result["terminals"][0]["count_comparison"], "pass")
        self.assertEqual(result["terminals"][1]["size_comparison"], "pass")
        data["selected_egc_area_cmil"] = 9999
        self.assertEqual(check_common_cable_constraints(data)["egc_area_comparison"], "fail")
        data["terminals"] = None
        result = check_common_cable_constraints(data)
        self.assertIsNone(result["terminals"])
        self.assertIn("terminals", result["missing_inputs"])
        data["terminals"] = []
        with self.assertRaisesRegex(InputError, "both circuit ends"):
            check_common_cable_constraints(data)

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
        self.assertEqual(result["listed_cost_status"], "provisional_undiscounted")

    def test_partial_costs_do_not_hide_unknown_discount_or_totals(self):
        data = {
            "evidence": "synthetic", "inventory_complete": True,
            "quantity_break_ft": 100, "conductor_discount_fraction": 0.1,
            "lines": [
                {"id": "phase", "category": "conductor", "quantity": 60,
                 "material_usd_per_unit": 1, "labor_usd_per_unit": 1, "evidence": "synthetic"},
                {"id": "ground", "category": "conductor", "quantity": None,
                 "material_usd_per_unit": 1, "labor_usd_per_unit": 1, "evidence": "synthetic"},
                {"id": "ends", "category": "termination", "quantity": 2,
                 "material_usd_per_unit": 10, "labor_usd_per_unit": 5, "evidence": "synthetic"},
            ],
        }
        result = calculate_cable_cost(data)
        self.assertEqual(result["missing_inputs"], ["lines[1].quantity"])
        self.assertEqual(result["known_conductor_length_ft"], "60")
        self.assertIsNone(result["conductor_length_ft"])
        self.assertEqual(result["quantity_break"], "inconclusive")
        self.assertIsNone(result["lines"][0]["installed_usd"])
        self.assertEqual(result["lines"][2]["installed_usd"], "30")
        self.assertEqual(result["available_listed_material_usd"], "20")
        self.assertIsNone(result["listed_installed_usd"])
        self.assertEqual(result["listed_cost_status"], "incomplete")
        self.assertFalse(result["complete_project_total"])
        data["lines"][0]["quantity"] = 100
        result = calculate_cable_cost(data)
        self.assertEqual(result["quantity_break"], "applies")
        self.assertEqual(result["lines"][0]["installed_usd"], "180.0")
        self.assertIsNone(result["listed_installed_usd"])
        data["lines"][1]["quantity"] = 0
        data["lines"][1]["material_usd_per_unit"] = None
        result = calculate_cable_cost(data)
        self.assertEqual(result["conductor_length_ft"], "100")
        self.assertIsNone(result["listed_material_usd"])
        self.assertEqual(result["listed_labor_usd"], "100.0")
        data["lines"][1]["material_usd_per_unit"] = 1
        self.assertTrue(calculate_cable_cost(data)["complete_project_total"])
        data["lines"][1]["quantity"] = None
        data["lines"][0]["labor_usd_per_unit"] = -1
        with self.assertRaises(InputError):
            calculate_cable_cost(data)

    def test_missing_discount_and_threshold_are_not_invented(self):
        data = {
            "evidence": "synthetic", "inventory_complete": True,
            "quantity_break_ft": 100, "conductor_discount_fraction": None,
            "lines": [{"id": "phase", "category": "conductor", "quantity": 50,
                       "material_usd_per_unit": 1, "labor_usd_per_unit": 1, "evidence": "synthetic"}],
        }
        result = calculate_cable_cost(data)
        self.assertEqual(result["quantity_break"], "not_reached")
        self.assertEqual(result["listed_installed_usd"], "100")
        self.assertFalse(result["complete_project_total"])
        data["lines"][0]["quantity"] = 100
        result = calculate_cable_cost(data)
        self.assertEqual(result["quantity_break"], "applies")
        self.assertIsNone(result["listed_installed_usd"])
        del data["quantity_break_ft"]
        data["conductor_discount_fraction"] = 0.1
        self.assertIsNone(calculate_cable_cost(data)["listed_installed_usd"])
        data["conductor_discount_fraction"] = 0
        self.assertEqual(calculate_cable_cost(data)["listed_installed_usd"], "200")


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
    def test_missing_evidence_cannot_become_a_passing_candidate(self):
        data = selection_example()
        del data["candidates"][1]["raceway_check"]["candidate_evidence"]
        report = screen_raceway_candidates(data)
        self.assertEqual(report["candidates"][1]["implemented_checks"], "inconclusive")
        self.assertIsNone(report["lowest_cost_passing_candidate"])
        self.assertEqual(report["lowest_priced_confirmed_passing_candidate"], "higher")

    def test_selects_only_supplied_passing_options(self):
        data = selection_example()
        self.assertEqual(screen_raceway_candidates(data)["lowest_cost_passing_candidate"], "lower")
        data["candidates"][1]["constraints"]["raceway"]["inventory_complete"] = False
        result = screen_raceway_candidates(data)
        self.assertEqual(result["candidates"][1]["implemented_checks"], "inconclusive")
        self.assertEqual(result["ranking_status"], "inconclusive")
        self.assertIsNone(result["lowest_cost_passing_candidate"])
        self.assertEqual(result["lowest_priced_confirmed_passing_candidate"], "higher")
        data["candidates"][0]["raceway_check"]["design_current_a"] = 500
        with self.assertRaisesRegex(InputError, "same circuit"):
            screen_raceway_candidates(data)

    def test_missing_cost_preserves_checks_without_claiming_an_optimum(self):
        data = selection_example()
        del data["candidates"][0]["installed_cost_usd"]
        data["candidates"][0]["cost_evidence"] = None
        result = screen_raceway_candidates(data)
        self.assertEqual(result["candidates"][0]["implemented_checks"], "pass")
        self.assertEqual(result["ranking_status"], "inconclusive")
        self.assertEqual(result["unpriced_passing_candidate_ids"], ["higher"])
        self.assertEqual(result["lowest_priced_confirmed_passing_candidate"], "lower")
        self.assertIsNone(result["lowest_cost_passing_candidate"])
        self.assertIn("candidates[0].installed_cost_usd", result["missing_inputs"])
        data["candidates"][0]["installed_cost_usd"] = 0
        self.assertEqual(screen_raceway_candidates(data)["ranking_status"], "inconclusive")
        data["candidates"][0]["cost_evidence"] = "documented zero cost"
        self.assertEqual(screen_raceway_candidates(data)["lowest_cost_passing_candidate"], "higher")
        data["candidates"][0]["cost_evidence"] = None
        data["candidates"][0]["constraints"]["egc_material"] = "aluminum"
        result = screen_raceway_candidates(data)
        self.assertEqual(result["ranking_status"], "ranked")
        self.assertEqual(result["lowest_cost_passing_candidate"], "lower")
        data["candidates"][0]["installed_cost_usd"] = -1
        with self.assertRaises(InputError):
            screen_raceway_candidates(data)

    def test_unknown_comparison_cannot_become_candidate_pass(self):
        candidate = screen_raceway_candidates(selection_example())["candidates"][0]
        candidate["raceway"]["ampacity_comparison"] = "not_evaluated_missing_inputs"
        self.assertEqual(_candidate_status(candidate["raceway"], candidate["constraints"], check_upstream=True),
                         "inconclusive")
        candidate["constraints"]["egc_area_comparison"] = "fail"
        self.assertEqual(_candidate_status(candidate["raceway"], candidate["constraints"], check_upstream=True),
                         "fail")

    def test_partial_checker_results_do_not_win_candidate_screen(self):
        data = selection_example()
        data["candidates"][1]["raceway_check"]["ambient_c"] = None
        del data["candidates"][1]["constraints"]["terminals"]
        result = screen_raceway_candidates(data)
        self.assertEqual(result["candidates"][1]["implemented_checks"], "inconclusive")
        self.assertIsNone(result["lowest_cost_passing_candidate"])
        self.assertEqual(result["lowest_priced_confirmed_passing_candidate"], "higher")
        self.assertEqual(result["candidates"][1]["raceway"]["circuit_drop_comparison"], "pass")
        data["candidates"][1]["raceway_check"]["design_current_a"] = 201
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
