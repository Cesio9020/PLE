"""Tests for cross-format project document inventory and search."""

from __future__ import annotations

import io
import unittest
import zipfile

from openpyxl import Workbook
from openpyxl.comments import Comment
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject

from engineering.common.document_search import search_project_documents
from engineering.common.validation import InputError


def _make_docx_with_comments_and_del() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "word/document.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body>"
                "<w:p><w:r><w:t>ADDENDUM 2 - Basis of Design</w:t></w:r></w:p>"
                "<w:p><w:r><w:t>Design pressure is 150 psi </w:t></w:r>"
                "<w:del><w:r><w:delText>125 psi</w:delText></w:r></w:del></w:p>"
                "</w:body></w:document>"
            ),
        )
        z.writestr(
            "word/header1.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:p><w:r><w:t>REV B - SUPERSEDED BY REV C</w:t></w:r></w:p>"
                "</w:hdr>"
            ),
        )
        z.writestr(
            "word/comments.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:comment w:id="1" w:author="EOR" w:date="2026-05-01T10:00:00Z">'
                "<w:p><w:r><w:t>HOLD POINT: Witness test required before energization.</w:t></w:r></w:p>"
                "</w:comment></w:comments>"
            ),
        )
    return buf.getvalue()


def _make_xlsx_with_hidden_sheet_and_comment() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "Item"
    ws["B1"] = "Limit"
    ws["A2"] = "MaxTemp"
    ws["B2"] = 85
    ws["B2"].comment = Comment("Revised to 75 C per RFI-14", "Reviewer")

    hidden = wb.create_sheet("HiddenNotes")
    hidden.sheet_state = "hidden"
    hidden["A1"] = "Catch22: Pump B requires written permit before flush."
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_pdf_with_annotation() -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    annot = DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"),
        NameObject("/Subtype"): NameObject("/Text"),
        NameObject("/Rect"): ArrayObject([NumberObject(50), NumberObject(700), NumberObject(70), NumberObject(720)]),
        NameObject("/T"): TextStringObject("Inspector"),
        NameObject("/Subj"): TextStringObject("RFI-9"),
        NameObject("/Contents"): TextStringObject("Do not energize until breaker trip curve verified."),
    })
    page[NameObject("/Annots")] = ArrayObject([annot])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_eml() -> bytes:
    return (
        b"From: eor@example.com\r\n"
        b"To: pm@example.com\r\n"
        b"Date: Tue, 10 Jun 2026 09:00:00 +0000\r\n"
        b"Subject: RFI-14 Amendment\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Please note the earlier test curve is VOID for Lot 3.\r\n"
    )


class DocumentSearchTests(unittest.TestCase):
    def test_inventory_detects_comments_annotations_hidden_sheets_and_status_flags(self):
        files = {
            "specs/basis.docx": _make_docx_with_comments_and_del(),
            "calcs/limits.xlsx": _make_xlsx_with_hidden_sheet_and_comment(),
            "drawings/markup.pdf": _make_pdf_with_annotation(),
            "mail/rfi14.eml": _make_eml(),
            "ignore.bin": b"\x00\x01\x02",
        }
        inv = search_project_documents(files, mode="inventory")
        self.assertEqual(inv["files_indexed"], 4)
        self.assertEqual(inv["files_skipped"], 1)

        by_path = {d["path"]: d for d in inv["documents"]}
        self.assertIn("ADDENDUM", by_path["specs/basis.docx"]["status_flags"])
        self.assertIn("SUPERSEDED", by_path["specs/basis.docx"]["status_flags"])
        self.assertEqual(by_path["specs/basis.docx"]["annotation_or_comment_count"], 1)
        self.assertEqual(by_path["specs/basis.docx"]["tracked_deletions_count"], 1)

        self.assertEqual(by_path["calcs/limits.xlsx"]["hidden_sheets"], ["HiddenNotes"])
        self.assertEqual(by_path["calcs/limits.xlsx"]["annotation_or_comment_count"], 1)

        self.assertEqual(by_path["drawings/markup.pdf"]["annotation_or_comment_count"], 1)
        self.assertIn("RFI", by_path["mail/rfi14.eml"]["status_flags"])
        self.assertIn("VOID", by_path["mail/rfi14.eml"]["status_flags"])

    def test_query_finds_docx_comments_deletions_xlsx_hidden_and_pdf_annots(self):
        files = {
            "specs/basis.docx": _make_docx_with_comments_and_del(),
            "calcs/limits.xlsx": _make_xlsx_with_hidden_sheet_and_comment(),
            "drawings/markup.pdf": _make_pdf_with_annotation(),
            "mail/rfi14.eml": _make_eml(),
        }
        res_energize = search_project_documents(files, mode="query", query="energize|energization", regex=True)
        paths = {m["path"] for m in res_energize["matches"]}
        self.assertEqual(paths, {"specs/basis.docx", "drawings/markup.pdf"})
        locs = {m["locator"] for m in res_energize["matches"]}
        self.assertTrue(any("comment #1" in loc for loc in locs))
        self.assertTrue(any("annot Text" in loc for loc in locs))

        res_hidden = search_project_documents(files, mode="query", query="Catch22")
        self.assertEqual(len(res_hidden["matches"]), 1)
        self.assertIn("[hidden]", res_hidden["matches"][0]["locator"])

        res_comment = search_project_documents(files, mode="query", query="RFI-14")
        self.assertEqual({m["path"] for m in res_comment["matches"]}, {"calcs/limits.xlsx", "mail/rfi14.eml"})

        res_del = search_project_documents(files, mode="query", query="125 psi")
        self.assertEqual(len(res_del["matches"]), 1)
        self.assertIn("[DEL:125 psi]", res_del["matches"][0]["snippet"])

    def test_invalid_inputs(self):
        with self.assertRaises(InputError):
            search_project_documents({}, mode="invalid")
        with self.assertRaises(InputError):
            search_project_documents({}, mode="query", query="")
        with self.assertRaises(InputError):
            search_project_documents({}, mode="query", query="[unclosed", regex=True)


if __name__ == "__main__":
    unittest.main()
