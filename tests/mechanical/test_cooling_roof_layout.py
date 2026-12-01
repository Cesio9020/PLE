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
            "evidence": "S-401 Rev C, M-401 Rev C, VD-01; illustrative placement",
            "equipment_zone_ft": [8, 8, 82, 52],
            "framing_zones": [
                {"id": "CUP-S1", "rectangle_ft": [0, 0, 46, 60], "allowable_psf": 126, "evidence": "S-401 Rev C"},
                {"id": "CUP-S2", "rectangle_ft": [46, 0, 110, 60], "allowable_psf": 120, "evidence": "S-401 Rev C"},
            ],
            "intakes": [
                {"id": "1", "point_ft": [108, 10], "evidence": "M-401 Rev C"},
                {"id": "2", "point_ft": [108, 50], "evidence": "M-401 Rev C"},
            ],
            "obstructions": [],
            "cells": [{"id": "test", "rectangle_ft": [14, 14, 24, 34], "operating_weight_lb": 23400,
                       "air_clearance_ft": 6, "evidence": "VD-01 CTX-0600-S; illustrative location"}],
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

    def test_invalid_inputs(self):
        for case in ("zone_overlap", "bad_rectangle", "missing_intakes", "duplicate_id", "bad_weight"):
            data = copy.deepcopy(example())
            if case == "zone_overlap":
                data["framing_zones"][1]["rectangle_ft"][0] = 22
            elif case == "bad_rectangle":
                data["cells"][0]["rectangle_ft"] = [0, 0, 0, 2]
            elif case == "missing_intakes":
                data["intakes"] = []
            elif case == "duplicate_id":
                data["cells"][1]["id"] = "A"
            else:
                data["cells"][0]["operating_weight_lb"] = float("nan")
            with self.subTest(case=case), self.assertRaises(InputError):
                check_cooling_roof_layout(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        response = asyncio.run(Agent(session).run_tool(
            "check_cooling_roof_layout", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", response)
        self.assertEqual(json.loads(session.writes["out.json"])["cells"][0]["framing_zone"]["zone_id"], "west")


if __name__ == "__main__":
    unittest.main()
