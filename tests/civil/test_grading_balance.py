"""Tests for mass-grading earthwork cut/fill balance, FFE solver, ramp slopes & berm stability."""

from __future__ import annotations

import unittest

from engineering.civil.earthworks.grading_balance import calculate_earthwork_grading
from engineering.common.validation import InputError


class EarthworkGradingTests(unittest.TestCase):
    def test_zone_balance_ffe_shift_slopes_and_berm(self):
        report = calculate_earthwork_grading({
            "project_id": "PHASE-2-GRADING",
            "evidence": "mass grading test",
            "shrinkage_factor": 0.85,
            "swell_factor": 1.25,
            "max_haul_off_bcy": 5000.0,
            "solve_balanced_ffe_shift": True,
            "zones": [
                {"id": "HALL-A", "area_ft2": 100000.0, "existing_elev_ft": 104.0, "proposed_elev_ft": 102.0, "subgrade_offset_ft": 1.0},
                {"id": "YARD", "area_ft2": 80000.0, "existing_elev_ft": 100.0, "proposed_elev_ft": 101.0, "subgrade_offset_ft": 0.5},
            ],
            "slope_checks": [
                {"id": "DOCK-RAMP", "start_elev_ft": 102.0, "end_elev_ft": 98.0, "horizontal_length_ft": 60.0, "max_slope_pct": 8.0},
                {"id": "SWALE", "start_elev_ft": 100.0, "end_elev_ft": 99.0, "horizontal_length_ft": 100.0, "min_slope_pct": 0.5, "max_slope_pct": 5.0},
            ],
            "berm_slope_stability": {
                "slope_ratio_h_to_v": 2.5, "phi_deg": 32.0, "cohesion_psf": 100.0, "min_fs": 1.5,
            },
        })
        zb = report["zone_balance"]
        # HALL-A: cut 3 ft over 100k sf = 11,111.1 BCY; YARD: fill 0.5 ft over 80k sf = 1,481.5 CCY (1,742.9 BCY)
        self.assertAlmostEqual(zb["total_cut_bcy"], 11111.1, places=0)
        self.assertAlmostEqual(zb["total_fill_ccy"], 1481.5, places=0)
        self.assertEqual(zb["haul_cap_status"], "fail")  # > 5,000 BCY export
        bal = zb["balanced_ffe_solution"]
        self.assertGreater(bal["recommended_ffe_shift_ft"], 1.0)
        self.assertAlmostEqual(bal["residual_net_export_bcy"], 0.0, delta=1.0)

        self.assertEqual(report["slope_checks"][0]["status"], "pass")
        self.assertEqual(report["slope_checks"][1]["status"], "pass")
        self.assertEqual(report["berm_slope_stability"]["status"], "pass")

    def test_grid_and_cross_sections(self):
        report = calculate_earthwork_grading({
            "evidence": "grid & cross-sections",
            "grid": {
                "cell_dx_ft": 30.0, "cell_dy_ft": 30.0,
                "existing_elev_ft": [[102, 102], [99, 99]],
                "proposed_elev_ft": [[100, 100], [100, 100]],
            },
            "cross_sections": [
                {"station_ft": 0.0, "cut_area_ft2": 100.0, "fill_area_ft2": 40.0},
                {"station_ft": 100.0, "cut_area_ft2": 140.0, "fill_area_ft2": 60.0},
            ],
        })
        self.assertGreater(report["grid_balance"]["cut_bcy"], 0.0)
        self.assertAlmostEqual(report["cross_section_balance"]["cut_bcy"], 120.0 * 100.0 / 27.0, places=0)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            calculate_earthwork_grading({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
