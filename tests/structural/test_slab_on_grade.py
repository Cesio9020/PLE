"""Tests for Westergaard / PCA / ACI 360 concrete slab-on-grade verification."""

from __future__ import annotations

import unittest

from engineering.common.validation import InputError
from engineering.structural.concrete.slab_on_grade import check_slab_on_grade


class SlabOnGradeTests(unittest.TestCase):
    def test_rack_post_and_forklift_interior_edge_and_fiber_effect(self):
        base = {
            "slab_id": "HALL-A-SOG",
            "evidence": "Westergaard test",
            "thickness_in": 8.0,
            "fc_psi": 4000.0,
            "subgrade_k_pci": 150.0,
            "safety_factor": 1.7,
            "joint_load_transfer_fraction": 0.25,
            "load_cases": [
                {"id": "rack_interior", "load_lb": 4000.0, "location": "interior", "contact_width_in": 6.0, "contact_length_in": 6.0},
                {"id": "forklift_edge", "load_lb": 12000.0, "location": "edge", "tire_pressure_psi": 100.0},
                {"id": "corner_load", "load_lb": 6000.0, "location": "corner", "contact_area_in2": 36.0},
            ],
        }
        plain = check_slab_on_grade(base)
        self.assertAlmostEqual(plain["radius_of_relative_stiffness_ell_in"], 31.8, delta=0.5)
        self.assertAlmostEqual(plain["fr_plain_psi"], 474.34, places=1)
        by_id = {c["id"]: c for c in plain["cases"]}
        self.assertEqual(by_id["rack_interior"]["flexural_status"], "pass")
        self.assertEqual(by_id["rack_interior"]["punching"]["status"], "pass")
        self.assertLess(by_id["forklift_edge"]["stress_edge_with_lte_psi"], by_id["forklift_edge"]["stress_edge_free_psi"])

        fiber = check_slab_on_grade({**base, "fiber_Re3_pct": 30.0})
        self.assertAlmostEqual(fiber["fr_effective_psi"], plain["fr_plain_psi"] * 1.3, places=1)
        self.assertLess(fiber["cases"][1]["flexural_dcr"], plain["cases"][1]["flexural_dcr"])

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_slab_on_grade({
                "evidence": "bad", "thickness_in": 6, "fc_psi": 4000, "subgrade_k_pci": 100,
                "joint_load_transfer_fraction": 0.8,
                "load_cases": [{"id": "c1", "load_lb": 1000, "contact_area_in2": 10}],
            })


if __name__ == "__main__":
    unittest.main()
