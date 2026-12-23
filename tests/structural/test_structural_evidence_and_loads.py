"""Tests for partial steel, seismic and source-evidence tools."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.structural.anchors.steel_bolts import (
    screen_eccentric_steel_bolt_group, screen_steel_bolt_group,
)
from engineering.structural.diaphragms.panel_connections import check_panel_connections
from engineering.structural.seismic.equipment_seismic import (
    calculate_asce716_equipment_seismic, calculate_equipment_seismic,
)
from engineering.structural.source_claims import review_structural_source_claims
from engineering.structural.steel_beams.beam_checks import InputError
from harness import Agent


def bolt_data():
    return {
        "connection_id": "C1", "evidence": "synthetic",
        "distribution_evidence": "synthetic concentric load assumption", "capacity_basis": "ASD",
        "bolt_count": 4, "bolt_shear_capacity_lb": 1000, "capacity_evidence": "synthetic capacity",
        "combinations": [{"id": "W", "basis": "ASD", "shear_x_lb": 2400,
                          "shear_y_lb": -3200, "evidence": "synthetic loads"}],
    }


def eccentric_bolt_data():
    return {
        "connection_id": "C2", "evidence": "synthetic",
        "distribution_evidence": "synthetic rigid equal stiffness", "capacity_basis": "ASD",
        "bolts": [
            {"id": "A", "x_in": -1, "y_in": 0, "shear_capacity_lb": 2000, "evidence": "synthetic"},
            {"id": "B", "x_in": 1, "y_in": 0, "shear_capacity_lb": 2000, "evidence": "synthetic"},
        ],
        "combinations": [{"id": "W", "basis": "ASD", "shear_x_lb": 0,
                          "shear_y_lb": 4000, "moment_lb_in": 2000, "evidence": "synthetic"}],
    }


def seismic_data():
    return {
        "equipment_id": "tower", "evidence": "synthetic", "weight_lb": 10000,
        "weight_evidence": "synthetic weight", "code_basis": "synthetic basis",
        "reference_point_ft": [0, 0, 0], "application_point_ft": [0, 0, 10],
        "cases": [{"id": "X", "coefficient": 0.4, "direction": [1, 0, 0],
                   "evidence": "synthetic coefficient"}],
    }


def source_data():
    return {
        "project_id": "P", "required_parameters": ["height", "weight", "hazard", "unused"],
        "claims": [
            {"parameter": "height", "value": 20, "unit": "ft",
             "source_file": "drawing", "locator": "S1", "revision": "A"},
            {"parameter": "height", "value": 25, "unit": "ft",
             "source_file": "spec", "locator": "2", "revision": "B"},
            {"parameter": "weight", "value": 1000, "unit": "lb",
             "source_file": "drawing", "locator": "S2", "revision": "A"},
            {"parameter": "weight", "value": 1, "unit": "kip",
             "source_file": "spec", "locator": "3", "revision": "B"},
            {"parameter": "hazard", "value": 0.4, "unit": "g",
             "source_file": "map", "locator": "1", "revision": "A"},
        ],
    }


def panel_data():
    return {
        "panel_id": "synthetic",
        "geometry": {"length_ft": 10, "thickness_in": 12, "top_ft": 20,
                     "deck_ft": 20, "evidence": "synthetic geometry"},
        "criteria": {"basis": "ASD", "embed_capacity_kip": 4.2, "max_embed_spacing_ft": 8,
                     "minimum_embeds": 2, "base_capacity_kip_per_ft": 1.4,
                     "tie_down_capacity_kip": 88, "unit_weight_kip_per_ft3": 0.1,
                     "dead_load_factor": 0.6, "evidence": "synthetic test criteria"},
        "embeds": {"locations_ft": [0, 8], "evidence": "synthetic layout"},
        "tie_down": {"pair_provided": False, "evidence": "synthetic selection"},
        "load_cases": [{"id": "W", "basis": "ASD", "panel_shear_kip": 3,
                        "evidence": "synthetic case"}],
    }


class StructuralEvidenceAndLoadsTests(unittest.TestCase):
    def test_panel_missing_evidence_only_blocks_dependent_comparisons(self):
        data = panel_data()
        data["load_cases"].append({"id": "other", "basis": "ASD", "panel_shear_kip": 10,
                                   "evidence": "synthetic"})
        del data["embeds"]["evidence"]
        report = check_panel_connections(data)
        self.assertIn("embeds.evidence", report["missing_inputs"])
        self.assertEqual(report["embed_count"], 2)
        self.assertEqual(report["minimum_count_status"], "not_evaluated")
        self.assertEqual(report["consecutive_spacing_status"], "not_evaluated")
        self.assertEqual(report["load_cases"][0]["embed_group"]["capacity_kip"], 8.4)
        self.assertEqual(report["load_cases"][0]["embed_group"]["status"], "not_evaluated")
        self.assertEqual(report["load_cases"][0]["base_shear"]["status"], "pass")
        data["embeds"]["evidence"] = "synthetic"
        data["tie_down"]["evidence"] = None
        stability = check_panel_connections(data)["load_cases"][0]["stability"]
        self.assertEqual(stability["without_tie_down_status"], "pass")
        self.assertEqual(stability["hypothetical_pair_status"], "pass")
        self.assertEqual(stability["status"], "not_evaluated")
        data["load_cases"][0]["panel_shear_kip"] = 47.01
        stability = check_panel_connections(data)["load_cases"][0]["stability"]
        self.assertEqual(stability["hypothetical_pair_status"], "fail")
        self.assertEqual(stability["status"], "not_evaluated")
        data["load_cases"][0]["panel_shear_kip"] = 3
        data["tie_down"]["evidence"] = "synthetic"
        del data["load_cases"][0]["evidence"]
        report = check_panel_connections(data)
        self.assertIn("load_cases[0].evidence", report["missing_inputs"])
        self.assertEqual(report["load_cases"][0]["base_shear"]["demand_kip"], 3)
        self.assertEqual(report["load_cases"][0]["base_shear"]["status"], "not_evaluated")
        self.assertEqual(report["load_cases"][1]["base_shear"]["status"], "pass")
        data["load_cases"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            check_panel_connections(data)

    def test_panel_missing_shared_evidence_keeps_conditional_numbers(self):
        for field in ("geometry", "criteria"):
            data = panel_data()
            data[field]["evidence"] = None
            report = check_panel_connections(data)
            self.assertIn(f"{field}.evidence", report["missing_inputs"])
            self.assertEqual(report["gross_weight_kip"], 20)
            case = report["load_cases"][0]
            self.assertEqual(case["base_shear"]["capacity_kip"], 14)
            self.assertEqual(case["base_shear"]["status"], "not_evaluated")
            self.assertEqual(case["stability"]["status"], "not_evaluated")
            if field == "criteria":
                self.assertEqual(report["minimum_count_status"], "not_evaluated")
            else:
                self.assertEqual(report["minimum_count_status"], "pass")

    def test_panel_connections_boundaries_and_separate_cases(self):
        data = panel_data()
        data["load_cases"].extend([
            {"id": "reverse", "basis": "ASD", "panel_shear_kip": -8.4, "evidence": "synthetic"},
            {"id": "above_embed", "basis": "ASD", "panel_shear_kip": 8.41, "evidence": "synthetic"},
            {"id": "base_limit", "basis": "ASD", "panel_shear_kip": 14, "evidence": "synthetic"},
            {"id": "base_over", "basis": "ASD", "panel_shear_kip": 14.01, "evidence": "synthetic"},
        ])
        report = check_panel_connections(data)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["gross_weight_kip"], 20)
        self.assertEqual(report["minimum_count_status"], "pass")
        self.assertEqual(report["consecutive_spacing_status"], "pass")
        self.assertEqual(report["load_cases"][0]["stability"]["capacity_kip_ft"], 60)
        self.assertEqual(report["load_cases"][0]["stability"]["status"], "pass")
        self.assertEqual(report["load_cases"][1]["embed_group"]["status"], "pass")
        self.assertEqual(report["load_cases"][2]["embed_group"]["status"], "fail")
        self.assertEqual(report["load_cases"][3]["base_shear"]["status"], "pass")
        self.assertEqual(report["load_cases"][4]["base_shear"]["status"], "fail")
        self.assertEqual(report["load_cases"][1]["stability"]["status"], "fail")
        data["tie_down"]["pair_provided"] = True
        tied = check_panel_connections(data)["load_cases"][1]["stability"]
        self.assertEqual(tied["tie_down_moment_kip_ft"], 880)
        self.assertEqual(tied["status"], "pass")
        data["load_cases"][0]["panel_shear_kip"] = 47
        stability = check_panel_connections(data)["load_cases"][0]["stability"]
        self.assertEqual(stability["status"], "pass")
        self.assertEqual(stability["required_tie_down_uplift_kip"], 88)
        self.assertEqual(stability["hypothetical_pair_status"], "pass")
        data["load_cases"][0]["panel_shear_kip"] = 47.01
        stability = check_panel_connections(data)["load_cases"][0]["stability"]
        self.assertEqual(stability["status"], "fail")
        self.assertEqual(stability["hypothetical_pair_status"], "fail")

    def test_panel_connections_layout_and_invalid_input(self):
        data = panel_data()
        data["embeds"]["locations_ft"] = [0, 8.01]
        self.assertEqual(check_panel_connections(data)["consecutive_spacing_status"], "fail")
        data["embeds"]["locations_ft"] = [0]
        report = check_panel_connections(data)
        self.assertEqual(report["minimum_count_status"], "fail")
        self.assertEqual(report["consecutive_spacing_status"], "not_evaluated")
        data["embeds"]["locations_ft"] = []
        report = check_panel_connections(data)
        self.assertEqual(report["minimum_count_status"], "fail")
        self.assertEqual(report["load_cases"][0]["embed_group"]["status"], "fail")
        for locations in ([0, 0], [0, 11], [-1, 8]):
            data["embeds"]["locations_ft"] = locations
            with self.assertRaises(InputError):
                check_panel_connections(data)
        data = panel_data()
        data["load_cases"][0]["basis"] = "LRFD"
        with self.assertRaisesRegex(InputError, "must match"):
            check_panel_connections(data)
        data = panel_data()
        data["geometry"]["evidence"] = ""
        with self.assertRaises(InputError):
            check_panel_connections(data)
        data = panel_data()
        data["tie_down"]["pair_provided"] = "false"
        with self.assertRaises(InputError):
            check_panel_connections(data)
        data = panel_data()
        data["load_cases"].append(copy.deepcopy(data["load_cases"][0]))
        with self.assertRaisesRegex(InputError, "duplicate load case"):
            check_panel_connections(data)
        data["load_cases"] = []
        with self.assertRaisesRegex(InputError, "must not be empty"):
            check_panel_connections(data)

    def test_panel_connections_unknown_layout_and_tie_down(self):
        data = panel_data()
        data["embeds"] = {"locations_ft": None, "evidence": "layout not supplied"}
        data["tie_down"] = {"pair_provided": None, "evidence": "selection not supplied"}
        report = check_panel_connections(data)
        case = report["load_cases"][0]
        self.assertIsNone(report["embed_count"])
        self.assertEqual(report["minimum_count_status"], "not_evaluated")
        self.assertEqual(report["consecutive_spacing_status"], "not_evaluated")
        self.assertIsNone(case["embed_group"]["capacity_kip"])
        self.assertEqual(case["embed_group"]["status"], "not_evaluated")
        self.assertEqual(case["base_shear"]["status"], "pass")
        self.assertIsNone(case["stability"]["capacity_kip_ft"])
        self.assertEqual(case["stability"]["status"], "not_evaluated")
        self.assertEqual(case["stability"]["without_tie_down_status"], "pass")
        data["load_cases"][0]["panel_shear_kip"] = 4
        stability = check_panel_connections(data)["load_cases"][0]["stability"]
        self.assertEqual(stability["without_tie_down_status"], "fail")
        self.assertEqual(stability["required_tie_down_uplift_kip"], 2)
        self.assertEqual(stability["hypothetical_pair_status"], "pass")

    def test_panel_connections_missing_criteria_and_loads(self):
        data = panel_data()
        del data["criteria"]["embed_capacity_kip"]
        data["criteria"]["max_embed_spacing_ft"] = None
        data["criteria"]["minimum_embeds"] = None
        report = check_panel_connections(data)
        self.assertEqual(report["missing_inputs"], [
            "criteria.embed_capacity_kip", "criteria.max_embed_spacing_ft", "criteria.minimum_embeds",
        ])
        self.assertEqual(report["minimum_count_status"], "not_evaluated")
        self.assertEqual(report["consecutive_spacing_status"], "not_evaluated")
        case = report["load_cases"][0]
        self.assertEqual(case["embed_group"]["status"], "not_evaluated")
        self.assertEqual(case["base_shear"]["status"], "pass")
        self.assertEqual(case["stability"]["status"], "pass")

        data = panel_data()
        data["criteria"]["dead_load_factor"] = None
        data["criteria"]["base_capacity_kip_per_ft"] = None
        report = check_panel_connections(data)
        case = report["load_cases"][0]
        self.assertEqual(report["gross_weight_kip"], 20)
        self.assertEqual(case["embed_group"]["status"], "pass")
        self.assertEqual(case["base_shear"]["status"], "not_evaluated")
        self.assertIsNone(case["stability"]["restoring_kip_ft"])
        self.assertEqual(case["stability"]["status"], "not_evaluated")
        data["criteria"]["dead_load_factor"] = 0.6
        data["criteria"]["unit_weight_kip_per_ft3"] = None
        report = check_panel_connections(data)
        self.assertIsNone(report["gross_weight_kip"])
        self.assertEqual(report["load_cases"][0]["embed_group"]["status"], "pass")
        self.assertEqual(report["load_cases"][0]["stability"]["status"], "not_evaluated")

        data = panel_data()
        data["criteria"]["tie_down_capacity_kip"] = None
        stability = check_panel_connections(data)["load_cases"][0]["stability"]
        self.assertEqual(stability["tie_down_moment_kip_ft"], 0)
        self.assertEqual(stability["status"], "pass")
        self.assertEqual(stability["hypothetical_pair_status"], "not_evaluated")
        data["tie_down"]["pair_provided"] = True
        self.assertEqual(check_panel_connections(data)["load_cases"][0]["stability"]["status"], "not_evaluated")

        data = panel_data()
        data["load_cases"].append({"id": "second", "basis": "ASD", "panel_shear_kip": 0, "evidence": "synthetic"})
        data["load_cases"][0]["panel_shear_kip"] = None
        report = check_panel_connections(data)
        self.assertIn("load_cases[0].panel_shear_kip", report["missing_inputs"])
        self.assertEqual(report["load_cases"][0]["base_shear"]["status"], "not_evaluated")
        self.assertEqual(report["load_cases"][0]["stability"]["status"], "not_evaluated")
        self.assertEqual(report["load_cases"][1]["base_shear"]["status"], "pass")
        data["load_cases"][0]["panel_shear_kip"] = 3
        self.assertEqual(check_panel_connections(data)["missing_inputs"], [])
        data["criteria"]["minimum_embeds"] = 0
        with self.assertRaises(InputError):
            check_panel_connections(data)
        data = panel_data()
        del data["embeds"]["locations_ft"]
        del data["tie_down"]["pair_provided"]
        report = check_panel_connections(data)
        self.assertIn("embeds.locations_ft", report["missing_inputs"])
        self.assertIn("tie_down.pair_provided", report["missing_inputs"])
        self.assertEqual(report["load_cases"][0]["base_shear"]["status"], "pass")
        data["criteria"]["minimum_embeds"] = None
        data["criteria"]["embed_capacity_kip"] = -1
        with self.assertRaises(InputError):
            check_panel_connections(data)

    def test_bolt_equal_sharing_and_separate_combinations(self):
        data = bolt_data()
        second = copy.deepcopy(data["combinations"][0])
        second.update({"id": "W2", "shear_x_lb": 0, "shear_y_lb": 4001})
        data["combinations"].append(second)
        report = screen_steel_bolt_group(data)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["combinations"][0]["per_bolt_shear_lb"], 1000)
        self.assertEqual([case["status"] for case in report["combinations"]], ["pass", "fail"])
        self.assertIn("Eccentricity", report["limitations"])
        data["combinations"][1]["basis"] = "LRFD"
        with self.assertRaisesRegex(InputError, "must match"):
            screen_steel_bolt_group(data)

    def test_bolt_missing_inputs_preserve_independent_combinations(self):
        data = bolt_data()
        second = copy.deepcopy(data["combinations"][0])
        second.update(id="W2", shear_x_lb=0, shear_y_lb=4001)
        data["combinations"].append(second)
        data["combinations"][0]["shear_y_lb"] = None
        report = screen_steel_bolt_group(data)
        self.assertEqual(report["missing_inputs"], ["combinations[0].shear_y_lb"])
        self.assertIsNone(report["combinations"][0]["per_bolt_shear_lb"])
        self.assertEqual(report["combinations"][0]["status"], "not_evaluated")
        self.assertEqual(report["combinations"][1]["status"], "fail")
        data["combinations"][0]["shear_y_lb"] = -3200
        del data["bolt_shear_capacity_lb"]
        report = screen_steel_bolt_group(data)
        self.assertEqual(report["combinations"][0]["resultant_shear_lb"], 4000)
        self.assertEqual(report["combinations"][0]["per_bolt_shear_lb"], 1000)
        self.assertIsNone(report["combinations"][0]["utilization"])
        self.assertEqual(report["combinations"][0]["status"], "not_evaluated")
        data["bolt_shear_capacity_lb"] = 1000
        data["bolt_count"] = None
        report = screen_steel_bolt_group(data)
        self.assertEqual(report["combinations"][0]["resultant_shear_lb"], 4000)
        self.assertIsNone(report["combinations"][0]["per_bolt_shear_lb"])
        data["bolt_count"] = 4
        report = screen_steel_bolt_group(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["combinations"][0]["status"], "pass")
        data["bolt_count"] = 0
        with self.assertRaises(InputError):
            screen_steel_bolt_group(data)
        data["bolt_count"] = None
        data["combinations"][0]["shear_x_lb"] = float("nan")
        with self.assertRaises(InputError):
            screen_steel_bolt_group(data)

    def test_bolt_capacity_evidence_keeps_conditional_demand(self):
        data = bolt_data()
        data["capacity_evidence"] = None
        report = screen_steel_bolt_group(data)
        case = report["combinations"][0]
        self.assertIn("capacity_evidence", report["missing_inputs"])
        self.assertEqual(case["resultant_shear_lb"], 4000)
        self.assertEqual(case["per_bolt_shear_lb"], 1000)
        self.assertEqual(case["utilization"], 1)
        self.assertEqual(case["status"], "not_evaluated")
        data["capacity_evidence"] = "synthetic"
        self.assertEqual(screen_steel_bolt_group(data)["combinations"][0]["status"], "pass")
        data["capacity_evidence"] = ""
        with self.assertRaises(InputError):
            screen_steel_bolt_group(data)

    def test_bolt_missing_combination_or_shared_evidence_keeps_conditional_forces(self):
        data = bolt_data()
        second = copy.deepcopy(data["combinations"][0])
        second.update(id="W2", shear_x_lb=0, shear_y_lb=4001)
        data["combinations"].append(second)
        del data["combinations"][0]["evidence"]
        report = screen_steel_bolt_group(data)
        first, second = report["combinations"]
        self.assertIn("combinations[0].evidence", report["missing_inputs"])
        self.assertEqual(first["resultant_shear_lb"], 4000)
        self.assertEqual(first["utilization"], 1)
        self.assertEqual(first["status"], "not_evaluated")
        self.assertEqual(second["status"], "fail")
        data["combinations"][0]["shear_y_lb"] = -3300
        self.assertEqual(screen_steel_bolt_group(data)["combinations"][0]["status"], "not_evaluated")
        data["distribution_evidence"] = None
        report = screen_steel_bolt_group(data)
        self.assertIn("distribution_evidence", report["missing_inputs"])
        self.assertTrue(all(c["status"] == "not_evaluated" for c in report["combinations"]))
        data["distribution_evidence"] = "synthetic"
        data["evidence"] = None
        self.assertTrue(all(c["status"] == "not_evaluated" for c in screen_steel_bolt_group(data)["combinations"]))
        data["distribution_evidence"] = ""
        with self.assertRaises(InputError):
            screen_steel_bolt_group(data)

    def test_eccentric_missing_combination_or_shared_evidence_is_scoped(self):
        data = eccentric_bolt_data()
        second = copy.deepcopy(data["combinations"][0])
        second["id"] = "W2"
        data["combinations"].append(second)
        data["combinations"][0]["evidence"] = None
        report = screen_eccentric_steel_bolt_group(data)
        self.assertIn("combinations[0].evidence", report["missing_inputs"])
        self.assertEqual(report["centroid_in"], [0, 0])
        self.assertEqual(report["combinations"][0]["bolts"][1]["resultant_lb"], 3000)
        self.assertTrue(all(b["status"] == "not_evaluated" for b in report["combinations"][0]["bolts"]))
        self.assertEqual(report["combinations"][1]["bolts"][1]["status"], "fail")
        del data["evidence"]
        report = screen_eccentric_steel_bolt_group(data)
        self.assertIn("evidence", report["missing_inputs"])
        self.assertTrue(all(b["status"] == "not_evaluated" for c in report["combinations"] for b in c["bolts"]))
        data["evidence"] = "synthetic"
        del data["distribution_evidence"]
        report = screen_eccentric_steel_bolt_group(data)
        self.assertIn("distribution_evidence", report["missing_inputs"])
        self.assertTrue(all(b["status"] == "not_evaluated" for c in report["combinations"] for b in c["bolts"]))
        data["combinations"][1]["evidence"] = ""
        with self.assertRaises(InputError):
            screen_eccentric_steel_bolt_group(data)

    def test_eccentric_bolt_missing_evidence_keeps_forces_but_withholds_checks(self):
        data = eccentric_bolt_data()
        baseline = screen_eccentric_steel_bolt_group(data)
        del data["bolts"][0]["evidence"]
        report = screen_eccentric_steel_bolt_group(data)
        self.assertIn("bolts[0].evidence", report["missing_inputs"])
        self.assertEqual(report["centroid_in"], baseline["centroid_in"])
        for actual, expected in zip(report["combinations"][0]["bolts"], baseline["combinations"][0]["bolts"]):
            self.assertEqual(actual["resultant_lb"], expected["resultant_lb"])
            self.assertEqual(actual["status"], "not_evaluated")
        data["bolts"][0]["evidence"] = "synthetic"
        self.assertEqual(screen_eccentric_steel_bolt_group(data)["combinations"][0]["bolts"][0]["status"], "pass")
        data["bolts"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            screen_eccentric_steel_bolt_group(data)

    def test_equipment_seismic_force_moment_and_invalid_direction(self):
        data = seismic_data()
        case = calculate_equipment_seismic(data)["cases"][0]
        self.assertEqual(case["force_lb"], [4000, 0, 0])
        self.assertEqual(case["moment_lb_ft"], [0, 40000, 0])
        data["cases"][0]["direction"] = [0, 0, 1]
        with self.assertRaisesRegex(InputError, "horizontal unit vector"):
            calculate_equipment_seismic(data)
        data["cases"][0]["direction"] = [1, 0, 0]
        data["cases"][0]["coefficient"] = float("nan")
        with self.assertRaises(InputError):
            calculate_equipment_seismic(data)

    def test_equipment_seismic_missing_inputs_preserve_other_results(self):
        data = seismic_data()
        second = copy.deepcopy(data["cases"][0])
        second.update(id="Y", direction=[0, 1, 0])
        data["cases"].append(second)
        data["cases"][0]["coefficient"] = None
        data["application_point_ft"] = None
        report = calculate_equipment_seismic(data)
        self.assertEqual(report["missing_inputs"], ["application_point_ft", "cases[0].coefficient"])
        self.assertIsNone(report["cases"][0]["force_lb"])
        self.assertEqual(report["cases"][1]["force_lb"], [0, 4000, 0])
        self.assertIsNone(report["cases"][1]["moment_lb_ft"])
        data["cases"][0]["coefficient"] = 0.4
        data["application_point_ft"] = [0, 0, 10]
        data["cases"][0]["direction"] = None
        report = calculate_equipment_seismic(data)
        self.assertEqual(report["cases"][0]["force_magnitude_lb"], 4000)
        self.assertIsNone(report["cases"][0]["force_lb"])
        data["cases"][0]["direction"] = [1, 0, 0]
        report = calculate_equipment_seismic(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["cases"][0]["moment_lb_ft"], [0, 40000, 0])
        data["weight_lb"] = None
        data["cases"][0]["direction"] = [0, 0, 1]
        with self.assertRaises(InputError):
            calculate_equipment_seismic(data)

    def test_asce716_fema_example_and_bounds(self):
        data = seismic_data()
        data["weight_lb"] = 3000
        data["code_basis"] = "ASCE/SEI 7-16"
        data["parameters"] = {"sds": 1.487, "ap": 2.5, "rp": 6, "ip": 1,
                              "z_ft": 1, "h_ft": 1, "evidence": "FEMA P-1051 18.4"}
        data["cases"][0].pop("coefficient")
        result = calculate_asce716_equipment_seismic(data)
        self.assertAlmostEqual(result["cases"][0]["force_lb"][0], 2230.5)
        self.assertAlmostEqual(result["coefficient_check"]["minimum"] * 3000, 1338.3)
        self.assertAlmostEqual(result["coefficient_check"]["maximum"] * 3000, 7137.6)
        data["parameters"].update({"sds": 1, "ap": 1, "rp": 12, "ip": 1, "z_ft": 0})
        self.assertAlmostEqual(calculate_asce716_equipment_seismic(data)["coefficient_check"]["used"], 0.3)
        data["parameters"].update({"ap": 2.5, "rp": 1, "z_ft": 1})
        self.assertAlmostEqual(calculate_asce716_equipment_seismic(data)["coefficient_check"]["used"], 1.6)
        data["parameters"]["z_ft"] = 2
        with self.assertRaisesRegex(InputError, "must not exceed"):
            calculate_asce716_equipment_seismic(data)
        data["parameters"]["z_ft"] = 1
        data["code_basis"] = "ASCE/SEI 7-22"
        with self.assertRaisesRegex(InputError, "must explicitly be"):
            calculate_asce716_equipment_seismic(data)

    def test_asce716_missing_parameters_preserve_known_bounds(self):
        data = seismic_data()
        data["code_basis"] = "ASCE/SEI 7-16"
        data["parameters"] = {"sds": 1, "ap": None, "rp": 6, "ip": 1,
                              "z_ft": 1, "h_ft": 1, "evidence": "synthetic"}
        data["cases"][0].pop("coefficient")
        report = calculate_asce716_equipment_seismic(data)
        self.assertEqual(report["missing_inputs"], ["parameters.ap"])
        self.assertEqual(report["cases"][0]["missing_inputs"], ["parameters.ap"])
        self.assertEqual(report["coefficient_check"]["minimum"], 0.3)
        self.assertEqual(report["coefficient_check"]["maximum"], 1.6)
        self.assertEqual(report["force_bounds_lb"], {"minimum": 3000, "maximum": 16000})
        self.assertIsNone(report["coefficient_check"]["used"])
        self.assertIsNone(report["cases"][0]["force_lb"])
        data["parameters"]["ap"] = 2.5
        data["weight_lb"] = None
        report = calculate_asce716_equipment_seismic(data)
        self.assertIsNotNone(report["coefficient_check"]["used"])
        self.assertEqual(report["force_bounds_lb"], {"minimum": None, "maximum": None})
        self.assertEqual(report["missing_inputs"], ["weight_lb"])
        self.assertIsNone(report["cases"][0]["force_lb"])
        data["weight_lb"] = 10000
        data["parameters"]["sds"] = 0
        report = calculate_asce716_equipment_seismic(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["cases"][0]["force_lb"], [0, 0, 0])
        self.assertEqual(report["force_bounds_lb"], {"minimum": 0, "maximum": 0})
        data["parameters"]["sds"] = None
        data["parameters"]["ap"] = 3
        with self.assertRaises(InputError):
            calculate_asce716_equipment_seismic(data)

    def test_eccentric_bolts_force_moment_and_failures(self):
        data = eccentric_bolt_data()
        result = screen_eccentric_steel_bolt_group(data)
        bolts = result["combinations"][0]["bolts"]
        self.assertEqual([bolt["shear_y_lb"] for bolt in bolts], [1000, 3000])
        self.assertEqual([bolt["status"] for bolt in bolts], ["pass", "fail"])
        self.assertEqual(sum(bolt["shear_y_lb"] for bolt in bolts), 4000)
        self.assertEqual(-bolts[0]["shear_y_lb"] + bolts[1]["shear_y_lb"], 2000)
        data["bolts"].pop()
        with self.assertRaisesRegex(InputError, "no rotational resistance"):
            screen_eccentric_steel_bolt_group(data)
        data["combinations"][0]["moment_lb_in"] = 0
        self.assertEqual(screen_eccentric_steel_bolt_group(data)["combinations"][0]["bolts"][0]["shear_y_lb"], 4000)

    def test_eccentric_bolts_partial_loads_and_capacities(self):
        data = eccentric_bolt_data()
        del data["bolts"][0]["shear_capacity_lb"]
        report = screen_eccentric_steel_bolt_group(data)
        first, second = report["combinations"][0]["bolts"]
        self.assertEqual(report["missing_inputs"], ["bolts[0].shear_capacity_lb"])
        self.assertEqual(first["resultant_lb"], 1000)
        self.assertEqual(first["status"], "not_evaluated")
        self.assertIsNone(first["utilization"])
        self.assertEqual(second["status"], "fail")
        data["bolts"][0]["shear_capacity_lb"] = 2000
        data["combinations"][0]["shear_y_lb"] = None
        report = screen_eccentric_steel_bolt_group(data)
        self.assertEqual(report["missing_inputs"], ["combinations[0].shear_y_lb"])
        self.assertEqual(report["combinations"][0]["bolts"][0]["shear_x_lb"], 0)
        self.assertIsNone(report["combinations"][0]["bolts"][0]["shear_y_lb"])
        self.assertEqual(report["combinations"][0]["bolts"][0]["status"], "not_evaluated")
        data["combinations"][0]["shear_y_lb"] = 4000
        del data["combinations"][0]["moment_lb_in"]
        report = screen_eccentric_steel_bolt_group(data)
        self.assertIsNone(report["combinations"][0]["bolts"][0]["shear_x_lb"])
        self.assertIsNone(report["combinations"][0]["bolts"][0]["shear_y_lb"])
        data["combinations"][0]["moment_lb_in"] = 2000
        report = screen_eccentric_steel_bolt_group(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual([bolt["status"] for bolt in report["combinations"][0]["bolts"]], ["pass", "fail"])
        data["bolts"][0]["shear_capacity_lb"] = -1
        with self.assertRaises(InputError):
            screen_eccentric_steel_bolt_group(data)
        data["bolts"][0]["shear_capacity_lb"] = None
        data["combinations"][0]["moment_lb_in"] = float("nan")
        with self.assertRaises(InputError):
            screen_eccentric_steel_bolt_group(data)
        data = eccentric_bolt_data()
        data["bolts"].pop()
        data["combinations"][0]["moment_lb_in"] = None
        report = screen_eccentric_steel_bolt_group(data)
        self.assertEqual(report["combinations"][0]["bolts"][0]["status"], "not_evaluated")
        data["combinations"][0]["moment_lb_in"] = 1
        with self.assertRaisesRegex(InputError, "no rotational resistance"):
            screen_eccentric_steel_bolt_group(data)

    def test_claim_conflicts_units_and_missing_are_not_resolved(self):
        result = review_structural_source_claims(source_data())
        self.assertEqual([row["comparison"] for row in result["parameters"]],
                         ["different_values", "incomparable_units", "single_source_unverified", "missing"])
        self.assertEqual(result["parameters"][0]["claims"][1]["revision"], "B")
        self.assertIn("does not read", result["limitations"])

    def test_harness_dispatch_and_invalid_input_does_not_write(self):
        class FakeSession:
            def __init__(self, data):
                self.data = data
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        args = {"input_path": "in.yaml", "output_path": "out.json"}
        for name, data in (("check_panel_connections", panel_data()),
                           ("screen_steel_bolt_group", bolt_data()),
                           ("calculate_equipment_seismic", seismic_data()),
                           ("review_structural_source_claims", source_data())):
            session = FakeSession(data)
            message = asyncio.run(Agent(session).run_tool(name, args))
            self.assertIn("Checker status: partial", message)
            self.assertEqual(json.loads(session.writes["out.json"])["status"], "partial")
            session.writes.clear()
            session.data["unexpected"] = True
            message = asyncio.run(Agent(session).run_tool(name, args))
            self.assertIn("error:", message)
            self.assertEqual(session.writes, {})
        data = bolt_data()
        data["bolt_shear_capacity_lb"] = None
        session = FakeSession(data)
        asyncio.run(Agent(session).run_tool("screen_steel_bolt_group", args))
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["missing_inputs"], ["bolt_shear_capacity_lb"])
        self.assertEqual(report["combinations"][0]["per_bolt_shear_lb"], 1000)
        self.assertEqual(report["combinations"][0]["status"], "not_evaluated")
        data = bolt_data()
        data["distribution_evidence"] = None
        session = FakeSession(data)
        asyncio.run(Agent(session).run_tool("screen_steel_bolt_group", args))
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["combinations"][0]["resultant_shear_lb"], 4000)
        self.assertEqual(report["combinations"][0]["status"], "not_evaluated")
        data = eccentric_bolt_data()
        data["bolts"][0]["shear_capacity_lb"] = None
        session = FakeSession(data)
        asyncio.run(Agent(session).run_tool("screen_eccentric_steel_bolt_group", args))
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["missing_inputs"], ["bolts[0].shear_capacity_lb"])
        self.assertEqual(report["combinations"][0]["bolts"][0]["status"], "not_evaluated")
        self.assertEqual(report["combinations"][0]["bolts"][1]["status"], "fail")
        data = seismic_data()
        data["reference_point_ft"] = None
        session = FakeSession(data)
        asyncio.run(Agent(session).run_tool("calculate_equipment_seismic", args))
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["cases"][0]["force_lb"], [4000, 0, 0])
        self.assertIsNone(report["cases"][0]["moment_lb_ft"])
        data = panel_data()
        data["criteria"]["embed_capacity_kip"] = None
        session = FakeSession(data)
        asyncio.run(Agent(session).run_tool("check_panel_connections", args))
        report = json.loads(session.writes["out.json"])
        self.assertEqual(report["load_cases"][0]["embed_group"]["status"], "not_evaluated")
        self.assertEqual(report["load_cases"][0]["base_shear"]["status"], "pass")

    def test_new_calculators_harness_dispatch(self):
        seismic = seismic_data()
        seismic["code_basis"] = "ASCE/SEI 7-16"
        seismic["parameters"] = {"sds": 1.487, "ap": 2.5, "rp": 6, "ip": 1,
                                 "z_ft": 1, "h_ft": 1, "evidence": "synthetic"}
        seismic["cases"][0].pop("coefficient")
        bolts = {
            "connection_id": "C", "evidence": "synthetic",
            "distribution_evidence": "synthetic", "capacity_basis": "ASD",
            "bolts": [{"id": "B", "x_in": 0, "y_in": 0,
                       "shear_capacity_lb": 1000, "evidence": "synthetic"}],
            "combinations": [{"id": "W", "basis": "ASD", "shear_x_lb": 100,
                              "shear_y_lb": 0, "moment_lb_in": 0, "evidence": "synthetic"}],
        }

        class FakeSession:
            def __init__(self, data):
                self.data = data
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        for name, data in (("calculate_asce716_equipment_seismic", seismic),
                           ("screen_eccentric_steel_bolt_group", bolts)):
            session = FakeSession(data)
            message = asyncio.run(Agent(session).run_tool(name, {"input_path": "in", "output_path": "out"}))
            self.assertIn("Checker status: partial", message)
            self.assertEqual(json.loads(session.writes["out"])["status"], "partial")
        seismic["parameters"]["ap"] = None
        session = FakeSession(seismic)
        asyncio.run(Agent(session).run_tool(
            "calculate_asce716_equipment_seismic", {"input_path": "in", "output_path": "out"}))
        report = json.loads(session.writes["out"])
        self.assertEqual(report["missing_inputs"], ["parameters.ap"])
        self.assertAlmostEqual(report["force_bounds_lb"]["minimum"], 0.3 * 1.487 * 10000)
        self.assertAlmostEqual(report["force_bounds_lb"]["maximum"], 1.6 * 1.487 * 10000)
        self.assertIsNone(report["cases"][0]["force_lb"])


if __name__ == "__main__":
    unittest.main()
