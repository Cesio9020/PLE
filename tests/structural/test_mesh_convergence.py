"""Tests for comparing a selected line reaction between mesh levels."""

import asyncio
import json
import unittest

import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.diaphragms.mesh_convergence import compare_mesh_reactions
from harness import Agent


def report(mesh, reaction, axis="y"):
    return json.dumps({"status": "partial", "mesh_size_ft": mesh, "load_cases": [
        {"name": "W01", "spring_reactions": [{"id": "p1", "axis": axis, "reaction_kips": reaction / 2},
                                               {"id": "p2", "axis": axis, "reaction_kips": reaction / 2}]}]}).encode()


def example():
    return {"evidence": "synthetic convergence", "coarse_path": "coarse.json", "fine_path": "fine.json",
            "case_name": "W01", "spring_ids": ["p1", "p2"], "relative_limit": 0.05, "reference_mesh": "fine"}


class MeshConvergenceTests(unittest.TestCase):
    def test_threshold_and_zero_reference(self):
        result = compare_mesh_reactions(example(), report(5, -96), report(2.5, -100))
        self.assertAlmostEqual(result["relative_change"], 0.04)
        self.assertEqual(result["comparison"], "pass")
        self.assertEqual(compare_mesh_reactions(example(), report(5, -94), report(2.5, -100))["comparison"], "fail")
        self.assertEqual(compare_mesh_reactions(example(), report(5, 0), report(2.5, 0))["comparison"], "inconclusive")
        self.assertEqual(compare_mesh_reactions(example(), report(5, 100), report(2.5, -100))["comparison"], "fail")

    def test_rejects_mismatched_axes_missing_piers_and_order(self):
        with self.assertRaisesRegex(InputError, "axis differs"):
            compare_mesh_reactions(example(), report(5, -96, "x"), report(2.5, -100))
        data = example()
        data["spring_ids"].append("missing")
        with self.assertRaisesRegex(InputError, "missing requested"):
            compare_mesh_reactions(data, report(5, -96), report(2.5, -100))
        with self.assertRaisesRegex(InputError, "greater than"):
            compare_mesh_reactions(example(), report(2.5, -96), report(5, -100))

    def test_harness_dispatch(self):
        class FakeSession:
            async def log(self, message):
                pass

            async def read_file(self, path):
                return {"input": yaml.safe_dump(example()).encode(), "coarse.json": report(5, -96),
                        "fine.json": report(2.5, -100)}[path]

            async def write_file(self, path, value):
                self.output = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "compare_diaphragm_mesh_reactions", {"input_path": "input", "output_path": "out"}))
        self.assertIn("Comparison: pass", message)
        self.assertEqual(json.loads(session.output)["axis"], "y")


if __name__ == "__main__":
    unittest.main()
