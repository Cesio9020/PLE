"""Tests for IEC 62305-3 External Lightning Protection System checker."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.electrical.power_systems.lightning_iec62305 import check_lightning_protection_iec62305


class LightningProtectionIEC62305Tests(unittest.TestCase):
    def test_lpl_ii_rolling_sphere_separation_and_down_conductors(self):
        report = check_lightning_protection_iec62305({
            "structure_id": "DATA-HALL-ROOF",
            "evidence": "IEC 62305-3:2024 LPL II test",
            "lpl_class": "II",
            "perimeter_m": 240.0, "down_conductor_count": 24, "mesh_size_m": 10.0,
            "rolling_sphere_checks": [
                {"id": "CT-BAY", "mode": "between_terminals", "terminal_height_m": 4.0, "terminal_spacing_m": 16.0, "object_height_m": 2.5},
                {"id": "MAST-1", "mode": "single_mast", "terminal_height_m": 6.0, "object_height_m": 2.0, "object_distance_m": 6.0},
            ],
            "separation_checks": [
                {"id": "CHILLER-PIPE", "length_l_m": 18.0, "kc": 0.44, "material": "air", "provided_separation_m": 0.60},
                {"id": "ROOF-CURB", "length_l_m": 18.0, "kc": 0.66, "material": "concrete", "provided_separation_m": 0.50},
            ],
        })
        self.assertEqual(report["rolling_sphere_radius_m"], 30.0)
        self.assertEqual(report["down_conductors"]["status"], "pass")
        self.assertEqual(report["mesh_check"]["status"], "pass")
        # Between terminals: R=30, d=16 -> sag = 30 - sqrt(900 - 64) = 1.086 m -> h_prot = 2.914 >= 2.5 -> pass
        self.assertEqual(report["rolling_sphere_checks"][0]["status"], "pass")
        self.assertEqual(report["rolling_sphere_checks"][1]["status"], "pass")
        # Separation: ki=0.06, kc=0.44, km=1.0, l=18 -> s=0.4752 <= 0.60 pass; concrete km=0.5, kc=0.66 -> s=1.4256 > 0.50 fail
        self.assertEqual(report["separation_checks"][0]["status"], "pass")
        self.assertEqual(report["separation_checks"][1]["status"], "fail")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_lightning_protection_iec62305({"evidence": "bad lpl", "lpl_class": "V"})


if __name__ == "__main__":
    unittest.main()
