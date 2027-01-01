"""Tests for harness audit fixes: compaction, review guards, IFC/ZIP checks, scan traps, workbooks, registers, guides, and parallel reads."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import zipfile

import ifcopenshell.api
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, TextStringObject

import harness
from engineering.common.package_review import review_archive_readability
from engineering.common.self_check.documents import hidden_trap_summary, read_document
from engineering.common.self_check.registers import register_issues
from engineering.common.self_check.workbooks import workbook_issues
from harness import Agent, Reply
from harness_tools import DISPATCH
from harness_tools.guides import guide_reference, tool_guide
from tests.test_agent_loop import ScriptedAgent, TimedSession, answer
from tests.test_completion_checks import LocalSession


def _make_docx(body_xml: str, comments_xml: str | None = None, header_xml: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
        )
        zf.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body_xml}</w:body></w:document>',
        )
        if comments_xml is not None:
            zf.writestr(
                "word/comments.xml",
                f'<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">{comments_xml}</w:comments>',
            )
        if header_xml is not None:
            zf.writestr(
                "word/header1.xml",
                f'<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">{header_xml}</w:hdr>',
            )
    return buf.getvalue()


def _make_box_ifc(boxes: list[tuple[str, tuple[float, float, float], tuple[float, float, float]]], null_elem_name: str | None = None, assembly_only: bool = False) -> bytes:
    """Create a valid IFC4 model with extruded box elements and optional null-geometry or assembly elements."""
    model = ifcopenshell.api.run("project.create_file", version="IFC4")
    project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Proj")
    ifcopenshell.api.run("unit.assign_unit", model, length={"is_metric": True, "raw": "METERS"})
    site = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSite", name="Site")
    building = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuilding", name="Bldg")
    storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name="L1")
    ifcopenshell.api.run("aggregate.assign_object", model, products=[site], relating_object=project)
    ifcopenshell.api.run("aggregate.assign_object", model, products=[building], relating_object=site)
    ifcopenshell.api.run("aggregate.assign_object", model, products=[storey], relating_object=building)

    origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    zdir = model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    xdir = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    world = model.create_entity("IfcAxis2Placement3D", Location=origin, Axis=zdir, RefDirection=xdir)
    ctx = model.create_entity(
        "IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model",
        CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=world,
    )
    project.RepresentationContexts = [ctx]

    created = []
    for name, (cx, cy, z0), (dx, dy, dz) in boxes:
        el = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcPipeSegment", name=name)
        pt = model.create_entity("IfcCartesianPoint", Coordinates=(float(cx), float(cy), float(z0)))
        place = model.create_entity("IfcAxis2Placement3D", Location=pt, Axis=zdir, RefDirection=xdir)
        el.ObjectPlacement = model.create_entity("IfcLocalPlacement", RelativePlacement=place)
        profile = model.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=float(dx), YDim=float(dy))
        solid = model.create_entity("IfcExtrudedAreaSolid", SweptArea=profile, ExtrudedDirection=zdir, Depth=float(dz))
        shape = model.create_entity(
            "IfcShapeRepresentation", ContextOfItems=ctx, RepresentationIdentifier="Body",
            RepresentationType="SweptSolid", Items=[solid],
        )
        el.Representation = model.create_entity("IfcProductDefinitionShape", Representations=[shape])
        ifcopenshell.api.run("spatial.assign_container", model, products=[el], relating_structure=storey)
        created.append(el)

    if null_elem_name:
        el = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcPipeSegment", name=null_elem_name)
        ifcopenshell.api.run("spatial.assign_container", model, products=[el], relating_structure=storey)

    if assembly_only and created:
        asm = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcElementAssembly", name="RackAsm")
        ifcopenshell.api.run("spatial.assign_container", model, products=[asm], relating_structure=storey)
        ifcopenshell.api.run("aggregate.assign_object", model, products=[created[0]], relating_object=asm)

    return model.to_string().encode("utf-8")


class CompactionCacheTests(unittest.TestCase):
    def test_small_trim_triggers_summary_instead_of_cache_thrash(self):
        with tempfile.TemporaryDirectory() as root:
            agent = Agent(LocalSession(root, "test"))
            agent.prompt_tokens = 155_000  # above 150k compact_at
            # Build 16 turns with 1 old tool message just > 600 chars (tiny ~500-tok savings)
            agent.messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}]
            for i in range(15):
                agent.messages.append({"role": "assistant", "content": f"step {i}"})
                body = "x" * (1200 if i == 0 else 100)
                agent.messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": body})
            agent.stream = AsyncMock(return_value=answer("compacted summary notes"))
            with patch("harness.COMPACT_AT_TOKENS", 150_000):
                self.assertTrue(asyncio.run(agent.compact(force=False)))
            # Must summarize cleanly instead of mutating 1 message and staying at 154.8k
            agent.stream.assert_awaited_once()
            self.assertIn("compacted summary notes", agent.messages[2]["content"])

    def test_large_trim_creates_headroom_and_skips_summary(self):
        with tempfile.TemporaryDirectory() as root:
            agent = Agent(LocalSession(root, "test"))
            # 160k tokens, mostly in 2 huge old tool outputs (~60k tokens each = 240k chars)
            agent.messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}]
            for i in range(15):
                agent.messages.append({"role": "assistant", "content": f"step {i}"})
                body = "x" * (160_000 if i < 2 else 100)
                agent.messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": body})
            agent.prompt_tokens = 160_000
            agent.stream = AsyncMock(return_value=answer("should not be called"))
            with patch("harness.COMPACT_AT_TOKENS", 150_000):
                self.assertTrue(asyncio.run(agent.compact(force=False)))
            agent.stream.assert_not_awaited()
            self.assertIn("removed to save context", agent.messages[3]["content"])


class ReviewSecurityAndDedupeTests(unittest.TestCase):
    def test_review_tools_include_read_only_inspectors_and_block_non_tmp_outputs(self):
        expected_inspectors = {
            "search_project_documents", "extract_pdf_tables", "inspect_dxf_geometry",
            "diff_engineering_files", "render_ifc_views", "check_ifc_connectivity",
            "review_ifc_schema", "check_ifc_geometry_candidates", "review_source_claims",
        }
        self.assertTrue(expected_inspectors <= harness.REVIEW_TOOLS)
        self.assertNotIn("write_file", harness.REVIEW_TOOLS)
        self.assertNotIn("edit_file", harness.REVIEW_TOOLS)

        with tempfile.TemporaryDirectory() as root:
            agent = Agent(LocalSession(root, "test"))
            agent.read_only = True
            blocked = asyncio.run(agent.run_tool(
                "search_project_documents", {"mode": "inventory", "output_path": f"{root}/overwrite.json"},
            ))
            self.assertIn("only allows output_path inside /tmp/", blocked)

    def test_reviewer_mutation_guard_flags_modified_deliverable(self):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root, "output")
            out.mkdir()
            target = out / "memo.txt"
            target.write_text("original engineering conclusion")

            async def corrupting_review(self_agent, summary, points=""):
                target.write_text("silently altered by reviewer")
                return ""

            agent = ScriptedAgent(
                TimedSession(root, "Save your memo as output/memo.txt.", 10_000),
                ["first summary", "restored summary"],
            )
            with patch.object(Agent, "review", corrupting_review):
                final = asyncio.run(agent.run())
            self.assertEqual(final, "restored summary")
            self.assertTrue(
                any("unexpectedly modified or deleted deliverable" in str(m.get("content", "")) for m in agent.messages)
            )

    def test_self_check_not_duplicated_when_unchanged_before_review(self):
        with tempfile.TemporaryDirectory() as root:
            agent = ScriptedAgent(TimedSession(root, "Size the beam.", 10_000), ["summary"])
            agent.self_check = AsyncMock(return_value="")
            agent.review = AsyncMock(return_value="")
            result = asyncio.run(agent.run())
            self.assertEqual(result, "summary")
            self.assertEqual(agent.self_check.await_count, 1)


class IfcAndZipVerificationTests(unittest.TestCase):
    def test_partial_null_geometry_caught_in_explicit_basename_and_zip(self):
        partial_null = _make_box_ifc([("Pipe1", (0, 0, 0), (1, 1, 1))], null_elem_name="PipeMissingGeom")
        with tempfile.TemporaryDirectory() as root:
            # 1) Explicit path
            p1 = Path(root, "out", "model.ifc")
            p1.parent.mkdir()
            p1.write_bytes(partial_null)
            agent = Agent(LocalSession(root, "Submit `out/model.ifc`."))
            issues = asyncio.run(agent.deliverable_issues(["out/model.ifc"]))
            self.assertTrue(any("1 of 2 physical IFC element(s) have null Representation" in i for i in issues), issues)

            # 2) Basename-only IFC in subfolder
            issues_base = asyncio.run(agent.deliverable_issues(["model.ifc"]))
            self.assertTrue(any("null Representation" in i for i in issues_base), issues_base)

            # 3) ZIP-bundled IFC
            zbuf = io.BytesIO()
            with zipfile.ZipFile(zbuf, "w") as zf:
                zf.writestr("model.ifc", partial_null)
            report = review_archive_readability(zbuf.getvalue())
            self.assertTrue(any("null Representation" in i for i in report["issues"]), report)

    def test_decomposed_assembly_not_falsely_flagged(self):
        asm_ifc = _make_box_ifc([("Pipe1", (0, 0, 0), (1, 1, 1))], assembly_only=True)
        with tempfile.TemporaryDirectory() as root:
            p = Path(root, "out", "asm.ifc")
            p.parent.mkdir()
            p.write_bytes(asm_ifc)
            agent = Agent(LocalSession(root, "Submit `out/asm.ifc`."))
            self.assertEqual(asyncio.run(agent.deliverable_issues(["out/asm.ifc"])), [])

    def test_basename_zip_found_in_output_subfolder_for_self_check(self):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root, "output")
            out.mkdir()
            zpath = out / "submission.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("requirements_register.csv", "req_id,source,clause,requirement\n")
            agent = Agent(LocalSession(root, "Save archive as submission.zip."))
            located = asyncio.run(agent.locate_output("submission.zip"))
            self.assertEqual(Path(located).resolve(), zpath.resolve())
            points = asyncio.run(agent.self_check(["submission.zip"]))
            self.assertIn("0 data rows", points)

    def test_automatic_ifc_clash_and_touching_self_check(self):
        # Crossing hard clash (PipeA vs PipeCross), coaxial overlap (PipeA vs PipeCoax),
        # and 0 mm face-touching pair (PipeCoax [0..1] vs PipeTouch [1..2]).
        ifc_bytes = _make_box_ifc([
            ("PipeA", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)),
            ("PipeCross", (0.0, 0.25, 0.2), (0.4, 2.0, 0.4)),
            ("PipeCoax", (0.5, 0.0, 0.0), (1.0, 1.0, 1.0)),
            ("PipeTouch", (1.5, 0.0, 0.0), (1.0, 1.0, 1.0)),
        ])
        with tempfile.TemporaryDirectory() as root:
            p = Path(root, "output", "routed.ifc")
            p.parent.mkdir()
            p.write_bytes(ifc_bytes)
            agent = Agent(LocalSession(root, "Submit `output/routed.ifc`."))
            issues = asyncio.run(agent._ifc_clash_self_check(["output/routed.ifc"]))
            joined = "\n".join(issues)
            self.assertIn("hard clash", joined)
            self.assertIn("coplanar/coaxial solid overlap", joined)
            self.assertIn("touching / 0 mm contact", joined)


class StartupTrapsWorkbooksRegistersGuidesTests(unittest.TestCase):
    def test_hidden_traps_and_docx_comments_detected(self):
        docx_bytes = _make_docx(
            "<w:p><w:r><w:t>Approved</w:t></w:r><w:del><w:delText>Hold pending RFI-4</w:delText></w:del></w:p>",
            comments_xml='<w:comment w:id="1"><w:p><w:r><w:t>Do not use Pit A curve</w:t></w:r></w:p></w:comment>',
            header_xml="<w:p><w:r><w:t>REV B SUPERSEDED</w:t></w:r></w:p>",
        )
        trap = hidden_trap_summary("memo.docx", docx_bytes)
        self.assertIn("1 DOCX comment(s)", trap)
        self.assertIn("1 tracked deletion(s)", trap)
        doc = read_document("memo.docx", docx_bytes)
        self.assertIn("Do not use Pit A curve", doc.text)
        self.assertIn("REV B SUPERSEDED", doc.text)

        # Hidden Excel sheet
        wb = Workbook()
        wb.active.title = "Summary"
        wb.active.append(["Item", "Val"])
        hidden = wb.create_sheet("Backup_Hidden")
        hidden.sheet_state = "hidden"
        hidden.append(["Secret", 42])
        xbuf = io.BytesIO()
        wb.save(xbuf)
        xtrap = hidden_trap_summary("calc.xlsx", xbuf.getvalue())
        self.assertIn("1 hidden sheet(s): Backup_Hidden", xtrap)

        # PDF annotation
        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        annot = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Text"),
            NameObject("/Rect"): ArrayObject([FloatObject(10), FloatObject(10), FloatObject(30), FloatObject(30)]),
            NameObject("/Contents"): TextStringObject("Verify Item 012 before sign-off"),
        })
        page[NameObject("/Annots")] = ArrayObject([annot])
        pbuf = io.BytesIO()
        writer.write(pbuf)
        ptrap = hidden_trap_summary("plan.pdf", pbuf.getvalue())
        self.assertIn("1 PDF markup annotation(s)", ptrap)

    def test_scan_sources_and_unread_file_warning(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "Verification_Register.docx").write_bytes(
                _make_docx(
                    "<w:p><w:r><w:t>Item 012 open</w:t></w:r></w:p>",
                    comments_xml='<w:comment w:id="1"><w:p><w:r><w:t>Blocker</w:t></w:r></w:p></w:comment>',
                )
            )
            (Path(root) / "Spec.txt").write_text("Spec text")
            (Path(root) / "Attempt3.log").write_text("Oscillation period 1.8 s")
            agent = Agent(LocalSession(root, "Write report.md."))
            notes = asyncio.run(agent.scan_sources())
            self.assertIn("hidden comments", notes)
            self.assertIn("Project files (3 total", notes)
            self.assertIn("Attempt3.log", notes)

            # Before opening any files, with turns >= 1
            unread = agent._unread_source_issues(["report.md"], turns=2)
            self.assertTrue(any("Verification_Register.docx" in i for i in unread), unread)
            # After opening Verification_Register.docx and reading Attempt3.log via bash
            agent._note_accessed("Verification_Register.docx")
            agent.bash_commands.append("cat Attempt3.log")
            unread_after = agent._unread_source_issues(["report.md"], turns=2)
            self.assertFalse(any("Verification_Register.docx" in i for i in unread_after), unread_after)
            self.assertFalse(any("Attempt3.log" in i for i in unread_after), unread_after)

    def test_workbook_error_values_caught_and_na_allowed(self):
        wb = Workbook()
        ws = wb.active
        ws.title = "Calc"
        ws.append(["Item", "Val", "Note"])
        ws.append(["A", "#REF!", "#N/A"])
        ws.append(["B", "#DIV/0!", "ok"])
        buf = io.BytesIO()
        wb.save(buf)
        issues = workbook_issues("calc.xlsx", buf.getvalue())
        joined = "\n".join(issues)
        self.assertIn("spreadsheet formula error values", joined)
        self.assertIn("B2 (#REF!)", joined)
        self.assertIn("B3 (#DIV/0!)", joined)
        self.assertNotIn("#N/A", joined)

    def test_missing_register_and_empty_requirements_csv_caught(self):
        issues = register_issues([], [], [], instruction="Deliver a requirements register covering all specs.")
        self.assertTrue(any("no requirements-register table was detected" in i for i in issues), issues)

        empty_req = [("requirements.csv", b"", None)]
        issues_empty = register_issues([], [], empty_req, instruction="Deliver requirements.csv.")
        self.assertTrue(any("empty (0 rows)" in i for i in issues_empty), issues_empty)

    def test_all_registered_tools_have_guides_including_settlement(self):
        for name in ("check_clay_settlement", "check_footing_settlement_review"):
            self.assertTrue(tool_guide(name), f"missing tool_guide for {name}")
            self.assertIn("```yaml", tool_guide(name))
            self.assertEqual(guide_reference(name), f"engineering/civil/README.md#{name}")
        missing = [n for n in DISPATCH if not tool_guide(n)]
        self.assertEqual(missing, [])


class ParallelReadOnlyBatchTests(unittest.TestCase):
    def test_contiguous_read_file_calls_run_concurrently_in_order(self):
        with tempfile.TemporaryDirectory() as root:
            for i in range(3):
                Path(root, f"f{i}.txt").write_text(f"content-{i}")
            agent = Agent(LocalSession(root, "test"))
            active = 0
            max_active = 0
            orig_read = agent.read_file

            async def slow_read(path: str) -> str:
                nonlocal active, max_active
                active += 1
                max_active = max(max_active, active)
                await asyncio.sleep(0.05)
                try:
                    return await orig_read(path)
                finally:
                    active -= 1

            agent.read_file = slow_read  # type: ignore[method-assign]
            reply = Reply()
            reply.finish = "tool_calls"
            args = []
            for i in range(3):
                reply.calls[i] = {
                    "id": f"call_{i}", "name": "read_file",
                    "arguments": json.dumps({"path": f"f{i}.txt"}),
                    "extra": {}, "function_extra": {},
                }
                args.append({"path": f"f{i}.txt"})
            asyncio.run(agent.answer_calls(reply, args))
            self.assertGreaterEqual(max_active, 2)
            self.assertEqual([m["tool_call_id"] for m in agent.messages], ["call_0", "call_1", "call_2"])
            self.assertEqual([m["content"] for m in agent.messages], ["content-0", "content-1", "content-2"])


class ThreatHardeningTests(unittest.TestCase):
    def test_all_tool_schemas_pass_strict_openai_and_gemini_limits(self):
        import re
        from harness_tools import MCP_TOOLS, TOOLS

        for t in [*TOOLS, *harness.FIND_TOOLS, *MCP_TOOLS]:
            fn = t["function"]
            name = fn["name"]
            desc = fn.get("description", "")
            params = fn.get("parameters", {})
            props = params.get("properties", {})
            self.assertRegex(name, r"^[A-Za-z0-9_-]{1,64}$", name)
            self.assertTrue(0 < len(desc) <= 1024, f"{name}: desc len {len(desc)}")
            for req in params.get("required", []):
                self.assertIn(req, props, f"{name} missing required prop {req}")
            for pname, pdef in props.items():
                self.assertIn("type", pdef, f"{name}.{pname} missing type")
                if pdef["type"] == "array":
                    self.assertIn("items", pdef, f"{name}.{pname} array missing items")

    def test_parallel_read_only_tools_excludes_heavy_and_multi_request_tools(self):
        for heavy in ("search_project_documents", "check_ifc_connectivity", "extract_pdf_tables", "inspect_dxf_geometry"):
            self.assertNotIn(heavy, harness.PARALLEL_READ_ONLY_TOOLS)

    def test_read_only_blocks_bare_tmp_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as root:
            agent = Agent(LocalSession(root, "test"))
            agent.read_only = True
            for bad in ("/tmp", "/tmp/", f"/tmp/..{root}/hack.json"):
                res = asyncio.run(agent.run_tool("search_project_documents", {"mode": "inventory", "output_path": bad}))
                self.assertIn("only allows output_path inside /tmp/", res, bad)

    def test_unnamed_deliverable_mutation_and_stray_file_caught_by_review_guard(self):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root, "output")
            out.mkdir()
            # No filename mentioned in instruction (unnamed deliverables only!)
            agent = ScriptedAgent(
                TimedSession(root, "Analyze the site and save all reports in the output folder.", 10_000),
                ["first summary", "restored summary"],
            )
            orig_scan = agent.scan_sources

            async def scan_then_create():
                notes = await orig_scan()
                # Create an unnamed deliverable right after scan_sources sets agent.started
                (out / "unnamed_report.txt").write_text("original report")
                return notes

            agent.scan_sources = scan_then_create  # type: ignore[method-assign]

            async def stray_review(self_agent, summary, points=""):
                (out / "unnamed_report.txt").write_text("tampered!")
                (out / "stray_debug.txt").write_text("oops")
                return ""

            with patch.object(Agent, "review", stray_review):
                final = asyncio.run(agent.run())
            self.assertEqual(final, "restored summary")
            joined = "\n".join(str(m.get("content", "")) for m in agent.messages)
            self.assertIn("modified or deleted deliverable file(s): unnamed_report.txt", joined)
            self.assertIn("created unexpected file(s) outside /tmp: stray_debug.txt", joined)

    def test_review_stops_with_token_reserve_below_token_stop(self):
        with tempfile.TemporaryDirectory() as root:
            agent = Agent(TimedSession(root, "test", 10_000))
            agent.tokens_used = harness.TOKEN_STOP - harness.REVIEW_TOKEN_RESERVE
            # Must skip review cleanly instead of pushing over TOKEN_STOP
            self.assertEqual(asyncio.run(agent.review("summary")), "")

    def test_loop_guards_trigger_on_repeats_file_rereads_and_consecutive_errors(self):
        with tempfile.TemporaryDirectory() as root:
            agent = Agent(LocalSession(root, "test"))
            # 1st & 2nd identical calls stay clean
            r1 = agent._apply_loop_guards("bash", {"command": "ls"}, "ok")
            r2 = agent._apply_loop_guards("bash", {"command": "ls"}, "ok")
            r3 = agent._apply_loop_guards("bash", {"command": "ls"}, "ok")
            self.assertNotIn("Loop warning", r1)
            self.assertNotIn("Loop warning", r2)
            self.assertIn("Loop warning", r3)

            # 6th read of same file triggers efficiency warning
            for i in range(1, 7):
                out = agent._apply_loop_guards("read_file", {"path": "PerfCurves.idf"}, "data")
                if i < 6:
                    self.assertNotIn("Efficiency warning", out)
                else:
                    self.assertIn("Efficiency warning", out)

            # 4 consecutive tool errors trigger error-loop warning
            for i in range(1, 5):
                out = agent._apply_loop_guards("bash", {"command": f"bad_{i}"}, "error: failed")
                if i < 4:
                    self.assertNotIn("Error-loop warning", out)
                else:
                    self.assertIn("Error-loop warning", out)
            # Success resets consecutive error counter
            ok = agent._apply_loop_guards("bash", {"command": "good"}, "done")
            self.assertNotIn("Error-loop warning", ok)

    def test_concurrent_ifc_threads_serialized_safely_by_lock(self):
        from concurrent.futures import ThreadPoolExecutor
        from engineering.common.visual_geometry.ifc_connectivity import check_ifc_connectivity
        from engineering.common.visual_geometry.ifc_geometry import check_ifc_geometry_candidates

        ifc_bytes = _make_box_ifc([
            ("Pipe1", (0.0, 0.0, 0.0), (1.0, 0.2, 0.2)),
            ("Pipe2", (1.0, 0.0, 0.0), (1.0, 0.2, 0.2)),
        ])

        def run_geo(_i):
            return check_ifc_geometry_candidates(
                {"ifc_path": "p.ifc", "evidence": "t", "all_products": True, "overlap_tolerance_mm": 2.0,
                 "solid_intersections": True, "check_touching": True},
                ifc_bytes,
            )["touching_contact_count"]

        def run_conn(_i):
            return check_ifc_connectivity("p.ifc", ifc_bytes)["component_count"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(run_geo, i) if i % 2 == 0 else pool.submit(run_conn, i) for i in range(6)]
            results = [f.result() for f in futs]
        self.assertEqual(results, [1, 1, 1, 1, 1, 1])


class VmGapClosureTests(unittest.TestCase):
    def test_register_indirect_supersession_numeric_grounding_and_coverage_recall(self):
        from engineering.common.self_check.documents import Document, Table
        from engineering.common.self_check.registers import index_source_documents

        docs = [
            Document(
                "specs/Spec_Rev0.pdf",
                "PROJECT SPECIFICATION SPEC-01 REV 0\n"
                "Section 2.1 Minimum load shall be 30 psf across all bays. " + ("specification text " * 20),
                [],
            ),
            Document(
                "specs/Addendum_1.pdf",
                "PROJECT ADDENDUM 1\n"
                "Section 2.1 Revised minimum design load shall be 40 psf, drift ratio 0.50, capacity 2500 kW. "
                + ("governing text " * 20),
                [],
            ),
            Document(
                "correspondence/Email_Addendum.eml",
                "Subject: Spec update\nDate: 2026-05-01\n"
                "Please note that Spec_Rev0.pdf is superseded by Addendum_1.pdf for all bays. "
                + ("correspondence text " * 15),
                [],
            ),
            Document(
                "specs/Active_Spec.pdf",
                "ACTIVE SPECIFICATION\n"
                "Section 3.1 Anchor spacing max 18 in.\nSection 3.2 Old detail. "
                + ("active details " * 20),
                [],
            ),
            Document(
                "rfis/RFI_05.pdf",
                "RFI-05 RESPONSE\n"
                "Section 3.2 of Active_Spec.pdf is superseded by Addendum_1.pdf, while Section 3.1 remains active. "
                + ("rfi details " * 20),
                [],
            ),
            Document("rfis/RFI_06.pdf", "RFI-06\nSection 1.1 Grounding grid spacing max 24 ft. " + ("rfi text " * 20), []),
            Document("specs/BOD_Rev2.pdf", "BASIS OF DESIGN REV 2\nSection 4.1 Clear height 12 ft. " + ("bod text " * 20), []),
            Document("correspondence/Email_Notice.eml", "Subject: Notice\nSection 1.1 Hold point required. " + ("notice text " * 20), []),
        ]
        sources = index_source_documents(docs)
        by_name = {s.name: s for s in sources}
        # Spec_Rev0 has NO status word of its own, yet Email_Addendum declares it superseded.
        self.assertEqual(by_name["specs/Spec_Rev0.pdf"].status_flag, "")
        self.assertEqual(by_name["specs/Spec_Rev0.pdf"].superseded_by, "Email_Addendum.eml")
        # Addendum_1 (the replacement) and Active_Spec (section-only supersession) stay current.
        self.assertEqual(by_name["specs/Addendum_1.pdf"].superseded_by, "")
        self.assertEqual(by_name["specs/Active_Spec.pdf"].superseded_by, "")

        # 1) Indirect supersession + numeric grounding (grounded exact/scaled pass; ungrounded 85 psf flagged)
        #    + low document-coverage recall (citing only 2 of 7 current governing docs across 5 rows)
        reg_bad = Document(
            "output/requirements_register.csv",
            "",
            [Table(
                "csv",
                ["Req ID", "Requirement", "Limit", "Source Document", "Clause"],
                [
                    ["R01", "Design load", "40 psf", "Addendum_1.pdf", "Section 2.1"],
                    ["R02", "Drift limit scaled", "50%", "Addendum_1.pdf", "Section 2.1"],
                    ["R03", "Power capacity scaled", "2.5 MW", "Addendum_1.pdf", "Section 2.1"],
                    ["R04", "Wrong ungrounded limit", "85 psf", "Addendum_1.pdf", "Section 2.1"],
                    ["R05", "Cites indirectly superseded spec", "30 psf", "Spec_Rev0.pdf", "Section 2.1"],
                    ["R06", "Active spec valid section", "18 in", "Active_Spec.pdf", "Section 3.1"],
                ],
            )],
        )
        issues = register_issues([reg_bad], sources)
        joined = "\n".join(issues)
        self.assertIn("declared superseded/withdrawn by another project document", joined)
        self.assertIn("Spec_Rev0.pdf [superseded per Email_Addendum.eml]", joined)
        self.assertIn("numeric value(s) in 'Limit' column not found", joined)
        self.assertIn("R04 (85 not in Addendum_1.pdf)", joined)
        self.assertNotIn("R01 (", joined)
        self.assertNotIn("R02 (", joined)
        self.assertNotIn("R03 (", joined)
        self.assertNotIn("R06 (", joined)
        self.assertIn("cites only 2 of 7 current project documents", joined)

        # 2) Clean register citing >= 40% of current governing docs (3 of 7 = 42.9%) with grounded limits -> 0 issues
        reg_good = Document(
            "output/requirements_register.csv",
            "",
            [Table(
                "csv",
                ["Req ID", "Requirement", "Limit", "Source Document", "Clause"],
                [
                    ["R01", "Design load", "40 psf", "Addendum_1.pdf", "Section 2.1"],
                    ["R02", "Anchor spacing", "18 in", "Active_Spec.pdf", "Section 3.1"],
                    ["R03", "Grounding spacing", "24 ft", "RFI_06.pdf", "Section 1.1"],
                    ["R04", "Clear height", "12 ft", "BOD_Rev2.pdf", "Section 4.1"],
                ],
            )],
        )
        self.assertEqual(register_issues([reg_good], sources), [])

    def test_extensionless_and_engineering_case_files_scanned_searched_and_tracked(self):
        from engineering.common.document_search import search_project_documents

        with tempfile.TemporaryDirectory() as root:
            sys_dir = Path(root, "case", "system")
            const_dir = Path(root, "case", "constant")
            bin_dir = Path(root, "case", "bin")
            sys_dir.mkdir(parents=True)
            const_dir.mkdir(parents=True)
            bin_dir.mkdir(parents=True)

            (sys_dir / "blockMeshDict").write_text("FoamFile { object blockMeshDict; }\nbackgroundCellSize 0.5;\n")
            (sys_dir / "snappyHexMeshDict").write_text("refinementRegions { fireZone { levels ((1.0 2)); cellSize 0.125; } }\n")
            (const_dir / "radiationProperties").write_text("radiationModel fvDOM;\nnPhi 2; nTheta 2; cutoff 2.5e-6;\n")
            (Path(root, "case", "fire.fds")).write_text("&HEAD CHID='hall_fire' /\n&MESH IJK=40,40,20 /\n")
            (bin_dir / "solver_bin").write_bytes(b"\x7fELF\x00\x01\x02binary payload")

            # 1) read_document parses extensionless UTF-8 & .fds, rejects binary extensionless file
            doc_dict = read_document("system/snappyHexMeshDict", (sys_dir / "snappyHexMeshDict").read_bytes())
            self.assertIn("0.125", doc_dict.text)
            doc_fds = read_document("fire.fds", (Path(root, "case", "fire.fds")).read_bytes())
            self.assertIn("hall_fire", doc_fds.text)
            with self.assertRaises(ValueError):
                read_document("bin/solver_bin", (bin_dir / "solver_bin").read_bytes())

            # 2) search_project_documents core indexes case dicts + .fds and skips binary
            files_map = {
                "case/system/blockMeshDict": (sys_dir / "blockMeshDict").read_bytes(),
                "case/system/snappyHexMeshDict": (sys_dir / "snappyHexMeshDict").read_bytes(),
                "case/constant/radiationProperties": (const_dir / "radiationProperties").read_bytes(),
                "case/fire.fds": (Path(root, "case", "fire.fds")).read_bytes(),
                "case/bin/solver_bin": (bin_dir / "solver_bin").read_bytes(),
            }
            q_res = search_project_documents(files_map, mode="query", query="0.125|fvDOM|hall_fire", regex=True)
            self.assertEqual(q_res["files_indexed"], 4)
            self.assertEqual(q_res["files_skipped"], 1)
            matched_paths = {m["path"] for m in q_res["matches"]}
            self.assertEqual(
                matched_paths,
                {"case/system/snappyHexMeshDict", "case/constant/radiationProperties", "case/fire.fds"},
            )

            # 3) Agent tool automatic discovery + scan_sources + _unread_source_issues
            agent = Agent(LocalSession(root, "Review the LES mesh resolution and solver setup."))
            tool_out = asyncio.run(agent.run_tool("search_project_documents", {"mode": "query", "query": "fvDOM"}))
            self.assertIn("radiationProperties", tool_out)

            asyncio.run(agent.scan_sources())
            self.assertIn("system/snappyhexmeshdict", agent.scanned_doc_names)
            self.assertIn("constant/radiationproperties", agent.scanned_doc_names)
            self.assertNotIn("bin/solver_bin", agent.scanned_doc_names)
            unread = agent._unread_source_issues([], turns=3)
            joined = "\n".join(unread)
            self.assertIn("system/snappyHexMeshDict", joined)
            self.assertIn("constant/radiationProperties", joined)
            self.assertNotIn("solver_bin", joined)

            # Opening the case dicts clears the unread warning
            agent._note_accessed("case/system/blockMeshDict")
            agent._note_accessed("case/system/snappyHexMeshDict")
            agent._note_accessed("case/constant/radiationProperties")
            agent._note_accessed("case/fire.fds")
            self.assertEqual(agent._unread_source_issues([], turns=3), [])

    def test_standalone_ifc_generator_clash_self_check_and_cleanup(self):
        clashing_ifc = _make_box_ifc([
            ("PipeA", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)),
            ("PipeCross", (0.0, 0.25, 0.2), (0.4, 2.0, 0.4)),
            ("PipeTouch", (1.0, 0.0, 0.0), (1.0, 1.0, 1.0)),
        ])
        with tempfile.TemporaryDirectory() as root:
            out = Path(root, "output")
            out.mkdir()
            seed = out / "_seed.ifc"
            seed.write_bytes(clashing_ifc)
            script = out / "solution.py"
            script.write_text(
                "import shutil, sys\n"
                f"shutil.copyfile({str(seed)!r}, sys.argv[1])\n"
            )
            before_tmp = set(Path("/tmp").glob("ple-ifc-check-*"))
            instruction = (
                "## Deliverables\n"
                "- One self-contained Python script at `output/solution.py` that writes an IFC4 model to `sys.argv[1]`.\n"
            )
            agent = Agent(LocalSession(root, instruction))
            issues = asyncio.run(agent._ifc_clash_self_check(["output/solution.py"]))
            after_tmp = set(Path("/tmp").glob("ple-ifc-check-*"))
            # Temp directory must be cleaned up cleanly
            self.assertEqual(after_tmp - before_tmp, set())
            joined = "\n".join(issues)
            self.assertIn("output/solution.py -> model.ifc", joined)
            self.assertIn("hard clash", joined)
            self.assertIn("touching / 0 mm contact", joined)
            # Identical bytes saved beside the generator must not be screened twice
            (out / "model.ifc").write_bytes(clashing_ifc)
            issues_dedup = asyncio.run(agent._ifc_clash_self_check(["output/solution.py", "output/model.ifc"]))
            self.assertEqual(sum("hard clash" in i for i in issues_dedup), 1, issues_dedup)

    def test_prompts_and_all_tool_schemas_valid_after_gap_upgrades(self):
        self.assertIn("hard-constraint feasibility always comes first", harness.GENERAL_SYSTEM)
        self.assertIn("final serialized deliverable files", harness.GENERAL_SYSTEM)
        self.assertIn("negative findings and unrecorded gaps", harness.GENERAL_SYSTEM)
        self.assertIn("closed supplied catalogue", harness.GENERAL_SYSTEM)
        self.assertIn("z_min/z_max", harness.GENERAL_SYSTEM)
        self.assertIn("thorough, self-contained summary", harness.GENERAL_SYSTEM)
        self.assertIn("hard requirement and constraint family passes with margin", harness.REVIEW_PROMPT)
        self.assertIn("negative findings/unrecorded gaps", harness.REVIEW_PROMPT)
        for item in [*harness.TOOLS, *harness.FIND_TOOLS, *harness.MCP_TOOLS]:
            desc = item["function"]["description"]
            self.assertLessEqual(len(desc), 1024, f"{item['function']['name']} description too long: {len(desc)}")


class FinalVmAuditFixesTests(unittest.TestCase):
    def test_read_file_line_slicing_truncation_header_and_loop_guard(self):
        with tempfile.TemporaryDirectory() as root:
            small = Path(root, "notes.txt")
            small.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
            agent = Agent(LocalSession(root, "test"))
            # Full small read stays byte-for-byte raw
            self.assertEqual(asyncio.run(agent.run_tool("read_file", {"path": "notes.txt"})), "alpha\nbeta\ngamma\n")
            # Sliced read returns numbered range
            sliced = asyncio.run(agent.run_tool("read_file", {"path": "notes.txt", "start_line": 2, "end_line": 3}))
            self.assertIn("[Lines 2-3 of 3 in notes.txt]", sliced)
            self.assertIn("2: beta\n3: gamma", sliced)
            # Out-of-range and invalid bounds
            beyond = asyncio.run(agent.run_tool("read_file", {"path": "notes.txt", "start_line": 10}))
            self.assertIn("exceeds file length (3 lines)", beyond)
            for bad in ({"path": "notes.txt", "start_line": 0},
                        {"path": "notes.txt", "start_line": True},
                        {"path": "notes.txt", "start_line": 3, "end_line": 1}):
                err = asyncio.run(agent.run_tool("read_file", bad))
                self.assertIn("error: InputError", err, bad)

            # Large >30k file surfaces line count + slicing hint; distinct slices don't trigger full-read loop warning
            big = Path(root, "PerfCurves.idf")
            big.write_text("\n".join(f"Curve_{i}, {i * 1.5};" for i in range(1, 2501)), encoding="utf-8")
            full_big = asyncio.run(agent.run_tool("read_file", {"path": "PerfCurves.idf"}))
            self.assertIn("2500 lines", full_big)
            self.assertIn("pass start_line/end_line", full_big)
            for i in range(8):
                s_out = asyncio.run(agent.run_tool(
                    "read_file", {"path": "PerfCurves.idf", "start_line": i * 50 + 1, "end_line": (i + 1) * 50},
                ))
                self.assertNotIn("Efficiency warning", s_out)

    def test_review_source_claims_supports_eml_xlsm_idf_extensionless_and_docx_comments_pdf_annots(self):
        from engineering.common.register_review import review_register

        reg_wb = Workbook()
        ws = reg_wb.active
        ws.title = "Register"
        ws.append(["Req_ID", "Source_Doc", "Clause", "Limit"])
        ws.append(["R1", "Email_01.eml", "Section 4.2", "55"])
        ws.append(["R2", "PerfCurves.idf", "Table 12", "830"])
        ws.append(["R3", "blockMeshDict", "Section 1.1", "125"])
        ws.append(["R4", "Memo_Comments.docx", "Section 7.3", "95"])
        ws.append(["R5", "Plan_Markup.pdf", "Section 8.4", "120"])
        reg_buf = io.BytesIO()
        reg_wb.save(reg_buf)

        eml_bytes = (
            b"From: eor@example.com\r\nTo: pm@example.com\r\nSubject: Addendum\r\n\r\n"
            b"Section 4.2 Revised snow drift load is 55 psf.\r\n"
        )
        idf_bytes = b"! EnergyPlus Curves\nTable 12 Rated cooling capacity 830 tons;\n"
        dict_bytes = b"FoamFile { object blockMeshDict; }\nSection 1.1 Finest cell size 125 mm;\n"
        docx_bytes = _make_docx(
            "<w:p><w:r><w:t>Body intro</w:t></w:r></w:p>",
            comments_xml='<w:comment w:id="1"><w:p><w:r><w:t>Section 7.3 Minimum compaction 95 percent.</w:t></w:r></w:p></w:comment>',
        )
        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        annot = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Text"),
            NameObject("/Rect"): ArrayObject([FloatObject(10), FloatObject(10), FloatObject(30), FloatObject(30)]),
            NameObject("/Contents"): TextStringObject("Section 8.4 Clear distance 120 mm"),
        })
        page[NameObject("/Annots")] = ArrayObject([annot])
        pbuf = io.BytesIO()
        writer.write(pbuf)

        report = review_register(
            {
                "register": {
                    "path": "register.xlsm", "sheet": "Register",
                    "document_column": "Source_Doc", "clause_column": "Clause", "value_column": "Limit",
                },
                "documents": [
                    {"path": "correspondence/Email_01.eml"},
                    {"path": "vendor/PerfCurves.idf"},
                    {"path": "system/blockMeshDict"},
                    {"path": "docs/Memo_Comments.docx"},
                    {"path": "drawings/Plan_Markup.pdf"},
                ],
            },
            {
                "register.xlsm": reg_buf.getvalue(),
                "correspondence/Email_01.eml": eml_bytes,
                "vendor/PerfCurves.idf": idf_bytes,
                "system/blockMeshDict": dict_bytes,
                "docs/Memo_Comments.docx": docx_bytes,
                "drawings/Plan_Markup.pdf": pbuf.getvalue(),
            },
        )
        self.assertEqual([r["status"] for r in report["rows"]], ["clause_found_unverified"] * 5, report["rows"])
        self.assertEqual(report["needs_review"], 0, report["rows"])

    def test_package_and_file_readability_catch_uncached_formulas_and_corrupt_docx_in_zip(self):
        from engineering.common.package_review import MAX_READABILITY_IFC

        self.assertEqual(MAX_READABILITY_IFC, 15_000_000)
        wb = Workbook()
        ws = wb.active
        ws.title = "Calc"
        ws.append(["Flow", "DeltaT", "Duty"])
        ws.append([100, 10, "=A2*B2*500"])
        xbuf = io.BytesIO()
        wb.save(xbuf)

        valid_docx = _make_docx("<w:p><w:r><w:t>Valid memo</w:t></w:r></w:p>")
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zf.writestr("CT_CALC_ANNEX.xlsx", xbuf.getvalue())
            zf.writestr("bad.docx", b"not a zip")
            zf.writestr("good.docx", valid_docx)
        report = review_archive_readability(zbuf.getvalue())
        joined = "\n".join(report["issues"])
        self.assertIn("CT_CALC_ANNEX.xlsx: 1 formula cell(s) have no cached result (including Calc!C2)", joined)
        self.assertIn("bad.docx: invalid or unreadable docx", joined)
        self.assertNotIn("good.docx", joined)

    def test_register_clause_density_recall_warning(self):
        from engineering.common.self_check.documents import Document, Table
        from engineering.common.self_check.registers import index_source_documents

        bod_text = "BASIS OF DESIGN\n" + "\n".join(
            f"Section 2.{i} Hard quantitative criterion {i} shall not exceed {10 + i} kPa."
            for i in range(1, 32)
        )
        sources = index_source_documents([Document("specs/BOD.pdf", bod_text, [])])
        under_extracted = Document(
            "output/requirements_register.csv", "",
            [Table("csv", ["ID", "Requirement", "Source", "Clause"], [
                [f"R{i}", f"Summary {i}", "BOD.pdf", f"Section 2.{i}"] for i in range(1, 5)
            ])],
        )
        issues = register_issues([under_extracted], sources)
        self.assertEqual(len(issues), 1, issues)
        self.assertIn("only 4 requirement row(s) filed across", issues[0])
        self.assertIn("atomic register row", issues[0])

        adequate = Document(
            "output/requirements_register.csv", "",
            [Table("csv", ["ID", "Requirement", "Source", "Clause"], [
                [f"R{i}", f"Rule {i}", "BOD.pdf", f"Section 2.{i}"] for i in range(1, 11)
            ])],
        )
        self.assertEqual(register_issues([adequate], sources), [])

    def test_pdf_annotations_and_acroform_fields_extracted_by_read_document(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        annot = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Text"),
            NameObject("/Rect"): ArrayObject([FloatObject(10), FloatObject(10), FloatObject(30), FloatObject(30)]),
            NameObject("/Contents"): TextStringObject("Item 012 remains undetermined"),
        })
        field = DictionaryObject({
            NameObject("/FT"): NameObject("/Tx"),
            NameObject("/T"): TextStringObject("Disposition"),
            NameObject("/V"): TextStringObject("REJECT_ALL_FOUR"),
        })
        f_ref = writer._add_object(field)
        page[NameObject("/Annots")] = ArrayObject([annot, f_ref])
        writer._root_object[NameObject("/AcroForm")] = DictionaryObject({
            NameObject("/Fields"): ArrayObject([f_ref]),
        })
        pbuf = io.BytesIO()
        writer.write(pbuf)

        raw = pbuf.getvalue()
        trap = hidden_trap_summary("acceptance.pdf", raw)
        self.assertIn("1 PDF markup annotation(s)", trap)
        self.assertIn("1 PDF AcroForm field(s)", trap)
        doc = read_document("acceptance.pdf", raw)
        self.assertIn("Item 012 remains undetermined", doc.text)
        self.assertIn("REJECT_ALL_FOUR", doc.text)

    def test_named_deliverables_extracts_described_companion_outputs_without_inputs(self):
        instruction = (
            "## Inputs\n"
            "- Existing model at `input/hall.ifc`\n"
            "## Deliverables\n"
            "- Modified IFC4 model at `output/routed.ifc` based on `input/hall.ifc`.\n"
            "- Reconciliation log JSON: `output/reconciliation_log.json` comparing against `reference/schedule.csv`.\n"
            "- Optional debug dump at `output/debug.json` if needed.\n"
        )
        self.assertEqual(
            harness.named_deliverables(instruction),
            ["output/routed.ifc", "output/reconciliation_log.json"],
        )
        self.assertEqual(harness.CHECKLIST_TURN, 6)
        self.assertEqual(harness.REPAIR_MIN_SEC, 450)
        self.assertEqual(harness.REVIEW_MIN_SEC, 540)

    def test_read_bytes_chunked_fallback_over_10mb_and_cap_rejection(self):
        import taskbridge

        class TenMbWallSession(LocalSession):
            def __init__(self, workdir, instruction):
                super().__init__(workdir, instruction)
                self.first_truncated = False

            async def read_file(self, path):
                raw = await super().read_file(path)
                if len(raw) > 10_000_000:
                    raise taskbridge.TaskError(
                        f"{path} is {len(raw)} bytes, over the 10 MB a read returns; read it in parts"
                    )
                return raw

            async def exec(self, command, timeout):
                # Simulate one truncated stdout when chunk_size == 512_000 to test adaptive halving
                if " 512000" in command and not self.first_truncated:
                    self.first_truncated = True
                    return {"exit_code": 0, "output": "", "timed_out": False, "truncated": True}
                return await super().exec(command, timeout)

        with tempfile.TemporaryDirectory() as root:
            payload = (b"0123456789ABCDEF" * 660_000)  # ~10.56 MB
            big_path = Path(root, "big.bin")
            big_path.write_bytes(payload)
            session = TenMbWallSession(root, "test")
            agent = Agent(session)
            recovered = asyncio.run(agent.read_bytes(str(big_path)))
            self.assertEqual(recovered, payload)
            self.assertTrue(session.first_truncated)

            # Files over max_bytes are rejected before transferring chunks
            with self.assertRaisesRegex(taskbridge.TaskError, "over the 10 MB harness transfer limit"):
                asyncio.run(agent.read_bytes(str(big_path), max_bytes=10_000_000))

    def test_mcp_server_retries_transient_startup_and_gateway_errors_only(self):
        import taskbridge
        from harness import MCPServer

        with tempfile.TemporaryDirectory() as root:
            session = LocalSession(root, "test")
            server = MCPServer(session, {"name": "openproject", "url": "http://mcp.local/rpc"})
            init_calls = 0

            async def flaky_init():
                nonlocal init_calls
                init_calls += 1
                if init_calls < 3:
                    raise taskbridge.TaskError("initialize: HTTP 503: 'Service Unavailable'")
                return {"protocolVersion": "2025-03-26"}

            server.initialize = flaky_init  # type: ignore[method-assign]
            server.list_tools = AsyncMock(return_value=[{"name": "create_wp", "description": "wp"}])  # type: ignore[method-assign]
            with patch("harness.MCP_STARTUP_WAITS", (0.01, 0.01, 0.01)):
                asyncio.run(server.start())
            self.assertEqual(init_calls, 3)
            self.assertEqual(len(server.tools), 1)

            # Transient 502 retries on call(), whereas HTTP 400 application error does NOT retry
            call_attempts = 0

            async def flaky_call(_name, _args):
                nonlocal call_attempts
                call_attempts += 1
                if call_attempts == 1:
                    raise taskbridge.TaskError("tools/call: HTTP 502: 'Bad Gateway'")
                return {"content": [{"type": "text", "text": "WP-42 created"}]}

            server.call_tool = flaky_call  # type: ignore[method-assign]
            with patch("harness.MCP_STARTUP_WAITS", (0.01, 0.01, 0.01)):
                out = asyncio.run(server.call("create_wp", {"title": "Test"}))
            self.assertEqual(out, "WP-42 created")
            self.assertEqual(call_attempts, 2)

            bad_attempts = 0

            async def app_error(_name, _args):
                nonlocal bad_attempts
                bad_attempts += 1
                raise taskbridge.TaskError("tools/call: HTTP 400: 'Invalid field'")

            server.call_tool = app_error  # type: ignore[method-assign]
            with patch("harness.MCP_STARTUP_WAITS", (0.01, 0.01, 0.01)), self.assertRaises(taskbridge.TaskError):
                asyncio.run(server.call("create_wp", {"title": "Bad"}))
            self.assertEqual(bad_attempts, 1)

    def test_scanned_zero_text_pdf_flagged_in_document_search_inventory_and_query(self):
        from engineering.common.document_search import search_project_documents

        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        sbuf = io.BytesIO()
        writer.write(sbuf)
        scanned_bytes = sbuf.getvalue()

        with tempfile.TemporaryDirectory() as root:
            Path(root, "scan_redline.pdf").write_bytes(scanned_bytes)
            Path(root, "spec.txt").write_text("Section 1.1 Minimum cover 50 mm.\n")
            files = {"scan_redline.pdf": scanned_bytes, "spec.txt": b"Section 1.1 Minimum cover 50 mm.\n"}

            inv = search_project_documents(files, mode="inventory")
            self.assertEqual(inv["scanned_or_no_text_pdfs"], ["scan_redline.pdf"])
            q = search_project_documents(files, mode="query", query="cover")
            self.assertEqual(q["scanned_or_no_text_pdfs"], ["scan_redline.pdf"])

            agent = Agent(LocalSession(root, "test"))
            tool_res = asyncio.run(agent.run_tool("search_project_documents", {"mode": "query", "query": "cover"}))
            self.assertIn("Warning: 1 PDF(s) have no extractable page text", tool_res)
            self.assertIn("scan_redline.pdf", tool_res)

    def test_recalculated_empty_string_formula_not_falsely_flagged_and_symlink_large_read(self):
        import re as _re
        import taskbridge
        from engineering.common.package_review import review_file_readability

        # 1) Recalculated empty-string formula (<c t="str"><f>...</f><v></v></c>) must NOT be flagged as uncached
        wb = Workbook()
        ws = wb.active
        ws.title = "S"
        ws["A1"] = 1
        base_buf = io.BytesIO()
        wb.save(base_buf)

        recalc_buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(base_buf.getvalue()), "r") as zin, zipfile.ZipFile(recalc_buf, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item)
                if item.filename == "xl/worksheets/sheet1.xml":
                    patched = (
                        b"<sheetData>"
                        b'<row r="1"><c r="A1" t="n"><v>1</v></c></row>'
                        b'<row r="2"><c r="B2"><f>A1*42</f><v>42</v></c></row>'
                        b'<row r="3"><c r="B3" t="str"><f>IF(A1=1,"","ERR")</f><v></v></c></row>'
                        b"</sheetData>"
                    )
                    data = _re.sub(rb"<sheetData>.*?</sheetData>", patched, data)
                zout.writestr(item, data)

        self.assertEqual(review_file_readability("calc.xlsx", recalc_buf.getvalue())["issues"], [])
        self.assertEqual(workbook_issues("calc.xlsx", recalc_buf.getvalue()), [])

        # 2) Symlinked > 10 MB input file is readable via read_bytes()
        class TenMbWall(LocalSession):
            async def read_file(self, path):
                raw = await super().read_file(path)
                if len(raw) > 10_000_000:
                    raise taskbridge.TaskError(
                        f"{path} is {len(raw)} bytes, over the 10 MB a read returns; read it in parts"
                    )
                return raw

        with tempfile.TemporaryDirectory() as root:
            real_file = Path(root, "real_dataset.idf")
            payload = b"ABCD1234" * 1_300_000  # 10.4 MB
            real_file.write_bytes(payload)
            sym_file = Path(root, "linked_dataset.idf")
            sym_file.symlink_to(real_file)
            agent = Agent(TenMbWall(root, "test"))
            self.assertEqual(asyncio.run(agent.read_bytes(str(sym_file))), payload)

    def test_register_flags_bundled_multi_limit_and_parenthetical_conversion_value_cells(self):
        from engineering.common.self_check.documents import Document, Table
        from engineering.common.self_check.registers import index_source_documents

        criteria_text = (
            "STRUCTURAL DESIGN CRITERIA\n"
            "Section 10.2 Not more than 2 deck gages, not more than 3 attachment patterns, "
            "not more than 12 zones, 6 ft module, not more than 14 rectangles in total, "
            "spacing 18 to 24 in, minimum load 40 psf. " + ("criteria text " * 20)
        )
        sources = index_source_documents([Document("specs/EOR-DC-RD-01.pdf", criteria_text, [])])

        bundled_reg = Document(
            "output/requirements_register.csv", "",
            [Table("csv", ["ID", "Requirement", "Value", "Source", "Clause"], [
                ["R1", "Bundled limits", "Max 2 gages; max 3 patterns; max 12 zones; max 14 rectangles; 6 ft module",
                 "EOR-DC-RD-01.pdf", "Section 10.2"],
                ["R2", "Converted dup", "6 ft (72 in)", "EOR-DC-RD-01.pdf", "Section 10.2"],
                ["R3", "Code number in value", "40 psf per ASCE 7-16", "EOR-DC-RD-01.pdf", "Section 10.2"],
            ])],
        )
        issues = register_issues([bundled_reg], sources)
        joined = "\n".join(issues)
        self.assertIn("multi-limit or conversion-bundled 'Value' cell(s)", joined)
        self.assertIn("R1 (", joined)
        self.assertIn("R2 (", joined)
        self.assertIn("R3 (", joined)

        atomic_reg = Document(
            "output/requirements_register.csv", "",
            [Table("csv", ["ID", "Requirement", "Value", "Source", "Clause"], [
                ["R1", "Max deck gages", "Max 2 gages", "EOR-DC-RD-01.pdf", "Section 10.2"],
                ["R2", "Max attachment patterns", "Max 3 patterns", "EOR-DC-RD-01.pdf", "Section 10.2"],
                ["R3", "Max zones", "Max 12 zones", "EOR-DC-RD-01.pdf", "Section 10.2"],
                ["R4", "Zone grid module", "6 ft", "EOR-DC-RD-01.pdf", "Section 10.2"],
                ["R5", "Max rectangles", "Max 14 rectangles", "EOR-DC-RD-01.pdf", "Section 10.2"],
                ["R6", "Fastener spacing range", "18 to 24 in", "EOR-DC-RD-01.pdf", "Section 10.2"],
            ])],
        )
        self.assertEqual(register_issues([atomic_reg], sources), [])

    def test_ifc_connectivity_reports_elevation_by_class_and_forbidden_z_band_intrusions(self):
        model = ifcopenshell.api.run("project.create_file", version="IFC4")
        project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Hall")
        ifcopenshell.api.run("unit.assign_unit", model, length={"is_metric": True, "raw": "METERS"})
        storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name="L1")
        ifcopenshell.api.run("aggregate.assign_object", model, products=[storey], relating_object=project)
        origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
        zdir = model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
        xdir = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
        world = model.create_entity("IfcAxis2Placement3D", Location=origin, Axis=zdir, RefDirection=xdir)
        ctx = model.create_entity(
            "IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model",
            CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=world,
        )
        project.RepresentationContexts = [ctx]

        for cls_name, ename, z0, dz in (
            ("IfcCableCarrierSegment", "Busway_High", 2.80, 0.25),
            ("IfcPipeSegment", "CHW_Low_Trunk", 2.10, 0.20),
            ("IfcFireSuppressionTerminal", "Aisle_Head_1", 1.89, 0.05),
        ):
            el = ifcopenshell.api.run("root.create_entity", model, ifc_class=cls_name, name=ename)
            pt = model.create_entity("IfcCartesianPoint", Coordinates=(1.0, 1.0, float(z0)))
            place = model.create_entity("IfcAxis2Placement3D", Location=pt, Axis=zdir, RefDirection=xdir)
            el.ObjectPlacement = model.create_entity("IfcLocalPlacement", RelativePlacement=place)
            prof = model.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=0.3, YDim=0.3)
            solid = model.create_entity("IfcExtrudedAreaSolid", SweptArea=prof, ExtrudedDirection=zdir, Depth=float(dz))
            shape = model.create_entity(
                "IfcShapeRepresentation", ContextOfItems=ctx, RepresentationIdentifier="Body",
                RepresentationType="SweptSolid", Items=[solid],
            )
            el.Representation = model.create_entity("IfcProductDefinitionShape", Representations=[shape])
            ifcopenshell.api.run("spatial.assign_container", model, products=[el], relating_structure=storey)

        with tempfile.TemporaryDirectory() as root:
            ifc_file = Path(root, "hall.ifc")
            ifc_file.write_bytes(model.to_string().encode("utf-8"))
            out_json = Path(root, "conn.json")
            agent = Agent(LocalSession(root, "test"))
            res = asyncio.run(agent.run_tool("check_ifc_connectivity", {
                "ifc_path": "hall.ifc",
                "forbidden_z_band_m": [0.0, 2.6],
                "output_path": str(out_json),
            }))
            self.assertIn("Z-band intrusions: 2.", res)
            report = json.loads(out_json.read_text())
            self.assertAlmostEqual(report["elevation_by_class"]["IfcCableCarrierSegment"]["z_min_m"], 2.8, places=3)
            self.assertAlmostEqual(report["elevation_by_class"]["IfcPipeSegment"]["z_min_m"], 2.1, places=3)
            self.assertAlmostEqual(report["elevation_by_class"]["IfcFireSuppressionTerminal"]["z_min_m"], 1.89, places=3)
            self.assertEqual(report["z_band_violation_count"], 2)
            self.assertEqual(
                report["z_band_violations_by_class"],
                {"IfcPipeSegment": 1, "IfcFireSuppressionTerminal": 1},
            )
            for bad_band in ([2.6, 0.0], [1.0], [True, 2.6]):
                bad_out = asyncio.run(agent.run_tool("check_ifc_connectivity", {
                    "ifc_path": "hall.ifc", "forbidden_z_band_m": bad_band,
                }))
                self.assertIn("error: InputError", bad_out)

    def test_multi_table_rollup_census_uniform_bay_assembly_and_prose_totals(self):
        from engineering.common.self_check.consistency import number_index, report_numbers
        from engineering.common.self_check.documents import read_document
        from engineering.common.self_check.tables import (
            grouped_assembly_anomalies,
            missing_prose_totals,
            rollup_and_census_conflicts,
            uniform_locator_columns,
        )

        # 1) Defective package exhibiting all 5 structural multi-table failure modes
        bad_takeoff = read_document("takeoff.csv", (
            b"mark,count\n"
            b"R1,100\n"
            b"R2,8\n"
            b"D1,25\n"
            b"F1,12\n"
            b"F6,2\n"
        ))
        bad_locations = read_document("locations.csv", (
            b"mark,sheet,bay,condition,count\n"
            b"R1,E-101,A1,DRY-STUD,24\n"
            b"R1,E-102,A1,DRY-STUD,20\n"
            b"R1,E-102,A1,DAMP,7\n"
            b"R2,E-101,A1,DRY-STUD,6\n"
            b"R2,E-102,A1,DAMP,2\n"
            b"D1,E-101,A1,CEILING,15\n"
            b"D1,E-102,A1,CEILING,10\n"
            b"F1,E-101,A1,DRY-STUD,4\n"
            b"F1,E-102,A1,DRY-MASONRY,4\n"
            b"F1,E-102,A1,RATED-2HR,4\n"
        ))
        bad_bom = read_document("bom.csv", (
            b"mark,condition,sku,description,quantity,unit_price,extended_cost\n"
            # R1 DRY-STUD uses wrong count 82 instead of 44
            b"R1,DRY-STUD,REC-20A,Duplex receptacle,82,12.00,984.00\n"
            b"R1,DRY-STUD,BOX-4SQ,4-in square box,82,4.50,369.00\n"
            b"R1,DRY-STUD,RING-1G,1-gang plaster ring,82,2.50,205.00\n"
            # R1 DAMP omits box AND doubles count (14 vs 7)
            b"R1,DAMP,REC-WR-20A,Weather-resistant duplex receptacle,14,22.00,308.00\n"
            b"R1,DAMP,COV-WIU-1G,Extra-duty while-in-use cover,14,18.00,252.00\n"
            # R2 DRY-STUD allocates 2 boxes + 2 rings per quad outlet location (12 for 6 locations)
            b"R2,DRY-STUD,REC-20A,Duplex receptacle,12,12.00,144.00\n"
            b"R2,DRY-STUD,BOX-4SQ,4-in square box,12,4.50,54.00\n"
            b"R2,DRY-STUD,RING-1G,1-gang plaster ring,12,2.50,30.00\n"
            # R2 DAMP omits box completely
            b"R2,DAMP,REC-WR-20A,Weather-resistant duplex receptacle,4,22.00,88.00\n"
            b"R2,DAMP,COV-WIU-2G,Two-gang while-in-use cover,2,28.00,56.00\n"
            # D1 CEILING mismatches box qty (25) vs ring qty (50)
            b"D1,CEILING,DET-SMK,Smoke detector,25,65.00,1625.00\n"
            b"D1,CEILING,BOX-OCT,Octagon ceiling box,25,5.00,125.00\n"
            b"D1,CEILING,RING-EXT,Extension ring,50,3.00,150.00\n"
            # F1 DRY-STUD & DRY-MASONRY valid, RATED-2HR missing, R8 DRY-STUD extra
            b"F1,DRY-STUD,BOX-4SQ,4-in square box,4,4.50,18.00\n"
            b"F1,DRY-STUD,COV-BLK,Blank square cover,4,2.00,8.00\n"
            b"F1,DRY-MASONRY,BOX-MAS,Masonry box,4,8.50,34.00\n"
            b"F1,DRY-MASONRY,COV-BLK,Blank cover,4,2.00,8.00\n"
            b"R8,DRY-STUD,BOX-4SQ,TBD,2,4.50,9.00\n"
        ))
        bad_basis = read_document(
            "basis.md",
            b"# Basis of Takeoff\n\nAll counts taken from E-101 and E-102. Mounting height 1067 mm.\n",
        )
        bad_docs = [bad_takeoff, bad_locations, bad_bom, bad_basis]

        rollup_issues = "\n".join(rollup_and_census_conflicts(bad_docs))
        self.assertIn("takeoff.csv (rows) and locations.csv (rows) group-by rollup disagree", rollup_issues)
        self.assertIn("R1 (100 vs sum 51)", rollup_issues)
        self.assertIn("F6 (2 in takeoff.csv (rows), absent in locations.csv (rows))", rollup_issues)
        self.assertIn("disagree on active mark/condition combinations", rollup_issues)
        self.assertIn("F1 / RATED-2HR", rollup_issues)
        self.assertIn("R8 / DRY-STUD", rollup_issues)
        self.assertIn("carry incompatible mark/condition counts", rollup_issues)
        self.assertIn("R1 / DRY-STUD", rollup_issues)
        self.assertIn("R2 / DRY-STUD", rollup_issues)

        loc_issues = "\n".join(uniform_locator_columns(bad_docs))
        self.assertIn("locations.csv (rows), column bay: all 10 rows have the identical value 'A1'", loc_issues)
        self.assertIn("bom.csv (rows), column description: 1 placeholder cell(s) ('TBD'", loc_issues)

        asm_issues = "\n".join(grouped_assembly_anomalies(bad_docs))
        self.assertIn("R2 / DRY-STUD allocates 2 boxes per location (12 boxes for 6 in locations.csv (rows))", asm_issues)
        self.assertIn("D1 / CEILING pairs box qty 25 with ring qty 50", asm_issues)
        self.assertIn("R1 includes a box in DRY-STUD but omits any box in DAMP", asm_issues)
        self.assertIn("R2 includes a box in DRY-STUD but omits any box in DAMP", asm_issues)

        tot_issues = "\n".join(missing_prose_totals(bad_docs, {"basis.md"}))
        self.assertIn("bom.csv (rows) column extended_cost sums to 4,467.00, which is not stated in basis.md", tot_issues)

        # Verify Agent.self_check wires all new table checks end-to-end
        with tempfile.TemporaryDirectory() as root:
            out = Path(root, "output")
            out.mkdir()
            for fname, raw_doc in (
                ("takeoff.csv", b"mark,count\nR1,100\nR2,8\nD1,25\nF1,12\nF6,2\n"),
                ("locations.csv", (
                    b"mark,sheet,bay,condition,count\n"
                    b"R1,E-101,A1,DRY-STUD,24\nR1,E-102,A1,DRY-STUD,20\nR1,E-102,A1,DAMP,7\n"
                    b"R2,E-101,A1,DRY-STUD,6\nR2,E-102,A1,DAMP,2\n"
                    b"D1,E-101,A1,CEILING,15\nD1,E-102,A1,CEILING,10\n"
                    b"F1,E-101,A1,DRY-STUD,4\nF1,E-102,A1,DRY-MASONRY,4\nF1,E-102,A1,RATED-2HR,4\n"
                )),
                ("bom.csv", (
                    b"mark,condition,sku,description,quantity,unit_price,extended_cost\n"
                    b"R1,DRY-STUD,REC-20A,Duplex receptacle,82,12.00,984.00\n"
                    b"R1,DRY-STUD,BOX-4SQ,4-in square box,82,4.50,369.00\n"
                    b"R1,DRY-STUD,RING-1G,1-gang plaster ring,82,2.50,205.00\n"
                    b"R1,DAMP,REC-WR-20A,Weather-resistant duplex receptacle,14,22.00,308.00\n"
                    b"R2,DRY-STUD,REC-20A,Duplex receptacle,12,12.00,144.00\n"
                    b"R2,DRY-STUD,BOX-4SQ,4-in square box,12,4.50,54.00\n"
                    b"R2,DRY-STUD,RING-1G,1-gang plaster ring,12,2.50,30.00\n"
                    b"R2,DAMP,REC-WR-20A,Weather-resistant duplex receptacle,4,22.00,88.00\n"
                    b"D1,CEILING,DET-SMK,Smoke detector,25,65.00,1625.00\n"
                    b"D1,CEILING,BOX-OCT,Octagon ceiling box,25,5.00,125.00\n"
                    b"F1,DRY-STUD,BOX-4SQ,4-in square box,4,4.50,18.00\n"
                )),
                ("basis.md", b"# Basis\n\nSummary text without total.\n"),
            ):
                (out / fname).write_bytes(raw_doc)
            agent = Agent(LocalSession(
                root,
                "Save outputs to `output/takeoff.csv`, `output/locations.csv`, `output/bom.csv`, and `output/basis.md`.",
            ))
            agent.started = 0.0
            sc_points = asyncio.run(agent.self_check(
                ["output/takeoff.csv", "output/locations.csv", "output/bom.csv", "output/basis.md"],
            ))
            self.assertIn("group-by rollup disagree", sc_points)
            self.assertIn("identical value 'A1'", sc_points)
            self.assertIn("assembly hardware anomalies", sc_points)
            self.assertIn("which is not stated in ", sc_points)
            self.assertIn("basis.md", sc_points)

        # 2) Clean multi-table package (including valid quad R2 with 2 duplexes + 1 box + 1 ring and CSV sum in basis.md)
        good_takeoff = read_document("takeoff.csv", b"mark,count\nR1,51\nR2,8\nD1,25\nF1,8\n")
        good_locations = read_document("locations.csv", (
            b"mark,sheet,bay,condition,count\n"
            b"R1,E-101,A1,DRY-STUD,24\n"
            b"R1,E-102,B3,DRY-STUD,20\n"
            b"R1,E-102,C4,DAMP,7\n"
            b"R2,E-101,A2,DRY-STUD,6\n"
            b"R2,E-102,D1,DAMP,2\n"
            b"D1,E-101,B2,CEILING,15\n"
            b"D1,E-102,C2,CEILING,10\n"
            b"F1,E-101,A4,DRY-STUD,4\n"
            b"F1,E-102,D3,DRY-MASONRY,4\n"
        ))
        good_bom = read_document("bom.csv", (
            b"mark,condition,sku,description,quantity,unit_price,extended_cost\n"
            b"R1,DRY-STUD,REC-20A,Duplex receptacle,44,12.00,528.00\n"
            b"R1,DRY-STUD,BOX-4SQ,4-in square box,44,4.50,198.00\n"
            b"R1,DRY-STUD,RING-1G,1-gang plaster ring,44,2.50,110.00\n"
            b"R1,DAMP,REC-WR-20A,Weather-resistant duplex receptacle,7,22.00,154.00\n"
            b"R1,DAMP,BOX-4SQ,4-in square box,7,4.50,31.50\n"
            b"R1,DAMP,COV-WIU-1G,Extra-duty while-in-use cover,7,18.00,126.00\n"
            b"R2,DRY-STUD,REC-20A,Duplex receptacle,12,12.00,144.00\n"
            b"R2,DRY-STUD,BOX-4SQ,4-in square box,6,4.50,27.00\n"
            b"R2,DRY-STUD,RING-2G,2-gang plaster ring,6,3.50,21.00\n"
            b"R2,DAMP,REC-WR-20A,Weather-resistant duplex receptacle,4,22.00,88.00\n"
            b"R2,DAMP,BOX-4SQ,4-in square box,2,4.50,9.00\n"
            b"R2,DAMP,COV-WIU-2G,Two-gang while-in-use cover,2,28.00,56.00\n"
            b"D1,CEILING,DET-SMK,Smoke detector,25,65.00,1625.00\n"
            b"D1,CEILING,BOX-OCT,Octagon ceiling box,25,5.00,125.00\n"
            b"D1,CEILING,RING-EXT,Extension ring,25,3.00,75.00\n"
            b"F1,DRY-STUD,BOX-4SQ,4-in square box,4,4.50,18.00\n"
            b"F1,DRY-STUD,COV-BLK,Blank square cover,4,2.00,8.00\n"
            b"F1,DRY-MASONRY,BOX-MAS,Masonry box,4,8.50,34.00\n"
            b"F1,DRY-MASONRY,COV-BLK,Blank cover,4,2.00,8.00\n"
        ))
        # Also include an undiscounted multi-year cashflow table to ensure time-series columns are not flagged
        cashflow = read_document("lcc.csv", (
            b"Year,Energy_Cost,Discounted_PV\n"
            b"1,12000,11650\n"
            b"2,12000,11311\n"
            b"3,12000,10982\n"
        ))
        # Total extended_cost in good_bom is 3,385.50; total devices in good_takeoff is 92
        good_basis = read_document(
            "basis.md",
            b"# Basis of Takeoff\n\nTotal devices counted: 92 across 9 location groups. "
            b"The summed attribution basket cost is $3,385.50.\n",
        )
        good_docs = [good_takeoff, good_locations, good_bom, cashflow, good_basis]
        self.assertEqual(rollup_and_census_conflicts(good_docs), [])
        self.assertEqual(uniform_locator_columns(good_docs), [])
        self.assertEqual(grouped_assembly_anomalies(good_docs), [])
        self.assertEqual(missing_prose_totals(good_docs, {"basis.md"}), [])
        # And report_numbers must NOT falsely flag CSV column sums ($3,385.50 and 92) as unexplained!
        self.assertEqual(report_numbers(good_docs, number_index(["Project reference 9."])), [])

    def test_architectural_upgrades_post_review_delta_scan_effort_and_compaction(self):
        from tests.test_agent_loop import ScriptedAgent, TimedSession, answer

        # 1) Stage 2 default_effort tiering + graceful step-down (xhigh/max -> high -> {})
        self.assertEqual(harness.default_effort("google-cloud/gemini-4-neon"), "xhigh")
        self.assertEqual(harness.default_effort("google-cloud/gemini-helium"), "xhigh")
        self.assertEqual(harness.default_effort("google-cloud/gemini-4-hydrogen"), "xhigh")
        self.assertEqual(harness.default_effort("google-cloud/claude-opus-5-6"), "max")
        self.assertEqual(harness.default_effort("google-cloud/claude-sonnet-5-6"), "max")
        self.assertEqual(harness.default_effort("google-cloud/gemini-4-carbon"), "high")
        self.assertEqual(harness.default_effort("google-cloud/gemini-3.1-pro-preview"), "high")
        self.assertEqual(harness.default_effort("google-cloud/gemini-4-neon", "medium"), "medium")

        with tempfile.TemporaryDirectory() as root:
            ag = Agent(LocalSession(root, "test"))
            ag.effort = {"reasoning_effort": "xhigh"}
            self.assertTrue(ag.drop_effort("Invalid value 'xhigh' for reasoning_effort"))
            self.assertEqual(ag.effort, {"reasoning_effort": "high"})
            self.assertTrue(ag.drop_effort("Unknown parameter: reasoning_effort"))
            self.assertEqual(ag.effort, {})
            self.assertFalse(ag.drop_effort("Unknown parameter: reasoning_effort"))

        # 2) IFC_GENERATOR_CHECK_SCRIPT aligned to 15 MB transfer limit
        self.assertIn("15000000", harness.IFC_GENERATOR_CHECK_SCRIPT.replace("_", ""))
        self.assertIn("15 MB", harness.IFC_GENERATOR_CHECK_SCRIPT)

        # 3) Turn-0 scan_note (superseded files + hidden traps) forwarded to Agent.review(),
        #    AND post-review delta self_check catches ONLY newly introduced regressions
        with tempfile.TemporaryDirectory() as root:
            Path(root, "Spec_Rev1.md").write_text("Old spec.\n")
            Path(root, "Spec_Rev2.md").write_text("This Rev 2 supersedes Rev 1 in full.\n")
            Path(root, "Memo_Comments.docx").write_bytes(_make_docx(
                "<w:p><w:r><w:t>Draft memo</w:t></w:r></w:p>",
                comments_xml='<w:comment w:id="1"><w:p><w:r><w:t>Hidden blocker comment</w:t></w:r></w:p></w:comment>',
            ))

            seen_reviewers = []

            async def fake_reviewer_complete(helper, tool_choice="auto", **_kwargs):
                seen_reviewers.append(helper)
                return answer("Fix table total in summary.")

            script = [
                "draft summary",                                        # -> triggers initial self_check
                "draft summary after self_check",                       # -> triggers Agent.review()
                answer(call=("bash", '{"command": "true"}')),           # -> post-review tool edit (turns > review_turn)
                "post-review summary with accidental regression",       # -> triggers delta self_check!
                "clean final summary",                                  # -> exits cleanly
            ]
            agent = ScriptedAgent(TimedSession(root, "Complete review.", 10_000), script)
            agent.self_check = AsyncMock(side_effect=[
                "- old benign warning",                                 # pre-review self_check
                "- old benign warning\n- new post-review regression",   # post-review delta self_check
            ])
            with patch.object(Agent, "complete", fake_reviewer_complete):
                final = asyncio.run(agent.run())

            self.assertEqual(final, "clean final summary")
            self.assertEqual(len(seen_reviewers), 1)
            rev_prompt = seen_reviewers[0].messages[1]["content"]
            self.assertIn("Project scan", rev_prompt)
            self.assertIn("Spec_Rev1.md | Spec_Rev2.md", rev_prompt)
            self.assertIn("Memo_Comments.docx", rev_prompt)

            # Verify delta message sent ONLY "- new post-review regression" and did NOT repeat "- old benign warning"
            delta_msgs = [
                str(m["content"]) for m in agent.messages
                if "New points raised after your post-review edits:" in str(m.get("content", ""))
            ]
            self.assertEqual(len(delta_msgs), 1)
            self.assertIn("- new post-review regression", delta_msgs[0])
            self.assertNotIn("- old benign warning", delta_msgs[0])

        # 4) Compaction preserves checklist, required-rows contract, AND unread hidden-trap reminders
        with tempfile.TemporaryDirectory() as root:
            chk = Path(root, "chk.md")
            req = Path(root, "req.json")
            chk.write_text("| 1 | Check A | met |")
            req.write_text('[{"file": "out.csv", "columns": ["ID"], "rows": [["A"]]}]')
            Path(root, "RFI_01.md").write_text("Governing RFI.\n")
            Path(root, "Email_02.eml").write_text("Subject: Hold\n\nDo not energize.\n")
            Path(root, "Trap.docx").write_bytes(_make_docx(
                "<w:p><w:r><w:t>Body</w:t></w:r></w:p>",
                comments_xml='<w:comment w:id="1"><w:p><w:r><w:t>Hidden hold</w:t></w:r></w:p></w:comment>',
            ))
            with patch("harness.HARNESS_MODE", "general"), patch(
                "harness.CHECKLIST_PATH", str(chk),
            ), patch("harness.REQUIRED_ROWS_PATH", str(req)):
                ag = Agent(LocalSession(root, "Review package."))
                asyncio.run(ag.scan_sources())
                ag.messages = [{"role": "user", "content": "turn"} for _ in range(18)]
                ag.stream = AsyncMock(return_value=answer("working notes"))
                self.assertTrue(asyncio.run(ag.compact()))
                compacted = ag.messages[2]["content"]
                self.assertIn("Check A", compacted)
                self.assertIn("out.csv", compacted)
                self.assertIn("Unread project files reminder:", compacted)
                self.assertIn("Trap.docx", compacted)

        # 5) Sponsored model_api in submission.yaml + marked() multimodal cache breakpoint stability
        import yaml

        sub_cfg = yaml.safe_load(Path("submission.yaml").read_text(encoding="utf-8"))
        self.assertTrue(str(sub_cfg["model_api"]).startswith("google-cloud/"), sub_cfg)

        msgs_with_img = [
            {"role": "system", "content": "sys prompt"},
            {"role": "user", "content": "task instruction"},
            {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "view_image", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "Source image E-101.pdf"},
            {"role": "user", "content": [
                {"type": "text", "text": "Source image E-101.pdf"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ]},
        ]
        with patch("harness.CACHE_MARK", True):
            marked_img = harness.marked(msgs_with_img)
            # System prompt (0) and stable tool message (3) carry cache_control; ephemeral image message (4) is untouched
            self.assertEqual(marked_img[0]["content"][0]["cache_control"], {"type": "ephemeral"})
            self.assertEqual(marked_img[3]["content"][0]["cache_control"], {"type": "ephemeral"})
            self.assertNotIn("cache_control", marked_img[4]["content"][0])
            self.assertNotIn("cache_control", marked_img[4]["content"][1])
            # Original messages list is never mutated
            self.assertIsInstance(msgs_with_img[3]["content"], str)

            # Text-only list message at the tail gets cache_control on its last text block
            msgs_text_list = [
                {"role": "system", "content": "sys prompt"},
                {"role": "user", "content": [
                    {"type": "text", "text": "Source image E-101.pdf"},
                    {"type": "text", "text": "[Image removed from context; call view_image to inspect it again.]"},
                ]},
            ]
            marked_txt = harness.marked(msgs_text_list)
            self.assertEqual(marked_txt[1]["content"][-1]["cache_control"], {"type": "ephemeral"})
            self.assertNotIn("cache_control", msgs_text_list[1]["content"][-1])


class PreSubmissionFinalAuditTests(unittest.TestCase):
    def _dxf_bytes(self, layers: list[str], texts: list[tuple[str, str]]) -> bytes:
        import ezdxf

        doc = ezdxf.new("R2010")
        for lname in layers:
            if lname not in doc.layers:
                doc.layers.add(lname)
        msp = doc.modelspace()
        for idx, (layer, content) in enumerate(texts):
            msp.add_mtext(content, dxfattribs={"layer": layer, "insert": (0, idx * 10)})
        sbuf = io.StringIO()
        doc.write(sbuf)
        return sbuf.getvalue().encode("utf-8")

    def test_dxf_template_layer_audit_and_dxf_schedule_mark_sync(self):
        from engineering.common.package_review import match_archive_templates, review_archive_templates
        from engineering.common.self_check.documents import read_document
        from engineering.common.self_check.tables import dxf_schedule_conflicts

        tpl_dxf = self._dxf_bytes(["M-CTWR-SCHD", "M-CTWR-EQPM"], [("M-CTWR-SCHD", "HEADER")])
        matched = match_archive_templates(
            ["CT_SCHEDULE_ANNEX.dxf"],
            ["/proj/templates/CT_SCHEDULE_ANNEX_template.dxf"],
        )
        self.assertEqual(matched, {"CT_SCHEDULE_ANNEX.dxf": "/proj/templates/CT_SCHEDULE_ANNEX_template.dxf"})

        # Deliverable missing template layer AND placing entities only on layer '0'
        bad_dxf = self._dxf_bytes([], [("0", "CT-1 MODEL CTX-0900")])
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zf.writestr("CT_SCHEDULE_ANNEX.dxf", bad_dxf)
        issues = review_archive_templates(
            zbuf.getvalue(),
            {"CT_SCHEDULE_ANNEX.dxf": ("/proj/templates/CT_SCHEDULE_ANNEX_template.dxf", tpl_dxf)},
        )
        joined = "\n".join(issues)
        self.assertIn("missing DXF layer(s) ['M-CTWR-SCHD', 'M-CTWR-EQPM']", joined)
        self.assertIn("all 1 modelspace entities sit on default layer '0'", joined)

        # Valid deliverable populating template layers passes cleanly
        good_dxf = self._dxf_bytes(
            ["M-CTWR-SCHD", "M-CTWR-EQPM"],
            [("M-CTWR-SCHD", "PLANT CELLS 4"), ("M-CTWR-SCHD", "CT-1 GPM 750")],
        )
        zbuf_ok = io.BytesIO()
        with zipfile.ZipFile(zbuf_ok, "w") as zf:
            zf.writestr("CT_SCHEDULE_ANNEX.dxf", good_dxf)
        self.assertEqual(
            review_archive_templates(
                zbuf_ok.getvalue(),
                {"CT_SCHEDULE_ANNEX.dxf": ("/proj/templates/CT_SCHEDULE_ANNEX_template.dxf", tpl_dxf)},
            ),
            [],
        )

        # DXF vs CSV schedule mark agreement
        csv_doc = read_document(
            "wire_schedule.csv",
            b"circuit,size,ampacity_a\nB-01,4,70\nB-02,4,70\nB-03,4,70\nB-04,4,70\nB-05,6,65\n",
        )
        partial_dxf_doc = read_document(
            "E-621_wire_schedule.dxf",
            self._dxf_bytes(["E-SCHD"], [("E-SCHD", "B-01 4 AWG"), ("E-SCHD", "B-02 4 AWG"), ("E-SCHD", "B-03 4 AWG")]),
        )
        sync_issues = dxf_schedule_conflicts([csv_doc, partial_dxf_doc])
        self.assertEqual(len(sync_issues), 1, sync_issues)
        self.assertIn("B-04", sync_issues[0])
        self.assertIn("B-05", sync_issues[0])

        full_dxf_doc = read_document(
            "E-621_wire_schedule.dxf",
            self._dxf_bytes(
                ["E-SCHD"],
                [("E-SCHD", f"B-0{i} 4 AWG") for i in range(1, 6)],
            ),
        )
        self.assertEqual(dxf_schedule_conflicts([csv_doc, full_dxf_doc]), [])

    def test_register_bare_subclause_and_boolean_filler_detection(self):
        from engineering.common.self_check.documents import Document, Table
        from engineering.common.self_check.registers import index_source_documents

        sources = index_source_documents([
            Document("standards/29_CFR_1926.pdf", "Section 1926.451(a)(1) factor 4. Section 1926.451(b)(2) width 18 in. " * 4, []),
        ])
        bad_reg = Document(
            "constraint_register.csv", "",
            [Table("rows", ["id", "document", "clause", "requirement", "value"], [
                ["R1", "29 CFR 1926", "(a)(1)", "Capacity factor", "Yes"],
                ["R2", "29 CFR 1926", "(b)(2)", "Platform width", "Yes"],
                ["R3", "29 CFR 1926", "1926.451(c)(1)", "Tie ratio", "Applied"],
                ["R4", "29 CFR 1926", "1926.451(g)(1)", "Fall height", "10 ft"],
            ])],
        )
        issues = register_issues([bad_reg], sources)
        joined = "\n".join(issues)
        self.assertIn("bare parenthetical sub-paragraph in clause column", joined)
        self.assertIn("R1 ((a)(1))", joined)
        self.assertIn("hold generic status words", joined)

        # Clean register with full section+subparagraph IDs and at most 1 genuine enum 'YES' passes cleanly
        good_reg = Document(
            "constraint_register.csv", "",
            [Table("rows", ["id", "document", "clause", "requirement", "value"], [
                ["R1", "29 CFR 1926", "1926.451(a)(1)", "Capacity factor", "4"],
                ["R2", "29 CFR 1926", "1926.451(b)(2)", "Platform width", "18 in"],
                ["R3", "29 CFR 1926", "1926.451(c)(1)", "Basin heater", "YES"],
                ["R4", "29 CFR 1926", "1926.451(g)(1)", "Fall height", "18 in"],
            ])],
        )
        self.assertEqual(register_issues([good_reg], sources), [])

    def test_schedule_logic_composite_key_conflict_draft_notes_and_pct_scale(self):
        from engineering.common.self_check.documents import read_document
        from engineering.common.self_check.tables import (
            conflicting_values,
            draft_note_issues,
            percent_scale_anomalies,
            schedule_logic_issues,
        )

        # 1) CPM schedule predecessor and duration violations
        bad_sched = read_document(
            "schedule.csv",
            (
                "activity_id,circuit_id,stage,predecessor_ids,duration_h,start_h,finish_h,crew_id,skid_id\n"
                "A1,C1,FLUSH,NONE,1.0,0.0,1.0,CREW-1,FS-600-A\n"
                "A2,C1,CLEAN,A1,24.0,1.0,25.0,CREW-1,FS-600-A\n"
                "A3,C1,HOLD,A2,240.0,25.0,265.0,CREW-1,NONE\n"
                "A4,C1,FINAL_FILL,A3,1.0,25.0,26.0,CREW-1,FS-600-B\n"
            ).encode("utf-8"),
        )
        sched_issues = schedule_logic_issues([bad_sched])
        self.assertEqual(len(sched_issues), 1, sched_issues)
        self.assertIn("A4 starts at 25 before predecessor A3 finishes at 265", sched_issues[0])

        good_sched = read_document(
            "schedule.csv",
            (
                "activity_id,circuit_id,stage,predecessor_ids,duration_h,start_h,finish_h,crew_id,skid_id\n"
                "A1,C1,FLUSH,NONE,1.0,0.0,1.0,CREW-1,FS-600-A\n"
                "A2,C1,CLEAN,A1,24.0,1.0,25.0,CREW-1,FS-600-A\n"
                "A3,C1,HOLD,A2,240.0,25.0,265.0,CREW-1,NONE\n"
                "A4,C1,FINAL_FILL,A3,1.0,265.0,266.0,CREW-1,FS-600-B\n"
            ).encode("utf-8"),
        )
        self.assertEqual(schedule_logic_issues([good_sched]), [])

        # 2) Composite key (circuit_id, stage) catches skid_id conflict even when crew_id also matches
        flush_plan = read_document(
            "flush_plan.csv",
            (
                "circuit_id,stage,crew_id,skid_id,flow_gpm\n"
                "C1,FLUSH,CREW-1,FS-600-A,500\n"
                "C1,CLEAN,CREW-1,FS-600-A,500\n"
                "C1,HOLD,CREW-1,NONE,0\n"
                "C1,FINAL_FILL,CREW-1,FS-600-A,500\n"
            ).encode("utf-8"),
        )
        conflicts = conflicting_values([flush_plan, good_sched])
        self.assertTrue(any("FS-600-A" in c and "FS-600-B" in c for c in conflicts), conflicts)

        # 3) Draft self-talk note in property table and clean pass without draft note
        wb = Workbook()
        ws = wb.active
        ws.title = "front_sheet"
        ws.append(["parameter", "value", "clause"])
        ws.append(["dry_bulb_c", 41.5, "NOAA max 106.8 F (wait, UFC 3-501-01 says T_avg + 3)"])
        ws.append(["roof_c", 45.5, "3-2.3.4.1"])
        ws.append(["earth_c", 27.5, "3-2.3.4.2"])
        xbuf = io.BytesIO()
        wb.save(xbuf)
        calc_doc = read_document("calc_book.xlsx", xbuf.getvalue())
        d_issues = draft_note_issues([calc_doc])
        self.assertEqual(len(d_issues), 1, d_issues)
        self.assertIn("wait, UFC 3-501-01", d_issues[0])

        # 4) *_pct decimal fraction warning vs drift_pct / formatted % exemption
        pct_doc = read_document(
            "markups.csv",
            b"item,jooh_pct,profit_pct,drift_pct\nM1,0.095,0.08,0.001\nM2,0.105,0.09,0.002\n",
        )
        p_issues = percent_scale_anomalies([pct_doc])
        p_joined = "\n".join(p_issues)
        self.assertIn("jooh_pct", p_joined)
        self.assertIn("profit_pct", p_joined)
        self.assertNotIn("drift_pct", p_joined)

    def test_mcp_app_group_tracking_and_stray_workspace_script_hygiene(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "Memo.docx").write_bytes(_make_docx("<w:p><w:r><w:t>Final memo</w:t></w:r></w:p>"))
            Path(root, "make_memo.py").write_text("print('helper')\n", encoding="utf-8")
            Path(root, "clay_settlement_input.yaml").write_text("layers: []\n", encoding="utf-8")
            ag = Agent(LocalSession(root, "Write Memo.docx."))
            ag.started = 0.0  # ensure current files count as newly modified

            # Simulate unified MCP gateway hosting openproject_*, nextcloud_*, and wiki_* tools
            fake_srv = type("FakeMCP", (), {"name": "mcp"})()
            ag.mcp = {
                "mcp__openproject_list": (fake_srv, {"name": "openproject_list"}),
                "mcp__openproject_create": (fake_srv, {"name": "openproject_create"}),
                "mcp__nextcloud_list": (fake_srv, {"name": "nextcloud_list"}),
                "mcp__nextcloud_upload": (fake_srv, {"name": "nextcloud_upload"}),
                "mcp__wiki_list": (fake_srv, {"name": "wiki_list"}),
                "mcp__wiki_get": (fake_srv, {"name": "wiki_get"}),
            }
            ag.mcp_tool_calls["mcp__openproject_create"] = 1

            files = asyncio.run(ag.finished_files(["Memo.docx"]))
            loaded_names = [Path(p).name for p, _, _ in files]
            self.assertIn("Memo.docx", loaded_names)
            self.assertNotIn("make_memo.py", loaded_names)
            self.assertNotIn("clay_settlement_input.yaml", loaded_names)

            mcp_issues = ag._unqueried_mcp_issues(turns=2)
            self.assertEqual(len(mcp_issues), 1, mcp_issues)
            self.assertIn("nextcloud, wiki", mcp_issues[0])
            self.assertNotIn("openproject", mcp_issues[0])

            stray_issues = ag._stray_workspace_issues(["Memo.docx"], turns=2)
            self.assertEqual(len(stray_issues), 1, stray_issues)
            self.assertIn("make_memo.py", stray_issues[0])
            self.assertIn("clay_settlement_input.yaml", stray_issues[0])

            # When .py and .yaml ARE explicitly named deliverables, they are never flagged as stray
            Path(root, "make_memo.py").unlink()
            Path(root, "clay_settlement_input.yaml").unlink()
            out = Path(root, "output")
            out.mkdir()
            (out / "solution.py").write_text("print('ifc generator')\n", encoding="utf-8")
            (out / "config.yaml").write_text("mode: production\n", encoding="utf-8")
            files_named = asyncio.run(ag.finished_files(["output/solution.py", "output/config.yaml"]))
            self.assertTrue(any(p.endswith("output/config.yaml") for p, _, _ in files_named))
            self.assertEqual(
                ag._stray_workspace_issues(["output/solution.py", "output/config.yaml"], turns=2),
                [],
            )

    def test_visual_pipeline_annots_landmarks_zoom_clamp_exif_tiff_and_compaction(self):
        from PIL import Image
        from engineering.common.visual_geometry.drawing_images import inspect_image, prepare_image_view
        from engineering.common.visual_geometry.pdf_pages import page_notes, prepare_page_view
        from engineering.common.visual_geometry.view_marks import CERTAIN, draw_marks

        # 1) PDF /Annots markup + /AcroForm widget values appear in view_image crop text_lines
        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        annot = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/FreeText"),
            NameObject("/Rect"): ArrayObject([FloatObject(20), FloatObject(140), FloatObject(120), FloatObject(180)]),
            NameObject("/T"): TextStringObject("Reviewer M. Chen"),
            NameObject("/Subj"): TextStringObject("EOR Comment"),
            NameObject("/Contents"): TextStringObject("Upsize chord to L5x5x1/2"),
        })
        widget = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Widget"),
            NameObject("/FT"): NameObject("/Tx"),
            NameObject("/Rect"): ArrayObject([FloatObject(20), FloatObject(20), FloatObject(120), FloatObject(50)]),
            NameObject("/T"): TextStringObject("Project_ID"),
            NameObject("/V"): TextStringObject("WO-74213"),
        })
        page[NameObject("/Annots")] = ArrayObject([annot, widget])
        pbuf = io.BytesIO()
        writer.write(pbuf)

        meta_all, _ = prepare_page_view(pbuf.getvalue(), 1)
        notes_all = page_notes(meta_all)
        self.assertIn("[markup (FreeText, by Reviewer M. Chen)] EOR Comment: Upsize chord to L5x5x1/2", notes_all)
        self.assertIn("[form field Project_ID] WO-74213", notes_all)
        # Cropping only the top half returns only the top markup, not the bottom widget
        meta_top, _ = prepare_page_view(pbuf.getvalue(), 1, [0, 0, 550, 250])
        notes_top = page_notes(meta_top)
        self.assertIn("Upsize chord", notes_top)
        self.assertNotIn("WO-74213", notes_top)

        # 2) Reduced overview lists large landmark headings (>=24 px tall) while still withholding small body text
        overview_notes = page_notes({
            "page": 1,
            "page_count": 1,
            "crop_px": [0, 0, 7200, 4800],
            "text_lines": [
                (100, 120, "SECRET 5", 180, 130),                      # 10 px tall -> withheld!
                (4200, 300, "COOLING TOWER SCHEDULE", 5100, 342),      # 42 px tall -> shown as landmark!
                (500, 500, "[markup (Text)] Check valve", 540, 516),   # counted, raw note withheld until cropped!
            ],
        })
        self.assertNotIn("SECRET", overview_notes)
        self.assertNotIn("Check valve", overview_notes)
        self.assertIn("1 PDF markup/form annotation(s) present", overview_notes)
        self.assertIn("[4200,300] COOLING TOWER SCHEDULE", overview_notes)

        # 3) TIFF + EXIF orientation tag 274=6 (rotated 90 CW) auto-transposes cleanly instead of raising InputError
        raw_img = Image.new("RGB", (120, 60), "white")
        exif = raw_img.getexif()
        exif[274] = 6  # 90-degree orientation swaps 120x60 -> 60x120
        jbuf = io.BytesIO()
        raw_img.save(jbuf, format="JPEG", exif=exif.tobytes())
        info = inspect_image(jbuf.getvalue())
        self.assertEqual(info["source_size_px"], [60, 120])
        meta_exif, _ = prepare_image_view(jbuf.getvalue(), [0, 0, 60, 120])
        self.assertEqual(meta_exif["view_size_px"], [60, 120])

        tbuf = io.BytesIO()
        Image.new("RGB", (80, 50), "white").save(tbuf, format="TIFF")
        self.assertEqual(inspect_image(tbuf.getvalue())["source_size_px"], [80, 50])

        # 4) Adaptive marker radius prevents collisions on closely spaced points
        canvas = Image.new("RGB", (200, 200), "white")
        marked_dense = draw_marks(canvas, [0, 0, 200, 200], [(50, 50, "1", CERTAIN), (62, 50, "2", CERTAIN)])
        self.assertEqual(marked_dense.size, (200, 200))

        # 5) Agent.view_image auto-clamps oversized zoom instead of raising InputError,
        #    and Agent.compact retains 1600 chars of view_image coordinates
        with tempfile.TemporaryDirectory() as root, patch("harness.MAX_AUTOMATIC_READINGS", 0):
            big_png = io.BytesIO()
            Image.new("RGB", (1400, 1000), "white").save(big_png, format="PNG")
            Path(root, "plan.png").write_bytes(big_png.getvalue())
            ag = Agent(LocalSession(root, "Inspect plan."))
            ag.no_text_recognition = True
            out = asyncio.run(ag.run_tool("view_image", {
                "path": "plan.png", "crop_px": [0, 0, 1000, 800], "zoom": 3,
            }))
            self.assertNotIn("error:", out)
            self.assertIn("clamped to zoom 1", out)
            self.assertEqual(len(ag.pending_images), 1)

            # Verify compact() retains 1600 chars for view_image tool results (vs 400 for ordinary tool results)
            view_blob = "Source image plan.pdf; " + ("coord_line_data " * 140)
            bash_blob = "exit code 0\n" + ("ordinary_log_line " * 140)
            ag.messages = [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "u"},
                {"role": "assistant", "content": "", "tool_calls": []},
                {"role": "tool", "tool_call_id": "v1", "content": view_blob},
                {"role": "tool", "tool_call_id": "b1", "content": bash_blob},
                *[{"role": "assistant", "content": "step"} for _ in range(12)],
            ]
            self.assertTrue(asyncio.run(ag.compact(force=True)))
            self.assertGreater(len(ag.messages[3]["content"]), 1500)
            self.assertLess(len(ag.messages[4]["content"]), 550)

    def test_all_geometric_situations_2d_pdf_raster_dxf_and_3d_ifc(self):
        import math
        import ezdxf
        import ifcopenshell.api
        import numpy as np
        from PIL import Image, ImageDraw
        from engineering.common.visual_geometry.drawing_view import drawing_view
        from engineering.common.visual_geometry.dxf_inspect import inspect_dxf_geometry
        from engineering.common.visual_geometry.ifc_connectivity import check_ifc_connectivity
        from engineering.common.visual_geometry.ifc_geometry import check_ifc_geometry_candidates
        from engineering.common.visual_geometry.pdf_pages import page_notes, prepare_page_view
        from engineering.common.visual_geometry.pdf_tables import extract_pdf_tables

        def build_raw_pdf(width_pt: float, height_pt: float, content: bytes) -> bytes:
            objs = [
                b"<< /Type /Catalog /Pages 2 0 R >>",
                b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_pt} {height_pt}] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >>".encode(),
                b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
            ]
            out = bytearray(b"%PDF-1.4\n")
            offs = []
            for num, body in enumerate(objs, 1):
                offs.append(len(out))
                out += b"%d 0 obj\n%s\nendobj\n" % (num, body)
            xref = len(out)
            out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
            out += b"".join(b"%010d 00000 n \n" % o for o in offs)
            out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
            return bytes(out)

        # 1) PDF 4-corner text boxes + real large-font landmark on Arch-D overview + 90-deg vertical text in pdf_tables
        arch_d = build_raw_pdf(
            2592, 1728,  # 36 x 24 in = 7200 x 4800 px at 200 dpi
            b"BT /F1 18 Tf 300 1500 Td (ROOF FRAMING PLAN) Tj ET "
            b"BT /F1 8 Tf 300 1200 Td (SMALL NOTE 42) Tj ET "
            b"BT /F1 10 Tf 0 1 -1 0 150 400 Tm (9,900) Tj ET",
        )
        ov_meta, _ = prepare_page_view(arch_d, 1)
        ov_notes = page_notes(ov_meta)
        self.assertIn("ROOF FRAMING PLAN", ov_notes)
        self.assertNotIn("SMALL NOTE 42", ov_notes)
        # Verify horizontal text line has nonzero true pixel height
        roof_line = next(l for l in ov_meta["text_lines"] if l[2] == "ROOF FRAMING PLAN")
        self.assertGreaterEqual(roof_line[4] - roof_line[1], 26)
        # Vertical 90-deg rotated text "9,900" stays intact as one word in extract_pdf_tables
        tbl_res = extract_pdf_tables("arch_d.pdf", arch_d)
        self.assertTrue(any("9,900" in ln for ln in tbl_res["raw_lines_by_page"]["1"]), tbl_res["raw_lines_by_page"])

        # 2) Stroke-less filled CAD ribbon bar + 2-segment bent leader callout attribution
        ribbon_and_leader_pdf = build_raw_pdf(
            518.4, 259.2,  # 1440 x 720 px
            # Main pipe drawn as a stroke-less filled rectangle (y=99.5..100.5 pt -> ~2.8 px thick, x=40..300 pt)
            b"0 0 0 rg 40 99.5 260 1.0 re f "
            # Parallel unrelated stroked pipe closer to the distant label (y=138 pt)
            b"1 w 40 138 m 300 138 l S "
            # 2-segment bent leader: tip touching main pipe at (120, 100), knee at (140, 155), tail at (162, 155)
            b"0.5 w 120 100 m 140 155 l S 140 155 m 162 155 l S "
            # Label at (165, 153) -> 53 pt (~147 px > LABEL_RADIUS 80 px!) from main pipe, closer to y=138 pipe!
            b"BT /F1 10 Tf 165 153 Td (CHW-200) Tj ET",
        )
        tr_view = drawing_view("pipe.pdf", ribbon_and_leader_pdf, trace_from=[100 * 200 / 72, 720 - 100 * 200 / 72])
        self.assertIn("CHW-200 (joined by leader)", tr_view.notes)
        self.assertNotIn("(another line is closer): CHW-200", tr_view.notes)

        # 3) Skewed 23-deg scanned line traced cleanly via 5-deg raster sweep + 22.5-deg rotated symbol matched
        scan_img = Image.new("RGB", (800, 600), "white")
        draw = ImageDraw.Draw(scan_img)
        x0, y0 = 100, 420
        ang = math.radians(-23.0)
        x1, y1 = round(x0 + 450 * math.cos(ang)), round(y0 + 450 * math.sin(ang))
        draw.line([(x0, y0), (x1, y1)], fill="black", width=4)
        sbuf = io.BytesIO()
        scan_img.save(sbuf, format="PNG")
        mid_pt = [0.5 * (x0 + x1), 0.5 * (y0 + y1)]
        skew_view = drawing_view("skew.png", sbuf.getvalue(), trace_from=mid_pt)
        self.assertIn("found by image analysis", skew_view.notes)
        self.assertIn("5 degree steps", skew_view.notes)

        # 22.5-degree rotated + 1.7x scaled vector symbol match
        def sym_cmds(cx: float, cy: float, deg: float = 0.0, sc: float = 1.0) -> bytes:
            rad = math.radians(deg)
            segs = ((0, -10, 0, 10), (0, 10, 10, 5), (10, 5, 0, 0))
            cmds = []
            for a0, b0, a1, b1 in segs:
                pts = []
                for a, b in ((a0 * sc, b0 * sc), (a1 * sc, b1 * sc)):
                    pts.extend([cx + a * math.cos(rad) - b * math.sin(rad), cy + a * math.sin(rad) + b * math.cos(rad)])
                cmds.append("%.3f %.3f m %.3f %.3f l S" % tuple(pts))
            return " ".join(cmds).encode()

        sym_pdf = build_raw_pdf(
            518.4, 259.2,
            b"1.5 w " + b" ".join([
                sym_cmds(60, 60),
                sym_cmds(180, 60, deg=22.5),
                sym_cmds(320, 80, sc=1.7),
            ]),
        )
        bx0, by1 = int(55 * 200 / 72), int(720 - 46 * 200 / 72)
        bx1, by0 = int(74 * 200 / 72), int(720 - 74 * 200 / 72)
        sym_notes = drawing_view("sym.pdf", sym_pdf, find_like_px=[bx0, by0, bx1, by1]).notes
        self.assertIn("1 close matches (red) and 2 possible", sym_notes)
        self.assertIn("22.5 degrees", sym_notes)
        self.assertIn("1.7 times", sym_notes)

        # 4) DXF scale-adaptive curve accuracy in meter units, MLEADER, MINSERT array, VIEWPORT & STRtree min_distance
        dxf_doc = ezdxf.new("R2010", setup=True)
        dxf_doc.units = ezdxf.units.M
        dxf_doc.layers.add("PIPE")
        dxf_doc.layers.add("ROAD")
        msp = dxf_doc.modelspace()
        # Small 0.05 m radius 180-deg arc in meter units: exact length = pi * 0.05 = 0.15708 m
        msp.add_arc(center=(0.0, 0.0), radius=0.05, start_angle=0.0, end_angle=180.0, dxfattribs={"layer": "PIPE"})
        msp.add_line((10.0, 0.0), (10.0, 5.0), dxfattribs={"layer": "ROAD"})
        blk = dxf_doc.blocks.new("TILE")
        blk.add_lwpolyline([(0, 0), (0.6, 0), (0.6, 0.6), (0, 0.6)], close=True)
        msp.add_blockref("TILE", (2.0, 2.0), dxfattribs={
            "layer": "PIPE", "row_count": 3, "column_count": 4, "row_spacing": 0.6, "column_spacing": 0.6,
        })
        ml_builder = msp.add_multileader_mtext("Standard")
        ml_builder.quick_leader("INV EL 102.45", target=ezdxf.math.Vec2(0.05, 0.0), segment1=ezdxf.math.Vec2(1.0, 1.0))
        psp = dxf_doc.layouts.get("Layout1")
        psp.add_viewport(center=(0.4, 0.3), size=(0.6, 0.4), view_center_point=(5.0, 2.5), view_height=20.0)
        dbuf = io.StringIO()
        dxf_doc.write(dbuf)
        dxf_raw = dbuf.getvalue().encode("utf-8")

        dxf_rep = inspect_dxf_geometry(
            "site.dxf", dxf_raw, explode_blocks=False,
            spatial_checks=[{"layer_a": "PIPE", "layer_b": "ROAD", "mode": "clearance", "min_clearance": 5.0}],
        )
        pipe_lyr = next(l for l in dxf_rep["layers"] if l["name"] == "PIPE")
        self.assertAlmostEqual(pipe_lyr["total_length"], math.pi * 0.05, delta=0.001)
        self.assertEqual(dxf_rep["block_counts"]["TILE"], 12)
        self.assertEqual(dxf_rep["inserts"][0]["count"], 12)
        self.assertEqual(dxf_rep["inserts"][0]["row_count"], 3)
        self.assertEqual(dxf_rep["inserts"][0]["col_count"], 4)
        ml_txt = next(t for t in dxf_rep["texts"] if "INV EL 102.45" in t["text"])
        self.assertEqual(ml_txt["target_xy"], [0.05, 0.0])
        sp_chk = dxf_rep["spatial_results"][0]
        self.assertEqual(sp_chk["hit_count"], 0)
        self.assertAlmostEqual(sp_chk["min_distance"], 9.95, delta=0.01)

        psp_rep = inspect_dxf_geometry("site.dxf", dxf_raw, layout="Layout1")
        self.assertEqual(len(psp_rep["viewports"]), 1)
        self.assertAlmostEqual(psp_rep["viewports"][0]["paper_to_model_scale"], 0.4 / 20.0, places=5)

        # 5) 3D IFC rotated OBB dimensions + inventory matching + 3D consumer & service-entry reach audit
        ifc = ifcopenshell.file(schema="IFC4")
        proj = ifcopenshell.api.run("root.create_entity", ifc, ifc_class="IfcProject", name="P")
        ifcopenshell.api.run("unit.assign_unit", ifc, length={"is_metric": True, "raw": "METERS"})
        ctx3d = ifcopenshell.api.run("context.add_context", ifc, context_type="Model")
        body = ifcopenshell.api.run(
            "context.add_context", ifc, context_type="Model",
            context_identifier="Body", target_view="MODEL_VIEW", parent=ctx3d,
        )
        site = ifcopenshell.api.run("root.create_entity", ifc, ifc_class="IfcSite", name="S")
        bldg = ifcopenshell.api.run("root.create_entity", ifc, ifc_class="IfcBuilding", name="B")
        storey = ifcopenshell.api.run("root.create_entity", ifc, ifc_class="IfcBuildingStorey", name="L1")
        ifcopenshell.api.run("aggregate.assign_object", ifc, relating_object=proj, products=[site])
        ifcopenshell.api.run("aggregate.assign_object", ifc, relating_object=site, products=[bldg])
        ifcopenshell.api.run("aggregate.assign_object", ifc, relating_object=bldg, products=[storey])

        def add_box(cls_name: str, name: str, lx: float, ly: float, lz: float, x: float, y: float, z: float, yaw_deg: float = 0.0):
            el = ifcopenshell.api.run("root.create_entity", ifc, ifc_class=cls_name, name=name)
            ifcopenshell.api.run("spatial.assign_container", ifc, relating_structure=storey, products=[el])
            rect = ifc.createIfcRectangleProfileDef("AREA", None, None, lx, ly)
            solid = ifc.createIfcExtrudedAreaSolid(
                rect,
                ifc.createIfcAxis2Placement3D(ifc.createIfcCartesianPoint((0.0, 0.0, 0.0)), None, None),
                ifc.createIfcDirection((0.0, 0.0, 1.0)),
                lz,
            )
            rep = ifc.createIfcShapeRepresentation(body, "Body", "SweptSolid", [solid])
            el.Representation = ifc.createIfcProductDefinitionShape(None, None, [rep])
            rad = math.radians(yaw_deg)
            mat = np.eye(4)
            mat[0, :3] = [math.cos(rad), -math.sin(rad), 0.0]
            mat[1, :3] = [math.sin(rad), math.cos(rad), 0.0]
            mat[:3, 3] = [x, y, z]
            ifcopenshell.api.run("geometry.edit_object_placement", ifc, product=el, matrix=mat, is_si=True)
            return el

        # Two 3.0 x 0.8 x 2.2 m chillers rotated 45 deg in plan (world AABB is inflated ~2.69 x 2.69 m!)
        c1 = add_box("IfcChiller", "CH-1", 3.0, 0.8, 2.2, 5.0, 5.0, 0.0, yaw_deg=45.0)
        c2 = add_box("IfcChiller", "CH-2", 3.0, 0.8, 2.2, 12.0, 5.0, 0.0, yaw_deg=45.0)
        # Main pipe header from x=0..14 at y=4.0, z=3.0 + two terminals (one near at y=5.2, one unreached at y=12.0!)
        add_box("IfcPipeSegment", "HDR-1", 14.0, 0.2, 0.2, 7.0, 4.0, 3.0)
        add_box("IfcFlowTerminal", "CRAH-01", 1.0, 0.8, 2.0, 5.0, 5.2, 1.0)
        add_box("IfcFlowTerminal", "CRAH-FAR", 1.0, 0.8, 2.0, 5.0, 12.0, 1.0)
        ifc_bytes = ifc.to_string().encode("utf-8")

        geom_rep = check_ifc_geometry_candidates(
            {
                "ifc_path": "hall.ifc",
                "overlap_tolerance_mm": 2.0,
                "evidence": "rotated chiller OBB test",
                "product_ids": [c1.GlobalId, c2.GlobalId],
                "inventory": {
                    "expected_count": 2,
                    "size_tolerance_mm": 15.0,
                    "sizes": [{"name": "CH-STD", "dimensions_mm": [3000.0, 800.0, 2200.0], "count": 2}],
                },
            },
            ifc_bytes,
        )
        p0 = geom_rep["products"][0]
        self.assertAlmostEqual(p0["obb_dimensions_m"][0], 3.0, places=2)
        self.assertAlmostEqual(p0["obb_dimensions_m"][1], 0.8, places=2)
        self.assertAlmostEqual(p0["obb_dimensions_m"][2], 2.2, places=2)
        self.assertAlmostEqual(p0["plan_rotation_deg"], 45.0, places=1)
        self.assertEqual(geom_rep["inventory"]["unmatched_ids"], [])
        self.assertTrue(geom_rep["inventory"]["sizes"][0]["count_matches"])

        conn_rep = check_ifc_connectivity(
            "hall.ifc",
            ifc_bytes,
            ifc_classes=["IfcPipeSegment"],
            target_classes=["IfcFlowTerminal"],
            target_points_m=[
                {"name": "entry_west", "xyz_m": [0.2, 3.8, 3.0]},
                {"name": "entry_unreached", "xyz_m": [0.2, 15.0, 3.0]},
            ],
            max_reach_mm=2500.0,
        )
        ra = conn_rep["reach_audit"]
        self.assertEqual(ra["target_count"], 4)
        self.assertEqual(ra["reached_count"], 2)
        self.assertEqual(ra["unreached_count"], 2)
        unreached_names = {u["target"] for u in ra["unreached_targets"]}
        self.assertEqual(unreached_names, {"CRAH-FAR", "entry_unreached"})

    def test_build_ifc_model_site_routing_and_standalone_script_dispatch(self):
        import subprocess
        import sys
        from engineering.common.visual_geometry.ifc_connectivity import check_ifc_connectivity
        from engineering.common.visual_geometry.ifc_geometry import review_ifc_schema
        from harness_tools.guides import tool_guide

        self.assertIn("build_ifc_model", tool_guide("build_ifc_model"))

        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir(parents=True, exist_ok=True)
            Path(root, "project").mkdir(parents=True, exist_ok=True)
            ag = Agent(LocalSession(root, "Generate output/site.ifc and output/solution.py."))

            # 1) Campus site IFC4 with polygon building footprint + void courtyard, rotated skid, bollard, custom PredefinedType
            site_out = asyncio.run(ag.run_tool("build_ifc_model", {
                "output_ifc_path": "output/site.ifc",
                "spec": {
                    "length_unit": "METRE",
                    "project_name": "CampusPhase1",
                    "elements": [
                        {
                            "ifc_class": "IfcBuilding",
                            "name": "Hall-1",
                            "shape": "polygon",
                            "footprint_xy": [[0, 0], [40, 0], [40, 25], [0, 25]],
                            "holes_xy": [[[15, 8], [25, 8], [25, 17], [15, 17]]],
                            "elevation_z": 0.0,
                            "height": 11.0,
                            "psets": {"Pset_BuildingCommon": {"NumberOfStoreys": 2}},
                        },
                        {
                            "ifc_class": "IfcBuildingElementProxy",
                            "name": "BESS-Skid-1",
                            "predefined_type": "BESS_CONTAINER",  # auto-promoted to USERDEFINED + ObjectType
                            "base_xyz": [55.0, 10.0, 0.0],
                            "size_xyz": [12.0, 3.0, 3.2],
                            "rotation_deg": 30.0,
                        },
                        {
                            "ifc_class": "IfcDiscreteAccessory",
                            "name": "Bollard-01",
                            "shape": "cylinder",
                            "base_xyz": [-3.0, 5.0, 0.0],
                            "diameter": 0.273,
                            "height": 1.05,
                        },
                    ],
                },
            }))
            self.assertIn("0 schema issue(s), 0 uncontained, 0 solid clash(es)", site_out)
            site_bytes = Path(root, "output/site.ifc").read_bytes()
            sch = review_ifc_schema({"ifc_path": "output/site.ifc", "evidence": "site check"}, site_bytes)
            self.assertEqual(sch["schema_issue_count"], 0)
            self.assertEqual(sch["geometry_summary"]["buildings_without_representation"], 0)

            # 2) Starter MILLIMETRE hall IFC + multi-service 3D A* obstacle-avoiding routing + standalone solution.py
            asyncio.run(ag.run_tool("build_ifc_model", {
                "output_ifc_path": "project/starter_hall.ifc",
                "spec": {
                    "length_unit": "MILLIMETRE",
                    "elements": [
                        {"ifc_class": "IfcSlab", "name": "Floor", "min_xyz": [0, 0, -200], "max_xyz": [12000, 10000, 0]},
                        {"ifc_class": "IfcSlab", "name": "Ceiling", "min_xyz": [0, 0, 4200], "max_xyz": [12000, 10000, 4400]},
                        {"ifc_class": "IfcColumn", "name": "Col-1", "min_xyz": [4800, 4600, 0], "max_xyz": [5400, 5400, 4200]},
                        {"ifc_class": "IfcFlowTerminal", "name": "Rack-1", "base_xyz": [8000, 2500, 0], "size_xyz": [600, 1000, 2200]},
                        {"ifc_class": "IfcFlowTerminal", "name": "Rack-2", "base_xyz": [8000, 7500, 0], "size_xyz": [600, 1000, 2200]},
                    ],
                },
            }))

            # Overwrite guard rejects writing over base_ifc_path
            ow_err = asyncio.run(ag.run_tool("build_ifc_model", {
                "base_ifc_path": "project/starter_hall.ifc",
                "output_ifc_path": "project/starter_hall.ifc",
                "spec": {"elements": [{"name": "X", "base_xyz": [0, 0, 0], "size_xyz": [100, 100, 100]}]},
            }))
            self.assertIn("error:", ow_err)

            routed_out = asyncio.run(ag.run_tool("build_ifc_model", {
                "base_ifc_path": "project/starter_hall.ifc",
                "output_ifc_path": "output/routed_hall.ifc",
                "output_script_path": "output/solution.py",
                "report_output_path": "/tmp/routed_report.json",
                "spec": {
                    "routes": [
                        {
                            "name": "CHW",
                            "system_name": "CHW-Supply",
                            "ifc_class": "IfcPipeSegment",
                            "fitting_class": "IfcPipeFitting",
                            "insert_fittings": True,
                            "profile": {"shape": "circle", "diameter": 150},
                            "psets": {"Pset_PipeSegmentCommon": {"NominalDiameter": 150.0}},
                            "auto_route": {
                                "start_xyz": [300, 9000, 3300],
                                "via_xyz": [[300, 3000, 3300]],
                                "targets_xyz": [[8000, 2500, 2200], [8000, 7500, 2200]],
                                "z_range": [3100, 3600],
                                "trunk_z": 3300,
                                "grid_step": 250,
                                "obstacle_clearance": 60,
                                "add_drops": True,
                            },
                            "supports": {"spacing": 2500, "anchor_z": 4200, "diameter": 20},
                        },
                        {
                            "name": "BUS",
                            "system_name": "Busway-A",
                            "ifc_class": "IfcCableCarrierSegment",
                            "insert_fittings": False,
                            "profile": {"shape": "rectangle", "width": 300, "height": 150},
                            "auto_route": {
                                "start_xyz": [300, 8500, 3700],
                                "targets_xyz": [[8000, 2500, 2300], [8000, 7500, 2300]],
                                "z_range": [3500, 3900],
                                "trunk_z": 3700,
                                "grid_step": 350,
                                "obstacle_clearance": 60,
                                "add_drops": True,
                            },
                        },
                    ],
                },
            }))
            self.assertIn("0 schema issue(s), 0 uncontained, 0 solid clash(es)", routed_out)
            self.assertIn("starter_hall.ifc", ag.accessed_paths)

            routed_bytes = Path(root, "output/routed_hall.ifc").read_bytes()
            conn = check_ifc_connectivity(
                "output/routed_hall.ifc",
                routed_bytes,
                ifc_classes=["IfcPipeSegment", "IfcPipeFitting"],
                system_name="CHW-Supply",
                target_classes=["IfcFlowTerminal"],
                target_points_m=[{"name": "entry_corridor", "xyz_m": [0.2, 3.36, 3.3]}],
                max_reach_mm=1000.0,
            )
            self.assertEqual(conn["component_count"], 1)
            self.assertEqual(conn["reach_audit"]["unreached_count"], 0)

            # Verify standalone output/solution.py executes cleanly and reproduces valid IFC4
            repro_ifc = Path(root, "output/repro_from_script.ifc")
            subprocess.run(
                [sys.executable, str(Path(root, "output/solution.py")), str(repro_ifc)],
                cwd=root,
                check=True,
            )
            repro_sch = review_ifc_schema(
                {"ifc_path": "repro.ifc", "evidence": "script parity"},
                repro_ifc.read_bytes(),
            )
            self.assertEqual(repro_sch["schema_issue_count"], 0)
            self.assertEqual(repro_sch["spatial_containment"]["counts"]["uncontained"], 0)

    def test_build_dxf_drawing_template_preservation_and_schedules_dispatch(self):
        import ezdxf
        from engineering.common.package_review import review_archive_templates
        from engineering.common.visual_geometry.dxf_inspect import inspect_dxf_geometry
        from harness_tools.guides import tool_guide

        self.assertIn("build_dxf_drawing", tool_guide("build_dxf_drawing"))

        with tempfile.TemporaryDirectory() as root:
            # Create an issued DXF template with non-default layers and a title block INSERT + ATTRIB
            tpl_doc = ezdxf.new("R2010", setup=True)
            tpl_doc.layers.add("M-CTWR-SCHD", color=3)
            tpl_doc.layers.add("G-ANNO-TTLB", color=7)
            tb = tpl_doc.blocks.new("TITLE_BLK")
            tb.add_lwpolyline([(0, 0), (420, 0), (420, 297), (0, 297)], close=True)
            tb.add_attdef("REV", insert=(380, 15), text="0")
            tb.add_attdef("SHEET", insert=(380, 25), text="M-601")
            msp = tpl_doc.modelspace()
            ins = msp.add_blockref("TITLE_BLK", (0, 0), dxfattribs={"layer": "G-ANNO-TTLB"})
            ins.add_auto_attribs({"REV": "0", "SHEET": "M-601"})
            msp.add_text("DRAFT PLACEHOLDER", dxfattribs={"layer": "G-ANNO-TTLB", "height": 3.0}).set_placement((20, 280))
            tpl_path = Path(root, "templates/cooling_tower_schedule.dxf")
            tpl_path.parent.mkdir(parents=True, exist_ok=True)
            Path(root, "output").mkdir(parents=True, exist_ok=True)
            tpl_doc.saveas(tpl_path)

            ag = Agent(LocalSession(root, "Complete cooling_tower_schedule.dxf."))

            # Overwrite guard rejects writing over template_dxf_path
            ow_err = asyncio.run(ag.run_tool("build_dxf_drawing", {
                "template_dxf_path": "templates/cooling_tower_schedule.dxf",
                "output_dxf_path": "templates/cooling_tower_schedule.dxf",
                "spec": {"units": "MM"},
            }))
            self.assertIn("error:", ow_err)

            dxf_out = asyncio.run(ag.run_tool("build_dxf_drawing", {
                "template_dxf_path": "templates/cooling_tower_schedule.dxf",
                "output_dxf_path": "output/cooling_tower_schedule.dxf",
                "spec": {
                    "units": "MM",
                    "update_attribs": {"REV": "A"},
                    "replace_texts": [{"find": "DRAFT PLACEHOLDER", "replace": "ISSUED FOR CONSTRUCTION"}],
                    "block_definitions": [
                        {
                            "name": "PUMP_SYM",
                            "circles": [{"center_xy": [0, 0], "radius": 4.0}],
                            "attdefs": [{"tag": "ID", "xy": [5, 0], "height": 2.0}],
                        }
                    ],
                    "block_inserts": [
                        {"name": "PUMP_SYM", "layer": "M-CTWR-SCHD", "xy": [320, 120], "attribs": {"ID": "CWP-1"}},
                    ],
                    "schedule_tables": [
                        {
                            "mode": "lines",
                            "layer": "M-CTWR-SCHD",
                            "origin_xy": [25, 240],
                            "text_height": 2.5,
                            "records": [
                                {"tag": "PLANT", "values": {"CELLS": 4, "FLOW_GPM": 12000}},
                                {"tag": "CT-1", "values": {"MODEL": "CTX-900"}},
                            ],
                        },
                        {
                            "mode": "grid",
                            "layer": "M-CTWR-SCHD",
                            "origin_xy": [25, 160],
                            "title": "EQUIPMENT SUMMARY",
                            "headers": ["TAG", "DUTY_KW"],
                            "rows": [["CT-1", "4500"], ["CT-2", "4500"]],
                        },
                    ],
                    "leaders": [{"layer": "M-CTWR-SCHD", "target_xy": [320, 120], "landing_xy": [345, 135], "text": "NEW PUMP"}],
                },
            }))
            self.assertIn("DXF verified", dxf_out)
            self.assertNotIn("Warning: missing template layers", dxf_out)

            out_bytes = Path(root, "output/cooling_tower_schedule.dxf").read_bytes()
            insp = inspect_dxf_geometry("output/cooling_tower_schedule.dxf", out_bytes)
            all_texts = " | ".join(t["text"] for t in insp["texts"])
            self.assertIn("ISSUED FOR CONSTRUCTION", all_texts)
            self.assertIn("PLANT CELLS 4", all_texts)
            self.assertIn("CT-1 MODEL CTX-900", all_texts)
            self.assertIn("EQUIPMENT SUMMARY", all_texts)
            rev_attribs = [ins_i["attribs"].get("REV") for ins_i in insp["inserts"] if ins_i["name"] == "TITLE_BLK"]
            self.assertEqual(rev_attribs, ["A"])

            # Package template checker sees 0 missing template layers and non-zero entities on non-default layers
            zbuf = io.BytesIO()
            with zipfile.ZipFile(zbuf, "w") as zf:
                zf.writestr("cooling_tower_schedule.dxf", out_bytes)
            tpl_issues = review_archive_templates(
                zbuf.getvalue(),
                {"cooling_tower_schedule.dxf": ("templates/cooling_tower_schedule.dxf", tpl_path.read_bytes())},
            )
            self.assertEqual(tpl_issues, [])

    def test_remaining_five_weaknesses_optimization_readonly_mcp_physics_compaction_and_ocr(self):
        from PIL import Image
        from engineering.common.self_check.documents import read_document
        from engineering.common.self_check.tables import physics_status_contradictions
        from harness import _is_readonly_mcp_tool
        from harness_tools.guides import tool_guide

        # 1) Weakness #1: Global Top-K MILP + elastic IIS + 2D parametric site/corridor optimization
        self.assertIn("solve_engineering_optimization", tool_guide("solve_engineering_optimization"))
        with tempfile.TemporaryDirectory() as root:
            ag = Agent(LocalSession(root, "Optimize selection and campus layout."))
            milp_txt = asyncio.run(ag.run_tool("solve_engineering_optimization", {
                "mode": "milp",
                "output_path": "/tmp/milp_out.json",
                "spec": {
                    "num_solutions": 3,
                    "variables": [
                        {"name": "u1", "type": "binary", "cost": 10},
                        {"name": "u2", "type": "binary", "cost": 14},
                        {"name": "u3", "type": "binary", "cost": 18},
                        {"name": "u4", "type": "binary", "cost": 22},
                    ],
                    "constraints": [
                        {"id": "CAP", "terms": {"u1": 5, "u2": 8, "u3": 10, "u4": 12}, "op": ">=", "rhs": 15},
                        {"id": "CNT", "terms": {"u1": 1, "u2": 1, "u3": 1, "u4": 1}, "op": "<=", "rhs": 2},
                    ],
                },
            }))
            self.assertIn("status=optimal, solutions=3, best_objective=28.0", milp_txt)

            site_txt = asyncio.run(ag.run_tool("solve_engineering_optimization", {
                "mode": "site_layout_2d",
                "spec": {
                    "site_bounds_xy": [[0, 0], [160, 120]],
                    "default_boundary_setback": 8.0,
                    "exclusion_zones": [{"id": "WETLAND", "polygon_xy": [[60, 40], [95, 40], [95, 75], [60, 75]]}],
                    "pads": [
                        {"id": "DC1", "size_xy": [40, 25], "height_z": 12.0, "phase": 1},
                        {"id": "DC2", "size_xy": [35, 22], "height_z": 12.0, "phase": 2},
                        {"id": "GEN", "size_xy": [12, 8], "height_z": 3.5, "phase": 1},
                        {"id": "SUB", "size_xy": [16, 14], "height_z": 5.0, "phase": 1},
                    ],
                    "separations": [
                        {"id": "GEN_DC1", "pad_a": "GEN", "pad_b": "DC1", "min_distance": 10.0, "max_distance": 35.0},
                        {"id": "DC1_DC2", "pad_a": "DC1", "pad_b": "DC2", "min_distance": 12.0},
                    ],
                    "point_distances": [
                        {"id": "SUB_ROAD", "pad": "SUB", "polyline_xy": [[0, 10], [160, 10]], "max_distance": 18.0},
                    ],
                    "los_screening": [
                        {
                            "id": "NOISE", "source_pad": "GEN", "source_z": 3.0,
                            "receiver_xy": [80, 120], "receiver_z": 1.5,
                            "barrier_pads": ["DC1"], "min_barrier_excess_z": 2.0,
                        },
                    ],
                    "corridors": [
                        {"id": "MV_P2", "from_pad": "SUB", "to_pad": "DC2", "avoid_pads": ["DC1", "GEN"], "max_length": 170.0},
                    ],
                },
            }))
            self.assertIn("all_constraints_satisfied=True, failed_constraints=0", site_txt)

            # 2) Weakness #2 & #3: Safe read-only MCP + read-only physics calculators in reviewer mode
            self.assertTrue(_is_readonly_mcp_tool("wiki_get_page", {"name": "wiki_get_page"}))
            self.assertTrue(_is_readonly_mcp_tool("nextcloud_list_files", {"name": "nextcloud_list_files"}))
            self.assertTrue(_is_readonly_mcp_tool("openproject_search", {"name": "openproject_search"}))
            self.assertFalse(_is_readonly_mcp_tool("openproject_create_work_package", {"name": "openproject_create_work_package"}))
            self.assertFalse(_is_readonly_mcp_tool("nextcloud_upload_file", {"name": "nextcloud_upload_file"}))
            self.assertFalse(_is_readonly_mcp_tool("wiki_update_page", {"name": "wiki_update_page"}))
            self.assertFalse(_is_readonly_mcp_tool("deleteItem", {"name": "deleteItem"}))
            self.assertFalse(_is_readonly_mcp_tool("get_and_delete", {"annotations": {"destructiveHint": True}}))

            class _FakeMCPServer:
                name = "mcp"

                async def call(self, tool_name, arguments):
                    return f"MCP_OK:{tool_name}:{arguments.get('id')}"

            srv = _FakeMCPServer()
            ag.read_only = True
            ag.mcp = {
                "mcp__wiki_get": (srv, {"name": "wiki_get"}),
                "mcp__openproject_create": (srv, {"name": "openproject_create"}),
            }
            ro_ok = asyncio.run(ag.run_tool("mcp__wiki_get", {"id": "std-01"}))
            self.assertEqual(ro_ok, "MCP_OK:wiki_get:std-01")
            ro_blk = asyncio.run(ag.run_tool("mcp__openproject_create", {"id": "wp-99"}))
            self.assertIn("blocks mutating MCP tool", ro_blk)

            # Authoring tools and non-/tmp specialist outputs are strictly blocked in read_only mode
            auth_blk = asyncio.run(ag.run_tool("build_dxf_drawing", {"output_dxf_path": "/tmp/x.dxf", "spec": {"units": "MM"}}))
            self.assertIn("blocks authoring tool", auth_blk)
            Path("/tmp/ro_brace_in.yaml").write_text(
                "evidence: test\nsway_brace:\n  Fp_lateral_lb: 500.0\n  brace_angle_from_vertical_deg: 45.0\n",
                encoding="utf-8",
            )
            spec_blk = asyncio.run(ag.run_tool("run_engineering_tool", {
                "tool": "check_suspended_hanger_and_brace",
                "arguments": {"input_path": "/tmp/ro_brace_in.yaml", "output_path": f"{root}/leak.json"},
            }))
            self.assertIn("only allows output_path inside /tmp/", spec_blk)
            spec_ok = asyncio.run(ag.run_tool("run_engineering_tool", {
                "tool": "check_suspended_hanger_and_brace",
                "arguments": {"input_path": "/tmp/ro_brace_in.yaml", "output_path": "/tmp/ro_brace_out.json"},
            }))
            self.assertIn("Checker status: partial", spec_ok)

            # 3) Weakness #3: Deterministic self_check physics/verdict contradictions
            bad_phys = read_document(
                "checks.csv",
                (
                    "member_id,dcr,fs,required_fs,status\n"
                    "B-01,0.82,1.85,1.50,PASS\n"
                    "B-02,1.24,1.60,1.50,PASS\n"
                    "W-01,0.75,1.18,1.50,OK\n"
                    "B-03,NaN,1.55,1.50,FAIL\n"
                ).encode("utf-8"),
            )
            p_issues = physics_status_contradictions([bad_phys])
            p_blob = "\n".join(p_issues)
            self.assertIn("non-finite or error value(s): B-03.dcr=NaN", p_blob)
            self.assertIn("B-02 (dcr=1.24 > 1.0", p_blob)
            self.assertIn("W-01 (fs=1.18 < required_fs=1.5", p_blob)

            good_phys = read_document(
                "checks.csv",
                b"member_id,dcr,fs,required_fs,status\nB-01,0.82,1.85,1.50,PASS\nB-02,1.24,1.18,1.50,FAIL\n",
            )
            self.assertEqual(physics_status_contradictions([good_phys]), [])

            # 4) Weakness #4: 240k token compaction window + persistent /tmp/context_notes.md archive
            self.assertEqual(harness.COMPACT_AT_TOKENS, 240_000)
            ag_rw = Agent(LocalSession(root, "Long task"))
            ag_rw.messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}]
            for idx in range(14):
                ag_rw.messages.append({"role": "assistant", "content": f"turn {idx}"})
                ag_rw.messages.append({"role": "tool", "tool_call_id": f"t{idx}", "content": "y" * 200})
            ag_rw.stream = AsyncMock(return_value=answer("PRESERVED_VALUE: 415 V at E-101"))
            notes_tmp = f"{root}/context_notes.md"
            with patch("harness.CONTEXT_NOTES_PATH", notes_tmp):
                self.assertTrue(asyncio.run(ag_rw.compact(force=True)))
            self.assertIn("PRESERVED_VALUE: 415 V at E-101", Path(notes_tmp).read_text(encoding="utf-8"))
            self.assertIn("Cumulative snapshots across compactions are archived at", ag_rw.messages[2]["content"])

            # 5) Weakness #6: Serve-side recognize_scan_local fallback when task container lacks tesseract (exit 127)
            scan_buf = io.BytesIO()
            Image.new("RGB", (400, 200), "white").save(scan_buf, format="PNG")
            ag_ocr = Agent(LocalSession(root, "Read scan"))
            ag_ocr.session.write_file = AsyncMock()
            ag_ocr.session.exec = AsyncMock(return_value={"exit_code": 127, "output": ""})
            fake_tsv = (
                "#turn 0\nlevel\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
                "5\t1\t1\t1\t1\t1\t30\t20\t80\t18\t94\tDN250\n"
            )
            with patch("engineering.common.visual_geometry.scan_text.recognize_scan_local", return_value=fake_tsv):
                scan_res = asyncio.run(ag_ocr.recognize_text(
                    scan_buf.getvalue(),
                    {"crop_px": [0, 0, 400, 200], "view_size_px": [400, 200]},
                ))
            self.assertTrue(ag_ocr.no_text_recognition)
            self.assertIsNotNone(scan_res)
            self.assertIn("DN250", scan_res.notes)

    def test_discipline_audit_upgrades_and_dispatcher_overwrite_guards(self):
        import ezdxf
        from engineering.civil.geotechnical.mse_wall import check_mse_wall
        from engineering.civil.hydraulics.pipe_network import solve_pipe_network_hydraulics
        from engineering.common.validation import InputError
        from engineering.electrical.cable_design.route_lengths import measure_dxf_routes
        from engineering.electrical.power_systems.arc_flash import calculate_arc_flash_ieee1584
        from engineering.electrical.specifications.short_circuit import calculate_short_circuit
        from engineering.mechanical.fire_suppression import check_fire_suppression_and_smoke
        from engineering.mechanical.hydronic_hx import size_heat_exchanger_and_hydronic_loop
        from engineering.structural.steel_beams.steel_member_composite import check_steel_member_and_composite

        # 1) Dispatcher overwrite guards on legacy specialist tools across all 4 disciplines
        with tempfile.TemporaryDirectory() as root:
            Path(root, "in.yaml").write_text("evidence: test\n", encoding="utf-8")
            ag = Agent(LocalSession(root, "test"))
            for tname in ("review_wall_footing_stability", "calculate_short_circuit", "calculate_chiller_eir", "check_steel_beam"):
                msg = asyncio.run(ag.run_tool(tname, {"input_path": f"{root}/in.yaml", "output_path": f"{root}/in.yaml"}))
                self.assertIn("output_path must differ from", msg)

        # 2) Civil: MSE wall with 2:1 strip surcharge, clogged-drain water column, and culvert splay obstruction Rc
        mse = check_mse_wall({
            "evidence": "Geotech BOD §4.2",
            "wall_height_ft": 16.0,
            "reinforcement_length_ft": 12.0,
            "reinforced_gamma_pcf": 125.0,
            "reinforced_phi_deg": 34.0,
            "retained_gamma_pcf": 120.0,
            "retained_phi_deg": 30.0,
            "water_height_ft": 4.0,
            "strip_surcharges": [{"id": "CRANE", "q_psf": 600.0, "offset_from_face_ft": 3.0, "width_ft": 4.0}],
            "layers": [
                {"id": "G1", "depth_z_ft": 6.0, "spacing_sv_ft": 2.0, "T_al_lb_per_ft": 2400.0,
                 "obstruction_width_ft": 1.5, "panel_width_ft": 5.0},
            ],
        })
        self.assertGreater(mse["external_static"]["Pw_hydrostatic_lb_per_ft"], 490.0)
        self.assertAlmostEqual(mse["internal_layers"]["layers"][0]["Rc_coverage"], 0.70, places=3)
        self.assertGreater(mse["internal_layers"]["layers"][0]["strip_delta_sigma_v_psf"], 200.0)

        # 3) Civil: Pumped pipe network with check valve & brine SG > 1.0
        net = solve_pipe_network_hydraulics({
            "evidence": "Brine force main",
            "fluid_sg": 1.15,
            "nodes": [
                {"id": "SUMP", "elevation_ft": 100.0, "fixed_head_ft": 105.0},
                {"id": "DISCH", "elevation_ft": 140.0, "demand_gpm": 500.0},
            ],
            "pipes": [
                {"id": "PUMP-1", "from_node": "SUMP", "to_node": "DISCH", "length_ft": 400.0, "diameter_in": 6.0,
                 "pump_shutoff_head_ft": 120.0, "pump_design_flow_gpm": 600.0, "pump_design_head_ft": 90.0},
            ],
        })
        self.assertTrue(net["baseline"]["converged"])
        self.assertAlmostEqual(net["baseline"]["pipes"][0]["flow_gpm"], 500.0, places=1)
        self.assertGreater(net["baseline"]["nodes"]["DISCH"]["pressure_psi"], 25.0)

        # 4) Electrical: IEEE 1584-2018 VCB vs HCB + enclosure size CF, closed-transition short-circuit tie, metric DXF route
        af = calculate_arc_flash_ieee1584({
            "evidence": "AF-2018",
            "edition": "2018",
            "buses": [
                {"id": "SWGR-VCB", "voltage_kv": 0.48, "bolted_fault_ka": 25.0, "clearing_time_s": 0.10, "electrode_config": "VCB"},
                {"id": "SWGR-HCB", "voltage_kv": 0.48, "bolted_fault_ka": 25.0, "clearing_time_s": 0.10, "electrode_config": "HCB",
                 "enclosure_h_mm": 900.0, "enclosure_w_mm": 900.0, "enclosure_d_mm": 600.0},
                {"id": "MV-SWGR", "voltage_kv": 4.16, "bolted_fault_ka": 18.0, "clearing_time_s": 0.15, "electrode_config": "VCBB"},
            ],
        })
        b_vcb, b_hcb, b_mv = af["buses"]
        self.assertEqual(b_vcb["method"], "IEEE_1584_2018_empirical")
        self.assertGreater(b_hcb["incident_energy_cal_cm2"], b_vcb["incident_energy_cal_cm2"])
        self.assertGreater(b_mv["arcing_current_100pct_ka"], 14.0)

        sc = calculate_short_circuit({
            "basis_evidence": "Single-line",
            "motor_contribution": {"fla_multiplier": 4.0, "voltages_v": [480.0], "evidence": "IEEE 141"},
            "source": {"voltage_v": 13800.0, "fault_mva": 500.0, "x_r": 10.0, "evidence": "Utility"},
            "buses": [
                {"id": "MSB-A", "upstream": None, "voltage_v": 480.0, "motor_fla_a": 200.0,
                 "minimum_rating_ka": 65.0, "standard_ratings_ka": [35.0, 65.0, 100.0], "evidence": "SLD",
                 "elements": [
                     {"kind": "transformer", "primary_v": 13800.0, "secondary_v": 480.0, "kva": 2500.0, "impedance_pct": 5.75, "x_r": 8.0, "evidence": "TX-A"},
                     {"kind": "busway", "length_ft": 50.0, "sets": 1, "r_ohm_per_1000ft": 0.008, "x_ohm_per_1000ft": 0.015, "evidence": "BW-A"},
                 ]},
                {"id": "MSB-B", "upstream": None, "voltage_v": 480.0, "motor_fla_a": 200.0,
                 "minimum_rating_ka": 65.0, "standard_ratings_ka": [35.0, 65.0, 100.0], "evidence": "SLD",
                 "elements": [
                     {"kind": "transformer", "primary_v": 13800.0, "secondary_v": 480.0, "kva": 2500.0, "impedance_pct": 5.75, "x_r": 8.0, "evidence": "TX-B"},
                 ]},
            ],
            "closed_transition_ties": [
                {"id": "TIE-AB", "bus_a": "MSB-A", "bus_b": "MSB-B", "breaker_rating_ka": 65.0, "evidence": "CTT spec"},
            ],
        })
        tie = sc["closed_transition_ties"][0]
        self.assertEqual(tie["status"], "fail_exceeds_kaic")
        self.assertGreater(tie["governing_parallel_fault_ka"], 80.0)

        doc_mm = ezdxf.new("R2010")
        doc_mm.header["$INSUNITS"] = 4  # millimeters
        msp = doc_mm.modelspace()
        msp.add_lwpolyline([(0.0, 0.0), (3048.0, 0.0)], dxfattribs={"layer": "E-FEEDER-1"})
        msp.add_text("F1 LABEL", dxfattribs={"layer": "E-FEEDER-1", "insert": (500.0, 100.0)})
        sbuf = io.StringIO()
        doc_mm.write(sbuf)
        rt = measure_dxf_routes(
            {
                "source_path": "plan_mm.dxf",
                "source_evidence": "Metric layout",
                "allow_unit_conversion": True,
                "allow_layer_annotations": True,
                "termination_allowance_each_ft": 5.0,
                "allowance_evidence": "Spec",
                "routes": [{"circuit": "F1", "layer": "E-FEEDER-1", "vertical_ft": 10.0, "vertical_evidence": "Riser"}],
            },
            sbuf.getvalue().encode("utf-8"),
        )
        self.assertAlmostEqual(rt["routes"][0]["horizontal_ft"], 10.0, places=4)
        self.assertEqual(rt["routes"][0]["length_ft_rounded_up"], 30)

        # 5) Mechanical: IG-541 inert flooding + blower-door exponent n + relief vent, and PAO dielectric manifold balancing
        fs = check_fire_suppression_and_smoke({
            "evidence": "NFPA 2001 test",
            "clean_agent_hold_time": {
                "agent": "ig_541",
                "enclosure_volume_m3": 400.0,
                "enclosure_height_m": 4.0,
                "protected_height_m": 3.0,
                "design_conc_pct": 42.0,
                "ela_m2": 0.015,
                "leakage_exponent_n": 0.65,
                "max_enclosure_pressure_pa": 250.0,
                "discharge_time_s": 60.0,
            },
        })
        ca = fs["clean_agent_hold_time"]
        self.assertGreater(ca["required_inert_volume_std_m3"], 210.0)
        self.assertGreater(ca["min_pressure_relief_free_area_m2"], 0.20)

        hx = size_heat_exchanger_and_hydronic_loop({
            "evidence": "Immersion pod CDU",
            "plate_hx": {
                "duty_kw": 400.0, "hot_fluid": "pao_dielectric", "cold_fluid": "water",
                "hot_in_F": 118.4, "hot_out_F": 104.0, "cold_in_F": 86.0, "cold_out_F": 98.0,
            },
            "parallel_manifold_balancing": {
                "arrangement": "direct_return",
                "fluid": "pao_dielectric",
                "header_bay_dp_psi": 0.4,
                "min_valve_dp_psi": 1.5,
                "branches": [
                    {"id": f"TANK-{i + 1}", "flow_gpm": 56.8, "unit_dp_psi": 6.0}
                    for i in range(8)
                ],
            },
        })
        self.assertGreater(hx["plate_hx"]["hot_flow_gpm"], 440.0)
        self.assertEqual(hx["parallel_manifold_balancing"]["index_branch_id"], "TANK-8")
        self.assertLess(
            hx["parallel_manifold_balancing"]["branches"][0]["required_Cv"],
            hx["parallel_manifold_balancing"]["branches"][7]["required_Cv"],
        )

        # 6) Structural: AISC 360 Ch. F2 LTB + Ch. E/H1 interaction + ASCE 7 multi-story ELF & P-Delta
        st = check_steel_member_and_composite({
            "evidence": "W18x50 & 2-story hall frame",
            "compression": {"Ag_in2": 14.7, "Fy_ksi": 50.0, "rx_in": 7.38, "ry_in": 1.65, "Lx_ft": 16.0, "Ly_ft": 16.0},
            "beam_flexure_ltb": {
                "Fy_ksi": 50.0, "Zx_in3": 101.0, "Sx_in3": 88.9, "ry_in": 1.65,
                "rts_in": 1.98, "J_in4": 1.24, "ho_in": 17.4, "Lb_ft": 12.0, "Cb": 1.14, "Mu_kip_ft": 250.0,
            },
            "Mcy_kip_ft": 60.0,
            "load_cases": [{"id": "LC1", "Pr_kip": 80.0, "Mrx_kip_ft": 200.0, "Mry_kip_ft": 5.0}],
            "multi_story_seismic": {
                "SDS": 0.80, "SD1": 0.45, "R": 3.25, "Cd": 3.25, "Ie": 1.25, "T_s": 0.65,
                "stories": [
                    {"id": "L2", "height_hx_ft": 22.0, "weight_wx_kip": 4500.0, "story_stiffness_k_kip_per_in": 1800.0},
                    {"id": "ROOF", "height_hx_ft": 44.0, "weight_wx_kip": 3200.0, "story_stiffness_k_kip_per_in": 1500.0},
                ],
            },
        })
        self.assertEqual(st["beam_flexure_ltb"]["ltb_zone"], "inelastic_ltb")
        self.assertEqual(st["beam_flexure_ltb"]["status"], "pass")
        self.assertEqual(st["interaction_cases"][0]["status"], "pass")
        self.assertEqual(len(st["multi_story_seismic"]["stories"]), 2)
        self.assertGreater(st["multi_story_seismic"]["base_shear_V_kip"], 1500.0)

    def test_second_discipline_audit_12_upgrades_and_catalog(self):
        from engineering.civil.geotechnical.drilled_pier import check_drilled_pier_lateral
        from engineering.civil.geotechnical.mat_foundation import check_mat_foundation
        from engineering.civil.hydraulics.stormwater_channel import analyze_stormwater_and_hydraulics
        from engineering.electrical.cable_design.cable_pulling import check_cable_pull
        from engineering.electrical.power_systems.harmonics_protection import check_harmonics_and_protection
        from engineering.electrical.power_systems.ups_battery_dc import size_ups_battery_and_dc_feeder
        from engineering.mechanical.airside_hvac import analyze_airside_psychrometrics_and_duct
        from engineering.mechanical.pipe_stress_vibration import check_pipe_expansion_and_vibration
        from engineering.mechanical.thermal_stackup import analyze_thermal_stackup_and_condensation
        from engineering.structural.anchors.aci318_anchors import check_concrete_anchors_aci318
        from engineering.structural.anchors.hanger_and_brace import check_suspended_hanger_and_brace
        from engineering.structural.concrete.slab_on_grade import check_slab_on_grade
        from harness_tools import SPECIALIST_TOOLS, common
        from harness_tools.catalog import rank_tools_scored

        # 0) Catalog discoverability for newly added domain capabilities
        offered = [*common.TOOLS, *(t for g in SPECIALIST_TOOLS.values() for t in g)]
        tmap = {t["function"]["name"]: t["function"]["description"] for t in offered}
        self.assertEqual(rank_tools_scored("lateral torsional buckling ltb", tmap)[0][0], "check_steel_member_and_composite")
        self.assertEqual(rank_tools_scored("two phase immersion rupture disc", tmap)[0][0], "analyze_thermal_stackup_and_condensation")
        self.assertEqual(rank_tools_scored("transformer vault louver ventilation", tmap)[0][0], "analyze_airside_psychrometrics_and_duct")
        self.assertEqual(rank_tools_scored("rooftop curb wind uplift anchorage", tmap)[0][0], "check_suspended_hanger_and_brace")
        self.assertEqual(rank_tools_scored("adhesive anchor bond strength aci318", tmap)[0][0], "check_concrete_anchors_aci318")

        # 1) Civil: TR-55 Tc + IDF, circular storm sewer, and box culvert
        sw = analyze_stormwater_and_hydraulics({
            "evidence": "Site drainage",
            "runoff": {
                "area_acres": 8.0, "C_rational": 0.85,
                "time_of_concentration": {
                    "sheet_flow": {"length_ft": 100.0, "manning_n": 0.011, "p2_2yr_24hr_in": 3.5, "slope_ft_per_ft": 0.02},
                    "shallow_concentrated": {"length_ft": 400.0, "slope_ft_per_ft": 0.015, "surface": "paved"},
                },
                "idf_curve": {"a": 65.0, "b": 10.0, "c": 0.82},
            },
            "open_channel": {"shape": "circular", "diameter_in": 24.0, "flow_cfs": 12.0, "slope_ft_per_ft": 0.008, "manning_n": 0.013},
            "culvert": {"shape": "box", "span_ft": 6.0, "rise_ft": 4.0, "flow_cfs": 140.0, "length_ft": 80.0, "slope_ft_per_ft": 0.01},
        })
        self.assertGreater(sw["runoff"]["rational"]["Q_peak_cfs"], 25.0)
        self.assertEqual(sw["open_channel"]["capacity_status"], "pass")
        self.assertEqual(sw["culvert"]["shape"], "box")

        # 2) Civil: Drilled shaft axial compression & uplift + Mat foundation groundwater buoyancy
        pier = check_drilled_pier_lateral({
            "evidence": "Gantry shaft",
            "axial_capacity": {
                "diameter_ft": 3.0, "groundwater_depth_ft": 10.0, "tip_N60": 35.0,
                "Pr_compression_kip": 220.0, "Pr_uplift_kip": 60.0,
                "layers": [
                    {"id": "CLAY", "top_ft": 0.0, "bottom_ft": 15.0, "soil_type": "cohesive", "gamma_pcf": 120.0, "cu_ksf": 2.0},
                    {"id": "SAND", "top_ft": 15.0, "bottom_ft": 35.0, "soil_type": "cohesionless", "gamma_pcf": 128.0},
                ],
            },
        })
        self.assertEqual(pier["axial_capacity"]["compression_status"], "pass")
        self.assertEqual(pier["axial_capacity"]["uplift_status"], "pass")

        mat = check_mat_foundation({
            "evidence": "Vault pad", "length_x_ft": 20.0, "width_y_ft": 12.0, "thickness_ft": 3.0, "q_allow_ksf": 3.5,
            "submerged_depth_ft": 2.0,
            "load_cases": [{"id": "SEIS", "P_additional_kip": 80.0, "Vx_kip": 18.0, "load_height_above_base_ft": 7.0}],
        })
        self.assertEqual(mat["cases"][0]["buoyancy_status"], "pass")
        self.assertAlmostEqual(mat["cases"][0]["My_kip_ft"], 126.0, places=2)

        # 3) Electrical: IEEE 485 stepped duty cycle + charger + H2, LSIG short-time + CT saturation, 1-cable exact vertical bend
        bat = size_ups_battery_and_dc_feeder({
            "evidence": "125VDC substation battery",
            "battery_dc_sizing": {
                "v_eod_string_v": 105.0, "nominal_dc_v": 125.0, "string_ah_rating": 250.0,
                "charger_recharge_hours": 8.0, "continuous_dc_load_amps": 15.0, "overcharge_amps_per_string": 2.0,
                "duty_cycle_steps": [
                    {"id": "TRIP", "duration_min": 1.0, "load_amps": 200.0, "kt_capacity_factor": 0.65},
                    {"id": "CTRL", "duration_min": 239.0, "load_amps": 40.0, "kt_capacity_factor": 4.10},
                ],
            },
        })
        self.assertGreaterEqual(bat["battery_dc_sizing"]["ieee485_duty_cycle"]["required_design_ah"], 180.0)
        self.assertGreater(bat["battery_dc_sizing"]["charger_sizing"]["required_charger_output_amps"], 35.0)
        self.assertGreater(bat["battery_dc_sizing"]["hydrogen_evolution_cfm"], 0.0)

        prot = check_harmonics_and_protection({
            "evidence": "LSIG & CT check",
            "relay_coordination": {
                "pairs": [{
                    "id": "MSB-FDR", "min_cti_s": 0.15, "fault_currents_amps": [6000.0],
                    "downstream": {"pickup_amps": 800.0, "tds": 1.0, "short_time_pickup_amps": 4000.0, "short_time_delay_s": 0.10},
                    "upstream": {"pickup_amps": 1600.0, "tds": 1.5, "short_time_pickup_amps": 5000.0, "short_time_delay_s": 0.30},
                }],
                "ct_saturation": [{
                    "id": "CT-1", "ct_primary_amps": 1200.0, "ansi_c_class_v": 200.0,
                    "ct_winding_r_ohm": 0.25, "lead_one_way_ft": 80.0, "max_fault_primary_amps": 24000.0, "system_xr_ratio": 12.0,
                }],
            },
        })
        self.assertEqual(prot["relay_coordination"]["pairs"][0]["status"], "pass")
        self.assertEqual(prot["relay_coordination"]["ct_saturation"][0]["ac_saturation_status"], "pass")
        self.assertFalse(prot["relay_coordination"]["ct_saturation"][0]["dc_transient_saturation_free"])

        pull = check_cable_pull({
            "evidence": "Single triplex MV pull", "cable_count": 1,
            "cable_diameter_in": 2.4, "conduit_inside_diameter_in": 4.0,
            "weight_per_cable_lb_per_ft": 3.8, "conductor_area_cmil": 500000,
            "load_bearing_conductors": 1, "tension_coefficient_lb_per_cmil": 0.008,
            "tension_cap_lb": 5000.0, "initial_tension_lb": 150.0,
            "max_sidewall_lb_per_ft": 1000.0, "minimum_bend_radius_in": 36.0,
            "fill_limit_pct": 53.0, "jam_ratio_min": 2.8, "jam_ratio_max": 3.2,
            "sections": [
                {"id": "H1", "kind": "straight", "length_ft": 100.0, "friction": 0.30, "evidence": "duct"},
                {"id": "ELB", "kind": "vertical_bend_exact", "angle_deg": 90.0, "radius_in": 36.0,
                 "friction": 0.30, "forward_transition": "horiz_to_up", "evidence": "riser"},
            ],
        })
        self.assertEqual(pull["configuration"], "single")
        self.assertEqual(pull["directions"][0]["tension_comparison"], "pass")

        # 4) Mechanical: 2-phase immersion relief + QD leak containment, vault louver + condensate, shoe seating/gusset clash
        ts = analyze_thermal_stackup_and_condensation({
            "evidence": "Tasks 42 & 44",
            "two_phase_immersion_relief": {
                "it_load_kw": 200.0, "latent_heat_hfg_kj_kg": 88.0, "molecular_weight_g_mol": 338.0,
                "set_pressure_kpa_g": 35.0, "vapor_headspace_m3": 1.8,
                "operating_headspace_kpa_abs": 104.0, "vapor_pressure_at_op_kpa_abs": 101.0,
                "provided_orifice_area_cm2": 45.0,
            },
            "liquid_leak_containment": {
                "line_pressure_kpa_g": 240.0, "leak_orifice_diameter_mm": 4.0,
                "detection_plus_isolation_time_s": 18.0, "drip_tray_capacity_L": 15.0,
                "qd_elevation_above_busbar_m": 0.6, "horizontal_distance_to_busbar_m": 0.8,
            },
        })
        self.assertTrue(ts["two_phase_immersion_relief"]["ncg_purge_required"])
        self.assertEqual(ts["two_phase_immersion_relief"]["relief_sizing_status"], "pass")
        self.assertEqual(ts["liquid_leak_containment"]["containment_status"], "pass")
        self.assertTrue(ts["liquid_leak_containment"]["busbar_spray_impingement_risk"])

        air = analyze_airside_psychrometrics_and_duct({
            "evidence": "Tasks 51, 54 & 55",
            "psychrometrics_and_coil": {
                "airflow_cfm": 10000.0, "entering_Tdb_F": 86.0, "entering_RH_pct": 70.0,
                "leaving_Tdb_F": 54.0, "leaving_RH_pct": 95.0,
            },
            "vault_and_spot_ventilation": {
                "heat_loss_kw": 120.0, "max_temp_rise_C": 10.0,
                "max_louver_free_velocity_fpm": 500.0, "louver_free_area_pct": 50.0,
                "spot_cooler_mode": "water_cooled", "spot_cooler_cop": 3.2,
            },
        })
        self.assertGreater(air["psychrometrics_and_coil"]["condensate_removal_gph"], 20.0)
        self.assertAlmostEqual(air["vault_and_spot_ventilation"]["required_airflow_m3_s"], 9.907, places=2)

        ps = check_pipe_expansion_and_vibration({
            "evidence": "Tasks 48 & 49",
            "pipe_thermal_expansion": {
                "pipe_length_m": 120.0, "outer_diameter_mm": 273.0, "t_min_C": 6.0, "t_max_C": 45.0,
                "station_from_anchor_m": 60.0, "shoe_length_mm": 250.0, "nearest_gusset_clearance_mm": 20.0,
            },
            "vibration_isolation": {
                "operating_rpm": 1780.0, "static_deflection_in": 1.5,
                "expected_lateral_offset_in": 0.35, "flex_max_lateral_offset_in": 0.50,
            },
        })
        self.assertEqual(ps["pipe_thermal_expansion"]["shoe_and_clearance_audit"]["shoe_seating_status"], "pass")
        self.assertEqual(ps["pipe_thermal_expansion"]["shoe_and_clearance_audit"]["gusset_clash_status"], "fail_clash")
        self.assertEqual(ps["vibration_isolation"]["flex_connector"]["status"], "pass")

        # 5) Structural: SOG adjacent rack posts + dowel bearing, ACI 318 adhesive bond, rooftop curb 2-tier anchorage
        sog = check_slab_on_grade({
            "evidence": "AI rack bay & joint", "thickness_in": 8.0, "fc_psi": 4500.0, "subgrade_k_pci": 150.0,
            "dowel_joint": {"dowel_diameter_in": 1.0, "dowel_spacing_in": 12.0, "transferred_load_lb": 4500.0},
            "load_cases": [{
                "id": "POST", "load_lb": 7500.0, "contact_width_in": 5.0, "contact_length_in": 5.0,
                "adjacent_loads": [{"load_lb": 7500.0, "spacing_in": 10.0}],
            }],
        })
        self.assertGreater(sog["cases"][0]["adjacent_superposed_stress_psi"], 80.0)
        self.assertEqual(sog["dowel_joint"]["bearing_status"], "pass")

        anc = check_concrete_anchors_aci318({
            "evidence": "Epoxy retrofit", "anchor_type": "post_installed", "cracked_concrete": True,
            "fc_psi": 4000.0, "hef_in": 4.5, "da_in": 0.625, "Ase_in2": 0.226, "futa_psi": 72500.0, "ha_in": 10.0,
            "nx": 2, "ny": 2, "sx_in": 12.0, "sy_in": 12.0, "ca1_in": 10.0,
            "tau_cr_psi": 650.0, "tau_uncr_psi": 1100.0, "shear_parallel_to_ca1": True,
            "Nua_group_lb": 4000.0, "Vua_group_lb": 3000.0,
        })
        self.assertIsNotNone(anc["tension"]["adhesive_bond"])
        self.assertEqual(anc["tension"]["governing_mode"], "adhesive_bond_tension")
        self.assertEqual(anc["interaction"]["power_5_3_status"], "pass")

        curb = check_suspended_hanger_and_brace({
            "evidence": "Task 50 rooftop cooler",
            "rooftop_curb_anchorage": {
                "unit_weight_lb": 3800.0, "curb_weight_lb": 650.0,
                "unit_length_ft": 12.0, "unit_width_ft": 5.0, "unit_height_ft": 6.0, "curb_height_ft": 2.0,
                "qh_psf": 34.0, "roof_zone": "zone_3_corner", "sds": 0.90,
                "unit_to_curb_fasteners_total": 24, "unit_to_curb_tension_cap_lb": 600.0, "unit_to_curb_shear_cap_lb": 800.0,
            },
        })
        rc = curb["rooftop_curb_anchorage"]
        self.assertFalse(rc["curb_to_structure_interface"]["curb_load_path_verified"])
        self.assertGreater(
            rc["curb_to_structure_interface"]["tension_line_demand_lb"],
            rc["unit_to_curb_interface"]["tension_line_demand_lb"],
        )

    def test_multimodal_reading_final_audit_all_7_fixes(self):
        import asyncio
        import copy
        import io
        import json
        import tempfile
        import zipfile
        import zlib
        from pathlib import Path
        from unittest.mock import AsyncMock, patch

        import ezdxf
        import numpy as np
        from openpyxl import Workbook
        from PIL import Image, ImageDraw
        from pypdf import PdfWriter

        from engineering.common.document_search import search_project_documents
        from engineering.common.file_diff import diff_engineering_files
        from engineering.common.validation import InputError
        from engineering.common.visual_geometry.drawing_images import prepare_image_view
        from engineering.common.visual_geometry.drawing_view import drawing_view
        from engineering.common.visual_geometry.dxf_pages import _pdf_safe_text
        from engineering.common.visual_geometry.pdf_pages import page_notes, prepare_page_view
        from engineering.common.visual_geometry.pdf_tables import extract_pdf_tables
        from engineering.common.visual_geometry.raster_lines import raster_segments
        from engineering.common.visual_geometry.scan_text import recognition_image, recognition_script
        from harness import Agent, Reply, response_input
        from tests.test_completion_checks import LocalSession
        from tests.test_drawing_aids import pdf_with

        # 1) Vision API detail='high' + drop_image_detail() 400 fallback + length-truncation image retention
        with tempfile.TemporaryDirectory() as root:
            img_buf = io.BytesIO()
            Image.new("RGB", (200, 120), "white").save(img_buf, format="PNG")
            Path(root, "detail.png").write_bytes(img_buf.getvalue())

            class TruncatingAgent(Agent):
                def __init__(self, session):
                    super().__init__(session)
                    self.turn = 0
                    self.seen = []

                async def complete(self, *args, **kwargs):
                    self.seen.append(copy.deepcopy(self.messages))
                    self.turn += 1
                    r = Reply()
                    if self.turn == 1:
                        r.calls = {
                            0: {"id": "c1", "name": "view_image", "arguments": json.dumps({"path": "detail.png"}),
                                "extra": {}, "function_extra": {}},
                        }
                        r.finish = "tool_calls"
                    elif self.turn == 2:
                        r.text = "Row 1: 100A"
                        r.finish = "length"
                    else:
                        r.text = " Row 2: 200A"
                        r.finish = "stop"
                    return r

            with patch("harness.MAX_AUTOMATIC_READINGS", 0):
                agent = TruncatingAgent(LocalSession(root, "Read detail.png"))
                agent.no_text_recognition = True
                agent._no_local_ocr = True
                out = asyncio.run(agent.run())
            self.assertIn("Row 1: 100A", out)
            # Turn 2 saw image with detail='high' AND Turn 3 (after finish='length') STILL had image in context!
            self.assertEqual(agent.seen[1][-1]["content"][1]["image_url"]["detail"], "high")
            self.assertEqual(response_input(agent.seen[1])[-1]["content"][1]["detail"], "high")
            self.assertTrue(any(
                isinstance(m.get("content"), list)
                and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
                for m in agent.seen[2]
            ))
            # After normal stop on turn 3, image bytes are released
            self.assertFalse(any(
                isinstance(m.get("content"), list)
                and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
                for m in agent.messages
            ))

            # drop_image_detail() gracefully recovers if an endpoint rejects image_url.detail
            agent2 = Agent(LocalSession(root, "test"))
            agent2.messages = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA", "detail": "high"}}]}]
            self.assertTrue(asyncio.run(agent2.remedy("400 Unsupported parameter 'detail' in image_url")))
            self.assertIsNone(agent2.image_detail)
            self.assertNotIn("detail", agent2.messages[0]["content"][0]["image_url"])

        # 2) Compressed PDF 1.5 /ObjStm /Annots + full /Rect crop + /RC fallback
        # Build a genuine PDF 1.5 file where Page + Annot objects live inside a FlateDecode /ObjStm so b"/Annots" is absent from raw bytes.
        obj3 = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Annots [4 0 R] >>"
        obj4 = b"<< /Type /Annot /Subtype /FreeText /Rect [50 100 300 500] /T (EOR) /RC (<p>Revise beam to W18x50</p>) >>"
        header_stm = f"3 0 4 {len(obj3) + 1} ".encode()
        raw_stm = header_stm + obj3 + b"\n" + obj4
        comp_stm = zlib.compress(raw_stm)
        pdf_objs = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
            (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
            (5, (
                f"<< /Type /ObjStm /N 2 /First {len(header_stm)} /Filter /FlateDecode /Length {len(comp_stm)} >>\nstream\n".encode()
                + comp_stm + b"\nendstream"
            )),
        ]
        buf = bytearray(b"%PDF-1.5\n")
        offs: dict[int, int] = {}
        for oid, body in pdf_objs:
            offs[oid] = len(buf)
            buf += f"{oid} 0 obj\n".encode() + body + b"\nendobj\n"
        # XRef stream (object 6) with entries 0..6: /W [1 4 1]
        xref_off = len(buf)
        xref_rows = bytearray()
        def add_xref(typ: int, f2: int, f3: int) -> None:
            xref_rows.extend(bytes([typ]) + f2.to_bytes(4, "big") + bytes([f3]))
        add_xref(0, 0, 255)      # 0 free
        add_xref(1, offs[1], 0)  # 1 Catalog
        add_xref(1, offs[2], 0)  # 2 Pages
        add_xref(2, 5, 0)        # 3 Page inside ObjStm 5 idx 0
        add_xref(2, 5, 1)        # 4 Annot inside ObjStm 5 idx 1
        add_xref(1, offs[5], 0)  # 5 ObjStm
        add_xref(1, xref_off, 0) # 6 XRef
        buf += (
            f"6 0 obj\n<< /Type /XRef /Size 7 /W [1 4 1] /Root 1 0 R /Length {len(xref_rows)} >>\nstream\n".encode()
            + bytes(xref_rows)
            + f"\nendstream\nendobj\nstartxref\n{xref_off}\n%%EOF".encode()
        )
        objstm_pdf = bytes(buf)
        self.assertNotIn(b"/Annots", objstm_pdf)
        # Crop lower half of the tall revision box (PDF y=100..250 -> page px y=1506..1922 on 1700x2200 sheet)
        meta_a, _ = prepare_page_view(objstm_pdf, 1, crop_px=[100, 1500, 900, 2000])
        self.assertTrue(any("W18x50" in ln[2] for ln in meta_a["text_lines"]))

        # 3) Form-XObject-wrapped raster scan + invisible OCR layer (3 Tr)
        img_stream = b"\xff\xff\xff" * 4
        form_content = b"q 518.4 0 0 259.2 0 0 cm /Im0 Do Q"
        inv_text = b" ".join(
            f"BT 3 Tr /F1 10 Tf 20 {20 + 12 * i} Td (OCR LINE {i}) Tj ET".encode() for i in range(16)
        )
        page_content = b"q /Fm0 Do Q " + inv_text
        f_objs = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 518.4 259.2] "
                b"/Resources << /Font << /F1 4 0 R >> /XObject << /Fm0 6 0 R >> >> /Contents 5 0 R >>"
            ),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(page_content), page_content),
            (
                b"<< /Type /XObject /Subtype /Form /BBox [0 0 518.4 259.2] "
                b"/Resources << /XObject << /Im0 7 0 R >> >> /Length %d >>\nstream\n%s\nendstream"
                % (len(form_content), form_content)
            ),
            (
                b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 "
                b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Length %d >>\nstream\n%s\nendstream"
                % (len(img_stream), img_stream)
            ),
        ]
        f_out, f_offs = bytearray(b"%PDF-1.4\n"), []
        for idx, body in enumerate(f_objs, 1):
            f_offs.append(len(f_out))
            f_out += b"%d 0 obj\n%s\nendobj\n" % (idx, body)
        f_xref = len(f_out)
        f_out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(f_objs) + 1)
        f_out += b"".join(b"%010d 00000 n \n" % off for off in f_offs)
        f_out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(f_objs) + 1, f_xref)
        inv_view = drawing_view("pre_ocr.pdf", bytes(f_out))
        self.assertTrue(inv_view.metadata["has_raster_scan"])
        self.assertTrue(inv_view.metadata["invisible_ocr_layer"])
        self.assertTrue(inv_view.readable_scan)
        self.assertIn("NOT exact CAD vector text", inv_view.notes)

        # 4) Minus-sign preservation, superscript '^', stacked-row split, and extract_pdf_tables wrapped rows + scan warn
        sign_pdf = pdf_with(
            b"BT /F1 10 Tf 40 200 Td (-12.50 FT) Tj ET "
            b"BT /F1 10 Tf 200 200 Td (10) Tj /F1 6 Tf 3 Ts (4) Tj 0 Ts ET "
            b"BT /F1 10 Tf 350 200 Td (120) Tj 0 -13 Td (140) Tj ET"
        )
        m_sign, _ = prepare_page_view(sign_pdf)
        texts_sign = [ln[2] for ln in m_sign["text_lines"]]
        self.assertTrue(any("-12.50 FT" in t for t in texts_sign), texts_sign)
        self.assertTrue(any("10^4" in t for t in texts_sign), texts_sign)
        self.assertTrue(any(t == "120" for t in texts_sign) and any(t == "140" for t in texts_sign), texts_sign)

        wrap_pdf = pdf_with(
            b"BT /F1 10 Tf 40 200 Td (Tag) Tj 120 0 Td (Description) Tj 220 0 Td (GPM) Tj ET "
            b"BT /F1 10 Tf 40 180 Td (P-1) Tj 120 0 Td (Chilled water primary) Tj 220 0 Td (1200) Tj ET "
            b"BT /F1 10 Tf 160 168 Td (with VFD bypass) Tj ET "
            b"BT /F1 10 Tf 40 148 Td (P-2) Tj 120 0 Td (Condenser water) Tj 220 0 Td (1500) Tj ET"
        )
        tbl_rep = extract_pdf_tables("pumps.pdf", wrap_pdf)
        self.assertEqual(tbl_rep["table_count"], 1)
        self.assertEqual(len(tbl_rep["tables"][0]["rows"]), 2)
        self.assertIn("with VFD bypass", tbl_rep["tables"][0]["rows"][0][1])

        blank_rep = extract_pdf_tables("scanned.pdf", pdf_with(b""))
        self.assertEqual(blank_rep["likely_scanned_pages"], [1])
        self.assertIn("likely scanned PDF", blank_rep["warning"])

        # 5) Letter-size scan OCR enabled, #no-rotations local fallback, and dark-mode inversion
        w_let = PdfWriter()
        w_let.add_blank_page(width=612, height=792)  # US Letter: 1700x2200 px at 200 dpi
        b_let = io.BytesIO()
        w_let.write(b_let)
        let_view = drawing_view("letter_scan.pdf", b_let.getvalue())
        self.assertTrue(let_view.readable_scan)
        self.assertIn("#no-rotations", recognition_script("/tmp/x.png"))

        with tempfile.TemporaryDirectory() as root:
            session = LocalSession(root, "test")
            session.exec = AsyncMock(return_value={"exit_code": 0, "output": "#turn 0\n#no-rotations\n"})
            session.write_file = AsyncMock()
            ag_ocr = Agent(session)
            fake_tsv = (
                "#turn 0\nlevel\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
                "5\t1\t1\t1\t1\t1\t10\t10\t50\t12\t95\tDN200\n"
            )
            with patch("engineering.common.visual_geometry.scan_text.recognize_scan_local", return_value=fake_tsv) as m_loc:
                res_ocr = asyncio.run(ag_ocr.recognize_text(img_buf.getvalue(), {"crop_px": [0, 0, 200, 120], "view_size_px": [200, 120]}))
            self.assertEqual(m_loc.call_count, 1)
            self.assertTrue(ag_ocr._prefer_local_ocr)
            self.assertIsNotNone(res_ocr)
            self.assertIn("DN200", res_ocr.text)

        dark_img = Image.new("RGB", (400, 200), "black")
        ImageDraw.Draw(dark_img).line([(40, 100), (360, 100)], fill="white", width=4)
        dark_buf = io.BytesIO()
        dark_img.save(dark_buf, format="PNG")
        rec_bytes, _ = recognition_image(dark_buf.getvalue())
        with Image.open(io.BytesIO(rec_bytes)) as inv_rec:
            self.assertGreater(float(np.median(np.asarray(inv_rec.convert("L")))), 200.0)
        segs_dark, _ = raster_segments(np.asarray(dark_img.convert("L"), dtype=np.float32), 40)
        self.assertGreater(len(segs_dark), 0)

        # 6) Overhanging tile clamping in Agent.view_image + multi-page TIFF support
        with tempfile.TemporaryDirectory() as root:
            Path(root, "sheet.pdf").write_bytes(sign_pdf)  # 1440x720 px
            ag_tile = Agent(LocalSession(root, "test"))
            tile_out = asyncio.run(ag_tile.run_tool("view_image", {"path": "sheet.pdf", "crop_px": [1000, 0, 1800, 800]}))
            self.assertIn("clamped to [1000, 0, 1440, 720]", tile_out)

        tiff_buf = io.BytesIO()
        p1 = Image.new("RGB", (120, 80), "white")
        p2 = Image.new("RGB", (160, 90), "white")
        p1.save(tiff_buf, format="TIFF", save_all=True, append_images=[p2])
        with self.assertRaisesRegex(InputError, "1 to 2"):
            prepare_image_view(tiff_buf.getvalue())
        tm2, _ = prepare_image_view(tiff_buf.getvalue(), page=2)
        self.assertEqual((tm2["page"], tm2["page_count"], tm2["source_size_px"]), (2, 2, [160, 90]))

        # 7) DXF Greek/fraction rendering, image diffing, DXF multi-chunk MTEXT & DOCX/XLSX embedded image inventory
        safe = _pdf_safe_text('Φ12 α=30° ⅜" ≈ 10 ≠ 0')
        self.assertNotIn(b"?", safe)
        self.assertIn(b"PHI12", safe)
        self.assertIn(b"3/8", safe)

        im_a = Image.new("RGB", (200, 150), "white")
        ImageDraw.Draw(im_a).rectangle([20, 20, 80, 80], outline="black", width=3)
        im_b = im_a.copy()
        ImageDraw.Draw(im_b).rectangle([110, 40, 170, 110], outline="black", width=3)
        ba, bb = io.BytesIO(), io.BytesIO()
        im_a.save(ba, format="PNG")
        im_b.save(bb, format="PNG")
        idiff = diff_engineering_files("rev1.png", ba.getvalue(), "rev2.png", bb.getvalue())
        self.assertEqual(idiff.report["kind"], "image")
        self.assertGreater(idiff.report["added_pixel_count"], 100)
        self.assertIsNotNone(idiff.visual_png)

        dxf_doc = ezdxf.new("R2010", setup=True)
        long_note = "HEADER_PREFIX " + ("X" * 280) + " TAIL_%%c250MM"
        dxf_doc.modelspace().add_mtext(long_note, dxfattribs={"insert": (0, 0), "char_height": 1.0})
        dxf_s = io.StringIO()
        dxf_doc.write(dxf_s)
        docx_buf = io.BytesIO()
        with zipfile.ZipFile(docx_buf, "w") as z:
            z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>See Fig 1</w:t></w:r></w:p></w:body></w:document>')
            z.writestr("word/media/image1.png", ba.getvalue())
        xlsx_buf = io.BytesIO()
        wb_e = Workbook()
        wb_e.active["A1"] = "Chart"
        wb_e.save(xlsx_buf)
        xlsx_with_img = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(xlsx_buf.getvalue()), "r") as zin, zipfile.ZipFile(xlsx_with_img, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("xl/media/chart1.png", ba.getvalue())

        inv = search_project_documents({
            "plan.dxf": dxf_s.getvalue().encode("utf-8"),
            "basis.docx": docx_buf.getvalue(),
            "calc.xlsx": xlsx_with_img.getvalue(),
        }, mode="inventory")
        self.assertEqual({d["path"] for d in inv["documents_with_embedded_images"]}, {"basis.docx", "calc.xlsx"})
        q_dxf = search_project_documents({"plan.dxf": dxf_s.getvalue().encode("utf-8")}, mode="query", query="HEADER_PREFIX")
        self.assertEqual(q_dxf["total_matches"], 1)
        q_dia = search_project_documents({"plan.dxf": dxf_s.getvalue().encode("utf-8")}, mode="query", query="\u00d8250MM")
        self.assertEqual(q_dia["total_matches"], 1)

    def test_common_tools_final_audit_all_7_fixes(self):
        import io
        import json
        import zipfile

        import ezdxf
        import ifcopenshell
        from openpyxl import Workbook
        from pypdf import PdfWriter
        from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject

        from engineering.common.cost_buildup import calculate_cost_buildup
        from engineering.common.numeric_record_review import review_numeric_records
        from engineering.common.optimization_solver import solve_engineering_optimization
        from engineering.common.package_review import review_file_readability, review_package
        from engineering.common.register_review import review_register
        from engineering.common.source_claims import review_source_claims
        from engineering.common.template_document import fill_review_template
        from engineering.common.visual_geometry.drawing_review import extract_review_markups
        from engineering.common.visual_geometry.dxf_builder import build_dxf_drawing
        from engineering.common.visual_geometry.ifc_builder import build_ifc_model
        from engineering.common.visual_geometry.ifc_connectivity import check_ifc_connectivity
        from engineering.common.visual_geometry.ifc_geometry import review_ifc_schema
        from engineering.common.word_document import create_word_package

        # 1) Optimization solver: pure-integer Top-K, collinear corridor snap, and CLEAR_* audit reporting
        milp_res = solve_engineering_optimization({
            "mode": "milp", "sense": "minimize", "num_solutions": 3,
            "variables": [
                {"name": "n_a", "type": "integer", "lb": 0, "ub": 5, "cost": 10},
                {"name": "n_b", "type": "integer", "lb": 0, "ub": 5, "cost": 12},
            ],
            "constraints": [{"id": "CAP", "terms": {"n_a": 2, "n_b": 3}, "op": ">=", "rhs": 6}],
        })
        self.assertEqual(milp_res["status"], "optimal")
        self.assertEqual(milp_res["solution_count"], 3)
        sol_tuples = [(s["values"]["n_a"], s["values"]["n_b"]) for s in milp_res["solutions"]]
        self.assertEqual(len(set(sol_tuples)), 3)

        site_res = solve_engineering_optimization({
            "mode": "site_layout_2d",
            "site_bounds_xy": [[0, 0], [40, 20]],
            "default_pad_clearance": 1.0,
            "pads": [
                {"id": "P1", "size_xy": [10, 4], "fixed_xy": [10, 10]},
                {"id": "P2", "size_xy": [10, 4], "fixed_xy": [20.4, 10]},  # 0.4m gap (< 1.0m), zero overlap
            ],
            "corridors": [{"id": "C1", "from_pad": "P1", "to_pad": "P2", "from_xy": [5, 12], "to_xy": [25.4, 12]}],
        })
        self.assertFalse(site_res["all_constraints_satisfied"])
        self.assertGreater(site_res["failed_constraint_count"], 0)
        self.assertTrue(any(f["kind"] == "pad_clearance" for f in site_res["failed_constraints"]))

        # 2) IFC builder: 0mm touching validation + safe standalone script quoting with """ and \
        ifc_built = build_ifc_model(
            {
                "elements": [
                    {"ifc_class": "IfcWall", "name": "WallA", "min_xyz": [0, 0, 0], "max_xyz": [2, 0.2, 3],
                     "psets": {"Pset_Custom": {"Note": 'Contains """triple""" and \\backslash\\'}}},
                    {"ifc_class": "IfcPipeSegment", "name": "FlushPipe", "min_xyz": [2, 0, 1], "max_xyz": [4, 0.2, 1.2]},
                ],
            },
            emit_script=True,
            validate=True,
        )
        self.assertGreaterEqual(ifc_built["report"]["validation"]["touching_contact_count"], 1)
        compile(ifc_built["script_text"], "<generated_ifc_script>", "exec")

        # 3) DXF builder: formatted MTEXT replace, case-insensitive block ATTRIB dedup, missing linetype warning
        tpl = ezdxf.new("R2010", setup=True)
        tpl.modelspace().add_mtext(r"{\fArial;REV A\PDRAFT}", dxfattribs={"insert": (0, 0), "char_height": 2.0})
        blk = tpl.blocks.new("TB")
        blk.add_attdef("REV", insert=(0, 0), text="0", dxfattribs={"height": 2.0})
        tpl_s = io.StringIO()
        tpl.write(tpl_s)
        dxf_res = build_dxf_drawing(
            {
                "layers": [{"name": "PIPE", "linetype": "NONEXISTENT_LT"}],
                "replace_texts": [{"find": "REV A", "replace": "REV B"}],
                "block_inserts": [{"name": "TB", "xy": [10, 10], "attribs": {"rev": "2"}}],
            },
            template_dxf_bytes=tpl_s.getvalue().encode("utf-8"),
        )
        self.assertEqual(dxf_res["report"]["replaced_text_count"], 1)
        self.assertIn("NONEXISTENT_LT", dxf_res["report"].get("missing_linetypes", []))
        reloaded = ezdxf.read(io.StringIO(dxf_res["dxf_bytes"].decode("utf-8")))
        tb_ins = reloaded.modelspace().query("INSERT")[0]
        self.assertEqual(len(list(tb_ins.attribs)), 1)
        self.assertEqual(list(tb_ins.attribs)[0].dxf.text, "2")

        # 4) Cached formula support in review_source_claims & review_package + CSV/IFC2x3 readability
        wb = Workbook()
        ws = wb.active
        ws.title = "S"
        ws.append(["zone", "demand", "capacity"])
        ws.append(["Z1", "=5+6", 12])
        wb_raw = io.BytesIO()
        wb.save(wb_raw)
        # Inject cached numeric result <v>11</v> inside sheet1.xml just like LibreOffice recalculation
        wb_cached = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(wb_raw.getvalue()), "r") as zin, zipfile.ZipFile(wb_cached, "w") as zout:
            for item in zin.infolist():
                raw_xml = zin.read(item.filename)
                if item.filename == "xl/worksheets/sheet1.xml":
                    raw_xml = raw_xml.replace(b"<f>5+6</f>", b"<f>5+6</f><v>11</v>")
                zout.writestr(item, raw_xml)
        cached_xlsx = wb_cached.getvalue()

        sc_rep = review_source_claims(
            {
                "project_id": "P", "required_parameters": ["d"], "claims": [],
                "workbook_claims": [{
                    "parameter": "d", "path": "s.xlsx", "sheet": "S",
                    "label_cell": "A2", "expected_label": "Z1", "cell": "B2", "unit": "kW", "revision": "1",
                }],
            },
            {"s.xlsx": cached_xlsx},
        )
        self.assertEqual(sc_rep["workbook_claims"][0]["status"], "read_unverified")
        self.assertEqual(sc_rep["workbook_claims"][0]["value"], 11)
        self.assertTrue(sc_rep["workbook_claims"][0]["from_formula_cache"])

        pkg_buf = io.BytesIO()
        with zipfile.ZipFile(pkg_buf, "w") as z:
            z.writestr("s.xlsx", cached_xlsx)
        pkg_rep = review_package(
            {
                "archive_path": "p.zip", "evidence": "test",
                "files": [{
                    "name": "s.xlsx", "format": "xlsx",
                    "sheets": {"S": ["zone", "demand", "capacity"]},
                    "row_coverage": [{
                        "sheet": "S", "key_columns": ["zone"], "numeric_columns": ["demand", "capacity"],
                        "required_rows": [["Z1"]], "evidence": "test",
                        "comparisons": [{"demand_column": "demand", "capacity_column": "capacity", "evidence": "test"}],
                    }],
                }],
            },
            pkg_buf.getvalue(),
        )
        self.assertEqual(pkg_rep["comparison"], "structure_matches")
        self.assertTrue(review_file_readability("bad.csv", b"\xff\xfe\x00")["issues"])

        # 5) IFC connectivity: vertical riser excluded from horizontal slope outliers + 2D riser reach + IFC2x3 schema audit
        riser_ifc = build_ifc_model(
            {
                "routes": [{
                    "name": "R1", "ifc_class": "IfcPipeSegment",
                    "profile": {"shape": "circle", "diameter": 0.1},
                    "waypoints_xyz": [[0, 0, 1.0], [4, 0, 1.08], [4, 0, 4.08]],
                }],
            },
            validate=False,
        )["ifc_bytes"]
        conn_rep = check_ifc_connectivity(
            "riser.ifc", riser_ifc, ifc_classes=["IfcPipeSegment"],
            min_slope_pct=1.0, max_slope_pct=5.0,
            target_points_m=[{"name": "RiserXY", "xyz_m": [4.0, 0.0]}],
            max_reach_mm=200.0,
        )
        self.assertEqual(conn_rep["vertical_riser_count"], 1)
        self.assertEqual(conn_rep["slope_outlier_count"], 0)
        self.assertEqual(conn_rep["reach_audit"]["unreached_count"], 0)

        m23 = ifcopenshell.file(schema="IFC2X3")
        m23.create_entity("IfcProject", GlobalId=ifcopenshell.guid.new(), Name="{unfilled_name}")
        m23_bytes = m23.to_string().encode("utf-8")
        sch23 = review_ifc_schema({"ifc_path": "old.ifc", "evidence": "test", "allow_ifc2x3": True}, m23_bytes)
        self.assertTrue(sch23["schema_validation_skipped"])
        self.assertEqual(sch23["placeholder_name_count"], 1)
        self.assertTrue(review_file_readability("old.ifc", m23_bytes)["issues"])

        # 6) Register review: banner row 1 + DXF multi-chunk MTEXT
        dxf_reg = ezdxf.new("R2010", setup=True)
        dxf_reg.modelspace().add_mtext(
            "SECTION 4.2 " + ("NOTE " * 60) + " MAX PRESSURE 150 PSI",
            dxfattribs={"insert": (0, 0), "char_height": 1.0},
        )
        dxf_reg_s = io.StringIO()
        dxf_reg.write(dxf_reg_s)
        reg_csv = "PROJECT REQUIREMENTS REGISTER\nDocument,Clause,Value\nPlan Drawing,Section 4.2,150 psi\n".encode("utf-8")
        rr = review_register(
            {
                "register": {"path": "reg.csv", "document_column": "Document", "clause_column": "Clause", "value_column": "Value"},
                "documents": [{"path": "plan.dxf", "names": ["Plan Drawing"]}],
            },
            {"reg.csv": reg_csv, "plan.dxf": dxf_reg_s.getvalue().encode("utf-8")},
        )
        self.assertEqual(rr["rows"][0]["status"], "clause_found_unverified")

        # 7) JSON arrays, multi-run Word template, indirect PDF /Annots + /RC, fractional cost tolerance
        nr = review_numeric_records(
            {
                "source_path": "s.json", "collection_path": ["items", "*"], "evidence": "test",
                "comparisons": [{"name": "c", "value_field": "d", "maximum_field": "cap", "unit": "kW", "evidence": "test"}],
            },
            json.dumps({"items": [{"d": 8, "cap": 5}, {"d": 4, "cap": 5}]}).encode("utf-8"),
        )
        self.assertEqual(nr["record_count"], 2)
        self.assertEqual(nr["summary"]["exceeds_maximum"], 1)

        split_docx = create_word_package(
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            b'<w:p><w:r><w:t>1. PURPOSE</w:t></w:r></w:p>'
            b'<w:p><w:r><w:t>Place</w:t></w:r><w:proofErr w:type="spellStart"/><w:r><w:t>holder</w:t></w:r></w:p>'
            b'</w:body></w:document>'
        )
        filled = fill_review_template(
            {
                "template_path": "t.docx", "preserve_paragraphs": ["1. PURPOSE"],
                "replacements": [{"paragraph": "Placeholder", "text": "Filled cleanly."}],
                "allow_multi_run": True,
            },
            split_docx,
        )
        with zipfile.ZipFile(io.BytesIO(filled)) as zf:
            self.assertIn(b"Filled cleanly.", zf.read("word/document.xml"))

        pw = PdfWriter()
        pg = pw.add_blank_page(width=400, height=300)
        annot_ref = pw._add_object(DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/FreeText"),
            NameObject("/NM"): TextStringObject("M-1"),
            NameObject("/Rect"): ArrayObject([NumberObject(10), NumberObject(10), NumberObject(120), NumberObject(50)]),
            NameObject("/T"): TextStringObject("Reviewer"),
            NameObject("/RC"): TextStringObject("<p>Update valve size</p>"),
        }))
        pg[NameObject("/Annots")] = pw._add_object(ArrayObject([annot_ref]))
        pdf_m = io.BytesIO()
        pw.write(pdf_m)
        log_xml = b'<markup_log package="P"><comment id="C1" markup_ref="M-1"><author>Reviewer</author></comment></markup_log>'
        mr = extract_review_markups(
            {"review_log_path": "log.xml", "drawings": [{"sheet": "M-101", "pdf_path": "m101.pdf"}]},
            log_xml,
            {"m101.pdf": pdf_m.getvalue()},
        )
        self.assertEqual(mr["comments"][0]["match_status"], "unique")
        self.assertIn("Update valve size", mr["comments"][0]["annotations"][0]["contents"])

        cb = calculate_cost_buildup({
            "items": [{"id": "U1", "amounts": {"mat": 0.30}}],
            "steps": [],
            "stated_totals": {"project": 0.75},
        })
        self.assertFalse(cb["stated_total_checks"][0]["agrees"])

    def test_image_delivery_audit_all_7_fixes(self):
        import base64
        import random
        import numpy as np
        from PIL import Image, ImageDraw
        from engineering.common.file_diff import diff_engineering_files
        from engineering.common.visual_geometry.drawing_images import prepare_image_view
        from engineering.common.visual_geometry.drawing_view import drawing_view
        import harness
        from harness import Agent, MCPServer, Reply, marked
        from tests.test_completion_checks import LocalSession

        # 1) 16-bit grayscale PNG preserves gradient (not 99.6% clipped white), white-on-transparent stays visible
        ramp16 = np.linspace(0, 65535, 100 * 100, dtype=np.uint16).reshape(100, 100)
        buf16 = io.BytesIO()
        Image.fromarray(ramp16).save(buf16, "PNG")
        _, out16 = prepare_image_view(buf16.getvalue())
        arr16 = np.asarray(Image.open(io.BytesIO(out16)).convert("L"))
        self.assertLess(float(np.median(arr16)), 150.0)
        self.assertGreater(float(np.median(arr16)), 100.0)

        img_wt = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
        ImageDraw.Draw(img_wt).line([(10, 50), (190, 50)], fill=(255, 255, 255, 255), width=4)
        buf_wt = io.BytesIO()
        img_wt.save(buf_wt, "PNG")
        _, out_wt = prepare_image_view(buf_wt.getvalue())
        arr_wt = np.asarray(Image.open(io.BytesIO(out_wt)).convert("L"))
        self.assertLess(int(arr_wt.min()), 50)
        self.assertEqual(int(arr_wt.max()), 255)

        img_bt = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
        ImageDraw.Draw(img_bt).line([(10, 50), (190, 50)], fill=(0, 0, 0, 255), width=4)
        buf_bt = io.BytesIO()
        img_bt.save(buf_bt, "PNG")
        _, out_bt = prepare_image_view(buf_bt.getvalue())
        arr_bt = np.asarray(Image.open(io.BytesIO(out_bt)).convert("L"))
        self.assertEqual(int(arr_bt.min()), 0)
        self.assertEqual(int(arr_bt.max()), 255)

        # 2) _append_user_text merges into trailing multimodal user message & keeps Claude cache mark before image
        with tempfile.TemporaryDirectory() as root:
            ag = Agent(LocalSession(root, "test"))
            ag.messages = [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "task"},
                {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "view_image", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c1", "content": "ok"},
                {"role": "user", "content": [
                    {"type": "text", "text": "Source image"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA", "detail": "high"}},
                ]},
            ]
            ag._append_user_text("Progress check reminder")
            self.assertEqual(len(ag.messages), 5)
            self.assertEqual(ag.messages[-1]["content"][-1], {"type": "text", "text": "Progress check reminder"})
            with patch.object(harness, "CACHE_MARK", True):
                m_out = marked(ag.messages)
            # Breakpoint must stay on message index 3 (tool result), NOT index 4 (ephemeral image message)
            self.assertIn("cache_control", m_out[3]["content"][0])
            self.assertNotIn("cache_control", json.dumps(m_out[4]))

        # 3) MCPServer.call forwards MCP type="image" and image resource blobs into pending_images & strips base64 spam
        with tempfile.TemporaryDirectory() as root:
            ag = Agent(LocalSession(root, "test"))
            srv = MCPServer(LocalSession(root, "test"), {"name": "viewer", "url": "http://mcp.local/rpc"})
            small_png = io.BytesIO()
            Image.new("RGB", (64, 48), (40, 120, 200)).save(small_png, "PNG")
            png_b64 = base64.b64encode(small_png.getvalue()).decode("ascii")
            big_blob_b64 = base64.b64encode(small_png.getvalue() + b"\x00" * 1000).decode("ascii")

            async def fake_call_tool(tool_name, arguments):
                return {
                    "content": [
                        {"type": "text", "text": "Captured view"},
                        {"type": "image", "data": png_b64, "mimeType": "image/png"},
                        {"type": "resource", "resource": {"uri": "mem://snap.png", "mimeType": "image/png", "blob": big_blob_b64}},
                    ],
                }

            srv.call_tool = fake_call_tool
            ag.mcp = {"viewer__snap": (srv, {"name": "snap"})}
            mcp_out = asyncio.run(ag.run_tool("viewer__snap", {}))
            self.assertIn("supplied in the following user message", mcp_out)
            self.assertIn("<binary blob:", mcp_out)
            self.assertNotIn(big_blob_b64[:80], mcp_out)
            self.assertEqual(len(ag.pending_images), 2)

        # 4) HTTP 413 / payload-size-exceeded triggers shrink_pending_images before CONTEXT_FULL compaction
        with tempfile.TemporaryDirectory() as root:
            ag = Agent(LocalSession(root, "test"))
            noisy = Image.frombytes("RGB", (900, 700), random.Random(9).randbytes(900 * 700 * 3))
            noisy_buf = io.BytesIO()
            noisy.save(noisy_buf, "PNG")
            noisy_uri = "data:image/png;base64," + base64.b64encode(noisy_buf.getvalue()).decode("ascii")
            ag.messages = [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": [
                    {"type": "text", "text": "Big image"},
                    {"type": "image_url", "image_url": {"url": noisy_uri, "detail": "high"}},
                ]},
            ]
            before_len = len(noisy_uri)
            self.assertTrue(asyncio.run(ag.remedy("Request payload size exceeds the limit", status_code=400)))
            after_uri = ag.messages[1]["content"][1]["image_url"]["url"]
            self.assertTrue(after_uri.startswith("data:image/jpeg;base64,"))
            self.assertLess(len(after_uri), before_len // 2)

        # 5) drop_image_detail handles non-UNSUPPORTED wording & propagates back from read_again()
        with tempfile.TemporaryDirectory() as root:
            ag = Agent(LocalSession(root, "test"))
            ag.messages = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA", "detail": "high"}}]}]
            self.assertTrue(ag.drop_image_detail("Invalid value for image_url.detail"))
            self.assertIsNone(ag.image_detail)
            self.assertNotIn("detail", ag.messages[0]["content"][0]["image_url"])

            ag2 = Agent(LocalSession(root, "test"))
            self.assertEqual(ag2.image_detail, "high")

            async def drop_on_helper(helper, tool_choice="auto", **_kwargs):
                helper.image_detail = None
                r = Reply()
                r.text, r.finish = "42 mm", "stop"
                return r

            with patch.object(Agent, "complete", drop_on_helper):
                reading = asyncio.run(ag2.read_again("Read size", "data:image/png;base64,AA"))
            self.assertIn("42 mm", reading)
            self.assertIsNone(ag2.image_detail)

        # 6) Large standalone PNG tiling guidance, read_file redirect, and _unread_source_issues tracking
        big_png = io.BytesIO()
        Image.new("RGB", (3600, 2400), "white").save(big_png, "PNG")
        big_view = drawing_view("site_plan.png", big_png.getvalue())
        self.assertIn("reduced 2.0 times", big_view.notes)
        self.assertIn("3 x 2 crops at 1700 px steps", big_view.notes)

        with tempfile.TemporaryDirectory() as root:
            Path(root, "sketch.png").write_bytes(buf_bt.getvalue())
            Path(root, "spec.txt").write_text("ok")
            Path(root, "plan.dxf").write_text("0\nSECTION\n")
            ag = Agent(LocalSession(root, "test"))
            ag.project_files = ["sketch.png", "spec.txt", "plan.dxf", "rfi_drawing.png"]
            rf_msg = asyncio.run(ag.read_file("sketch.png"))
            self.assertIn("view_image", rf_msg)
            unread = ag._unread_source_issues([], turns=2)
            self.assertTrue(any("rfi_drawing.png" in u for u in unread))

        # 7) Edge-tile zoom preservation after crop clamp, multi-page TIFF description & page-1 diff
        with tempfile.TemporaryDirectory() as root:
            edge_png = io.BytesIO()
            Image.new("RGB", (1200, 800), "white").save(edge_png, "PNG")
            Path(root, "edge.png").write_bytes(edge_png.getvalue())
            ag = Agent(LocalSession(root, "test"))
            with patch("harness.MAX_AUTOMATIC_READINGS", 0):
                out_edge = asyncio.run(ag.view_image("edge.png", crop_px=[600, 0, 1800, 800], zoom=2))
            self.assertIn("crop [600, 0, 1200, 800]", out_edge)
            self.assertIn("view size [1200, 1600]", out_edge)
            self.assertIn("zoom 2", out_edge)
            self.assertNotIn("was clamped to zoom", out_edge)

            # Multi-page TIFF description + diff_engineering_files default page_a=1
            t1_a, t2_a = Image.new("RGB", (120, 80), "white"), Image.new("RGB", (120, 80), "white")
            ImageDraw.Draw(t1_a).rectangle([10, 10, 40, 40], fill="black")
            t1_b, t2_b = Image.new("RGB", (120, 80), "white"), Image.new("RGB", (120, 80), "white")
            ImageDraw.Draw(t1_b).rectangle([50, 10, 80, 40], fill="black")
            tb_a, tb_b = io.BytesIO(), io.BytesIO()
            t1_a.save(tb_a, format="TIFF", save_all=True, append_images=[t2_a])
            t1_b.save(tb_b, format="TIFF", save_all=True, append_images=[t2_b])
            Path(root, "multi.tif").write_bytes(tb_a.getvalue())
            with patch("harness.MAX_AUTOMATIC_READINGS", 0):
                out_tif = asyncio.run(ag.view_image("multi.tif", page=1))
            self.assertIn("Enlargement does not restore missing detail.", out_tif)
            self.assertNotIn("The page is redrawn at this zoom.", out_tif)
            tdiff = diff_engineering_files("a.tif", tb_a.getvalue(), "b.tif", tb_b.getvalue())
            self.assertEqual(tdiff.report["kind"], "image")
            self.assertGreater(tdiff.report["changed_pixel_count"], 0)

    def test_common_tools_second_audit_all_7_fixes(self):
        from io import StringIO
        import ezdxf
        import ifcopenshell
        import ifcopenshell.geom
        import numpy as np
        from openpyxl import Workbook
        from pypdf import PdfWriter
        from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject
        from engineering.common.document_search import search_project_documents
        from engineering.common.optimization_solver import solve_engineering_optimization
        from engineering.common.package_review import review_package
        from engineering.common.self_check.documents import hidden_trap_summary, read_document
        from engineering.common.source_claims import review_source_claims
        from engineering.common.visual_geometry.dxf_inspect import inspect_dxf_geometry
        from engineering.common.visual_geometry.ifc_builder import build_ifc_model
        from engineering.common.visual_geometry.ifc_connectivity import check_ifc_connectivity
        from engineering.common.visual_geometry.pdf_tables import extract_pdf_tables
        from engineering.common.word_document import create_word_package
        from harness import Agent
        import taskbridge
        from tests.test_drawing_images import pdf_bytes

        # 1) Agent.read_bytes workdir fallback when session rejects bare relative path
        class _StrictWorkdirSession:
            workdir = "/workspace/proj"
            instruction = "test"
            mcp_servers = []
            limits = {}

            def time_left(self):
                return 600.0

            async def log(self, _m):
                pass

            async def read_file(self, path):
                if path == "/workspace/proj/sub/in.txt":
                    return b"hello-workdir"
                raise taskbridge.TaskError(f"{path}: No such file or directory")

        ag_rel = Agent(_StrictWorkdirSession())
        self.assertEqual(asyncio.run(ag_rel.read_bytes("sub/in.txt")), b"hello-workdir")

        # 2) build_ifc_model: non-square duct vertical branch trim (no 400mm gap) & off-origin IfcBuilding child placement
        ifc_res = build_ifc_model({
            "project_name": "P",
            "elements": [
                {"ifc_class": "IfcDiscreteAccessory", "name": "PadItem", "shape": "box", "size_xyz": [1.0, 1.0, 1.0], "center_xyz": [10.0, 15.0, 0.5]},
                {"ifc_class": "IfcBuilding", "name": "HallA", "shape": "box", "size_xyz": [20.0, 12.0, 6.0], "center_xyz": [85.0, 70.0, 3.0]},
            ],
            "routes": [
                {
                    "name": "SupplyDuct",
                    "ifc_class": "IfcDuctSegment",
                    "profile": {"shape": "rectangle", "width": 1.2, "height": 0.4},
                    "joint_gap_mm": 1.0,
                    "waypoints_xyz": [[0.0, 0.0, 3.0], [10.0, 0.0, 3.0]],
                    "branches": [{"waypoints_xyz": [[5.0, 0.0, 3.0], [5.0, 0.0, 1.5]]}],
                },
            ],
        }, emit_script=True, validate=True)
        self.assertEqual(ifc_res["report"]["validation"]["schema_issue_count"], 0)
        self.assertEqual(ifc_res["report"]["validation"]["solid_intersection_count"], 0)
        conn = check_ifc_connectivity("m.ifc", ifc_res["ifc_bytes"], ifc_classes=["IfcDuctSegment"], gap_tolerance_mm=10.0)
        self.assertEqual(conn["component_count"], 1)

        parsed_m = ifcopenshell.file.from_string(ifc_res["ifc_bytes"].decode("utf-8"))
        bldg_ent = parsed_m.by_type("IfcBuilding")[0]
        storey_ent = parsed_m.by_type("IfcBuildingStorey")[0]
        self.assertEqual(storey_ent.ObjectPlacement.PlacementRelTo, bldg_ent.ObjectPlacement)
        geom_s = ifcopenshell.geom.settings()
        geom_s.set(geom_s.USE_WORLD_COORDS, True)
        pad_ent = [e for e in parsed_m.by_type("IfcDiscreteAccessory") if e.Name == "PadItem"][0]
        self.assertEqual(pad_ent.ObjectPlacement.PlacementRelTo, storey_ent.ObjectPlacement)
        pad_shape = ifcopenshell.geom.create_shape(geom_s, pad_ent)
        pad_verts = np.asarray(pad_shape.geometry.verts, dtype=float).reshape(-1, 3)
        pad_center = 0.5 * (pad_verts.min(axis=0) + pad_verts.max(axis=0))
        np.testing.assert_allclose(pad_center, [10.0, 15.0, 0.5], atol=1e-3)

        # 3) solve_engineering_optimization (site_layout_2d): descending 3D LOS ray blocked by far face of wide barrier
        los_rep = solve_engineering_optimization({
            "mode": "site_layout_2d",
            "site_bounds_xy": [[-10, -20], [110, 20]],
            "pads": [
                {"id": "GEN", "size_xy": [4, 4], "height_z": 4.0, "fixed_xy": [0, 0]},
                # Spans x in [10, 40]: centroid x=25 has z_los=3.375 > 3.2, but exit x=40 has z_los=3.0 <= 3.2!
                {"id": "BARRIER", "size_xy": [30, 8], "height_z": 3.2, "fixed_xy": [25, 0]},
            ],
            "los_screening": [
                {"id": "LOS_NOISE", "source_pad": "GEN", "source_z": 4.0, "receiver_xy": [100, 0], "receiver_z": 1.5, "barrier_pads": ["BARRIER"]},
            ],
        })
        self.assertTrue(los_rep["all_constraints_satisfied"], los_rep["failed_constraints"])

        # 4) review_source_claims: operator='at_least', multiline/padded workbook label, subfolder .xlsm archive_member
        wb_sc = Workbook()
        ws_sc = wb_sc.active
        ws_sc.title = "Summary"
        ws_sc["A2"] = "Min Safety\nFactor "
        ws_sc["B2"] = 1.65
        wb_sc_b = io.BytesIO()
        wb_sc.save(wb_sc_b)
        z_sc = io.BytesIO()
        with zipfile.ZipFile(z_sc, "w") as zf:
            zf.writestr("calcs/check.xlsm", wb_sc_b.getvalue())
        sc_rep = review_source_claims({
            "project_id": "P",
            "required_parameters": ["fs"],
            "claims": [],
            "workbook_claims": [{
                "parameter": "fs", "path": "pkg.zip", "archive_member": "calcs/check.xlsm",
                "sheet": "Summary", "label_cell": "A2", "expected_label": "Min Safety Factor",
                "cell": "B2", "unit": "ratio", "revision": "0",
            }],
            "requirements": [{
                "parameter": "fs", "value": 1.50, "operator": "at_least", "unit": "ratio",
                "source_file": "spec", "locator": "4.1", "revision": "0",
            }],
        }, {"pkg.zip": z_sc.getvalue()})
        self.assertEqual(sc_rep["parameters"][0]["requirement_check"]["status"], "matches_unverified")

        # 5) review_submission_package: subfolder .docx/.ifc/.txt + title-banner XLSX with row_coverage
        wb_ban = Workbook()
        ws_ban = wb_ban.active
        ws_ban.title = "Schedule"
        ws_ban.append(["PROJECT CABLE SCHEDULE - REV 2"])
        ws_ban.append(["cable_id", "ampacity"])
        ws_ban.append(["C-01", 125.0])
        wb_ban_b = io.BytesIO()
        wb_ban.save(wb_ban_b)
        valid_docx = create_word_package(
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            b'<w:p><w:r><w:t>Report</w:t></w:r></w:p></w:body></w:document>'
        )
        z_pkg = io.BytesIO()
        with zipfile.ZipFile(z_pkg, "w") as zf:
            zf.writestr("tables/sched.xlsx", wb_ban_b.getvalue())
            zf.writestr("docs/basis.docx", valid_docx)
            zf.writestr("bim/hall.ifc", ifc_res["ifc_bytes"])
            zf.writestr("notes/readme.txt", b"ok\n")
        pkg_rep = review_package({
            "archive_path": "out.zip",
            "evidence": "test",
            "files": [
                {
                    "name": "tables/sched.xlsx",
                    "format": "xlsx",
                    "sheets": {"Schedule": ["cable_id", "ampacity"]},
                    "row_coverage": [{
                        "sheet": "Schedule",
                        "key_columns": ["cable_id"],
                        "numeric_columns": ["ampacity"],
                        "required_rows": [["C-01"]],
                        "evidence": "test",
                    }],
                },
                {"name": "docs/basis.docx", "format": "docx"},
                {"name": "bim/hall.ifc", "format": "ifc"},
                {"name": "notes/readme.txt", "format": "txt"},
            ],
        }, z_pkg.getvalue())
        self.assertEqual(pkg_rep["comparison"], "structure_matches", pkg_rep["issues"])

        # 6) inspect_dxf_geometry: nested INSERT block count/ATTRIBs + %%c/%%d/%%p decoding
        doc_dxf = ezdxf.new("R2010", setup=True)
        leaf_blk = doc_dxf.blocks.new("PUMP_SYM")
        leaf_blk.add_circle((0, 0), 0.5)
        leaf_blk.add_attdef("SPEC", (0, 0), text="")
        skid_blk = doc_dxf.blocks.new("PUMP_SKID")
        ins_nested = skid_blk.add_blockref("PUMP_SYM", (2.0, 1.0))
        ins_nested.add_auto_attribs({"SPEC": "%%C150 %%P2%%D"})
        msp = doc_dxf.modelspace()
        msp.add_blockref("PUMP_SKID", (10.0, 20.0))
        msp.add_text("HEADER %%C250", dxfattribs={"insert": (0, 0)})
        s_dxf = StringIO()
        doc_dxf.write(s_dxf)
        dxf_rep = inspect_dxf_geometry("p.dxf", s_dxf.getvalue().encode("utf-8"), explode_blocks=True)
        self.assertEqual(dxf_rep["block_counts"]["PUMP_SKID"], 1)
        self.assertEqual(dxf_rep["block_counts"]["PUMP_SYM"], 1)
        dxf_texts = {t["text"] for t in dxf_rep["texts"]}
        self.assertIn("HEADER \u00d8250", dxf_texts)
        self.assertIn("\u00d8150 \u00b12\u00b0", dxf_texts)

        # 7) PDF /RC annotation in document_search & self_check/documents + overhanging crop_px in extract_pdf_tables
        pw2 = PdfWriter()
        pg2 = pw2.add_blank_page(width=400, height=300)
        rc_ref = pw2._add_object(DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/FreeText"),
            NameObject("/Rect"): ArrayObject([NumberObject(10), NumberObject(10), NumberObject(100), NumberObject(40)]),
            NameObject("/RC"): TextStringObject("<body>HOLD FOR EOR SIGN-OFF</body>"),
        }))
        pg2[NameObject("/Annots")] = pw2._add_object(ArrayObject([rc_ref]))
        pdf_rc = io.BytesIO()
        pw2.write(pdf_rc)
        rc_bytes = pdf_rc.getvalue()
        ds_rep = search_project_documents({"rfi.pdf": rc_bytes}, mode="query", query="EOR SIGN-OFF")
        self.assertEqual(ds_rep["total_matches"], 1)
        self.assertIn("1 PDF markup annotation", hidden_trap_summary("rfi.pdf", rc_bytes))
        self.assertIn("HOLD FOR EOR SIGN-OFF", read_document("rfi.pdf", rc_bytes).text)

        pt_rep = extract_pdf_tables("p.pdf", pdf_bytes(), crop_px=[0, 0, 2000, 1200])
        self.assertEqual(pt_rep["crop_clamped_from"], [0, 0, 2000, 1200])

    def test_final_self_check_micro_fixes(self):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment
        from engineering.common.self_check.registers import register_issues
        from engineering.common.self_check.workbooks import workbook_issues
        from harness import Agent
        from tests.test_completion_checks import LocalSession

        # 1) read_documents accepts 10-25 MB files via read_bytes (no 9 MB hard skip)
        with tempfile.TemporaryDirectory() as root:
            big_txt = Path(root, "spec_12mb.txt")
            big_txt.write_bytes(b"Section 4.2 Max Pressure 345 kPa\n" + b"a" * 10_500_000)
            ag = Agent(LocalSession(root, "test"))
            docs = asyncio.run(ag.read_documents({str(big_txt): big_txt.stat().st_size}, 30.0, keep_bytes=False))
            self.assertEqual(len(docs), 1)
            self.assertIsNotNone(docs[0][2])

        # 2) workbook_issues checks populated cells even when blank styled cells push max_row * max_col > 200k
        wb = Workbook()
        ws = wb.active
        ws.title = "Calc"
        ws["A1"] = "Item"
        ws["B1"] = "Load"
        ws["A2"] = "Pump"
        ws["B2"] = "=10+5"
        # Style a far-down blank cell so sheet.max_row * sheet.max_column = 50000 * 10 = 500000 > MAX_CELLS (200000)
        ws.cell(50_000, 10).alignment = Alignment(horizontal="center")
        wb_b = io.BytesIO()
        wb.save(wb_b)
        w_issues = workbook_issues("calc.xlsx", wb_b.getvalue())
        self.assertTrue(any("no saved result" in msg for msg in w_issues), w_issues)

        # 3) archive_documents skips non-readable binary size from SCAN_BYTES & banner-row empty register is flagged
        z_buf = io.BytesIO()
        with zipfile.ZipFile(z_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            # 160 MB compressible binary (.bin) followed by a readable .csv
            zf.writestr("huge_raster.bin", b"\x00" * 160_000_000)
            zf.writestr("schedule.csv", "id,value\nP1,42\n")
        arch_docs = Agent.archive_documents(z_buf.getvalue())
        self.assertEqual([d[0] for d in arch_docs], ["schedule.csv"])

        wb_reg = Workbook()
        ws_reg = wb_reg.active
        ws_reg.title = "Requirements_Register"
        ws_reg.append(["PROJECT REQUIREMENTS REGISTER"])
        ws_reg.append(["Req ID", "Source Document", "Clause", "Limit"])
        wb_reg_b = io.BytesIO()
        wb_reg.save(wb_reg_b)
        r_issues = register_issues([], [], [("requirements_register.xlsx", wb_reg_b.getvalue(), None)])
        self.assertTrue(any("headers only and 0 data rows" in msg for msg in r_issues), r_issues)

    def test_vm_sweep_general_safeguards_all_5_fixes(self):
        from engineering.common.register_review import review_register
        from engineering.common.self_check.documents import Document, Table, read_document
        from engineering.common.self_check.registers import index_source_documents, register_issues
        from engineering.common.self_check.tables import (
            basis_summary_value_issues,
            drawing_index_and_ledger_issues,
            entity_set_parity_issues,
        )
        from engineering.structural.diaphragms.wind_loads import calculate_wind_nodal_loads

        # 1) Aerodynamic co-oriented wall downwind-drag sign check in wind_loads.py
        cp_csv = (
            "patch_id,azimuth_deg,cp\n"
            "W1-B1,90,-0.55\nE1-B1,90,0.80\nE201-B1,90,-0.54\n"
            "W1-B1,270,0.80\nE1-B1,270,-0.55\nE201-B1,270,0.55\n"
        ).encode()
        wind_data = {
            "evidence": "wind test",
            "coefficient_path": "cp.csv",
            "velocity": {
                "wind_speed_mph": 115, "kzt": 1.0, "kd": 0.85, "ground_elevation_ft": 0,
                "mean_roof_height_ft": 20, "pressure_constant": 0.00256, "kz_coefficient": 1.0,
                "kz_reference_height_ft": 30, "kz_exponent": 0.2, "minimum_height_ft": 15,
                "elevation_coefficient": 0, "evidence": "vel",
            },
            "deck_height_ft": 20,
            "bands": [{"id": "B1", "bottom_ft": 0, "top_ft": 20}],
            "walls": [
                {"id": "W", "axis": "y", "fixed_ft": 0, "start_ft": 0, "end_ft": 10, "inward_sign": 1, "evidence": "w"},
                {"id": "E", "axis": "y", "fixed_ft": 10, "start_ft": 0, "end_ft": 5, "inward_sign": -1, "evidence": "e"},
                {"id": "E2", "axis": "y", "fixed_ft": 5, "start_ft": 5, "end_ft": 10, "inward_sign": -1, "evidence": "e2"},
            ],
            "panels": [
                {"id": "W1", "wall_id": "W", "start_ft": 0, "end_ft": 10, "top_ft": 20, "evidence": "pw"},
                {"id": "E1", "wall_id": "E", "start_ft": 0, "end_ft": 5, "top_ft": 20, "evidence": "pe"},
                {"id": "E201", "wall_id": "E2", "start_ft": 5, "end_ft": 10, "top_ft": 20, "evidence": "pe2"},
            ],
            "cases": [
                {"name": "C90", "azimuth_deg": 90, "wind_factor": 0.6, "case_factor": 1.0, "evidence": "c90"},
                {"name": "C270", "azimuth_deg": 270, "wind_factor": 0.6, "case_factor": 1.0, "evidence": "c270"},
            ],
            "mesh": {"mesh_size_ft": 5, "cells": [[0, 0], [1, 0], [0, 1]]},
        }
        res_flipped = calculate_wind_nodal_loads(wind_data, cp_csv)
        self.assertIn("sign_warnings", res_flipped)
        self.assertIn("'E2'", res_flipped["sign_warnings"][0])
        wind_data["walls"][2]["inward_sign"] = 1
        res_aligned = calculate_wind_nodal_loads(wind_data, cp_csv)
        self.assertNotIn("sign_warnings", res_aligned)

        # 2) Register IFC, XLSX, XML, scientific-notation & signed-constant validation
        ifc_bytes = (
            b"ISO-10303-21;\nDATA;\n"
            b"#10=IFCSLAB('guid',$,'ROOF-A2',$,$,$,$,$,.ROOF.);\n"
            b"#20=IFCPROPERTYSET('guid2',$,'Pset_RoofCommon',$,(#21));\n"
            b"#21=IFCPROPERTYSINGLEVALUE('Elevation',$,IFCLENGTHMEASURE(28.0),$);\n"
            b"ENDSEC;\n"
        )
        wb_sched = Workbook()
        ws_s = wb_sched.active
        ws_s.title = "Schedule"
        ws_s.append(["Mark", "Section", "Note"])
        ws_s.append(["J1", "26K9", "Note 2: min bearing 4 in"])
        sched_buf = io.BytesIO()
        wb_sched.save(sched_buf)
        sched_bytes = sched_buf.getvalue()

        xml_bytes = (
            b'<?xml version="1.0"?><DIV8 N="1926.704"><HEAD>\xc2\xa7 1926.704 Precast concrete.</HEAD>'
            b"<P>(a) Bracing requirements for panels exceeding 12 ft height.</P></DIV8>"
        )
        crit_bytes = (
            b"Structural Design Criteria\n4.4 Ground Elevation Factor\n"
            b"Compute Ke = exp(-0.0000362 * zg) for site elevation zg = 3940 ft.\n"
        )
        reg_csv = (
            "id,document,clause,value\n"
            "R1,Model.ifc,ROOF-A2,28.0\n"
            "R2,Model.ifc,Pset_RoofCommon,28.0\n"
            "R3,Joist_Schedule.xlsx,26K9,4\n"
            "R4,Joist_Schedule.xlsx,Sheet Schedule Note 2,4\n"
            "R5,OSHA_1926_704.xml,1926.704(a),12\n"
            "R6,Criteria.txt,4.4,-3.62e-05\n"
            "R7,Criteria.txt,4.4,3.62e-05\n"
        ).encode()
        rr = review_register(
            {
                "register": {"path": "reg.csv", "document_column": "document", "clause_column": "clause", "value_column": "value"},
                "documents": [
                    {"path": "Model.ifc"},
                    {"path": "Joist_Schedule.xlsx"},
                    {"path": "OSHA_1926_704.xml"},
                    {"path": "Criteria.txt"},
                ],
            },
            {
                "reg.csv": reg_csv,
                "Model.ifc": ifc_bytes,
                "Joist_Schedule.xlsx": sched_bytes,
                "OSHA_1926_704.xml": xml_bytes,
                "Criteria.txt": crit_bytes,
            },
        )
        rows_by_num = {r["row"]: r for r in rr["rows"]}
        self.assertTrue(rows_by_num[2].get("ifc_instance_tag_as_clause"))
        self.assertFalse(rows_by_num[3].get("ifc_instance_tag_as_clause"))
        self.assertTrue(rows_by_num[4].get("spreadsheet_mark_as_clause"))
        self.assertFalse(rows_by_num[5].get("spreadsheet_mark_as_clause"))
        self.assertEqual(rows_by_num[6].get("xml_clause_not_verbatim_in_text"), ["1926.704(a)"])
        self.assertTrue(rows_by_num[7].get("negative_sign_on_formula_constant"))
        self.assertNotIn("numbers_not_near_clause", rows_by_num[8])
        self.assertFalse(rows_by_num[8].get("negative_sign_on_formula_constant"))

        src_docs = index_source_documents([
            read_document("Joist_Schedule.xlsx", sched_bytes),
            read_document("OSHA_1926_704.xml", xml_bytes),
            read_document("Criteria.txt", crit_bytes),
        ])
        sc_reg_issues = "\n".join(register_issues([read_document("requirements_register.csv", reg_csv)], src_docs))
        self.assertIn("IFC citation(s) put element instance tag(s)", sc_reg_issues)
        self.assertIn("spreadsheet citation(s) put catalog/part mark(s)", sc_reg_issues)
        self.assertIn("XML citation(s) use combined parenthetical section string(s)", sc_reg_issues)
        self.assertIn("leading minus sign on small constant/exponent", sc_reg_issues)
        self.assertNotIn("not in Criteria.txt", sc_reg_issues)

        # 3) Drawing-index transitive closure & revision_marks_usd count check
        idx_rows = [
            ["BP-2", "1", "G-001", "COVER SHEET", "UNCHANGED", "NO"],
            ["BP-2", "2", "GI-001", "DRAWING INDEX", "UNCHANGED", "NO"],
            *[["BP-2", str(i + 2), f"S-10{i}", f"FRAMING PLAN {i}", "REPLACE", "YES"] for i in range(1, 14)],
            ["BP-2", "16", "S-201A", "ADDED BRACED BAY", "ADD", "YES"],
            ["BP-2", "17", "M-502A", "ADDED CHILLER PAD", "ADD", "YES"],
        ]
        sheet_idx_doc = Document(
            "sheet_index.csv",
            "",
            [Table("csv", ["PACKAGE", "INDEX_ORDER", "SHEET_NUMBER", "SHEET_NAME", "ISSUE_ACTION", "IN_THIS_ISSUE"], idx_rows)],
        )
        basis_ledger_bad = Document(
            "design_basis.md",
            'BP-2 Summary:\n```json\n{"revision_marks_usd": 3120.0}\n```\n',
            [],
        )
        idx_issues = "\n".join(drawing_index_and_ledger_issues([sheet_idx_doc, basis_ledger_bad]))
        self.assertIn("GI-001", idx_issues)
        self.assertIn("revision_marks_usd (3,120.00) equals 13 * 240", idx_issues)

        idx_rows_fixed = [list(r) for r in idx_rows]
        idx_rows_fixed[1] = ["BP-2", "2", "GI-001", "DRAWING INDEX", "REPLACE", "YES"]
        sheet_idx_fixed = Document(
            "sheet_index.csv",
            "",
            [Table("csv", ["PACKAGE", "INDEX_ORDER", "SHEET_NUMBER", "SHEET_NAME", "ISSUE_ACTION", "IN_THIS_ISSUE"], idx_rows_fixed)],
        )
        basis_ledger_fixed = Document(
            "design_basis.md",
            'BP-2 Summary:\n```json\n{"revision_marks_usd": 3840.0}\n```\n',
            [],
        )
        self.assertEqual(drawing_index_and_ledger_issues([sheet_idx_fixed, basis_ledger_fixed]), [])

        # 4) Single-key sibling table entity-set parity check
        plan_rows = [["BP-2", f"S-10{i}", "B1"] for i in range(1, 14)] + [
            ["BP-2", "S-201A", "B2"], ["BP-2", "M-502A", "B2"], ["BP-2", "GI-001", "B1"]
        ]
        rev_rows = [["BP-2", f"S-10{i}", "3"] for i in range(1, 14)] + [
            ["BP-2", "S-201A", "3"], ["BP-2", "M-502A", "3"]
        ]
        plan_doc = Document("issue_plan.csv", "", [Table("csv", ["PACKAGE", "SHEET_NUMBER", "BUNDLE"], plan_rows)])
        rev_doc = Document("revision_log.csv", "", [Table("csv", ["PACKAGE", "SHEET_NUMBER", "REV"], rev_rows)])
        parity_issues = "\n".join(entity_set_parity_issues([plan_doc, rev_doc]))
        self.assertIn("GI-001", parity_issues)
        rev_doc_fixed = Document(
            "revision_log.csv", "", [Table("csv", ["PACKAGE", "SHEET_NUMBER", "REV"], rev_rows + [["BP-2", "GI-001", "3"]])]
        )
        self.assertEqual(entity_set_parity_issues([plan_doc, rev_doc_fixed]), [])

        # 5) Self-contained key-value summary/basis value check
        basis_bad = Document(
            "design_basis.md",
            "",
            [Table(
                "table 1",
                ["item", "value", "source"],
                [
                    ["Kzt", "1.19", "TS-2026-02 Sec. 4"],
                    ["analysis_method", "DIAPH-MT 1.0", "EOR-NDDC-A2-S01 Sec. 9 (2D semi-rigid 4-node membrane)"],
                ],
            )],
        )
        b_issues = "\n".join(basis_summary_value_issues([basis_bad]))
        self.assertIn("analysis_method", b_issues)
        self.assertIn("semi-rigid", b_issues)
        basis_good = Document(
            "design_basis.md",
            "",
            [Table(
                "table 1",
                ["item", "value", "source"],
                [
                    ["Kzt", "1.19", "TS-2026-02 Sec. 4"],
                    ["analysis_method", "Semi-rigid 2D membrane FEM (DIAPH-MT 1.0)", "EOR-NDDC-A2-S01 Sec. 9"],
                ],
            )],
        )
        self.assertEqual(basis_summary_value_issues([basis_good]), [])

    def test_register_recall_vertical_stack_gap_and_dxf_notes(self):
        from engineering.common.register_review import review_register
        from engineering.common.self_check.documents import read_document
        from engineering.common.self_check.registers import _clause_present, _is_governing_doc, index_source_documents
        from engineering.common.visual_geometry.ifc_builder import build_ifc_model
        from engineering.common.visual_geometry.ifc_connectivity import check_ifc_connectivity

        # 1) Register recall (uncited docs, uncited numbered clauses/notes, unregistered 2nd number in cited clause)
        obd_txt = (
            "Owner Basis of Design\n"
            "4.7 Cost Cap and Unit Pricing\n"
            "Total installed lateral package cost shall not exceed $310,000. "
            "Fabricated chord steel shall be priced at $2.85 per pound.\n"
        ).encode()
        wind_txt = (
            "Boundary Layer Wind Study\n"
            "6.1 Basic Wind Speed\n"
            "Design wind speed shall be 115 mph.\n"
            "6.3 Parapet Wind Loads\n"
            "Combined net parapet pressure coefficient GCpn shall be 1.5 on windward parapets.\n"
        ).encode()
        a301_dxf = self._dxf_bytes(
            ["A-ANNO-NOTE"],
            [(
                "A-ANNO-NOTE",
                "GENERAL NOTES:\n"
                "1. ALL EXTERIOR DIMENSIONS ARE TO FACE OF PRECAST CONCRETE PANEL.\n"
                "2. TOP OF PRECAST PANEL ELEVATION SHALL BE +31.0 FT ABOVE FINISHED FLOOR U.N.O.\n"
                "3. VERIFY ALL FIELD OPENINGS PRIOR TO PANEL FABRICATION AND ERECTION.\n",
            )],
        )
        geom_only_dxf = self._dxf_bytes(["S-GRID"], [("S-GRID", "GRID A") for _ in range(40)])

        reg_partial = (
            "id,document,clause,value\n"
            "R1,OBD.txt,4.7,310000\n"
            "R2,WindStudy.txt,6.1,115\n"
        ).encode()
        rep = review_register(
            {
                "register": {"path": "reg.csv", "document_column": "document", "clause_column": "clause", "value_column": "value"},
                "documents": [
                    {"path": "OBD.txt", "use": "governing"},
                    {"path": "WindStudy.txt", "use": "governing"},
                    {"path": "A-301.dxf", "use": "governing"},
                ],
            },
            {"reg.csv": reg_partial, "OBD.txt": obd_txt, "WindStudy.txt": wind_txt, "A-301.dxf": a301_dxf},
        )
        gaps = rep["coverage_gaps"]
        self.assertEqual(gaps["uncited_governing_documents"], ["A-301.dxf"])
        uncited_clauses = {(c["document"], c["clause"]) for c in gaps["uncited_clauses_in_governing_docs"]}
        self.assertIn(("WindStudy.txt", "6.3"), uncited_clauses)
        self.assertIn(("A-301.dxf", "Note 2"), uncited_clauses)
        partial = {c["clause"]: c["unregistered_numbers"] for c in gaps["unregistered_numbers_in_cited_clauses"]}
        self.assertEqual(partial.get("4.7"), ["2.85"])

        # Add the missing rows (including Note 2 against numbered DXF GENERAL NOTES block) -> 0 gaps & Note 2 found!
        reg_complete = (
            "id,document,clause,value\n"
            "R1,OBD.txt,4.7,310000\n"
            "R2,OBD.txt,4.7,2.85\n"
            "R3,WindStudy.txt,6.1,115\n"
            "R4,WindStudy.txt,6.3,1.5\n"
            "R5,A-301.dxf,Note 1,\n"
            "R6,A-301.dxf,Note 2,31.0\n"
            "R7,A-301.dxf,Note 3,\n"
        ).encode()
        rep_full = review_register(
            {
                "register": {"path": "reg.csv", "document_column": "document", "clause_column": "clause", "value_column": "value"},
                "documents": [
                    {"path": "OBD.txt", "use": "governing"},
                    {"path": "WindStudy.txt", "use": "governing"},
                    {"path": "A-301.dxf", "use": "governing"},
                ],
            },
            {"reg.csv": reg_complete, "OBD.txt": obd_txt, "WindStudy.txt": wind_txt, "A-301.dxf": a301_dxf},
        )
        self.assertEqual(rep_full["needs_review"], 0, rep_full["rows"])
        self.assertEqual(rep_full["coverage_gaps"]["uncited_governing_documents"], [])
        self.assertEqual(rep_full["coverage_gaps"]["unregistered_numbers_in_cited_clauses"], [])

        # 3) DXF drawing notes indexed for clause lookup without inflating governing_docs ratio on multi-sheet CAD sets
        from engineering.common.self_check.registers import _NEG_SMALL_CONST_RE

        indexed_dxf = index_source_documents([
            read_document("A-301.dxf", a301_dxf),
            read_document("GridOnly.dxf", geom_only_dxf),
            read_document("eor_markup_log_BP-2.xml", ("<markup_log>" + ("<item id='1'>comment text</item>" * 20) + "</markup_log>").encode()),
        ])
        self.assertTrue(_clause_present(indexed_dxf[0], "note", "2"))
        self.assertFalse(_is_governing_doc(indexed_dxf[0]))
        self.assertFalse(_is_governing_doc(indexed_dxf[1]))
        self.assertFalse(_is_governing_doc(indexed_dxf[2]))
        self.assertIsNone(_NEG_SMALL_CONST_RE.match("-0.05"))
        self.assertIsNone(_NEG_SMALL_CONST_RE.match("-0.003"))
        self.assertIsNotNone(_NEG_SMALL_CONST_RE.match("-0.0000362"))
        self.assertIsNotNone(_NEG_SMALL_CONST_RE.match("-3.62e-05"))

        # 2) 3D vertical stack-headroom check in check_ifc_connectivity
        built_tight = build_ifc_model({
            "length_unit": "METRE",
            "input_unit": "m",
            "project_name": "StackTest",
            "elements": [
                # CHW pipe box: x=0..6, y=1.9..2.1, z=-0.59..-0.39 (top at -0.39 m)
                {
                    "ifc_class": "IfcPipeSegment",
                    "name": "CHW-SEG-03",
                    "shape": "box",
                    "size_xyz": [6.0, 0.2, 0.2],
                    "center_xyz": [3.0, 2.0, -0.49],
                },
                # Busway crossing overhead: x=2.85..3.15, y=0..4, z=-0.35..-0.15 (bottom at -0.35 m -> 40 mm gap!)
                {
                    "ifc_class": "IfcCableCarrierSegment",
                    "name": "BW-SEG-04",
                    "shape": "box",
                    "size_xyz": [0.3, 4.0, 0.2],
                    "center_xyz": [3.0, 2.0, -0.25],
                },
            ],
        })
        conn_tight = check_ifc_connectivity("tight.ifc", built_tight["ifc_bytes"], min_vertical_stack_gap_mm=300.0)
        self.assertAlmostEqual(conn_tight["min_achieved_vertical_stack_gap_mm"], 40.0, places=1)
        self.assertEqual(conn_tight["vertical_stack_violation_count"], 1)
        self.assertEqual(conn_tight["vertical_stack_violations"][0]["lower_name"], "CHW-SEG-03")
        self.assertEqual(conn_tight["vertical_stack_violations"][0]["upper_name"], "BW-SEG-04")

        built_clear = build_ifc_model({
            "length_unit": "METRE",
            "input_unit": "m",
            "project_name": "StackClear",
            "elements": [
                {
                    "ifc_class": "IfcPipeSegment",
                    "name": "CHW-SEG-03",
                    "shape": "box",
                    "size_xyz": [6.0, 0.2, 0.2],
                    "center_xyz": [3.0, 2.0, -0.79],
                },
                {
                    "ifc_class": "IfcCableCarrierSegment",
                    "name": "BW-SEG-04",
                    "shape": "box",
                    "size_xyz": [0.3, 4.0, 0.2],
                    "center_xyz": [3.0, 2.0, -0.25],
                },
                # Co-elevation perpendicular branch at same Z=-0.25 m overlapping corner: must NOT be flagged as stacked!
                {
                    "ifc_class": "IfcCableCarrierSegment",
                    "name": "BW-BRANCH-SAME-Z",
                    "shape": "box",
                    "size_xyz": [2.0, 0.3, 0.2],
                    "center_xyz": [4.05, 0.15, -0.25],
                },
            ],
        })
        conn_clear = check_ifc_connectivity("clear.ifc", built_clear["ifc_bytes"], min_vertical_stack_gap_mm=300.0)
        self.assertAlmostEqual(conn_clear["min_achieved_vertical_stack_gap_mm"], 340.0, places=1)
        self.assertEqual(conn_clear["vertical_stack_violation_count"], 0)


if __name__ == "__main__":
    unittest.main()
