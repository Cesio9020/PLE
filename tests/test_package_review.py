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

    def test_harness_dispatch_reports_issues_and_protects_archive(self):
        config, files = example()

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
        self.assertIn("plan.dxf", json.loads(session.writes["report.json"])["issues"][0])
        session.writes.clear()
        message = asyncio.run(Agent(session).run_tool(
            "review_submission_package", {"input_path": "input", "output_path": "/project/package.zip"}))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})


if __name__ == "__main__":
    unittest.main()
