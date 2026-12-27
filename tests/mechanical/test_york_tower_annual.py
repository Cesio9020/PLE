"""Tests for annual scenario-based cooling-tower evaluation."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.tower_water import saturated_exit_evaporation
from engineering.mechanical.cooling_towers.york_tower_annual import calculate_york_tower_annual
from harness import Agent
from tests.mechanical.test_chiller_eir import IDF as CHILLER_IDF
from tests.mechanical.test_york_tower import idf


def example():
    return {
        "coefficient_path": "curves.idf",
        "object_name": "Test Tower",
        "evidence": "selected equipment and hourly study",
        "expected_hours": 8760,
        "chillers_installed": 2,
        "cells_installed": 4,
        "design_water_flow_gpm": 400,
        "nominal_cell_flow_gpm": 100,
        "minimum_cell_flow_gpm": 80,
        "maximum_cell_flow_gpm": 200,
        "fan_shaft_hp_per_cell": 10,
        "minimum_fan_air_flow_ratio": 0.3,
        "fan_motor_efficiency": 1,
        "fan_drive_efficiency": 1,
        "pump": {
            "reference_flow_gpm": 200,
            "static_head_ft": 10,
            "pipe_head_ft": 20,
            "condenser_head_ft": 10,
            "pump_efficiency": 0.8,
            "motor_efficiency": 1,
        },
        "scenarios": [
            {
                "id": "part", "evidence": "bin 1", "hours": 4000, "wet_bulb_f": 35.6, "dry_bulb_f": 40,
                "chillers_on": 1, "heat_rejection_btuh": 360000,
                "chiller_kw": 50, "fan_air_flow_ratio": 0.5,
            },
            {
                "id": "full", "evidence": "bin 2", "hours": 4760, "wet_bulb_f": 35.6, "dry_bulb_f": 40,
                "chillers_on": 2, "heat_rejection_btuh": 720000,
                "chiller_kw": 120, "fan_air_flow_ratio": 1,
            },
        ],
    }


def coupled_example():
    data = example()
    data["minimum_fan_air_flow_ratio"] = 0.5
    data["reset_control"] = {
        "floor_f": 48.2, "wet_bulb_offset_f": 12.6,
        "chiller_minimum_f": 40, "free_convection_fraction": 0.1,
    }
    data["chiller_model"] = {
        "idf_path": "chillers.idf", "object_name": "Example",
        "leaving_chilled_water_f": 41, "maximum_entering_f": 90, "small_load_w": 0.001,
    }
    for row, load in zip(data["scenarios"], (100, 400)):
        for key in ("chillers_on", "heat_rejection_btuh", "chiller_kw", "fan_air_flow_ratio"):
            del row[key]
        row["block_load_tons"] = load
    return data


def coupled_files():
    coefficients = [0.0] * 27
    coefficients[0], coefficients[9] = 4, 2
    return idf(coefficients), CHILLER_IDF.replace(b"Example, 1000, 4", b"Example, 1000000, 4")


class YorkTowerAnnualTests(unittest.TestCase):
    def test_optional_heat_balance_review_flags_mismatch_and_missing_scenarios(self):
        data = example()
        baseline = calculate_york_tower_annual(data, idf([10] + [0] * 26))
        loads = [
            {"scenario_id": row["id"],
             "cooling_load_tons": (row["heat_rejection_btuh"] - row["chiller_kw"] * 3412.141633) / 12000,
             "evidence": "synthetic independent cooling load"}
            for row in data["scenarios"]
        ]
        data["heat_balance_review"] = {
            "evidence": "synthetic electric chiller balance without other heat", "tolerance_btuh": 0.001,
            "loads": loads,
        }
        result = calculate_york_tower_annual(data, idf([10] + [0] * 26))
        self.assertEqual(result["heat_balance_review"]["comparison"], "within_supplied_tolerance")
        self.assertEqual(result["scenarios"], baseline["scenarios"])
        self.assertEqual(result["annual_plant_kwh"], baseline["annual_plant_kwh"])
        data["heat_balance_review"]["loads"][0]["cooling_load_tons"] += 1
        review = calculate_york_tower_annual(data, idf([10] + [0] * 26))["heat_balance_review"]
        self.assertEqual(review["comparison"], "outside_supplied_tolerance")
        self.assertAlmostEqual(review["scenarios"][0]["difference_btuh"], -12000)
        data["heat_balance_review"]["loads"] = loads[1:]
        review = calculate_york_tower_annual(data, idf([10] + [0] * 26))["heat_balance_review"]
        self.assertEqual(review["comparison"], "incomplete")
        self.assertEqual(review["scenarios"][0]["comparison"], "unverified_missing_load")
        data["heat_balance_review"]["loads"][0]["scenario_id"] = "unknown"
        with self.assertRaisesRegex(InputError, "unknown scenarios"):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))

    def test_heat_balance_rejects_duplicate_and_invalid_values(self):
        data = example()
        load = {"scenario_id": "part", "cooling_load_tons": 10, "evidence": "synthetic"}
        data["heat_balance_review"] = {"evidence": "synthetic", "tolerance_btuh": 0, "loads": [load, load]}
        with self.assertRaisesRegex(InputError, "duplicate"):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))
        data["heat_balance_review"]["loads"] = [{**load, "cooling_load_tons": -1}]
        with self.assertRaises(InputError):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))

    def test_empty_and_unknown_heat_loads_do_not_block_annual_calculation(self):
        data = example()
        coefficients = idf([10] + [0] * 26)
        baseline = calculate_york_tower_annual(data, coefficients)
        data["heat_balance_review"] = {"evidence": "synthetic balance", "tolerance_btuh": 0}
        report = calculate_york_tower_annual(data, coefficients)
        self.assertEqual(report["annual_plant_kwh"], baseline["annual_plant_kwh"])
        self.assertEqual(report["heat_balance_review"]["comparison"], "incomplete")
        self.assertEqual(report["heat_balance_review"]["missing_inputs"], [
            {"scenario_id": row["id"], "field": "cooling_load_tons"} for row in data["scenarios"]
        ])
        data["heat_balance_review"]["loads"] = [
            {"scenario_id": data["scenarios"][0]["id"], "cooling_load_tons": None,
             "evidence": "load not established"},
        ]
        review = calculate_york_tower_annual(data, coefficients)["heat_balance_review"]
        self.assertEqual(review["scenarios"][0]["evidence"], "load not established")
        self.assertEqual(review["scenarios"][0]["comparison"], "unverified_missing_load")
        data["heat_balance_review"]["loads"] = [
            {"scenario_id": row["id"],
             "cooling_load_tons": (row["heat_rejection_btuh"] - row["chiller_kw"] * 3412.141633) / 12000,
             "evidence": "synthetic independent cooling load"}
            for row in data["scenarios"]
        ]
        data["heat_balance_review"]["tolerance_btuh"] = 0.001
        review = calculate_york_tower_annual(data, coefficients)["heat_balance_review"]
        self.assertEqual(review["missing_inputs"], [])
        self.assertEqual(review["comparison"], "within_supplied_tolerance")

    def test_staging_pump_fan_and_annual_rollup(self):
        result = calculate_york_tower_annual(example(), idf([10] + [0] * 26))
        low, high = result["scenarios"]
        pump = (200 * 40 / (3960 * 0.8)) * 0.7457
        low_fan = 2 * 10 * 0.7457 * 0.5**3
        high_fan = 4 * 10 * 0.7457
        self.assertEqual((low["cells_on"], high["cells_on"]), (2, 4))
        self.assertEqual((low["water_flow_gpm"], high["water_flow_gpm"]), (200, 400))
        self.assertAlmostEqual(low["supply_f"], 53.6)
        self.assertAlmostEqual(high["return_f"], 57.2)
        self.assertAlmostEqual(low["fan_kw"], low_fan)
        self.assertAlmostEqual(high["pump_kw"], 2 * pump)
        chiller_energy = 4000 * 50 + 4760 * 120
        fan_energy = 4000 * low_fan + 4760 * high_fan
        pump_energy = 4000 * pump + 4760 * 2 * pump
        self.assertAlmostEqual(result["annual_chiller_kwh"], chiller_energy)
        self.assertAlmostEqual(result["annual_fan_kwh"], fan_energy)
        self.assertAlmostEqual(result["annual_pump_kwh"], pump_energy)
        self.assertAlmostEqual(result["annual_plant_kwh"], chiller_energy + fan_energy + pump_energy)
        self.assertAlmostEqual(result["peak_coincident_kw"], 120 + high_fan + 2 * pump)

    def test_off_hours_and_uncounted_design_point(self):
        data = example()
        data["scenarios"][1]["hours"] -= 100
        off = copy.deepcopy(data["scenarios"][0])
        off.update(
            id="off", hours=100, chillers_on=0, heat_rejection_btuh=0,
            chiller_kw=0, fan_air_flow_ratio=0,
        )
        data["scenarios"].append(off)
        result = calculate_york_tower_annual(data, idf([10] + [0] * 26))
        self.assertEqual(result["hours"], 8760)
        self.assertIsNone(result["scenarios"][2]["supply_f"])
        self.assertEqual(result["scenarios"][2]["total_kw"], 0)
        self.assertAlmostEqual(result["peak_coincident_kw"], result["scenarios"][1]["total_kw"])

    def test_motor_and_drive_losses_are_included(self):
        data = example()
        data.update(fan_motor_efficiency=0.9, fan_drive_efficiency=0.8)
        data["pump"]["motor_efficiency"] = 0.8
        low = calculate_york_tower_annual(data, idf([10] + [0] * 26))["scenarios"][0]
        self.assertAlmostEqual(low["fan_kw"], 2 * 10 * 0.7457 * 0.5**3 / (0.9 * 0.8))
        self.assertAlmostEqual(low["pump_kw"], 200 * 40 / (3960 * 0.8) * 0.7457 / 0.8)

    def test_loss_factor_water_balance_and_annual_totals(self):
        data = example()
        data["water_balance"] = {
            "method": "LOSS-FACTOR",
            "cycles_of_concentration": 3,
            "drift_percent_of_design_flow": 0.1,
            "evidence": "manual and eliminator selection",
        }
        result = calculate_york_tower_annual(data, idf([10] + [0] * 26))
        low, high = (row["water_balance"] for row in result["scenarios"])
        self.assertAlmostEqual(low["evaporation_gpm"], 0.72)
        self.assertAlmostEqual(low["drift_gpm"], 0.1)
        self.assertAlmostEqual(low["blowdown_gpm"], 0.26)
        self.assertAlmostEqual(low["makeup_gpm"], 1.08)
        self.assertAlmostEqual(low["achieved_cycles"], 3)
        self.assertAlmostEqual(high["evaporation_gpm"], 1.44)
        self.assertAlmostEqual(high["drift_gpm"], 0.4)
        self.assertAlmostEqual(high["blowdown_gpm"], 0.32)
        water = result["water_balance"]
        self.assertAlmostEqual(water["annual_makeup_gal"], 60 * (4000 * 1.08 + 4760 * 2.16))
        self.assertEqual(water["unattainable_target_scenarios"], [])
        self.assertIn("verify its suitability", water["limitations"])
        self.assertNotIn("water_balance", calculate_york_tower_annual(example(), idf([10] + [0] * 26)))

    def test_manual_example_and_unattainable_cycles(self):
        data = example()
        data.update(design_water_flow_gpm=5000, nominal_cell_flow_gpm=1250,
                    minimum_cell_flow_gpm=1, maximum_cell_flow_gpm=5000)
        data["scenarios"][0]["heat_rejection_btuh"] = 17500000
        data["scenarios"][1]["heat_rejection_btuh"] = 35000000
        data["water_balance"] = {
            "method": "LOSS-FACTOR",
            "cycles_of_concentration": 4,
            "drift_percent_of_design_flow": 0,
            "evidence": "manual example",
        }
        result = calculate_york_tower_annual(data, idf([10] + [0] * 26))
        self.assertAlmostEqual(result["scenarios"][1]["water_balance"]["evaporation_gpm"], 70)
        data["water_balance"]["drift_percent_of_design_flow"] = 2
        result = calculate_york_tower_annual(data, idf([10] + [0] * 26))
        high = result["scenarios"][1]["water_balance"]
        self.assertEqual(high["blowdown_gpm"], 0)
        self.assertAlmostEqual(high["achieved_cycles"], 1.7)
        self.assertIn("full", result["water_balance"]["unattainable_target_scenarios"])

    def test_water_balance_off_and_invalid_inputs(self):
        data = example()
        data["water_balance"] = {
            "method": "LOSS-FACTOR",
            "cycles_of_concentration": 3,
            "drift_percent_of_design_flow": 0.1,
            "evidence": "manual and eliminator selection",
        }
        data["scenarios"][0].update(chillers_on=0, heat_rejection_btuh=0, chiller_kw=0, fan_air_flow_ratio=0)
        off = calculate_york_tower_annual(data, idf([10] + [0] * 26))["scenarios"][0]["water_balance"]
        self.assertEqual(off["makeup_gpm"], 0)
        self.assertIsNone(off["achieved_cycles"])
        for field, value in (("cycles_of_concentration", 1), ("drift_percent_of_design_flow", 101)):
            invalid = copy.deepcopy(data)
            invalid["water_balance"][field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                calculate_york_tower_annual(invalid, idf([10] + [0] * 26))

    def test_water_balance_requires_explicit_method(self):
        data = example()
        data["water_balance"] = {
            "cycles_of_concentration": 3,
            "drift_percent_of_design_flow": 0.1,
            "evidence": "synthetic method and equipment criteria",
        }
        with self.assertRaisesRegex(InputError, "method"):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))
        data["water_balance"]["method"] = "unknown"
        with self.assertRaisesRegex(InputError, "LOSS-FACTOR or SATURATED-EXIT"):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))

    def test_saturated_exit_reference_points(self):
        # Independently solved from the supplied EnergyPlus relations and water density.
        cases = (
            (95, 78, 4500000, 117000, 3, 1, 16.161703706360235),
            (60, 50, 1200000, 78000, 2, 0.5, 2.7372723289090324),
            (110, 60, 3000000, 135000, 2, 0.3, 10.508278822544344),
        )
        for dry, wet, heat, airflow, cells, ratio, expected in cases:
            with self.subTest(dry=dry, wet=wet):
                result = saturated_exit_evaporation(
                    dry_bulb_f=dry, wet_bulb_f=wet, pressure_pa=90000,
                    heat_rejection_btuh=heat, design_air_cfm_per_cell=airflow,
                    cells_on=cells, air_flow_ratio=ratio,
                )
                self.assertAlmostEqual(result["evaporation_gpm"], expected, places=8)
                self.assertFalse(result["inlet_humidity_fallback"])

    def test_saturated_exit_annual_and_humidity_fallback(self):
        data = example()
        data["water_balance"] = {
            "method": "SATURATED-EXIT", "cycles_of_concentration": 3,
            "drift_percent_of_design_flow": 0.1, "barometric_pressure_pa": 90000,
            "design_air_cfm_per_cell": 10000, "evidence": "synthetic input sources",
        }
        result = calculate_york_tower_annual(data, idf([10] + [0] * 26))
        low = result["scenarios"][0]["water_balance"]
        self.assertAlmostEqual(low["evaporation_gpm"], 0.4367647084605435, places=8)
        self.assertAlmostEqual(low["blowdown_gpm"], 0.4367647084605435 / 2 - 0.1)
        self.assertAlmostEqual(result["water_balance"]["annual_makeup_gal"], 583509.4532569996)
        self.assertAlmostEqual(result["water_balance"]["annual_makeup_m3"], 583509.4532569996 * 0.003785411784)
        self.assertEqual(result["water_balance"]["method"], "SATURATED-EXIT")
        data["scenarios"][0]["dry_bulb_f"] = 120
        data["scenarios"][1].update(chillers_on=0, heat_rejection_btuh=0, chiller_kw=0, fan_air_flow_ratio=0)
        result = calculate_york_tower_annual(data, idf([10] + [0] * 26))
        self.assertEqual(result["water_balance"]["humidity_fallback_scenarios"], ["part"])
        self.assertTrue(result["scenarios"][0]["water_balance"]["psychrometrics"]["inlet_humidity_fallback"])
        self.assertEqual(result["scenarios"][1]["water_balance"]["makeup_gpm"], 0)

    def test_saturated_exit_with_coupled_chillers(self):
        data = coupled_example()
        data["water_balance"] = {
            "method": "SATURATED-EXIT", "cycles_of_concentration": 3,
            "drift_percent_of_design_flow": 0.1, "barometric_pressure_pa": 90000,
            "design_air_cfm_per_cell": 10000, "evidence": "synthetic input sources",
        }
        tower, chiller = coupled_files()
        result = calculate_york_tower_annual(data, tower, chiller)
        water = result["water_balance"]
        self.assertGreater(water["annual_makeup_gal"], 0)
        self.assertAlmostEqual(
            water["annual_makeup_gal"],
            water["annual_evaporation_gal"] + water["annual_drift_gal"] + water["annual_blowdown_gal"],
        )
        self.assertTrue(all(row["water_balance"]["target_cycles_attainable"] for row in result["scenarios"]))

    def test_saturated_exit_requires_physical_inputs(self):
        data = example()
        data["water_balance"] = {
            "method": "SATURATED-EXIT", "cycles_of_concentration": 3,
            "drift_percent_of_design_flow": 0.1, "barometric_pressure_pa": 90000,
            "design_air_cfm_per_cell": 10000, "evidence": "synthetic input sources",
        }
        for field, value in (("barometric_pressure_pa", 1000), ("design_air_cfm_per_cell", 0)):
            invalid = copy.deepcopy(data)
            invalid["water_balance"][field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                calculate_york_tower_annual(invalid, idf([10] + [0] * 26))
        del data["water_balance"]["barometric_pressure_pa"]
        with self.assertRaisesRegex(InputError, "barometric_pressure_pa"):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))

    def test_pump_friction_is_quadratic_and_model_minimum_stages_cells(self):
        data = example()
        data["minimum_cell_flow_gpm"] = 20
        data["pump"]["reference_flow_gpm"] = 400
        source = idf([10] + [0] * 26).replace(b"\n0.5,\n2,\n8,", b"\n0.75,\n2,\n8,")
        low = calculate_york_tower_annual(data, source)["scenarios"][0]
        self.assertEqual(low["cells_on"], 2)
        expected_head = 10 + (20 + 10) * (200 / 400)**2
        self.assertAlmostEqual(low["pump_kw"], 200 * expected_head / (3960 * 0.8) * 0.7457)

    def test_reset_control_solves_fan_speed_for_each_bin(self):
        data = example()
        data["minimum_fan_air_flow_ratio"] = 0.5
        data["reset_control"] = {
            "floor_f": 48.2, "wet_bulb_offset_f": 12.6,
            "chiller_minimum_f": 40, "free_convection_fraction": 0.1,
        }
        for scenario in data["scenarios"]:
            del scenario["fan_air_flow_ratio"]
        coefficients = [0.0] * 27
        coefficients[0], coefficients[9] = 4, 2
        result = calculate_york_tower_annual(data, idf(coefficients))
        low = result["scenarios"][0]
        self.assertEqual(low["fan_regime"], "modulating")
        self.assertAlmostEqual(low["supply_f"], 48.2)
        self.assertAlmostEqual(low["fan_air_flow_ratio"], 2 / 3, places=8)
        self.assertAlmostEqual(low["fan_kw"], 2 * 10 * 0.7457 * (2 / 3)**3, places=8)
        self.assertTrue(low["setpoint_met"])

    def test_coupled_chiller_staging_and_heat_rejection(self):
        tower, chiller = coupled_files()
        result = calculate_york_tower_annual(coupled_example(), tower, chiller)
        low, high = result["scenarios"]
        self.assertEqual((low["chillers_on"], high["chillers_on"]), (1, 2))
        self.assertEqual((low["cells_on"], high["cells_on"]), (2, 4))
        self.assertAlmostEqual(low["chiller_kw"], 82.68)
        load_w = 100 * 12000 / 3.412141633
        false_load_w = 1060000 * 0.4 - load_w
        expected_heat = 100 * 12000 + (false_load_w + 0.8 * 82680) * 3.412141633
        self.assertAlmostEqual(low["heat_rejection_btuh"], expected_heat)
        self.assertAlmostEqual(low["supply_f"], 48.2)
        self.assertLessEqual(abs(low["coupling_residual_f"]), 1e-5)
        self.assertTrue(any("input was clamped" in warning for warning in low["chiller_warnings"]))

    def test_coupling_iterates_when_setpoint_cannot_be_met(self):
        data = coupled_example()
        data["reset_control"].update(floor_f=45, wet_bulb_offset_f=0)
        tower, chiller = coupled_files()
        low = calculate_york_tower_annual(data, tower, chiller)["scenarios"][0]
        self.assertEqual(low["fan_regime"], "full")
        self.assertFalse(low["setpoint_met"])
        self.assertGreater(low["coupling_iterations"], 1)
        self.assertAlmostEqual(low["supply_f"], 46.4)
        self.assertLessEqual(abs(low["coupling_residual_f"]), 1e-5)
        data["chiller_model"]["maximum_entering_f"] = 45
        with self.assertRaisesRegex(InputError, "outside the chiller entering-temperature limits"):
            calculate_york_tower_annual(data, tower, chiller)

    def test_chiller_staging_does_not_apply_max_plr_to_available_capacity(self):
        data = coupled_example()
        data["scenarios"][0]["block_load_tons"] = 300
        tower, chiller = coupled_files()
        chiller = chiller.replace(b"0.2, 1.2, 1, 0.4", b"0.2, 0.8, 0.8, 0.4")
        with self.assertRaisesRegex(InputError, "load exceeds maximum PLR"):
            calculate_york_tower_annual(data, tower, chiller)

    def test_chiller_staging_oscillation_is_reported(self):
        data = coupled_example()
        data["reset_control"].update(floor_f=75, wet_bulb_offset_f=25)
        for index, scenario in enumerate(data["scenarios"]):
            scenario.update(wet_bulb_f=50, dry_bulb_f=60, block_load_tons=229.5 if index == 0 else 0)
        coefficients = [0.0] * 27
        coefficients[0], coefficients[9], coefficients[3] = 4, 2, 0.5
        _, chiller = coupled_files()
        chiller = chiller.replace(b"1, 0.01, 0, 0.001", b"1, 0.01, 0, -0.01")
        with self.assertRaisesRegex(InputError, "coupled chiller/tower solution did not converge"):
            calculate_york_tower_annual(data, idf(coefficients), chiller)

    def test_invalid_bins_or_incomplete_year_are_rejected(self):
        for field, value, message in (
            ("hours", 3999, "scenario hours total"),
            ("chillers_on", 3, "exceeds chillers_installed"),
            ("fan_air_flow_ratio", 0.2, "airflow within fan limits"),
            ("chiller_kw", 0, "positive heat and chiller power"),
            ("dry_bulb_f", 30, "must not be below wet_bulb_f"),
            ("heat_rejection_btuh", 1, "temperature range"),
        ):
            data = example()
            data["scenarios"][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(InputError, message):
                calculate_york_tower_annual(data, idf([10] + [0] * 26))
        data = example()
        data["maximum_cell_flow_gpm"] = 90
        with self.assertRaisesRegex(InputError, "per-cell equipment"):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))
        data = example()
        data["maximum_cell_flow_gpm"] = 60
        data["minimum_cell_flow_gpm"] = 50
        data["nominal_cell_flow_gpm"] = 150
        with self.assertRaisesRegex(InputError, "effective minimum cell flow"):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))
        data = example()
        data["scenarios"][0].update(chillers_on=0, heat_rejection_btuh=0, fan_air_flow_ratio=0)
        with self.assertRaisesRegex(InputError, "zero heat, chiller power"):
            calculate_york_tower_annual(data, idf([10] + [0] * 26))

    def test_harness_dispatch(self):
        data = example()
        data["water_balance"] = {
            "method": "SATURATED-EXIT",
            "barometric_pressure_pa": 90000,
            "design_air_cfm_per_cell": 10000,
            "cycles_of_concentration": 3,
            "drift_percent_of_design_flow": 0.1,
            "evidence": "manual and eliminator selection",
        }

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(data).encode() if path == "in.yaml" else idf([10] + [0] * 26)

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "calculate_york_tower_annual", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", result)
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["hours"], 8760)
        self.assertEqual(report["scenarios"][0]["cells_on"], 2)
        self.assertAlmostEqual(report["scenarios"][0]["water_balance"]["makeup_gpm"], 0.6551470626908136)
        self.assertEqual(report["water_balance"]["method"], "SATURATED-EXIT")

    def test_coupled_harness_dispatch_reads_both_idf_files(self):
        tower, chiller = coupled_files()

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                if path == "in.yaml":
                    return yaml.safe_dump(coupled_example()).encode()
                return {"curves.idf": tower, "chillers.idf": chiller}[path]

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "calculate_york_tower_annual", {"input_path": "in.yaml", "output_path": "out.json"}
        ))
        self.assertIn("Checker status: partial", message)
        report = json.loads(session.writes["out.json"])
        self.assertEqual([row["chillers_on"] for row in report["scenarios"]], [1, 2])


if __name__ == "__main__":
    unittest.main()
