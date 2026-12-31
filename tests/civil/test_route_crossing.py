"""Tests for vehicle swept-path/heavy-haul route clearance and AREMA/AASHTO buried casing crossing checker."""

from __future__ import annotations

import unittest

from engineering.civil.site_transport.route_crossing import check_route_clearance_and_crossing
from engineering.common.validation import InputError


class RouteClearanceAndCrossingTests(unittest.TestCase):
    def test_fire_apparatus_and_heavy_haul_route_checks(self):
        report = check_route_clearance_and_crossing({
            "route_id": "GSU-HEAVY-HAUL",
            "evidence": "route clearance test",
            "vehicle_route": {
                "turning_envelope": {
                    "vehicle_width_ft": 8.5, "wheelbase_ft": 20.0, "front_overhang_ft": 6.0,
                    "outer_turning_radius_ft": 45.0, "available_lane_width_ft": 20.0, "min_inner_radius_ft": 25.0,
                },
                "vertical_curves": [
                    {"id": "VC-CREST", "g1_pct": 4.0, "g2_pct": -4.0, "curve_length_ft": 100.0, "wheelbase_ft": 40.0, "ground_clearance_in": 18.0},
                    {"id": "VC-SHARP", "g1_pct": 6.0, "g2_pct": -4.0, "curve_length_ft": 0.0, "wheelbase_ft": 30.0, "ground_clearance_in": 8.0},
                ],
                "overhead_crossings": [
                    {"id": "HV-LINE", "attach_height_ft": 36.0, "span_ft": 200.0, "unit_weight_lb_per_ft": 1.2, "tension_lb": 2000.0, "vehicle_height_ft": 18.0, "min_clearance_ft": 10.0},
                ],
                "grade_segments": [{"id": "SEG-1", "grade_pct": 7.5, "max_grade_pct": 10.0}],
                "hose_reach_checks": [{"id": "HYD-1", "path_distance_ft": 120.0, "vertical_rise_ft": 20.0, "max_hose_reach_ft": 150.0}],
                "culvert_axle_check": {
                    "clear_span_ft": 12.0, "earth_cover_ft": 4.0, "axle_width_ft": 12.0,
                    "axles": [
                        {"offset_ft": 0.0, "load_kip": 50.0},
                        {"offset_ft": 5.0, "load_kip": 50.0},
                        {"offset_ft": 10.0, "load_kip": 50.0},
                    ],
                    "moment_capacity_kip_ft_per_ft": 35.0, "shear_capacity_kip_per_ft": 12.0,
                },
            },
        })
        vr = report["vehicle_route"]
        self.assertEqual(vr["turning_envelope"]["status"], "pass")
        self.assertAlmostEqual(vr["turning_envelope"]["inner_swept_radius_ft"], 28.23, delta=0.1)
        self.assertEqual(vr["vertical_curves"][0]["status"], "pass")
        self.assertEqual(vr["vertical_curves"][1]["status"], "fail")  # sharp crest rise = 9" > 8"
        self.assertEqual(vr["overhead_crossings"][0]["status"], "pass")
        self.assertEqual(vr["grade_segments"][0]["status"], "pass")
        self.assertEqual(vr["hose_reach_checks"][0]["status"], "pass")
        self.assertEqual(vr["culvert_axle_check"]["moment_status"], "pass")

    def test_arema_railroad_steel_casing_crossing(self):
        # 42 in OD x 0.625 in wall steel casing under 8 ft cover for Cooper E80 freight rail
        report = check_route_clearance_and_crossing({
            "route_id": "RR-XING-36",
            "evidence": "AREMA Ch. 1 §5 casing test",
            "buried_casing_crossing": {
                "outer_diameter_in": 42.0, "wall_thickness_in": 0.625,
                "cover_depth_ft": 8.0, "soil_unit_weight_pcf": 125.0,
                "live_load_type": "arema_e80", "soil_modulus_Ep_psi": 1000.0,
                "Fy_psi": 35000.0, "internal_pressure_psi": 150.0,
            },
        })
        bc = report["buried_casing_crossing"]
        self.assertAlmostEqual(bc["live_load_pressure_psf"], 1200.0, places=0)
        self.assertEqual(bc["deflection_status"], "pass")
        self.assertEqual(bc["wall_crushing_status"], "pass")
        self.assertEqual(bc["buckling_status"], "pass")
        self.assertEqual(bc["hoop_status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_route_clearance_and_crossing({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
