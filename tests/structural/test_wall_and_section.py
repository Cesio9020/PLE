"""Tests for ACI 318 slender wall P-delta, RC flexure/shear, and wall opening jamb checks."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.structural.concrete.wall_and_section import check_concrete_wall_and_section


class ConcreteWallAndSectionTests(unittest.TestCase):
    def test_slender_tilt_up_wall_p_delta_and_service_deflection(self):
        # 28 ft tall, 9.25 in thick tilt-up panel, single center mat (#5 @ 8" = 0.465 in2/ft), 35 psf factored wind
        report = check_concrete_wall_and_section({
            "element_id": "PANEL-N1",
            "evidence": "ACI 318 §11.8 test",
            "slender_wall": {
                "height_ft": 28.0, "thickness_in": 9.25, "d_in": 4.625,
                "fc_psi": 4000.0, "fy_psi": 60000.0, "As_in2_per_ft": 0.465,
                "wu_psf": 35.0, "Pu_roof_klf": 3.0, "ledger_eccentricity_in": 7.0,
                "wa_service_psf": 22.0, "Pa_roof_klf": 2.2,
            },
        })
        sw = report["slender_wall"]
        self.assertFalse(sw["exceeds_0p06_fcAg_limit"])
        self.assertGreater(sw["p_delta_magnifier"], 1.05)
        self.assertEqual(sw["section_control"], "tension_controlled")
        self.assertEqual(sw["phi"], 0.90)
        self.assertTrue(sw["phi_Mn_ge_Mcr"])
        self.assertEqual(sw["status"], "pass")
        self.assertEqual(sw["service_deflection"]["status"], "pass")

    def test_rc_section_and_shear_wall_mep_opening(self):
        report = check_concrete_wall_and_section({
            "element_id": "SW-1",
            "evidence": "RFI pipe sleeve check",
            "rc_section": {
                "b_in": 12.0, "h_in": 24.0, "d_in": 21.5,
                "fc_psi": 5000.0, "fy_psi": 60000.0, "As_in2": 3.16,
                "Av_in2": 0.22, "s_stirrup_in": 8.0,
                "Mu_kip_ft": 250.0, "Vu_kip": 45.0,
            },
            "wall_opening": {
                "wall_thickness_in": 12.0, "fc_psi": 5000.0, "fy_psi": 60000.0,
                "opening_diameter_in": 18.0,
                "As_vert_in2_per_ft": 0.62, "As_horiz_in2_per_ft": 0.62,
                "Vu_across_opening_kip": 35.0,
                "provided_jamb_As_each_side_in2": 1.24,
                "provided_header_As_each_face_in2": 1.24,
            },
        })
        self.assertEqual(report["rc_section"]["flexure_status"], "pass")
        self.assertEqual(report["rc_section"]["shear_status"], "pass")
        wo = report["wall_opening"]
        self.assertAlmostEqual(wo["As_vert_interrupted_in2"], 0.93, places=3)
        self.assertEqual(wo["jamb_status"], "pass")
        self.assertGreater(wo["estimated_bar_extension_ld_in"], 12.0)

    def test_inplane_shear_wall_and_boundary_element(self):
        # 16 ft long (192 in), 40 ft tall (480 in), 14 in thick special shear wall
        res = check_concrete_wall_and_section({
            "element_id": "CORE-SW1",
            "evidence": "ACI 318 §18.10 test",
            "shear_wall_inplane": {
                "lw_in": 192.0, "hw_in": 480.0, "tw_in": 14.0,
                "fc_psi": 5000.0, "fy_psi": 60000.0,
                "rho_t": 0.0045, "rho_l": 0.0035,
                "Vu_kip": 650.0, "Pu_kip": 900.0, "Mu_kip_ft": 12000.0,
                "c_na_in": 44.0, "delta_u_in": 4.8, "hu_story_in": 168.0,
                "rho_boundary_long": 0.015,
            },
        })
        sw = res["shear_wall_inplane"]
        self.assertAlmostEqual(sw["alpha_c"], 2.0, places=3)
        self.assertEqual(sw["shear_status"], "pass")
        self.assertTrue(sw["min_web_steel_pass"])
        be = sw["boundary_element"]
        # delta_u/hw = 0.01 -> c_limit = 192 / (600 * 1.5 * 0.01) = 21.333 in -> c=44 triggers SBE
        self.assertAlmostEqual(be["displacement_method_18_10_6_2"]["c_limit_in"], 21.333, places=2)
        self.assertTrue(be["displacement_method_18_10_6_2"]["special_boundary_element_required"])
        self.assertTrue(be["stress_method_18_10_6_3"]["special_boundary_element_required"])
        self.assertAlmostEqual(be["sbe_horizontal_length_in"], 24.8, places=2)
        self.assertTrue(be["boundary_thickness_pass"])
        self.assertGreater(be["confinement_Ash_over_sbc_min"], 0.007)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_concrete_wall_and_section({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
