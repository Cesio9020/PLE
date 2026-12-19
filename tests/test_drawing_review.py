"""Tests for partial drawing review and view-level impact tracing."""

import asyncio
import io
import json
import unittest

import yaml
from pypdf import PdfWriter
from pypdf.annotations import Rectangle
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, TextStringObject

from engineering.common.visual_geometry.drawing_review import extract_review_markups, trace_drawing_impacts
from engineering.common.validation import InputError
from harness import Agent


LOG = b"""<markup_log package="BP-2">
<comment id="C1" markup_ref="M1"><author>Reviewer</author><significance>HIGH</significance></comment>
<comment id="C2" markup_ref="M2"><author>Other</author></comment>
</markup_log>"""


def pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
        })
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 6 Tf 1 0 0 1 20 55 Tm (A) Tj 1 0 0 1 10 40 Tm (S-501) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    for identifier, rect in [("M1", (40, 35, 60, 65)), ("OTHER", (10, 10, 20, 20))]:
        annotation = Rectangle(rect=rect)
        annotation[NameObject("/NM")] = TextStringObject(identifier)
        annotation[NameObject("/T")] = TextStringObject("Reviewer")
        annotation[NameObject("/Contents")] = TextStringObject("Review note")
        writer.add_annotation(page, annotation)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def extraction_input():
    return {"review_log_path": "log.xml", "drawings": [{
        "sheet": "S-101", "pdf_path": "sheet.pdf", "views": [
            {"id": "1", "page": 1, "bounds": [0, 0, 50, 100], "evidence": "box 1"},
            {"id": "2", "page": 1, "bounds": [50, 0, 100, 100], "evidence": "box 2"},
        ],
    }]}


def graph_input():
    def n(sheet, view):
        return {"sheet": sheet, "view": view}
    return {
        "package": "BP-2", "coverage_evidence": "reviewed sample only",
        "views": [n("S-501", "A"), n("M-101", "1"), n("E-101", "2"), n("M-101", "2")],
        "references": [
            {"from": n("M-101", "1"), "to": n("S-501", "A"), "evidence": "M-101 view 1"},
            {"from": n("E-101", "2"), "to": n("M-101", "1"), "evidence": "E-101 view 2"},
            {"from": n("S-501", "A"), "to": n("E-101", "2"), "evidence": "S-501 view A"},
        ],
        "changed_views": [n("S-501", "A")],
    }


class DrawingReviewTests(unittest.TestCase):
    def test_extract_exact_matches_ambiguity_and_text_candidates(self):
        result = extract_review_markups(extraction_input(), LOG, {"sheet.pdf": pdf()})
        first, missing = result["comments"]
        self.assertEqual(first["match_status"], "unique")
        self.assertTrue(first["annotations"][0]["author_matches_log"])
        self.assertEqual(first["annotations"][0]["view_candidates"], ["1", "2"])
        self.assertEqual(missing["match_status"], "missing")
        self.assertEqual(result["unmatched_annotations"][0]["id"], "OTHER")
        candidate = result["callout_text_candidates"][0]
        self.assertEqual(candidate["target_sheet_text"], "S-501")
        self.assertEqual(candidate["source_view_candidates"], ["1"])
        self.assertEqual(candidate["nearby_view_label_candidates"][0]["text"], "A")

    def test_duplicate_annotation_ids_are_not_silently_matched(self):
        data = extraction_input()
        data["drawings"].append({"sheet": "S-102", "pdf_path": "second.pdf"})
        result = extract_review_markups(data, LOG, {"sheet.pdf": pdf(), "second.pdf": pdf()})
        self.assertEqual(result["comments"][0]["match_status"], "multiple")
        self.assertEqual(len(result["comments"][0]["annotations"]), 2)

    def test_reject_bad_inputs_and_unavailable_drawing(self):
        with self.assertRaisesRegex(InputError, "DTD"):
            extract_review_markups(extraction_input(), b"<!DOCTYPE x><markup_log/>", {})
        data = extraction_input()
        data["drawings"][0]["views"][0]["bounds"] = [0, 0, 0, 1]
        with self.assertRaisesRegex(InputError, "increasing bounds"):
            extract_review_markups(data, LOG, {"sheet.pdf": pdf()})
        with self.assertRaisesRegex(InputError, "PDF bytes missing"):
            extract_review_markups(extraction_input(), LOG, {})

    def test_transitive_view_graph_with_cycle(self):
        result = trace_drawing_impacts(graph_input())
        self.assertEqual(result["changed_sheets"], ["S-501"])
        self.assertEqual(result["impacted_sheets"], ["E-101", "M-101"])
        views = {(x["sheet"], x["view"]): x for x in result["affected_views"]}
        self.assertNotIn(("M-101", "2"), views)
        self.assertEqual(len(views[("E-101", "2")]["reference_path_to_change"]), 2)
        self.assertEqual(views[("E-101", "2")]["reference_path_to_change"][0]["evidence"],
                         "E-101 view 2")
        data = graph_input()
        data["references"][0]["to"]["view"] = "missing"
        with self.assertRaisesRegex(InputError, "endpoints"):
            trace_drawing_impacts(data)

    def test_dispatch_and_source_overwrite_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.sources = {"input.yaml": yaml.safe_dump(extraction_input()).encode(),
                                "graph.yaml": yaml.safe_dump(graph_input()).encode(),
                                "log.xml": LOG, "sheet.pdf": pdf()}
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return self.sources[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        agent = Agent(session)
        answer = asyncio.run(agent.run_tool("extract_review_markups",
                             {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("callouts and view ownership require review", answer)
        self.assertEqual(json.loads(session.writes["out.json"])["comments"][0]["match_status"], "unique")
        answer = asyncio.run(agent.run_tool("extract_review_markups",
                             {"input_path": "input.yaml", "output_path": "./sheet.pdf"}))
        self.assertIn("output_path must differ", answer)
        answer = asyncio.run(agent.run_tool("trace_drawing_impacts",
                             {"input_path": "graph.yaml", "output_path": "graph.json"}))
        self.assertIn("reference coverage is unverified", answer)
        self.assertEqual(json.loads(session.writes["graph.json"])["impacted_sheets"],
                         ["E-101", "M-101"])


if __name__ == "__main__":
    unittest.main()
