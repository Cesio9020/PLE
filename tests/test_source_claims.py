"""Tests for cross-discipline source claim review and registration."""

import asyncio
from io import BytesIO
import json
import unittest
import zipfile

from openpyxl import Workbook
import yaml

from engineering.common.source_claims import review_source_claims
from engineering.common.validation import InputError
from engineering.structural.source_claims import review_structural_source_claims
from harness import Agent, MAX_TOOLS, SYSTEM, TOOLS
from harness_tools import DISPATCH, HIDDEN_TOOLS, MCP_TOOLS


def example():
    return {
        "project_id": "synthetic",
        "required_parameters": ["height", "flow", "missing"],
        "claims": [
            {"parameter": "height", "value": 4, "unit": "ft",
             "source_file": "drawing", "locator": "section", "revision": "A"},
            {"parameter": "height", "value": 5, "unit": "ft",
             "source_file": "specification", "locator": "2.1", "revision": "B"},
            {"parameter": "flow", "value": 300, "unit": "gpm",
             "source_file": "schedule", "locator": "row 4", "revision": "C"},
        ],
    }


class SourceClaimsTests(unittest.TestCase):
    def test_selected_cells_in_final_zip_and_missing_member(self):
        first = Workbook()
        first.active.title = "Data"
        first.active.append(["load", 100])
        first_bytes = BytesIO()
        first.save(first_bytes)
        second = Workbook()
        second.active.title = "Data"
        second.active.append(["load", 105])
        second_bytes = BytesIO()
        second.save(second_bytes)
        package = BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("a.xlsx", first_bytes.getvalue())
            archive.writestr("b.xlsx", second_bytes.getvalue())
        data = {
            "project_id": "synthetic", "required_parameters": ["load"], "claims": [],
            "workbook_claims": [
                {"parameter": "load", "path": "submission.zip", "archive_member": member,
                 "sheet": "Data", "label_cell": "A1", "expected_label": "load",
                 "cell": "B1", "unit": "kip", "revision": "draft"}
                for member in ("a.xlsx", "b.xlsx")
            ],
        }
        sources = {"submission.zip": package.getvalue()}
        report = review_source_claims(data, sources)
        self.assertEqual(report["parameters"][0]["comparison"], "different_values")
        self.assertEqual([row["value"] for row in report["workbook_claims"]], [100, 105])
        self.assertTrue(all("archive_sha256" in row for row in report["workbook_claims"]))
        self.assertEqual(report["parameters"][0]["claims"][1]["locator"], "b.xlsx:Data!B1")
        data["workbook_claims"][1]["archive_member"] = "missing.xlsx"
        with self.assertRaisesRegex(InputError, "invalid XLSX workbook"):
            review_source_claims(data, sources)
        data["workbook_claims"][1]["archive_member"] = "../b.xlsx"
        with self.assertRaisesRegex(InputError, "root-level"):
            review_source_claims(data, sources)

    def test_selected_workbook_component_sum(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Weights"
        for row, (label, value) in enumerate(
            (("Roof", 784), ("RTU", 45), ("East", 306), ("West", 306), ("Total", 1446.8)), 2
        ):
            sheet.cell(row, 1, label)
            sheet.cell(row, 2, value)
        stream = BytesIO()
        workbook.save(stream)
        names = ["roof", "equipment", "east", "west", "total"]
        data = {
            "project_id": "synthetic", "required_parameters": names, "claims": [],
            "workbook_claims": [
                {"parameter": name, "path": "weights.xlsx", "sheet": "Weights", "label_cell": f"A{row}",
                 "expected_label": label, "cell": f"B{row}", "unit": "kip", "revision": "draft"}
                for row, (name, label) in enumerate(zip(names, ("Roof", "RTU", "East", "West", "Total")), 2)
            ],
            "sum_checks": [{"name": "X weight", "components": names[:-1], "total": "total",
                            "tolerance": 0.1, "evidence": "selected workbook description"}],
        }
        sources = {"weights.xlsx": stream.getvalue()}
        check = review_source_claims(data, sources)["sum_checks"][0]
        self.assertEqual(check["sum"], 1441)
        self.assertAlmostEqual(check["difference"], 5.8)
        self.assertEqual(check["comparison"], "differs_from_sum")
        data["sum_checks"][0]["tolerance"] = 6
        self.assertEqual(review_source_claims(data, sources)["sum_checks"][0]["comparison"],
                         "within_tolerance_unverified")
        data["workbook_claims"][0]["unit"] = "lb"
        self.assertEqual(review_source_claims(data, sources)["sum_checks"][0]["reason"], "Claim units differ.")
        data["workbook_claims"][0]["expected_label"] = "wrong"
        self.assertEqual(review_source_claims(data, sources)["sum_checks"][0]["comparison"], "inconclusive")
        data["sum_checks"][0]["components"].append("total")
        with self.assertRaisesRegex(InputError, "distinct required parameters"):
            review_source_claims(data, sources)

    def test_component_sum_nonfinite_is_inconclusive(self):
        data = {
            "project_id": "synthetic", "required_parameters": ["a", "b", "total"],
            "claims": [
                {"parameter": name, "value": value, "unit": "kip", "source_file": "study",
                 "locator": name, "revision": "A"}
                for name, value in (("a", 1e308), ("b", 1e308), ("total", 1))
            ],
            "sum_checks": [{"name": "sum", "components": ["a", "b"], "total": "total",
                            "tolerance": 0, "evidence": "selection"}],
        }
        check = review_source_claims(data)["sum_checks"][0]
        self.assertEqual(check["comparison"], "inconclusive")
        self.assertIsNone(check["sum"])

    def test_selected_workbook_product_and_minimum(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Design"
        for label, value in (("Flow", 100), ("Range", 10), ("Heat", 300000), ("Load", 20)):
            sheet.append([label, value])
        stream = BytesIO()
        workbook.save(stream)
        data = {
            "project_id": "synthetic", "required_parameters": ["flow", "range", "heat", "load"], "claims": [],
            "workbook_claims": [
                {"parameter": name, "path": "design.xlsx", "sheet": "Design", "label_cell": f"A{row}",
                 "expected_label": label, "cell": f"B{row}", "unit": unit, "revision": "draft"}
                for row, (name, label, unit) in enumerate(
                    (("flow", "Flow", "gpm"), ("range", "Range", "deg F"),
                     ("heat", "Heat", "Btu/h"), ("load", "Load", "ton")), 1)
            ],
            "product_checks": [
                {"name": "heat balance", "factors": [{"parameter": "flow", "unit": "gpm"},
                                                       {"parameter": "range", "unit": "deg F"}],
                 "coefficient": 500, "result_parameter": "heat", "result_unit": "Btu/h",
                 "operator": "equals", "tolerance": 0, "evidence": "selected water heat balance"},
                {"name": "minimum heat", "factors": [{"parameter": "load", "unit": "ton"}],
                 "coefficient": 12000, "result_parameter": "heat", "result_unit": "Btu/h",
                 "operator": "at_least", "tolerance": 0, "evidence": "selected cooling-load basis"},
            ],
        }
        sources = {"design.xlsx": stream.getvalue()}
        heat, minimum = review_source_claims(data, sources)["product_checks"]
        self.assertEqual((heat["product"], heat["difference"], heat["comparison"]),
                         (500000, -200000, "differs_from_product"))
        self.assertEqual((minimum["product"], minimum["comparison"]), (240000, "within_tolerance_unverified"))
        data["product_checks"][1]["coefficient"] = 16000
        self.assertEqual(review_source_claims(data, sources)["product_checks"][1]["comparison"], "below_product")
        data["product_checks"][1]["tolerance"] = 20000
        self.assertEqual(review_source_claims(data, sources)["product_checks"][1]["comparison"],
                         "within_tolerance_unverified")
        data["product_checks"][0]["tolerance"] = 200000
        self.assertEqual(review_source_claims(data, sources)["product_checks"][0]["comparison"],
                         "within_tolerance_unverified")
        data["product_checks"][0]["factors"][0]["unit"] = "L/s"
        self.assertEqual(review_source_claims(data, sources)["product_checks"][0]["comparison"], "inconclusive")
        data["product_checks"][0]["factors"][0]["unit"] = "gpm"
        data["workbook_claims"][0]["expected_label"] = "wrong"
        self.assertEqual(review_source_claims(data, sources)["product_checks"][0]["comparison"], "inconclusive")
        data["product_checks"][0]["factors"].append({"parameter": "heat", "unit": "Btu/h"})
        with self.assertRaisesRegex(InputError, "distinct required parameters"):
            review_source_claims(data, sources)

    def test_product_overflow_is_inconclusive(self):
        data = {
            "project_id": "synthetic", "required_parameters": ["a", "result"],
            "claims": [
                {"parameter": name, "value": value, "unit": "unit", "source_file": "study",
                 "locator": name, "revision": "A"}
                for name, value in (("a", 1e308), ("result", 1))
            ],
            "product_checks": [{
                "name": "overflow", "factors": [{"parameter": "a", "unit": "unit"}],
                "coefficient": 1e308, "result_parameter": "result", "result_unit": "unit",
                "operator": "equals", "tolerance": 0, "evidence": "selection",
            }],
        }
        check = review_source_claims(data)["product_checks"][0]
        self.assertEqual(check["comparison"], "inconclusive")
        self.assertIsNone(check["product"])

    def test_selected_workbook_mesh_change_and_upper_limit(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Results"
        for cell, value in (("A2", "L2"), ("B2", 75.9), ("A3", "L3"), ("B3", 106.4),
                            ("A4", "W01 Y"), ("B4", 0.8265841585324948)):
            sheet[cell] = value
        stream = BytesIO()
        workbook.save(stream)
        data = {
            "project_id": "synthetic wind", "required_parameters": ["coarse", "fine", "drift"], "claims": [],
            "requirements": [{"parameter": "drift", "value": 0.55, "operator": "at_most", "unit": "in",
                              "source_file": "criteria", "locator": "section", "revision": "A"}],
            "workbook_claims": [
                {"parameter": name, "path": "wind.xlsx", "sheet": "Results", "label_cell": f"A{row}",
                 "expected_label": label, "cell": f"B{row}", "unit": unit, "revision": "draft"}
                for name, row, label, unit in (("coarse", 2, "L2", "plf"), ("fine", 3, "L3", "plf"),
                                               ("drift", 4, "W01 Y", "in"))
            ],
            "relative_checks": [{"name": "mesh shear", "coarse_parameter": "coarse", "fine_parameter": "fine",
                                 "reference": "fine", "relative_limit": 0.05, "evidence": "selected mesh criterion"}],
        }
        report = review_source_claims(data, {"wind.xlsx": stream.getvalue()})
        check = report["relative_checks"][0]
        self.assertAlmostEqual(check["relative_change"], (106.4 - 75.9) / 106.4)
        self.assertEqual(check["comparison"], "exceeds_supplied_limit")
        self.assertEqual(report["parameters"][2]["requirement_check"]["status"], "mismatch")

    def test_relative_checks_reject_incomplete_incomparable_and_zero_reference(self):
        data = {
            "project_id": "synthetic", "required_parameters": ["coarse", "fine"], "claims": [
                {"parameter": name, "value": value, "unit": unit, "source_file": "study",
                 "locator": name, "revision": "A"}
                for name, value, unit in (("coarse", 100, "plf"), ("fine", 105, "plf"))
            ],
            "relative_checks": [{"name": "shear", "coarse_parameter": "coarse", "fine_parameter": "fine",
                                 "reference": "coarse", "relative_limit": 0.05, "evidence": "criterion"}],
        }
        self.assertEqual(review_source_claims(data)["relative_checks"][0]["comparison"],
                         "within_supplied_limit_unverified")
        data["claims"][1]["value"] = 100
        check = review_source_claims(data)["relative_checks"][0]
        self.assertEqual(check["relative_change"], 0)
        self.assertEqual(check["comparison"], "inconclusive")
        self.assertIn("identical", check["reason"])
        data["claims"][1].update(value=105, unit="kips")
        self.assertEqual(review_source_claims(data)["relative_checks"][0]["reason"], "Claim units differ.")
        data["claims"][1]["unit"] = "plf"
        data["claims"][0]["value"] = 0
        self.assertEqual(review_source_claims(data)["relative_checks"][0]["comparison"], "inconclusive")
        data["claims"].pop()
        self.assertIn("exactly one", review_source_claims(data)["relative_checks"][0]["reason"])

    def test_at_most_checks_boundary_and_incomparable_unit(self):
        data = {
            "project_id": "synthetic", "required_parameters": ["drift"],
            "requirements": [{"parameter": "drift", "value": 0.55, "operator": "at_most", "unit": "in",
                              "source_file": "criteria", "locator": "section", "revision": "A"}],
            "claims": [{"parameter": "drift", "value": 0.55, "unit": "in",
                        "source_file": "schedule", "locator": "row", "revision": "A"}],
        }
        def status():
            return review_source_claims(data)["parameters"][0]["requirement_check"]["status"]
        self.assertEqual(status(), "matches_unverified")
        data["claims"][0]["value"] = 0.551
        self.assertEqual(status(), "mismatch")
        data["claims"][0]["unit"] = "mm"
        self.assertEqual(status(), "incomparable_units")

    def test_selected_workbook_cells_report_mismatch_and_formula_as_inconclusive(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "DesignPoint"
        sheet["A2"], sheet["B2"] = "DesignLoad_tons", 830
        sheet["A3"], sheet["B3"] = "Other", "=1+2"
        stream = BytesIO()
        workbook.save(stream)
        data = {
            "project_id": "synthetic",
            "required_parameters": ["load", "other"],
            "requirements": [
                {"parameter": name, "value": value, "unit": "tons", "source_file": "criteria",
                 "locator": "table", "revision": "A"}
                for name, value in (("load", 820), ("other", 3))
            ],
            "claims": [],
            "workbook_claims": [
                {"parameter": parameter, "path": "plant.xlsx", "sheet": "DesignPoint",
                 "cell": value_cell, "label_cell": label_cell, "expected_label": expected_label,
                 "unit": "tons", "revision": "draft"}
                for parameter, label_cell, value_cell, expected_label in (
                    ("load", "A2", "B2", "DesignLoad_tons"), ("other", "A3", "B3", "Other"))
            ],
        }
        report = review_source_claims(data, {"plant.xlsx": stream.getvalue()})
        self.assertEqual(report["parameters"][0]["requirement_check"]["status"], "mismatch")
        self.assertEqual(report["parameters"][1]["requirement_check"]["status"], "incomplete")
        self.assertEqual(report["workbook_claims"][1]["status"], "formula_not_evaluated")
        self.assertEqual(report["parameters"][0]["claims"][0]["value"], 830)
        data["workbook_claims"][1]["expected_label"] = "wrong"
        report = review_source_claims(data, {"plant.xlsx": stream.getvalue()})
        self.assertEqual(report["workbook_claims"][1]["status"], "label_mismatch")
        self.assertEqual(report["parameters"][1]["requirement_check"]["status"], "incomplete")
        data["workbook_claims"][1]["sheet"] = "absent"
        report = review_source_claims(data, {"plant.xlsx": stream.getvalue()})
        self.assertEqual(report["workbook_claims"][1]["status"], "missing_sheet")
        data["workbook_claims"][1].update(sheet="DesignPoint", cell="B4", expected_label="Other")
        report = review_source_claims(data, {"plant.xlsx": stream.getvalue()})
        self.assertEqual(report["workbook_claims"][1]["status"], "missing_or_nonnumeric_value")
        data["workbook_claims"][1]["cell"] = "B10001"
        with self.assertRaisesRegex(InputError, "within IV10000"):
            review_source_claims(data, {"plant.xlsx": stream.getvalue()})

    def test_workbook_dispatch_reads_input_and_protects_workbook(self):
        workbook = Workbook()
        workbook.active.title = "DesignPoint"
        workbook.active["A2"], workbook.active["B2"] = "load", 830
        stream = BytesIO()
        workbook.save(stream)
        data = {
            "project_id": "synthetic", "required_parameters": ["load"], "claims": [],
            "requirements": [{"parameter": "load", "value": 820, "unit": "tons",
                              "source_file": "criteria", "locator": "table", "revision": "A"}],
            "workbook_claims": [{"parameter": "load", "path": "plant.xlsx", "sheet": "DesignPoint",
                                 "label_cell": "A2", "cell": "B2", "expected_label": "load",
                                 "unit": "tons", "revision": "draft"}],
        }

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return {"input.yaml": yaml.safe_dump(data).encode(), "/work/plant.xlsx": stream.getvalue()}[path]

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("review_source_claims",
                                             {"input_path": "input.yaml", "output_path": "report.json"}))
        self.assertIn("source references and applicability are unverified", message)
        self.assertIn("1 requirement", message)
        self.assertEqual(json.loads(session.writes["report.json"])["requirement_summary"]["mismatches"], 1)
        message = asyncio.run(agent.run_tool("review_source_claims",
                                             {"input_path": "input.yaml", "output_path": "./plant.xlsx"}))
        self.assertIn("output_path must differ", message)
        self.assertNotIn("./plant.xlsx", session.writes)

    def test_dispatch_surfaces_relative_and_sum_flags_from_packaged_cells(self):
        workbook = Workbook()
        workbook.active.title = "Results"
        for row, value in enumerate((75.9, 106.4, 200), 2):
            workbook.active.cell(row, 1, f"row {row}")
            workbook.active.cell(row, 2, value)
        stream = BytesIO()
        workbook.save(stream)
        package = BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("results.xlsx", stream.getvalue())
        data = {
            "project_id": "synthetic", "required_parameters": ["a", "b", "total"], "claims": [],
            "workbook_claims": [
                {"parameter": name, "path": "submission.zip", "archive_member": "results.xlsx",
                 "sheet": "Results", "label_cell": f"A{row}", "expected_label": f"row {row}",
                 "cell": f"B{row}", "unit": "kip", "revision": "draft"}
                for row, name in enumerate(("a", "b", "total"), 2)
            ],
            "relative_checks": [{"name": "change", "coarse_parameter": "a", "fine_parameter": "b",
                                 "reference": "fine", "relative_limit": 0.05, "evidence": "selected criterion"}],
            "sum_checks": [{"name": "sum", "components": ["a", "b"], "total": "total",
                            "tolerance": 0.1, "evidence": "selected components"}],
            "product_checks": [{"name": "product", "factors": [{"parameter": "a", "unit": "kip"}],
                                "coefficient": 2, "result_parameter": "total", "result_unit": "kip",
                                "operator": "equals", "tolerance": 0, "evidence": "selected relationship"}],
        }

        class FakeSession:
            workdir = "/work"

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return {"input.yaml": yaml.safe_dump(data).encode(), "/work/submission.zip": package.getvalue()}[path]

            async def write_file(self, _path, content):
                return len(content)

        agent = Agent(FakeSession())
        message = asyncio.run(agent.run_tool("review_source_claims",
                                             {"input_path": "input.yaml", "output_path": "report.json"}))
        self.assertIn("1 relative and 1 sum checks need review", message)
        self.assertIn("1 product checks need review", message)
        message = asyncio.run(agent.run_tool("review_source_claims",
                                             {"input_path": "input.yaml", "output_path": "./submission.zip"}))
        self.assertIn("output_path must differ", message)

    def test_generic_review_and_legacy_equivalence(self):
        result = review_source_claims(example())
        self.assertEqual(result, review_structural_source_claims(example()))
        self.assertEqual([x["comparison"] for x in result["parameters"]],
                         ["different_values", "single_source_unverified", "missing"])
        self.assertEqual(result["status"], "partial")

    def test_invalid_claim_is_not_silently_accepted(self):
        data = example()
        data["claims"][0]["value"] = True
        with self.assertRaisesRegex(InputError, "must be a finite number"):
            review_source_claims(data)

    def test_requirements_compare_each_plant_to_the_cited_design_basis(self):
        data = {
            "project_id": "synthetic cooling plant",
            "required_parameters": ["design_load"],
            "requirements": [{
                "parameter": "design_load", "value": 500, "unit": "tons",
                "tolerance": 1, "source_file": "criteria.pdf", "locator": "Table 2",
                "revision": "A",
            }],
            "claims": [
                {"parameter": "design_load", "value": 500, "unit": "tons",
                 "source_file": "plant-a.xlsx", "locator": "Design Basis!B4", "revision": "1"},
                {"parameter": "design_load", "value": 510, "unit": "tons",
                 "source_file": "plant-b.xlsx", "locator": "Design Basis!B4", "revision": "1"},
                {"parameter": "design_load", "value": 480, "unit": "tons",
                 "source_file": "plant-c.xlsx", "locator": "Design Basis!B4", "revision": "1"},
            ],
        }
        result = review_source_claims(data)
        check = result["parameters"][0]["requirement_check"]
        self.assertEqual(check["status"], "mismatch")
        self.assertEqual([claim["comparison"] for claim in check["claims"]], [
            "within_tolerance_unverified", "differs_from_requirement", "differs_from_requirement",
        ])
        self.assertEqual(result["requirement_summary"]["mismatches"], 1)

    def test_requirement_reports_missing_claims_and_unit_mismatch(self):
        data = {
            "project_id": "synthetic",
            "required_parameters": ["design_load", "water_flow"],
            "requirements": [
                {"parameter": "design_load", "value": 500, "unit": "tons",
                 "source_file": "criteria", "locator": "table", "revision": "A"},
                {"parameter": "water_flow", "value": 200, "unit": "gpm",
                 "source_file": "criteria", "locator": "table", "revision": "A"},
            ],
            "claims": [{
                "parameter": "design_load", "value": 500, "unit": "kW",
                "source_file": "plant.xlsx", "locator": "sheet cell", "revision": "1",
            }],
        }
        result = review_source_claims(data)
        self.assertEqual([item["requirement_check"]["status"] for item in result["parameters"]],
                         ["incomparable_units", "missing_claims"])
        self.assertEqual(result["requirement_summary"]["incomparable_units"], 1)
        self.assertEqual(result["requirement_summary"]["missing_claims"], 1)

    def test_requirements_reject_unknown_parameters_and_bad_tolerances(self):
        data = example()
        requirement = {
            "parameter": "unknown", "value": 1, "unit": "mm",
            "source_file": "criteria", "locator": "table", "revision": "A",
        }
        data["requirements"] = [requirement]
        with self.assertRaisesRegex(InputError, "not listed"):
            review_source_claims(data)
        requirement["parameter"] = "height"
        for tolerance in (-1, True, float("inf"), 10**400):
            requirement["tolerance"] = tolerance
            with self.subTest(tolerance=tolerance), self.assertRaisesRegex(InputError, "tolerance"):
                review_source_claims(data)

    def test_registry_and_harness_dispatch(self):
        names = [entry["function"]["name"] for entry in TOOLS]
        self.assertEqual(len(names), len(set(names)))
        base = {"bash", "read_file", "view_image", "write_file", "edit_file"}
        self.assertEqual((set(names) | HIDDEN_TOOLS) - base, set(DISPATCH))
        self.assertFalse(set(names) & HIDDEN_TOOLS)
        self.assertLessEqual(len(TOOLS) + len(MCP_TOOLS), MAX_TOOLS)
        for name in HIDDEN_TOOLS:
            self.assertNotIn(name, SYSTEM)

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "review_source_claims", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("source references and applicability are unverified", result)
        self.assertEqual(json.loads(session.writes["out.json"])["parameters"][0]["comparison"],
                         "different_values")
        result = asyncio.run(Agent(session).run_tool(
            "review_source_claims", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
