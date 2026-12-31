"""Tests for seismic liquefaction/lateral spread, expansive heave/curling/frost, and karst spatial anomaly zoning."""

from __future__ import annotations

import unittest

from engineering.civil.geotechnical.geohazards import check_geohazards_and_ground_movement
from engineering.common.validation import InputError


class GeohazardsAndGroundMovementTests(unittest.TestCase):
    def test_cpt_liquefaction_settlement_and_lateral_spread(self):
        # Riverfront loose sand (qc1ncs=70) at 15 ft & medium sand (qc1ncs=140) at 25 ft under PGA=0.35g, Mw=7.5
        report = check_geohazards_and_ground_movement({
            "site_id": "RIVERFRONT-CPT1",
            "evidence": "Boulanger-Idriss 2014 CPT test",
            "liquefaction": {
                "method": "cpt", "pga_g": 0.35, "Mw": 7.5, "groundwater_depth_ft": 8.0,
                "ground_slope_pct": 1.5, "free_face_height_ft": 12.0, "free_face_distance_ft": 120.0,
                "layers": [
                    {"id": "FILL", "depth_ft": 4.0, "thickness_ft": 8.0, "qc1ncs": 80.0},
                    {"id": "LOOSE_SAND", "depth_ft": 14.0, "thickness_ft": 8.0, "qc1ncs": 70.0, "Ic": 1.9},
                    {"id": "CLAY", "depth_ft": 22.0, "thickness_ft": 6.0, "qc1ncs": 50.0, "Ic": 2.8},
                    {"id": "DENSE_SAND", "depth_ft": 30.0, "thickness_ft": 8.0, "qc1ncs": 185.0, "Ic": 1.6},
                ],
            },
        })
        liq = report["liquefaction"]
        self.assertAlmostEqual(liq["MSF"], 1.0, delta=0.01)
        self.assertEqual(liq["status"], "liquefaction_triggered")
        self.assertEqual(liq["liquefying_layer_count"], 1)  # only LOOSE_SAND liquefies
        self.assertFalse(liq["layers"][0]["susceptible"])  # above GWT
        self.assertFalse(liq["layers"][2]["susceptible"])  # clay Ic >= 2.6
        self.assertEqual(liq["layers"][3]["status"], "pass")  # dense sand
        self.assertGreater(liq["total_settlement_in"], 1.5)
        self.assertGreater(liq["lateral_spreading"]["gentle_slope_LD_in"], 20.0)

    def test_expansive_heave_slab_curling_frost_and_karst_zoning(self):
        report = check_geohazards_and_ground_movement({
            "site_id": "CAMPUS-GEO",
            "evidence": "heave, curling, frost & karst test",
            "ground_movement": {
                "swell_layers": [
                    {"id": "CH1", "thickness_ft": 4.0, "free_swell_pct": 3.0, "swell_pressure_ksf": 4.0, "overburden_ksf": 0.8},
                ],
                "max_heave_in": 1.5,
                "slab_curling": {
                    "joint_spacing_ft": 15.0, "slab_thickness_in": 8.0,
                    "differential_shrinkage_strain": 0.0002, "max_curl_in": 0.125,
                },
                "frost_depth": {
                    "freezing_index_F_days": 1000.0, "k_frozen_btu_hr_ft_F": 1.2,
                    "dry_unit_weight_pcf": 110.0, "moisture_fraction": 0.15,
                    "n_surface_factor": 1.0, "insulation_R_value": 2.0, "embedment_depth_ft": 3.0,
                },
            },
            "spatial_anomaly_zoning": {
                "no_build_threshold": 500.0, "pin_grout_threshold": 250.0, "threshold_direction": "above",
                "default_buffer_ft": 20.0,
                "anomalies": [
                    {"id": "A1", "x": 50.0, "y": 50.0, "value": 600.0},
                    {"id": "A2", "x": 200.0, "y": 50.0, "value": 300.0},
                ],
                "pads": [
                    {"id": "PAD-1", "polygon": [[0, 0], [100, 0], [100, 100], [0, 100]]},
                    {"id": "PAD-2", "polygon": [[160, 0], [260, 0], [260, 100], [160, 100]]},
                    {"id": "PAD-3", "polygon": [[400, 0], [500, 0], [500, 100], [400, 100]]},
                ],
            },
        })
        gm = report["ground_movement"]
        self.assertEqual(gm["expansive_heave"]["status"], "pass")
        self.assertEqual(gm["slab_curling"]["status"], "pass")
        self.assertAlmostEqual(gm["frost_depth"]["uninsulated_frost_depth_ft"], 4.93, delta=0.1)
        self.assertEqual(gm["frost_depth"]["status"], "pass")  # 4.93 - 2.4 = 2.53 <= 3.0 ft

        kz = report["spatial_anomaly_zoning"]
        classes = {p["id"]: p["classification"] for p in kz["pads"]}
        self.assertEqual(classes, {"PAD-1": "no_build", "PAD-2": "pin_grout", "PAD-3": "clear"})
        self.assertEqual(kz["geojson"]["type"], "FeatureCollection")
        self.assertEqual(len(kz["geojson"]["features"]), 2)

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_geohazards_and_ground_movement({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
