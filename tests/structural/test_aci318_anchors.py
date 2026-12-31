"""Tests for ACI 318 Ch. 17 concrete anchor group strength and interaction checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.structural.anchors.aci318_anchors import check_concrete_anchors_aci318


class Aci318AnchorsTests(unittest.TestCase):
    def test_post_installed_seismic_group_with_overturning(self):
        report = check_concrete_anchors_aci318({
            "anchor_id": "UPS-1",
            "evidence": "ACI 318 Ch. 17 seismic UPS anchorage",
            "anchor_type": "post_installed",
            "cracked_concrete": True,
            "seismic_design": True,
            "fc_psi": 4000.0,
            "hef_in": 4.0,
            "da_in": 0.625,
            "Ase_in2": 0.226,
            "futa_psi": 100000.0,
            "ha_in": 8.0,
            "nx": 2, "ny": 2, "sx_in": 12.0, "sy_in": 24.0,
            "ca1_in": 8.0, "ca2_neg_in": 12.0, "ca2_pos_in": 12.0,
            "Np_single_lb": 4500.0,
            "overturning": {
                "Fp_lb": 3000.0, "Wp_lb": 5000.0, "cg_height_in": 40.0,
                "bolt_span_in": 24.0, "tension_anchors_per_row": 2, "total_anchors": 4,
                "dead_load_factor": 0.9, "omega0": 2.0,
            },
        })
        self.assertEqual(report["seismic_reduction_factor"], 0.75)
        self.assertGreater(report["overturning_demands"]["group_row_tension_Nua_lb"], 0.0)
        self.assertGreater(report["tension"]["phi_Ncbg_lb"], 5000.0)
        self.assertGreater(report["shear"]["phi_Vcbg_lb"], 5000.0)
        self.assertIn(report["interaction"]["power_5_3_status"], ("pass", "fail"))
        self.assertIn(report["interaction"]["linear_status"], ("pass", "fail"))

    def test_three_close_edges_triggers_hef_reduction(self):
        report = check_concrete_anchors_aci318({
            "evidence": "pedestal corner",
            "anchor_type": "cast_in",
            "fc_psi": 4000.0, "hef_in": 10.0, "da_in": 0.75, "Ase_in2": 0.334,
            "futa_psi": 58000.0, "ha_in": 24.0,
            "ca1_in": 6.0, "ca1_back_in": 6.0, "ca2_neg_in": 6.0, "ca2_pos_in": 20.0,
            "Nua_group_lb": 5000.0, "Vua_group_lb": 2000.0,
        })
        self.assertTrue(report["hef_reduced_for_3_edges"])
        self.assertAlmostEqual(report["hef_effective_in"], 4.0, places=3)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_concrete_anchors_aci318({
                "evidence": "bad", "anchor_type": "glue",
                "fc_psi": 4000, "hef_in": 4, "da_in": 0.5, "Ase_in2": 0.14, "futa_psi": 60000, "ha_in": 6,
            })


if __name__ == "__main__":
    unittest.main()
