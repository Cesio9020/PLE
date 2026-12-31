"""Tests for high-density AC/DC rack architecture comparison and ORv3/HPR/BBU ride-through checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.dc_rack_bbu import analyze_dc_rack_power_and_bbu


class DCRackPowerAndBBUTests(unittest.TestCase):
    def test_1mw_ai_rack_800vdc_vs_54vdc_and_orv3_bbu_holdup(self):
        report = analyze_dc_rack_power_and_bbu({
            "system_id": "AI-POD-1MW",
            "evidence": "800 VDC vs 54 VDC & ORv3 HPR BBU test",
            "dc_architecture_compare": {
                "rack_power_kw": 1000.0, "run_length_m": 15.0,
                "architectures": [
                    {"id": "54VDC", "system_type": "dc_2wire", "voltage_v": 54.0},
                    {"id": "415VAC", "system_type": "ac_3ph", "voltage_v": 415.0, "power_factor": 0.99},
                    {"id": "bipolar_400V", "system_type": "dc_bipolar_3wire", "voltage_v": 800.0, "conductor_count": 3},
                    {"id": "800VDC", "system_type": "dc_2wire", "voltage_v": 800.0},
                ],
            },
            "rack_shelf_and_bbu": {
                "rack_load_kw": 132.0, "bus_voltage_v": 50.0,
                "shelf_rated_kw": 33.0, "installed_shelves": 5, "redundant_shelves": 1,
                "busbar_ampacity_amps": 1400.0, "busbar_count": 2,
                "bbu_module_usable_wh": 2500.0, "bbu_module_max_kw": 30.0,
                "bbu_installed_modules": 6, "bbu_redundant_modules": 1,
                "bbu_efficiency": 0.96, "bbu_eol_factor": 0.80,
                "generator_transfer_time_s": 180.0,
            },
        })
        dc = report["dc_architecture_compare"]
        by_id = {a["id"]: a for a in dc["architectures"]}
        self.assertAlmostEqual(by_id["54VDC"]["line_current_amps"], 18518.52, delta=0.5)
        self.assertAlmostEqual(by_id["800VDC"]["line_current_amps"], 1250.0, delta=0.5)
        self.assertEqual(dc["lowest_copper_architecture"], "800VDC")
        self.assertLess(by_id["800VDC"]["copper_ratio_vs_first"], 0.05)

        rb = report["rack_shelf_and_bbu"]
        self.assertEqual(rb["shelf_redundancy_status"], "pass")  # 4 active * 33 = 132 kW >= 132 kW
        self.assertEqual(rb["busbar_status"], "pass")  # 2640 A / 2 bars = 1320 A <= 1400 A
        self.assertEqual(rb["bbu"]["bbu_power_status"], "pass")  # 5 * 30 = 150 >= 132 kW
        self.assertEqual(rb["bbu"]["holdup_status"], "pass")  # 5 * 2500 * 0.8 * 0.96 = 9600 Wh -> 261.8 s >= 180 s

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            analyze_dc_rack_power_and_bbu({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
