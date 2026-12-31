"""Tests for room pressure-cascade balance, water-side economizer bins & ASHRAE 15/34 refrigerant safety."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.economizer_cascade_ashrae15 import analyze_economizer_cascade_and_ashrae15


class EconomizerCascadeASHRAE15Tests(unittest.TestCase):
    def test_pressure_cascade_wse_bins_and_a2l_ashrae15(self):
        report = analyze_economizer_cascade_and_ashrae15({
            "facility_id": "CAMPUS-CHW-DOAS",
            "evidence": "DOAS cascade, WSE & ASHRAE 15 test",
            "room_pressure_cascade": {
                "rooms": [
                    {"id": "WHITE_SPACE", "target_pressure_pa": 15.0, "supply_cfm": 2500.0},
                    {"id": "CORRIDOR", "target_pressure_pa": 0.0},
                    {"id": "BATTERY_RM", "target_pressure_pa": -10.0, "exhaust_cfm": 1000.0},
                ],
                "paths": [
                    {"id": "WS-CORR", "from_room": "WHITE_SPACE", "to_room": "CORRIDOR", "leakage_area_ft2": 1.2},
                    {"id": "CORR-BATT", "from_room": "CORRIDOR", "to_room": "BATTERY_RM", "leakage_area_ft2": 0.8},
                    {"id": "WS-OUT", "from_room": "WHITE_SPACE", "to_room": "outdoors", "leakage_area_ft2": 1.5},
                ],
            },
            "waterside_economizer_bins": {
                "it_load_kw": 8000.0, "chws_temp_F": 54.0, "chwr_temp_F": 66.0,
                "tower_approach_F": 5.0, "hx_approach_F": 3.0,
                "bins": [
                    {"hours": 3500, "Twb_F": 42.0},  # CWS=47, HX=50 <= 54 -> full free cooling
                    {"hours": 2800, "Twb_F": 52.0},  # CWS=57, HX=60 in (54,66) -> integrated
                    {"hours": 2460, "Twb_F": 68.0},  # CWS=73, HX=76 >= 66 -> mechanical
                ],
            },
            "ashrae15_refrigerant_safety": {
                "refrigerant": "R-1234ze(E)", "largest_circuit_charge_lb": 1200.0,
                "room_volume_ft3": 80000.0, "room_floor_area_ft2": 4000.0,
                "provided_emergency_cfm": 4000.0,
            },
        })
        pc = report["room_pressure_cascade"]
        self.assertGreater(pc["total_outdoor_makeup_cfm"], 1000.0)
        self.assertEqual(pc["paths"][0]["flow_direction"], "WHITE_SPACE -> CORRIDOR")
        self.assertEqual(pc["paths"][1]["flow_direction"], "CORRIDOR -> BATTERY_RM")

        wse = report["waterside_economizer_bins"]
        self.assertEqual(wse["full_econ_max_wb_F"], 46.0)
        self.assertEqual(wse["full_free_cooling_hours"], 3500.0)
        self.assertEqual(wse["integrated_economizer_hours"], 2800.0)
        self.assertEqual(wse["mechanical_only_hours"], 2460.0)
        self.assertGreater(wse["free_cooling_fraction_pct"], 50.0)

        a15 = report["ashrae15_refrigerant_safety"]
        self.assertEqual(a15["ashrae34_safety_group"], "A2L")
        self.assertTrue(a15["is_flammable_or_A2L"])
        self.assertTrue(a15["exceeds_rcl_machinery_room_required"])
        # 100 * sqrt(1200) = 3464.1 CFM <= 4000 CFM -> pass
        self.assertAlmostEqual(a15["ashrae15_emergency_exhaust_cfm"], 3464.1, delta=1.0)
        self.assertEqual(a15["emergency_ventilation_status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            analyze_economizer_cascade_and_ashrae15({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
