"""Tests for coordinate-based vector PDF table and annotation extraction."""

from __future__ import annotations

import io
import unittest

from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject

from engineering.common.validation import InputError
from engineering.common.visual_geometry.pdf_tables import extract_pdf_tables
from tests.test_drawing_aids import pdf_with


class PdfTablesTests(unittest.TestCase):
    def test_extracts_aligned_multi_column_schedule_and_crop(self):
        # 3-column schedule laid out at x=40, x=180, x=320 pt across 4 rows (y=200, 180, 160, 140 pt).
        content = (
            b"BT /F1 10 Tf "
            b"40 200 Td (Panel) Tj 140 0 Td (Voltage) Tj 140 0 Td (Amps) Tj ET "
            b"BT /F1 10 Tf "
            b"40 180 Td (MDP-1) Tj 140 0 Td (480V) Tj 140 0 Td (1200) Tj ET "
            b"BT /F1 10 Tf "
            b"40 160 Td (LP-1A) Tj 140 0 Td (208V) Tj 140 0 Td (225) Tj ET "
            b"BT /F1 10 Tf "
            b"40 140 Td (RP-2B) Tj 140 0 Td (208V) Tj 140 0 Td (100) Tj ET "
            b"BT /F1 10 Tf 40 40 Td (Footer note outside table) Tj ET"
        )
        raw = pdf_with(content)
        report = extract_pdf_tables("panel_schedule.pdf", raw)
        self.assertEqual(report["page_count"], 1)
        self.assertEqual(report["table_count"], 1)
        tbl = report["tables"][0]
        self.assertEqual(tbl["column_count"], 3)
        self.assertEqual(tbl["header"], ["Panel", "Voltage", "Amps"])
        self.assertEqual(
            tbl["rows"],
            [["MDP-1", "480V", "1200"], ["LP-1A", "208V", "225"], ["RP-2B", "208V", "100"]],
        )

        # Restricting via crop_px to only the upper half excludes the footer and still extracts the table
        cropped = extract_pdf_tables("panel_schedule.pdf", raw, crop_px=[0, 0, 1440, 400])
        self.assertEqual(cropped["table_count"], 1)
        self.assertFalse(any("Footer" in ln for ln in cropped["raw_lines_by_page"]["1"]))

    def test_extracts_pdf_annotations(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        annot = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/FreeText"),
            NameObject("/Rect"): ArrayObject([NumberObject(10), NumberObject(10), NumberObject(200), NumberObject(40)]),
            NameObject("/T"): TextStringObject("Reviewer"),
            NameObject("/Contents"): TextStringObject("Verify 480V breaker AIC rating."),
        })
        page[NameObject("/Annots")] = ArrayObject([annot])
        buf = io.BytesIO()
        writer.write(buf)
        report = extract_pdf_tables("marked.pdf", buf.getvalue())
        self.assertEqual(report["annotation_count"], 1)
        self.assertEqual(report["annotations"][0]["author"], "Reviewer")
        self.assertIn("480V breaker", report["annotations"][0]["contents"])

    def test_invalid_inputs(self):
        raw = pdf_with(b"")
        with self.assertRaises(InputError):
            extract_pdf_tables("bad.pdf", b"not a pdf")
        with self.assertRaises(InputError):
            extract_pdf_tables("p.pdf", raw, pages=[2])
        with self.assertRaises(InputError):
            extract_pdf_tables("p.pdf", raw, col_gap_px=0)


if __name__ == "__main__":
    unittest.main()
