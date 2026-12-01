"""Verify the membrane model using the issued criteria's VE-1 benchmark."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.diaphragms.semirigid_diaphragm import solve_semirigid_diaphragm
from harness import Agent


def verification_example():
    cells = [{"grid": [i, j], "g_prime_kip_per_in": 30} for j in range(12) for i in range(20)]
    bars = []
    for j in (0, 12):
        for i in range(20):
            bars.append({"id": f"H{j}-{i}", "start": [i, j], "end": [i + 1, j],
                         "area_in2": 3, "elastic_modulus_ksi": 29000})
    for i in (0, 20):
        for j in range(12):
            bars.append({"id": f"V{i}-{j}", "start": [i, j], "end": [i, j + 1],
                         "area_in2": 3, "elastic_modulus_ksi": 29000})
    springs = []
    for j in (0, 12):
        for i in (2, 8, 12, 18):
            springs.append({"id": f"X-{i}-{j}", "node": [i, j], "axis": "x", "k_kip_per_in": 500})
    for i in (0, 20):
        for j in (3, 9):
            springs.append({"id": f"Y-{i}-{j}", "node": [i, j], "axis": "y", "k_kip_per_in": 500})
    loads = []
    for j, pressure in ((0, 0.5), (12, -0.3)):
        for i in range(21):
            loads.append({"node": [i, j], "x_kips": 0,
                          "y_kips": pressure * 5 * (0.5 if i in (0, 20) else 1)})
    return {"evidence": "EOR-NDDC-A2-S01 Rev 2, section 9.8 VE-1",
            "mesh_size_ft": 5, "ea_x_kip_per_ft": 2900, "ea_y_kip_per_ft": 13920,
            "cells": cells, "bars": bars, "springs": springs,
            "load_cases": [{"name": "VE-1", "evidence": "section 9.8; strength level",
                            "nodal_loads": loads}]}


class SemirigidDiaphragmTests(unittest.TestCase):
    def test_published_verification_example(self):
        report = solve_semirigid_diaphragm(verification_example())
        self.assertEqual((report["element_count"], report["node_count"]), (240, 273))
        case = report["load_cases"][0]
        self.assertAlmostEqual(max(abs(c["unit_shear_plf"]) for c in case["cell_unit_shears"]), 185.2, delta=0.1)
        self.assertAlmostEqual(max(abs(b["axial_force_kips"]) for b in case["bar_axial_forces"]), 2.57, delta=0.01)
        self.assertAlmostEqual(max(abs(n["y_in"]) for n in case["nodal_displacements"]), 0.1669, delta=0.0001)
        for x in (0, 20):
            reaction = sum(s["reaction_kips"] for s in case["spring_reactions"]
                           if s["axis"] == "y" and s["node"][0] == x)
            self.assertAlmostEqual(reaction, -10, delta=0.01)
        self.assertLess(case["max_equation_residual_kips"], 1e-8)

    def test_linearity_and_independent_cases(self):
        data = verification_example()
        second = copy.deepcopy(data["load_cases"][0])
        second["name"] = "reverse"
        for load in second["nodal_loads"]:
            load["y_kips"] *= -2
        data["load_cases"].append(second)
        first, reverse = solve_semirigid_diaphragm(data)["load_cases"]
        for a, b in zip(first["cell_unit_shears"], reverse["cell_unit_shears"]):
            self.assertAlmostEqual(b["unit_shear_plf"], -2 * a["unit_shear_plf"], delta=1e-8)

    def test_bar_force_sign_does_not_depend_on_endpoint_order(self):
        data = verification_example()
        original = solve_semirigid_diaphragm(data)["load_cases"][0]["bar_axial_forces"]
        for bar in data["bars"]:
            bar["start"], bar["end"] = bar["end"], bar["start"]
        reversed_bars = solve_semirigid_diaphragm(data)["load_cases"][0]["bar_axial_forces"]
        for before, after in zip(original, reversed_bars):
            self.assertAlmostEqual(before["axial_force_kips"], after["axial_force_kips"], delta=1e-9)

    def test_invalid_supports_and_nodes_are_rejected(self):
        data = verification_example()
        data["springs"] = data["springs"][:1]
        with self.assertRaisesRegex(InputError, "translations and in-plane rotation"):
            solve_semirigid_diaphragm(data)
        data = verification_example()
        data["load_cases"][0]["nodal_loads"][0]["node"] = [999, 999]
        with self.assertRaisesRegex(InputError, "not a mesh node"):
            solve_semirigid_diaphragm(data)
        data = verification_example()
        data["cells"].append(data["cells"][0])
        with self.assertRaisesRegex(InputError, "duplicate cell"):
            solve_semirigid_diaphragm(data)

    def test_harness_dispatch(self):
        class FakeSession:
            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(verification_example()).encode()

            async def write_file(self, path, value):
                self.output = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "solve_semirigid_diaphragm", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.output)["element_count"], 240)


if __name__ == "__main__":
    unittest.main()
