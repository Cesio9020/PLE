"""Tests for coupled thermal project selection."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.shared_thermal_selection import optimize_shared_thermal_project
from harness import Agent
from tests.electrical.test_thermal_installations import duct_config, tray_config
from tests.electrical.test_cable_constraints import example as constraints_example


def option(ident, size, area, resistance, duct, cost):
    return {
        "id": ident, "evidence": "test conductor data", "phase_size": size,
        "phase_area_cmil": area, "sets": 1, "current_carrying_conductors_per_set": 3,
        "bare_diameter_m": 0.015, "insulated_diameter_m": 0.025,
        "rac_ohm_per_m": resistance, "drop_pct": 0.5,
        "independent_review": {"comparison": "pass", "evidence": "test nonthermal review"},
        "duct_assignments": [
            {"bank_id": "DB", "duct_ids": [duct], "termination_limit_a_per_set": 1000},
        ],
        "tray_assignments": [
            {"tray_id": "T", "termination_limit_a_per_set": 1000, "additional_cables": [
                {"description": "ground", "count": 1, "diameter_m": 0.01, "evidence": "test ground"},
            ]},
        ],
        "cost_lines": [
            {"id": "conductor", "category": "conductor", "quantity": 100,
             "material_usd_per_unit": cost, "labor_usd_per_unit": 0, "evidence": "test price"},
        ],
    }


def example():
    bank = duct_config()
    for duct in bank["ducts"]:
        duct["occupied"] = False
        del duct["conductor"]
    tray = tray_config()
    tray["circuits"] = []
    tray["additional_cables"] = []
    return {
        "evidence": "test sources", "circuit_inventory_complete": True,
        "cost_inventory_complete": True, "paths_complete": True, "thermal_inventory_complete": True,
        "conductor_rating_c": 90, "count_above_cmil": 83692, "maximum_distinct_sizes": 2,
        "maximum_sets": 6, "quantity_break_ft": 1000, "conductor_discount_fraction": 0.06,
        "fixed_cost_lines": [], "duct_banks": [{"id": "DB", "config": bank}],
        "trays": [{"id": "T", "config": tray}],
        "circuits": [
            {"id": "F1", "evidence": "test load", "operating_current_a": 100,
             "design_current_a": 248, "voltage_v": 480, "circuit_limit_pct": 3,
             "options": [
                 option("cheap", "150", 150000, 0.0003, "D1", 1),
                 option("large", "250", 250000, 0.00015, "D1", 1.5),
             ]},
            {"id": "F2", "evidence": "test load", "operating_current_a": 100,
             "design_current_a": 248, "voltage_v": 480, "circuit_limit_pct": 3,
             "options": [option("cheap", "150", 150000, 0.0003, "D2", 1)]},
        ],
        "paths": [{
            "id": "load", "evidence": "test path", "initial_voltage_v": 480,
            "initial_upstream_pct": 0, "segments": [
                {"circuit": "F1", "cumulative_limit_pct": 3, "reset_before": False,
                 "evidence": "test path"},
                {"circuit": "F2", "cumulative_limit_pct": 3, "reset_before": False,
                 "evidence": "test path"},
            ],
        }],
    }


def calculated_example():
    data = example()
    data["require_calculated_checks"] = True
    for circuit in data["circuits"]:
        circuit["design_current_a"] = 100
        del circuit["circuit_limit_pct"]
        circuit["phases"] = 3
        circuit["voltage_drop_cases"] = [{
            "id": "running", "vd_load_a": 100, "power_factor": 1,
            "circuit_limit_pct": 3, "evidence": "synthetic running current",
        }]
        for candidate in circuit["options"]:
            del candidate["drop_pct"]
            candidate["voltage_segments"] = [{
                "id": "route", "one_way_length_ft": 100, "r_ohm_per_kft": 0.1,
                "x_ohm_per_kft": 0, "evidence": "synthetic impedance and route",
            }]
            common = constraints_example()
            del common["raceway"]
            common.update({
                "circuit": circuit["id"], "sets": candidate["sets"],
                "phase_area_cmil": candidate["phase_area_cmil"],
            })
            candidate["common_constraints"] = common
    for segment in data["paths"][0]["segments"]:
        segment["case_id"] = "running"
    return data


def baseline_candidate(ident, area, resistance):
    return {
        "id": ident, "phase_area_cmil": area, "bare_diameter_m": 0.015,
        "insulated_diameter_m": 0.025, "rac_ohm_per_m": resistance,
        "admissibility": "pass", "evidence": "synthetic admissibility",
        "termination_limits": [
            {"kind": "bank", "group_id": "DB", "limit_a_per_set": 1000},
            {"kind": "tray", "group_id": "T", "limit_a_per_set": 1000},
        ],
    }


def audited_example():
    data = calculated_example()
    data["require_baseline_audit"] = True
    data["circuits"][0]["design_current_a"] = 248
    data["circuits"][1]["design_current_a"] = 200
    candidates = [
        baseline_candidate("small", 150000, 0.0003),
        baseline_candidate("large", 250000, 0.00015),
    ]
    for ci, circuit in enumerate(data["circuits"]):
        for option in circuit["options"]:
            option["common_constraints"]["ampacity_only_phase_area_cmil"] = option["phase_area_cmil"]
            option["baseline_audit"] = {
                "material": "copper", "candidate_inventory_complete": True,
                "evidence": "synthetic baseline candidates",
                "candidates": copy.deepcopy(candidates if ci == 0 else candidates[:1]),
            }
    return data


class SharedThermalSelectionTests(unittest.TestCase):
    def test_missing_thermal_or_fill_evidence_does_not_prove_infeasibility(self):
        data = example()
        del data["duct_banks"][0]["config"]["evidence"]
        report = optimize_shared_thermal_project(data)
        self.assertEqual(report["search_outcome"], "inconclusive")
        self.assertIn("duct_banks[0].config.evidence", report["missing_inputs"])
        self.assertEqual(report["option_reviews"][0]["options"][0]["individual_duct_fit_comparison"], "inconclusive")
        self.assertIsNone(report["lowest_cost_passing_combination"])
        data["circuits"][0]["options"][0]["insulated_diameter_m"] = 0.1
        report = optimize_shared_thermal_project(data)
        self.assertEqual(report["search_outcome"], "inconclusive")
        self.assertEqual(report["option_reviews"][0]["options"][0]["individual_duct_fit_comparison"], "inconclusive")
        data = example()
        data["trays"][0]["config"]["fill_evidence"] = None
        report = optimize_shared_thermal_project(data)
        self.assertEqual(report["search_outcome"], "inconclusive")
        self.assertIn("trays[0].config.fill_evidence", report["missing_inputs"])
        self.assertGreater(report["thermal_inconclusive_combinations"], 0)

    def test_incomplete_common_constraints_are_rejected_before_selection(self):
        data = calculated_example()
        data["circuits"][0]["options"][0]["common_constraints"]["selected_egc_area_cmil"] = None
        with self.assertRaisesRegex(InputError, "common_constraints inputs are incomplete"):
            optimize_shared_thermal_project(data)

    def test_calculated_voltage_drop_requires_complete_inputs(self):
        data = calculated_example()
        del data["circuits"][0]["options"][0]["voltage_segments"][0]["r_ohm_per_kft"]
        with self.assertRaisesRegex(InputError, "voltage-drop inputs are incomplete"):
            optimize_shared_thermal_project(data)
        data = calculated_example()
        data["circuits"][0]["options"][0]["voltage_segments"][0]["evidence"] = None
        with self.assertRaisesRegex(InputError, "voltage-drop inputs are incomplete"):
            optimize_shared_thermal_project(data)

    def test_selection_rejects_incomplete_cost_inputs(self):
        data = example()
        data["circuits"][0]["options"][0]["cost_lines"][0]["labor_usd_per_unit"] = None
        with self.assertRaisesRegex(InputError, "cost inputs are incomplete"):
            optimize_shared_thermal_project(data)
        data = example()
        data["fixed_cost_lines"] = [{
            "id": "fixed", "category": "raceway", "quantity": 10,
            "material_usd_per_unit": None, "labor_usd_per_unit": 1, "evidence": "synthetic",
        }]
        with self.assertRaisesRegex(InputError, "cost inputs are incomplete"):
            optimize_shared_thermal_project(data)

    def test_mutual_heating_changes_joint_choice(self):
        result = optimize_shared_thermal_project(example())
        self.assertEqual(result["combinations_examined"], 2)
        self.assertEqual(result["passing_combinations"], 1)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual([x["option"] for x in best["selected_options"]], ["large", "cheap"])
        ducts = best["duct_banks"][0]["report"]["ducts"]
        self.assertAlmostEqual(ducts[1]["mutual_heating_rise_k"], 0.9916009783471473)
        self.assertEqual(best["trays"][0]["report"]["current_carrying_conductors"], 6)
        self.assertEqual(best["cost_ledger"]["listed_installed_usd"], "250.0")

    def test_tray_fill_for_combination_includes_grounds(self):
        data = example()
        data["duct_banks"] = []
        data["trays"][0]["config"]["tray_width_m"] = 0.16
        data["trays"][0]["config"]["maximum_fill_fraction"] = 1
        for circuit in data["circuits"]:
            circuit["design_current_a"] = 200
            for candidate in circuit["options"]:
                candidate["duct_assignments"] = []
        smaller = data["circuits"][0]["options"][1]
        smaller["bare_diameter_m"] = 0.01
        smaller["insulated_diameter_m"] = 0.015
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["passing_combinations"], 1)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual(best["selected_options"][0]["option"], "large")
        self.assertAlmostEqual(best["trays"][0]["report"]["sum_cable_diameters_m"], 0.14)

    def test_shared_tray_grouping_changes_choice(self):
        data = example()
        data["duct_banks"] = []
        data["circuits"][0]["design_current_a"] = 200
        data["circuits"][1]["design_current_a"] = 290
        for circuit in data["circuits"]:
            for candidate in circuit["options"]:
                candidate["duct_assignments"] = []
        cheap, expensive = data["circuits"][0]["options"]
        cheap["sets"] = 2
        cheap["tray_assignments"][0]["additional_cables"][0]["count"] = 2
        expensive["phase_size"] = "150"
        expensive["phase_area_cmil"] = 150000
        expensive["rac_ohm_per_m"] = 0.0003
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["passing_combinations"], 1)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual(best["selected_options"][0]["option"], "large")
        self.assertAlmostEqual(best["trays"][0]["report"]["tray_factor"], 1.18)
        self.assertAlmostEqual(best["trays"][0]["report"]["circuits"][1]["corrected_ampacity_a_total"], 304.9985035865987)

    def test_existing_tray_load_is_included_in_shared_factor(self):
        data = example()
        data["duct_banks"] = []
        data["circuits"][0]["design_current_a"] = 200
        data["circuits"][1]["design_current_a"] = 290
        for circuit in data["circuits"]:
            for candidate in circuit["options"]:
                candidate["duct_assignments"] = []
        existing = {
            "id": "existing", "sets": 1, "current_carrying_conductors_per_set": 3,
            "diameter_m": 0.025, "rac_ohm_per_m": 0.0003, "design_current_a": 100,
            "termination_limit_a_per_set": 1000,
        }
        data["trays"][0]["config"]["circuits"] = [existing]
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["passing_combinations"], 0)
        data["trays"][0]["config"]["circuits"] = []
        self.assertEqual(optimize_shared_thermal_project(data)["passing_combinations"], 2)

    def test_duct_conflict_excludes_combination(self):
        data = example()
        data["circuits"][1]["options"][0]["duct_assignments"][0]["duct_ids"] = ["D1"]
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["duct_assignment_conflicts"], 2)
        self.assertEqual(result["passing_combinations"], 0)
        self.assertIsNone(result["lowest_cost_passing_combination"])

    def test_oversized_conductor_is_excluded_not_fatal(self):
        data = example()
        data["circuits"][0]["options"][0]["insulated_diameter_m"] = 0.081
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["option_reviews"][0]["options"][0]["individual_duct_fit_comparison"], "fail")
        self.assertEqual(result["passing_combinations"], 1)
        self.assertEqual(result["lowest_cost_passing_combination"]["selected_options"][0]["option"], "large")

    def test_reserved_duct_and_invalid_empty_template(self):
        data = example()
        data["duct_banks"][0]["config"]["ducts"][0]["reserved"] = True
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["duct_assignment_conflicts"], 2)
        data = example()
        data["duct_banks"][0]["config"]["ducts"][0]["occupied"] = "no"
        with self.assertRaisesRegex(InputError, "boolean"):
            optimize_shared_thermal_project(data)

    def test_parallel_set_current_division(self):
        data = example()
        data["circuits"] = data["circuits"][:1]
        data["paths"][0]["segments"] = data["paths"][0]["segments"][:1]
        candidate = data["circuits"][0]["options"][1]
        candidate["sets"] = 2
        candidate["duct_assignments"][0]["duct_ids"] = ["D1", "D2"]
        candidate["tray_assignments"][0]["additional_cables"][0]["count"] = 2
        data["circuits"][0]["options"] = [candidate]
        result = optimize_shared_thermal_project(data)
        ducts = result["lowest_cost_passing_combination"]["duct_banks"][0]["report"]["inputs"]["ducts"]
        self.assertEqual([d["conductor"]["operating_current_a"] for d in ducts], [50, 50])
        self.assertEqual([d["conductor"]["design_current_a"] for d in ducts], [124, 124])

    def test_path_and_quantity_break_are_evaluated_per_combination(self):
        data = example()
        for circuit in data["circuits"]:
            circuit["design_current_a"] = 100
        data["circuits"][0]["options"][0]["drop_pct"] = 2.5
        data["circuits"][1]["options"][0]["drop_pct"] = 1
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["passing_combinations"], 1)
        self.assertEqual(result["lowest_cost_passing_combination"]["selected_options"][0]["option"], "large")
        data["circuits"][0]["options"][0]["drop_pct"] = 0.5
        data["circuits"][0]["options"][1]["cost_lines"][0].update({
            "quantity": 120, "material_usd_per_unit": 1,
        })
        data["quantity_break_ft"] = 220
        data["conductor_discount_fraction"] = 0.5
        result = optimize_shared_thermal_project(data)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual(best["selected_options"][0]["option"], "large")
        self.assertEqual(best["cost_ledger"]["listed_installed_usd"], "110.0")
        self.assertEqual(best["cost_ledger"]["quantity_break"], "applies")

    def test_unresolved_review_and_missing_inventory(self):
        data = example()
        data["circuits"][0]["options"][0]["independent_review"]["comparison"] = "inconclusive"
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["search_outcome"], "candidate_found_with_inconclusive_options")
        data["thermal_inventory_complete"] = False
        with self.assertRaisesRegex(InputError, "thermal_inventory_complete"):
            optimize_shared_thermal_project(data)

    def test_search_limit_and_route_consistency(self):
        data = example()
        data["circuits"][0]["options"][0]["tray_assignments"] = []
        with self.assertRaisesRegex(InputError, "same banks and trays"):
            optimize_shared_thermal_project(data)
        data = example()
        data["duct_banks"] = []
        data["circuits"] = data["circuits"][:1]
        data["paths"][0]["segments"] = data["paths"][0]["segments"][:1]
        for candidate in data["circuits"][0]["options"]:
            candidate["duct_assignments"] = []
        for index in range(13):
            circuit = copy.deepcopy(data["circuits"][0])
            circuit["id"] = f"X{index}"
            data["circuits"].append(circuit)
            data["paths"][0]["segments"].append({
                "circuit": circuit["id"], "cumulative_limit_pct": 100,
                "reset_before": False, "evidence": "test path",
            })
        with self.assertRaisesRegex(InputError, "search exceeds 10000"):
            optimize_shared_thermal_project(data)

    def test_harness_dispatch(self):
        class FakeSession:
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
        message = asyncio.run(Agent(session).run_tool(
            "optimize_shared_thermal_project", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["passing_combinations"], 1)

    def test_locked_rotor_path_changes_selected_candidate(self):
        data = calculated_example()
        first = data["circuits"][0]
        first["voltage_drop_cases"].append({
            "id": "locked", "vd_load_a": 600, "power_factor": 1,
            "circuit_limit_pct": 15, "evidence": "synthetic locked rotor",
        })
        first["options"][0]["voltage_segments"][0]["r_ohm_per_kft"] = 0.5
        data["paths"].append({
            "id": "locked rotor", "evidence": "synthetic path", "initial_voltage_v": 480,
            "initial_upstream_pct": 0, "segments": [{
                "circuit": "F1", "case_id": "locked", "cumulative_limit_pct": 5,
                "reset_before": False, "evidence": "synthetic limit",
            }],
        })
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["passing_combinations"], 1)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual(best["selected_options"][0]["option"], "large")
        locked = best["selected_options"][0]["voltage_drop_review"]["cases"][1]
        self.assertAlmostEqual(locked["drop_pct"], 100 * (3 ** 0.5) * 600 * 0.1 * 0.1 / 480)
        self.assertEqual(best["project_review"]["paths"][1]["segments"][0]["case_id"], "locked")

    def test_grounding_and_terminal_failures_exclude_options(self):
        data = calculated_example()
        candidate = data["circuits"][0]["options"][0]
        candidate["common_constraints"]["selected_egc_area_cmil"] = 11999
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["option_reviews"][0]["options"][0]["common_constraints_comparison"], "fail")
        self.assertEqual(result["lowest_cost_passing_combination"]["selected_options"][0]["option"], "large")
        candidate["common_constraints"]["selected_egc_area_cmil"] = 20000
        candidate["common_constraints"]["terminals"][0]["maximum_conductor_area_cmil"] = 149999
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["option_reviews"][0]["options"][0]["common_constraints_comparison"], "fail")
        self.assertEqual(result["lowest_cost_passing_combination"]["selected_options"][0]["option"], "large")

    def test_device_floor_uses_corrected_shared_thermal_ampacity(self):
        data = calculated_example()
        data["circuits"][0]["protection_basis"] = {
            "device_rating_a": 300, "device_floor_applies": True,
            "device_evidence": "synthetic device", "applicability_evidence": "synthetic rule",
        }
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["passing_combinations"], 1)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual(best["selected_options"][0]["option"], "large")
        self.assertEqual(best["ampacity_floor_reviews"][0]["device_floor_comparison"], "pass")
        self.assertEqual(result["device_floor_not_checked_circuits"], ["F2"])
        data["circuits"][0]["protection_basis"]["device_floor_applies"] = False
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["passing_combinations"], 2)
        self.assertEqual(result["lowest_cost_passing_combination"]["selected_options"][0]["option"], "cheap")
        data["circuits"][0]["protection_basis"]["device_floor_applies"] = None
        with self.assertRaisesRegex(InputError, "protection_basis inputs are incomplete"):
            optimize_shared_thermal_project(data)
        data["circuits"][0]["protection_basis"]["device_floor_applies"] = False
        data["circuits"][0]["protection_basis"]["device_rating_a"] = None
        with self.assertRaisesRegex(InputError, "protection_basis inputs are incomplete"):
            optimize_shared_thermal_project(data)

    def test_missing_case_and_inconsistent_constraints_rejected(self):
        data = calculated_example()
        data["circuits"][0]["voltage_drop_cases"].append({
            "id": "locked", "vd_load_a": 600, "power_factor": 0.5,
            "circuit_limit_pct": 15, "evidence": "synthetic",
        })
        with self.assertRaisesRegex(InputError, "not included in any path"):
            optimize_shared_thermal_project(data)
        data = calculated_example()
        data["circuits"][0]["options"][0]["common_constraints"]["sets"] = 2
        with self.assertRaisesRegex(InputError, "must match the option"):
            optimize_shared_thermal_project(data)
        data = example()
        data["require_calculated_checks"] = True
        with self.assertRaisesRegex(InputError, "requires calculated voltage-drop cases"):
            optimize_shared_thermal_project(data)

    def test_baseline_is_rechecked_for_each_viable_combination(self):
        data = audited_example()
        result = optimize_shared_thermal_project(data)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual(best["selected_options"][0]["option"], "large")
        self.assertEqual(best["grounding_baseline_reviews"][0]["review"]["baseline_comparison"], "pass")
        data["circuits"][1]["operating_current_a"] = 0
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["baseline_failed_combinations"], 1)
        self.assertEqual(result["lowest_cost_passing_combination"]["selected_options"][0]["option"], "cheap")

    def test_baseline_standardization_and_unresolved_candidates(self):
        data = audited_example()
        data["circuits"][0]["design_current_a"] = 100
        data["maximum_distinct_sizes"] = 1
        second = data["circuits"][1]["options"][0]
        second["phase_size"] = "250"
        second["phase_area_cmil"] = 250000
        second["rac_ohm_per_m"] = 0.00015
        second["common_constraints"]["phase_area_cmil"] = 250000
        second["common_constraints"]["ampacity_only_phase_area_cmil"] = 250000
        second["baseline_audit"]["candidates"] = [
            baseline_candidate("large", 250000, 0.00015),
        ]
        result = optimize_shared_thermal_project(data)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual(best["selected_options"][0]["option"], "large")
        comparisons = best["grounding_baseline_reviews"][0]["project_size_comparisons"]
        self.assertEqual(comparisons[0]["comparison"], "fail")
        data["circuits"][0]["options"][1]["baseline_audit"]["candidate_inventory_complete"] = False
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["search_outcome"], "inconclusive")
        self.assertEqual(result["baseline_inconclusive_combinations"], 1)

    def test_unresolved_baseline_does_not_claim_a_minimum(self):
        data = audited_example()
        data["circuits"][0]["design_current_a"] = 100
        data["circuits"][0]["options"][1]["baseline_audit"]["candidate_inventory_complete"] = False
        data["circuits"][0]["options"][1]["common_constraints"]["ampacity_only_phase_area_cmil"] = 150000
        result = optimize_shared_thermal_project(data)
        self.assertEqual(result["search_outcome"], "candidate_found_with_inconclusive_options")
        self.assertEqual(result["lowest_cost_passing_combination"]["selected_options"][0]["option"], "cheap")


if __name__ == "__main__":
    unittest.main()
