"""Tests for bounded joint interior-raceway selection."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.project_selection import optimize_raceway_project
from harness import Agent
from tests.electrical.test_cable_constraints import selection_example


def option(circuit, ident, size, area, quantity, price):
    source = selection_example()["candidates"][0]
    source["raceway_check"]["circuit"] = circuit
    source["constraints"]["circuit"] = circuit
    source["constraints"]["phase_area_cmil"] = area
    return {
        "id": ident, "phase_size": size, "raceway_check": source["raceway_check"],
        "constraints": source["constraints"],
        "cost_lines": [{
            "id": "conductor", "category": "conductor", "quantity": quantity,
            "material_usd_per_unit": price, "labor_usd_per_unit": 0, "evidence": "test pricing",
        }],
    }


def example():
    return {
        "evidence": "test circuit inventory, path, and prices",
        "count_above_cmil": 83692, "maximum_distinct_sizes": 1, "maximum_sets": 6,
        "quantity_break_ft": 1000, "conductor_discount_fraction": 0.06,
        "circuit_inventory_complete": True, "cost_inventory_complete": True, "paths_complete": True,
        "fixed_cost_lines": [],
        "circuits": [
            {"id": "F1", "options": [
                option("F1", "small", "150", 150000, 10, 1),
                option("F1", "large", "250", 250000, 10, 1.5),
            ]},
            {"id": "F2", "options": [option("F2", "large", "250", 250000, 10, 0.1)]},
        ],
        "paths": [{
            "id": "load", "evidence": "test path", "initial_voltage_v": 480,
            "initial_upstream_pct": 0,
            "segments": [
                {"circuit": "F1", "cumulative_limit_pct": 5, "reset_before": False,
                 "evidence": "test feeder"},
                {"circuit": "F2", "cumulative_limit_pct": 5, "reset_before": False,
                 "evidence": "test branch"},
            ],
        }],
    }


class ProjectSelectionTests(unittest.TestCase):
    def test_selects_jointly_for_size_standardization(self):
        result = optimize_raceway_project(example())
        self.assertEqual(result["combinations_examined"], 2)
        self.assertEqual(result["passing_combinations"], 1)
        best = result["lowest_cost_passing_combination"]
        self.assertEqual([x["option"] for x in best["selected_options"]], ["large", "large"])
        self.assertEqual(best["cost_ledger"]["listed_installed_usd"], "16.0")

    def test_recomputes_shared_path_not_candidate_upstream(self):
        data = example()
        data["maximum_distinct_sizes"] = 2
        data["circuits"][0]["options"][0]["raceway_check"]["r_ohm_per_kft"] = 0.15
        data["paths"][0]["segments"][1]["cumulative_limit_pct"] = 1.6
        result = optimize_raceway_project(data)
        self.assertEqual(result["passing_combinations"], 1)
        self.assertEqual(result["lowest_cost_passing_combination"]["selected_options"][0]["option"], "large")
        # A stale individual upstream comparison fails even for the accepted option.
        review = result["lowest_cost_passing_combination"]["selected_options"][0]["raceway_review"]
        self.assertEqual(review["cumulative_drop_comparison"], "pass")
        data["circuits"][0]["options"][1]["raceway_check"]["upstream_drop_pct"] = 50
        result = optimize_raceway_project(data)
        review = result["lowest_cost_passing_combination"]["selected_options"][0]["raceway_review"]
        self.assertEqual(review["cumulative_drop_comparison"], "fail")
        self.assertEqual(result["passing_combinations"], 1)

    def test_quantity_break_is_joint_and_can_change_choice(self):
        data = example()
        data["maximum_distinct_sizes"] = 2
        data["quantity_break_ft"] = 22
        data["conductor_discount_fraction"] = 0.5
        data["circuits"][0]["options"][1]["cost_lines"][0].update({
            "quantity": 12, "material_usd_per_unit": 1,
        })
        best = optimize_raceway_project(data)["lowest_cost_passing_combination"]
        self.assertEqual(best["selected_options"][0]["option"], "large")
        self.assertEqual(best["cost_ledger"]["listed_installed_usd"], "6.50")
        self.assertEqual(best["cost_ledger"]["quantity_break"], "applies")

    def test_inconclusive_options_are_excluded_and_reported(self):
        data = example()
        data["circuits"][0]["options"][0]["constraints"]["raceway"]["inventory_complete"] = False
        result = optimize_raceway_project(data)
        self.assertTrue(result["inconclusive_options_excluded"])
        self.assertEqual(result["search_outcome"], "candidate_found_with_inconclusive_options")
        self.assertEqual(result["individual_screen"][0]["options"][0]["implemented_checks"], "inconclusive")
        self.assertEqual(result["combinations_examined"], 1)

    def test_no_passing_choice_distinguishes_unresolved(self):
        data = example()
        data["maximum_distinct_sizes"] = 1
        data["circuits"][0]["options"][1]["constraints"]["raceway"]["inventory_complete"] = False
        result = optimize_raceway_project(data)
        self.assertIsNone(result["lowest_cost_passing_combination"])
        self.assertEqual(result["search_outcome"], "inconclusive")
        data["circuits"][0]["options"][1]["constraints"]["raceway"]["inventory_complete"] = True
        data["circuits"][0]["options"][1]["constraints"]["egc_material"] = "aluminum"
        result = optimize_raceway_project(data)
        self.assertEqual(result["search_outcome"], "no_combination_passes_implemented_checks")

    def test_search_limit_and_uncovered_circuit_are_errors(self):
        data = example()
        data["paths"][0]["segments"].pop()
        with self.assertRaisesRegex(InputError, "every listed circuit"):
            optimize_raceway_project(data)
        data = example()
        for index in range(13):
            circuit = copy.deepcopy(data["circuits"][0])
            circuit["id"] = f"X{index}"
            for item in circuit["options"]:
                item["raceway_check"]["circuit"] = circuit["id"]
                item["constraints"]["circuit"] = circuit["id"]
            data["circuits"].append(circuit)
            data["paths"][0]["segments"].append({
                "circuit": circuit["id"], "cumulative_limit_pct": 100,
                "reset_before": False, "evidence": "test path",
            })
        with self.assertRaisesRegex(InputError, "search exceeds 10000"):
            optimize_raceway_project(data)

    def test_incomplete_project_inputs_are_rejected(self):
        data = example()
        data["cost_inventory_complete"] = False
        with self.assertRaisesRegex(InputError, "cost_inventory_complete"):
            optimize_raceway_project(data)
        data = example()
        data["circuits"][0]["options"][0]["cost_lines"][0]["quantity"] = None
        with self.assertRaisesRegex(InputError, "cost inputs are incomplete"):
            optimize_raceway_project(data)
        data = example()
        data["circuits"][0]["options"][0]["raceway_check"]["ambient_c"] = None
        with self.assertRaisesRegex(InputError, "raceway_check inputs are incomplete"):
            optimize_raceway_project(data)
        data = example()
        del data["circuits"][0]["options"][0]["constraints"]["terminals"]
        with self.assertRaisesRegex(InputError, "constraints inputs are incomplete"):
            optimize_raceway_project(data)
        data = example()
        data["quantity_break_ft"] = None
        with self.assertRaisesRegex(InputError, "cost inputs are incomplete"):
            optimize_raceway_project(data)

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
            "optimize_raceway_project", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["passing_combinations"], 1)


if __name__ == "__main__":
    unittest.main()
