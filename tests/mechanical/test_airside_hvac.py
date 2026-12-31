"""Tests for ASHRAE air-side psychrometrics/CRAH coil, duct/exhaust static loss, floor tiles & IEC bin checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.airside_hvac import analyze_airside_psychrometrics_and_duct


class AirsidePsychrometricsAndDuctTests(unittest.TestCase):
    def test_crah_coil_exhaust_static_floor_tiles_and_iec_bins(self):
        report = analyze_airside_psychrometrics_and_duct({
            "system_id": "HALL-AIR-1",
            "evidence": "ASHRAE air-side benchmark test",
            "psychrometrics_and_coil": {
                "airflow_cfm": 80000.0, "entering_Tdb_F": 95.0, "entering_RH_pct": 25.0,
                "leaving_Tdb_F": 75.0, "chw_delta_T_F": 12.0,
                "installed_units": 5, "redundant_units": 1,
                "unit_rated_cfm": 22000.0, "unit_rated_fan_kw": 12.0,
                "required_sensible_kw": 480.0,
            },
            "duct_and_exhaust_pressure": {
                "airflow_cfm": 18000.0, "gas_temp_F": 900.0, "max_pressure_drop_inwg": 25.0,
                "segments": [
                    {"id": "EXH-PIPE", "diameter_in": 20.0, "length_ft": 40.0, "loss_coeff_C": 1.8},
                    {"id": "SILENCER", "fixed_dp_inwg": 6.5},
                ],
            },
            "floor_tile_schedule": {
                "underfloor_static_inwg": 0.08, "rack_delta_T_F": 22.0,
                "tiles": [
                    {"id": "R1", "open_area_pct": 56.0, "rack_kw": 10.0, "tile_count": 1},
                    {"id": "R2", "open_area_pct": 25.0, "rack_kw": 15.0, "tile_count": 1},
                ],
            },
            "iec_weather_bin": {
                "it_load_kw": 5000.0, "supply_setpoint_F": 78.0, "return_temp_F": 100.0,
                "hx_effectiveness_dry": 0.72, "hx_effectiveness_wet": 0.80,
                "bins": [
                    {"hours": 4000, "Tdb_F": 55.0, "Twb_F": 48.0},
                    {"hours": 3500, "Tdb_F": 78.0, "Twb_F": 62.0},
                    {"hours": 1260, "Tdb_F": 98.0, "Twb_F": 76.0},
                ],
            },
        })
        pc = report["psychrometrics_and_coil"]
        self.assertGreater(pc["sensible_capacity_kw"], 480.0)
        self.assertEqual(pc["capacity_status"], "pass")
        self.assertEqual(pc["fan_wall_redundancy"]["failover_airflow_status"], "pass")

        de = report["duct_and_exhaust_pressure"]
        self.assertEqual(de["status"], "pass")
        self.assertLess(de["gas_density_lb_per_ft3"], 0.04)  # hot 900 F exhaust

        ft = report["floor_tile_schedule"]
        self.assertEqual(ft["tiles"][0]["status"], "pass")
        self.assertEqual(ft["tiles"][1]["status"], "fail_undercooled")

        iec = report["iec_weather_bin"]
        self.assertEqual(iec["dry_mode_hours"], 4000.0)
        self.assertEqual(iec["wet_evap_hours"], 3500.0)
        self.assertEqual(iec["trim_dx_hours"], 1260.0)
        self.assertGreater(iec["peak_makeup_water_gpm"], 10.0)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            analyze_airside_psychrometrics_and_duct({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
