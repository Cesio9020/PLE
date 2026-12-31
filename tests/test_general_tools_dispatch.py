"""End-to-end harness dispatch tests for the 5 new general common tools."""

from __future__ import annotations

import asyncio
import json
import unittest

from harness import Agent
from tests.test_document_search import _make_docx_with_comments_and_del, _make_xlsx_with_hidden_sheet_and_comment
from tests.test_drawing_aids import pdf_with
from tests.test_dxf_inspect import _sample_dxf
from tests.test_file_diff import _simple_ifc
from tests.test_ifc_connectivity import _build_piping_ifc


class FakeSession:
    workdir = "/project"

    def __init__(self, files: dict[str, bytes]):
        self.files = files
        self.writes: dict[str, bytes | str] = {}

    async def log(self, _message: str) -> None:
        pass

    async def read_file(self, path: str) -> bytes:
        for key in (path, path.removeprefix("/project/"), "/project/" + path.lstrip("/")):
            if key in self.files:
                return self.files[key]
        raise FileNotFoundError(path)

    async def write_file(self, path: str, content: bytes | str) -> int:
        self.writes[path] = content
        return len(content)


class GeneralToolsDispatchTests(unittest.TestCase):
    def test_search_project_documents_dispatch_and_overwrite_guard(self):
        files = {
            "/project/specs/basis.docx": _make_docx_with_comments_and_del(),
            "/project/calcs/limits.xlsx": _make_xlsx_with_hidden_sheet_and_comment(),
        }
        session = FakeSession(files)
        agent = Agent(session)
        out = asyncio.run(agent.run_tool(
            "search_project_documents",
            {"mode": "inventory", "paths": ["specs/basis.docx", "calcs/limits.xlsx"], "output_path": "out/inv.json"},
        ))
        self.assertIn("Indexed 2 document(s)", out)
        self.assertIn("1 with hidden Excel sheets", out)
        self.assertIn("out/inv.json", session.writes)

        q = asyncio.run(agent.run_tool(
            "search_project_documents",
            {"mode": "query", "query": "Catch22", "paths": ["calcs/limits.xlsx"]},
        ))
        self.assertIn("1 match(es)", q)

        err = asyncio.run(agent.run_tool(
            "search_project_documents",
            {"mode": "inventory", "paths": ["specs/basis.docx"], "output_path": "specs/basis.docx"},
        ))
        self.assertIn("error:", err)

    def test_inspect_dxf_geometry_dispatch(self):
        session = FakeSession({"/project/plan.dxf": _sample_dxf()})
        agent = Agent(session)
        out = asyncio.run(agent.run_tool(
            "inspect_dxf_geometry",
            {
                "dxf_path": "plan.dxf",
                "spatial_checks": [{"layer_a": "PIPES", "layer_b": "WALLS", "mode": "touch"}],
                "output_path": "dxf_report.json",
            },
        ))
        self.assertIn("Spatial checks: 1", out)
        self.assertIn("dxf_report.json", session.writes)
        err = asyncio.run(agent.run_tool("inspect_dxf_geometry", {"dxf_path": "plan.dxf", "output_path": "plan.dxf"}))
        self.assertIn("error:", err)

    def test_diff_engineering_files_pdf_queues_image_and_ifc_structural_diff(self):
        pdf_a = pdf_with(b"2 w 40 40 m 200 40 l S BT /F1 12 Tf 40 80 Td (OLD 10) Tj ET")
        pdf_b = pdf_with(b"2 w 40 40 m 200 40 l S 250 40 m 350 120 l S BT /F1 12 Tf 40 80 Td (NEW 20) Tj ET")
        ifc_a, _ = _simple_ifc(0.0, "P1", False)
        ifc_b, _ = _simple_ifc(0.5, "P1", True)
        session = FakeSession({
            "/project/a.pdf": pdf_a, "/project/b.pdf": pdf_b,
            "/project/a.ifc": ifc_a, "/project/b.ifc": ifc_b,
        })
        agent = Agent(session)

        out_pdf = asyncio.run(agent.run_tool(
            "diff_engineering_files",
            {"path_a": "a.pdf", "path_b": "b.pdf", "output_path": "diff.png"},
        ))
        self.assertIn("Visual diff image is supplied in the following user message.", out_pdf)
        self.assertEqual(len(agent.pending_images), 1)
        self.assertTrue(agent.pending_images[0][1].startswith("data:image/png;base64,"))
        self.assertTrue(session.writes["diff.png"].startswith(b"\x89PNG"))

        out_ifc = asyncio.run(agent.run_tool(
            "diff_engineering_files",
            {"path_a": "a.ifc", "path_b": "b.ifc", "output_path": "ifc_diff.json"},
        ))
        self.assertIn("+1 added", out_ifc)
        self.assertIn("1 geometry changes", out_ifc)
        self.assertEqual(json.loads(session.writes["ifc_diff.json"])["added_count"], 1)

    def test_check_ifc_connectivity_and_extract_pdf_tables_dispatch(self):
        ifc_raw, _ = _build_piping_ifc()
        pdf_raw = pdf_with(
            b"BT /F1 10 Tf 40 200 Td (ID) Tj 140 0 Td (KW) Tj ET "
            b"BT /F1 10 Tf 40 180 Td (P1) Tj 140 0 Td (50) Tj ET"
        )
        session = FakeSession({"/project/pipes.ifc": ifc_raw, "/project/sched.pdf": pdf_raw})
        agent = Agent(session)

        out_conn = asyncio.run(agent.run_tool(
            "check_ifc_connectivity",
            {"ifc_path": "pipes.ifc", "ifc_classes": ["IfcPipeSegment"], "min_slope_pct": 1.0},
        ))
        self.assertIn("2 connected component(s)", out_conn)
        self.assertIn("Slope outliers: 1", out_conn)

        out_tbl = asyncio.run(agent.run_tool(
            "extract_pdf_tables",
            {"pdf_path": "sched.pdf", "output_path": "tables.json"},
        ))
        self.assertIn("1 table(s)", out_tbl)
        saved = json.loads(session.writes["tables.json"])
        self.assertEqual(saved["tables"][0]["header"], ["ID", "KW"])


if __name__ == "__main__":
    unittest.main()
