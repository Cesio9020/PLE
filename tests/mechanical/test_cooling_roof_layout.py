"""Tests for partial roof layout checks."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.roof_layout import check_cooling_roof_layout
from harness import Agent


def example():
    return {
        "evidence": "synthetic plan and criteria", "equipment_zone_ft": [4, 4, 42, 26],
        "framing_zones": [
            {"id": "west", "rectangle_ft": [0, 0, 23, 30], "allowable_psf": 100, "evidence": "synthetic S"},
            {"id": "east", "rectangle_ft": [23, 0, 50, 30], "allowable_psf": 120, "evidence": "synthetic S"},
        ],
        "intakes": [{"id": "air", "point_ft": [61, 15], "evidence": "synthetic M"}],
        "obstructions": [{"id": "wall", "rectangle_ft": [42, 10, 43, 20], "evidence": "synthetic M"}],
        "cells": [
            {"id": "A", "rectangle_ft": [10, 10, 20, 20], "operating_weight_lb": 10000,
             "air_clearance_ft": 6, "evidence": "synthetic equipment"},
            {"id": "B", "rectangle_ft": [26, 10, 36, 20], "operating_weight_lb": 12000,
             "air_clearance_ft": 6, "evidence": "synthetic equipment"},
        ],
        "intake_clearance_ft": 25, "basin_clearance_ft": 4, "minimum_basin_clearance_ft": 4,
    }


class CoolingRoofLayoutTests(unittest.TestCase):
    def test_equal_limits_and_shared_clearance_area(self):
        result = check_cooling_roof_layout(example())
        first, second = result["cells"]
        self.assertEqual(first["framing_zone"]["zone_id"], "west")
        self.assertEqual(second["framing_zone"]["zone_id"], "east")
        self.assertEqual(first["framing_zone"]["status"], "pass")
        self.assertEqual(second["framing_zone"]["relative_margin"], 0)
        self.assertEqual(second["intakes"][0]["distance_ft"], 25)
        self.assertEqual(second["intakes"][0]["status"], "pass")
        self.assertEqual(second["obstructions"][0]["status"], "pass")
        self.assertEqual(result["cell_pairs"][0]["status"], "pass")
        self.assertEqual(result["basin_clearance"]["status"], "pass")
        self.assertEqual(result["roof_area"]["occupied_with_clearance_sqft"], 836)
        self.assertEqual(result["roof_area"]["relative_margin"], 0)

    def test_crossed_zones_and_overload(self):
        data = example()
        data["cells"][0]["rectangle_ft"] = [19, 10, 29, 20]
        data["cells"][1]["operating_weight_lb"] += 1
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["cells"][0]["framing_zone"]["status"], "fail")
        self.assertNotIn("pressure_psf", result["cells"][0]["framing_zone"])
        self.assertEqual(result["cells"][1]["framing_zone"]["status"], "fail")
        self.assertLess(result["cells"][1]["framing_zone"]["relative_margin"], 0)
        self.assertEqual(result["cell_pairs"][0]["status"], "fail")
        self.assertEqual(result["roof_area"]["status"], "not_evaluated")

    def test_published_zone_boundary_with_illustrative_cell(self):
        data = {
            "evidence": "Synthetic framing plan, equipment plan and submittal; illustrative placement",
            "equipment_zone_ft": [8, 8, 82, 52],
            "framing_zones": [
                {"id": "ZONE-S1", "rectangle_ft": [0, 0, 46, 60], "allowable_psf": 126, "evidence": "Synthetic framing plan"},
                {"id": "ZONE-S2", "rectangle_ft": [46, 0, 110, 60], "allowable_psf": 120, "evidence": "Synthetic framing plan"},
            ],
            "intakes": [
                {"id": "1", "point_ft": [108, 10], "evidence": "Synthetic equipment plan"},
                {"id": "2", "point_ft": [108, 50], "evidence": "Synthetic equipment plan"},
            ],
            "obstructions": [],
            "cells": [{"id": "test", "rectangle_ft": [14, 14, 24, 34], "operating_weight_lb": 23400,
                       "air_clearance_ft": 6, "evidence": "Synthetic submittal; illustrative location"}],
            "intake_clearance_ft": 25, "basin_clearance_ft": 4, "minimum_basin_clearance_ft": 4,
        }
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["cells"][0]["framing_zone"]["pressure_psf"], 117)
        self.assertAlmostEqual(result["structural_margin"]["relative_margin"], 9 / 126)
        data["cells"][0]["rectangle_ft"] = [41, 14, 51, 34]
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["cells"][0]["framing_zone"]["status"], "fail")
        self.assertEqual(result["structural_margin"]["status"], "not_evaluated")

    def test_clearance_failures(self):
        data = example()
        data["cells"][0]["rectangle_ft"] = [9, 10, 19, 20]
        data["intakes"][0]["point_ft"] = [60.9, 15]
        data["obstructions"][0]["rectangle_ft"] = [41.9, 10, 43, 20]
        data["basin_clearance_ft"] = 3.9
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["cells"][0]["equipment_zone_status"], "fail")
        self.assertEqual(result["cells"][1]["intakes"][0]["status"], "fail")
        self.assertEqual(result["cells"][1]["obstructions"][0]["status"], "fail")
        self.assertEqual(result["basin_clearance"]["status"], "fail")
        self.assertEqual(result["roof_area"]["status"], "not_evaluated")

    def test_missing_inventories_do_not_block_independent_checks(self):
        data = example()
        del data["framing_zones"]
        data["intakes"] = None
        data["obstructions"] = None
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["missing_inputs"], ["framing_zones", "intakes", "obstructions"])
        self.assertEqual(result["cells"][0]["framing_zone"]["status"], "not_evaluated")
        self.assertEqual(result["cells"][0]["support_pressure_psf"], 100)
        self.assertEqual(result["cells"][0]["intakes_status"], "not_evaluated")
        self.assertEqual(result["cells"][0]["obstructions_status"], "not_evaluated")
        self.assertEqual(result["cells"][0]["equipment_zone_status"], "pass")
        self.assertEqual(result["cell_pairs"][0]["status"], "pass")
        self.assertEqual(result["basin_clearance"]["status"], "pass")
        self.assertEqual(result["roof_area"]["status"], "not_evaluated")
        self.assertEqual(result["structural_margin"]["status"], "not_evaluated")
        data["obstructions"] = []
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["cells"][0]["obstructions_status"], "evaluated")
        self.assertEqual(result["roof_area"]["status"], "evaluated")

    def test_missing_load_inputs_keep_independent_pressures_and_checks(self):
        data = example()
        del data["cells"][0]["operating_weight_lb"]
        data["framing_zones"][1]["allowable_psf"] = None
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["missing_inputs"],
                         ["cells[A].operating_weight_lb", "framing_zones[east].allowable_psf"])
        self.assertIsNone(result["cells"][0]["support_pressure_psf"])
        self.assertEqual(result["cells"][0]["framing_zone"]["status"], "not_evaluated")
        self.assertEqual(result["cells"][1]["support_pressure_psf"], 120)
        self.assertEqual(result["cells"][1]["framing_zone"]["status"], "not_evaluated")
        self.assertEqual(result["cells"][1]["intakes"][0]["status"], "pass")
        self.assertEqual(result["roof_area"]["status"], "evaluated")
        self.assertEqual(result["structural_margin"]["status"], "not_evaluated")
        data["cells"][0]["operating_weight_lb"] = 10000
        data["framing_zones"][1]["allowable_psf"] = 120
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["missing_inputs"], [])
        self.assertEqual(result["cells"][1]["framing_zone"]["status"], "pass")
        self.assertEqual(result["structural_margin"]["status"], "evaluated")

    def test_missing_clearance_criteria_preserve_independent_results(self):
        data = example()
        del data["intake_clearance_ft"]
        data["basin_clearance_ft"] = None
        del data["cells"][0]["air_clearance_ft"]
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["missing_inputs"],
                         ["basin_clearance_ft", "cells[A].air_clearance_ft", "intake_clearance_ft"])
        first, second = result["cells"]
        self.assertEqual(first["support_pressure_psf"], 100)
        self.assertEqual(first["framing_zone"]["status"], "pass")
        self.assertEqual(first["equipment_zone_status"], "not_evaluated")
        self.assertEqual(first["obstructions"][0]["distance_ft"], 22)
        self.assertEqual(first["obstructions"][0]["status"], "not_evaluated")
        self.assertEqual(second["intakes"][0]["distance_ft"], 25)
        self.assertEqual(second["intakes"][0]["status"], "not_evaluated")
        self.assertEqual(second["intakes_status"], "not_evaluated")
        self.assertEqual(result["cell_pairs"][0]["distance_ft"], 6)
        self.assertIsNone(result["cell_pairs"][0]["minimum_ft"])
        self.assertEqual(result["cell_pairs"][0]["status"], "not_evaluated")
        self.assertEqual(result["basin_clearance"]["status"], "not_evaluated")
        self.assertEqual(result["roof_area"]["status"], "not_evaluated")
        self.assertEqual(result["structural_margin"]["status"], "evaluated")

        data["basin_clearance_ft"] = 4
        data["minimum_basin_clearance_ft"] = None
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["basin_clearance"],
                         {"value_ft": 4.0, "minimum_ft": None, "status": "not_evaluated"})
        self.assertIn("minimum_basin_clearance_ft", result["missing_inputs"])

        data["cells"][0]["air_clearance_ft"] = 0
        data["intake_clearance_ft"] = 0
        data["basin_clearance_ft"] = 0
        data["minimum_basin_clearance_ft"] = 0
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["missing_inputs"], [])
        self.assertEqual(result["cells"][0]["equipment_zone_status"], "pass")
        self.assertEqual(result["cells"][1]["intakes"][0]["status"], "pass")
        self.assertEqual(result["cell_pairs"][0]["status"], "pass")
        self.assertEqual(result["basin_clearance"]["status"], "pass")
        data["intake_clearance_ft"] = -1
        with self.assertRaises(InputError):
            check_cooling_roof_layout(data)

    def test_known_clearance_failures_survive_missing_cell_clearance(self):
        data = example()
        data["cells"][0]["air_clearance_ft"] = None
        data["cells"][0]["rectangle_ft"] = [3, 10, 13, 20]
        data["obstructions"][0]["rectangle_ft"] = [12, 10, 14, 20]
        data["cells"][1]["rectangle_ft"] = [18, 10, 28, 20]
        result = check_cooling_roof_layout(data)
        self.assertEqual(result["cells"][0]["equipment_zone_status"], "fail")
        self.assertEqual(result["cells"][0]["obstructions"][0]["status"], "fail")
        self.assertEqual(result["cell_pairs"][0]["distance_ft"], 5)
        self.assertIsNone(result["cell_pairs"][0]["minimum_ft"])
        self.assertEqual(result["cell_pairs"][0]["status"], "fail")
        data["cells"][0]["air_clearance_ft"] = -1
        with self.assertRaises(InputError):
            check_cooling_roof_layout(data)

    def test_invalid_inputs(self):
        for case in ("zone_overlap", "bad_rectangle", "empty_intakes", "empty_framing",
                     "invalid_obstructions", "duplicate_id", "bad_weight", "bad_allowable"):
            data = copy.deepcopy(example())
            if case == "zone_overlap":
                data["framing_zones"][1]["rectangle_ft"][0] = 22
            elif case == "bad_rectangle":
                data["cells"][0]["rectangle_ft"] = [0, 0, 0, 2]
            elif case == "empty_intakes":
                data["intakes"] = []
            elif case == "empty_framing":
                data["framing_zones"] = []
            elif case == "invalid_obstructions":
                data["obstructions"] = "unknown"
            elif case == "duplicate_id":
                data["cells"][1]["id"] = "A"
            elif case == "bad_weight":
                data["cells"][0]["operating_weight_lb"] = float("nan")
            else:
                data["framing_zones"][0]["allowable_psf"] = -1
            with self.subTest(case=case), self.assertRaises(InputError):
                check_cooling_roof_layout(data)

    def test_harness_dispatch(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                data = example()
                data["obstructions"] = None
                return yaml.safe_dump(data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        response = asyncio.run(Agent(session).run_tool(
            "check_cooling_roof_layout", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", response)
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["cells"][0]["framing_zone"]["zone_id"], "west")
        self.assertEqual(report["roof_area"]["status"], "not_evaluated")
        self.assertIn("obstructions", report["missing_inputs"])
        response = asyncio.run(Agent(session).run_tool(
            "check_cooling_roof_layout", {"input_path": "in.yaml", "output_path": "./in.yaml"}
        ))
        self.assertIn("output_path must differ", response)


if __name__ == "__main__":
    unittest.main()
