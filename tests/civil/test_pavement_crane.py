"""Tests for AASHTO 1993 pavement/CBR subgrade and crane outrigger/track bearing & boom clearance."""

from __future__ import annotations

import unittest

from engineering.civil.geotechnical.pavement_crane import check_pavement_and_crane_bearing
from engineering.common.validation import InputError


class PavementAndCraneBearingTests(unittest.TestCase):
    def test_aashto_rigid_pavement_and_cbr_undercut_screening(self):
        report = check_pavement_and_crane_bearing({
            "site_id": "HAUL-ROAD",
            "evidence": "AASHTO 1993 rigid pavement test",
            "pavement_subgrade": {
                "pavement_type": "rigid",
                "cbr_tests": [
                    {"id": "S1", "cbr": 8.0},
                    {"id": "S2", "cbr": 3.5},
                    {"id": "S3", "cbr": 6.5},
                ],
                "min_cbr_required": 5.0,
                "design_cbr": 6.0,
                "esals_W18": 5_000_000.0,
                "reliability_pct": 90.0,
                "Sc_modulus_of_rupture_psi": 650.0,
                "J_load_transfer": 3.2,
                "provided_slab_thickness_in": 9.5,
            },
        })
        ps = report["pavement_subgrade"]
        self.assertEqual(ps["cbr_summary"]["status"], "fail_undercut_required")
        self.assertEqual(len(ps["cbr_summary"]["failing_locations"]), 1)
        # Classic AASHTO 90% 5M ESAL rigid slab on k~150 is ~9.0 in
        self.assertAlmostEqual(ps["aashto_design"]["required_slab_thickness_in"], 9.0, delta=0.4)
        self.assertEqual(ps["aashto_design"]["status"], "pass")

    def test_crawler_crane_bearing_exclusion_and_boom_clearance(self):
        report = check_pavement_and_crane_bearing({
            "site_id": "CHILLER-LIFT",
            "evidence": "crawler crane staging test",
            "crane_pad": {
                "crane_type": "crawler_track",
                "q_allow_psf": 3500.0,
                "total_vertical_load_kip": 320.0,
                "overturning_moment_kip_ft": 900.0,
                "track_count": 2,
                "track_length_ft": 24.0,
                "track_width_ft": 3.5,
                "mat_thickness_ft": 1.0,
                "buried_utility_depth_ft": 6.0,
                "max_utility_surcharge_psf": 1200.0,
                "excavation_depth_ft": 8.0,
                "edge_distance_ft": 10.0,
                "boom_clearance": {
                    "boom_length_ft": 120.0, "pick_radius_ft": 64.0,
                    "pivot_height_ft": 7.0, "pivot_offset_ft": 4.0,
                    "obstacle_distance_ft": 34.0, "obstacle_height_ft": 32.0,
                    "min_clearance_ft": 10.0,
                },
            },
        })
        cp = report["crane_pad"]
        self.assertEqual(cp["contact_mode"], "trapezoidal_full_track")
        self.assertEqual(cp["bearing_status"], "pass")
        self.assertEqual(cp["buried_utility_surcharge"]["status"], "pass")
        self.assertEqual(cp["exclusion_zone"]["status"], "pass")
        self.assertEqual(cp["boom_clearance"]["status"], "pass")
        self.assertAlmostEqual(cp["boom_clearance"]["boom_angle_deg"], 60.0, places=1)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_pavement_and_crane_bearing({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
