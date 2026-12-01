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

    def test_eccentric_bolts_force_moment_and_failures(self):
        data = {
            "connection_id": "C2", "evidence": "synthetic",
            "distribution_evidence": "synthetic rigid equal stiffness", "capacity_basis": "ASD",
            "bolts": [
                {"id": "A", "x_in": -1, "y_in": 0, "shear_capacity_lb": 2000, "evidence": "synthetic"},
                {"id": "B", "x_in": 1, "y_in": 0, "shear_capacity_lb": 2000, "evidence": "synthetic"},
            ],
            "combinations": [{"id": "W", "basis": "ASD", "shear_x_lb": 0,
                              "shear_y_lb": 4000, "moment_lb_in": 2000, "evidence": "synthetic"}],
        }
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


if __name__ == "__main__":
    unittest.main()
