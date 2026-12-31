"""Tests for IEEE 519 harmonics/filters, IEEE C37.112 relay TCC coordination, 87T & UL 1449 SPD checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.harmonics_protection import check_harmonics_and_protection


class HarmonicsAndProtectionTests(unittest.TestCase):
    def test_ieee519_harmonics_filter_relay_tcc_87t_and_spd(self):
        report = check_harmonics_and_protection({
            "study_id": "PQ-PROT-1",
            "evidence": "IEEE 519 / C37.112 / UL 1449 test",
            "ieee519_harmonics": {
                "voltage_ll_kv": 13.8, "I_sc_amps": 15000.0, "I_L_demand_amps": 600.0,
                "harmonics": [
                    {"order": 5, "pct_of_IL": 5.5},
                    {"order": 7, "pct_of_IL": 3.5},
                    {"order": 11, "pct_of_IL": 2.0},
                    {"order": 13, "pct_of_IL": 1.5},
                ],
                "filter_kvar": 1200.0, "filter_tuning_order": 4.7,
            },
            "relay_coordination": {
                "pairs": [{
                    "id": "MAIN-vs-FDR",
                    "min_cti_s": 0.30,
                    "downstream": {"name": "FDR-51", "curve": "ieee_very_inverse", "pickup_amps": 600.0, "tds": 1.0, "inst_pickup_amps": 6000.0, "inst_time_s": 0.05},
                    "upstream": {"name": "MAIN-51", "curve": "ieee_very_inverse", "pickup_amps": 1200.0, "tds": 2.5},
                    "fault_currents_amps": [2000.0, 4000.0, 8000.0],
                }],
                "transformer_87t": {
                    "mva_rating": 40.0, "v_hv_kv": 115.0, "v_lv_kv": 13.8,
                    "ct_hv_ratio": 60.0, "ct_lv_ratio": 400.0, "slope1_pct": 30.0,
                },
            },
            "spd_cascade": {
                "stages": [
                    {"id": "MSB-SPD", "location_type": "type1", "nominal_v_ln": 277.0, "mcov_v": 320.0, "vpr_v": 1200.0, "max_vpr_v": 1500.0, "in_ka": 20.0, "sccr_ka": 200.0, "available_fault_ka": 65.0},
                    {"id": "PDU-SPD", "location_type": "type2", "nominal_v_ln": 240.0, "mcov_v": 320.0, "vpr_v": 900.0, "max_vpr_v": 1000.0, "in_ka": 10.0, "sccr_ka": 100.0, "available_fault_ka": 22.0},
                ],
            },
        })
        harm = report["ieee519_harmonics"]
        # Isc/IL = 25 -> TDD limit 8.0%, odd 5/7 limit 7.0%, 11/13 limit 3.5% -> all pass
        self.assertEqual(harm["TDD_limit_pct"], 8.0)
        self.assertEqual(harm["overall_status"], "pass")
        self.assertGreater(harm["transformer_K_factor"], 1.0)
        self.assertGreater(harm["passive_filter"]["parallel_resonance_order"], 3.0)

        rc = report["relay_coordination"]
        self.assertEqual(rc["pairs"][0]["status"], "pass")
        self.assertEqual(rc["transformer_87t"]["slope1_status"], "pass")
        self.assertTrue(rc["transformer_87t"]["inrush_restraint_ok"])

        self.assertTrue(report["spd_cascade"]["all_pass"])

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_harmonics_and_protection({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
