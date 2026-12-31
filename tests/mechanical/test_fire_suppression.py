"""Tests for NFPA 2001 clean-agent hold time, VESDA transport/dilution & NFPA 855 LFL gas ventilation."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.fire_suppression import check_fire_suppression_and_smoke


class FireSuppressionAndSmokeTests(unittest.TestCase):
    def test_clean_agent_hold_time_vesda_transport_and_lfl_ventilation(self):
        report = check_fire_suppression_and_smoke({
            "zone_id": "SUBFLOOR-BATT",
            "evidence": "NFPA 2001 / NFPA 72 / NFPA 855 test",
            "clean_agent_hold_time": {
                "agent": "fk_5_1_12", "enclosure_volume_m3": 500.0,
                "enclosure_height_m": 3.5, "protected_height_m": 2.6,
                "design_conc_pct": 5.3, "ela_m2": 0.04, "min_hold_time_min": 10.0,
            },
            "aspirating_smoke_transport": {
                "max_transport_time_s": 60.0,
                "detector_alarm_obs_pct_per_ft": 0.05,
                "total_detector_flow_lpm": 40.0, "worst_hole_flow_lpm": 2.0,
                "max_hole_sensitivity_pct_per_ft": 1.2,
                "segments": [
                    {"id": "BRANCH-1", "length_m": 15.0, "inner_diameter_mm": 21.0, "flow_lpm": 10.0},
                    {"id": "TRUNK-1", "length_m": 25.0, "inner_diameter_mm": 21.0, "flow_lpm": 40.0},
                ],
            },
            "gas_dilution_ventilation": {
                "room_volume_ft3": 24000.0, "gas_release_cfm": 25.0,
                "gas_lfl_vol_pct": 4.0, "exhaust_cfm": 3200.0,
                "max_lfl_fraction_pct": 25.0, "min_ach": 6.0,
            },
        })
        ca = report["clean_agent_hold_time"]
        self.assertEqual(ca["status"], "pass")
        self.assertGreater(ca["hold_time_min"], 30.0)
        self.assertGreater(ca["required_agent_mass_kg"], 350.0)

        ve = report["aspirating_smoke_transport"]
        self.assertEqual(ve["transport_status"], "pass")
        self.assertEqual(ve["sensitivity_status"], "pass")
        self.assertAlmostEqual(ve["effective_hole_sensitivity_pct_per_ft"], 1.0, places=3)

        gv = report["gas_dilution_ventilation"]
        self.assertEqual(gv["lfl_status"], "pass")
        self.assertEqual(gv["ach_status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_fire_suppression_and_smoke({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
