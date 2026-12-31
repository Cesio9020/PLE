"""Tests for FHWA GEC-11 / AASHTO MSE retaining wall stability checker."""

from __future__ import annotations

import unittest

from engineering.civil.geotechnical.mse_wall import check_mse_wall
from engineering.common.validation import InputError


class MSERetainingWallTests(unittest.TestCase):
    def test_mse_wall_static_seismic_and_geogrid_layers(self):
        # 16 ft tall switchyard terrace MSE wall, L=12 ft (0.75 H), phi=34 reinforced, phi=30 retained, pga=0.25g
        report = check_mse_wall({
            "wall_id": "MSE-SWYD-1",
            "evidence": "FHWA GEC-11 MSE test",
            "wall_height_ft": 16.0, "reinforcement_length_ft": 12.0,
            "reinforced_gamma_pcf": 125.0, "reinforced_phi_deg": 34.0,
            "retained_gamma_pcf": 120.0, "retained_phi_deg": 30.0,
            "surcharge_psf": 250.0, "q_allow_ksf": 4.0, "pga_g": 0.25,
            "reinforcement_type": "geogrid",
            "layers": [
                {"id": "G1_top", "depth_z_ft": 2.0, "spacing_sv_ft": 2.0, "T_al_lb_per_ft": 1800.0},
                {"id": "G2_mid", "depth_z_ft": 8.0, "spacing_sv_ft": 2.0, "T_al_lb_per_ft": 1800.0},
                {"id": "G3_bot", "depth_z_ft": 14.0, "spacing_sv_ft": 2.0, "T_al_lb_per_ft": 1800.0},
            ],
        })
        st = report["external_static"]
        self.assertEqual(st["sliding_status"], "pass")
        self.assertEqual(st["overturning_status"], "pass")
        self.assertEqual(st["eccentricity_status"], "pass")
        self.assertEqual(st["bearing_status"], "pass")

        se = report["external_seismic"]
        self.assertGreater(se["Kae"], st["Ka_retained"])
        self.assertEqual(se["sliding_status"], "pass")
        self.assertEqual(se["overturning_status"], "pass")

        il = report["internal_layers"]
        self.assertTrue(il["all_rupture_pass"])
        # Top layer at z=2 ft has smaller overburden & longer La -> lowest pullout FS; verify layers computed
        self.assertEqual(len(il["layers"]), 3)
        self.assertGreater(il["layers"][2]["pullout_fs"], il["layers"][0]["pullout_fs"])

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_mse_wall({"evidence": "missing required"})


if __name__ == "__main__":
    unittest.main()
