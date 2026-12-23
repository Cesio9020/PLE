"""Tests for bounded raster-symbol candidate searching."""

import asyncio
from io import BytesIO
import json
import unittest

import numpy as np
from PIL import Image
import yaml

from engineering.common.validation import InputError
from engineering.electrical.device_takeoff.symbol_candidates import find_symbol_candidates
from harness import Agent


def png(array):
    buffer = BytesIO()
    Image.fromarray(array).save(buffer, format="PNG")
    return buffer.getvalue()


def example():
    template = np.full((8, 8), 255, dtype=np.uint8)
    template[2:6, 3:5] = 0
    template[3:5, 1:7] = 0
    plan = np.full((40, 50), 255, dtype=np.uint8)
    plan[5:13, 7:15] = template
    plan[20:28, 30:38] = template
    data = {
        "template_path": "legend.png", "plan_path": "plan.png",
        "template_evidence": "synthetic legend", "plan_evidence": "synthetic plan",
        "symbol_label": "X", "template_box_px": [0, 0, 8, 8],
        "search_box_px": [0, 0, 50, 40], "minimum_score": 0.99,
        "minimum_spacing_px": 4, "max_candidates": 10,
    }
    return data, png(template), png(plan)


class SymbolCandidateTests(unittest.TestCase):
    def test_missing_symbol_identity_and_source_evidence_keeps_candidates(self):
        data, template, plan = example()
        del data["symbol_label"]
        data["template_evidence"] = None
        data["plan_evidence"] = None
        result = find_symbol_candidates(data, template, plan)
        self.assertIsNone(result["symbol_label"])
        self.assertEqual(result["missing_inputs"], ["template_evidence", "plan_evidence", "symbol_label"])
        self.assertEqual({tuple(row["box_px"]) for row in result["candidates"]},
                         {(7, 5, 15, 13), (30, 20, 38, 28)})
        data["template_evidence"] = ""
        with self.assertRaises(InputError):
            find_symbol_candidates(data, template, plan)

    def test_exact_candidates_and_selected_region(self):
        data, template, plan = example()
        result = find_symbol_candidates(data, template, plan)
        self.assertEqual({tuple(c["box_px"]) for c in result["candidates"]},
                         {(7, 5, 15, 13), (30, 20, 38, 28)})
        self.assertFalse(result["truncated"])
        data["search_box_px"] = [20, 15, 45, 35]
        result = find_symbol_candidates(data, template, plan)
        self.assertEqual(result["candidates"][0]["box_px"], [30, 20, 38, 28])
        self.assertEqual(len(result["candidates"]), 1)

    def test_limit_is_reported_as_truncation_not_a_count(self):
        data, template, plan = example()
        data["max_candidates"] = 1
        result = find_symbol_candidates(data, template, plan)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertTrue(result["truncated"])

    def test_spacing_exposes_nearby_suppressed_peaks_for_review(self):
        data, template, _ = example()
        pixels = np.array(Image.open(BytesIO(template)))
        plan = np.full((30, 45), 255, dtype=np.uint8)
        plan[5:13, 7:15] = pixels
        plan[5:13, 20:28] = pixels
        data.update(search_box_px=[0, 0, 45, 30], minimum_spacing_px=20)
        result = find_symbol_candidates(data, template, png(plan))
        self.assertEqual(len(result["candidates"]), 1)
        boxes = {tuple(c["box_px"]) for c in result["candidates"] + result["suppressed_nearby_peaks"]}
        self.assertEqual(boxes, {(7, 5, 15, 13), (20, 5, 28, 13)})
        self.assertFalse(result["suppressed_nearby_peaks_truncated"])

        data["minimum_spacing_px"] = 0
        result = find_symbol_candidates(data, template, png(plan))
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(result["suppressed_nearby_peaks"], [])

    def test_suppressed_peak_limit_is_reported(self):
        data, template, _ = example()
        pixels = np.array(Image.open(BytesIO(template)))
        plan = np.full((40, 50), 255, dtype=np.uint8)
        for x in (4, 17, 30):
            plan[5:13, x:x + 8] = pixels
        data.update(search_box_px=[0, 0, 50, 40], minimum_spacing_px=30, max_candidates=1)
        result = find_symbol_candidates(data, template, png(plan))
        self.assertEqual(len(result["suppressed_nearby_peaks"]), 1)
        self.assertTrue(result["suppressed_nearby_peaks_truncated"])

    def test_invalid_images_boxes_and_constant_template_are_rejected(self):
        data, template, plan = example()
        with self.assertRaisesRegex(InputError, "could not read"):
            find_symbol_candidates(data, b"not png", plan)
        data["template_box_px"] = [1, 1, 9, 9]
        with self.assertRaisesRegex(InputError, "outside the image"):
            find_symbol_candidates(data, template, plan)
        data["template_box_px"] = [0, 0, 8, 8]
        with self.assertRaisesRegex(InputError, "contrast"):
            find_symbol_candidates(data, png(np.full((8, 8), 255, dtype=np.uint8)), plan)

    def test_harness_dispatch_and_input_protection(self):
        data, template, plan = example()

        class FakeSession:
            workdir = "/project"

            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return {"in.yaml": yaml.safe_dump(data).encode(), "legend.png": template, "plan.png": plan}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("find_symbol_candidates", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Candidates: 2", message)
        self.assertIn("Nearby suppressed peaks: 0", message)
        self.assertEqual(len(json.loads(session.writes["out.json"])["candidates"]), 2)
        message = asyncio.run(agent.run_tool("find_symbol_candidates", {"input_path": "in.yaml", "output_path": "/project/plan.png"}))
        self.assertIn("output_path must differ", message)


if __name__ == "__main__":
    unittest.main()
