"""Focused tests for partial MEP route screening."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.mep_routing import review_mep_routes
from harness import Agent


def example():
    return {
        "evidence": "synthetic geometry", "connection_tolerance_mm": 0,
        "overlap_tolerance_mm": 2, "row_reach_mm": 100, "minimum_row_fraction": 0.8,
        "finished_floor_mm": 0, "clear_height_mm": 2600,
        "rows": [{"id": "row-a", "start_mm": [0, 0], "end_mm": [10000, 0], "evidence": "synthetic plan"}],
        "obstacles": [
            {"id": "column", "min_mm": [1000, 80, 2990], "max_mm": [1200, 120, 3010], "evidence": "plan"},
            {"id": "tolerance", "min_mm": [1500, 148, 2990], "max_mm": [1600, 160, 3010], "evidence": "plan"},
        ],
        "services": [
            {"id": "tray", "entry_mm": [0, 100, 3000], "evidence": "synthetic route", "segments": [
                {"id": "main", "start_mm": [0, 100, 3000], "end_mm": [4000, 100, 3000],
                 "half_extents_mm": [0, 50, 25]},
                {"id": "riser", "start_mm": [4000, 100, 3000], "end_mm": [4000, 100, -500],
                 "half_extents_mm": [50, 50, 0]},
                {"id": "isolated", "start_mm": [7000, 100, 3000], "end_mm": [10000, 100, 3000],
                 "half_extents_mm": [0, 50, 25]},
            ]},
        ],
    }


class MepRoutingTests(unittest.TestCase):
    def test_drawing_entry_compares_separately_with_entry_and_route(self):
        data = example()
        service = data["services"][0]
        self.assertIsNone(review_mep_routes(data)["services"][0]["drawing_entry"])
        service["drawing_entry"] = {"point_mm": [0, 100], "tolerance_mm": 1, "evidence": "plan entry"}
        check = review_mep_routes(data)["services"][0]["drawing_entry"]
        self.assertEqual(check["dimensions_checked"], 2)
        self.assertTrue(check["entry_within_tolerance"])
        self.assertTrue(check["route_within_tolerance"])
        service["drawing_entry"]["point_mm"] = [0, 100, 4500]
        check = review_mep_routes(data)["services"][0]["drawing_entry"]
        self.assertFalse(check["entry_within_tolerance"])
        self.assertFalse(check["route_within_tolerance"])
        self.assertEqual(check["route_distance_mm"], 1500)
        service["drawing_entry"]["point_mm"] = [1000, 100, 3000]
        check = review_mep_routes(data)["services"][0]["drawing_entry"]
        self.assertFalse(check["entry_within_tolerance"])
        self.assertTrue(check["route_within_tolerance"])
        self.assertEqual(check["nearest_endpoint"]["distance_mm"], 1000)

    def test_drawing_entry_rejects_missing_evidence_and_bad_dimensions(self):
        data = example()
        data["services"][0]["drawing_entry"] = {"point_mm": [0], "tolerance_mm": 1, "evidence": "plan"}
        with self.assertRaisesRegex(InputError, "2 or 3 coordinates"):
            review_mep_routes(data)
        data["services"][0]["drawing_entry"] = {"point_mm": [0, 0], "tolerance_mm": 1, "evidence": ""}
        with self.assertRaisesRegex(InputError, "non-empty"):
            review_mep_routes(data)

    def test_connected_coverage_bands_and_overlap_tolerance(self):
        result = review_mep_routes(example())
        tray = result["services"][0]
        self.assertEqual(tray["connected_segments"], ["main", "riser"])
        self.assertEqual(tray["disconnected_segments"], ["isolated"])
        row = tray["rows"][0]
        self.assertEqual(row["covered_by_any_mm"], 7000)
        self.assertEqual(row["covered_by_entry_network_mm"], 4000)
        self.assertEqual(row["connected_coverage_fraction"], 0.4)
        self.assertFalse(row["meets_supplied_fraction"])
        self.assertEqual(tray["total_centerline_length_mm"], 10500)
        self.assertEqual(tray["centerline_band_lengths_mm"],
                         {"below_floor": 500, "clear_band": 2600, "above_clear_band": 7400})
        self.assertEqual(result["obstacle_candidate_count"], 1)
        self.assertEqual(result["obstacle_candidates"][0]["obstacle"], "column")
        self.assertEqual(result["obstacle_candidates"][0]["obstacle_evidence"], "plan")
        self.assertEqual(tray["segments"][0]["bounds_min_mm"], (0, 50, 2975))
        self.assertEqual(row["end_mm"], (10000, 0))

    def test_perpendicular_and_overlapping_coverage(self):
        data = example()
        data["row_reach_mm"] = 200
        data["rows"][0]["end_mm"] = [1000, 0]
        data["services"][0]["entry_mm"] = [500, 100, 3000]
        data["services"][0]["segments"] = [
            {"id": "cross", "start_mm": [500, 100, 3000], "end_mm": [500, 200, 3000],
             "half_extents_mm": [20, 0, 20]},
            {"id": "same-line", "start_mm": [500, 100, 3000], "end_mm": [500, 200, 3000],
             "half_extents_mm": [20, 0, 20]},
        ]
        result = review_mep_routes(data)
        self.assertAlmostEqual(result["services"][0]["rows"][0]["covered_by_entry_network_mm"],
                               2 * math.sqrt(200**2 - 100**2))
        self.assertEqual(result["service_candidate_count"], 0)

    def test_connection_tolerance_and_distinct_service_clash(self):
        data = example()
        segment = data["services"][0]["segments"][2]
        segment["start_mm"] = [4001, 100, 3000]
        data["connection_tolerance_mm"] = 1
        data["services"].append({"id": "bus", "entry_mm": [0, 125, 3000], "evidence": "route",
                                 "segments": [{"id": "main", "start_mm": [0, 125, 3000],
                                               "end_mm": [1000, 125, 3000],
                                               "half_extents_mm": [0, 50, 25]}]})
        result = review_mep_routes(data)
        self.assertEqual(result["services"][0]["disconnected_segments"], [])
        self.assertEqual(result["service_candidate_count"], 1)
        data["services"][0]["entry_mm"] = [0, 103, 3000]
        self.assertFalse(review_mep_routes(data)["services"][0]["entry_attached"])

    def test_connection_tolerance_is_three_dimensional(self):
        data = example()
        data["connection_tolerance_mm"] = 1
        data["services"][0]["segments"][2]["start_mm"] = [4000.8, 100.8, 3000.8]
        data["services"][0]["segments"][2]["end_mm"] = [10000, 100.8, 3000.8]
        self.assertEqual(review_mep_routes(data)["services"][0]["disconnected_segments"], ["isolated"])

    def test_candidate_limit_reports_full_count_and_truncation(self):
        data = example()
        main = data["services"][0]["segments"][0]
        data["services"][0]["segments"] = [dict(main, id=f"segment-{i}") for i in range(11)]
        column = data["obstacles"][0]
        data["obstacles"] = [dict(column, id=f"column-{i}") for i in range(910)]
        result = review_mep_routes(data)
        self.assertEqual(result["obstacle_candidate_count"], 10010)
        self.assertEqual(len(result["obstacle_candidates"]), 10000)
        self.assertTrue(result["candidates_truncated"])

    def test_optional_coordination_checks_and_boundaries(self):
        data = example()
        data["services"].append({"id": "bus", "entry_mm": [0, 500, 3000], "evidence": "route",
                                 "segments": [{"id": "main", "start_mm": [0, 500, 3000],
                                               "end_mm": [4000, 500, 3000],
                                               "half_extents_mm": [0, 50, 25]}]})
        data["coordination"] = {
            "headroom_services": ["tray", "bus"],
            "crah": {"service": "tray", "max_plan_distance_mm": 100,
                     "units": [{"id": "connected", "point_mm": [1000, 200], "evidence": "plan"},
                               {"id": "isolated", "point_mm": [9000, 100], "evidence": "plan"}]},
            "separation": {"first_service": "tray", "second_service": "bus", "minimum_mm": 300,
                           "evidence": "separation rule"},
            "pdus": {"service": "tray", "dedicated_height_mm": 1800,
                     "units": [{"id": "pdu", "min_mm": [100, 50, 0],
                                "max_mm": [200, 150, 1959], "evidence": "plan"}]},
            "sprinklers": {"services": ["tray"], "clearance_mm": 460,
                           "heads": [{"id": "head", "point_mm": [1000, 100, 3485], "evidence": "plan"},
                                     {"id": "off-route", "point_mm": [1000, 300, 3485], "evidence": "plan"}]},
        }
        result = review_mep_routes(data)["coordination"]
        self.assertEqual([x["segment"] for x in result["headroom_band_candidates"]], ["riser"])
        self.assertTrue(result["crah"]["units"][0]["within_supplied_distance"])
        self.assertFalse(result["crah"]["units"][1]["within_supplied_distance"])
        self.assertEqual(result["separation"]["violating_pair_count"], 0)
        self.assertEqual(result["separation"]["worst_pair"]["separation_mm"], 300)
        self.assertEqual(result["pdus"]["units"][0]["overlapping_segments"], ["main"])
        self.assertEqual(result["sprinklers"]["heads"][0]["services"][0]["vertical_clearance_mm"], 460)
        self.assertFalse(result["sprinklers"]["heads"][0]["services"][0]["below_supplied_clearance"])
        self.assertIsNone(result["sprinklers"]["heads"][1]["services"][0]["vertical_clearance_mm"])
        data["services"][1]["segments"][0]["start_mm"][1] = 499
        data["services"][1]["segments"][0]["end_mm"][1] = 499
        self.assertGreater(review_mep_routes(data)["coordination"]["separation"]["violating_pair_count"], 0)

    def test_optional_checks_reject_unknown_service_and_handle_disconnected_entry(self):
        data = example()
        data["coordination"] = {"crah": {"service": "missing", "max_plan_distance_mm": 100,
                                           "units": [{"id": "c", "point_mm": [0, 0], "evidence": "plan"}]}}
        with self.assertRaisesRegex(InputError, "supplied service"):
            review_mep_routes(data)
        data["coordination"]["crah"]["service"] = "tray"
        data["services"][0]["entry_mm"] = [0, 1000, 3000]
        unit = review_mep_routes(data)["coordination"]["crah"]["units"][0]
        self.assertIsNone(unit["distance_mm"])
        self.assertFalse(unit["within_supplied_distance"])

    def test_invalid_geometry_and_missing_evidence(self):
        data = example()
        data["services"][0]["segments"][0]["end_mm"] = [4000, 200, 3000]
        with self.assertRaisesRegex(InputError, "axis-aligned"):
            review_mep_routes(data)
        data = example()
        data["services"][0]["segments"][0]["half_extents_mm"] = [10, 50, 25]
        with self.assertRaisesRegex(InputError, "half extents"):
            review_mep_routes(data)
        data = example()
        data["rows"][0]["end_mm"] = [0, 0]
        with self.assertRaises(InputError):
            review_mep_routes(data)
        data = example()
        data["obstacles"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            review_mep_routes(data)
        data = example()
        data["minimum_row_fraction"] = 1.01
        with self.assertRaises(InputError):
            review_mep_routes(data)

    def test_harness_dispatch_and_input_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("review_mep_routes",
                              {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["obstacle_candidate_count"], 1)
        message = asyncio.run(agent.run_tool("review_mep_routes",
                              {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ", message)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
