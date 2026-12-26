"""Tests for looking up register citations in their documents."""

import asyncio
import csv
import io
import json
import unittest
from unittest.mock import patch
import zipfile

from openpyxl import Workbook
import taskbridge
import yaml

from engineering.common.register_review import review_register
from engineering.common.validation import InputError
from harness import Agent

SPEC = """Contents
9.7 Convergence .......... 12
4 General
9.7 Convergence
The change between levels shall not exceed 5 percent of 1,200 plf.
9.8 Deflection
See Section 12.4 for the drift limit.
Table 2 Reports
4 bolts per panel
"""
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows([["id", "Document", "Clause", "Value"], *rows])
    return stream.getvalue().encode()


def config(**document):
    return {
        "register": {"path": "register.csv", "document_column": "document", "clause_column": "clause",
                     "value_column": "value"},
        "documents": [{"path": "SPEC-1_Criteria.txt", "names": ["SPEC-1"], **document}],
    }


def review(rows, data=None, source=SPEC.encode()):
    data = data or config()
    path = data["documents"][0]["path"]
    return review_register(data, {"register.csv": csv_bytes(rows), path: source})


def docx(paragraphs, number_format):
    body = "".join(f"<w:p><w:pPr><w:numPr><w:numId w:val='1'/></w:numPr></w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"
                   for text in paragraphs)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("word/document.xml",
                         f"<w:document xmlns:w='{WORD_NS}'><w:body>{body}</w:body></w:document>")
        archive.writestr("word/numbering.xml",
                         f"<w:numbering xmlns:w='{WORD_NS}'><w:abstractNum w:abstractNumId='0'><w:lvl w:ilvl='0'>"
                         f"<w:numFmt w:val='{number_format}'/></w:lvl></w:abstractNum>"
                         "<w:num w:numId='1'><w:abstractNumId w:val='0'/></w:num></w:numbering>")
    return stream.getvalue()


def pdf(line):
    stream = f"BT /F1 12 Tf 72 720 Td ({line}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R "
        b"/Resources << /Font << /F1 4 0 R >> >> >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]
    contents, offsets = b"%PDF-1.4\n", []
    for index, item in enumerate(objects, 1):
        offsets.append(len(contents))
        contents += b"%d 0 obj\n%s\nendobj\n" % (index, item)
    start = len(contents)
    contents += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % item for item in offsets)
    return contents + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % start


class RegisterReviewTests(unittest.TestCase):
    def test_found_missing_and_unsupplied_citations(self):
        report = review([
            ["1", "SPEC-1 Criteria", "Section 9.7", "5"], ["2", "SPEC-1", "§9.9", "5"],
            ["3", "OTHER-2", "1.1", ""], ["4", "SPEC-1", "", "5"], ["", "", "", ""],
        ])
        self.assertEqual([row["status"] for row in report["rows"]], [
            "clause_found_unverified", "clause_not_found", "document_not_supplied", "citation_incomplete",
        ])
        self.assertIn("shall not exceed 5 percent", report["rows"][0]["excerpt"])
        self.assertEqual(report["rows"][1]["missing_clauses"], ["9.9"])
        self.assertEqual([row["row"] for row in report["rows"]], [2, 3, 4, 5])
        self.assertEqual((report["row_count"], report["needs_review"]), (4, 3))

    def test_labels_ranges_revisions_and_bare_numbers(self):
        def row(clause):
            return review([["1", "SPEC-1", clause, ""]])["rows"][0]

        for clause in ("Table 2", "9.7-9.8", "9.7(a); 9.8", "Section 4 Rev 2", "4"):
            with self.subTest(clause=clause):
                self.assertEqual(row(clause)["status"], "clause_found_unverified")
        self.assertEqual(row("Table 3")["missing_clauses"], ["table 3"])
        self.assertEqual(row("9.7 and 9.70")["missing_clauses"], ["9.70"])
        self.assertEqual(row("Section 2")["status"], "clause_not_found")
        self.assertEqual(row("general remarks")["status"], "clause_not_recognized")

    def test_lettered_paragraph_checks_its_clause_and_is_flagged(self):
        report = review([["1", "SPEC-1", "4.g", ""], ["2", "SPEC-1", "Section 5.b", ""], ["3", "SPEC-1", "9.7", ""]])
        self.assertEqual([row["status"] for row in report["rows"]],
                         ["clause_found_unverified", "clause_not_found", "clause_found_unverified"])
        self.assertTrue(report["rows"][0]["subparagraph_not_checked"])
        self.assertEqual(report["rows"][1]["missing_clauses"], ["5"])
        self.assertEqual(report["needs_review"], 2)

    def test_one_damaged_document_does_not_stop_the_review(self):
        data = config()
        data["documents"].append({"path": "damaged.pdf", "names": ["DAMAGED"]})
        sources = {"register.csv": csv_bytes([["1", "SPEC-1", "9.7", ""], ["2", "DAMAGED", "1.1", ""]]),
                   "SPEC-1_Criteria.txt": SPEC.encode(), "damaged.pdf": b"%PDF"}
        with patch("engineering.common.register_review.PdfReader", side_effect=TypeError("damaged")):
            report = review_register(data, sources)
        self.assertEqual([row["status"] for row in report["rows"]],
                         ["clause_found_unverified", "document_unreadable"])

    def test_cross_references_and_absent_values_need_review(self):
        report = review([["1", "SPEC-1", "12.4", ""], ["2", "SPEC-1", "9.7", "1200"], ["3", "SPEC-1", "9.7", "7.5"]])
        self.assertEqual(report["rows"][0]["only_mentioned_in_text"], ["12.4"])
        self.assertNotIn("numbers_not_near_clause", report["rows"][1])
        self.assertEqual(report["rows"][2]["numbers_not_near_clause"], ["7.5"])
        self.assertEqual(report["needs_review"], 2)

    def test_superseded_ambiguous_and_unreadable_documents(self):
        rows = [["1", "SPEC-1", "9.7", ""]]
        self.assertEqual(review(rows, config(use="not_governing"))["rows"][0]["status"], "document_not_governing")
        self.assertEqual(review(rows, source=None)["rows"][0]["status"], "document_unreadable")
        self.assertEqual(review(rows, source=b"  ")["rows"][0]["status"], "document_unreadable")
        data = config()
        data["documents"].append({"path": "old/SPEC-1_Rev0.txt", "names": ["SPEC-1"]})
        report = review_register(data, {"register.csv": csv_bytes(rows), "SPEC-1_Criteria.txt": SPEC.encode(),
                                        "old/SPEC-1_Rev0.txt": SPEC.encode()})
        self.assertEqual(report["rows"][0]["status"], "document_ambiguous")

    def test_automatic_word_numbering_is_not_reported_as_a_missing_clause(self):
        rows = [["1", "SPEC-1", "9.7", ""]]
        data = config(path="spec.docx")
        self.assertEqual(review(rows, data, docx(["Convergence"], "decimal"))["rows"][0]["status"],
                         "clause_not_confirmed")
        self.assertEqual(review(rows, data, docx(["Convergence"], "bullet"))["rows"][0]["status"],
                         "clause_not_found")
        self.assertEqual(review(rows, data, docx(["9.7 Convergence"], "bullet"))["rows"][0]["status"],
                         "clause_found_unverified")

    def test_pdf_text_is_searched(self):
        report = review([["1", "SPEC-1", "9.7", "5"], ["2", "SPEC-1", "9.9", ""]], config(path="spec.pdf"),
                        pdf("9.7 Limit is 5 percent"))
        self.assertEqual([row["status"] for row in report["rows"]], ["clause_found_unverified", "clause_not_found"])

    def test_invalid_register_configuration_is_rejected(self):
        for change in ({"clause_column": "missing"}, {"path": "register.pdf"}, {"unknown": 1}):
            data = config()
            data["register"].update(change)
            with self.subTest(change=change), self.assertRaises(InputError):
                review_register(data, {"register.csv": csv_bytes([]), "register.pdf": b"x",
                                       "SPEC-1_Criteria.txt": b"x"})

    def test_dispatch_reads_packaged_workbook_and_survives_a_large_document(self):
        workbook = Workbook()
        workbook.active.title = "Register"
        for row in (["document", "clause"], ["SPEC-1", "9.7"], ["BIG", "1.1"]):
            workbook.active.append(row)
        stream = io.BytesIO()
        workbook.save(stream)
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("register.xlsx", stream.getvalue())
        data = {
            "register": {"path": "final.zip", "archive_member": "register.xlsx", "sheet": "Register",
                         "document_column": "document", "clause_column": "clause"},
            "documents": [{"path": "SPEC-1.txt"}, {"path": "BIG.pdf"}],
        }

        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                files = {"in.yaml": yaml.safe_dump(data).encode(), "/work/final.zip": package.getvalue(),
                         "/work/SPEC-1.txt": SPEC.encode()}
                if path not in files:
                    raise taskbridge.TaskError("over the limit")
                return files[path]

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("review_source_claims",
                                             {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("1 of 2 register rows need review", message)
        self.assertEqual([row["status"] for row in json.loads(session.writes["out.json"])["rows"]],
                         ["clause_found_unverified", "document_unreadable"])
        message = asyncio.run(agent.run_tool("review_source_claims",
                                             {"input_path": "in.yaml", "output_path": "./final.zip"}))
        self.assertIn("output_path must differ", message)


if __name__ == "__main__":
    unittest.main()
