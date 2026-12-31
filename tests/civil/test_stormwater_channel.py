"""Tests for stormwater runoff, detention/thermal routing, open-channel Manning/riprap & culvert checker."""

from __future__ import annotations

import unittest

from engineering.civil.hydraulics.stormwater_channel import analyze_stormwater_and_hydraulics
from engineering.common.validation import InputError


class StormwaterAndHydraulicsTests(unittest.TestCase):
    def test_runoff_detention_routing_thermal_channel_and_culvert(self):
        report = analyze_stormwater_and_hydraulics({
            "site_id": "CAMPUS-POND-1",
            "evidence": "stormwater & swale test",
            "runoff": {"area_acres": 12.0, "C_rational": 0.85, "intensity_in_per_hr": 4.2, "CN": 90, "rainfall_P_in": 5.5},
            "detention_routing": {
                "dt_min": 5.0,
                "initial_wsel_ft": 100.0,
                "top_of_berm_ft": 106.0,
                "min_freeboard_ft": 1.0,
                "max_outflow_cfs": 25.0,
                "stage_storage": [
                    {"elevation_ft": 100.0, "storage_ft3": 0.0},
                    {"elevation_ft": 102.0, "storage_ft3": 25000.0},
                    {"elevation_ft": 104.0, "storage_ft3": 60000.0},
                    {"elevation_ft": 106.0, "storage_ft3": 105000.0},
                ],
                "outlets": [
                    {"type": "orifice", "invert_ft": 100.0, "diameter_in": 15.0, "Cd": 0.62},
                    {"type": "weir", "crest_ft": 103.5, "length_ft": 10.0, "Cw": 3.1},
                ],
                "inflow_hydrograph_cfs": [0, 10, 25, 42, 38, 28, 18, 10, 5, 2, 0, 0, 0],
                "thermal": {
                    "streams": [
                        {"id": "blowdown", "flow_cfs": 0.4, "temp_F": 96.0},
                        {"id": "stormwater", "flow_cfs": 2.0, "temp_F": 72.0},
                    ],
                    "equilibrium_temp_F": 70.0,
                    "surface_area_ft2": 20000.0,
                    "decay_coeff_ft_per_day": 1.5,
                    "max_discharge_temp_F": 80.0,
                },
            },
            "open_channel": {
                "flow_cfs": 18.0, "slope_ft_per_ft": 0.015, "manning_n": 0.035,
                "bottom_width_ft": 4.0, "side_slope_z": 3.0, "channel_depth_ft": 2.0,
                "min_freeboard_ft": 0.5, "max_velocity_fps": 6.0,
            },
            "culvert": {
                "flow_cfs": 18.0, "diameter_in": 24.0, "length_ft": 60.0,
                "slope_ft_per_ft": 0.01, "max_headwater_ft": 3.5,
            },
        })
        self.assertAlmostEqual(report["runoff"]["rational"]["Q_peak_cfs"], 12.0 * 0.85 * 4.2, places=2)
        self.assertGreater(report["runoff"]["scs_cn"]["runoff_depth_in"], 4.0)

        dr = report["detention_routing"]
        self.assertLess(dr["peak_outflow_cfs"], dr["peak_inflow_cfs"])
        self.assertEqual(dr["outflow_status"], "pass")
        self.assertEqual(dr["freeboard_status"], "pass")
        self.assertEqual(dr["thermal"]["status"], "pass")
        self.assertLess(dr["thermal"]["cooled_temp_cstr_conservative_F"], dr["thermal"]["mixed_temp_F"])

        ch = report["open_channel"]
        self.assertEqual(ch["capacity_status"], "pass")
        self.assertEqual(ch["velocity_status"], "pass")
        self.assertGreater(ch["recommended_riprap_D50_in"], 0.0)

        cul = report["culvert"]
        self.assertEqual(cul["status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            analyze_stormwater_and_hydraulics({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
