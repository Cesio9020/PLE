"""Tests for looped pipe-network hydraulic solver and N-1 break sweep."""

from __future__ import annotations

import unittest

from engineering.civil.hydraulics.pipe_network import solve_pipe_network_hydraulics
from engineering.common.validation import InputError


class PipeNetworkHydraulicsTests(unittest.TestCase):
    def test_looped_fire_water_main_and_n_minus_1_break_sweep(self):
        # 4-node campus loop fed by 80 psi pump at N0, 1500 gpm fire demand at N2
        report = solve_pipe_network_hydraulics({
            "network_id": "FIRE-LOOP-1",
            "evidence": "NFPA 24 looped main test",
            "method": "hazen_williams",
            "default_C_hw": 120.0,
            "min_residual_pressure_psi": 20.0,
            "max_velocity_fps": 15.0,
            "run_n_minus_1_breaks": True,
            "nodes": [
                {"id": "SRC", "elevation_ft": 100.0, "fixed_pressure_psi": 80.0},
                {"id": "N1", "elevation_ft": 102.0, "demand_gpm": 0.0},
                {"id": "N2", "elevation_ft": 105.0, "demand_gpm": 1500.0},
                {"id": "N3", "elevation_ft": 101.0, "demand_gpm": 0.0},
            ],
            "pipes": [
                {"id": "P1", "from_node": "SRC", "to_node": "N1", "length_ft": 600.0, "diameter_in": 10.0},
                {"id": "P2", "from_node": "N1", "to_node": "N2", "length_ft": 500.0, "diameter_in": 10.0},
                {"id": "P3", "from_node": "SRC", "to_node": "N3", "length_ft": 650.0, "diameter_in": 10.0},
                {"id": "P4", "from_node": "N3", "to_node": "N2", "length_ft": 550.0, "diameter_in": 10.0},
            ],
        })
        base = report["baseline"]
        self.assertTrue(base["converged"])
        self.assertEqual(base["status"], "pass")
        self.assertAlmostEqual(base["source_supply_gpm"]["SRC"], 1500.0, delta=0.5)
        # Looped flow splits roughly equally -> ~750 gpm per leg -> velocity ~3.1 fps
        self.assertLess(base["max_velocity_fps"], 4.0)

        n1 = report["n_minus_1_contingency"]
        self.assertEqual(n1["cases_evaluated"], 4)
        self.assertTrue(n1["all_pass"])
        # Single-break residual pressure must be lower than looped baseline
        self.assertLess(n1["worst_residual_pressure_psi"], base["min_residual_pressure_psi"])

    def test_darcy_weisbach_and_invalid_inputs(self):
        res = solve_pipe_network_hydraulics({
            "evidence": "DW single pipe check",
            "method": "darcy_weisbach",
            "nodes": [
                {"id": "A", "elevation_ft": 0.0, "fixed_head_ft": 150.0},
                {"id": "B", "elevation_ft": 0.0, "demand_gpm": 500.0},
            ],
            "pipes": [{"id": "P1", "from_node": "A", "to_node": "B", "length_ft": 1000.0, "diameter_in": 8.0}],
        })
        self.assertTrue(res["baseline"]["converged"])
        self.assertGreater(res["baseline"]["pipes"][0]["headloss_ft"], 1.0)
        with self.assertRaises(InputError):
            solve_pipe_network_hydraulics({
                "evidence": "no fixed source",
                "nodes": [{"id": "A", "demand_gpm": 100}],
                "pipes": [],
            })


if __name__ == "__main__":
    unittest.main()
