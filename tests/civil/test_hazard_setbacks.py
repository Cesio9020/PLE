"""Tests for API 521 / SFPE thermal radiation and UFC 3-340-02 blast overpressure setback checker."""

from __future__ import annotations

import unittest

from engineering.civil.hydraulics.hazard_setbacks import check_process_hazard_setbacks
from engineering.common.validation import InputError


class ProcessHazardSetbacksTests(unittest.TestCase):
    def test_gas_turbine_thermal_radiation_and_blast_setbacks(self):
        report = check_process_hazard_setbacks({
            "facility_id": "MICROGRID-GT1",
            "evidence": "API 521 & UFC 3-340-02 setback test",
            "thermal_radiation": {
                "heat_release_MW": 50.0, "radiative_fraction": 0.30, "transmissivity": 0.85,
                "thresholds_kw_m2": [
                    {"label": "personnel_1p6", "flux_kw_m2": 1.6},
                    {"label": "building_4p7", "flux_kw_m2": 4.7},
                ],
                "targets": [
                    {"id": "DATA-HALL-A", "distance_ft": 180.0, "max_flux_kw_m2": 4.7},
                    {"id": "METERING-FENCE", "distance_ft": 40.0, "max_flux_kw_m2": 4.7},
                ],
            },
            "blast_overpressure": {
                "fuel_mass_kg": 400.0, "heat_of_combustion_MJ_per_kg": 50.0, "yield_efficiency": 0.10,
                "thresholds_psi": [
                    {"label": "glazing_1psi", "overpressure_psi": 1.0},
                    {"label": "structural_3psi", "overpressure_psi": 3.0},
                ],
                "targets": [
                    {"id": "DATA-HALL-A", "distance_ft": 350.0, "max_overpressure_psi": 1.0},
                ],
            },
        })
        tr = report["thermal_radiation"]
        self.assertEqual(tr["targets"][0]["status"], "pass")
        self.assertEqual(tr["targets"][1]["status"], "fail")
        self.assertGreater(tr["threshold_standoffs"][0]["min_standoff_ft"], tr["threshold_standoffs"][1]["min_standoff_ft"])

        bl = report["blast_overpressure"]
        # 400 kg * 50 MJ/kg * 0.10 / 4.68 = 427.35 kg TNT -> W^(1/3) = 7.53 -> 1 psi Z~14.4 -> R~108 m ~ 355 ft
        self.assertAlmostEqual(bl["tnt_equivalent_kg"], 427.35, delta=1.0)
        self.assertGreater(bl["threshold_standoffs"][0]["min_standoff_ft"], 300.0)
        self.assertLess(bl["threshold_standoffs"][1]["min_standoff_ft"], bl["threshold_standoffs"][0]["min_standoff_ft"])

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            check_process_hazard_setbacks({"evidence": "empty"})


if __name__ == "__main__":
    unittest.main()
