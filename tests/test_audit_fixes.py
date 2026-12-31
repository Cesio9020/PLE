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

        # 5) Gemini 3.8 Flash submission.yaml + marked() multimodal cache breakpoint stability
        import yaml

        sub_cfg = yaml.safe_load(Path("submission.yaml").read_text(encoding="utf-8"))
        self.assertEqual(sub_cfg["model_api"], "google-cloud/gemini-3.8-flash")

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


if __name__ == "__main__":
    unittest.main()
