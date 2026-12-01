"""Tests for source-driven phased site comparisons."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.civil.site_layout.site_review import check_site_layout
from engineering.common.validation import InputError
from harness import Agent


def example():
    return {
        "layout": {
            "project_name": "Synthetic", "site_name": "SITE",
            "buildings": [
                {"id": "Hall", "type": "data_hall", "phase": 1,
                 "footprint": {"x_min": 10, "y_min": 10, "x_max": 20, "y_max": 20},
                 "height_m": 2, "storeys": 1},
                {"id": "Berm", "type": "berm", "phase": 2,
                 "footprint": {"x_min": 50, "y_min": 10, "x_max": 60, "y_max": 20},
                 "height_m": 5, "storeys": 0},
            ],
            "networks": [
                {"id": "road", "type": "road", "phase": 1, "width_m": 4,
                 "geom": [[40, 0], [40, 20]]},
                {"id": "mv", "type": "mv_power", "phase": 1,
                 "geom": [[0, 15], [100, 15]]},
            ],
            "graph": {"nodes": ["Hall", "Berm"], "edges": []},
        },
        "criteria": {
            "evidence": "synthetic criteria", "parcel": [[0, 0], [200, 0], [200, 100], [0, 100]],
            "setback_m": 10, "setback_exempt_types": ["berm"],
            "wetlands": [
                {"id": "W", "polygon": [[70, 10], [80, 10], [80, 20], [70, 20]],
                 "building_buffer_m": 8, "road_buffer_m": 0, "evidence": "synthetic wetland"},
            ],
            "wetlands_complete": True,
            "expected_buildings_by_phase": {"1": ["Hall"], "2": ["Hall", "Berm"]},
            "noise": {
                "inventory_complete": True, "barrier_building_ids": ["Berm"],
                "barrier_attenuation_db": 10, "evidence": "synthetic noise basis",
                "sources": [{"building_id": "Hall", "sound_power_db": 100,
                             "source_height_m": 2, "evidence": "synthetic source"}],
                "receptors": [{"id": "R", "point": [115, 15], "height_m": 2,
                               "limit_db": 45, "evidence": "synthetic limit"}],
            },
        },
    }


class SiteReviewTests(unittest.TestCase):
    def test_setbacks_wetland_width_and_phase_conflict(self):
        data = example()
        report = check_site_layout(data)
        first, second = report["phases"]
        self.assertEqual(first["buildings"][0]["setback_comparison"], "pass")
        self.assertEqual(second["buildings"][1]["wetlands"][0]["comparison"], "pass")
        self.assertEqual(first["cross_phase_mv_comparison"], "pass")
        self.assertEqual(second["cross_phase_mv_conflicts"], [{"network_id": "mv", "building_id": "Berm"}])
        self.assertEqual(second["program"]["comparison"], "pass")
        data["layout"]["networks"][0]["geom"] = [[68, 0], [68, 30]]
        self.assertEqual(check_site_layout(data)["phases"][0]["roads"][0]["wetlands"][0]["comparison"], "fail")
        data["layout"]["buildings"][0]["footprint"]["x_min"] = 9
        self.assertEqual(check_site_layout(data)["phases"][0]["buildings"][0]["setback_comparison"], "fail")
        data["layout"]["buildings"][0]["footprint"]["x_min"] = -1
        self.assertEqual(check_site_layout(data)["phases"][0]["buildings"][0]["parcel_comparison"], "fail")

    def test_wetland_building_clearance_threshold(self):
        data = example()
        data["layout"]["buildings"][1]["footprint"]["x_max"] = 62
        self.assertEqual(check_site_layout(data)["phases"][1]["buildings"][1]["wetlands"][0]["comparison"], "pass")
        data["layout"]["buildings"][1]["footprint"]["x_max"] = 62.01
        self.assertEqual(check_site_layout(data)["phases"][1]["buildings"][1]["wetlands"][0]["comparison"], "fail")

    def test_phase_specific_noise_uses_real_3d_barrier(self):
        data = example()
        phase1, phase2 = check_site_layout(data)["phases"]
        self.assertAlmostEqual(phase1["noise"][0]["total_db"], 49)
        self.assertEqual(phase1["noise"][0]["comparison"], "fail")
        self.assertAlmostEqual(phase2["noise"][0]["total_db"], 39)
        self.assertEqual(phase2["noise"][0]["contributions"][0]["blocking_building_ids"], ["Berm"])
        data["layout"]["buildings"][1]["height_m"] = 1
        self.assertAlmostEqual(check_site_layout(data)["phases"][1]["noise"][0]["total_db"], 49)
        data["layout"]["buildings"][1]["height_m"] = 5
        data["layout"]["buildings"][1]["footprint"]["y_min"] = 15
        self.assertAlmostEqual(check_site_layout(data)["phases"][1]["noise"][0]["total_db"], 49)

    def test_sloped_noise_ray_checks_height_at_intersection(self):
        data = example()
        data["criteria"]["noise"]["sources"][0]["source_height_m"] = 10
        data["layout"]["buildings"][1]["height_m"] = 5
        result = check_site_layout(data)["phases"][1]["noise"][0]
        self.assertEqual(result["contributions"][0]["blocking_building_ids"], [])
        data["layout"]["buildings"][1]["footprint"]["x_min"] = 90
        data["layout"]["buildings"][1]["footprint"]["x_max"] = 100
        result = check_site_layout(data)["phases"][1]["noise"][0]
        self.assertEqual(result["contributions"][0]["blocking_building_ids"], ["Berm"])

    def test_noise_sum_and_incomplete_inventories(self):
        data = example()
        second = copy.deepcopy(data["layout"]["buildings"][0])
        second["id"] = "Second"
        data["layout"]["buildings"].append(second)
        data["layout"]["graph"]["nodes"].append("Second")
        data["criteria"]["expected_buildings_by_phase"]["1"].append("Second")
        data["criteria"]["expected_buildings_by_phase"]["2"].append("Second")
        source = copy.deepcopy(data["criteria"]["noise"]["sources"][0])
        source["building_id"] = "Second"
        data["criteria"]["noise"]["sources"].append(source)
        self.assertAlmostEqual(check_site_layout(data)["phases"][0]["noise"][0]["total_db"], 49 + 3.01029995664)
        data["criteria"]["noise"]["inventory_complete"] = False
        data["criteria"]["wetlands_complete"] = False
        phase = check_site_layout(data)["phases"][0]
        self.assertEqual(phase["noise"][0]["comparison"], "inconclusive")
        self.assertEqual(phase["wetland_inventory"], "incomplete")

    def test_missing_phase_program_and_invalid_polygons(self):
        data = example()
        data["criteria"]["expected_buildings_by_phase"]["1"].append("Missing")
        data["criteria"]["expected_buildings_by_phase"]["2"].append("Missing")
        self.assertEqual(check_site_layout(data)["phases"][0]["program"]["missing"], ["Missing"])
        data["criteria"]["parcel"] = [[0, 0], [10, 10], [0, 10], [10, 0]]
        with self.assertRaisesRegex(InputError, "valid simple polygon"):
            check_site_layout(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_site_layout", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["phases"][0]["noise"][0]["comparison"], "fail")


if __name__ == "__main__":
    unittest.main()
