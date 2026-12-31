"""Tests for plate HX (LMTD/e-NTU), expansion & buffer tanks, valve Cv balancing & pump TAB/NPSHa."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.hydronic_hx import size_heat_exchanger_and_hydronic_loop


class HydronicHXTests(unittest.TestCase):
    def test_cdu_plate_hx_expansion_buffer_valves_and_pump_tab(self):
        report = size_heat_exchanger_and_hydronic_loop({
            "system_id": "CDU-POD-1",
            "evidence": "CDU PG25, buffer tank, RDHx Cv & pump TAB test",
            "plate_hx": {
                "duty_kw": 1600.0, "hot_fluid": "pg25", "cold_fluid": "water",
                "hot_in_F": 104.0, "hot_out_F": 86.0, "cold_in_F": 78.0, "cold_out_F": 94.0,
                "U_btu_hr_ft2_F": 950.0, "fouling_factor_hr_ft2_F_btu": 0.0002, "heat_pump_cop": 4.0,
            },
            "expansion_and_buffer_tank": {
                "expansion_tank": {"system_volume_gal": 2500.0, "t_min_F": 50.0, "t_max_F": 110.0, "p_min_psig": 30.0, "p_max_psig": 90.0},
                "buffer_tank": {"it_load_kw": 2000.0, "ride_through_min": 4.0, "allowable_delta_T_F": 10.0, "stratification_efficiency": 0.85, "provided_volume_gal": 4000.0, "tank_count": 2},
            },
            "valve_balancing_and_pump_tab": {
                "valves": [{"id": "RDHX-1", "flow_gpm": 25.0, "valve_dp_psi": 5.0, "coil_dp_psi": 4.0, "selected_Cv": 12.0, "min_authority": 0.5}],
                "pump_tab": {"rated_flow_gpm": 1000, "rated_head_ft": 100, "rated_rpm": 1800, "rated_bhp": 32, "measured_flow_gpm": 800, "measured_head_ft": 64, "measured_rpm": 1440, "measured_bhp": 16.5},
                "npsha": {"sg": 0.85, "static_suction_head_ft": -8.0, "suction_friction_loss_ft": 4.0, "vapor_pressure_psia": 0.2, "npshr_ft": 12.0, "min_margin_ft": 2.0},
            },
        })
        hx = report["plate_hx"]
        self.assertGreater(hx["LMTD_F"], 8.0)
        self.assertGreater(hx["required_area_ft2"], 600.0)
        self.assertAlmostEqual(hx["booster_heat_pump"]["district_heat_delivered_kw"], 2133.33, delta=1.0)

        eb = report["expansion_and_buffer_tank"]
        self.assertGreater(eb["expansion_tank"]["required_total_tank_volume_gal"], 40.0)
        self.assertEqual(eb["buffer_tank"]["status"], "pass")

        vp = report["valve_balancing_and_pump_tab"]
        self.assertEqual(vp["valves"][0]["authority_status"], "pass")
        self.assertEqual(vp["valves"][0]["sizing_status"], "pass")
        self.assertEqual(vp["pump_tab"]["curve_match_status"], "pass")
        self.assertEqual(vp["npsha"]["status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            size_heat_exchanger_and_hydronic_loop({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
