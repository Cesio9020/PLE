"""Tests for Korteweg-Joukowsky water-hammer/surge vessel and APHA LSI/RSI cooling-water chemistry."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.surge_and_chemistry import analyze_water_hammer_and_chemistry


class SurgeAndChemistryTests(unittest.TestCase):
    def test_60m_chw_riser_water_hammer_and_cooling_tower_lsi(self):
        report = analyze_water_hammer_and_chemistry({
            "system_id": "CHW-RISER-CT",
            "evidence": "Joukowsky surge & APHA LSI test",
            "water_hammer_surge": {
                "pipe_length_m": 60.0, "inner_diameter_mm": 300.0, "wall_thickness_mm": 9.5,
                "pipe_material": "steel", "velocity_m_s": 2.5, "static_pressure_bar": 6.0,
                "closure_time_s": 0.05, "pipe_rating_bar": 16.0, "max_allowable_pressure_bar": 15.0,
            },
            "cooling_water_chemistry": {
                "makeup_pH": 7.4, "makeup_calcium_hardness_ppm": 90.0,
                "makeup_alkalinity_ppm": 85.0, "makeup_tds_ppm": 250.0,
                "water_temp_C": 32.0, "cycles_of_concentration": 5.0,
                "max_lsi": 2.0, "max_tds_ppm": 1500.0,
                "circulation_gpm": 10000.0, "range_delta_T_F": 10.0,
            },
        })
        wh = report["water_hammer_surge"]
        # Steel 300mm/9.5mm wave speed ~1250 m/s -> Joukowsky dP ~ 998*1250*2.5/1e5 ~ 31 bar -> fails 16 bar rating without surge vessel!
        self.assertGreater(wh["wave_speed_m_s"], 1100.0)
        self.assertGreater(wh["joukowsky_delta_p_bar"], 25.0)
        self.assertEqual(wh["unprotected_status"], "fail_surge_vessel_required")
        self.assertGreater(wh["surge_vessel"]["required_total_vessel_volume_L"], 20.0)

        ch = report["cooling_water_chemistry"]
        self.assertGreater(ch["LSI"], 0.5)
        self.assertEqual(ch["water_tendency"], "scale_forming")
        self.assertEqual(ch["tds_status"], "pass")
        self.assertAlmostEqual(ch["water_balance"]["evaporation_gpm"], 85.0, delta=1.0)
        self.assertAlmostEqual(ch["water_balance"]["makeup_gpm"], 106.25, delta=1.0)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            analyze_water_hammer_and_chemistry({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
