"""Tests for rectangular roof snow-cell screening."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.snow.roof_envelope import screen_roof_snow
from harness import Agent
from tests.structural.test_roof_cells import input_data
from tests.structural.test_roof_snow_drift import criteria


def example():
    roof, source = input_data()
    return {
        "roof_cells": roof, "method": "synthetic drift method", "criteria": criteria(),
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
        self.assertEqual(report["envelope_status"], "evaluated_supplied_faces")
        unit = [b for b in report["bands"] if b["id"] == "unit"]
        self.assertEqual({b["wind_from"] for b in unit}, {"W", "E", "S", "N"})
        east_windward = next(b for b in unit if b["face"] == "E" and b["face_type"] == "windward")
        east_sheltered = next(b for b in unit if b["face"] == "E" and b["face_type"] == "sheltered")
        self.assertAlmostEqual(east_windward["calculation"]["fetch_ft"], 6)
        self.assertEqual(east_windward["calculation"]["criteria_evidence"], "synthetic drift coefficients")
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
        self.assertAlmostEqual(cell["evaluated_surcharge_lower_bound_psf"], max(candidates))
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
        self.assertEqual(report["envelope_status"], "incomplete_unevaluated_faces")
        cells = [cell for cell in report["cells"] if cell["classification"] != "opening_excluded"]
        self.assertTrue(any(cell["evaluated_surcharge_lower_bound_psf"] > 0 for cell in cells))
        self.assertTrue(any(cell["evaluated_surcharge_lower_bound_psf"] == 0 for cell in cells))
        for cell in cells:
            self.assertEqual(cell["envelope_status"], "incomplete_unevaluated_faces")
            self.assertIsNone(cell["group_maxima"])
            self.assertIsNone(cell["governing_surcharge_psf"])
            self.assertIsNone(cell["balanced_plus_surcharge_psf"])
            self.assertAlmostEqual(cell["evaluated_balanced_plus_surcharge_lower_bound_psf"],
                                   43.66 + cell["evaluated_surcharge_lower_bound_psf"])

    def test_missing_ground_load_preserves_geometry_without_a_governing_envelope(self):
        data, source = example()
        del data["ground_snow_psf"]
        report = screen_roof_snow(data, source)
        self.assertEqual(report["missing_inputs"], ["ground_snow_psf"])
        self.assertEqual(report["envelope_status"], "incomplete_unevaluated_faces")
        self.assertEqual(report["bands"], [])
        self.assertTrue(report["cells"])
        for cell in report["cells"]:
            if cell["classification"] != "opening_excluded":
                self.assertIsNone(cell["governing_surcharge_psf"])
                self.assertEqual(cell["evaluated_surcharge_lower_bound_psf"], 0)
        data["ground_snow_psf"] = 0
        self.assertEqual(screen_roof_snow(data, source)["missing_inputs"], [])
        data["ground_snow_psf"] = -1
        with self.assertRaises(InputError):
            screen_roof_snow(data, source)

    def test_missing_face_factor_preserves_other_face_calculations(self):
        data, source = example()
        del data["criteria"]["face_factors"]["windward"]
        report = screen_roof_snow(data, source)
        self.assertIn("criteria.face_factors.windward", report["missing_inputs"])
        self.assertEqual(len(report["unevaluated_faces"]), 8)
        self.assertTrue(all(b["face_type"] == "windward" for b in report["unevaluated_faces"]))
        self.assertTrue(any(b["face_type"] == "sheltered" for b in report["bands"]))
        self.assertTrue(any(b["face_type"] == "parapet" for b in report["bands"]))
        self.assertEqual(report["envelope_status"], "incomplete_unevaluated_faces")
        self.assertTrue(all(c.get("governing_surcharge_psf") is None for c in report["cells"]))

    def test_missing_obstruction_height_preserves_other_sources(self):
        data, source = example()
        del data["obstructions"][0]["height_ft"]
        report = screen_roof_snow(data, source)
        self.assertIn("obstructions[0].height_ft", report["missing_inputs"])
        self.assertEqual(len(report["unevaluated_faces"]), 8)
        self.assertTrue(any(b["id"] == "duplicate" for b in report["bands"]))
        self.assertEqual(report["envelope_status"], "incomplete_unevaluated_faces")
        data["obstructions"][0]["height_ft"] = -1
        with self.assertRaises(InputError):
            screen_roof_snow(data, source)

    def test_missing_balanced_snow_retains_roof_geometry_not_balanced_totals(self):
        data, source = example()
        data["flat_roof_snow_psf"] = None
        report = screen_roof_snow(data, source)
        self.assertIn("flat_roof_snow_psf", report["missing_inputs"])
        self.assertEqual(report["bands"], [])
        self.assertTrue(report["cells"])
        for cell in report["cells"]:
            if cell["classification"] != "opening_excluded":
                self.assertIsNone(cell["balanced_plus_surcharge_psf"])
                self.assertIsNone(cell["evaluated_balanced_plus_surcharge_lower_bound_psf"])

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
        data["ground_snow_psf"] = None
        result = asyncio.run(agent.run_tool("screen_roof_snow", {
            "input_path": "in.yaml", "output_path": "partial.json"}))
        report = json.loads(session.writes["partial.json"])
        self.assertIn("17 faces not evaluated", result)
        self.assertEqual(report["missing_inputs"], ["ground_snow_psf"])
        self.assertTrue(all(cell.get("governing_surcharge_psf") is None for cell in report["cells"]))
        data["ground_snow_psf"] = 63
        data["parapets"][0]["height_ft"] = None
        result = asyncio.run(agent.run_tool("screen_roof_snow", {
            "input_path": "in.yaml", "output_path": "missing-height.json"}))
        report = json.loads(session.writes["missing-height.json"])
        self.assertIn("1 faces not evaluated", result)
        self.assertIn("parapets[0].height_ft", report["missing_inputs"])
        self.assertEqual(report["envelope_status"], "incomplete_unevaluated_faces")
        for output in ("./roof.ifc", "./in.yaml"):
            result = asyncio.run(agent.run_tool("screen_roof_snow", {
                "input_path": "in.yaml", "output_path": output}))
            self.assertIn("output_path must differ", result)
            self.assertNotIn(output, session.writes)


if __name__ == "__main__":
    unittest.main()
