"""Tests for explicitly sourced pier stiffness and mesh-node placement."""

import asyncio
import json
import unittest

import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.diaphragms.pier_springs import build_pier_springs
from engineering.structural.diaphragms.semirigid_diaphragm import solve_semirigid_diaphragm
from harness import Agent


def example():
    data = {
        "evidence": "synthetic input", "mesh_path": "mesh.json",
        "deck_height_ft": 28, "elastic_modulus_ksi": 4030,
        "shear_modulus_ksi": 1612, "min_leg_width_ft": 2,
        "walls": [{"id": "S", "axis": "x", "fixed_ft": 0, "start_ft": 0,
                   "end_ft": 20, "evidence": "synthetic wall"}],
        "panels": [{"id": "P", "wall_id": "S", "start_ft": 0, "end_ft": 20,
                    "thickness_in": 8, "openings": [{"start_ft": 4, "end_ft": 6},
                                                    {"start_ft": 7, "end_ft": 10}],
                    "evidence": "synthetic panel"}],
    }
    mesh = {"mesh_size_ft": 5, "cells": [
        {"grid": [i, 0], "g_prime_kip_per_in": 30} for i in range(4)]}
    return data, json.dumps(mesh).encode()


class PierSpringTests(unittest.TestCase):
    def test_leg_stiffness_and_neglected_width(self):
        data, mesh = example()
        report = build_pier_springs(data, mesh)
        self.assertEqual(report["mapping_status"], "mapped")
        self.assertEqual([leg["status"] for leg in report["legs"]],
                         ["mapped", "neglected_below_minimum_width", "mapped"])
        leg = report["legs"][0]
        height, width, thickness = 28 * 12, 4 * 12, 8
        expected = 1 / (height ** 3 / (3 * 4030 * thickness * width ** 3 / 12)
                        + 1.2 * height / (1612 * thickness * width))
        self.assertAlmostEqual(leg["k_kip_per_in"], expected)
        self.assertEqual(report["springs"][0]["node"], (0, 0))
        self.assertEqual(report["springs"][1]["node"], (3, 0))
        self.assertEqual(report["springs"][0]["axis"], "x")

    def test_equal_width_is_included_and_tie_requires_choice(self):
        data, mesh = example()
        data["panels"][0]["openings"] = [{"start_ft": 2, "end_ft": 5},
                                          {"start_ft": 10, "end_ft": 20}]
        report = build_pier_springs(data, mesh)
        self.assertEqual(report["legs"][0]["width_ft"], 2)
        self.assertEqual(report["mapping_status"], "inconclusive_node_ties")
        self.assertIsNone(report["springs"])
        self.assertEqual(report["unresolved_leg_ids"], ["P/leg-2"])
        data["node_choices"] = {"P/leg-2": [1, 0]}
        self.assertEqual(build_pier_springs(data, mesh)["springs"][1]["node"], (1, 0))
        data["node_choices"]["P/leg-2"] = [4, 0]
        with self.assertRaisesRegex(InputError, "must be a nearest"):
            build_pier_springs(data, mesh)

    def test_invalid_openings_and_unknown_choices_fail(self):
        data, mesh = example()
        data["panels"][0]["openings"] = [{"start_ft": 4, "end_ft": 8},
                                          {"start_ft": 7, "end_ft": 10}]
        with self.assertRaisesRegex(InputError, "overlap"):
            build_pier_springs(data, mesh)
        data, mesh = example()
        data["node_choices"] = {"wrong": [0, 0]}
        with self.assertRaisesRegex(InputError, "unknown or neglected"):
            build_pier_springs(data, mesh)

    def test_springs_are_usable_by_solver(self):
        data, mesh = example()
        data["walls"] = [
            {"id": "S", "axis": "x", "fixed_ft": 0, "start_ft": 0, "end_ft": 20, "evidence": "synthetic"},
            {"id": "W", "axis": "y", "fixed_ft": 0, "start_ft": 0, "end_ft": 5, "evidence": "synthetic"},
            {"id": "E", "axis": "y", "fixed_ft": 20, "start_ft": 0, "end_ft": 5, "evidence": "synthetic"},
        ]
        data["panels"] = [
            {"id": ident, "wall_id": wall, "start_ft": 0, "end_ft": end,
             "thickness_in": 8, "openings": [], "evidence": "synthetic"}
            for ident, wall, end in [("P1", "S", 20), ("P2", "W", 5), ("P3", "E", 5)]
        ]
        data["node_choices"] = {"P2/leg-1": [0, 0], "P3/leg-1": [4, 0]}
        springs = build_pier_springs(data, mesh)["springs"]
        model = json.loads(mesh)
        model.update({"evidence": "synthetic", "ea_x_kip_per_ft": 2900, "ea_y_kip_per_ft": 13920,
                      "bars": [], "springs": springs,
                      "load_cases": [{"name": "W", "evidence": "synthetic",
                                      "nodal_loads": [{"node": [2, 1], "x_kips": 1, "y_kips": 2}]}]})
        reactions = solve_semirigid_diaphragm(model)["load_cases"][0]["spring_reactions"]
        self.assertAlmostEqual(sum(r["reaction_kips"] for r in reactions if r["axis"] == "x"), -1)
        self.assertAlmostEqual(sum(r["reaction_kips"] for r in reactions if r["axis"] == "y"), -2)

    def test_harness_dispatch(self):
        data, mesh = example()

        class FakeSession:
            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(data).encode() if path == "input" else mesh

            async def write_file(self, path, value):
                self.output = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "build_diaphragm_pier_springs", {"input_path": "input", "output_path": "out"}))
        self.assertIn("mapping: mapped", message)
        self.assertEqual(len(json.loads(session.output)["springs"]), 2)


if __name__ == "__main__":
    unittest.main()
