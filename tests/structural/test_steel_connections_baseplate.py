"""Tests for AISC 360 gusset/weld/prying and Design Guide 1 base-plate checker."""

from __future__ import annotations

import math
import unittest

from engineering.common.validation import InputError
from engineering.structural.anchors.steel_connections_baseplate import check_steel_connection_and_baseplate


class SteelConnectionsBaseplateTests(unittest.TestCase):
    def test_gusset_whitmore_block_shear_and_fillet_weld(self):
        report = check_steel_connection_and_baseplate({
            "connection_id": "CBF-G1",
            "evidence": "AISC 360 connection test",
            "plate_gusset": {
                "Fy_ksi": 50.0, "Fu_ksi": 65.0, "thickness_in": 0.75,
                "gross_area_in2": 12.0, "net_area_in2": 10.0, "shear_lag_U": 0.85,
                "demand_tension_kip": 250.0, "demand_compression_kip": 200.0,
                "whitmore": {
                    "connection_length_in": 12.0, "outer_gage_in": 6.0,
                    "unbraced_lengths_in": [10.0, 14.0, 12.0], "K_factor": 0.5,
                },
                "block_shear": {"Agv_in2": 9.0, "Anv_in2": 6.75, "Ant_in2": 2.5, "Ubs": 1.0},
                "fillet_weld": {
                    "weld_size_in": 0.375, "total_length_in": 36.0, "FEXX_ksi": 70.0,
                    "load_angle_deg": 0.0, "weld_lines_per_plate": 2,
                },
            },
        })
        pg = report["plate_gusset"]
        self.assertAlmostEqual(pg["whitmore"]["whitmore_width_in"], 6.0 + 24.0 * math.tan(math.radians(30.0)), places=3)
        self.assertEqual(pg["whitmore"]["compression_status"], "pass")
        self.assertEqual(pg["block_shear"]["status"], "pass")
        self.assertEqual(pg["fillet_weld"]["status"], "pass")

    def test_base_plate_concentric_large_moment_and_prying(self):
        conc = check_steel_connection_and_baseplate({
            "evidence": "DG1 concentric",
            "base_plate": {
                "N_in": 20.0, "B_in": 18.0, "d_in": 12.2, "bf_in": 12.1,
                "Fy_ksi": 36.0, "fc_ksi": 4.0, "Pu_kip": 400.0, "A2_over_A1": 2.0,
                "plate_thickness_in": 1.5,
            },
        })["base_plate"]
        self.assertEqual(conc["case"], "concentric")
        self.assertEqual(conc["bearing_status"], "pass")
        self.assertEqual(conc["thickness_status"], "pass")

        large_m = check_steel_connection_and_baseplate({
            "evidence": "DG1 large moment",
            "base_plate": {
                "N_in": 24.0, "B_in": 18.0, "d_in": 12.2, "bf_in": 12.1,
                "Fy_ksi": 36.0, "fc_ksi": 4.0, "Pu_kip": 100.0, "Mu_kip_ft": 180.0,
                "anchor_edge_dist_in": 2.0, "plate_thickness_in": 2.0,
            },
        })["base_plate"]
        self.assertEqual(large_m["case"], "large_moment")
        self.assertGreater(large_m["anchor_tension_Tu_kip"], 0.0)
        self.assertGreater(large_m["t_req_in"], 0.5)

        pry = check_steel_connection_and_baseplate({
            "evidence": "AISC Part 9 prying",
            "prying": {
                "T_kip": 20.0, "B_bolt_available_kip": 35.0,
                "b_in": 2.0, "a_in": 1.5, "p_tributary_in": 4.0,
                "d_hole_in": 0.9375, "d_bolt_in": 0.875, "t_plate_in": 0.75, "Fu_ksi": 65.0,
            },
        })["prying"]
        self.assertIn(pry["status"], ("pass", "fail"))
        self.assertGreater(pry["t_c_in"], 0.5)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_steel_connection_and_baseplate({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
