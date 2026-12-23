"""Tests for missing-file discovery and named-deliverable verification."""

import asyncio
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import ifcopenshell.api
import taskbridge
from harness import Agent, IFC_GENERATOR_CHECK_SCRIPT, Reply, ifc_generator_deliverable, named_deliverables


IFC_GENERATOR_INSTRUCTION = (
    "Deliverables:\nOne self-contained Python script at `output/solution.py` that builds the model "
    "with ifcopenshell and writes one IFC4 file to `sys.argv[1]`."
)


def write_docx(path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
        )
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p/></w:body></w:document>",
        )


class LocalSession:
    def __init__(self, workdir, instruction):
        self.workdir = workdir
        self.instruction = instruction
        self.mcp_servers = []
        self.final_message = ""
        self.logs = []

    def time_left(self):
        return None

    async def log(self, message):
        self.logs.append(message)

    async def read_file(self, path):
        try:
            return Path(path).read_bytes()
        except FileNotFoundError as exc:
            raise taskbridge.TaskError("no such file or directory") from exc

    async def write_file(self, path, data, append=False):
        contents = data.encode() if isinstance(data, str) else data
        with open(path, "ab" if append else "wb") as target:
            target.write(contents)
        return Path(path).stat().st_size

    async def exec(self, command, timeout):
        process = await asyncio.create_subprocess_shell(
            command, cwd=self.workdir,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        return {
            "exit_code": process.returncode,
            "output": (stdout + stderr).decode(),
            "timed_out": False,
        }


class ReplyAgent(Agent):
    def __init__(self, session, make_output=False):
        super().__init__(session)
        self.attempts = 0
        self.make_output = make_output

    async def complete(self, *args, **kwargs):
        self.attempts += 1
        if self.make_output and self.attempts == 2:
            write_docx(Path(self.session.workdir, "result.docx"))
        reply = Reply()
        reply.text = "The result is ready."
        reply.finish = "stop"
        return reply


class CompletionTests(unittest.TestCase):
    def test_extracts_only_explicitly_named_outputs(self):
        instruction = (
            "Review the file named input.docx. "
            "Return a single Word document named result.docx."
        )
        self.assertEqual(named_deliverables(instruction), ["result.docx"])
        self.assertEqual(
            named_deliverables("Use input.docx. Save it as result.docx."),
            ["result.docx"],
        )
        self.assertEqual(named_deliverables("Summarize input.docx."), [])

    def test_extracts_explicit_zip_output_paths_not_source_files(self):
        instruction = (
            "Read `project/input.zip`, then write your deliverable to "
            "`/filesystem/project/output/submission.zip`.\n"
            "Write **`output/submission.zip`** containing the required files."
        )
        self.assertEqual(named_deliverables(instruction), ["/filesystem/project/output/submission.zip"])
        self.assertEqual(named_deliverables("Read `output/input.zip` for reference."), [])

    def test_extracts_explicit_word_paths(self):
        instruction = (
            "Read /filesystem/source.docx. Save it as /filesystem/result.docx. "
            "Return a Word document named result.docx."
        )
        self.assertEqual(named_deliverables(instruction), ["/filesystem/result.docx"])
        self.assertEqual(
            named_deliverables("Save it as `output/result.docx`."),
            ["output/result.docx"],
        )
        self.assertEqual(named_deliverables("Read /filesystem/source.docx."), [])

    def test_extracts_explicit_non_word_output_paths(self):
        instruction = (
            "Read /filesystem/input/report.pdf. "
            "Save the final report as /filesystem/output/report.pdf. "
            "Write the spreadsheet as output/results.xlsx."
        )
        self.assertEqual(
            named_deliverables(instruction),
            ["/filesystem/output/report.pdf", "output/results.xlsx"],
        )
        self.assertEqual(named_deliverables("Read output/results.xlsx."), [])

    def test_explicit_ifc_output_gets_schema_validation(self):
        instruction = "Read `input/model.ifc`. Submit `submission/model.ifc`."
        self.assertEqual(named_deliverables(instruction), ["submission/model.ifc"])
        with tempfile.TemporaryDirectory() as root:
            output = Path(root, "submission", "model.ifc")
            output.parent.mkdir()
            model = ifcopenshell.api.run("project.create_file", version="IFC4")
            project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Project")
            valid = model.to_string()
            output.write_text(valid.replace(f"'{project.GlobalId}'", "$", 1))
            session = LocalSession(root, instruction)
            issues = asyncio.run(Agent(session).deliverable_issues(["submission/model.ifc"]))
            self.assertTrue(any("IFC EXPRESS validation" in issue for issue in issues), issues)
            output.write_text(valid)
            self.assertEqual(asyncio.run(Agent(session).deliverable_issues(["submission/model.ifc"])), [])

    def test_extracts_only_explicit_standalone_ifc_generator(self):
        self.assertEqual(ifc_generator_deliverable(IFC_GENERATOR_INSTRUCTION), "output/solution.py")
        self.assertIn("output/solution.py", named_deliverables(IFC_GENERATOR_INSTRUCTION))
        expected_output = (
            "Expected output\n\nOne self-contained Python script at output/solution.py that builds the model "
            "with ifcopenshell and writes one IFC4 file to sys.argv[1] (default output/model.ifc)."
        )
        self.assertEqual(ifc_generator_deliverable(expected_output), "output/solution.py")
        self.assertEqual(named_deliverables(expected_output), ["output/solution.py"])
        sentence = IFC_GENERATOR_INSTRUCTION.split("\n", 1)[1]
        self.assertEqual(ifc_generator_deliverable("Deliverables:\n- " + sentence), "output/solution.py")
        self.assertIsNone(ifc_generator_deliverable("Read " + sentence))
        self.assertIsNone(ifc_generator_deliverable("The input is " + sentence))
        self.assertIsNone(ifc_generator_deliverable("Inputs:\n" + sentence))
        self.assertIsNone(ifc_generator_deliverable("Deliverables:\nInputs:\n" + sentence))
        self.assertIsNone(ifc_generator_deliverable("Expected output:\nInputs:\n" + sentence))
        self.assertIsNone(ifc_generator_deliverable(IFC_GENERATOR_INSTRUCTION + " It is provided as a reference."))
        self.assertIsNone(ifc_generator_deliverable("Read `output/solution.py` and generate an IFC4 file."))
        self.assertIsNone(ifc_generator_deliverable(IFC_GENERATOR_INSTRUCTION.replace("sys.argv[1]", "a file")))

    def test_ifc_generator_checks_model_and_preserves_task_files(self):
        class TrackingSession(LocalSession):
            async def read_file(self, path):
                self.generated_path = Path(path)
                return await super().read_file(path)

        model = ifcopenshell.api.run("project.create_file", version="IFC4")
        project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Project")
        storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name="Storey")
        ifcopenshell.api.run("aggregate.assign_object", model, products=[storey], relating_object=project)
        segment = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDuctSegment", name="Duct")
        uncontained = model.to_string()
        ifcopenshell.api.run("spatial.assign_container", model, products=[segment], relating_structure=storey)
        valid = model.to_string()
        with tempfile.TemporaryDirectory() as root:
            output = Path(root, "output")
            output.mkdir()
            script = output / "solution.py"
            original = output / "model.ifc"
            original.write_text("existing output")
            session = TrackingSession(root, IFC_GENERATOR_INSTRUCTION)

            def write_generator(contents):
                script.write_text(
                    "import pathlib, sys\n"
                    "pathlib.Path('side-file').write_text('temporary')\n"
                    f"pathlib.Path(sys.argv[1]).write_text({contents!r} + ' ' * 120000)\n"
                )

            write_generator(uncontained)
            issues = asyncio.run(Agent(session).deliverable_issues(["output/solution.py"]))
            self.assertTrue(any("uncontained" in issue for issue in issues), issues)
            self.assertFalse(session.generated_path.parent.exists())
            write_generator(valid)
            self.assertEqual(asyncio.run(Agent(session).deliverable_issues(["output/solution.py"])), [])
            self.assertFalse(session.generated_path.parent.exists())
            self.assertEqual(original.read_text(), "existing output")
            self.assertFalse(Path(root, "side-file").exists())

            write_generator(valid.replace("ISO-10303-21;", "invalid", 1))
            issues = asyncio.run(Agent(session).deliverable_issues(["output/solution.py"]))
            self.assertTrue(any("IFC parsing failed" in issue for issue in issues), issues)
            write_generator(valid.replace(f"'{project.GlobalId}'", "$", 1))
            issues = asyncio.run(Agent(session).deliverable_issues(["output/solution.py"]))
            self.assertTrue(any("IFC EXPRESS validation" in issue for issue in issues), issues)

    def test_ifc_generator_reports_missing_output_and_failure(self):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root, "output", "solution.py")
            script.parent.mkdir()
            session = LocalSession(root, IFC_GENERATOR_INSTRUCTION)
            issues = asyncio.run(Agent(session).deliverable_issues(["output/solution.py"]))
            self.assertTrue(any("not found" in issue for issue in issues), issues)
            script.write_text("pass\n")
            issues = asyncio.run(Agent(session).deliverable_issues(["output/solution.py"]))
            self.assertTrue(any("did not write" in issue for issue in issues), issues)
            script.write_text("import sys\nsys.stdout.write('x' * 200000)\nraise RuntimeError('fixture failure')\n")
            issues = asyncio.run(Agent(session).deliverable_issues(["output/solution.py"]))
            self.assertTrue(any("fixture failure" in issue for issue in issues), issues)
            marker = Path(root, "marker")
            script.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
            reference = LocalSession(root, "Inputs:\n" + IFC_GENERATOR_INSTRUCTION.split("\n", 1)[1])
            self.assertEqual(asyncio.run(Agent(reference).deliverable_issues(["output/solution.py"])), [])
            self.assertFalse(marker.exists())

    def test_ifc_generator_respects_time_budget_and_timeout(self):
        class LimitedSession(LocalSession):
            limits = {"exec_timeout_sec": 10}

            def time_left(self):
                return self.remaining

        with tempfile.TemporaryDirectory() as root:
            script = Path(root, "output", "solution.py")
            script.parent.mkdir()
            script.write_text("import time\ntime.sleep(10)\n")
            session = LimitedSession(root, IFC_GENERATOR_INSTRUCTION)
            session.remaining = 182
            issues = asyncio.run(Agent(session).deliverable_issues(["output/solution.py"]))
            self.assertTrue(any("insufficient time" in issue for issue in issues), issues)
            session.remaining = 300
            issues = asyncio.run(Agent(session).deliverable_issues(["output/solution.py"]))
            self.assertTrue(any("exceeded 5 seconds" in issue for issue in issues), issues)

    def test_ifc_generator_uses_available_task_time_up_to_300_seconds(self):
        class TrackingSession(LocalSession):
            def __init__(self, workdir, cap, remaining):
                super().__init__(workdir, IFC_GENERATOR_INSTRUCTION)
                self.limits = {"exec_timeout_sec": cap}
                self.remaining = remaining
                self.generator_budget = None
                self.exec_timeout = None

            def time_left(self):
                return self.remaining

            async def exec(self, command, timeout):
                parts = shlex.split(command)
                if len(parts) > 2 and parts[2] == IFC_GENERATOR_CHECK_SCRIPT:
                    self.generator_budget = int(parts[-1])
                    self.exec_timeout = timeout
                    return {"exit_code": 0, "output": '{"status":"unverified","detail":"test timeout"}'}
                return await super().exec(command, timeout)

        with tempfile.TemporaryDirectory() as root:
            script = Path(root, "output", "solution.py")
            script.parent.mkdir()
            script.write_text("# generator\n")
            for cap, remaining, expected in ((600, 1000, 300), (600, 260, 165), (95, 1000, 90)):
                with self.subTest(cap=cap, remaining=remaining):
                    session = TrackingSession(root, cap, remaining)
                    agent = Agent(session)
                    agent.finish_margin = 30
                    issues = asyncio.run(agent.deliverable_issues(["output/solution.py"]))
                    self.assertEqual(session.generator_budget, expected)
                    self.assertEqual(session.exec_timeout, expected + 5)
                    self.assertTrue(any("unverified: test timeout" in issue for issue in issues), issues)

    def test_explicit_non_word_output_requires_nonempty_file_at_exact_path(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root, "output", "results.xlsx")
            output.parent.mkdir()
            Path(root, "results.xlsx").write_bytes(b"elsewhere")
            session = LocalSession(root, "Save the spreadsheet as output/results.xlsx.")
            response = asyncio.run(ReplyAgent(session).run())
            self.assertIn("not found at required path", response)
            output.symlink_to(Path(root, "results.xlsx"))
            response = asyncio.run(ReplyAgent(session).run())
            self.assertIn("not a symlink or directory", response)
            output.unlink()
            output.touch()
            response = asyncio.run(ReplyAgent(session).run())
            self.assertIn("empty", response)
            output.write_bytes(b"nonempty")
            self.assertEqual(asyncio.run(ReplyAgent(session).run()), "The result is ready.")

    def test_word_output_must_be_at_explicit_path(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root, "output", "result.docx")
            output.parent.mkdir()
            write_docx(Path(root, "result.docx"))
            session = LocalSession(root, "Save it as output/result.docx.")
            response = asyncio.run(ReplyAgent(session).run())
            self.assertIn("output/result.docx", response)
            self.assertIn("Unverified agent summary", response)
            output.write_text("invalid document")
            self.assertIn("invalid DOCX", asyncio.run(ReplyAgent(session).run()))
            write_docx(output)
            self.assertEqual(asyncio.run(ReplyAgent(session).run()), "The result is ready.")

    def test_zip_at_requested_path_is_required_and_must_be_readable(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root, "output", "submission.zip")
            output.parent.mkdir()
            other = Path(root, "elsewhere", "submission.zip")
            other.parent.mkdir()
            with zipfile.ZipFile(other, "w") as archive:
                archive.writestr("result.txt", "elsewhere")
            session = LocalSession(root, "Write `output/submission.zip`.")
            response = asyncio.run(ReplyAgent(session).run())
            self.assertIn("not found", response)
            output.write_text("not a ZIP")
            response = asyncio.run(ReplyAgent(session).run())
            self.assertIn("invalid ZIP", response)
            with zipfile.ZipFile(output, "w") as archive:
                archive.writestr("result.txt", "content")
            response = asyncio.run(ReplyAgent(session).run())
            self.assertEqual(response, "The result is ready.")

    def test_zip_completion_does_not_import_task_specific_contracts(self):
        instructions = (
            "First project. Write `output/submission.zip`.",
            "Second project. Write `output/submission.zip`.",
        )
        with tempfile.TemporaryDirectory() as root:
            output = Path(root, "output", "submission.zip")
            output.parent.mkdir()
            with zipfile.ZipFile(output, "w") as archive:
                archive.writestr("result.txt", "content")
            with patch.dict(
                "sys.modules",
                {
                    "engineering.structural.diaphragms.a2_package_contract": None,
                    "engineering.electrical.device_takeoff.package_contract": None,
                },
            ):
                for instruction in instructions:
                    with self.subTest(instruction=instruction):
                        session = LocalSession(root, instruction)
                        self.assertEqual(
                            asyncio.run(ReplyAgent(session).run()),
                            "The result is ready.",
                        )

    def test_zip_rejects_empty_and_corrupt_archives(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root, "output", "submission.zip")
            output.parent.mkdir()
            session = LocalSession(root, "Produce `output/submission.zip`.")
            with zipfile.ZipFile(output, "w"):
                pass
            self.assertIn("archive contains no files", asyncio.run(ReplyAgent(session).run()))
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
                archive.writestr("result.txt", "unique payload")
            output.write_bytes(output.read_bytes().replace(b"unique payload", b"broken payload"))
            self.assertIn("CRC error", asyncio.run(ReplyAgent(session).run()))

    def test_zip_retry_accepts_repaired_output(self):
        class RepairAgent(ReplyAgent):
            async def complete(self, *args, **kwargs):
                reply = await super().complete(*args, **kwargs)
                if self.attempts == 2:
                    with zipfile.ZipFile(Path(self.session.workdir, "output", "submission.zip"), "w") as archive:
                        archive.writestr("result.txt", "complete")
                return reply

        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir()
            session = LocalSession(root, "Produce `output/submission.zip`.")
            agent = RepairAgent(session)
            self.assertEqual(asyncio.run(agent.run()), "The result is ready.")
            self.assertEqual(agent.attempts, 2)

    def test_missing_source_search_finds_exact_filename(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root, "records", "input.docx")
            source.parent.mkdir()
            source.write_bytes(b"source")
            session = LocalSession(root, "Review input.docx.")
            response = asyncio.run(Agent(session).read_file("wrong/input.docx"))
            self.assertIn("no such file", response)
            self.assertIn(str(source), response)

    def test_read_file_reports_invalid_utf8_without_silent_replacement(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "measurements.txt")
            session = LocalSession(root, "Review measurements.")
            path.write_bytes(b"temperature: 20\xb0C")
            response = asyncio.run(Agent(session).read_file("measurements.txt"))
            self.assertIn("not valid UTF-8", response)
            self.assertIn("encoding", response)
            self.assertNotIn("\ufffd", response)
            path.write_text("temperature: 20\u00b0C", encoding="utf-8")
            self.assertEqual(
                asyncio.run(Agent(session).read_file("measurements.txt")),
                "temperature: 20\u00b0C",
            )

    def test_write_file_rejects_non_boolean_append_before_modifying_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "report.txt")
            session = LocalSession(root, "A task")
            for value in ("false", None, 1):
                with self.subTest(value=value):
                    path.write_text("original")
                    result = asyncio.run(Agent(session).run_tool(
                        "write_file",
                        {"path": "report.txt", "content": "new", "append": value},
                    ))
                    self.assertIn("append must be a boolean", result)
                    self.assertEqual(path.read_text(), "original")
            agent = Agent(session)
            asyncio.run(agent.run_tool(
                "write_file", {"path": "report.txt", "content": "new", "append": False}
            ))
            asyncio.run(agent.run_tool(
                "write_file", {"path": "report.txt", "content": "!", "append": True}
            ))
            self.assertEqual(path.read_text(), "new!")

    def test_edit_file_rejects_non_boolean_replace_all_before_modifying_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "report.txt")
            session = LocalSession(root, "A task")
            for value in ("false", None, 1):
                with self.subTest(value=value):
                    path.write_text("old old")
                    result = asyncio.run(Agent(session).run_tool(
                        "edit_file",
                        {"path": "report.txt", "old_text": "old", "new_text": "new",
                         "replace_all": value},
                    ))
                    self.assertIn("replace_all must be a boolean", result)
                    self.assertEqual(path.read_text(), "old old")
            agent = Agent(session)
            result = asyncio.run(agent.run_tool(
                "edit_file", {"path": "report.txt", "old_text": "old", "new_text": "new"}
            ))
            self.assertIn("occurs 2 times", result)
            asyncio.run(agent.run_tool(
                "edit_file",
                {"path": "report.txt", "old_text": "old", "new_text": "new", "replace_all": True},
            ))
            self.assertEqual(path.read_text(), "new new")

    def test_missing_output_retries_and_accepts_created_file(self):
        with tempfile.TemporaryDirectory() as root:
            session = LocalSession(root, "Return a Word document named result.docx.")
            agent = ReplyAgent(session, make_output=True)
            response = asyncio.run(agent.run())
            self.assertEqual(agent.attempts, 2)
            self.assertEqual(response, "The result is ready.")
            self.assertTrue(any("deliverable verification" in entry for entry in session.logs))
            self.assertNotIn("result.docx", "\n".join(session.logs))

    def test_missing_output_after_retries_is_reported(self):
        with tempfile.TemporaryDirectory() as root:
            session = LocalSession(root, "Return a Word document named result.docx.")
            agent = ReplyAgent(session)
            response = asyncio.run(agent.run())
            self.assertEqual(agent.attempts, 3)
            self.assertIn("Deliverable verification:", response)
            self.assertIn("not found", response)

    def test_invalid_docx_retries_then_accepts_repaired_document(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "result.docx").write_text("not a Word document")
            session = LocalSession(root, "Save it as result.docx.")
            agent = ReplyAgent(session, make_output=True)
            self.assertEqual(asyncio.run(agent.run()), "The result is ready.")
            self.assertEqual(agent.attempts, 2)
            self.assertTrue(any("deliverable verification" in entry for entry in session.logs))
            self.assertNotIn("result.docx", "\n".join(session.logs))

    def test_invalid_docx_and_malformed_archive_are_not_accepted(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "result.docx")
            for contents in (b"plain text", b"PK\x03\x04broken"):
                with self.subTest(contents=contents):
                    path.write_bytes(contents)
                    session = LocalSession(root, "Save it as result.docx.")
                    response = asyncio.run(ReplyAgent(session).run())
                    self.assertIn("invalid DOCX", response)
                    self.assertIn("Unverified agent summary", response)

    def test_timeout_summary_is_explicitly_unverified(self):
        with tempfile.TemporaryDirectory() as root:
            session = LocalSession(root, "Save it as result.docx.")
            response = asyncio.run(ReplyAgent(session).finish("Time is almost up."))
            self.assertIn("verification was not completed", response)
            self.assertIn("Unverified agent summary", response)

    def test_long_model_request_logs_heartbeat_and_stops_after_completion(self):
        async def exercise(root):
            session = LocalSession(root, "A task")
            heartbeat = asyncio.Event()
            original_log = session.log

            async def log(message):
                await original_log(message)
                if "still in progress" in message:
                    heartbeat.set()

            async def respond(reply, messages, tool_choice):
                await asyncio.wait_for(heartbeat.wait(), 1)
                reply.finish = "stop"

            session.log = log
            agent = Agent(session)
            agent.responses = True
            agent.respond = respond
            with patch("harness.MODEL_PROGRESS_INTERVAL", 0.01):
                reply = await agent.stream([], "auto", 0)
                count = len(session.logs)
                await asyncio.sleep(0.03)
            self.assertEqual(reply.finish, "stop")
            self.assertEqual(session.logs[0], "model request started")
            self.assertIn("no completed response yet", session.logs[1])
            self.assertEqual(len(session.logs), count)

        with tempfile.TemporaryDirectory() as root:
            asyncio.run(exercise(root))

    def test_model_request_cancellation_stops_heartbeat(self):
        async def exercise(root):
            session = LocalSession(root, "A task")
            heartbeat = asyncio.Event()

            async def log(message):
                session.logs.append(message)
                if "still in progress" in message:
                    heartbeat.set()

            async def respond(reply, messages, tool_choice):
                await asyncio.Event().wait()

            session.log = log
            agent = Agent(session)
            agent.responses = True
            agent.respond = respond
            with patch("harness.MODEL_PROGRESS_INTERVAL", 0.01):
                task = asyncio.create_task(agent.stream([], "auto", 0))
                await asyncio.wait_for(heartbeat.wait(), 1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                count = len(session.logs)
                await asyncio.sleep(0.03)
            self.assertEqual(len(session.logs), count)

        with tempfile.TemporaryDirectory() as root:
            asyncio.run(exercise(root))

    def test_search_failure_is_reported_not_called_missing(self):
        class FailingSearch(LocalSession):
            async def exec(self, command, timeout):
                return {"exit_code": 1, "output": "permission denied", "timed_out": False}

        with tempfile.TemporaryDirectory() as root:
            session = FailingSearch(root, "Return a Word document named result.docx.")
            response = asyncio.run(ReplyAgent(session).run())
            self.assertIn("file search failed: permission denied", response)
            self.assertNotIn("not found", response)

    def test_explicit_file_check_failure_is_reported(self):
        class FailingCheck(LocalSession):
            async def exec(self, command, timeout):
                return {"exit_code": 1, "output": "permission denied", "timed_out": False}

        with tempfile.TemporaryDirectory() as root:
            session = FailingCheck(root, "Save the report as output/report.pdf.")
            response = asyncio.run(ReplyAgent(session).run())
            self.assertIn("file verification failed", response)
            self.assertIn("permission denied", response)
            self.assertIn("Unverified agent summary", response)

    def test_non_missing_read_error_is_not_treated_as_missing(self):
        class Denied(LocalSession):
            async def read_file(self, path):
                raise taskbridge.TaskError("permission denied")

        with tempfile.TemporaryDirectory() as root:
            session = Denied(root, "Review input.docx.")
            with self.assertRaisesRegex(taskbridge.TaskError, "permission denied"):
                asyncio.run(Agent(session).read_file("input.docx"))


if __name__ == "__main__":
    unittest.main()
