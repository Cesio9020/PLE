"""Tests for phased network and site design comparisons."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.civil.site_layout.site_design import check_site_design
from harness import Agent


def example():
    def building(ident, x, y, phase=1, height=2):
        return {"id": ident, "type": "synthetic", "phase": phase,
                "footprint": {"x_min": x, "y_min": y, "x_max": x + 10, "y_max": y + 10},
                "height_m": height, "storeys": 0}
    return {
        "layout": {
            "project_name": "Synthetic", "site_name": "SITE",
            "buildings": [building("H1", 10, 10), building("SUB", 40, 10),
                          building("GEN", 70, 10), building("RET", 80, 40, height=0),
                          building("H2", 95, 10, phase=2)],
            "networks": [
                {"id": "road", "type": "road", "phase": 1, "width_m": 4, "geom": [[0, 0], [80, 0]]},
                {"id": "grid", "type": "mv_power", "phase": 1, "geom": [[0, 15], [40, 15]]},
                {"id": "feed", "type": "mv_power", "phase": 1, "geom": [[40, 15], [20, 15]]},
            ],
            "graph": {"nodes": ["H1", "H2", "SUB", "GEN", "RET", "GRID"],
                      "edges": [
                          {"u": "GRID", "v": "SUB", "type": "utility_feed", "via": "grid"},
                          {"u": "SUB", "v": "H1", "type": "power_feed", "via": "feed"},
                          {"u": "SUB", "v": "H2", "type": "power_feed", "via": "feed2"},
                      ]},
        },
        "criteria": {
            "evidence": "synthetic", "inventory_complete": True,
            "connectivity": {
                "entrance": [0, 0], "utility_entry": [0, 15], "utility_node_id": "GRID",
                "substation_id": "SUB", "join_tolerance_m": 2, "entrance_tolerance_m": 1,
                "utility_tolerance_m": 1, "building_connection_tolerance_m": 1,
                "road_access_limit_m": 8, "minimum_road_width_m": 4,
                "road_building_ids": ["H1", "H2", "SUB", "GEN"],
                "powered_building_ids": ["H1", "H2"], "evidence": "synthetic connectivity",
            },
            "separation": {"hazard_building_ids": ["GEN"], "occupied_building_ids": ["H1", "H2", "SUB"],
                           "minimum_m": 25, "evidence": "synthetic separation"},
            "retention": {"roof_building_ids": ["H1", "H2", "SUB", "GEN"],
                          "retention_building_ids": ["RET"], "required_fraction": 0.1,
                          "evidence": "synthetic stormwater"},
            "cost": {"mv_weight": 1, "road_weight": 0.3, "phase_caps": {"1": 84, "2": 200},
                     "evidence": "synthetic cost"},
            "sightlines": [],
        },
    }


class SiteDesignTests(unittest.TestCase):
    def test_phase_access_power_cost_retention_and_separation(self):
        data = example()
        data["layout"]["networks"].append(
            {"id": "feed2", "type": "mv_power", "phase": 2, "geom": [[50, 15], [70, 15]]}
        )
        first, second = check_site_design(data)["phases"]
        c1 = first["connectivity"]
        self.assertEqual(c1["road_network_comparison"], "pass")
        self.assertTrue(all(x["comparison"] == "pass" for x in c1["road_access"]))
        self.assertEqual(c1["utility_graph_comparison"], "pass")
        self.assertEqual(c1["powered_buildings"][0]["graph_comparison"], "pass")
        h2_access = next(item for item in second["connectivity"]["road_access"] if item["building_id"] == "H2")
        self.assertEqual(h2_access["comparison"], "fail")
        self.assertEqual(second["connectivity"]["powered_buildings"][-1]["physical_comparison"], "fail")
        self.assertEqual(first["cost"]["weighted_quantity"], 84)
        self.assertEqual(first["cost"]["comparison"], "pass")
        self.assertEqual(first["retention"]["impervious_area_m2"], 620)
        self.assertEqual(first["retention"]["comparison"], "pass")
        pair = next(x for x in first["separation"]["pairs"] if x["occupied"] == "SUB")
        self.assertEqual(pair["distance_m"], 20)
        self.assertEqual(pair["comparison"], "fail")

    def test_disconnected_stubs_and_uncertain_via(self):
        data = example()
        data["layout"]["networks"].extend([
            {"id": "feed2", "type": "mv_power", "phase": 2, "geom": [[50, 15], [95, 15]]},
            {"id": "stub", "type": "road", "phase": 1, "width_m": 4, "geom": [[100, 0], [110, 0]]},
        ])
        phase = check_site_design(data)["phases"][1]
        self.assertIn("stub", phase["connectivity"]["disconnected_or_narrow_road_ids"])
        self.assertEqual(phase["connectivity"]["powered_buildings"][-1]["physical_comparison"], "pass")
        self.assertEqual(phase["connectivity"]["powered_buildings"][-1]["graph_comparison"], "pass")
        data["layout"]["graph"]["edges"][-1]["via"] = "grid"
        phase = check_site_design(data)["phases"][1]
        self.assertEqual(phase["connectivity"]["powered_buildings"][-1]["graph_comparison"], "inconclusive")

    def test_basin_overlap_and_incomplete_inventory(self):
        data = example()
        data["layout"]["graph"]["edges"].pop()
        data["layout"]["buildings"][3]["footprint"] = {"x_min": 5, "y_min": 0, "x_max": 15, "y_max": 10}
        report = check_site_design(data)["phases"][0]
        self.assertTrue(report["retention"]["overlaps_impervious"])
        self.assertEqual(report["retention"]["comparison"], "fail")
        data["criteria"]["inventory_complete"] = False
        report = check_site_design(data)["phases"][0]
        self.assertEqual(report["retention"]["comparison"], "inconclusive")
        self.assertEqual(report["connectivity"]["road_network_comparison"], "inconclusive")

    def test_substation_bus_joins_lines_but_crossing_a_hall_is_not_a_termination(self):
        data = example()
        data["layout"]["networks"].append(
            {"id": "feed2", "type": "mv_power", "phase": 2, "geom": [[50, 15], [95, 15]]}
        )
        phase = check_site_design(data)["phases"][1]
        self.assertIn("feed2", phase["connectivity"]["connected_mv_ids"])
        data["layout"]["networks"][-1]["geom"] = [[50, 15], [110, 15]]
        phase = check_site_design(data)["phases"][1]
        h2 = phase["connectivity"]["powered_buildings"][-1]
        self.assertEqual(h2["physical_comparison"], "fail")

    def test_independent_entrance_stubs_do_not_count_as_connected(self):
        data = example()
        data["layout"]["graph"]["edges"].pop()
        data["criteria"]["connectivity"]["entrance_tolerance_m"] = 2
        data["layout"]["networks"][0]["geom"] = [[0, 1.5], [80, 1.5]]
        data["layout"]["networks"].append(
            {"id": "second", "type": "road", "phase": 1, "width_m": 4,
             "geom": [[0, -1.5], [-10, -1.5]]}
        )
        report = check_site_design(data)["phases"][0]["connectivity"]
        self.assertEqual(report["road_network_comparison"], "fail")
        self.assertIn("second", report["disconnected_or_narrow_road_ids"])

    def test_visual_samples_do_not_claim_full_screening(self):
        data = example()
        data["layout"]["graph"]["edges"].pop()
        barrier = copy.deepcopy(data["layout"]["buildings"][0])
        barrier.update(id="BAR", phase=2, height_m=10)
        barrier["footprint"] = {"x_min": 30, "y_min": 10, "x_max": 35, "y_max": 20}
        data["layout"]["buildings"].append(barrier)
        data["layout"]["graph"]["nodes"].append("BAR")
        data["criteria"]["sightlines"] = [{
            "id": "view", "target_building_id": "GEN", "target_point": [75, 15],
            "target_height_m": 1, "viewer_point": [0, 15], "viewer_height_m": 1.7,
            "barrier_building_ids": ["BAR"], "evidence": "synthetic view",
        }]
        first, second = check_site_design(data)["phases"]
        self.assertFalse(first["visual_sightlines"][0]["blocked"])
        self.assertTrue(second["visual_sightlines"][0]["blocked"])
        self.assertEqual(second["full_visual_screening_comparison"], "inconclusive")

    def test_harness_dispatch(self):
        data = example()
        data["layout"]["graph"]["edges"].pop()

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(data).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_site_design", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["phases"][0]["cost"]["comparison"], "pass")


if __name__ == "__main__":
    unittest.main()
