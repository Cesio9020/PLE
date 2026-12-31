"""Tests for ASME B31.3 pipe thermal expansion loops/anchor thrust and ASHRAE spring vibration isolation."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.pipe_stress_vibration import check_pipe_expansion_and_vibration


class PipeExpansionAndVibrationTests(unittest.TestCase):
    def test_120m_dn250_chw_expansion_loop_and_pump_vibration_isolation(self):
        report = check_pipe_expansion_and_vibration({
            "system_id": "CHW-MAIN-DN250",
            "evidence": "ASME B31.3 & ASHRAE Ch. 49 test",
            "pipe_thermal_expansion": {
                "pipe_length_m": 120.0, "outer_diameter_mm": 273.0, "wall_thickness_mm": 9.27,
                "material": "carbon_steel", "t_min_C": 6.0, "t_max_C": 45.0,
                "loop_type": "u_loop", "provided_leg_length_m": 4.5,
                "pipe_plus_fluid_kg_per_m": 115.0, "shoe_friction_mu": 0.30,
            },
            "vibration_isolation": {
                "operating_rpm": 1780.0, "static_deflection_in": 1.5, "damping_ratio": 0.02,
                "target_isolation_pct": 95.0, "floor_static_deflection_in": 0.20,
                "equipment_weight_lb": 2400.0, "inertia_base_weight_lb": 4800.0, "min_mass_ratio": 1.5,
            },
        })
        pe = report["pipe_thermal_expansion"]
        # 11.7e-6 * 120000 * 39 = 54.76 mm thermal growth
        self.assertAlmostEqual(pe["total_thermal_growth_mm"], 54.76, delta=0.5)
        self.assertEqual(pe["loop_status"], "pass")
        self.assertGreater(pe["anchor_thrust"]["total_anchor_thrust_kN"], 15.0)

        vi = report["vibration_isolation"]
        self.assertEqual(vi["isolation_status"], "pass")
        self.assertGreater(vi["isolation_efficiency_pct"], 98.0)
        self.assertEqual(vi["floor_stiffness_status"], "pass")
        self.assertEqual(vi["inertia_base_status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_pipe_expansion_and_vibration({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
