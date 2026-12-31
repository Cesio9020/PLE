"""Tests for IEEE 485/1184 UPS battery string & DC feeder sizing plus UPS/DRUPS TCO comparison."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.ups_battery_dc import size_ups_battery_and_dc_feeder


class UPSBatteryAndDCFeederTests(unittest.TestCase):
    def test_vrla_battery_strings_dc_feeder_and_ups_vs_drups_tco(self):
        # 1000 kW IT load, 96% inverter eff -> 1041.7 kW DC; 1.25 aging -> 1302.1 kW design
        # 240 cells @ 1.67 V/cell EOD = 400.8 V, 1850 W/cell -> 444 kW/string -> N=3 strings (+1 redundant = 4)
        report = size_ups_battery_and_dc_feeder({
            "system_id": "UPS-A1",
            "evidence": "IEEE 485 & 15-yr TCO test",
            "battery_dc_sizing": {
                "chemistry": "vrla", "it_load_kw": 1000.0, "inverter_efficiency": 0.96,
                "runtime_min": 10.0, "v_eod_string_v": 400.8, "aging_factor": 1.25,
                "cells_per_string": 240, "watts_per_cell": 1850.0, "redundant_strings": 1,
                "v_inv_min_v": 392.0,
                "dc_feeder": {
                    "one_way_length_ft": 100.0, "resistance_ohm_per_kft": 0.0258,
                    "parallel_sets": 4, "conductor_ampacity_amps": 750.0, "max_vdrop_pct": 2.0,
                },
            },
            "ups_tco_comparison": {
                "it_load_kw": 10000.0, "study_years": 15, "discount_rate": 0.06,
                "electricity_usd_per_kwh": 0.10, "cooling_overhead_factor": 1.15,
                "footprint_usd_per_sqft": 400.0,
                "options": [
                    {
                        "id": "2N_Static_VRLA", "capex_usd": 6_000_000, "annual_om_usd": 180_000,
                        "footprint_sqft": 4500, "load_fraction": 0.45,
                        "efficiency_curve": [{"load_pct": 25, "efficiency": 0.95}, {"load_pct": 50, "efficiency": 0.965}, {"load_pct": 100, "efficiency": 0.97}],
                        "replacements": [{"year": 5, "cost_usd": 1_200_000}, {"year": 10, "cost_usd": 1_200_000}],
                    },
                    {
                        "id": "2N_Static_LiIon", "capex_usd": 7_200_000, "annual_om_usd": 130_000,
                        "footprint_sqft": 2400, "operating_efficiency": 0.968,
                        "replacements": [{"year": 12, "cost_usd": 1_500_000}],
                    },
                ],
            },
        })
        bat = report["battery_dc_sizing"]
        self.assertEqual(bat["min_strings_N"], 3)
        self.assertEqual(bat["total_strings_with_redundancy"], 4)
        self.assertEqual(bat["dc_feeder"]["vdrop_status"], "pass")
        self.assertEqual(bat["dc_feeder"]["inverter_cutoff_status"], "pass")
        self.assertEqual(bat["dc_feeder"]["ampacity_status"], "pass")

        tco = report["ups_tco_comparison"]
        self.assertEqual(tco["lowest_tco_option"], "2N_Static_LiIon")
        self.assertGreater(tco["tco_spread_usd"], 500_000.0)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            size_ups_battery_and_dc_feeder({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
