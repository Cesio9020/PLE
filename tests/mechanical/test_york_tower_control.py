"""Verify the variable-speed tower control regimes with a synthetic curve."""

import unittest

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.york_tower import _object_from_idf
from engineering.mechanical.cooling_towers.york_tower_control import control_york_tower
from tests.mechanical.test_york_tower import idf


def model():
    coefficients = [0.0] * 27
    coefficients[0] = 4
    coefficients[9] = 2
    return _object_from_idf(idf(coefficients), "test tower")


def point(setpoint, wet_bulb=68, free_fraction=0.2):
    return control_york_tower(
        model(), wet_bulb_f=wet_bulb, heat_rejection_btuh=450000,
        water_flow_gpm=100, nominal_cell_flow_gpm=100, cells_in_service=1,
        setpoint_f=setpoint, minimum_air_ratio=0.5, free_convection_fraction=free_fraction,
    )


class YorkTowerControlTests(unittest.TestCase):
    def test_full_speed_when_setpoint_cannot_be_met(self):
        result = point(77)
        self.assertEqual(result["regime"], "full")
        self.assertFalse(result["setpoint_met"])
        self.assertAlmostEqual(result["supply_f"], 78.8)
        self.assertEqual(result["fan_power_ratio"], 1)

    def test_modulating_speed_meets_setpoint(self):
        result = point(80.6)
        self.assertEqual(result["regime"], "modulating")
        self.assertTrue(result["setpoint_met"])
        self.assertAlmostEqual(result["air_flow_ratio"], 2 / 3, places=8)
        self.assertAlmostEqual(result["fan_power_ratio"], (2 / 3)**3, places=8)
        self.assertAlmostEqual(result["return_f"] - result["supply_f"], 9)

    def test_cycling_uses_runtime_not_blended_airflow_for_power(self):
        result = point(84.2)
        fraction = 3.4 / 4.4
        self.assertEqual(result["regime"], "cycling")
        self.assertAlmostEqual(result["fan_plr"], fraction, places=8)
        self.assertAlmostEqual(result["air_flow_ratio"], fraction * 0.5 + (1 - fraction) * 0.2, places=8)
        self.assertAlmostEqual(result["fan_power_ratio"], fraction * 0.5**3, places=8)

    def test_free_convection_uses_bypass_and_no_fan_power(self):
        result = point(93.2, free_fraction=0.4)
        self.assertEqual(result["regime"], "free_convection")
        self.assertEqual(result["fan_plr"], 0)
        self.assertEqual(result["fan_power_ratio"], 0)
        self.assertAlmostEqual(result["supply_f"], 93.2)
        self.assertAlmostEqual(result["air_flow_ratio"], 0.4)

    def test_unbracketed_airflow_is_an_error_not_an_estimate(self):
        with self.assertRaisesRegex(InputError, "fan airflow solution is not bracketed"):
            point(80.6, wet_bulb=71.6)


if __name__ == "__main__":
    unittest.main()
