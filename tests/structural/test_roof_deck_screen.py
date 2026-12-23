"""Tests for conditional NORDECK roof deck and attachment comparisons."""

import asyncio
from io import BytesIO
import json
import unittest
import zipfile

from openpyxl import Workbook, load_workbook
import yaml

from engineering.common.validation import InputError
from engineering.structural.diaphragms.roof_deck_screen import review_roof_deck_zones, screen_roof_deck
from harness import Agent


def attachment_criteria():
    return {
        "evidence": "synthetic attachment rules",
        "edge_min_support_fasteners": 7,
        "edge_min_sidelaps_per_span": 3,
        "allowed_configurations": [
            {"gage": gage, "support_pattern": f"36/{n}", "support_fasteners": n,
             "sidelap_type": typ, "sidelaps_per_span": ns}
            for gage, n, typ, ns in (
                (18, 7, "SCREW-10", 3), (18, 9, "SCREW-10", 3),
                (16, 7, "SCREW-10", 3), (20, 7, "SCREW-10", 3),
                (20, 5, "BP", 2), (20, 4, "SCREW-10", 2),
            )
        ],
    }


def candidate(ident, gage, n, typ, ns, *, shear=None, stiffness=None):
    properties = {
        18: {"weight_psf": 2.5, "inertia_in4_per_ft": 0.285,
             "section_modulus_in3_per_ft": 0.319, "end_reaction_capacity_plf": 2310,
             "pull_over_lb": 479},
        16: {"weight_psf": 3.1, "inertia_in4_per_ft": 0.361,
             "section_modulus_in3_per_ft": 0.400, "end_reaction_capacity_plf": 3080,
             "pull_over_lb": 604},
        20: {"weight_psf": 1.9, "inertia_in4_per_ft": 0.208,
             "section_modulus_in3_per_ft": 0.235, "end_reaction_capacity_plf": 1520,
             "pull_over_lb": 362},
    }
    return {"id": ident, "gage": gage, "support_pattern": f"36/{n}", "support_fasteners": n,
            "sidelap_type": typ, "sidelaps_per_span": ns,
            "properties": {**properties[gage], "nominal_shear_plf": shear,
                           "stiffness_kip_per_in": stiffness,
                           "evidence": "synthetic candidate properties"}}


def example():
    return {
        "method": "synthetic uniform-load method",
        "evidence": "synthetic uniform snow and zone 3 uplift",
        "attachment_criteria": attachment_criteria(),
        "calculation_criteria": {
            "evidence": "synthetic coefficients and geometry",
            "span_ft": 6, "spans": 3, "panel_width_ft": 3,
            "minimum_bearing_in": 1.5, "minimum_support_thickness_in": 0.125,
            "yield_strength_ksi": 40, "bending_safety_factor": 1.67,
            "moment_divisor": 10, "deflection_coefficient": 0.0069,
            "elastic_modulus_psi": 29500000, "deflection_limit_divisor": 240,
            "end_reaction_coefficient": 0.4, "dead_load_factor": 0.9,
            "uplift_resistance_factor": 0.5, "shear_resistance_factor": 0.70,
        },
        "snow_psf": 147.9428304544984, "roof_live_psf": 20,
        "collateral_dead_psf": 10.5, "roofing_dead_psf": 4.5,
        "net_uplift_psf": 101.2, "bearing_in": 1.5, "support_thickness_in": 0.125,
        "edge_or_opening": True,
        "candidates": [
            candidate("18-7", 18, 7, "SCREW-10", 3, shear=1061, stiffness=26.8),
            candidate("18-9", 18, 9, "SCREW-10", 3, shear=1218, stiffness=30.0),
            candidate("16-7", 16, 7, "SCREW-10", 3, shear=1293, stiffness=33.1),
            candidate("20-7", 20, 7, "SCREW-10", 3, shear=836, stiffness=20.8),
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
    headers = ("zone_id", "x0_ft", "y0_ft", "x1_ft", "y1_ft", "gage",
               "support_pattern", "sidelap_type", "sidelap_per_span")
    return {"source_path": "deck.xlsx", "method": "synthetic uniform-load method",
            "evidence": "synthetic bounds and reviewed opening edges",
            "roof_bounds": {"x0": 0, "y0": 0, "x1": 60, "y1": 30},
            "opening_edge_zone_ids": ["opening"], "attachment_criteria": attachment_criteria(),
            "workbook_contract": {"sheet_name": "Zones", "columns": {name: name for name in headers}}}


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
        self.assertTrue(any("not allowed" in issue for issue in edge["issues"]))
        self.assertTrue(any("boundary" in issue.lower() for issue in edge["issues"]))
        self.assertTrue(opening["opening_edge_selected"])
        self.assertTrue(any("boundary" in issue.lower() for issue in opening["issues"]))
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
        item = candidate("20-5", 20, 5, "BP", 2, shear=543, stiffness=13.3)
        item.update(shear_demand_plf=400, shear_evidence="candidate-specific synthetic model")
        data["candidates"] = [item]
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
        with self.assertRaisesRegex(InputError, "not allowed"):
            screen_roof_deck(data)
        data = example()
        data["bearing_in"] = 1.49
        with self.assertRaisesRegex(InputError, "minimum bearing"):
            screen_roof_deck(data)
        data = example()
        data["candidates"][0]["shear_demand_plf"] = 100
        with self.assertRaisesRegex(InputError, "both shear"):
            screen_roof_deck(data)
        data = example()
        data["roofing_dead_psf"] = 11
        with self.assertRaisesRegex(InputError, "must not exceed"):
            screen_roof_deck(data)

    def test_requires_evidenced_criteria_and_uses_supplied_capacities(self):
        data = example()
        del data["calculation_criteria"]
        with self.assertRaisesRegex(InputError, "calculation_criteria"):
            screen_roof_deck(data)
        data = example()
        data["calculation_criteria"]["span_ft"] = 8
        data["candidates"][0]["properties"]["nominal_shear_plf"] = 250
        data["candidates"][0]["properties"]["pull_over_lb"] = 200
        item = screen_roof_deck(data)["candidates"][0]
        self.assertEqual(item["nominal_shear_plf"], 250)
        self.assertAlmostEqual(item["net_fastener_uplift_psf"]["capacity"], 0.5 * 200 * 7 / 24)
        self.assertAlmostEqual(item["uniform_end_reaction_plf"]["demand"],
                               0.4 * 8 * item["uniform_total_gravity_psf"]["demand"])
        other = data["candidates"][0]
        other.update(gage=24, support_pattern="P-3", support_fasteners=3,
                     sidelap_type="other", sidelaps_per_span=1)
        data["attachment_criteria"]["allowed_configurations"] = [
            {key: other[key] for key in ("gage", "support_pattern", "support_fasteners",
                                         "sidelap_type", "sidelaps_per_span")}
        ]
        data["edge_or_opening"] = False
        data["candidates"] = [other]
        self.assertEqual(screen_roof_deck(data)["candidates"][0]["support_pattern"], "P-3")

    def test_rejects_missing_properties_inconsistent_patterns_and_nonfinite_results(self):
        data = example()
        del data["candidates"][0]["properties"]["evidence"]
        with self.assertRaisesRegex(InputError, "evidence"):
            screen_roof_deck(data)
        data = example()
        data["attachment_criteria"]["allowed_configurations"][2]["support_fasteners"] = 2
        with self.assertRaisesRegex(InputError, "same fastener count"):
            screen_roof_deck(data)
        data = example()
        data["calculation_criteria"]["yield_strength_ksi"] = 1e308
        with self.assertRaises(InputError):
            screen_roof_deck(data)

    def test_zone_review_supports_supplied_sheet_and_column_names(self):
        source = zones_workbook([["Z1", 0, 0, 6, 30, 18, "36/7", "SCREW-10", 3]])
        wb = load_workbook(BytesIO(source))
        original = list(wb["Zones"].values)
        renamed = list(original[0])
        renamed[0] = "Area"
        ws = wb.create_sheet("Layout")
        ws.append(["unused", *reversed(renamed)])
        ws.append(["unused", *reversed(original[1])])
        output = BytesIO()
        wb.save(output)
        data = zone_input()
        data["opening_edge_zone_ids"] = []
        data["workbook_contract"]["sheet_name"] = "Layout"
        data["workbook_contract"]["columns"]["zone_id"] = "Area"
        self.assertEqual(review_roof_deck_zones(data, output.getvalue())["comparison"], "screen_clear_unverified")
        data["workbook_contract"]["columns"]["gage"] = "Area"
        with self.assertRaisesRegex(InputError, "unique"):
            review_roof_deck_zones(data, output.getvalue())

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
