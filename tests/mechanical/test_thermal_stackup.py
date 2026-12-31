"""Tests for GPU cold-plate thermal stack-up, pipe-insulation condensation & side-stream filtration."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.thermal_stackup import analyze_thermal_stackup_and_condensation


class ThermalStackupAndCondensationTests(unittest.TestCase):
    def test_gpu_cold_plate_dewpoint_insulation_and_sidestream_filtration(self):
        report = analyze_thermal_stackup_and_condensation({
            "system_id": "AI-SLED-LOOP",
            "evidence": "cold plate, condensation & filtration test",
            "cold_plate_stackup": {
                "chip_tdp_W": 1000.0, "supply_coolant_C": 35.0, "nominal_branch_flow_lpm": 3.0,
                "R_jc_C_per_W": 0.015, "R_tim_C_per_W": 0.010, "tim_aging_multiplier": 1.3,
                "R_coldplate_nom_C_per_W": 0.012, "flow_maldistribution_factor": 0.85,
                "max_junction_C": 85.0, "min_margin_C": 5.0,
            },
            "pipe_insulation_condensation": {
                "ambient_Tdb_C": 26.0, "ambient_RH_pct": 65.0, "fluid_temp_C": 18.0,
                "pipe_od_mm": 114.3, "insulation_k_W_m_K": 0.036, "h_outer_W_m2_K": 9.0,
                "dewpoint_margin_C": 1.0, "provided_thickness_mm": 25.0,
            },
            "sidestream_filtration": {
                "system_volume_gal": 12000.0, "main_loop_flow_gpm": 2000.0,
                "bypass_pct": 7.5, "filter_efficiency": 0.90, "target_reduction_pct": 95.0,
                "elapsed_hours": 6.0,
            },
        })
        cp = report["cold_plate_stackup"]
        self.assertEqual(cp["status"], "pass")
        self.assertGreater(cp["thermal_margin_C"], 5.0)

        pi = report["pipe_insulation_condensation"]
        # 26 C @ 65% RH -> dew point ~18.9 C > 18.0 C fluid -> bare pipe condenses; 25mm elastomeric passes!
        self.assertAlmostEqual(pi["ambient_dewpoint_C"], 18.9, delta=0.2)
        self.assertTrue(pi["bare_pipe_condensation_risk"])
        self.assertEqual(pi["status"], "pass")

        sf = report["sidestream_filtration"]
        self.assertAlmostEqual(sf["sidestream_flow_gpm"], 150.0, places=1)
        self.assertGreater(sf["achieved_reduction_pct"], 95.0)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            analyze_thermal_stackup_and_condensation({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
