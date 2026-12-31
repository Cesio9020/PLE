"""Tests for SPCC secondary oil containment, OWS, dewatering drawdown & sedimentation tank checker."""

from __future__ import annotations

import unittest

from engineering.civil.hydraulics.containment_dewatering import check_containment_and_dewatering
from engineering.common.validation import InputError


class ContainmentAndDewateringTests(unittest.TestCase):
    def test_spcc_transformer_containment_and_ows(self):
        # 25 ft x 20 ft x 2.5 ft curb around 12x10 pad, 4500 gal transformer oil, 6 in 25-yr storm, 250 gpm x 20 min deluge
        report = check_containment_and_dewatering({
            "facility_id": "SUB-TX1",
            "evidence": "SPCC 40 CFR 112 test",
            "secondary_containment": {
                "basin_area_ft2": 500.0, "wall_height_ft": 3.5, "sump_volume_ft3": 250.0,
                "pad_area_ft2": 120.0, "pad_height_ft": 3.5,
                "gravel_depth_ft": 0.5, "gravel_void_ratio": 0.35,
                "largest_unit_oil_gal": 4500.0, "rainfall_in": 6.0,
                "deluge_gpm": 250.0, "deluge_duration_min": 20.0,
                "min_freeboard_in": 6.0,
                "ows": {
                    "design_flow_gpm": 50.0, "surface_area_ft2": 120.0,
                    "volume_gal": 1500.0, "oil_sg": 0.88, "droplet_diameter_um": 150.0,
                    "min_detention_min": 20.0,
                },
            },
        })
        sc = report["secondary_containment"]
        self.assertGreater(sc["total_required_ft3"], 1500.0)
        self.assertEqual(sc["status"], "fail")  # 3.5 ft curb with 120 sf pad + 6" freeboard is short of 1520 ft3
        self.assertEqual(sc["ows"]["separation_status"], "pass")
        self.assertEqual(sc["ows"]["detention_status"], "pass")

    def test_trench_dewatering_drawdown_and_sedimentation_tank(self):
        report = check_containment_and_dewatering({
            "facility_id": "DEW-SEWER",
            "evidence": "dewatering permit audit",
            "dewatering": {
                "aquifer_type": "unconfined",
                "hydraulic_conductivity_ft_per_day": 25.0,
                "aquifer_thickness_ft": 30.0,
                "required_drawdown_ft": 10.0,
                "excavation_length_ft": 80.0, "excavation_width_ft": 20.0,
                "observation_points": [
                    {
                        "id": "FIBER-DUCT-1", "distance_from_edge_ft": 25.0,
                        "max_drawdown_ft": 8.0, "compressible_thickness_ft": 12.0,
                        "modulus_Es_ksf": 180.0, "max_settlement_in": 0.5,
                    },
                ],
                "sedimentation_tank": {
                    "surface_area_ft2": 220.0, "volume_gal": 18000.0,
                    "min_detention_min": 30.0, "target_particle_um": 50.0,
                },
            },
        })
        gw = report["dewatering"]["groundwater"]
        self.assertGreater(gw["inflow_gpm"], 50.0)
        self.assertGreater(gw["radius_of_influence_ft"], 50.0)
        obs = gw["observation_points"][0]
        self.assertGreater(obs["drawdown_ft"], 0.0)
        self.assertLess(obs["drawdown_ft"], 10.0)
        self.assertEqual(obs["settlement_status"], "pass")

        st = report["dewatering"]["sedimentation_tank"]
        self.assertGreater(st["detention_time_min"], 30.0)
        self.assertEqual(st["status"], "pass")

    def test_underground_detention_vault_buoyancy(self):
        report = check_containment_and_dewatering({
            "facility_id": "UG-VAULT-1",
            "evidence": "county vault plan-check",
            "buoyancy_flotation": {
                "plan_area_ft2": 1200.0, "submerged_height_ft": 8.0,
                "structure_dead_weight_kip": 420.0,
                "soil_overburden_depth_ft": 3.0, "soil_submerged_depth_ft": 1.0,
                "soil_unit_weight_pcf": 120.0, "min_buoyancy_fs": 1.25,
            },
        })
        bf = report["buoyancy_flotation"]
        # Displaced = 9600 ft3 * 62.4 = 599.04 kip; W_soil = 1200*(2*120 + 1*57.6)/1000 = 357.12 kip; W_res = 777.12 kip -> FS = 1.297 >= 1.25
        self.assertAlmostEqual(bf["buoyant_uplift_force_kip"], 599.04, delta=0.5)
        self.assertAlmostEqual(bf["buoyancy_fs_total"], 1.297, delta=0.01)
        self.assertEqual(bf["status"], "pass")

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_containment_and_dewatering({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
