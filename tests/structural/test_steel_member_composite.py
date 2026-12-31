"""Tests for AISC 360 steel column/beam-column and composite beam checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.structural.steel_beams.steel_member_composite import check_steel_member_and_composite


class SteelMemberCompositeTests(unittest.TestCase):
    def test_column_buckling_and_h1_interaction(self):
        # W10x49 column: Ag=14.4, Fy=50, rx=4.35, ry=2.54, Lx=Ly=14 ft, K=1.0
        report = check_steel_member_and_composite({
            "member_id": "COL-1",
            "evidence": "AISC 360 test",
            "compression": {"Ag_in2": 14.4, "Fy_ksi": 50, "rx_in": 4.35, "ry_in": 2.54, "Lx_ft": 14, "Ly_ft": 14},
            "Mcx_kip_ft": 226.0,
            "Mcy_kip_ft": 106.0,
            "Vc_kip": 102.0,
            "load_cases": [
                {"id": "LC1_high_axial", "Pr_kip": 200.0, "Mrx_kip_ft": 60.0, "Mry_kip_ft": 10.0, "Vr_kip": 25.0},
                {"id": "LC2_low_axial", "Pr_kip": 50.0, "Mrx_kip_ft": 100.0, "Mry_kip_ft": 20.0},
            ],
        })
        comp = report["compression"]
        self.assertEqual(comp["governing_axis"], "y")
        self.assertAlmostEqual(comp["governing_kl_r"], 168.0 / 2.54, places=2)
        self.assertEqual(comp["buckling_mode"], "inelastic_flexural_buckling")
        self.assertAlmostEqual(comp["Pc_kip"], 470.61, delta=1.0)

        lc1, lc2 = report["interaction_cases"]
        self.assertEqual(lc1["equation"], "AISC_H1-1a")
        self.assertEqual(lc1["status"], "pass")
        self.assertEqual(lc2["equation"], "AISC_H1-1b")
        self.assertEqual(lc2["status"], "pass")

    def test_composite_beam_full_and_partial_action(self):
        # W18x35 (d=17.7, bf=6.0, tf=0.425, tw=0.30, As=10.3, Ix=510), 30ft span, 10ft spacing, 3.25" slab over 3" deck
        base = {
            "span_ft": 30.0, "beam_spacing_ft": 10.0,
            "d_in": 17.7, "bf_in": 6.0, "tf_in": 0.425, "tw_in": 0.30,
            "As_in2": 10.3, "Ix_in4": 510.0, "Fy_ksi": 50.0, "fc_ksi": 4.0,
            "slab_thickness_above_deck_in": 3.25, "deck_rib_height_in": 3.0,
            "Mu_kip_ft": 400.0, "w_live_klf": 1.5, "deflection_limit_ratio": 360.0,
        }
        full = check_steel_member_and_composite({
            "evidence": "composite test",
            "composite_beam": {**base, "full_composite": True},
        })["composite_beam"]
        self.assertEqual(full["pna_location"], "concrete_slab")
        self.assertGreater(full["phi_Mn_kip_ft"], 500.0)
        self.assertEqual(full["flexure_status"], "pass")
        self.assertGreater(full["I_LB_in4"], 1200.0)

        partial = check_steel_member_and_composite({
            "evidence": "partial composite test",
            "composite_beam": {**base, "stud_count_half_span": 10, "stud_qn_kip": 21.5},
        })["composite_beam"]
        self.assertIn(partial["pna_location"], ("steel_top_flange", "steel_web"))
        self.assertLess(partial["phi_Mn_kip_ft"], full["phi_Mn_kip_ft"])
        self.assertLess(partial["I_LB_in4"], full["I_LB_in4"])

    def test_web_concentrated_load_and_monorail_hoist(self):
        # W18x50: d=18.0, tw=0.355, tf=0.570, k=0.972, bf=7.5, Sx=88.9, Ix=800
        res = check_steel_member_and_composite({
            "evidence": "grillage + monorail test",
            "web_concentrated_load": {
                "Fy_ksi": 50.0, "d_in": 18.0, "tw_in": 0.355, "tf_in": 0.570,
                "k_in": 0.972, "lb_in": 6.0, "distance_from_end_in": 3.0, "Ru_kip": 95.0,
            },
            "monorail_hoist": {
                "span_ft": 24.0, "lifted_load_kip": 10.0, "hoist_trolley_weight_kip": 1.5,
                "wheel_spacing_ft": 4.0, "beam_self_weight_klf": 0.050,
                "Sx_in3": 88.9, "Sy_in3": 10.1, "Ix_in4": 800.0, "Fy_ksi": 50.0,
                "bf_in": 7.5, "tf_in": 0.570, "tw_in": 0.355, "wheel_edge_dist_in": 0.75,
                "fatigue_cycles": 200000, "fatigue_category": "A",
            },
        })
        wcl = res["web_concentrated_load"]
        self.assertEqual(wcl["web_local_yielding"]["location"], "end_J10-3")
        self.assertEqual(wcl["web_local_crippling"]["location"], "end_J10-5b")
        self.assertEqual(wcl["governing_limit_state"], "web_local_crippling")
        self.assertTrue(wcl["bearing_stiffeners_required"])

        mh = res["monorail_hoist"]
        self.assertAlmostEqual(mh["P_with_impact_kip"], 14.0, places=3)
        self.assertAlmostEqual(mh["H_lateral_kip"], 2.3, places=3)
        self.assertEqual(mh["flexure_status"], "pass")
        self.assertEqual(mh["deflection_status"], "pass")
        self.assertEqual(mh["bottom_flange_local_bending"]["status"], "pass")
        self.assertEqual(mh["fatigue"]["status"], "pass")
        self.assertGreater(mh["fatigue"]["F_SR_allowable_ksi"], 24.0)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_steel_member_and_composite({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
