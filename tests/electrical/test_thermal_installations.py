"""Focused tests of shared duct-bank and tray heating."""

import asyncio
import copy
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.thermal_installations import check_cable_tray, check_duct_bank
from harness import Agent


def duct_config():
    conductor = {
        "circuit": "F1", "current_carrying_conductors": 3,
        "operating_current_a": 100, "design_current_a": 120,
        "rac_ohm_per_m": 0.0003, "bare_diameter_m": 0.015,
        "insulated_diameter_m": 0.025, "termination_limit_a": 200,
    }
    return {
        "evidence": "design standard and as-built bank geometry",
        "earth_ambient_c": 25, "conductor_rating_c": 90,
        "earth_resistivity_k_m_w": 0.6, "encasement_resistivity_k_m_w": 0.55,
        "insulation_resistivity_k_m_w": 3.5, "duct_resistivity_k_m_w": 6,
        "air_resistance_k_m_w": 0.4, "load_factor": 1,
        "bank_center_depth_m": 1, "envelope_width_m": 0.6, "envelope_height_m": 0.4,
        "thermal_inventory_complete": True,
        "ducts": [
            {"id": "D1", "x_m": -0.1, "depth_m": 1, "inside_diameter_m": 0.08,
             "outside_diameter_m": 0.09, "occupied": True, "reserved": False,
             "conductor": conductor},
            {"id": "D2", "x_m": 0.1, "depth_m": 1, "inside_diameter_m": 0.08,
             "outside_diameter_m": 0.09, "occupied": True, "reserved": False,
             "conductor": dict(conductor, circuit="F2")},
        ],
    }


def tray_config():
    return {
        "evidence": "design basis and tray inventory", "ambient_c": 46,
        "conductor_rating_c": 90, "convection_w_m2_k": 14,
        "solar_absorptivity": 0.6, "solar_irradiance_w_m2": 1030,
        "grouping_factor": {"base_conductors": 3, "increment_per_conductor": 0.06, "evidence": "test"},
        "tray_width_m": 0.45, "maximum_fill_fraction": 0.9,
        "fill_inventory_complete": True, "fill_evidence": "full tray cable list",
        "thermal_inventory_complete": True,
        "additional_cables": [
            {"description": "grounds", "count": 2, "diameter_m": 0.02,
             "evidence": "cable data and circuit schedule"},
        ],
        "circuits": [
            {"id": "T1", "sets": 1, "current_carrying_conductors_per_set": 3,
             "diameter_m": 0.03, "rac_ohm_per_m": 0.0001, "design_current_a": 300,
             "termination_limit_a_per_set": 400},
            {"id": "T2", "sets": 1, "current_carrying_conductors_per_set": 3,
             "diameter_m": 0.03, "rac_ohm_per_m": 0.0001, "design_current_a": 300,
             "termination_limit_a_per_set": 400},
        ],
    }


class SharedThermalTests(unittest.TestCase):
    def test_missing_bank_evidence_preserves_ampacity_without_comparisons(self):
        data = duct_config()
        del data["evidence"]
        data["reported_ampacities"] = [{
            "circuit": "F1", "ampacity_per_set_a": 150, "tolerance_a": 1,
            "evidence": "schedule",
        }]
        report = check_duct_bank(data)
        self.assertIn("evidence", report["missing_inputs"])
        self.assertGreater(report["ducts"][0]["corrected_ampacity_a"], 0)
        self.assertEqual(report["ducts"][0]["comparison"], "not_evaluated_missing_inputs")
        review = report["reported_ampacity_reviews"][0]
        self.assertGreater(review["supplied_duct_limiting_ampacity_per_set_a"], 0)
        self.assertIsNone(review["bank_limiting_ampacity_per_set_a"])
        self.assertEqual(review["comparison"], "inconclusive_missing_inputs")
        data["ducts"][1]["conductor"]["operating_current_a"] = 1000
        self.assertEqual(check_duct_bank(data)["ducts"][0]["comparison"], "not_evaluated_missing_inputs")
        data["ducts"][1]["conductor"]["operating_current_a"] = 100
        data["evidence"] = "bank"
        data["reported_ampacities"][0]["evidence"] = None
        report = check_duct_bank(data)
        self.assertEqual(report["ducts"][0]["comparison"], "pass")
        self.assertEqual(report["reported_ampacity_reviews"][0]["comparison"], "inconclusive_missing_inputs")
        self.assertIn("reported_ampacities[0].evidence", report["missing_inputs"])
        data["reported_ampacities"][0]["evidence"] = "schedule"
        self.assertEqual(check_duct_bank(data)["reported_ampacity_reviews"][0]["comparison"], "below")
        data["reported_ampacities"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            check_duct_bank(data)

    def test_missing_tray_evidence_preserves_fill_and_thermal_arithmetic(self):
        data = tray_config()
        data["fill_evidence"] = None
        report = check_cable_tray(data)
        self.assertAlmostEqual(report["fill_fraction"], 0.22 / 0.45)
        self.assertEqual(report["fill_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["circuits"][0]["comparison"], "pass")
        data["tray_width_m"] = 0.1
        self.assertEqual(check_cable_tray(data)["fill_comparison"], "not_evaluated_missing_inputs")
        data["fill_evidence"] = "fill basis"
        self.assertEqual(check_cable_tray(data)["fill_comparison"], "fail")
        del data["evidence"]
        report = check_cable_tray(data)
        self.assertIsNotNone(report["circuits"][0]["corrected_ampacity_a_total"])
        self.assertEqual(report["circuits"][0]["comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["fill_comparison"], "not_evaluated_missing_inputs")
        data["thermal_inventory_complete"] = None
        self.assertEqual(check_cable_tray(data)["missing_inputs"].count("thermal_inventory_complete"), 1)
        data["evidence"] = ""
        with self.assertRaises(InputError):
            check_cable_tray(data)

    def test_duct_mutual_heating_uses_operating_current_and_geometry(self):
        data = duct_config()
        result = check_duct_bank(data)
        first, second = result["ducts"]
        expected = 3 * 100 ** 2 * 0.0003 * 0.6 / (2 * math.pi) * math.log(math.hypot(0.2, 2) / 0.2)
        self.assertAlmostEqual(first["mutual_heating_rise_k"], expected)
        self.assertAlmostEqual(second["mutual_heating_rise_k"], expected)
        resistance = (
            3.5 / (2 * math.pi) * math.log(0.025 / 0.015)
            + 6 / (2 * math.pi) * math.log(0.09 / 0.08) + 0.4
            + 0.6 / (2 * math.pi) * math.log(4 / 0.09)
            + (0.55 - 0.6) / (2 * math.pi) * math.log(4 / math.sqrt(4 * 0.6 * 0.4 / math.pi))
        )
        expected_ampacity = math.sqrt((90 - 25 - expected) / (3 * 0.0003 * resistance))
        self.assertAlmostEqual(first["ampacity_before_termination_a"], expected_ampacity)
        data["ducts"][1]["conductor"]["operating_current_a"] = 0
        result = check_duct_bank(data)
        self.assertEqual(result["ducts"][0]["mutual_heating_rise_k"], 0)
        self.assertAlmostEqual(result["ducts"][1]["mutual_heating_rise_k"], expected)

    def test_reserved_and_overlapping_ducts_rejected(self):
        data = duct_config()
        data["ducts"][0]["reserved"] = True
        with self.assertRaisesRegex(InputError, "reserved"):
            check_duct_bank(data)
        data = duct_config()
        data["ducts"][1]["x_m"] = -0.1
        with self.assertRaisesRegex(InputError, "overlap"):
            check_duct_bank(data)

    def test_duct_mutual_heating_can_exhaust_headroom(self):
        data = duct_config()
        data["ducts"][1]["conductor"]["operating_current_a"] = 1000
        result = check_duct_bank(data)["ducts"][0]
        self.assertLess(result["thermal_headroom_k"], 0)
        self.assertEqual(result["corrected_ampacity_a"], 0)
        self.assertEqual(result["comparison"], "fail")

    def test_reported_bank_ampacity_uses_limiting_occupied_duct(self):
        data = duct_config()
        data["ducts"][1]["conductor"]["circuit"] = "F1"
        data["ducts"][1]["conductor"]["operating_current_a"] = 0
        data["ducts"][1]["conductor"]["termination_limit_a"] = 160
        data["reported_ampacities"] = [{
            "circuit": "F1", "ampacity_per_set_a": 150,
            "tolerance_a": 0.01, "evidence": "synthetic schedule",
        }]
        result = check_duct_bank(data)
        review = result["reported_ampacity_reviews"][0]
        self.assertAlmostEqual(review["bank_limiting_ampacity_per_set_a"], 160)
        self.assertEqual(review["limiting_ducts"], ["D2"])
        self.assertEqual(review["comparison"], "below")
        data["reported_ampacities"][0]["ampacity_per_set_a"] = 160.005
        self.assertEqual(check_duct_bank(data)["reported_ampacity_reviews"][0]["comparison"], "matches")
        data["reported_ampacities"][0]["ampacity_per_set_a"] = 161
        self.assertEqual(check_duct_bank(data)["reported_ampacity_reviews"][0]["comparison"], "above")

    def test_reported_bank_ampacity_rejects_unknown_or_duplicate_circuits(self):
        data = duct_config()
        row = {"circuit": "F3", "ampacity_per_set_a": 100, "tolerance_a": 0,
               "evidence": "synthetic schedule"}
        data["reported_ampacities"] = [row]
        with self.assertRaisesRegex(InputError, "occupied"):
            check_duct_bank(data)
        row["circuit"] = "F1"
        data["reported_ampacities"].append(dict(row))
        with self.assertRaisesRegex(InputError, "duplicate"):
            check_duct_bank(data)
        data["reported_ampacities"].pop()
        row["tolerance_a"] = -1
        with self.assertRaises(InputError):
            check_duct_bank(data)

    def test_incomplete_thermal_inventory_preserves_calculations_without_pass(self):
        data = duct_config()
        data["thermal_inventory_complete"] = False
        result = check_duct_bank(data)
        self.assertIsNotNone(result["ducts"][0]["corrected_ampacity_a"])
        self.assertEqual(result["ducts"][0]["comparison"], "inconclusive_incomplete_inventory")
        data["ducts"][1]["conductor"]["operating_current_a"] = 1000
        result = check_duct_bank(data)
        self.assertEqual(result["ducts"][0]["comparison"], "fail")

    def test_reported_ampacity_missing_fields_keep_bank_thermal_result(self):
        data = duct_config()
        data["reported_ampacities"] = [{
            "circuit": "F1", "ampacity_per_set_a": None,
            "tolerance_a": 1, "evidence": "schedule",
        }]
        result = check_duct_bank(data)
        self.assertEqual(result["ducts"][0]["comparison"], "pass")
        self.assertEqual(result["reported_ampacity_reviews"][0]["comparison"], "inconclusive_missing_inputs")
        self.assertIsNone(result["reported_ampacity_reviews"][0]["reported_ampacity_per_set_a"])
        self.assertIn("reported_ampacities[0].ampacity_per_set_a", result["missing_inputs"])
        data["reported_ampacities"][0]["ampacity_per_set_a"] = 150
        data["reported_ampacities"][0]["tolerance_a"] = None
        result = check_duct_bank(data)
        self.assertEqual(result["reported_ampacity_reviews"][0]["comparison"], "inconclusive_missing_inputs")
        data["reported_ampacities"][0]["tolerance_a"] = -1
        with self.assertRaises(InputError):
            check_duct_bank(data)

    def test_tray_shared_loading_and_fill(self):
        data = tray_config()
        result = check_cable_tray(data)
        self.assertEqual(result["current_carrying_conductors"], 6)
        self.assertAlmostEqual(result["tray_factor"], 1.18)
        self.assertAlmostEqual(result["circuits"][0]["solar_heating_rise_k"], 0.6 * 1030 / (math.pi * 14))
        expected_ampacity = math.sqrt(
            (90 - 46 - 0.6 * 1030 / (math.pi * 14))
            / (0.0001 / (math.pi * 0.03 * 14) * 1.18)
        )
        self.assertAlmostEqual(result["circuits"][0]["ampacity_before_termination_a_per_set"], expected_ampacity)
        self.assertEqual(result["circuits"][0]["corrected_ampacity_a_per_set"], 400)
        self.assertAlmostEqual(result["sum_cable_diameters_m"], 0.22)
        self.assertEqual(result["fill_comparison"], "pass")
        data["fill_inventory_complete"] = False
        self.assertEqual(check_cable_tray(data)["fill_comparison"], "inconclusive_incomplete_inventory")
        data["tray_width_m"] = 0.2
        self.assertEqual(check_cable_tray(data)["fill_comparison"], "fail")

    def test_thermal_overload_is_reported_as_failure(self):
        data = tray_config()
        data["ambient_c"] = 89
        result = check_cable_tray(data)
        self.assertEqual(result["circuits"][0]["corrected_ampacity_a_per_set"], 0)
        self.assertEqual(result["circuits"][0]["comparison"], "fail")

    def test_incomplete_tray_inventories_preserve_known_values_without_pass(self):
        data = tray_config()
        data["thermal_inventory_complete"] = False
        data["fill_inventory_complete"] = False
        result = check_cable_tray(data)
        self.assertIsNotNone(result["circuits"][0]["corrected_ampacity_a_total"])
        self.assertEqual(result["circuits"][0]["comparison"], "inconclusive_incomplete_inventory")
        self.assertEqual(result["fill_comparison"], "inconclusive_incomplete_inventory")
        data["tray_width_m"] = 0.1
        self.assertEqual(check_cable_tray(data)["fill_comparison"], "fail")
        data["circuits"][0]["design_current_a"] = 1000
        self.assertEqual(check_cable_tray(data)["circuits"][0]["comparison"], "fail")

    def test_tray_grouping_factor_comes_from_the_input(self):
        data = tray_config()
        baseline = check_cable_tray(data)
        self.assertAlmostEqual(baseline["tray_factor"], 1.18)
        data["grouping_factor"].update(base_conductors=2, increment_per_conductor=0.1)
        report = check_cable_tray(data)
        self.assertAlmostEqual(report["tray_factor"], 1.4)
        self.assertAlmostEqual(
            report["circuits"][0]["ampacity_before_termination_a_per_set"],
            baseline["circuits"][0]["ampacity_before_termination_a_per_set"] * math.sqrt(1.18 / 1.4))
        data["grouping_factor"]["base_conductors"] = 7
        with self.assertRaisesRegex(InputError, "base_conductors"):
            check_cable_tray(data)
        del data["grouping_factor"]
        with self.assertRaisesRegex(InputError, "grouping_factor"):
            check_cable_tray(data)

    def test_missing_tray_fill_criteria_do_not_block_thermal_review(self):
        data = tray_config()
        del data["maximum_fill_fraction"]
        data["fill_inventory_complete"] = None
        data["fill_evidence"] = None
        report = check_cable_tray(data)
        self.assertEqual(report["circuits"][0]["comparison"], "pass")
        self.assertIsNotNone(report["fill_fraction"])
        self.assertEqual(report["fill_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["missing_inputs"], ["fill_evidence", "fill_inventory_complete",
                                                    "maximum_fill_fraction"])
        data["maximum_fill_fraction"] = -0.1
        with self.assertRaises(InputError):
            check_cable_tray(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self, data):
                self.data = data
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        bank = duct_config()
        bank["reported_ampacities"] = [{
            "circuit": "F1", "ampacity_per_set_a": 1,
            "tolerance_a": 0, "evidence": "synthetic schedule",
        }]
        for name, data, key in [
            ("check_duct_bank", bank, "ducts"),
            ("check_cable_tray", tray_config(), "circuits"),
        ]:
            session = FakeSession(copy.deepcopy(data))
            message = asyncio.run(Agent(session).run_tool(
                name, {"input_path": "in.yaml", "output_path": "out.json"},
            ))
            self.assertIn("Checker status: partial", message)
            report = json.loads(session.writes["out.json"])
            self.assertEqual(len(report[key]), 2)
            if name == "check_duct_bank":
                self.assertEqual(report["reported_ampacity_reviews"][0]["comparison"], "below")
                session.data["evidence"] = None
                asyncio.run(Agent(session).run_tool(
                    name, {"input_path": "in.yaml", "output_path": "partial.json"},
                ))
                report = json.loads(session.writes["partial.json"])
                self.assertIn("evidence", report["missing_inputs"])
                self.assertEqual(report["ducts"][0]["comparison"], "not_evaluated_missing_inputs")


if __name__ == "__main__":
    unittest.main()
