"""Tests for conservative IFC roof-cell opening review."""

import asyncio
import json
import unittest

import yaml

from engineering.structural.diaphragms.roof_cells import review_roof_cells
from engineering.structural.steel_beams.beam_checks import InputError
from harness import Agent
from tests.structural.test_ifc_diaphragm_mesh import example


def input_data():
    base, source = example()
    return {
        "evidence": "synthetic slab", "ifc_path": "roof.ifc",
        "slab_global_id": base["slab_global_id"], "origin_ft": [0, 0],
        "cell_width_ft": 5, "cell_depth_ft": 5, "contact_tolerance_ft": 1e-6,
    }, source


class RoofCellTests(unittest.TestCase):
    def test_opening_interior_edge_and_corner_contacts_are_excluded(self):
        data, source = input_data()
        report = review_roof_cells(data, source)
        cells = {tuple(cell["grid"]): cell for cell in report["cells"]}
        self.assertEqual(len(cells), 16)
        self.assertEqual(report["counts"], {"opening_excluded": 9, "perimeter_review": 0, "candidate": 7})
        self.assertEqual(cells[(1, 1)]["classification"], "opening_excluded")
        self.assertAlmostEqual(cells[(1, 1)]["opening_contacts"][0]["overlap_area_sqft"], 25)
        self.assertEqual(cells[(0, 1)]["classification"], "opening_excluded")
        self.assertAlmostEqual(cells[(0, 1)]["opening_contacts"][0]["overlap_area_sqft"], 0)
        self.assertEqual(cells[(0, 0)]["classification"], "opening_excluded")
        self.assertEqual(cells[(3, 3)]["classification"], "candidate")
        self.assertEqual(len(report["opening_outlines_ft"]), 1)

    def test_partial_roof_perimeter_and_invalid_inputs(self):
        data, source = input_data()
        data["cell_width_ft"] = data["cell_depth_ft"] = 6
        report = review_roof_cells(data, source)
        cells = {tuple(cell["grid"]): cell for cell in report["cells"]}
        self.assertEqual(cells[(3, 3)]["classification"], "perimeter_review")
        data["origin_ft"] = [1, 0]
        with self.assertRaisesRegex(InputError, "roof bounding minimum"):
            review_roof_cells(data, source)
        data, source = input_data()
        data["contact_tolerance_ft"] = 5
        with self.assertRaisesRegex(InputError, "smaller"):
            review_roof_cells(data, source)
        data["contact_tolerance_ft"] = 0
        data["cell_width_ft"] = data["cell_depth_ft"] = 0.001
        with self.assertRaisesRegex(InputError, "exceeds 20000"):
            review_roof_cells(data, source)

    def test_harness_dispatch_and_input_protection(self):
        data, source = input_data()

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
        message = asyncio.run(agent.run_tool(
            "review_roof_cells", {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("opening contacts and perimeter cells require review", message)
        self.assertEqual(json.loads(session.writes["out.json"])["counts"]["opening_excluded"], 9)
        for output in ("./roof.ifc", "./input.yaml"):
            result = asyncio.run(agent.run_tool(
                "review_roof_cells", {"input_path": "input.yaml", "output_path": output}))
            self.assertIn("output_path must differ from the input and IFC paths", result)
            self.assertNotIn(output, session.writes)


if __name__ == "__main__":
    unittest.main()
