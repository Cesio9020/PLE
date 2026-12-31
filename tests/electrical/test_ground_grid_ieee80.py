"""Tests for IEEE 80-2013 AC substation grounding-grid checker (including Annex B.1 benchmark)."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.ground_grid_ieee80 import calculate_substation_ground_grid_ieee80


class SubstationGroundGridIEEE80Tests(unittest.TestCase):
    def test_ieee80_annex_b1_square_grid_benchmark(self):
        # IEEE 80-2013 Annex B.1 exact worked example: 70x70m, D=7m, h=0.5m, d=0.01m, rho=400, rhos=2500, hs=0.102m, IG=1908A, ts=0.5s
        report = calculate_substation_ground_grid_ieee80({
            "substation_id": "IEEE80-ANNEX-B1",
            "evidence": "IEEE 80-2013 Annex B.1",
            "soil_resistivity_ohm_m": 400.0, "surface_resistivity_ohm_m": 2500.0, "surface_thickness_m": 0.102,
            "grid_Lx_m": 70.0, "grid_Ly_m": 70.0, "conductor_spacing_D_m": 7.0,
            "burial_depth_h_m": 0.5, "conductor_diameter_m": 0.010,
            "fault_current_amps": 1908.0, "fault_duration_s": 0.5, "body_weight_kg": 70.0,
            "conductor_area_mm2": 53.5,
        })
        self.assertAlmostEqual(report["grid_resistance_Rg_ohm"], 2.78, delta=0.02)
        self.assertAlmostEqual(report["mesh_voltage_Em_volts"], 1002.0, delta=5.0)
        self.assertAlmostEqual(report["step_voltage_Es_volts"], 610.0, delta=5.0)
        self.assertAlmostEqual(report["tolerable_touch_volts"], 840.0, delta=5.0)
        # Without ground rods, Annex B.1 fails touch voltage (1002 > 840) and passes step voltage (610 < 2697)
        self.assertEqual(report["touch_status"], "fail")
        self.assertEqual(report["step_status"], "pass")

        # Adding perimeter ground rods brings mesh voltage down below touch limit!
        with_rods = calculate_substation_ground_grid_ieee80({
            "substation_id": "IEEE80-ANNEX-B2",
            "evidence": "IEEE 80 with perimeter rods",
            "soil_resistivity_ohm_m": 400.0, "surface_resistivity_ohm_m": 2500.0, "surface_thickness_m": 0.102,
            "grid_Lx_m": 70.0, "grid_Ly_m": 70.0, "conductor_spacing_D_m": 7.0,
            "burial_depth_h_m": 0.5, "conductor_diameter_m": 0.010,
            "fault_current_amps": 1908.0, "fault_duration_s": 0.5, "body_weight_kg": 70.0,
            "rod_count": 20, "rod_length_Lr_m": 7.5, "rods_on_perimeter": True,
            "conductor_area_mm2": 53.5,
        })
        self.assertEqual(with_rods["touch_status"], "pass")
        self.assertEqual(with_rods["overall_status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            calculate_substation_ground_grid_ieee80({"evidence": "missing required"})


if __name__ == "__main__":
    unittest.main()
