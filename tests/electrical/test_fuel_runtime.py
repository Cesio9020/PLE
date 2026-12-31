"""Tests for backup diesel fuel-tank geometry (heel/ullage) & generator autonomous runtime checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.fuel_runtime import check_backup_fuel_runtime


class BackupFuelRuntimeTests(unittest.TestCase):
    def test_horizontal_cylindrical_bulk_tanks_and_48hr_runtime(self):
        # 3 horizontal cylindrical tanks 10 ft dia x 35 ft long (flat heads) -> ~20,564 gal gross each
        # 90% max fill, 10 in pump cutout heel; 4 running 2.5 MW gens @ 180 gph each = 720 gph -> 48 hr requires 34,560 gal
        report = check_backup_fuel_runtime({
            "plant_id": "GEN-FUEL-YARD",
            "evidence": "48-hr autonomous runtime check",
            "required_runtime_hr": 48.0,
            "fuel_margin_factor": 1.05,
            "tanks": [
                {
                    "id": "BULK-T1", "shape": "horizontal_cylinder", "count": 3,
                    "diameter_ft": 10.0, "length_ft": 35.0, "head_type": "flat",
                    "max_fill_pct": 90.0, "pump_cutout_height_in": 10.0,
                },
                {
                    "id": "DAY-TANKS", "shape": "rectangular", "count": 4,
                    "length_ft": 8.0, "width_ft": 4.0, "height_ft": 4.0,
                    "max_fill_pct": 90.0, "heel_height_in": 4.0,
                },
            ],
            "generators": {
                "running_count": 4, "load_pct": 90.0,
                "consumption_curve": [
                    {"load_pct": 50.0, "gph": 105.0},
                    {"load_pct": 75.0, "gph": 145.0},
                    {"load_pct": 100.0, "gph": 195.0},
                ],
            },
        })
        self.assertGreater(report["total_usable_gal"], 50000.0)
        self.assertAlmostEqual(report["nominal_burn_gph"], 4.0 * 175.0, places=1)
        self.assertGreater(report["effective_runtime_hr"], 65.0)
        self.assertEqual(report["status_check"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_backup_fuel_runtime({"evidence": "empty", "tanks": [], "generators": {"total_burn_gph": 100}})


if __name__ == "__main__":
    unittest.main()
