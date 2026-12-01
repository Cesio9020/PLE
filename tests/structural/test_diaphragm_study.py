"""Tests for repeatable diaphragm studies with explicit model provenance."""

import asyncio
import hashlib
import json
import unittest

import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.diaphragms.diaphragm_study import run_diaphragm_study
from harness import Agent


def model(h, cells, right):
    return {
        "evidence": "synthetic",
        "mesh_size_ft": h,
        "ea_x_kip_per_ft": 2900,
        "ea_y_kip_per_ft": 13920,
        "cells": [{"grid": cell, "g_prime_kip_per_in": 30} for cell in cells],
        "bars": [],
        "springs": [
            {"id": "px", "node": [0, 0], "axis": "x", "k_kip_per_in": 500},
            {"id": "py1", "node": [0, 0], "axis": "y", "k_kip_per_in": 500},
            {"id": "py2", "node": [right, 0], "axis": "y", "k_kip_per_in": 500},
        ],
        "load_cases": [{"name": "W", "evidence": "synthetic",
                        "nodal_loads": [{"node": [right, right], "x_kips": 1, "y_kips": 2}]}],
    }


def example():
    config = {
        "evidence": "synthetic study",
        "levels": [{"id": "coarse", "model_path": "coarse.json"},
                   {"id": "fine", "model_path": "fine.json"}],
        "comparison": {"evidence": "synthetic limit", "coarse_level": "coarse",
                       "fine_level": "fine", "case_name": "W", "spring_ids": ["px"],
                       "relative_limit": 0.05, "reference_mesh": "fine"},
    }
    coarse = json.dumps(model(10, [[0, 0]], 1)).encode()
    fine = json.dumps(model(5, [[0, 0], [1, 0], [0, 1], [1, 1]], 2)).encode()
    return config, {"coarse.json": coarse, "fine.json": fine}


class DiaphragmStudyTests(unittest.TestCase):
    def test_runs_models_and_records_sources(self):
        config, contents = example()
        result = run_diaphragm_study(config, contents)
        self.assertEqual(result["comparison"]["comparison"], "pass")
        self.assertEqual(result["levels"][1]["source"]["sha256"],
                         hashlib.sha256(contents["fine.json"]).hexdigest())
        self.assertEqual(result["levels"][1]["report"]["element_count"], 4)
        self.assertAlmostEqual(result["comparison"]["fine"]["signed_reaction_kips"], -1)

    def test_rejects_mismatched_cases_and_missing_content(self):
        config, contents = example()
        fine = json.loads(contents["fine.json"])
        fine["load_cases"][0]["name"] = "different"
        contents["fine.json"] = json.dumps(fine).encode()
        with self.assertRaisesRegex(InputError, "same load case names"):
            run_diaphragm_study(config, contents)
        config, contents = example()
        del contents["fine.json"]
        with self.assertRaisesRegex(InputError, "model bytes missing"):
            run_diaphragm_study(config, contents)

    def test_rejects_duplicate_levels_and_reversed_meshes(self):
        config, contents = example()
        config["levels"][1]["model_path"] = "coarse.json"
        with self.assertRaisesRegex(InputError, "paths must be distinct"):
            run_diaphragm_study(config, contents)
        config, contents = example()
        config["comparison"]["coarse_level"], config["comparison"]["fine_level"] = "fine", "coarse"
        with self.assertRaisesRegex(InputError, "greater than"):
            run_diaphragm_study(config, contents)

    def test_harness_dispatch(self):
        config, contents = example()

        class FakeSession:
            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config).encode() if path == "input" else contents[path]

            async def write_file(self, path, value):
                self.output = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "run_diaphragm_mesh_study", {"input_path": "input", "output_path": "out"}))
        self.assertIn("comparison: pass", message)
        self.assertEqual(len(json.loads(session.output)["levels"]), 2)


if __name__ == "__main__":
    unittest.main()
