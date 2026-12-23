"""Tests for partial equipment-rental apportionment."""

import asyncio
import copy
import json
import unittest
from decimal import Decimal

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.pcw_flushing.equipment_rental import review_equipment_rental
from harness import Agent


def example():
    return {
        "basis_evidence": "synthetic rental rules",
        "units": [{"id": "S1", "daily_rate": 100, "evidence": "synthetic quote"}],
        "activities": [
            {"id": "a", "unit_id": "S1", "circuit_id": "C1", "start_h": 23, "finish_h": 25,
             "evidence": "synthetic programme"},
            {"id": "b", "unit_id": "S1", "circuit_id": "C1", "start_h": 24.5, "finish_h": 25,
             "evidence": "synthetic programme"},
            {"id": "c", "unit_id": "S1", "circuit_id": "C2", "start_h": 25, "finish_h": 28,
             "evidence": "synthetic programme"},
        ],
    }


class EquipmentRentalTests(unittest.TestCase):
    def test_missing_activity_times_preserve_other_units_but_withhold_affected_allocations(self):
        data = example()
        data["units"].append({"id": "S2", "daily_rate": 50, "evidence": "quote"})
        data["activities"].append({"id": "d", "unit_id": "S2", "circuit_id": "C3",
                                   "start_h": 24, "finish_h": 28, "evidence": "schedule"})
        data["activities"].append({"id": "e", "unit_id": "S1", "circuit_id": "C3",
                                   "start_h": 30, "finish_h": None, "evidence": "schedule"})
        report = review_equipment_rental(data)
        self.assertIn({"activity_id": "e", "field": "finish_h"}, report["missing_inputs"])
        self.assertEqual(report["activities"][-1]["start_h"], "30.0")
        self.assertIsNone(report["activities"][-1]["finish_h"])
        self.assertIsNone(report["total_rental_cost"])
        self.assertEqual(Decimal(report["known_rental_cost"]), 250)
        self.assertFalse(report["conflicts_complete"])
        for day in report["unit_days"]:
            if day["unit_id"] == "S1":
                self.assertTrue(all(row["allocated_cost"] is None for row in day["allocations"]))
        allocations = {row["circuit_id"]: row for row in report["circuit_allocations"]}
        self.assertIsNone(allocations["C3"]["allocated_cost"])
        self.assertEqual(Decimal(allocations["C3"]["known_allocated_cost"]), 50)
        data["activities"][-1]["finish_h"] = 31
        report = review_equipment_rental(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertTrue(report["conflicts_complete"])
        self.assertEqual(Decimal(report["total_rental_cost"]), 250)
        data["activities"][-1]["start_h"] = -1
        data["activities"][-1]["finish_h"] = None
        with self.assertRaises(InputError):
            review_equipment_rental(data)

    def test_incomplete_activity_retains_known_conflicts_and_unaffected_allocations(self):
        data = example()
        data["activities"][2]["start_h"] = 24.5
        data["units"].append({"id": "S2", "daily_rate": 50, "evidence": "quote"})
        data["activities"].append({"id": "d", "unit_id": "S2", "circuit_id": "C4",
                                   "start_h": 24, "finish_h": 28, "evidence": "schedule"})
        data["activities"].append({"id": "e", "unit_id": "S1", "circuit_id": "C3",
                                   "finish_h": 50, "evidence": "schedule"})
        report = review_equipment_rental(data)
        self.assertEqual(report["conflict_count"], 1)
        self.assertFalse(report["conflicts_complete"])
        allocations = {row["circuit_id"]: row for row in report["circuit_allocations"]}
        self.assertEqual(Decimal(allocations["C4"]["allocated_cost"]), 50)
        self.assertIsNone(allocations["C3"]["allocated_cost"])
        self.assertIn({"activity_id": "e", "field": "start_h"}, report["missing_inputs"])

    def test_calendar_boundaries_overlap_merge_and_allocation(self):
        result = review_equipment_rental(example())
        self.assertEqual(result["total_rental_cost"], "200.0")
        self.assertEqual(result["conflict_count"], 0)
        first, second = result["unit_days"]
        self.assertEqual((first["day"], second["day"]), (0, 1))
        self.assertEqual(Decimal(first["allocations"][0]["hours"]), 1)
        allocations = {row["circuit_id"]: row for row in second["allocations"]}
        self.assertEqual(Decimal(allocations["C1"]["hours"]), 1)
        self.assertEqual(Decimal(allocations["C1"]["allocated_cost"]), 25)
        self.assertEqual(Decimal(allocations["C2"]["allocated_cost"]), 75)
        self.assertEqual(result["activities"][0]["evidence"], "synthetic programme")

    def test_conflicting_unit_use_is_reported(self):
        data = example()
        data["activities"][2]["start_h"] = 24.5
        result = review_equipment_rental(data)
        self.assertEqual(result["conflict_count"], 1)
        self.assertEqual(result["conflict_examples"][0]["circuits"], ["C1", "C2"])
        self.assertEqual(result["conflict_examples"][0]["finish_h"], "25.0")
        self.assertEqual(result["status"], "partial")

    def test_multiple_units_are_charged_independently(self):
        data = example()
        data["units"].append({"id": "S2", "daily_rate": 50, "evidence": "synthetic quote"})
        data["activities"].append({"id": "d", "unit_id": "S2", "circuit_id": "C2",
                                   "start_h": 24, "finish_h": 28, "evidence": "synthetic schedule"})
        result = review_equipment_rental(data)
        self.assertEqual(Decimal(result["total_rental_cost"]), 250)
        totals = {row["circuit_id"]: Decimal(row["allocated_cost"])
                  for row in result["circuit_allocations"]}
        self.assertEqual(totals, {"C1": Decimal(125), "C2": Decimal(125)})

    def test_boundary_and_invalid_inputs(self):
        data = example()
        data["activities"] = [dict(data["activities"][0], start_h=0, finish_h=24)]
        result = review_equipment_rental(data)
        self.assertEqual(len(result["unit_days"]), 1)
        self.assertEqual(result["unit_days"][0]["day"], 0)
        for edit in ("unknown_unit", "negative_time", "zero_duration", "duplicate_id"):
            data = copy.deepcopy(example())
            if edit == "unknown_unit":
                data["activities"][0]["unit_id"] = "missing"
            elif edit == "negative_time":
                data["activities"][0]["start_h"] = -1
            elif edit == "zero_duration":
                data["activities"][0]["finish_h"] = 23
            else:
                data["activities"][1]["id"] = "A"
            with self.subTest(edit=edit), self.assertRaises(InputError):
                review_equipment_rental(data)

    def test_missing_rate_keeps_activity_and_known_allocations(self):
        data = example()
        del data["units"][0]["daily_rate"]
        data["units"].append({"id": "S2", "daily_rate": 50, "evidence": "synthetic quote"})
        data["activities"].append({"id": "d", "unit_id": "S2", "circuit_id": "C2",
                                   "start_h": 24, "finish_h": 28, "evidence": "synthetic schedule"})
        report = review_equipment_rental(data)
        self.assertEqual(report["missing_inputs"], [{"unit_id": "S1", "field": "daily_rate"}])
        self.assertEqual(len(report["unit_days"]), 3)
        self.assertIsNone(report["total_rental_cost"])
        self.assertEqual(Decimal(report["known_rental_cost"]), 50)
        allocations = {row["circuit_id"]: row for row in report["circuit_allocations"]}
        self.assertIsNone(allocations["C2"]["allocated_cost"])
        self.assertEqual(Decimal(allocations["C2"]["known_allocated_cost"]), 50)
        data["units"][0]["daily_rate"] = 100
        report = review_equipment_rental(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(Decimal(report["total_rental_cost"]), 250)
        data["units"][0]["daily_rate"] = -1
        with self.assertRaises(InputError):
            review_equipment_rental(data)

    def test_harness_dispatch_and_input_protection(self):
        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}
                self.data = example()

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "review_equipment_rental", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", result)
        self.assertEqual(Decimal(json.loads(session.writes["out.json"])["total_rental_cost"]), 200)
        session.data["units"][0]["daily_rate"] = None
        result = asyncio.run(agent.run_tool(
            "review_equipment_rental", {"input_path": "in.yaml", "output_path": "partial.json"}))
        self.assertIn("Checker status: partial", result)
        report = json.loads(session.writes["partial.json"])
        self.assertIsNone(report["total_rental_cost"])
        self.assertEqual(report["missing_inputs"][0]["unit_id"], "S1")
        result = asyncio.run(agent.run_tool(
            "review_equipment_rental", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
