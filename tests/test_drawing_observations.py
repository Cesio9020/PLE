"""Tests for source-bound, unverified drawing observations."""

import asyncio
import copy
from hashlib import sha256
from io import BytesIO
import json
import unittest

from PIL import Image
import yaml

from engineering.common.visual_geometry.drawing_observations import review_drawing_observations
from engineering.common.validation import InputError
from harness import Agent


def example():
    buffer = BytesIO()
    Image.new("RGB", (100, 80), "white").save(buffer, "PNG")
    image = buffer.getvalue()
    first = {
        "id": "a", "source_path": "plan.png", "box_px": [1, 2, 20, 15],
        "entity": "P1", "property": "voltage", "location": "room 1",
        "state": "observed", "value": "480", "unit": "V", "unit_basis": "callout",
        "unit_note_box_px": None, "unit_expected": True,
    }
    data = {"sources": [{"path": "plan.png", "sha256": sha256(image).hexdigest()}],
            "observations": [first]}
    return data, {"plan.png": image}


class DrawingObservationTests(unittest.TestCase):
    def test_comparison_respects_identity_and_retains_uncertainty(self):
        data, sources = example()
        first = data["observations"][0]
        data["observations"].extend([
            {**first, "id": "b", "value": "208"},
            {**first, "id": "c", "property": "current", "value": "30", "unit": "A"},
            {**first, "id": "d", "location": "room 2", "value": "240"},
            {**first, "id": "e", "property": None, "value": "other"},
        ])
        report = review_drawing_observations(data, sources)
        self.assertEqual(report["comparisons"][0]["issues"], ["different_transcribed_values"])
        self.assertEqual(len(report["comparisons"]), 3)
        self.assertEqual(report["comparisons"][1]["comparison"], "single_observation_unverified")
        self.assertIn("comparison_identity_incomplete", report["observations"][4]["issues"])
        self.assertTrue(all(row["evidence_status"] == "model_interpreted_unverified"
                            for row in report["observations"]))

    def test_matching_unverified_and_missing_units_or_values(self):
        data, sources = example()
        first = data["observations"][0]
        data["observations"].append({**first, "id": "b"})
        comparison = review_drawing_observations(data, sources)["comparisons"][0]
        self.assertEqual(comparison["comparison"], "matching_text_unverified")
        self.assertEqual(comparison["distinct_observed_image_count"], 1)
        data["observations"].append({**first, "id": "c", "state": "unreadable", "value": None,
                                     "unit": None, "unit_basis": "not_stated"})
        report = review_drawing_observations(data, sources)
        self.assertEqual(report["observations"][2]["issues"], ["unreadable", "unit_missing"])
        self.assertIn("missing_or_unreadable_observation", report["comparisons"][0]["issues"])
        self.assertEqual(report["comparisons"][0]["comparison"], "review_required")
        data["observations"][1]["unit"] = "kV"
        self.assertIn("units_differ_or_missing",
                      review_drawing_observations(data, sources)["comparisons"][0]["issues"])

    def test_comparison_across_distinct_source_images(self):
        data, sources = example()
        buffer = BytesIO()
        Image.new("RGB", (100, 80), "black").save(buffer, "PNG")
        sources["schedule.png"] = buffer.getvalue()
        data["sources"].append({"path": "schedule.png", "sha256": sha256(sources["schedule.png"]).hexdigest()})
        data["observations"].append({**data["observations"][0], "id": "b",
                                     "source_path": "schedule.png", "value": "208"})
        report = review_drawing_observations(data, sources)
        self.assertIn("different_transcribed_values", report["comparisons"][0]["issues"])
        self.assertEqual(report["comparisons"][0]["distinct_observed_image_count"], 2)
        self.assertNotEqual(report["observations"][0]["source_sha256"],
                            report["observations"][1]["source_sha256"])

    def test_source_hash_bounds_and_unit_note_are_validated(self):
        data, sources = example()
        for field, value, error in (
            ("box_px", [0, 0, 101, 2], "within the image"),
            ("box_px", [0, 0, True, 2], "integer"),
            ("unit_basis", "sheet_note", "unit_note_box_px"),
            ("state", "missing", "value must be present"),
            ("value", "UNREADABLE", "status marker"),
        ):
            invalid = copy.deepcopy(data)
            invalid["observations"][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(InputError, error):
                review_drawing_observations(invalid, sources)
        data["sources"][0]["sha256"] = "0" * 64
        with self.assertRaisesRegex(InputError, "SHA-256 mismatch"):
            review_drawing_observations(data, sources)
        data["sources"][0]["sha256"] = sha256(sources["plan.png"]).hexdigest()
        data["observations"][0]["unit_basis"] = "sheet_note"
        data["observations"][0]["unit_note_box_px"] = [5, 5, 9, 9]
        self.assertEqual(review_drawing_observations(data, sources)["observations"][0]
                         ["unit_note_box_px"], [5, 5, 9, 9])

    def test_harness_dispatch_and_source_protection(self):
        data, sources = example()

        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                if path == "input.yaml":
                    return yaml.safe_dump(data).encode()
                if path == "/work/plan.png":
                    return sources["plan.png"]
                raise AssertionError(path)

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "review_drawing_observations", {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("all observations and comparisons are unverified", result)
        self.assertEqual(json.loads(session.writes["out.json"])["observations"][0]["value"], "480")
        for path in ("./input.yaml", "./plan.png"):
            result = asyncio.run(agent.run_tool(
                "review_drawing_observations", {"input_path": "input.yaml", "output_path": path}))
            self.assertIn("output_path must differ", result)
            self.assertNotIn(path, session.writes)


if __name__ == "__main__":
    unittest.main()
