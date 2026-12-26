"""Tests for explicitly specified ZIP package structure."""

import asyncio
import io
import json
import unittest
import zipfile

import ezdxf
from openpyxl import Workbook
from pypdf import PdfWriter
import yaml

from engineering.common.package_review import review_package
from engineering.common.validation import InputError
from harness import Agent


def example():
    book = Workbook()
    book.active.title = "Schedule"
    book.active.append(["id", "value"])
    stream = io.BytesIO()
    book.save(stream)
    drawing = ezdxf.new()
    dxf = io.StringIO()
    drawing.write(dxf)
    pdf = PdfWriter()
    pdf.add_blank_page(width=612, height=792)
    pdf_bytes = io.BytesIO()
    pdf.write(pdf_bytes)
    files = {"schedule.xlsx": stream.getvalue(), "plan.dxf": dxf.getvalue().encode(),
             "calculations.pdf": pdf_bytes.getvalue(), "design_basis.md": b"# Draft\n"}
    config = {"archive_path": "package.zip", "evidence": "synthetic task contract",
              "files": [{"name": "schedule.xlsx", "format": "xlsx", "sheets": {"Schedule": ["id", "value"]}},
                        {"name": "plan.dxf", "format": "dxf"}, {"name": "calculations.pdf", "format": "pdf"},
                        {"name": "design_basis.md", "format": "markdown"}]}
    return config, files


def archive(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as result:
        for name, value in files.items():
            result.writestr(name, value)
    return output.getvalue()


class PackageReviewTests(unittest.TestCase):
    def test_xlsx_row_coverage_checks_missing_duplicates_and_numeric_values(self):
        config = {
            "archive_path": "package.zip", "evidence": "synthetic requirements",
            "files": [{"name": "schedule.xlsx", "format": "xlsx",
                       "sheets": {"Stations": ["case", "wall", "fraction", "shear"]},
                       "row_coverage": [{
                           "sheet": "Stations", "key_columns": ["case", "wall", "fraction"],
                           "numeric_columns": ["shear"],
                           "required_rows": [["A", "W", 0.25], ["A", "W", 0.5]],
                           "evidence": "synthetic schedule criteria",
                       }]}],
        }

        def payload(rows):
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Stations"
            sheet.append(["case", "wall", "fraction", "shear"])
            for row in rows:
                sheet.append(row)
            output = io.BytesIO()
            workbook.save(output)
            return archive({"schedule.xlsx": output.getvalue()})

        valid = [["A", "W", 0.25, 12], ["A", "W", 0.5, 14]]
        self.assertEqual(review_package(config, payload(valid))["comparison"], "structure_matches")
        for rows, expected in (
            (valid[:1], "missing required row"),
            (valid + [valid[0]], "duplicate row key"),
            ([valid[0], ["A", "W", 0.5, "=1+2"]], "literal finite number"),
            ([valid[0], ["A", "W", 0.5, None]], "literal finite number"),
            ([valid[0], ["=1", "W", 0.5, 14]], "invalid row key"),
            ([valid[0], ["A", None, 0.5, 14]], "invalid row key"),
        ):
            with self.subTest(expected=expected):
                result = review_package(config, payload(rows))
                self.assertEqual(result["comparison"], "issues_found")
                self.assertTrue(any(expected in issue for issue in result["issues"]), result["issues"])

        wrong_headers = Workbook()
        wrong_headers.active.title = "Stations"
        wrong_headers.active.append(["case", "wrong", "fraction", "shear"])
        stream = io.BytesIO()
        wrong_headers.save(stream)
        report = review_package(config, archive({"schedule.xlsx": stream.getvalue()}))
        self.assertEqual(report["row_coverage"][0]["status"], "not_evaluated")
        self.assertEqual(report["comparison"], "issues_found")

    def test_xlsx_row_coverage_expands_required_combinations(self):
        coverage = {
            "sheet": "S", "key_columns": ["case", "station"], "numeric_columns": ["value"],
            "required_combinations": {"case": ["one", "two"], "station": [0.25, 0.5]},
            "evidence": "synthetic",
        }
        config = {"archive_path": "final.zip", "evidence": "synthetic", "files": [
            {"name": "result.xlsx", "format": "xlsx", "sheets": {"S": ["case", "station", "value"]},
             "row_coverage": [coverage]}]}

        def review(rows):
            workbook = Workbook()
            workbook.active.title = "S"
            for row in [["case", "station", "value"], *rows]:
                workbook.active.append(row)
            stream = io.BytesIO()
            workbook.save(stream)
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as target:
                target.writestr("result.xlsx", stream.getvalue())
            return review_package(config, archive.getvalue())

        rows = [["one", 0.25, 1], ["one", 0.5, 2], ["two", 0.25, 3], ["two", 0.5, 4]]
        report = review(rows)
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["row_coverage"][0]["required_count"], 4)
        self.assertEqual(review(rows[:3])["issues"],
                         ["result.xlsx: S missing required row ('two', 0.5)"])
        for change in ({"required_rows": [["one", 0.25]]},
                       {"required_combinations": {"case": ["one"]}},
                       {"required_combinations": {"case": [], "station": [0.25]}},
                       {"required_combinations": {"case": ["one", "one"], "station": [0.25]}},
                       {"required_combinations": {"case": ["one"], "station": list(range(5001))}}):
            original = dict(coverage)
            coverage.update(change)
            with self.subTest(change=list(change)), self.assertRaises(InputError):
                review(rows)
            coverage.clear()
            coverage.update(original)

    def test_xlsx_row_coverage_rejects_invalid_contracts(self):
        config = {
            "archive_path": "package.zip", "evidence": "synthetic",
            "files": [{"name": "schedule.xlsx", "format": "xlsx", "sheets": {"S": ["key", "value"]},
                       "row_coverage": [{"sheet": "S", "key_columns": ["key"],
                                         "numeric_columns": ["value"],
                                         "required_rows": [["one"], ["one"]], "evidence": "synthetic"}]}],
        }
        with self.assertRaisesRegex(InputError, "distinct"):
            review_package(config, archive({}))
        config["files"][0]["row_coverage"][0]["required_rows"] = [["one"]]
        config["files"][0]["row_coverage"][0]["key_columns"] = ["missing"]
        with self.assertRaisesRegex(InputError, "column"):
            review_package(config, archive({}))

    def test_xlsx_row_coverage_compares_selected_numeric_columns(self):
        config = {
            "archive_path": "package.zip", "evidence": "synthetic",
            "files": [{"name": "schedule.xlsx", "format": "xlsx",
                       "sheets": {"S": ["zone", "demand", "capacity"]},
                       "row_coverage": [{
                           "sheet": "S", "key_columns": ["zone"],
                           "numeric_columns": ["demand", "capacity"], "required_rows": [["Z1"], ["Z2"]],
                           "evidence": "synthetic required zones",
                           "comparisons": [{"demand_column": "demand", "capacity_column": "capacity",
                                            "evidence": "synthetic comparison basis"}],
                       }]}],
        }

        def payload(second):
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "S"
            sheet.append(["zone", "demand", "capacity"])
            sheet.append(["Z1", 10, 10])
            sheet.append(["Z2", *second])
            output = io.BytesIO()
            workbook.save(output)
            return archive({"schedule.xlsx": output.getvalue()})

        report = review_package(config, payload([11, 12]))
        self.assertEqual(report["comparison"], "structure_matches")
        self.assertEqual(report["row_coverage"][0]["comparisons"][0]["evidence"],
                         "synthetic comparison basis")
        issues = review_package(config, payload([13, 12]))["issues"]
        self.assertTrue(any("demand exceeds capacity" in issue and "row 3" in issue for issue in issues), issues)
        issues = review_package(config, payload(["=13", 12]))["issues"]
        self.assertTrue(any("literal finite number" in issue for issue in issues), issues)
        config["files"][0]["row_coverage"][0]["comparisons"][0]["capacity_column"] = "zone"
        with self.assertRaisesRegex(InputError, "numeric columns"):
            review_package(config, payload([11, 12]))

    def test_numeric_comparison_checks_extra_rows(self):
        config = {
            "archive_path": "package.zip", "evidence": "synthetic",
            "files": [{"name": "schedule.xlsx", "format": "xlsx",
                       "sheets": {"S": ["zone", "demand", "capacity"]},
                       "row_coverage": [{
                           "sheet": "S", "key_columns": ["zone"],
                           "numeric_columns": ["demand", "capacity"], "required_rows": [["Z1"]],
                           "evidence": "synthetic required zones",
                           "comparisons": [{"demand_column": "demand", "capacity_column": "capacity",
                                            "evidence": "synthetic comparison"}],
                       }]}],
        }
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "S"
        sheet.append(["zone", "demand", "capacity"])
        sheet.append(["Z1", 1, 2])
        sheet.append(["extra", 3, 2])
        output = io.BytesIO()
        workbook.save(output)
        report = review_package(config, archive({"schedule.xlsx": output.getvalue()}))
        self.assertEqual(report["comparison"], "issues_found")
        self.assertTrue(any("row 3" in issue and "demand exceeds capacity" in issue
                            for issue in report["issues"]))

    def test_xlsx_row_coverage_dispatch_reports_missing_rows(self):
        config = {
            "archive_path": "package.zip", "evidence": "synthetic",
            "files": [{"name": "schedule.xlsx", "format": "xlsx", "sheets": {"S": ["key", "value"]},
                       "row_coverage": [{"sheet": "S", "key_columns": ["key"], "numeric_columns": ["value"],
                                         "required_rows": [["one"], ["two"]], "evidence": "synthetic"}]}],
        }
        workbook = Workbook()
        workbook.active.title = "S"
        workbook.active.append(["key", "value"])
        workbook.active.append(["one", 3])
        output = io.BytesIO()
        workbook.save(output)
        package = archive({"schedule.xlsx": output.getvalue()})

        class FakeSession:
            workdir = "/project"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return {"input.yaml": yaml.safe_dump(config).encode(), "package.zip": package}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "review_submission_package", {"input_path": "input.yaml", "output_path": "report.json"}))
        report = json.loads(session.writes["report.json"])
        self.assertIn("1 issues", message)
        self.assertEqual(report["row_coverage"][0]["missing_count"], 1)
        self.assertTrue(any("missing required row" in issue for issue in report["issues"]))

    def test_json_contract_detects_missing_or_wrong_type_fields(self):
        config = {
            "archive_path": "package.zip", "evidence": "synthetic owner JSON contract",
            "files": [{"name": "plan.json", "format": "json", "required_fields": {
                "pads_improved": "array", "rig_assignments": "object",
                "modulus_tests": "object", "pads": "object", "rigs_mobilised": "integer",
            }}],
        }
        wrong = {"improved_pads": {}, "rigs_mobilised": True}
        report = review_package(config, archive({"plan.json": json.dumps(wrong).encode()}))
        self.assertEqual(report["comparison"], "issues_found")
        for field in ("pads_improved", "rig_assignments", "modulus_tests", "pads"):
            self.assertTrue(any(field in issue and "missing" in issue for issue in report["issues"]))
        self.assertTrue(any("rigs_mobilised" in issue and "integer" in issue for issue in report["issues"]))
        valid = {"pads_improved": ["P1"], "rig_assignments": {"R1": ["P1"]},
                 "modulus_tests": {"P1": 1}, "pads": {"P1": {}}, "rigs_mobilised": 1}
        report = review_package(config, archive({"plan.json": json.dumps(valid).encode()}))
        self.assertEqual(report["comparison"], "structure_matches")

    def test_json_contract_rejects_malformed_duplicate_and_nonfinite_data(self):
        config = {"archive_path": "package.zip", "evidence": "synthetic contract",
                  "files": [{"name": "data.json", "format": "json",
                             "required_fields": {"value": "number"}}]}
        for payload in (b'{"value":', b'{"value": 1, "value": 2}', b'{"value": NaN}', b'{"value": 1e999}',
                        b'{"value": true}', b'["value"]', b'\xff'):
            with self.subTest(payload=payload):
                report = review_package(config, archive({"data.json": payload}))
                self.assertEqual(report["comparison"], "issues_found")
                self.assertTrue(report["issues"])

    def test_json_contract_rejects_invalid_specs(self):
        config = {"archive_path": "package.zip", "evidence": "synthetic contract",
                  "files": [{"name": "data.json", "format": "json",
                             "required_fields": {"value": "invalid"}}]}
        with self.assertRaisesRegex(InputError, "unsupported JSON type"):
            review_package(config, archive({"data.json": b'{"value": 1}'}))

    def test_valid_package_and_missing_or_extra_files(self):
        config, files = example()
        report = review_package(config, archive(files))
        self.assertEqual(report["comparison"], "structure_matches")
        self.assertEqual(set(report["checked_files"]), set(files))
        del files["plan.dxf"]
        files["extra.txt"] = b"extra"
        report = review_package(config, archive(files))
        self.assertEqual(report["comparison"], "issues_found")
        self.assertIn("plan.dxf: required file missing", report["issues"])
        self.assertIn("extra.txt: unexpected archive member", report["issues"])

    def test_bad_formats_and_headers_are_not_accepted(self):
        config, files = example()
        config["files"][0]["sheets"] = {"Schedule": ["id", "wrong"], "Other": ["field"]}
        files.update({"plan.dxf": b"not dxf", "calculations.pdf": b"not pdf",
                      "design_basis.md": b"  "})
        issues = review_package(config, archive(files))["issues"]
        for expected in ("headers differ", "missing sheet Other", "invalid or unreadable dxf",
                         "invalid or unreadable pdf", "Markdown file is empty"):
            self.assertTrue(any(expected in issue for issue in issues), (expected, issues))

    def test_duplicate_archive_entries_and_bad_contract(self):
        config, files = example()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as result:
            result.writestr("a", "1")
            with self.assertWarns(UserWarning):
                result.writestr("a", "2")
        self.assertIn("duplicate member", review_package(config, buffer.getvalue())["issues"][0])
        config["files"].append(config["files"][0])
        with self.assertRaisesRegex(InputError, "distinct"):
            review_package(config, archive(files))

    def test_extra_sheets_and_columns_are_visible(self):
        config, files = example()
        book = Workbook()
        book.active.title = "Schedule"
        book.active.append(["id", "value", "extra"])
        book.create_sheet("Unrequested")
        stream = io.BytesIO()
        book.save(stream)
        files["schedule.xlsx"] = stream.getvalue()
        issues = review_package(config, archive(files))["issues"]
        self.assertTrue(any("unexpected sheet Unrequested" in issue for issue in issues))
        self.assertTrue(any("headers differ" in issue for issue in issues))

    def test_key_value_sheets_check_values_and_allow_extra_sheets(self):
        config, files = example()
        config["files"][0] = {
            "name": "schedule.xlsx", "format": "xlsx",
            "sheets": {"Scenarios": ["hours"]},
            "key_value_sheets": {"Design": {"Load": "number", "Method": "string"}},
            "allow_extra_sheets": True,
        }

        def workbook(rows):
            book = Workbook()
            book.active.title = "Design"
            for row in rows:
                book.active.append(row)
            book.create_sheet("Scenarios").append(["hours"])
            book.create_sheet("Notes")
            stream = io.BytesIO()
            book.save(stream)
            return stream.getvalue()

        files["schedule.xlsx"] = workbook([["Load", 820], ["Method", "loss-factor"], ["Extra", 1]])
        self.assertEqual(review_package(config, archive(files))["comparison"], "structure_matches")
        files["schedule.xlsx"] = workbook([["Load", True], ["Load", 820], ["Method", "=1+1"]])
        issues = review_package(config, archive(files))["issues"]
        self.assertTrue(any("duplicate" in issue and "Load" in issue for issue in issues), issues)
        self.assertTrue(any("Load" in issue and "number" in issue for issue in issues), issues)
        self.assertTrue(any("Method" in issue and "string" in issue for issue in issues), issues)
        files["schedule.xlsx"] = workbook([["Load", 820]])
        issues = review_package(config, archive(files))["issues"]
        self.assertTrue(any("missing" in issue and "Method" in issue for issue in issues), issues)
        del config["files"][0]["sheets"]
        files["schedule.xlsx"] = workbook([["Load", 820], ["Method", "loss-factor"]])
        self.assertEqual(review_package(config, archive(files))["comparison"], "structure_matches")
        config["files"][0]["key_value_sheets"]["Missing"] = {"x": "number"}
        issues = review_package(config, archive(files))["issues"]
        self.assertTrue(any("missing sheet Missing" in issue for issue in issues), issues)

    def test_csv_headers_and_readability(self):
        config = {"archive_path": "package.zip", "evidence": "synthetic contract",
                  "files": [{"name": "table.csv", "format": "csv", "headers": ["id", "value"]}]}
        self.assertEqual(review_package(config, archive({"table.csv": b"id,value\n1,2\n"}))["comparison"],
                         "structure_matches")
        for payload, expected in [(b"value,id\n2,1\n", "headers differ"),
                                  (b'id,value\n1,"unterminated\n', "invalid or unreadable csv"),
                                  (b'\xff', "invalid or unreadable csv")]:
            issues = review_package(config, archive({"table.csv": payload}))["issues"]
            self.assertTrue(any(expected in issue for issue in issues), issues)

    def test_contract_uses_csv_schema_and_xlsx_template(self):
        config, files = example()
        config["files"][0] = {"name": "schedule.xlsx", "format": "xlsx", "template_path": "template.xlsx"}
        config["files"].append({"name": "table.csv", "format": "csv", "schema_path": "table.schema.json"})
        files["table.csv"] = b"id,value\n1,2\n"
        sources = {"template.xlsx": files["schedule.xlsx"],
                   "table.schema.json": b'{"columns": ["id", "value"]}'}
        report = review_package(config, archive(files), sources)
        self.assertEqual(report["comparison"], "structure_matches")
        self.assertEqual({source["path"] for source in report["contract_sources"]}, set(sources))
        files["table.csv"] = b"id,wrong\n1,2\n"
        book = Workbook()
        book.active.title = "Wrong"
        book.active.append(["id", "value"])
        stream = io.BytesIO()
        book.save(stream)
        files["schedule.xlsx"] = stream.getvalue()
        issues = review_package(config, archive(files), sources)["issues"]
        self.assertTrue(any("CSV headers differ" in issue for issue in issues))
        self.assertTrue(any("missing sheet Schedule" in issue for issue in issues))

    def test_template_contract_errors_are_explicit(self):
        config = {"archive_path": "package.zip", "evidence": "test",
                  "files": [{"name": "table.csv", "format": "csv", "schema_path": "schema.json"}]}
        with self.assertRaisesRegex(InputError, "source bytes not supplied"):
            review_package(config, archive({}))
        with self.assertRaisesRegex(InputError, "invalid CSV schema"):
            review_package(config, archive({}), {"schema.json": b"not JSON"})
        config["files"][0]["headers"] = ["id"]
        with self.assertRaisesRegex(InputError, "exactly one"):
            review_package(config, archive({}), {"schema.json": b'{"columns":["id"]}'})

    def test_dispatch_reads_and_protects_contract_source(self):
        config = {"archive_path": "package.zip", "evidence": "test",
                  "files": [{"name": "table.csv", "format": "csv", "schema_path": "schema.json"}]}

        class FakeSession:
            workdir = "/project"

            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return {"input": yaml.safe_dump(config).encode(), "package.zip": archive({"table.csv": b"id\n1\n"}),
                        "schema.json": b'{"columns":["id"]}'}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool(
            "review_submission_package", {"input_path": "input", "output_path": "report.json"}))
        self.assertIn("structure_matches", message)
        message = asyncio.run(agent.run_tool(
            "review_submission_package", {"input_path": "input", "output_path": "/project/schema.json"}))
        self.assertIn("error:", message)
        self.assertNotIn("/project/schema.json", session.writes)

    def test_harness_dispatch_reports_issues_and_protects_archive(self):
        config, files = example()
        config["files"].append({"name": "plan.json", "format": "json",
                                "required_fields": {"rig_assignments": "object"}})
        files["plan.json"] = b'{"improved_pads": {}}'

        class FakeSession:
            workdir = "/project"

            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return {"input": yaml.safe_dump(config).encode(), "package.zip": archive(files)}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        del files["plan.dxf"]
        message = asyncio.run(Agent(session).run_tool(
            "review_submission_package", {"input_path": "input", "output_path": "report.json"}))
        self.assertIn("issues_found", message)
        issues = json.loads(session.writes["report.json"])["issues"]
        self.assertTrue(any("plan.dxf" in issue for issue in issues))
        self.assertTrue(any("rig_assignments" in issue and "missing" in issue for issue in issues))
        session.writes.clear()
        message = asyncio.run(Agent(session).run_tool(
            "review_submission_package", {"input_path": "input", "output_path": "/project/package.zip"}))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})


if __name__ == "__main__":
    unittest.main()
