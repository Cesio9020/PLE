"""Independent examples for the issued fault and photometric methods."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.specifications.photometric import (
    _ies, _intensity, calculate_photometric_project, calculate_photometric_room,
)
from engineering.electrical.specifications.short_circuit import calculate_short_circuit
from harness import Agent


def photometry(horizontal=(0,), intensities=None):
    intensities = intensities or [100] * len(horizontal)
    vertical = list(range(0, 91, 5))
    values = [1, 2000, 1, 19, len(horizontal), 1, 2, 1, 1, 0, 1, 1, 20]
    values += vertical + list(horizontal)
    values += [value for intensity in intensities for value in [intensity] * 19]
    return ("IESNA:LM-63-2002\nTILT=NONE\n" + " ".join(map(str, values))).encode()


def room():
    return {"photometric_path": "test.ies", "photometric_evidence": "test", "basis_evidence": "test",
            "room_id": "R1", "room_evidence": "test", "origin_ft": [0, 0], "width_ft": 1,
            "depth_ft": 1, "ceiling_height_ft": 12.5, "mounting_height_ft": 12.5,
            "reflectances": {"ceiling": 0, "wall": 0, "floor": 0, "evidence": "test"},
            "light_loss_factor": 1, "input_watts": 20, "watts_evidence": "test",
            "method": {"work_plane_height_ft": 2.5, "grid_spacing_ft": 1, "grid_offset_ft": 0.5,
                       "interreflection": "average_reflectance", "evidence": "test"},
            "layout": {"mode": "model", "positions_ft": [[0.5, 0.5]], "evidence": "test"}}


MARGIN = {"target_margin": {"average_fraction": 0.1, "uniformity_fraction": 0.1, "evidence": "test"}}


def faults():
    rating = [2, 5, 10]
    return {"basis_evidence": "test",
            "motor_contribution": {"fla_multiplier": 4, "voltages_v": [480], "evidence": "test"},
            "source": {"voltage_v": 480, "fault_mva": 1, "x_r": 0, "evidence": "test"},
            "buses": [
                {"id": "A", "upstream": None, "voltage_v": 480, "motor_fla_a": 10, "elements": [],
                 "minimum_rating_ka": 0, "standard_ratings_ka": rating, "evidence": "test"},
                {"id": "B", "upstream": "A", "voltage_v": 480, "motor_fla_a": 20,
                 "elements": [{"kind": "cable", "length_ft": 100, "sets": 2, "r_ohm_per_1000ft": 0.1,
                               "x_ohm_per_1000ft": 0.2, "evidence": "test"}],
                 "minimum_rating_ka": 5, "standard_ratings_ka": rating, "evidence": "test"},
                {"id": "C", "upstream": "B", "voltage_v": 208, "motor_fla_a": 0,
                 "elements": [{"kind": "transformer", "primary_v": 480, "secondary_v": 208, "kva": 45,
                               "impedance_pct": 3.6, "x_r": 1.5, "evidence": "test"}],
                 "minimum_rating_ka": 0, "standard_ratings_ka": rating, "evidence": "test"},
            ]}


class SpecificationCalculationTests(unittest.TestCase):
    def test_radial_fault_referral_parallel_sets_and_motors(self):
        result = calculate_short_circuit(faults())
        buses = {row["bus"]: row for row in result["buses"]}
        self.assertAlmostEqual(buses["A"]["utility_fault_ka"], 1_000_000 / (math.sqrt(3) * 480 * 1000))
        self.assertAlmostEqual(buses["A"]["motor_contribution_ka"], 0.12)
        self.assertAlmostEqual(buses["B"]["motor_contribution_ka"], 0.08)
        self.assertAlmostEqual(buses["B"]["equivalent_r_ohm"], 0.2304 + 0.005)
        self.assertAlmostEqual(buses["B"]["equivalent_x_ohm"], 0.01)
        transformer_z = 0.036 * 208 ** 2 / 45000
        expected = complex(0.2354, 0.01) * (208 / 480) ** 2 + complex(
            transformer_z / math.sqrt(3.25), 1.5 * transformer_z / math.sqrt(3.25))
        self.assertAlmostEqual(buses["C"]["utility_fault_ka"], 208 / (math.sqrt(3) * abs(expected) * 1000))
        self.assertEqual(buses["B"]["specified_rating_ka"], 5)
        self.assertEqual(buses["C"]["motor_contribution_ka"], 0)

    def test_network_cycles_and_no_adequate_rating(self):
        data = faults()
        data["buses"][0]["upstream"] = "B"
        with self.assertRaisesRegex(InputError, "cycle"):
            calculate_short_circuit(data)
        data = faults()
        data["buses"][0]["standard_ratings_ka"] = [0.1]
        result = calculate_short_circuit(data)
        self.assertIsNone(result["buses"][0]["specified_rating_ka"])
        self.assertTrue(result["issues"])

    def test_missing_motor_and_rating_do_not_block_independent_buses(self):
        data = faults()
        del data["buses"][1]["motor_fla_a"]
        data["buses"][2]["standard_ratings_ka"] = None
        report = calculate_short_circuit(data)
        buses = {row["bus"]: row for row in report["buses"]}
        self.assertEqual(report["missing_inputs"], [
            {"bus": "B", "field": "motor_fla_a"}, {"bus": "C", "field": "standard_ratings_ka"},
        ])
        self.assertEqual(buses["A"]["missing_motor_buses"], ["B"])
        self.assertAlmostEqual(buses["A"]["known_motor_contribution_ka"], 0.04)
        self.assertGreater(buses["A"]["utility_fault_ka"], 0)
        self.assertIsNone(buses["A"]["available_fault_ka"])
        self.assertEqual(buses["A"]["rating_status"], "not_evaluated")
        self.assertEqual(buses["C"]["missing_motor_buses"], [])
        self.assertGreater(buses["C"]["available_fault_ka"], 0)
        self.assertEqual(buses["C"]["rating_status"], "not_evaluated")
        data["buses"][1]["motor_fla_a"] = 20
        data["buses"][2]["standard_ratings_ka"] = [2, 5, 10]
        report = calculate_short_circuit(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["buses"][1]["specified_rating_ka"], 5)
        data["buses"][1]["motor_fla_a"] = -1
        with self.assertRaises(InputError):
            calculate_short_circuit(data)

    def test_fault_harness_reports_unknown_motor(self):
        class FakeSession:
            workdir = "/filesystem"

            def __init__(self):
                data = faults()
                data["buses"][1]["motor_fla_a"] = None
                self.data = yaml.safe_dump(data).encode()
                self.output = ""

            async def read_file(self, _path):
                return self.data

            async def write_file(self, _path, value):
                self.output = value
                return len(value)

            async def log(self, _value):
                pass

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool("calculate_short_circuit",
                            {"input_path": "calc.yaml", "output_path": "result.json"}))
        self.assertIn("Wrote", result)
        report = json.loads(session.output)
        self.assertEqual(report["buses"][0]["missing_motor_buses"], ["B"])
        self.assertIsNone(report["buses"][0]["available_fault_ka"])

    def test_motor_rule_and_prefault_voltage_come_from_the_input(self):
        data = faults()
        data["buses"][2]["motor_fla_a"] = 50
        baseline = calculate_short_circuit(data)
        self.assertEqual(baseline["buses"][2]["motor_contribution_ka"], 0)
        self.assertTrue(any(issue.startswith("C: motor load at 208 V is neglected") for issue in baseline["issues"]))
        data["motor_contribution"].update(fla_multiplier=6, voltages_v=[208, 480])
        data["prefault_voltage_pu"] = 1.05
        report = calculate_short_circuit(data)
        self.assertEqual([round(row["motor_contribution_ka"], 9) for row in report["buses"]], [0.18, 0.12, 0.3])
        for before, after in zip(baseline["buses"], report["buses"]):
            self.assertAlmostEqual(after["utility_fault_ka"], 1.05 * before["utility_fault_ka"])

    def test_missing_motor_rule_withholds_only_totals_with_motor_load(self):
        data = faults()
        del data["motor_contribution"]
        report = calculate_short_circuit(data)
        self.assertEqual(report["missing_inputs"], [{"bus": "all", "field": "motor_contribution"}])
        self.assertEqual([row["available_fault_ka"] is None for row in report["buses"]], [True, True, False])
        self.assertEqual(report["buses"][0]["rating_status"], "not_evaluated")
        self.assertGreater(report["buses"][0]["utility_fault_ka"], 0)

    def test_photometric_method_comes_from_the_input(self):
        data = room()
        data.update(width_ft=4, depth_ft=2)
        data["layout"]["positions_ft"] = [[2, 1]]
        data["reflectances"].update(ceiling=0.5, wall=0.5, floor=0.5)
        data["method"].update(work_plane_height_ft=0, grid_spacing_ft=2, grid_offset_ft=1, interreflection="none")
        result = calculate_photometric_room(data, photometry())
        self.assertEqual(result["grid_points"], 2)
        self.assertEqual(result["interreflected_fc"], 0)
        self.assertAlmostEqual(result["avg_maintained_fc"], 100 * 12.5 / (1 + 12.5 ** 2) ** 1.5)
        del data["method"]
        with self.assertRaisesRegex(InputError, "method"):
            calculate_photometric_room(data, photometry())
        project = {**MARGIN, "method": room()["method"], "rooms": [{"calculation": data}], "inventory_evidence": "test"}
        report = calculate_photometric_project(project, {"test.ies": photometry()})
        self.assertEqual(report["rooms"][0]["grid_points"], 8)

    def test_luminaire_axis_rotates_the_distribution(self):
        data = room()
        data.update(width_ft=20)
        data["layout"]["positions_ft"] = [[0, 0.5]]
        source = photometry((0, 90), [100, 200])
        along = calculate_photometric_room(data, source)["direct_average_fc"]
        data["method"]["luminaire_axis_deg"] = 90
        self.assertAlmostEqual(calculate_photometric_room(data, source)["direct_average_fc"], 2 * along)

    def test_unknown_target_margin_is_inconclusive_only_when_the_target_is_missed(self):
        def average_ok(target, **margin):
            project = {"rooms": [{"calculation": room(), "minimum_average_fc": target, "max_uniformity": 1,
                                  "criteria_evidence": "test"}], "inventory_evidence": "test", **margin}
            report = calculate_photometric_project(project, {"test.ies": photometry()})
            self.assertEqual("target_margin" in report["missing_inputs"], not margin)
            return report["rooms"][0]["average_within_margin"]

        zero = {"target_margin": {"average_fraction": 0, "uniformity_fraction": 0, "evidence": "test"}}
        self.assertTrue(average_ok(0.9))
        self.assertIsNone(average_ok(1.05))
        self.assertTrue(average_ok(1.05, **MARGIN))
        self.assertFalse(average_ok(1.05, **zero))

    def test_reads_other_lm63_versions_angles_and_symmetry(self):
        def file(version, vertical, planes, second_factor=1):
            values = [1, 2000, 1, len(vertical), len(planes), 1, 2, 1, 1, 0, 1, second_factor, 20]
            values += list(vertical) + list(planes)
            values += [value for intensity in planes.values() for value in [intensity] * len(vertical)]
            return (version + "\nTILT=NONE\n" + " ".join(map(str, values))).encode()

        bilateral = _ies(file("IESNA:LM-63-1995", range(0, 91, 10), {0: 100, 90: 200, 180: 300}))
        self.assertAlmostEqual(_intensity(bilateral, 25, 180), 300)
        self.assertAlmostEqual(_intensity(bilateral, 25, -45), 150)
        full = _ies(file("IES:LM-63-2019", (0, 45, 90, 180), {0: 100, 180: 300, 360: 100}, 1.00001))
        self.assertAlmostEqual(_intensity(full, 60, 270), 200)
        self.assertAlmostEqual(full["flux_lumens"], 4 * math.pi * 200)
        with self.assertRaisesRegex(InputError, "LM-63"):
            _ies(file("IESNA91", range(0, 91, 10), {0: 100}))

    def test_zonal_flux_direct_and_bilinear_interpolation(self):
        data = _ies(photometry((0, 90), [100, 200]))
        self.assertAlmostEqual(data["flux_lumens"], 2 * math.pi * 150)
        self.assertAlmostEqual(_intensity(data, 25, 45), 150)
        self.assertEqual(_intensity(data, 90, 45), 0)
        result = calculate_photometric_room(room(), photometry())
        self.assertAlmostEqual(result["flux_per_luminaire_lm"], 200 * math.pi)
        self.assertAlmostEqual(result["avg_maintained_fc"], 1)
        self.assertAlmostEqual(result["min_fc"], 1)
        self.assertAlmostEqual(result["uniformity"], 1)
        self.assertEqual(result["lpd_w_ft2"], 20)
        self.assertEqual(result["grid_points"], 1)

    def test_interreflected_flux_and_candela_multiplier(self):
        data = room()
        data["reflectances"].update({"ceiling": 0.5, "wall": 0.5, "floor": 0.5})
        source = photometry().replace(b"1 2000 1 19", b"1 2000 2 19")
        result = calculate_photometric_room(data, source)
        expected_indirect = (400 * math.pi - 2) / 52
        self.assertAlmostEqual(result["flux_per_luminaire_lm"], 400 * math.pi)
        self.assertAlmostEqual(result["direct_average_fc"], 2)
        self.assertAlmostEqual(result["interreflected_fc"], expected_indirect)
        self.assertAlmostEqual(result["min_fc"], 2 + expected_indirect)

    def test_revised_layout_and_project_margin(self):
        data = room()
        data["width_ft"] = 4
        data["depth_ft"] = 2
        data["layout"] = {"mode": "revised", "quantity": 3, "evidence": "test"}
        result = calculate_photometric_room(data, photometry())
        self.assertEqual(result["positions_ft"], [(1, 0.5), (3, 0.5), (1, 1.5)])
        self.assertEqual(result["grid_points"], 8)
        data["width_ft"] = 4 - 1e-12
        self.assertEqual(calculate_photometric_room(data, photometry())["grid_points"], 8)
        project = {"rooms": [{"calculation": room(), "minimum_average_fc": 1.1, "max_uniformity": 1,
                              "criteria_evidence": "test"}], "inventory_evidence": "test",
                   "inventory_complete": False, "building_lpd_limit_w_ft2": 1,
                   "building_limit_evidence": "test"}
        report = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertTrue(report["rooms"][0]["average_within_margin"])
        self.assertEqual(report["building_lpd_comparison"], "inconclusive")
        project["inventory_complete"] = True
        self.assertEqual(calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
                         ["building_lpd_comparison"], "inconclusive")
        project["additional_loads"] = []
        self.assertEqual(calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
                         ["building_lpd_comparison"], "exceeds_limit")

    def test_project_additional_connected_loads(self):
        project = {"rooms": [{"calculation": room(), "minimum_average_fc": 1, "max_uniformity": 1,
                              "criteria_evidence": "test"}], "inventory_evidence": "test",
                   "inventory_complete": True, "building_lpd_limit_w_ft2": 25,
                   "building_limit_evidence": "test",
                   "additional_loads": [{"id": "exit signs", "quantity": 3, "input_watts": 2, "evidence": "test"}]}
        result = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertEqual(result["room_watts"], 20)
        self.assertEqual(result["additional_watts"], 6)
        self.assertEqual(result["building_lpd_comparison"], "exceeds_limit")
        project["additional_loads"].append(project["additional_loads"][0])
        with self.assertRaisesRegex(InputError, "duplicate additional load"):
            calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})

    def test_missing_power_and_targets_preserve_illumination_without_lpd_pass(self):
        data = room()
        del data["input_watts"]
        report = calculate_photometric_room(data, photometry())
        self.assertAlmostEqual(report["avg_maintained_fc"], 1)
        self.assertEqual(report["missing_inputs"], ["input_watts"])
        self.assertIsNone(report["lpd_w_ft2"])
        self.assertEqual(report["photometry_watts_comparison"], "not_evaluated_missing_input")
        project = {
            "rooms": [{"calculation": data, "minimum_average_fc": None, "max_uniformity": 1,
                       "criteria_evidence": "test"}],
            "inventory_evidence": "test", "inventory_complete": True,
            "building_lpd_limit_w_ft2": 25, "building_limit_evidence": "test",
            "additional_loads": [{"id": "exit", "quantity": 1, "input_watts": None, "evidence": "test"}],
        }
        report = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertAlmostEqual(report["rooms"][0]["avg_maintained_fc"], 1)
        self.assertIsNone(report["rooms"][0]["average_within_margin"])
        self.assertTrue(report["rooms"][0]["uniformity_within_margin"])
        self.assertIsNone(report["room_watts"])
        self.assertIsNone(report["additional_watts"])
        self.assertIsNone(report["building_lpd_w_ft2"])
        self.assertEqual(report["building_lpd_comparison"], "inconclusive")
        self.assertIn("additional_loads[exit].input_watts", report["missing_inputs"])
        data["input_watts"] = 20
        project["rooms"][0]["minimum_average_fc"] = 1
        project["additional_loads"][0]["input_watts"] = 2
        report = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["building_lpd_w_ft2"], 22)
        self.assertEqual(report["building_lpd_comparison"], "within_limit")
        project["additional_loads"] = None
        report = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertIsNone(report["additional_watts"])
        self.assertIsNone(report["building_lpd_w_ft2"])
        self.assertIn("additional_loads", report["missing_inputs"])
        data["input_watts"] = -1
        with self.assertRaises(InputError):
            calculate_photometric_room(data, photometry())

    def test_missing_watt_evidence_retains_room_illumination_and_conditional_lpd(self):
        data = room()
        del data["watts_evidence"]
        report = calculate_photometric_room(data, photometry())
        self.assertAlmostEqual(report["avg_maintained_fc"], 1)
        self.assertEqual(report["lpd_w_ft2"], 20)
        self.assertEqual(report["missing_inputs"], ["watts_evidence"])
        self.assertEqual(report["photometry_watts_comparison"], "not_evaluated_missing_evidence")
        data["watts_evidence"] = None
        self.assertEqual(calculate_photometric_room(data, photometry())["missing_inputs"], ["watts_evidence"])
        project = {
            "rooms": [{"calculation": data, "minimum_average_fc": 1, "max_uniformity": 1,
                       "criteria_evidence": "test"}],
            "inventory_evidence": "test", "inventory_complete": True,
            "building_lpd_limit_w_ft2": 25, "building_limit_evidence": "test", "additional_loads": [],
        }
        report = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertEqual(report["building_lpd_w_ft2"], 20)
        self.assertEqual(report["building_lpd_comparison"], "inconclusive")
        self.assertIn("rooms[R1].calculation.watts_evidence", report["missing_inputs"])
        data["watts_evidence"] = "test"
        self.assertEqual(calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
                         ["building_lpd_comparison"], "within_limit")
        data["watts_evidence"] = ""
        with self.assertRaises(InputError):
            calculate_photometric_room(data, photometry())

    def test_missing_project_criteria_evidence_does_not_block_independent_calculations(self):
        project = {
            "rooms": [{"calculation": room(), "minimum_average_fc": 1, "max_uniformity": 1}],
            "inventory_evidence": "test", "inventory_complete": True,
            "building_lpd_limit_w_ft2": 25, "building_limit_evidence": None, "additional_loads": [],
        }
        report = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertEqual(report["missing_inputs"], ["building_limit_evidence", "rooms[R1].criteria_evidence"])
        self.assertAlmostEqual(report["rooms"][0]["avg_maintained_fc"], 1)
        self.assertIsNone(report["rooms"][0]["average_within_margin"])
        self.assertIsNone(report["rooms"][0]["uniformity_within_margin"])
        self.assertEqual(report["building_lpd_w_ft2"], 20)
        self.assertEqual(report["building_lpd_comparison"], "inconclusive")
        project["building_limit_evidence"] = "test"
        report = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertEqual(report["building_lpd_comparison"], "within_limit")
        self.assertIsNone(report["rooms"][0]["average_within_margin"])
        project["rooms"][0]["criteria_evidence"] = "test"
        self.assertTrue(calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
                        ["rooms"][0]["average_within_margin"])
        project["rooms"][0]["criteria_evidence"] = ""
        with self.assertRaises(InputError):
            calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        project["rooms"][0]["criteria_evidence"] = None
        project["building_limit_evidence"] = ""
        with self.assertRaises(InputError):
            calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})

    def test_changed_watts_require_photometry_reconciliation(self):
        data = room()
        data["input_watts"] = 19
        result = calculate_photometric_room(data, photometry())
        self.assertEqual(result["photometry_watts_comparison"], "differs")
        self.assertEqual(result["lpd_w_ft2"], 19)
        self.assertTrue(any("verify" in issue for issue in result["issues"]))
        project = {"rooms": [{"calculation": data, "minimum_average_fc": 1, "max_uniformity": 1,
                              "criteria_evidence": "test"}], "inventory_evidence": "test",
                   "inventory_complete": True, "building_lpd_limit_w_ft2": 25,
                   "building_limit_evidence": "test", "additional_loads": []}
        report = calculate_photometric_project({**MARGIN, **project}, {"test.ies": photometry()})
        self.assertEqual(report["building_lpd_w_ft2"], 19)
        self.assertEqual(report["building_lpd_comparison"], "inconclusive")

    def test_unreported_ies_watts_are_not_treated_as_a_match(self):
        source = photometry().replace(b"1 1 20 0 5", b"1 1 0 0 5")
        result = calculate_photometric_room(room(), source)
        self.assertEqual(result["photometry_watts_comparison"], "not_reported")
        self.assertTrue(result["issues"])

    def test_reject_unsupported_photometry(self):
        with self.assertRaisesRegex(InputError, "TILT=NONE"):
            calculate_photometric_room(room(), photometry().replace(b"TILT=NONE", b"TILT=INCLUDE"))
        with self.assertRaisesRegex(InputError, "numeric data"):
            calculate_photometric_room(room(), photometry() + b" 3")

    def test_harness_dispatch(self):
        class FakeSession:
            workdir = "/filesystem"
            files = {"calc.yaml": yaml.safe_dump(room()).encode(), "test.ies": photometry()}

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, value):
                self.output = value
                return len(value)

            async def log(self, value):
                pass

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool("calculate_photometric_room",
                            {"input_path": "calc.yaml", "output_path": "result.json"}))
        self.assertIn("Wrote", result)
        self.assertIn("avg_maintained_fc", session.output)
        incomplete = room()
        incomplete["input_watts"] = None
        session.files["calc.yaml"] = yaml.safe_dump(incomplete).encode()
        result = asyncio.run(Agent(session).run_tool("calculate_photometric_room",
                            {"input_path": "calc.yaml", "output_path": "result.json"}))
        self.assertIn("Wrote", result)
        self.assertEqual(json.loads(session.output)["missing_inputs"], ["input_watts"])
        project = {
            "rooms": [{"calculation": incomplete, "minimum_average_fc": 1, "max_uniformity": 1,
                       "criteria_evidence": "test"}],
            "inventory_evidence": "test", "inventory_complete": True,
            "building_lpd_limit_w_ft2": 25, "building_limit_evidence": "test", "additional_loads": [],
        }
        session.files["project.yaml"] = yaml.safe_dump(project).encode()
        result = asyncio.run(Agent(session).run_tool("calculate_photometric_project",
                            {"input_path": "project.yaml", "output_path": "result.json"}))
        self.assertIn("Wrote", result)
        self.assertEqual(json.loads(session.output)["building_lpd_comparison"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
