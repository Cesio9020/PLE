"""Tests for ACI 318-19 isolated reinforced-concrete spread footing checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.structural.concrete.spread_footing import check_spread_footing_aci318


class SpreadFootingACI318Tests(unittest.TestCase):
    def test_braced_frame_footing_compression_moment_and_uplift(self):
        # 10 ft x 10 ft x 24 in thick footing, 18x18 column, fc=4000, fy=60000
        report = check_spread_footing_aci318({
            "footing_id": "F-BF1",
            "evidence": "ACI 318 spread footing test",
            "B_ft": 10.0, "L_ft": 10.0, "h_in": 24.0,
            "fc_psi": 4000.0, "fy_psi": 60000.0,
            "col_cx_in": 18.0, "col_cy_in": 18.0,
            "Pu_kip": 320.0, "Mux_kip_ft": 80.0, "Muy_kip_ft": 60.0,
            "Pu_uplift_kip": 40.0, "W_footing_and_soil_factored_kip": 55.0,
            "As_bottom_x_in2_per_ft": 0.72, "As_bottom_y_in2_per_ft": 0.72,
            "As_top_x_in2_per_ft": 0.55, "As_top_y_in2_per_ft": 0.55,
        })
        self.assertAlmostEqual(report["d_eff_in"], 20.25, places=2)
        self.assertFalse(report["partial_contact_warning"])
        self.assertEqual(report["punching_shear"]["status"], "pass")
        self.assertGreater(report["punching_shear"]["vu_eccentric_moment_psi"], 0.0)
        self.assertEqual(report["one_way_shear_x"]["status"], "pass")
        self.assertEqual(report["one_way_shear_y"]["status"], "pass")
        self.assertEqual(report["bottom_flexure_x"]["status"], "pass")
        self.assertEqual(report["column_bearing"]["status"], "pass")
        self.assertTrue(report["uplift"]["net_uplift_equilibrium_pass"])
        self.assertEqual(report["uplift"]["punching_uplift_status"], "pass")
        self.assertEqual(report["uplift"]["top_flexure_x"]["status"], "pass")

    def test_thin_footing_fails_punching(self):
        report = check_spread_footing_aci318({
            "evidence": "thin punching fail",
            "B_ft": 8.0, "L_ft": 8.0, "h_in": 12.0,
            "fc_psi": 3000.0, "fy_psi": 60000.0,
            "col_cx_in": 14.0, "col_cy_in": 14.0,
            "Pu_kip": 260.0,
        })
        self.assertEqual(report["punching_shear"]["status"], "fail")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_spread_footing_aci318({
                "evidence": "no loads", "B_ft": 6, "L_ft": 6, "h_in": 18,
                "fc_psi": 4000, "fy_psi": 60000, "col_cx_in": 12, "col_cy_in": 12,
            })


if __name__ == "__main__":
    unittest.main()
