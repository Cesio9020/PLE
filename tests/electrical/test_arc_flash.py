"""Tests for IEEE 1584-2002 / Ralph Lee arc-flash incident energy and NFPA 70E PPE checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.arc_flash import calculate_arc_flash_ieee1584


class ArcFlashIEEE1584Tests(unittest.TestCase):
    def test_lv_switchgear_benchmark_and_85pct_governing_and_mv_lee(self):
        report = calculate_arc_flash_ieee1584({
            "study_id": "AF-HALL-1",
            "evidence": "IEEE 1584 benchmark test",
            "buses": [
                {
                    "id": "LV-SWBD-1", "voltage_kv": 0.48, "equipment_type": "switchgear",
                    "grounding": "solidly_grounded", "bolted_fault_ka": 20.0,
                    "clearing_time_s": 0.20, "clearing_time_85pct_s": 0.20,
                    "working_distance_in": 24.0, "max_incident_energy_cal_cm2": 8.0,
                },
                {
                    # 85% reduced arcing current trips slower -> governs incident energy!
                    "id": "PDU-A1", "voltage_kv": 0.415, "equipment_type": "mcc_panel",
                    "bolted_fault_ka": 18.0, "clearing_time_s": 0.05, "clearing_time_85pct_s": 0.45,
                },
                {
                    "id": "MV-SWGR-13p8", "voltage_kv": 13.8, "equipment_type": "switchgear",
                    "bolted_fault_ka": 15.0, "clearing_time_s": 0.25,
                },
                {
                    "id": "SUB-34p5", "voltage_kv": 34.5, "bolted_fault_ka": 12.0, "clearing_time_s": 0.15,
                },
            ],
        })
        lv, pdu, mv, sub = report["buses"]
        self.assertAlmostEqual(lv["arcing_current_100pct_ka"], 11.22, delta=0.1)
        self.assertAlmostEqual(lv["incident_energy_cal_cm2"], 4.77, delta=0.1)
        self.assertEqual(lv["ppe_category"], "PPE_Cat_2")
        self.assertEqual(lv["status"], "pass")

        self.assertEqual(pdu["governing_case"], "85pct_reduced_arcing_current")
        self.assertGreater(pdu["incident_energy_85pct_cal_cm2"], pdu["incident_energy_100pct_cal_cm2"])

        self.assertEqual(mv["method"], "IEEE_1584_2002_empirical")
        self.assertEqual(sub["method"], "Ralph_Lee_above_15kV")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            calculate_arc_flash_ieee1584({"evidence": "empty", "buses": []})


if __name__ == "__main__":
    unittest.main()
