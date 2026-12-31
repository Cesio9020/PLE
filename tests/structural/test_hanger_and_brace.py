"""Tests for suspended trapeze hanger, threaded rod, and seismic sway-brace checker."""

from __future__ import annotations

import math
import unittest

from engineering.common.validation import InputError
from engineering.structural.anchors.hanger_and_brace import check_suspended_hanger_and_brace


class SuspendedHangerAndBraceTests(unittest.TestCase):
    def test_busway_trapeze_sway_brace_and_rod_stiffener_trigger(self):
        # 48 in strut supporting two 350 lb busways at 16" and 32", 45 deg seismic sway brace with Fp=600 lb
        report = check_suspended_hanger_and_brace({
            "assembly_id": "BW-TRAP-1",
            "evidence": "busway trapeze test",
            "trapeze_strut": {
                "span_in": 48.0, "Sx_in3": 0.45, "Ix_in4": 0.85, "Fy_ksi": 33.0,
                "point_loads": [
                    {"load_lb": 350.0, "position_in": 16.0},
                    {"load_lb": 350.0, "position_in": 32.0},
                ],
                "deflection_limit_ratio": 240.0,
            },
            "sway_brace": {
                "Fp_plf": 30.0, "brace_spacing_ft": 20.0,
                "brace_angle_from_vertical_deg": 45.0,
                "dead_load_at_brace_lb": 350.0, "brace_capacity_lb": 1200.0,
            },
            "threaded_rod": {
                "rod_diameter_in": 0.500, "Fu_ksi": 58.0, "Fy_ksi": 36.0,
                "unbraced_length_in": 36.0,
            },
        })
        st = report["trapeze_strut"]
        self.assertAlmostEqual(st["R_left_service_lb"], 350.0, places=2)
        self.assertAlmostEqual(st["M_max_service_lb_in"], 350.0 * 16.0, places=1)
        self.assertEqual(st["flexure_status"], "pass")

        sb = report["sway_brace"]
        self.assertAlmostEqual(sb["Fp_total_lb"], 600.0, places=2)
        self.assertAlmostEqual(sb["brace_axial_force_lb"], 600.0 * math.sqrt(2.0), places=1)
        self.assertAlmostEqual(sb["vertical_component_lb"], 600.0, places=1)
        # 0.9 * 350 = 315 < 600 -> net uplift compression 285 lb on 36" long 1/2" rod -> KL/r = 36/0.1 = 360 > 200 -> stiffener required!
        self.assertTrue(sb["rod_uplift_occurs"])
        self.assertAlmostEqual(sb["net_rod_uplift_compression_lb"], 285.0, places=1)
        self.assertEqual(sb["status"], "pass")

        rod = report["threaded_rod"]
        self.assertEqual(rod["tension_status"], "pass")
        self.assertTrue(rod["compression_buckling"]["slenderness_exceeds_200"])
        self.assertTrue(rod["compression_buckling"]["rod_stiffener_required"])
        self.assertEqual(rod["compression_buckling"]["status"], "fail")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_suspended_hanger_and_brace({"evidence": "empty"})
        with self.assertRaises(InputError):
            check_suspended_hanger_and_brace({
                "evidence": "both angles",
                "sway_brace": {
                    "Fp_lateral_lb": 100.0,
                    "brace_angle_from_vertical_deg": 45.0,
                    "brace_angle_from_horizontal_deg": 45.0,
                },
            })


if __name__ == "__main__":
    unittest.main()
