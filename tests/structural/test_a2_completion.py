"""Completion checks for the issued A2 wind-package format contract."""

import asyncio
import io
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook

import taskbridge
from engineering.structural.diaphragms.a2_package_contract import (
    REGISTER_HEADERS, SCHEDULE_SHEETS, a2_package_contract,
)
from harness import named_deliverables
from tests.test_completion_checks import LocalSession, ReplyAgent
from tests.test_package_review import archive, example


def instruction():
    rows = "\n".join(f"{sheet}: {', '.join(headers)}" for sheet, headers in SCHEDULE_SHEETS.items())
    return (
        "Building A2 — roof diaphragm shears and shear wall loads for wind\n"
        "Write `output/submission.zip` containing exactly these five files:\n"
        "lateral_schedule.xlsx, diaphragm_plan.dxf, constraint_register.xlsx, calculations.pdf, design_basis.md\n"
        f"{rows}\nRegister: {', '.join(REGISTER_HEADERS)}"
    )


def package():
    _, files = example()
    files["diaphragm_plan.dxf"] = files.pop("plan.dxf")
    del files["schedule.xlsx"]
    for filename, sheets in (("lateral_schedule.xlsx", SCHEDULE_SHEETS),
                             ("constraint_register.xlsx", {"Register": REGISTER_HEADERS})):
        book = Workbook()
        book.remove(book.active)
        for sheet, headers in sheets.items():
            book.create_sheet(sheet).append(headers)
        buffer = io.BytesIO()
        book.save(buffer)
        files[filename] = buffer.getvalue()
    return files


class A2CompletionTests(unittest.TestCase):
    def test_requires_matching_title_schema_and_unambiguous_output(self):
        source = instruction()
        self.assertIsNotNone(a2_package_contract(source, named_deliverables(source)))
        for changed in (source.replace("Building A2", "Building A3"),
                        source.replace("line_load_plf", "line_load_kips"),
                        source.replace("exactly these five files", "five files")):
            self.assertIsNone(a2_package_contract(changed, named_deliverables(changed)))
        self.assertIsNone(a2_package_contract(source, ["output/submission.zip", "/x/output/submission.zip"]))

    def test_issues_trigger_retry_then_repaired_package_is_accepted(self):
        good = package()
        incomplete = dict(good)
        del incomplete["diaphragm_plan.dxf"]

        class RepairAgent(ReplyAgent):
            async def complete(self, *args, **kwargs):
                reply = await super().complete(*args, **kwargs)
                if self.attempts == 2:
                    Path(self.session.workdir, "output", "submission.zip").write_bytes(archive(good))
                return reply

        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir()
            Path(root, "output", "submission.zip").write_bytes(archive(incomplete))
            session = LocalSession(root, instruction())
            agent = RepairAgent(session)
            self.assertEqual(asyncio.run(agent.run()), "The result is ready.")
            self.assertEqual(agent.attempts, 2)
            self.assertTrue(any("diaphragm_plan.dxf: required file missing" in log for log in session.logs))

    def test_invalid_workbook_remains_unverified_after_two_retries(self):
        files = package()
        files["lateral_schedule.xlsx"] = b"not a workbook"
        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir()
            Path(root, "output", "submission.zip").write_bytes(archive(files))
            agent = ReplyAgent(LocalSession(root, instruction()))
            result = asyncio.run(agent.run())
            self.assertEqual(agent.attempts, 3)
            self.assertIn("invalid or unreadable xlsx", result)
            self.assertIn("Unverified agent summary", result)

    def test_bad_headers_trigger_retry(self):
        files = package()
        book = Workbook()
        book.active.title = "Register"
        book.active.append(["incorrect"])
        stream = io.BytesIO()
        book.save(stream)
        files["constraint_register.xlsx"] = stream.getvalue()
        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir()
            Path(root, "output", "submission.zip").write_bytes(archive(files))
            agent = ReplyAgent(LocalSession(root, instruction()))
            result = asyncio.run(agent.run())
            self.assertEqual(agent.attempts, 3)
            self.assertIn("Register headers differ", result)
            self.assertIn("Unverified agent summary", result)

    def test_read_error_and_timeout_are_reported(self):
        class FailingSession(LocalSession):
            timeout = False

            async def read_file(self, path):
                if self.timeout:
                    raise TimeoutError()
                raise taskbridge.TaskError("read limit exceeded")

        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir()
            Path(root, "output", "submission.zip").write_bytes(archive(package()))
            agent = ReplyAgent(FailingSession(root, instruction()))
            result = asyncio.run(agent.run())
            self.assertIn("A2 package verification failed: read limit exceeded", result)
            self.assertIn("Unverified agent summary", result)
            agent.session.timeout = True
            issues = asyncio.run(agent.deliverable_issues(["output/submission.zip"]))
            self.assertTrue(any("timed out reading the archive" in issue for issue in issues))

    def test_unrelated_task_does_not_apply_a2_contract(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir()
            Path(root, "output", "submission.zip").write_bytes(archive({"other.txt": b"other"}))
            session = LocalSession(root, "Write `output/submission.zip`.")
            self.assertEqual(asyncio.run(ReplyAgent(session).run()), "The result is ready.")


if __name__ == "__main__":
    unittest.main()
