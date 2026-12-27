"""Tests for the automatic scan of project files and checks of finished files."""

import asyncio
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from openpyxl import Workbook

from engineering.common.self_check.consistency import (
    checklist_issues, conflicting_values, number_index, required_row_issues, untraced_numbers,
)
from engineering.common.self_check.current_documents import current_document_notes
from engineering.common.self_check.documents import Document, Table, read_document
from engineering.common.self_check.workbooks import workbook_issues
from harness import Agent, SELF_CHECK
from tests.test_agent_loop import ScriptedAgent
from tests.test_completion_checks import LocalSession


def workbook(rows, title="Loads"):
    book = Workbook()
    book.active.title = title
    for row in rows:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def table(name, header, *rows, place="Loads"):
    return Document(name, "", [Table(place, header, [list(row) for row in rows])])


class CurrentDocumentTests(unittest.TestCase):
    def test_versions_status_words_and_replacements_are_listed(self):
        notes = current_document_notes([
            Document("specs/Pump_Spec_Rev1.pdf", "Pump specification", []),
            Document("specs/Pump_Spec_Rev2.pdf", "Pump specification. This Rev.2 supersedes Rev.1 in full.", []),
            Document("calcs/Loads_prelim.xlsx", "Loads", []),
            Document("memo.docx", "First\nThe 12 May criteria are withdrawn and no longer apply.", []),
            Document("site_plan.pdf", "Site plan", []),
        ])
        self.assertIn("specs/Pump_Spec_Rev1.pdf | specs/Pump_Spec_Rev2.pdf", notes)
        self.assertIn("calcs/Loads_prelim.xlsx (prelim)", notes)
        self.assertIn('"The 12 May criteria are withdrawn', notes)
        self.assertNotIn("site_plan", notes)

    def test_unrelated_files_and_boilerplate_are_not_flagged(self):
        self.assertEqual(current_document_notes([
            Document("a/Boring_Log_B1.pdf", "Log", []), Document("a/Boring_Log_B2.pdf", "Log", []),
            Document("contract.pdf", "This Agreement supersedes all prior negotiations.", []),
            Document("guide.pdf", "Supersedes: None", []),
        ]), "")


class WorkbookTests(unittest.TestCase):
    def test_suspect_cells_are_located(self):
        rows = [["Item", "Qty", "Rate", "Cost"]]
        rows += [[f"P{n}", n, 10, f"=B{n + 1}*C{n + 1}"] for n in range(1, 7)]
        rows[3][3] = 999
        rows[5][3] = "=B6+C6"
        rows[4][1] = "4"
        issues = "\n".join(workbook_issues("cost.xlsx", workbook(rows)))
        self.assertIn("typed numbers inside a column of formulas: D4", issues)
        self.assertIn("5 formulas have no saved result", issues)
        self.assertIn("numbers stored as text, which sums and graders skip: B5", issues)

    def test_formula_that_breaks_the_pattern_is_located(self):
        rows = [["Qty", "Cost"], *([n, f"=A{n + 1}*2"] for n in range(1, 7))]
        rows[3][1] = "=A4*3"
        self.assertIn("around them: B4", "\n".join(workbook_issues("a.xlsx", workbook(rows))))

    def test_totals_and_units(self):
        wrong = workbook([["Item", "Load"], ["A", 10], ["B", 20], ["Total", 40]])
        self.assertIn("B4 says 40, the numbers above add to 30", "\n".join(workbook_issues("a.xlsx", wrong)))
        units = workbook([["Pipe", "Length"], ["A", "10 m"], ["B", "20 ft"], ["C", "5 m"]])
        self.assertIn("column B (ft, m)", "\n".join(workbook_issues("a.xlsx", units)))
        sound = workbook([
            ["Item", "Load", "Size"], ["1.01", 10.04, "DN 50"], ["1.02", 20.04, "3 m"], ["Total", 30.1, "2 ft"],
        ])
        self.assertEqual(workbook_issues("a.xlsx", sound), [])


class ConsistencyTests(unittest.TestCase):
    def test_same_item_with_different_values(self):
        first = table("schedule.xlsx", ["Plant", "Design load (tons)", "Notes"], ("CUP", 830, "x"), ("LAB", 1070, "y"))
        second = table("report.docx", ["PLANT", "Design Load, tons", "Notes"], ("Cup", "820", "z"), ("Lab", "1,070.0", "w"))
        issues = conflicting_values([first, second])
        self.assertEqual(len(issues), 1)
        self.assertIn("cup, Design load (tons): 830 and 820", issues[0])
        self.assertNotIn("lab", issues[0])
        self.assertEqual(conflicting_values([first], [second])[0].count("disagree"), 1)
        self.assertEqual(conflicting_values([first]), [])

    def test_rows_named_by_several_columns_and_rounding(self):
        header = ["Wall", "Level", "Shear"]
        first = table("a.xlsx", header, ("W1", "L1", 10.26), ("W1", "L2", 5.0), ("W2", "L1", 7.0))
        second = table("b.xlsx", header, ("W1", "L1", 10.3), ("W1", "L2", 6.0), ("W2", "L1", 7))
        issues = conflicting_values([first, second])
        self.assertEqual(len(issues), 1)
        self.assertIn("w1 / l2, Shear: 5.0 and 6.0", issues[0])
        self.assertNotIn("10.3", issues[0])

    def test_report_numbers_are_traced_to_sources_and_other_files(self):
        documents = [
            Document("memo.docx", "Load 1,250 kN, factor 1.35, see 3.2.1, dated 2026-05-01. Result 47.31 and 888.", []),
            Document("calc.xlsx", "Result\t47.3099", []),
        ]
        issues = untraced_numbers(documents, number_index(["The load is 1250 kN with 1.35."]))
        self.assertEqual(len(issues), 1)
        self.assertIn("1 numbers", issues[0])
        self.assertIn("888", issues[0])

    def test_required_rows_report_missing_and_misspelled_names(self):
        made = table("shear.xlsx", ["Wall", "Level", "V"], ("W A", "L1", 1), ("W-B", "L1", 2), ("W-B", "L2", 2))
        required = [{"file": "out/shear.xlsx", "sheet": "loads", "columns": ["Wall", "Level"],
                     "combinations": [["W-A", "W-B"], ["L1", "L2"]]}]
        issues = "\n".join(required_row_issues(required, [made]))
        self.assertIn("2 of 4 required rows are missing, such as W-A / L1; W-A / L2", issues)
        self.assertIn("W-A may be written as w a", issues)
        self.assertIn("1 rows are not on the required list", issues)
        full = table("shear.xlsx", ["Wall", "Level"], *((w, l) for w in ("W-A", "W-B") for l in ("L1", "L2")))
        self.assertEqual(required_row_issues(required, [full]), [])

    def test_unusable_required_rows_are_explained(self):
        made = table("a.csv", ["Wall"], ("W1",))
        for item, message in (
            ({"file": "a.csv", "columns": ["Wall"]}, "rows or combinations"),
            ({"file": "b.csv", "columns": ["Wall"], "rows": [["W1"]]}, "not among the finished files"),
            ({"file": "a.csv", "columns": ["Level"], "rows": [["L1"]]}, "no table with the columns Level"),
            ({"file": "a.csv", "columns": ["Wall"], "combinations": [list(range(30_000))]}, "more than"),
        ):
            with self.subTest(message=message):
                self.assertIn(message, "\n".join(required_row_issues([item], [made])))

    def test_open_checklist_items(self):
        text = "| No | Requirement | Status |\n|---|---|---|\n| 1 | Memo | done |\n| 2 | Plan | not done |\n| 3 | Log | |"
        issue = checklist_issues(text)[0]
        self.assertIn("2 of 3", issue)
        self.assertIn("2 Plan [not done]; 3 Log [no status]", issue)
        self.assertEqual(checklist_issues(text.replace("not done", "met").replace("| |", "| ✓ |")), [])


class ReaderTests(unittest.TestCase):
    def test_tables_are_found_in_each_format(self):
        expected = [["W1", "5"]]
        for name, payload in (
            ("a.csv", b"Wall,Shear\nW1,5\n"), ("a.md", b"# T\n| Wall | Shear |\n|---|---|\n| W1 | 5 |\n"),
            ("a.json", b'{"rows": [{"Wall": "W1", "Shear": "5"}]}'), ("a.xlsx", workbook([["Title"], ["Wall", "Shear"], ["W1", "5"]])),
        ):
            with self.subTest(name=name):
                found = read_document(name, payload).tables
                self.assertEqual([(item.header, item.rows) for item in found], [(["Wall", "Shear"], expected)])


class AgentSelfCheckTests(unittest.TestCase):
    def run_agent(self, root, instruction, *script):
        agent = ScriptedAgent(LocalSession(root, instruction), script)
        return agent, asyncio.run(agent.run())

    def test_scan_is_given_once_and_findings_are_sent_back_once(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "specs").mkdir()
            (Path(root) / "specs" / "Spec_Rev1.md").write_text("Old\n\n| Plant | Load |\n|---|---|\n| CUP | 820 |\n| LAB | 1070 |")
            (Path(root) / "specs" / "Spec_Rev2.md").write_text("Rev 2 supersedes Rev 1.")

            def write():
                (Path(root) / "out").mkdir()
                (Path(root) / "out" / "pack.xlsx").write_bytes(workbook([["Plant", "Load"], ["CUP", 830], ["LAB", 1070]]))
                (Path(root) / "scratch.xlsx").write_bytes(workbook([["Plant", "Load"], ["CUP", 1], ["LAB", 2]]))
                return "first"

            agent, response = self.run_agent(root, "Save it as out/pack.xlsx.", write, "second")
        self.assertEqual(response, "second")
        self.assertIn("Spec_Rev1.md | ", agent.messages[1]["content"])
        sent = [str(m["content"]) for m in agent.messages if SELF_CHECK in str(m["content"])]
        self.assertEqual(len(sent), 1)
        self.assertIn("cup, Load: 830 and 820", sent[0])
        self.assertNotIn("scratch", sent[0])
        self.assertNotIn("830", "\n".join(agent.session.logs))

    def test_files_inside_an_archive_are_checked(self):
        with tempfile.TemporaryDirectory() as root:
            def write():
                with zipfile.ZipFile(Path(root) / "pack.zip", "w") as archive:
                    archive.writestr("a.csv", "Wall,Shear\nW1,5\nW2,6\n")
                    archive.writestr("b.csv", "Wall,Shear\nW1,5\nW2,7\n")
                return "first"

            agent, _ = self.run_agent(root, "Save it as pack.zip.", write, "second")
        self.assertTrue(any("w2, Shear: 6 and 7" in str(m["content"]) for m in agent.messages))

    def test_clean_work_costs_no_extra_turn_and_failures_are_tolerated(self):
        for broken in (False, True):
            with self.subTest(broken=broken), tempfile.TemporaryDirectory() as root:
                def write():
                    (Path(root) / "a.csv").write_text("Wall,Shear\nW1,5\nW2,6\n")
                    return "first"

                with patch.object(Agent, "finished_files", side_effect=RuntimeError("x")) if broken else patch("harness.SCAN_SEC", 5):
                    agent, response = self.run_agent(root, "Save it as a.csv.", write)
                self.assertEqual((response, agent.turns), ("first", 1))

    def test_required_rows_and_tool_in_general_mode(self):
        with tempfile.TemporaryDirectory() as root, patch("harness.HARNESS_MODE", "general"), patch(
            "harness.REQUIRED_ROWS_PATH", f"{root}/.required.json",
        ), patch("harness.CHECKLIST_PATH", f"{root}/.checklist.md"):
            agent = Agent(LocalSession(root, "Save it as a.csv."))
            self.assertIn("check_deliverables", {t["function"]["name"] for t in agent.tools})
            prompt = agent.instructions("", 3600)
            example = json.loads("{" + prompt.split("list of objects such as {")[1].split("]]}")[0] + "]]}")
            self.assertEqual(set(example), {"file", "sheet", "columns", "combinations"})
            asyncio.run(agent.scan_sources())
            Path(root, "a.csv").write_text("Wall,Shear\nW1,5\n")
            Path(root, ".required.json").write_text(json.dumps(
                [{"file": "a.csv", "columns": ["Wall"], "rows": [["W1"], ["W2"]]}],
            ))
            result = asyncio.run(agent.run_tool("check_deliverables", {}))
            self.assertIn("1 of 2 required rows are missing, such as W2", result)


if __name__ == "__main__":
    unittest.main()
