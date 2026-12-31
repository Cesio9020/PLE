"""Tests for rigid mat / equipment pad foundation bearing, stability, mass ratio and vibration."""

from __future__ import annotations

import unittest

from engineering.civil.geotechnical.mat_foundation import check_mat_foundation
from engineering.common.validation import InputError


class MatFoundationTests(unittest.TestCase):
    def test_generator_mat_full_contact_biaxial_uplift_mass_ratio_and_vibration(self):
        # 42 ft x 16 ft x 3.5 ft mat for a 3 MW diesel generator (115 kip operating weight, 1800 rpm = 30 Hz)
        report = check_mat_foundation({
            "foundation_id": "GEN-MAT-1",
            "evidence": "3MW generator mat test",
            "length_x_ft": 42.0, "width_y_ft": 16.0, "thickness_ft": 3.5,
            "q_allow_ksf": 3.0,
            "equip_operating_weight_kip": 115.0,
            "min_mass_ratio": 2.5,
            "friction_mu": 0.45,
            "dynamic_kz_pci": 200.0,
            "operating_rpm": 1800.0,
            "load_cases": [
                {"id": "service_gravity", "P_additional_kip": 115.0},
                {"id": "seismic_biaxial", "P_additional_kip": 115.0, "Mx_kip_ft": 1400.0, "My_kip_ft": 2500.0, "Vx_kip": 80.0, "Vy_kip": 60.0, "q_allow_factor": 1.33},
            ],
        })
        # W_mat = 42 * 16 * 3.5 * 150 / 1000 = 352.8 kip; ratio = 352.8 / 115 = 3.068 >= 2.5
        self.assertAlmostEqual(report["W_mat_kip"], 352.8, places=1)
        self.assertEqual(report["mass_ratio"]["status"], "pass")
        self.assertEqual(report["vibration"]["status"], "pass")

        grav, seis = report["cases"]
        self.assertEqual(grav["bearing"]["contact_mode"], "full_contact")
        self.assertEqual(grav["bearing_status"], "pass")
        self.assertEqual(seis["bearing"]["contact_mode"], "partial_contact_biaxial")
        self.assertLess(seis["bearing"]["contact_area_pct"], 100.0)
        self.assertLess(seis["bearing"]["equilibrium_residual"], 1e-4)
        self.assertEqual(seis["overturning_status"], "pass")
        self.assertEqual(seis["sliding_status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_mat_foundation({
                "evidence": "bad", "length_x_ft": 0, "width_y_ft": 10, "thickness_ft": 2, "q_allow_ksf": 2,
            })


if __name__ == "__main__":
    unittest.main()
