"""Tests for bounded, scenario-dependent power and data availability."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.interconnection.dependency_review import review_power_data_dependencies
from harness import Agent


def example():
    return {
        "scenario": "POI open", "scenario_evidence": "test operating condition",
        "horizon_hours": 6, "inventory_complete": True,
        "inventory_evidence": "synthetic graph complete",
        "nodes": [
            {"id": "poi", "kind": "source", "state": "unavailable", "evidence": "open at start"},
            {"id": "ups", "kind": "dependent", "evidence": "UPS output",
             "dependencies": [{"node": "poi", "kind": "power", "evidence": "station supply"}],
             "backup_hours": 5.5, "backup_evidence": "test runtime"},
            {"id": "inverter", "kind": "dependent", "evidence": "controller",
             "dependencies": [{"node": "poi", "kind": "power", "evidence": "inverter AC"}],
             "backup_hours": 0, "backup_evidence": "no alternate source"},
            {"id": "telemetry", "kind": "dependent", "evidence": "valid point path",
             "dependencies": [{"node": "ups", "kind": "power", "evidence": "RTU"},
                              {"node": "inverter", "kind": "data", "evidence": "point source"}],
             "backup_hours": 0, "backup_evidence": "no fresh data backup"},
        ],
        "required_nodes": ["ups", "telemetry"],
    }


def by_id(report, ident):
    return next(node for node in report["nodes"] if node["id"] == ident)


class DependencyReviewTests(unittest.TestCase):
    def test_backup_does_not_restore_data_and_loss_propagates(self):
        report = review_power_data_dependencies(example())
        self.assertEqual(report["comparison"], "modeled_loss_by_horizon")
        self.assertEqual(by_id(report, "ups")["earliest_loss_hours"], 5.5)
        self.assertEqual(by_id(report, "telemetry")["latest_loss_hours"], 0)
        self.assertEqual(by_id(report, "telemetry")["dependencies"][1]["kind"], "data")

    def test_horizon_boundary_and_unavailable_source(self):
        data = example()
        data["required_nodes"] = ["ups"]
        data["horizon_hours"] = 5.5
        self.assertEqual(review_power_data_dependencies(data)["comparison"], "modeled_loss_by_horizon")
        data["horizon_hours"] = 5.49
        self.assertEqual(review_power_data_dependencies(data)["comparison"], "modeled_available_at_horizon")
        data["inventory_complete"] = False
        self.assertEqual(review_power_data_dependencies(data)["comparison"], "inconclusive")
        data["nodes"][0]["state"] = "available"
        result = by_id(review_power_data_dependencies(data), "ups")
        self.assertTrue(result["earliest_loss_unbounded"])
        self.assertIsNone(result["earliest_loss_hours"])

    def test_unknown_source_and_backup_do_not_become_success(self):
        data = example()
        data["nodes"][0]["state"] = "unknown"
        report = review_power_data_dependencies(data)
        self.assertEqual(report["comparison"], "inconclusive")
        self.assertEqual(by_id(report, "ups")["earliest_loss_hours"], 5.5)
        self.assertTrue(by_id(report, "ups")["latest_loss_unbounded"])
        data["nodes"][0]["state"] = "unavailable"
        data["nodes"][1]["backup_hours"] = None
        data["required_nodes"] = ["ups"]
        self.assertEqual(review_power_data_dependencies(data)["comparison"], "inconclusive")

    def test_backup_chain_and_dominating_known_failure(self):
        data = example()
        data["nodes"][2]["backup_hours"] = 2
        data["nodes"][3]["backup_hours"] = 1
        data["required_nodes"] = ["telemetry"]
        self.assertEqual(by_id(review_power_data_dependencies(data), "telemetry")["earliest_loss_hours"], 3)
        data["nodes"][1]["backup_hours"] = None
        self.assertEqual(by_id(review_power_data_dependencies(data), "telemetry")["latest_loss_hours"], 3)

    def test_missing_node_inputs_are_flagged_and_known_results_still_calculate(self):
        data = example()
        del data["nodes"][0]["state"]
        data["nodes"][1]["backup_hours"] = None
        del data["nodes"][2]["backup_hours"]
        report = review_power_data_dependencies(data)
        self.assertEqual(report["comparison"], "inconclusive")
        self.assertEqual(report["missing_inputs"], [
            {"node_id": "poi", "field": "state"},
            {"node_id": "ups", "field": "backup_hours"},
            {"node_id": "inverter", "field": "backup_hours"},
        ])
        self.assertEqual(by_id(report, "poi")["state"], "unknown")
        self.assertEqual(by_id(report, "ups")["earliest_loss_hours"], 0)
        self.assertEqual(by_id(report, "telemetry")["comparison"], "inconclusive")
        data["nodes"][0]["state"] = "unavailable"
        data["nodes"][2]["backup_hours"] = 0
        report = review_power_data_dependencies(data)
        self.assertEqual(report["comparison"], "modeled_loss_by_horizon")
        self.assertEqual(report["missing_inputs"], [{"node_id": "ups", "field": "backup_hours"}])
        data["nodes"][1]["backup_hours"] = 5.5
        self.assertEqual(review_power_data_dependencies(data)["missing_inputs"], [])

    def test_missing_inventory_confirmation_preserves_conditional_node_results(self):
        data = example()
        data["required_nodes"] = ["ups"]
        data["horizon_hours"] = 5
        del data["inventory_complete"]
        data["inventory_evidence"] = None
        report = review_power_data_dependencies(data)
        self.assertEqual(by_id(report, "ups")["earliest_loss_hours"], 5.5)
        self.assertEqual(by_id(report, "ups")["comparison"], "modeled_available_at_horizon")
        self.assertEqual(report["comparison"], "inconclusive")
        self.assertEqual(report["missing_inputs"], [
            {"node_id": None, "field": "inventory_complete"},
            {"node_id": None, "field": "inventory_evidence"},
        ])
        data["inventory_complete"] = True
        self.assertEqual(review_power_data_dependencies(data)["comparison"], "inconclusive")
        data["inventory_evidence"] = "reviewed graph"
        self.assertEqual(review_power_data_dependencies(data)["comparison"], "modeled_available_at_horizon")
        data["inventory_evidence"] = None
        data["horizon_hours"] = 6
        self.assertEqual(review_power_data_dependencies(data)["comparison"], "modeled_loss_by_horizon")
        data["inventory_evidence"] = ""
        with self.assertRaises(InputError):
            review_power_data_dependencies(data)
        data["inventory_evidence"] = "review"
        data["inventory_complete"] = "yes"
        with self.assertRaises(InputError):
            review_power_data_dependencies(data)

    def test_rejects_cycles_unknown_edges_and_duplicate_dependencies(self):
        data = example()
        data["nodes"][1]["dependencies"][0]["node"] = "telemetry"
        with self.assertRaisesRegex(InputError, "acyclic"):
            review_power_data_dependencies(data)
        data = example()
        data["nodes"][1]["dependencies"][0]["node"] = "missing"
        with self.assertRaisesRegex(InputError, "unknown dependency"):
            review_power_data_dependencies(data)
        data = example()
        data["nodes"][3]["dependencies"].append(copy.deepcopy(data["nodes"][3]["dependencies"][0]))
        with self.assertRaisesRegex(InputError, "duplicate dependency"):
            review_power_data_dependencies(data)

    def test_harness_dispatch_and_input_protection(self):
        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        session = Session()
        agent = Agent(session)
        response = asyncio.run(agent.run_tool("review_power_data_dependencies",
                               {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("not an authorization", response)
        self.assertEqual(json.loads(session.writes["out.json"])["comparison"], "modeled_loss_by_horizon")
        response = asyncio.run(agent.run_tool("review_power_data_dependencies",
                               {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ", response)


if __name__ == "__main__":
    unittest.main()
