"""Tests for limited frame temporary-works comparisons."""

import asyncio
import copy
import csv
import json
import math
import unittest

import yaml

from engineering.civil.construction_planning.frame_temporary import SOURCE_KEYS, check_frame_temporary
from engineering.common.validation import InputError
from harness import Agent
from tests.civil.test_frame_programme import csv_bytes


def example():
    parameters = {
        "formwork_psf": 10, "live_load_pump_psf": 50, "live_load_bucket_psf": 75,
        "protective_deck_psf": 15, "form_assembly_depth_ft": 0.75,
        "construction_wind_psf": 12, "notional_lateral_fraction": 0.02,
        "scaffold_capacity_factor": 4, "platform_min_width_in": 18,
        "platform_front_edge_max_in": 14, "height_to_base_ratio_limit": 4,
        "tie_interval_narrow_ft": 20, "tie_interval_wide_ft": 26,
        "tie_horizontal_interval_max_ft": 30, "allowable_bearing_psf": 2000,
        "fall_protection_height_ft": 10, "guardrail_min_height_in": 38,
        "guardrail_max_height_in": 45, "table_a_min_approach_ft": 10,
    }
    radius = math.hypot(10, -80)
    rating = 15500 + (radius - 80) * (10200 - 15500) / 20
    candidate = {
        "shoring": {"post_type": "SP", "spacing_ft": 3.5, "posts": 66,
                    "design_load_per_post_lb": (312.6 + 10 + 50 + 15) * 3.5**2},
        "bracing": {"lateral_system": "temporary_bracing", "braced_bays": 2, "capacity_lb": 8000},
        "scaffold": {"system": "SF", "base_width_ft": 3, "bays": 3, "frame_lifts": 3,
                     "frames": 12, "planks_per_bay": 3, "platform_width_in": 28.5,
                     "platform_capacity_lb": 4500, "platform_levels": 1, "planks": 9,
                     "guardrail_height_in": 42, "guardrails": 5, "height_ft": 18.75,
                     "height_to_base_ratio": 6.25, "tie_levels_ft": [13],
                     "tie_columns": 2, "ties": 2, "maximum_intended_load_lb": 1000,
                     "front_edge_gap_in": 12, "front_edge_guardrail": "no",
                     "mudsill": "yes", "bearing_pressure_psf": 1200},
        "crane": {"position": "CP", "radius_ft": radius, "rated_capacity_lb": rating,
                  "encroachment_option": "option3", "min_approach_ft": 10, "demarcated_radius_ft": 90},
    }
    sources = {
        "zone_work_schedule_path": csv_bytes([{"zone_lift": "L2-A", "zone": "A", "level": "L2",
                                               "area_sf": 800, "face_length_ft": 20, "scaffold_height_ft": 18.75,
                                               "wind_exposed_sf": 100, "heaviest_pick_lb": 10000}]),
        "zone_schedule_path": csv_bytes([{"zone_id": "A", "x0_ft": 0, "x1_ft": 20, "y0_ft": 0, "y1_ft": 40}]),
        "slab_schedule_path": csv_bytes([{"level": "L2", "zone": "A", "self_weight_psf": 312.6, "placement_method": "pump"}]),
        "storey_schedule_path": csv_bytes([{"level_id": "L2", "lift_base_ft": 100, "soffit_ft": 114.576}]),
        "occupation_path": csv_bytes([{"zone_lift": "L2-A", "space_below_in_use": "yes"}]),
        "shoring_catalogue_path": csv_bytes([{"post_type": "SP", "max_extension_ft": 16, "rated_capacity_lb": 6000}]),
        "shoring_grid_path": csv_bytes([{"spacing_ft": 3.5}, {"spacing_ft": 4.0}]),
        "scaffold_catalogue_path": csv_bytes([{"system": "SF", "base_width_ft": 3, "bay_length_ft": 7, "frame_height_ft": 6.5}]),
        "scaffold_components_path": csv_bytes([{"component": "PLANK", "width_in": 9.5, "ultimate_capacity_lb": 1500},
                                                {"component": "BRACE", "width_in": "", "ultimate_capacity_lb": 4000}]),
        "scaffold_duty_path": csv_bytes([{"duty_class": "light", "maximum_intended_load_lb_per_bay": 750},
                                         {"duty_class": "medium", "maximum_intended_load_lb_per_bay": 1000},
                                         {"duty_class": "heavy", "maximum_intended_load_lb_per_bay": 1750}]),
        "parameter_path": csv_bytes([{"parameter": k, "value": v, "unit": "synthetic", "clause": "test"}
                                     for k, v in parameters.items()]),
        "crane_chart_path": csv_bytes([{"radius_ft": 80, "rated_capacity_lb": 15500},
                                       {"radius_ft": 100, "rated_capacity_lb": 10200}]),
        "crane_positions_path": csv_bytes([{"position_id": "CP", "x_ft": 0, "y_ft": 100,
                                             "max_radius_ft": 140, "distance_to_power_line_ft": 155}]),
        "temporary_works_path": json.dumps({"zone_lifts": {"L2-A": candidate}}).encode(),
    }
    config = {"evidence": "synthetic only", "occupation_inventory_complete": True,
              "component_selection": {"plank": "PLANK", "brace": "BRACE", "evidence": "test"},
              "duty_selection": {"crane_bucket": "heavy", "occupied_below": "medium", "other": "light",
                                 "evidence": "test"},
              **{key: key for key in SOURCE_KEYS}}
    return config, sources, candidate


class FrameTemporaryTests(unittest.TestCase):
    def test_missing_zone_schedule_rows_do_not_block_other_zone_checks(self):
        config, sources, candidate = example()
        zones = [
            {"zone_lift": "L2-B", "zone": "B", "level": "L2", "area_sf": 500,
             "face_length_ft": 12, "scaffold_height_ft": 12, "wind_exposed_sf": 50,
             "heaviest_pick_lb": 3000},
            {"zone_lift": "L3-C", "zone": "C", "level": "L3", "area_sf": 500,
             "face_length_ft": 12, "scaffold_height_ft": 12, "wind_exposed_sf": 50,
             "heaviest_pick_lb": 3000},
            {"zone_lift": "L2-D", "zone": "D", "level": "L2", "area_sf": 500,
             "face_length_ft": 12, "scaffold_height_ft": 12, "wind_exposed_sf": 50,
             "heaviest_pick_lb": 3000},
        ]
        existing_zones = list(csv.DictReader(
            sources["zone_work_schedule_path"].decode().splitlines()
        ))
        sources["zone_work_schedule_path"] = csv_bytes(existing_zones + zones)
        geometry_rows = [
            {"zone_id": "A", "x0_ft": 0, "x1_ft": 20, "y0_ft": 0, "y1_ft": 40},
            {"zone_id": "C", "x0_ft": 40, "x1_ft": 60, "y0_ft": 0, "y1_ft": 40},
            {"zone_id": "D", "x0_ft": 80, "x1_ft": 100, "y0_ft": 0, "y1_ft": 40},
        ]
        sources["zone_schedule_path"] = csv_bytes(geometry_rows)
        sources["slab_schedule_path"] = csv_bytes([
            {"level": "L2", "zone": "A", "self_weight_psf": 312.6, "placement_method": "pump"},
            {"level": "L2", "zone": "B", "self_weight_psf": 312.6, "placement_method": "pump"},
            {"level": "L3", "zone": "C", "self_weight_psf": 312.6, "placement_method": "pump"},
        ])
        sources["temporary_works_path"] = json.dumps({
            "zone_lifts": {"L2-A": candidate, "L2-B": {}, "L3-C": {}, "L2-D": {}},
        }).encode()

        report = check_frame_temporary(config, sources)
        by_id = {item["zone_lift"]: item for item in report["zone_lifts"]}
        self.assertEqual(by_id["L2-A"]["comparison"], "partial")
        self.assertEqual(by_id["L2-A"]["shoring"]["capacity_comparison"], "pass")
        self.assertEqual(by_id["L2-B"]["comparison"], "inconclusive")
        self.assertIn("geometry row", by_id["L2-B"]["missing_inputs"][0])
        self.assertIn("storey", " ".join(by_id["L3-C"]["missing_inputs"]))
        self.assertIn("slab", " ".join(by_id["L2-D"]["missing_inputs"]))
        self.assertEqual(len(report["missing_inputs"]), 3)

    def test_computes_shoring_bracing_scaffold_and_crane(self):
        config, sources, _ = example()
        item = check_frame_temporary(config, sources)["zone_lifts"][0]
        self.assertAlmostEqual(item["shoring"]["load_per_post_lb"], 4748.1)
        self.assertEqual(item["shoring"]["capacity_comparison"], "pass")
        self.assertAlmostEqual(item["bracing"]["demand_lb"], 6201.6)
        self.assertEqual(item["bracing"]["capacity_comparison"], "pass")
        self.assertEqual(item["scaffold"]["load_comparison"], "pass")
        self.assertEqual(item["scaffold"]["tie_layout_comparison"], "pass")
        self.assertEqual(item["crane"]["capacity_comparison"], "pass")
        self.assertEqual(item["crane"]["option3_distance_comparison"], "pass")

    def test_components_and_duty_classes_come_from_the_input(self):
        config, sources, _ = example()
        config["duty_selection"]["occupied_below"] = "heavy"
        scaffold = check_frame_temporary(config, sources)["zone_lifts"][0]["scaffold"]
        self.assertEqual(scaffold["duty_class"], "heavy")
        self.assertEqual(scaffold["maximum_intended_load_lb"], 1750)
        for name, key in (("component_selection", "brace"), ("duty_selection", "other")):
            config, sources, _ = example()
            config[name][key] = "unlisted"
            with self.subTest(name=name), self.assertRaisesRegex(InputError, name):
                check_frame_temporary(config, sources)

    def test_detects_unsafe_numbers_and_improper_crane_declaration(self):
        config, sources, candidate = example()
        candidate["shoring"]["spacing_ft"] = 4
        candidate["bracing"]["braced_bays"] = 1
        candidate["bracing"]["capacity_lb"] = 4000
        candidate["scaffold"]["ties"] = 1
        candidate["scaffold"]["bearing_pressure_psf"] = 2001
        candidate["crane"]["demarcated_radius_ft"] = 150
        sources["temporary_works_path"] = json.dumps({"zone_lifts": {"L2-A": candidate}}).encode()
        item = check_frame_temporary(config, sources)["zone_lifts"][0]
        self.assertEqual(item["shoring"]["capacity_comparison"], "fail")
        self.assertEqual(item["shoring"]["declared_load_comparison"], "fail")
        self.assertEqual(item["bracing"]["capacity_comparison"], "fail")
        self.assertEqual(item["scaffold"]["tie_layout_comparison"], "fail")
        self.assertEqual(item["scaffold"]["bearing_comparison"], "fail")
        self.assertEqual(item["crane"]["option3_distance_comparison"], "fail")

    def test_unknown_occupation_never_implies_unoccupied(self):
        config, sources, _ = example()
        sources["occupation_path"] = b"zone_lift,space_below_in_use\n"
        config["occupation_inventory_complete"] = False
        item = check_frame_temporary(config, sources)["zone_lifts"][0]
        self.assertIsNone(item["shoring"]["load_per_post_lb"])
        self.assertEqual(item["shoring"]["capacity_comparison"], "inconclusive")
        self.assertEqual(item["scaffold"]["load_comparison"], "inconclusive")

    def test_missing_design_and_diaphragm_are_inconclusive(self):
        config, sources, candidate = example()
        sources["temporary_works_path"] = b'{"zone_lifts":{}}'
        self.assertEqual(check_frame_temporary(config, sources)["zone_lifts"][0]["comparison"], "inconclusive")
        candidate = copy.deepcopy(candidate)
        candidate["bracing"] = {"lateral_system": "adjacent_diaphragm", "braced_bays": 0, "capacity_lb": 1}
        sources["temporary_works_path"] = json.dumps({"zone_lifts": {"L2-A": candidate}}).encode()
        self.assertEqual(check_frame_temporary(config, sources)["zone_lifts"][0]["bracing"]["capacity_comparison"], "inconclusive")

    def test_scaffold_geometry_and_components(self):
        config, sources, candidate = example()
        scaffold = candidate["scaffold"]
        scaffold.update({"planks_per_bay": 1, "platform_width_in": 9.5,
                         "platform_capacity_lb": 1500, "planks": 2,
                         "front_edge_gap_in": 15, "guardrails": 4})
        sources["temporary_works_path"] = json.dumps({"zone_lifts": {"L2-A": candidate}}).encode()
        report = check_frame_temporary(config, sources)["zone_lifts"][0]["scaffold"]
        for key in ("width_comparison", "load_comparison", "plank_count_comparison",
                    "front_edge_comparison", "guardrail_count_comparison"):
            self.assertEqual(report[key], "fail", key)

    def test_outside_crane_chart_and_invalid_numbers(self):
        config, sources, candidate = example()
        sources["crane_chart_path"] = csv_bytes([{"radius_ft": 100, "rated_capacity_lb": 10200},
                                                 {"radius_ft": 120, "rated_capacity_lb": 7100}])
        report = check_frame_temporary(config, sources)["zone_lifts"][0]["crane"]
        self.assertIsNone(report["interpolated_capacity_lb"])
        self.assertEqual(report["capacity_comparison"], "inconclusive")
        candidate["shoring"]["spacing_ft"] = -1
        sources["temporary_works_path"] = json.dumps({"zone_lifts": {"L2-A": candidate}}).encode()
        with self.assertRaises(InputError):
            check_frame_temporary(config, sources)

    def test_invalid_parameter_values_are_rejected(self):
        config, sources, _ = example()
        sources["parameter_path"] = sources["parameter_path"].replace(
            b"scaffold_capacity_factor,4,", b"scaffold_capacity_factor,0,"
        )
        with self.assertRaises(InputError):
            check_frame_temporary(config, sources)

    def test_extension_capacity_and_occupation_boundaries(self):
        config, sources, candidate = example()
        sources["shoring_catalogue_path"] = csv_bytes([{"post_type": "SP", "max_extension_ft": 13.826,
                                                       "rated_capacity_lb": 4748.1}])
        report = check_frame_temporary(config, sources)["zone_lifts"][0]["shoring"]
        self.assertEqual(report["capacity_comparison"], "pass")
        self.assertEqual(report["extension_comparison"], "pass")
        sources["shoring_catalogue_path"] = csv_bytes([{"post_type": "SP", "max_extension_ft": 13.825,
                                                       "rated_capacity_lb": 4748.0}])
        report = check_frame_temporary(config, sources)["zone_lifts"][0]["shoring"]
        self.assertEqual(report["capacity_comparison"], "fail")
        self.assertEqual(report["extension_comparison"], "fail")
        sources["occupation_path"] = b"zone_lift,space_below_in_use\n"
        report = check_frame_temporary(config, sources)["zone_lifts"][0]
        self.assertAlmostEqual(report["shoring"]["load_psf"], 372.6)
        self.assertEqual(report["scaffold"]["duty_class"], "light")

    def test_harness_dispatch(self):
        config, sources, _ = example()

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config).encode() if path == "input.yaml" else sources[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_frame_temporary", {"input_path": "input.yaml", "output_path": "report.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["report.json"])["zone_lifts"][0]["scaffold"]["load_comparison"], "pass")


if __name__ == "__main__":
    unittest.main()
