"""Tests for partial supplied-demand anchor screening."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.structural.anchors.anchor_screen import screen_anchor_demands
from engineering.structural.anchors.connection_readiness import assess_connection_readiness
from engineering.structural.steel_beams.beam_checks import InputError
from harness import Agent


def example():
    return {
        "connection_id": "base-1", "evidence": "synthetic connection",
        "capacity_basis": "ASD",
        "anchors": [
            {"id": "A", "tension_capacity_lb": 1000, "shear_capacity_lb": 500, "evidence": "synthetic limits"},
            {"id": "B", "tension_capacity_lb": 2000, "shear_capacity_lb": 400, "evidence": "synthetic limits"},
        ],
        "combinations": [{
            "id": "wind", "basis": "ASD", "evidence": "synthetic combination",
            "demands": [
                {"anchor_id": "A", "tension_lb": 1000, "shear_x_lb": -300, "shear_y_lb": 400,
                 "evidence": "synthetic coincident forces"},
                {"anchor_id": "B", "tension_lb": 0, "shear_x_lb": 0, "shear_y_lb": 0,
                 "evidence": "synthetic coincident forces"},
            ],
        }],
    }


class AnchorScreenTests(unittest.TestCase):
    def test_coincident_force_comparison_and_equality(self):
        result = screen_anchor_demands(example())
        anchor_a, anchor_b = result["combinations"][0]["demands"]
        self.assertEqual(result["status"], "partial")
        self.assertEqual(anchor_a["shear_resultant_lb"], 500)
        self.assertEqual([x["status"] for x in anchor_a["checks"]], ["pass", "pass"])
        self.assertEqual([x["utilization"] for x in anchor_a["checks"]], [1, 1])
        self.assertEqual(anchor_a["interaction_status"], "not_evaluated")
        self.assertEqual(anchor_b["checks"][0]["utilization"], 0)
        self.assertIn("Independent passes do not constitute anchor design", result["limitations"])

    def test_separate_failure_and_no_cross_case_combining(self):
        data = example()
        second = copy.deepcopy(data["combinations"][0])
        second["id"] = "other"
        second["demands"][0]["tension_lb"] = 1001
        second["demands"][0]["shear_x_lb"] = 0
        second["demands"][0]["shear_y_lb"] = 0
        second["demands"][1]["shear_x_lb"] = -401
        data["combinations"].append(second)
        first, second = screen_anchor_demands(data)["combinations"]
        self.assertEqual(first["demands"][0]["checks"][0]["status"], "pass")
        self.assertEqual(second["demands"][0]["checks"][0]["status"], "fail")
        self.assertEqual(second["demands"][0]["checks"][1]["status"], "pass")
        self.assertEqual(second["demands"][1]["checks"][1]["status"], "fail")

    def test_invalid_missing_and_duplicate_inputs(self):
        for case in ("duplicate_demand", "unknown", "basis", "capacity",
                     "negative_tension", "nonfinite", "duplicate_anchor"):
            data = copy.deepcopy(example())
            combo = data["combinations"][0]
            if case == "duplicate_demand":
                combo["demands"].append(copy.deepcopy(combo["demands"][0]))
            elif case == "unknown":
                combo["demands"][0]["anchor_id"] = "C"
            elif case == "basis":
                combo["basis"] = "LRFD"
            elif case == "capacity":
                data["anchors"][0]["shear_capacity_lb"] = 0
            elif case == "negative_tension":
                combo["demands"][0]["tension_lb"] = -1
            elif case == "nonfinite":
                combo["demands"][0]["shear_x_lb"] = float("nan")
            else:
                data["anchors"][1]["id"] = "A"
            with self.subTest(case=case), self.assertRaises(InputError):
                screen_anchor_demands(data)

    def test_missing_demands_and_capacities_leave_independent_checks_available(self):
        data = example()
        del data["anchors"][0]["tension_capacity_lb"]
        data["combinations"][0]["demands"][0]["shear_y_lb"] = None
        data["combinations"][0]["demands"].pop()
        report = screen_anchor_demands(data)
        demand = report["combinations"][0]["demands"][0]
        self.assertEqual([check["status"] for check in demand["checks"]], ["not_evaluated", "not_evaluated"])
        self.assertIsNone(demand["shear_resultant_lb"])
        self.assertEqual(report["combinations"][0]["missing_anchor_demands"], ["B"])
        self.assertEqual(len(report["missing_inputs"]), 3)
        data["anchors"][0]["tension_capacity_lb"] = 1000
        report = screen_anchor_demands(data)
        self.assertEqual(report["combinations"][0]["demands"][0]["checks"][0]["status"], "pass")
        self.assertEqual(report["combinations"][0]["demands"][0]["checks"][1]["status"], "not_evaluated")
        data["combinations"][0]["demands"][0]["shear_y_lb"] = 400
        data["combinations"][0]["demands"].append(example()["combinations"][0]["demands"][1])
        report = screen_anchor_demands(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual([check["status"] for check in report["combinations"][0]["demands"][0]["checks"]],
                         ["pass", "pass"])

    def test_missing_evidence_keeps_demands_and_other_anchor_checks(self):
        data = example()
        del data["anchors"][0]["evidence"]
        report = screen_anchor_demands(data)
        first, second = report["combinations"][0]["demands"]
        self.assertIn({"anchor_id": "A", "field": "evidence"}, report["missing_inputs"])
        self.assertEqual(first["shear_resultant_lb"], 500)
        self.assertEqual(first["checks"][0]["utilization"], 1)
        self.assertTrue(all(check["status"] == "not_evaluated" for check in first["checks"]))
        self.assertTrue(all(check["status"] == "pass" for check in second["checks"]))
        data["anchors"][0]["evidence"] = "synthetic limits"
        data["combinations"][0]["demands"][0]["evidence"] = None
        report = screen_anchor_demands(data)
        self.assertIn({"combination_id": "wind", "anchor_id": "A", "field": "evidence"},
                      report["missing_inputs"])
        self.assertTrue(all(check["status"] == "not_evaluated"
                            for check in report["combinations"][0]["demands"][0]["checks"]))
        data["combinations"][0]["demands"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            screen_anchor_demands(data)

    def test_missing_combination_or_connection_evidence_withholds_only_affected_checks(self):
        data = example()
        second = copy.deepcopy(data["combinations"][0])
        second["id"] = "other"
        second["demands"][0]["tension_lb"] = 1001
        data["combinations"].append(second)
        del data["combinations"][0]["evidence"]
        data["combinations"][0]["demands"][0]["tension_lb"] = 1001
        report = screen_anchor_demands(data)
        self.assertIn({"combination_id": "wind", "field": "evidence"}, report["missing_inputs"])
        first, second = report["combinations"]
        self.assertEqual(first["demands"][0]["shear_resultant_lb"], 500)
        self.assertEqual(first["demands"][0]["checks"][0]["utilization"], 1.001)
        self.assertTrue(all(c["status"] == "not_evaluated" for d in first["demands"] for c in d["checks"]))
        self.assertEqual(second["demands"][0]["checks"][0]["status"], "fail")
        del data["evidence"]
        report = screen_anchor_demands(data)
        self.assertIn({"field": "evidence"}, report["missing_inputs"])
        self.assertTrue(all(c["status"] == "not_evaluated"
                            for combo in report["combinations"] for d in combo["demands"] for c in d["checks"]))
        data["combinations"][1]["evidence"] = ""
        with self.assertRaises(InputError):
            screen_anchor_demands(data)

    def test_missing_demand_inventory_remains_unknown(self):
        data = example()
        data["combinations"][0]["demands"] = None
        report = screen_anchor_demands(data)
        self.assertIn({"combination_id": "wind", "field": "demands"}, report["missing_inputs"])
        self.assertEqual(report["combinations"][0]["missing_anchor_demands"], ["A", "B"])
        self.assertIsNone(report["combinations"][0]["demands"])
        data["combinations"][0]["demands"] = []
        report = screen_anchor_demands(data)
        self.assertNotIn({"combination_id": "wind", "field": "demands"}, report["missing_inputs"])
        self.assertEqual(report["combinations"][0]["demands"], [])
        data["combinations"][0]["demands"] = "invalid"
        with self.assertRaises(InputError):
            screen_anchor_demands(data)

    def test_harness_dispatch_and_no_output_on_invalid_input(self):
        class FakeSession:
            def __init__(self):
                self.data = example()
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        args = {"input_path": "in.yaml", "output_path": "out.json"}
        message = asyncio.run(Agent(session).run_tool("screen_anchor_demands", args))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["combinations"][0]["demands"][0]["interaction_status"],
                         "not_evaluated")
        session.writes.clear()
        session.data["combinations"][0]["demands"].pop()
        message = asyncio.run(Agent(session).run_tool("screen_anchor_demands", args))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["combinations"][0]["missing_anchor_demands"], ["B"])
        session.data["combinations"][0]["evidence"] = None
        message = asyncio.run(Agent(session).run_tool("screen_anchor_demands", args))
        report = json.loads(session.writes["out.json"])
        self.assertIn("Checker status: partial", message)
        self.assertEqual(report["combinations"][0]["demands"][0]["checks"][0]["status"], "not_evaluated")
        session.writes.clear()
        session.data["anchors"][0]["shear_capacity_lb"] = 0
        message = asyncio.run(Agent(session).run_tool("screen_anchor_demands", args))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})


class ConnectionReadinessTests(unittest.TestCase):
    def test_partial_items_keep_available_descriptions_and_report_unknown_scope(self):
        data = {"connection_id": "support-1", "items": {
            "wind": {"details": "Wind loads noted"},
            "seismic": {"evidence": "Drawing S1"},
            "connection_detail": None,
        }}
        report = assess_connection_readiness(data)
        self.assertIn("support_type", report["missing_inputs"])
        self.assertIsNone(report["support_type"])
        self.assertEqual(set(report["support_checklists"]), {"steel", "concrete"})
        common = {item["id"]: item for item in report["common"]}
        self.assertEqual(common["wind"]["status"], "incomplete")
        self.assertEqual(common["wind"]["details"], "Wind loads noted")
        self.assertEqual(common["wind"]["missing_inputs"], ["evidence"])
        self.assertEqual(common["seismic"]["missing_inputs"], ["details"])
        self.assertEqual(common["connection_detail"]["status"], "incomplete")
        self.assertEqual(common["design_criteria"]["status"], "missing")
        data["items"]["wind"]["evidence"] = ""
        with self.assertRaises(InputError):
            assess_connection_readiness(data)

    def test_unknown_item_inventory_is_distinct_from_empty_inventory(self):
        data = {"connection_id": "support-1", "support_type": "steel", "items": None}
        report = assess_connection_readiness(data)
        self.assertIn("items", report["missing_inputs"])
        self.assertTrue(all(item["status"] == "unknown_inventory" for item in report["common"]))
        data["items"] = {}
        report = assess_connection_readiness(data)
        self.assertNotIn("items", report["missing_inputs"])
        self.assertTrue(all(item["status"] == "missing" for item in report["common"]))

    def test_selected_branch_and_unverified_evidence(self):
        data = {
            "connection_id": "support-1", "support_type": "steel",
            "items": {
                "support_identification": {"details": "Steel beam", "evidence": "Drawing S-1"},
                "steel_welds": {"details": "No welds specified", "evidence": "Drawing S-1"},
            },
        }
        result = assess_connection_readiness(data)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(set(result["support_checklists"]), {"steel"})
        self.assertEqual(result["common"][0]["status"], "supplied_unverified")
        self.assertEqual(result["common"][0]["evidence"], "Drawing S-1")
        self.assertEqual(result["common"][1]["status"], "missing")
        weld = next(item for item in result["support_checklists"]["steel"]
                    if item["id"] == "steel_welds")
        self.assertEqual(weld["status"], "supplied_unverified")
        data["support_type"] = "concrete"
        result = assess_connection_readiness(data)
        self.assertEqual(set(result["support_checklists"]), {"concrete"})
        self.assertTrue(all(item["status"] == "missing"
                            for item in result["support_checklists"]["concrete"]))

    def test_unknown_reports_both_and_complete_inventory_is_still_partial(self):
        data = {"connection_id": "support-1", "support_type": "unknown", "items": {}}
        result = assess_connection_readiness(data)
        self.assertEqual(set(result["support_checklists"]), {"steel", "concrete"})
        entries = result["common"] + [
            item for branch in result["support_checklists"].values() for item in branch
        ]
        data["items"] = {
            item["id"]: {"details": "synthetic detail", "evidence": "synthetic source"}
            for item in entries
        }
        result = assess_connection_readiness(data)
        self.assertEqual(result["status"], "partial")
        self.assertIn("not a readiness determination", result["limitations"])
        self.assertTrue(all(item["status"] == "supplied_unverified"
                            for item in result["common"]))

    def test_invalid_inputs_and_harness_dispatch(self):
        data = {"connection_id": "support-1", "support_type": "unknown", "items": {}}
        for change in (
            {"support_type": "wood"},
            {"items": {"unknown_field": {"details": "x", "evidence": "y"}}},
            {"items": {"wind": {"details": "x", "evidence": ""}}},
        ):
            with self.subTest(change=change), self.assertRaises(InputError):
                assess_connection_readiness({**data, **change})

        class FakeSession:
            def __init__(self):
                self.data = data
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        args = {"input_path": "in.yaml", "output_path": "out.json"}
        message = asyncio.run(Agent(session).run_tool("assess_connection_readiness", args))
        self.assertIn("Checker status: partial", message)
        report = json.loads(session.writes["out.json"])
        self.assertEqual(set(report["support_checklists"]), {"steel", "concrete"})
        session.data["items"] = {"wind": {"details": "Wind loads noted"}}
        message = asyncio.run(Agent(session).run_tool("assess_connection_readiness", args))
        report = json.loads(session.writes["out.json"])
        wind = next(row for row in report["common"] if row["id"] == "wind")
        self.assertIn("Checker status: partial", message)
        self.assertEqual(wind["status"], "incomplete")
        self.assertEqual(wind["details"], "Wind loads noted")
        session.writes.clear()
        session.data["support_type"] = "wood"
        message = asyncio.run(Agent(session).run_tool("assess_connection_readiness", args))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})


if __name__ == "__main__":
    unittest.main()
