from __future__ import annotations

from io import BytesIO
import json
import unittest

from openpyxl import Workbook

from engineering.common.self_check.documents import Document, Table, read_document
from engineering.common.self_check.registers import index_source_documents, register_issues


def _xlsx_bytes(sheets: dict[str, list[list[object]]]) -> bytes:
    wb = Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(name)
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


class RegisterSelfCheckTests(unittest.TestCase):
    def test_detects_empty_csv_xlsx_and_json_registers(self):
        csv_headers = b"Requirement ID,Requirement,Source Document,Clause\n"
        xlsx_empty = _xlsx_bytes({"Requirements_Register": [["Req ID", "Requirement", "Source", "Clause"]]})
        json_empty = json.dumps({"requirements_register": []}).encode()
        files = [
            ("output/requirements_register.csv", csv_headers, read_document("requirements_register.csv", csv_headers)),
            ("output/package.xlsx", xlsx_empty, read_document("package.xlsx", xlsx_empty)),
            ("output/register.json", json_empty, read_document("register.json", json_empty)),
        ]
        issues = register_issues([], [], files)
        self.assertEqual(len(issues), 3, issues)
        self.assertTrue(any("requirements_register.csv" in i and "0 data rows" in i for i in issues))
        self.assertTrue(any("package.xlsx (Requirements_Register)" in i and "0 data rows" in i for i in issues))
        self.assertTrue(any("register.json (requirements_register)" in i and "0 rows" in i for i in issues))

    def test_flags_duplicates_placeholders_superseded_unknown_and_missing_clauses(self):
        spec_text = (
            "PROJECT SPECIFICATION SPEC-01\n"
            "Section 3.2.1 Minimum design load shall be 40 psf across all bays.\n"
            "Table 4-2 lists allowable deflection limits and drift criteria for framing.\n"
            "Section 5.1 Thermal insulation requirements apply to all exterior chilled lines.\n"
        )
        old_text = (
            "DRAFT - SUPERSEDED BY SPEC-01\n"
            "Section 2.1 Old preliminary criterion that no longer governs the design.\n"
        )
        sources = index_source_documents([
            Document("specs/SPEC-01.pdf", spec_text, []),
            Document("specs/BOD_Draft_Rev0.pdf", old_text, []),
        ])
        reg_doc = Document(
            "output/requirements_register.csv",
            "",
            [Table(
                "csv",
                ["Req ID", "Requirement", "Source Document", "Clause"],
                [
                    ["R01", "Minimum design load 40 psf", "SPEC-01.pdf", "Section 3.2.1"],
                    ["R02", "Deflection limit", "SPEC-01.pdf", "Table 4-2"],
                    ["R02", "Duplicate ID entry", "ASCE 7-16", "Section 26.5"],  # external std OK, dup ID flagged
                    ["R03", "Missing clause ref", "SPEC-01.pdf", "Section 9.9.9"],
                    ["R04", "Superseded doc", "BOD_Draft_Rev0.pdf", "Section 2.1"],
                    ["R05", "Hallucinated file", "Addendum_99.pdf", "Section 1.1"],
                    ["R06", "Unfinished source", "TBD", "Section 1.0"],
                ],
            )],
        )
        issues = register_issues([reg_doc], sources)
        joined = "\n".join(issues)
        self.assertIn("duplicate requirement IDs: R02", joined)
        self.assertIn("missing or placeholder source citation on R06", joined)
        self.assertIn("non-current status word", joined)
        self.assertIn("BOD_Draft_Rev0.pdf", joined)
        self.assertIn("not matched in scanned sources", joined)
        self.assertIn("Addendum_99.pdf", joined)
        self.assertNotIn("ASCE 7-16", joined)
        self.assertIn("9.9.9 not found in SPEC-01.pdf", joined)
        self.assertNotIn("3.2.1", joined)
        self.assertNotIn("4-2", joined)

    def test_clean_register_raises_no_issues_and_tiny_register_warns_recall(self):
        docs = [
            Document(f"docs/Doc_{i}.txt", f"Document {i}\nSection 1.{i} Requirement text " + ("details " * 20), [])
            for i in range(1, 10)
        ]
        sources = index_source_documents(docs)
        tiny_reg = Document(
            "output/requirements_register.xlsx",
            "",
            [Table("Register", ["ID", "Requirement", "Source", "Section"], [
                ["R1", "Req 1", "Doc_1.txt", "Section 1.1"],
                ["R2", "Req 2", "Doc_2.txt", "Section 1.2"],
            ])],
        )
        issues = register_issues([tiny_reg], sources)
        self.assertEqual(len(issues), 1)
        self.assertIn("only 2 requirement row(s) filed across 9 project documents", issues[0])

        full_reg = Document(
            "output/requirements_register.xlsx",
            "",
            [Table("Register", ["ID", "Requirement", "Source", "Section"], [
                [f"R{i}", f"Req {i}", f"Doc_{i}.txt", f"Section 1.{i}"] for i in range(1, 6)
            ])],
        )
        self.assertEqual(register_issues([full_reg], sources), [])


if __name__ == "__main__":
    unittest.main()
