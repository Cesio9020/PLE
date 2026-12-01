"""Tests for wind pressure, panel lever action and nodal distribution."""

import asyncio
import copy
import hashlib
import json
import unittest

import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.diaphragms.semirigid_diaphragm import solve_semirigid_diaphragm
from engineering.structural.diaphragms.wind_loads import calculate_wind_nodal_loads
from harness import Agent


COEFFICIENTS = b"patch_id,azimuth_deg,cp\nS1-B1,0,10\nS1-B2,0,10\nS1-P,0,2\n"


def example():
    return {
        "evidence": "synthetic input", "coefficient_path": "coefficients.csv",
        "velocity": {"wind_speed_mph": 1, "kzt": 1, "kd": 1, "ground_elevation_ft": 0,
                     "mean_roof_height_ft": 20, "pressure_constant": 1, "kz_coefficient": 1,
                     "kz_reference_height_ft": 100, "kz_exponent": 1, "minimum_height_ft": 100,
                     "elevation_coefficient": 0, "evidence": "synthetic velocity equation"},
        "deck_height_ft": 20,
        "bands": [{"id": "B1", "bottom_ft": 0, "top_ft": 10},
                  {"id": "B2", "bottom_ft": 10, "top_ft": 20}],
        "walls": [{"id": "S", "axis": "x", "fixed_ft": 0, "start_ft": 0, "end_ft": 10,
                   "inward_sign": 1, "evidence": "synthetic wall"}],
        "panels": [{"id": "S1", "wall_id": "S", "start_ft": 0, "end_ft": 10,
                    "top_ft": 30, "evidence": "synthetic panel"}],
        "cases": [{"name": "W", "azimuth_deg": 0, "wind_factor": 1, "case_factor": 1,
                   "evidence": "synthetic case"}],
        "mesh": {"mesh_size_ft": 5, "cells": [[0, 0], [1, 0]]},
    }


class WindLoadsTests(unittest.TestCase):
    def test_patch_lever_action_and_consistent_nodal_loads(self):
        result = calculate_wind_nodal_loads(example(), COEFFICIENTS)
        case = result["load_cases"][0]
        self.assertEqual(result["coefficient_source"]["sha256"], hashlib.sha256(COEFFICIENTS).hexdigest())
        self.assertEqual(result["roof_velocity_pressure_psf"], 1)
        self.assertEqual([p["roof_force_lb"] for p in case["patches"]], [250, 750, 250])
        self.assertEqual([p["base_force_lb"] for p in case["patches"]], [750, 250, -50])
        self.assertEqual([p["y_kips"] for p in case["nodal_loads"]], [0.3125, 0.625, 0.3125])
        self.assertEqual(case["panels"][0]["roof_line_load_plf"], 125)

    def test_torsion_preserves_net_force_and_applies_required_moment(self):
        data = example()
        data["cases"][0].update({"wind_factor": 0.6, "case_factor": 0.75,
                                 "torsion": {"wind_axis": "y", "eccentricity_fraction": 0.15,
                                             "perpendicular_width_ft": 10, "evidence": "synthetic torsion"}})
        case = calculate_wind_nodal_loads(data, COEFFICIENTS)["load_cases"][0]
        loads = case["nodal_loads"]
        self.assertAlmostEqual(sum(load["x_kips"] for load in loads), 0)
        self.assertAlmostEqual(sum(load["y_kips"] for load in loads), 0.5625)
        cx, cy = case["torsion"]["mesh_area_centroid_ft"]
        total_moment = sum((p["node"][0] * 5 - cx) * p["y_kips"]
                           - (p["node"][1] * 5 - cy) * p["x_kips"] for p in loads)
        self.assertAlmostEqual(total_moment, 0.15 * 10 * 0.5625)
        self.assertAlmostEqual(case["torsion"]["moment_kip_ft"], total_moment)

    def test_partial_panels_use_consistent_hat_function_weights(self):
        data = example()
        data["panels"][0]["start_ft"] = 2
        data["panels"][0]["end_ft"] = 8
        data["walls"][0]["inward_sign"] = -1
        loads = calculate_wind_nodal_loads(data, COEFFICIENTS)["load_cases"][0]["nodal_loads"]
        for load, expected in zip(loads, [-0.1125, -0.525, -0.1125]):
            self.assertAlmostEqual(load["y_kips"], expected)

    def test_generated_nodal_loads_are_accepted_by_membrane_solver(self):
        case = calculate_wind_nodal_loads(example(), COEFFICIENTS)["load_cases"][0]
        model = {"evidence": "synthetic model", "mesh_size_ft": 5, "ea_x_kip_per_ft": 2900,
                 "ea_y_kip_per_ft": 13920,
                 "cells": [{"grid": p, "g_prime_kip_per_in": 30} for p in [[0, 0], [1, 0]]],
                 "bars": [], "springs": [{"id": "x", "node": [0, 0], "axis": "x", "k_kip_per_in": 500},
                                         {"id": "y1", "node": [0, 0], "axis": "y", "k_kip_per_in": 500},
                                         {"id": "y2", "node": [2, 0], "axis": "y", "k_kip_per_in": 500}],
                 "load_cases": [{"name": case["name"], "evidence": "synthetic", "nodal_loads": case["nodal_loads"]}]}
        result = solve_semirigid_diaphragm(model)["load_cases"][0]
        y_reaction = sum(s["reaction_kips"] for s in result["spring_reactions"] if s["axis"] == "y")
        self.assertAlmostEqual(y_reaction, -1.25)

    def test_missing_coefficients_invalid_geometry_and_mesh_are_rejected(self):
        with self.assertRaisesRegex(InputError, "missing coefficient"):
            calculate_wind_nodal_loads(example(), b"patch_id,azimuth_deg,cp\nS1-B1,0,10\n")
        with self.assertRaisesRegex(InputError, "duplicate coefficient"):
            calculate_wind_nodal_loads(example(), COEFFICIENTS + b"S1-B1,0,10\n")
        data = example()
        data["bands"][1]["bottom_ft"] = 11
        with self.assertRaisesRegex(InputError, "continuously cover"):
            calculate_wind_nodal_loads(data, COEFFICIENTS)
        data = example()
        data["mesh"]["cells"].pop()
        with self.assertRaisesRegex(InputError, "does not fully cover"):
            calculate_wind_nodal_loads(data, COEFFICIENTS)
        data = example()
        duplicate = copy.deepcopy(data["panels"][0])
        duplicate["id"] = "S2"
        data["panels"].append(duplicate)
        with self.assertRaisesRegex(InputError, "overlap"):
            calculate_wind_nodal_loads(data, COEFFICIENTS)

    def test_harness_dispatch(self):
        class FakeSession:
            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(example()).encode() if path == "input" else COEFFICIENTS

            async def write_file(self, path, value):
                self.output = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "generate_wind_nodal_loads", {"input_path": "input", "output_path": "output"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.output)["load_cases"][0]["panels"][0]["roof_line_load_plf"], 125)


if __name__ == "__main__":
    unittest.main()
