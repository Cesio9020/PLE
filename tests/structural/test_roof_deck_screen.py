"""Tests for conditional NORDECK roof deck and attachment comparisons."""

import asyncio
from io import BytesIO
import json
import unittest
import zipfile

from openpyxl import Workbook
import yaml

from engineering.common.validation import InputError
from engineering.structural.diaphragms.roof_deck_screen import review_roof_deck_zones, screen_roof_deck
from harness import Agent


def example():
    return {
        "method": "EOR-DC-RD-01 Rev 2 and NORDECK B-36 2026",
        "evidence": "synthetic uniform snow and zone 3 uplift",
        "snow_psf": 147.9428304544984, "roof_live_psf": 20,
        "collateral_dead_psf": 10.5, "roofing_dead_psf": 4.5,
        "net_uplift_psf": 101.2, "bearing_in": 1.5, "support_thickness_in": 0.125,
        "edge_or_opening": True,
        "candidates": [
            {"id": "18-7", "gage": 18, "support_fasteners": 7,
             "sidelap_type": "SCREW-10", "sidelaps_per_span": 3},
            {"id": "18-9", "gage": 18, "support_fasteners": 9,
             "sidelap_type": "SCREW-10", "sidelaps_per_span": 3},
            {"id": "16-7", "gage": 16, "support_fasteners": 7,
             "sidelap_type": "SCREW-10", "sidelaps_per_span": 3},
            {"id": "20-7", "gage": 20, "support_fasteners": 7,
             "sidelap_type": "SCREW-10", "sidelaps_per_span": 3},
        ],
    }


def zones_workbook(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Zones"
    sheet.append(["zone_id", "x0_ft", "y0_ft", "x1_ft", "y1_ft", "gage",
                  "support_pattern", "sidelap_type", "sidelap_per_span"])
    for row in rows:
        sheet.append(row)
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def zone_input():
    return {"source_path": "deck.xlsx", "method": "EOR-DC-RD-01 Rev 2 and NORDECK B-36 2026",
            "evidence": "synthetic bounds and reviewed opening edges",
            "roof_bounds": {"x0": 0, "y0": 0, "x1": 60, "y1": 30},
            "opening_edge_zone_ids": ["opening"]}


class RoofDeckScreenTests(unittest.TestCase):
    def test_final_zone_rows_flag_unsupported_and_boundary_attachments(self):
        source = zones_workbook([
            ["edge", 6, 0, 54, 6, 18, "36/4", "BP", 3],
            ["opening", 6, 6, 12, 12, 20, "36/5", "BP", 2],
            ["interior", 12, 6, 18, 12, 18, "36/7", "SCREW-10", 3],
        ])
        report = review_roof_deck_zones(zone_input(), source)
        edge, opening, interior = report["rows"]
        self.assertEqual(report["comparison"], "issues_found")
        self.assertTrue(edge["perimeter"])
        self.assertTrue(any("BP is not permitted" in issue for issue in edge["issues"]))
        self.assertTrue(any("36/7" in issue for issue in edge["issues"]))
        self.assertTrue(opening["opening_edge_selected"])
        self.assertTrue(any("36/7" in issue for issue in opening["issues"]))
        self.assertEqual(interior["issues"], [])

    def test_zone_archive_and_unresolved_rows_are_not_success(self):
        source = zones_workbook([
            ["Z1", 0, 0, 6, 30, 18, "36/7", "SCREW-10", 3],
            ["Z1", 6, 0, 12, 30, 18, "36/9", "SCREW-10", 3],
            ["Z2", 12, 6, 18, 12, "=18", "36/7", "SCREW-10", 3],
            ['="Z3"', 18, 6, 24, 12, 18, "36/7", "SCREW-10", 3],
        ])
        archive = BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("deck_design.xlsx", source)
        data = zone_input()
        data.update(source_path="submission.zip", archive_member="deck_design.xlsx",
                    opening_edge_zone_ids=["missing"])
        report = review_roof_deck_zones(data, archive.getvalue())
        self.assertEqual(report["comparison"], "issues_found")
        self.assertEqual(report["unknown_opening_edge_zone_ids"], ["missing"])
        self.assertIn("Different attachment", report["rows"][1]["issues"][0])
        self.assertIn("formulas are not evaluated", report["rows"][2]["issues"][0])
        self.assertIn("formulas are not evaluated", report["rows"][3]["issues"][0])
        self.assertEqual(report["source"]["archive_member"], "deck_design.xlsx")
        with self.assertRaisesRegex(InputError, "root-level"):
            review_roof_deck_zones(dict(data, archive_member="../deck.xlsx"), archive.getvalue())

    def test_zone_review_dispatch_protects_source(self):
        source = zones_workbook([["Z1", 0, 0, 6, 30, 18, "36/7", "SCREW-10", 3]])
        data = zone_input()
        data["opening_edge_zone_ids"] = []

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return {"input.yaml": yaml.safe_dump(data).encode(), "/work/deck.xlsx": source}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("review_roof_deck_zones",
                                             {"input_path": "input.yaml", "output_path": "report.json"}))
        self.assertIn("0 rows need review", message)
        self.assertEqual(json.loads(session.writes["report.json"])["comparison"], "screen_clear_unverified")
        message = asyncio.run(agent.run_tool("review_roof_deck_zones",
                                             {"input_path": "input.yaml", "output_path": "./deck.xlsx"}))
        self.assertIn("output_path must differ", message)
        self.assertNotIn("./deck.xlsx", session.writes)

    def test_uniform_gravity_uplift_and_unverified_shear(self):
        result = screen_roof_deck(example())
        r = {item["id"]: item for item in result["candidates"]}
        self.assertAlmostEqual(r["18-7"]["uniform_total_gravity_psf"]["demand"], 160.9428304544984)
        self.assertAlmostEqual(r["18-7"]["uniform_total_gravity_psf"]["capacity"], 176.86848525171877)
        self.assertEqual(r["18-7"]["uniform_total_gravity_psf"]["status"], "passes_screen")
        self.assertAlmostEqual(r["18-7"]["variable_load_deflection_in"]["demand"], 0.2719098108918582)
        self.assertAlmostEqual(r["18-7"]["uniform_end_reaction_plf"]["demand"],
                               0.4 * 6 * 160.9428304544984)
        self.assertEqual(r["18-7"]["net_fastener_uplift_psf"]["status"], "fails_screen")
        self.assertAlmostEqual(r["18-7"]["net_fastener_uplift_psf"]["demand"], 94.9)
        self.assertAlmostEqual(r["18-7"]["net_fastener_uplift_psf"]["capacity"], 0.5 * 479 * 7 / 18)
        self.assertEqual(r["18-9"]["net_fastener_uplift_psf"]["status"], "passes_screen")
        self.assertEqual(r["16-7"]["net_fastener_uplift_psf"]["status"], "passes_screen")
        self.assertEqual(r["20-7"]["uniform_total_gravity_psf"]["status"], "fails_screen")
        self.assertEqual(r["18-9"]["nominal_shear_plf"], 1218)
        self.assertEqual(r["18-9"]["g_prime_kip_per_in"], 30.0)
        self.assertAlmostEqual(r["18-9"]["design_shear_plf"], 852.6)
        self.assertEqual(r["18-9"]["diaphragm_shear"]["status"], "not_evaluated")
        self.assertEqual(result["status"], "partial")

    def test_supplied_shear_and_edge_minimum(self):
        data = example()
        data["candidates"] = [
            {"id": "20-5", "gage": 20, "support_fasteners": 5,
             "sidelap_type": "BP", "sidelaps_per_span": 2,
             "shear_demand_plf": 400, "shear_evidence": "candidate-specific synthetic model"}
        ]
        result = screen_roof_deck(data)["candidates"][0]
        self.assertEqual(result["attachment_minimum"]["status"], "fails_screen")
        self.assertEqual(result["nominal_shear_plf"], 543)
        self.assertEqual(result["diaphragm_shear"]["status"], "fails_screen")
        data["edge_or_opening"] = False
        data["candidates"][0]["shear_demand_plf"] = 300
        result = screen_roof_deck(data)["candidates"][0]
        self.assertEqual(result["attachment_minimum"]["status"], "passes_screen")
        self.assertEqual(result["diaphragm_shear"]["status"], "passes_screen")

    def test_reject_unsupported_details_and_incomplete_shear(self):
        data = example()
        data["candidates"][0]["sidelap_type"] = "BP"
        with self.assertRaisesRegex(InputError, "BP is not permitted"):
            screen_roof_deck(data)
        data = example()
        data["bearing_in"] = 1.49
        with self.assertRaisesRegex(InputError, "catalogue requires"):
            screen_roof_deck(data)
        data = example()
        data["candidates"][0]["shear_demand_plf"] = 100
        with self.assertRaisesRegex(InputError, "both shear"):
            screen_roof_deck(data)
        data = example()
        data["roofing_dead_psf"] = 11
        with self.assertRaisesRegex(InputError, "must not exceed"):
            screen_roof_deck(data)

    def test_dispatch_and_overwrite_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("screen_roof_deck", {
            "input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", message)
        result = json.loads(session.writes["out.json"])
        self.assertEqual(result["candidates"][0]["diaphragm_shear"]["status"], "not_evaluated")
        message = asyncio.run(agent.run_tool("screen_roof_deck", {
            "input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ", message)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
