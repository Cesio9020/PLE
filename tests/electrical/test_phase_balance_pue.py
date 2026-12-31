"""Tests for 3-phase busway/RPP load balancing, ISO/IEC 30134-2 PUE meter audit & feeder loss NPV."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.phase_balance_pue import check_phase_balance_and_pue


class PhaseBalanceAndPUETests(unittest.TestCase):
    def test_dual_corded_busway_rebalance_and_pue_closure_and_al_vs_cu(self):
        report = check_phase_balance_and_pue({
            "facility_id": "HALL-A-415V",
            "evidence": "415V busway balance, PUE & Al-vs-Cu test",
            "phase_balancing": {
                "voltage_ll_v": 415.0, "power_factor": 0.99, "max_unbalance_pct": 5.0,
                "optimize_rebalance": True,
                "loads": [
                    {"id": "R1", "kw": 20.0, "bus_a_phase": "A", "bus_b_phase": "A"},
                    {"id": "R2", "kw": 20.0, "bus_a_phase": "A", "bus_b_phase": "A"},
                    {"id": "R3", "kw": 20.0, "bus_a_phase": "A", "bus_b_phase": "B"},
                    {"id": "R4", "kw": 20.0, "bus_a_phase": "B", "bus_b_phase": "B"},
                    {"id": "R5", "kw": 20.0, "bus_a_phase": "C", "bus_b_phase": "C"},
                    {"id": "R6", "kw": 20.0, "bus_a_phase": "C", "bus_b_phase": "C"},
                ],
            },
            "pue_energy_audit": {
                "pue_meters": {
                    "total_facility_energy_kwh": 13_500_000.0,
                    "it_equipment_energy_kwh": 10_000_000.0,
                    "cooling_energy_kwh": 2_400_000.0,
                    "power_loss_energy_kwh": 850_000.0,
                    "misc_energy_kwh": 200_000.0,
                    "target_pue": 1.40, "max_closure_error_pct": 2.0,
                },
                "loss_comparison": {
                    "study_years": 10, "discount_rate": 0.06, "electricity_usd_per_kwh": 0.10, "load_factor": 0.80,
                    "alternatives": [
                        {"id": "Cu_500kcmil", "initial_cost_usd": 180_000, "current_amps": 1200, "resistance_ohm_per_kft": 0.029, "length_ft": 300, "parallel_sets": 4},
                        {"id": "Al_750kcmil", "initial_cost_usd": 125_000, "current_amps": 1200, "resistance_ohm_per_kft": 0.032, "length_ft": 300, "parallel_sets": 4},
                    ],
                },
            },
        })
        pb = report["phase_balancing"]
        self.assertEqual(pb["normal_bus_A"]["status"], "fail")  # A has 3 racks vs B has 1 rack -> 50% unbalance
        self.assertEqual(pb["rebalanced_plan"]["normal_bus_A"]["status"], "pass")
        self.assertEqual(pb["rebalanced_plan"]["failover_all_on_bus_A"]["unbalance_pct"], 0.0)
        self.assertEqual(pb["rebalanced_plan"]["failover_all_on_bus_B"]["unbalance_pct"], 0.0)

        pue = report["pue_energy_audit"]["pue_audit"]
        self.assertAlmostEqual(pue["PUE"], 1.35, places=3)
        self.assertEqual(pue["pue_status"], "pass")
        self.assertEqual(pue["closure_status"], "pass")

        lc = report["pue_energy_audit"]["loss_comparison"]
        self.assertEqual(lc["lowest_npv_alternative"], "Al_750kcmil")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_phase_balance_and_pue({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
