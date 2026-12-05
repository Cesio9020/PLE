"""Tests for rectangular roof snow-cell screening."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.snow.roof_envelope import screen_roof_snow
from harness import Agent
from tests.structural.test_roof_cells import input_data


def example():
    roof, source = input_data()
    return {
        "roof_cells": roof, "method": "EOR-DC-RD-01 Rev 2 sections 5.3-5.5",
        "ground_snow_psf": 63, "flat_roof_snow_psf": 43.66, "snow_density_pcf": 22.19,
        "obstructions": [
            {"id": "unit", "evidence": "synthetic", "group": "equipment",
             "height_ft": 12, "bounds_ft": [12, 0, 14, 4]},
            {"id": "duplicate", "evidence": "synthetic", "group": "equipment",
             "height_ft": 12, "bounds_ft": [12, 0, 14, 4]},
        ],
        "parapets": [
            {"id": "north", "evidence": "synthetic", "group": "parapets",
             "height_ft": 3.5, "side": "N", "inside_face_ft": 20},
        ],
    }, source


class RoofSnowEnvelopeTests(unittest.TestCase):
    def test_faces_fetches_clipping_and_cell_maximum(self):
        data, source = example()
        report = screen_roof_snow(data, source)
        self.assertEqual(len(report["bands"]), 17)
        unit = [b for b in report["bands"] if b["id"] == "unit"]
        self.assertEqual({b["wind_from"] for b in unit}, {"W", "E", "S", "N"})
        east_windward = next(b for b in unit if b["face"] == "E" and b["face_type"] == "windward")
        east_sheltered = next(b for b in unit if b["face"] == "E" and b["face_type"] == "sheltered")
        self.assertAlmostEqual(east_windward["calculation"]["fetch_ft"], 6)
        self.assertAlmostEqual(east_sheltered["calculation"]["fetch_ft"], 2)
        self.assertEqual(east_sheltered["wind_from"], "W")
        self.assertAlmostEqual(east_sheltered["clipped_band_bounds_ft"][2], 20)
        cells = {tuple(c["grid"]): c for c in report["cells"]}
        self.assertNotIn("governing_surcharge_psf", cells[(1, 1)])
        cell = cells[(3, 0)]
        candidates = []
        for band in (east_windward, east_sheltered):
            calc = band["calculation"]
            candidates.append(calc["peak_surcharge_psf"] * (1 - 1 / calc["drift_width_ft"]))
        self.assertAlmostEqual(cell["governing_surcharge_psf"], max(candidates))
        self.assertAlmostEqual(cell["balanced_plus_surcharge_psf"], 43.66 + max(candidates))
        north = next(b for b in report["bands"] if b["id"] == "north")
        self.assertEqual(north["wind_from"], "S")
        self.assertEqual(north["parapet_side"], "N")
        self.assertAlmostEqual(cells[(3, 3)]["group_maxima"]["parapets"]["peak_surcharge_psf"],
                               north["calculation"]["peak_surcharge_psf"])

    def test_unevaluated_inputs_do_not_become_a_certified_zero(self):
        data, source = example()
        data["obstructions"] = data["obstructions"][:1]
        data["obstructions"][0]["height_ft"] = 1
        report = screen_roof_snow(data, source)
        self.assertEqual(len(report["unevaluated_faces"]), 8)
        self.assertTrue(all(b["calculation"]["calculation"] == "not_evaluated"
                            for b in report["unevaluated_faces"]))
        self.assertEqual(report["status"], "partial")

    def test_invalid_geometry_and_duplicate_ids_rejected(self):
        data, source = example()
        data["obstructions"][1]["id"] = "unit"
        with self.assertRaisesRegex(InputError, "duplicate"):
            screen_roof_snow(data, source)
        data, source = example()
        data["obstructions"][0]["bounds_ft"] = [12, 0, 21, 4]
        with self.assertRaisesRegex(InputError, "beyond roof"):
            screen_roof_snow(data, source)

    def test_harness_dispatch_and_source_protection(self):
        data, source = example()

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return source if path == "roof.ifc" else yaml.safe_dump(data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool("screen_roof_snow", {
            "input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("0 faces not evaluated", result)
        self.assertEqual(len(json.loads(session.writes["out.json"])["bands"]), 17)
        for output in ("./roof.ifc", "./in.yaml"):
            result = asyncio.run(agent.run_tool("screen_roof_snow", {
                "input_path": "in.yaml", "output_path": output}))
            self.assertIn("output_path must differ", result)
            self.assertNotIn(output, session.writes)


if __name__ == "__main__":
    unittest.main()
