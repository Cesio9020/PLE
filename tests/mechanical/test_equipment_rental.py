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

    def test_harness_dispatch_and_input_protection(self):
        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "review_equipment_rental", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", result)
        self.assertEqual(Decimal(json.loads(session.writes["out.json"])["total_rental_cost"]), 200)
        result = asyncio.run(agent.run_tool(
            "review_equipment_rental", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
