"""Tests for triplen neutral heating/K-factor derating, Biot-Savart EMI clearance & NETA IR checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.neutral_emi_neta import check_neutral_emi_and_insulation


class NeutralEMIAndNETATests(unittest.TestCase):
    def test_triplen_neutral_biot_savart_emi_and_neta_busway_ir(self):
        report = check_neutral_emi_and_insulation({
            "study_id": "AISLE-EMI-NETA",
            "evidence": "IEEE C57.110, Biot-Savart & NETA ATS-2025 test",
            "triplen_neutral_and_kfactor": {
                "phase_fundamental_amps": 400.0, "P_ec_r_pu": 0.15, "neutral_ampacity_amps": 600.0,
                "harmonics": [
                    {"order": 3, "pct_of_I1": 40.0},
                    {"order": 5, "pct_of_I1": 20.0},
                    {"order": 9, "pct_of_I1": 10.0},
                ],
            },
            "magnetic_field_emi": {
                "max_flux_uT": 10.0,
                "conductors": [
                    {"x_m": -0.05, "y_m": 0.0, "current_amps": 1000.0, "phase_deg": 0.0},
                    {"x_m": 0.00, "y_m": 0.0, "current_amps": 1000.0, "phase_deg": -120.0},
                    {"x_m": 0.05, "y_m": 0.0, "current_amps": 1000.0, "phase_deg": 120.0},
                ],
                "targets": [
                    {"id": "TRAY-CLOSE", "x_m": 0.40, "y_m": 0.0},
                    {"id": "TRAY-FAR", "x_m": 2.00, "y_m": 0.0},
                ],
            },
            "neta_insulation_resistance": {
                "reference_temp_C": 20.0,
                "tests": [
                    {"id": "BUS-LV1", "measured_mohm": 45.0, "temp_C": 30.0, "run_length_ft": 250.0, "min_mohm_per_100ft": 100.0, "measured_10min_mohm": 110.0},
                    {"id": "BUS-MV1", "measured_mohm": 15.0, "temp_C": 20.0, "run_length_ft": 200.0, "min_mohm_per_100ft": 100.0},
                ],
            },
        })
        tn = report["triplen_neutral_and_kfactor"]
        # 3rd harmonic = 160 A/ph -> 480 A neutral; 9th = 40 A/ph -> 120 A neutral -> sqrt(480^2 + 120^2) = 494.77 A > 440 A phase RMS!
        self.assertAlmostEqual(tn["I_neutral_rms_amps"], 494.77, delta=0.5)
        self.assertTrue(tn["double_neutral_recommended"])
        self.assertEqual(tn["neutral_status"], "pass")
        self.assertLess(tn["ieee_c57_110_max_loading_pu"], 0.90)

        emi = report["magnetic_field_emi"]["targets"]
        self.assertEqual(emi[0]["status"], "fail")
        self.assertEqual(emi[1]["status"], "pass")
        self.assertGreater(emi[0]["min_clearance_from_bundle_center_m"], 0.40)

        neta = report["neta_insulation_resistance"]
        # BUS-LV1: 45 MOhm @ 30C -> 90 MOhm @ 20C >= 100*(100/250)=40 MOhm, PI=2.44 -> pass!
        # BUS-MV1: 15 MOhm @ 20C < 100*(100/200)=50 MOhm -> fail!
        self.assertEqual(neta["tests"][0]["status"], "pass")
        self.assertEqual(neta["tests"][1]["status"], "fail")
        self.assertEqual(neta["failing_ids"], ["BUS-MV1"])

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_neutral_emi_and_insulation({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
