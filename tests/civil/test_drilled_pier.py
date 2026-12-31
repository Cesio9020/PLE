"""Tests for IBC §1807.3.2 drilled-pier embedment and Broms (1964) lateral capacity checker."""

from __future__ import annotations

import unittest

from engineering.civil.geotechnical.drilled_pier import check_drilled_pier_lateral
from engineering.common.validation import InputError


class DrilledPierLateralTests(unittest.TestCase):
    def test_ibc_nonconstrained_and_constrained_embedment(self):
        # Acoustic screen post: 2.5 ft pier, P=3500 lb at h=8 ft, IBC Table 1806.2 sand S=150 psf/ft
        res_nc = check_drilled_pier_lateral({
            "pier_id": "SCR-P1",
            "evidence": "IBC 1807.3.2 test",
            "ibc_embedment": {
                "diameter_ft": 2.5, "lateral_load_lb": 3500.0, "load_height_ft": 8.0,
                "S_rate_psf_per_ft": 150.0, "constrained": False, "provided_depth_ft": 12.0,
            },
        })["ibc_embedment"]
        self.assertEqual(res_nc["constraint"], "nonconstrained_IBC_1807_3_2_1")
        self.assertGreater(res_nc["required_depth_ft"], 7.0)
        self.assertEqual(res_nc["status"], "pass")

        res_c = check_drilled_pier_lateral({
            "evidence": "constrained slab test",
            "ibc_embedment": {
                "diameter_ft": 2.5, "lateral_load_lb": 3500.0, "load_height_ft": 8.0,
                "S_rate_psf_per_ft": 150.0, "constrained": True, "provided_depth_ft": 12.0,
            },
        })["ibc_embedment"]
        # Constrained at ground surface requires less embedment than nonconstrained
        self.assertLess(res_c["required_depth_ft"], res_nc["required_depth_ft"])
        self.assertEqual(res_c["status"], "pass")

    def test_broms_cohesive_and_cohesionless_short_and_long(self):
        # Cohesive clay benchmark: L=5B, e=0 -> Hu/(cu*B^2) ≈ 7.94 (Broms 1964)
        clay = check_drilled_pier_lateral({
            "evidence": "Broms clay benchmark",
            "broms_lateral": {
                "soil_type": "cohesive", "diameter_ft": 2.0, "embedment_ft": 10.0,
                "load_height_ft": 0.0, "cu_ksf": 1.0, "P_demand_kip": 12.0, "safety_factor": 2.0,
            },
        })["broms_lateral"]
        self.assertAlmostEqual(clay["Hu_short_kip"] / (1.0 * 4.0), 7.94, delta=0.05)
        self.assertEqual(clay["status"], "pass")

        # Cohesionless sand: long pile when My is low
        sand = check_drilled_pier_lateral({
            "evidence": "Broms sand long pile",
            "broms_lateral": {
                "soil_type": "cohesionless", "diameter_ft": 2.5, "embedment_ft": 18.0,
                "load_height_ft": 6.0, "gamma_eff_kcf": 0.120, "phi_deg": 32.0,
                "My_pier_kip_ft": 120.0, "P_demand_kip": 6.0, "safety_factor": 2.0,
            },
        })["broms_lateral"]
        self.assertEqual(sand["governing_mode"], "long_flexible_pile_flexural_hinge")
        self.assertLess(sand["Hu_long_kip"], sand["Hu_short_kip"])
        self.assertAlmostEqual(sand["H_allowable_kip"], 7.35, delta=0.25)
        self.assertEqual(sand["status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_drilled_pier_lateral({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
