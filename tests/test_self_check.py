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

from engineering.common.self_check.calculations import check_calculations
from engineering.common.self_check.consistency import (
    checklist_issues, number_index, report_numbers, required_row_issues,
)
from engineering.common.self_check.current_documents import current_document_notes
from engineering.common.self_check.documents import Document, Table, read_document
from engineering.common.self_check.names import name_mismatches, official_names
from engineering.common.self_check.quantities import heading, item_key, same_quantity
from engineering.common.self_check.tables import (
    conflicting_values, extremes, incomplete_grids, item_marks, items_left_out, listed_conflicts, prose_conflicts,
)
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


class NameTests(unittest.TestCase):
    frames = table("panels.xlsx", ["panel_mark", "frame_line"], ("P1", "Q1"), ("P2", "Q2"), ("P3", "Q3A"), ("P4", "Q3B"), ("P5", "Q4"))

    def test_names_and_statements_come_from_current_documents(self):
        notes = official_names([
            self.frames,
            table("archive/panels_SUPERSEDED.xlsx", ["frame_line"], ("OLD1",), ("OLD2",), ("OLD3",)),
            table("log.csv", ["Material", "Result"], ("steel", "ok"), ("steel", "ok"), ("wood", "bad")),
            Document("criteria.pdf", (
                "The frame lines are identified Q1 (front), Q2 (side), Q3A (back) and\nQ3B (annex). Work is identified as good. "
                "Give one row per frame line and station."
            ), []),
            Document("standard.pdf", "Give one row per sheet. " + "x" * 200_000, []),
        ], {})
        self.assertIn("- frame_line: Q1, Q2, Q3A, Q3B, Q4 [panels.xlsx (Loads)]", notes)
        self.assertIn("The frame lines are identified Q1 (front), Q2 (side), Q3A (back) and Q3B (annex).", notes)
        self.assertIn("one row per frame line and station", notes)
        for absent in ("OLD1", "steel", "good", "per sheet"):
            self.assertNotIn(absent, notes)
        self.assertEqual(official_names([Document("a.txt", "Nothing here.", [])], {}), "")

    def test_a_shortened_name_is_found_between_sheets_and_against_the_source(self):
        header = ["line", "shear"]
        piers = table("out.xlsx", header, ("Q1", 1), ("Q2", 2), ("Q3A", 3), ("Q3B", 4), ("Q4", 5), place="Piers")
        wrong = table("out.xlsx", header, ("Q1", 1), ("Q2", 2), ("Q3", 3), ("Q4", 5), place="Shears")
        issues = "\n".join(name_mismatches([piers, wrong], [self.frames]))
        self.assertIn("(Shears), column line, uses Q3, which out.xlsx (Piers) does not have, and leaves out Q3A, Q3B", issues)
        self.assertIn("uses Q3, not in frame_line of panels.xlsx (Loads), which also has Q3A, Q3B", issues)
        self.assertEqual(name_mismatches([piers], [self.frames]), [])

    def test_shorter_lists_and_names_split_over_sources_are_fine(self):
        part = table("out.xlsx", ["line", "note"], ("Q1", 1), ("Q2", 2))
        self.assertEqual(name_mismatches([part], [self.frames]), [])
        halves = [table(f"{n}.csv", ["sheet", "no"], *((name, 1) for name in names))
                  for n, names in enumerate((("A-1", "A-2", "A-3"), ("B-1", "B-2", "B-3")))]
        whole = table("index.csv", ["sheet", "no"], ("A-1", 1), ("A-2", 1), ("A-3", 1), ("B-1", 1), ("B-2", 1))
        self.assertEqual(name_mismatches([whole], halves), [])

    def test_times_quantities_and_paired_columns_are_not_names(self):
        log = table("log.xlsx", ["Site arrival", "Pipe size (mm)"], ("06:12", "—"), ("06:24", "50-60"), ("07:01", "70-80"))
        self.assertEqual(official_names([log], {}), "")
        pipes = table("pipes.xlsx", ["From node", "Node"], ("S-1", "S-2"), ("S-2", "S-3"), ("S-3", "S-4"))
        self.assertEqual(name_mismatches([pipes], []), [])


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
        first = table("schedule.xlsx", ["Plant", "Peak load (tons)", "Notes"], ("EAST", 612, "x"), ("WEST", 790, "y"))
        second = table("report.docx", ["PLANT", "Peak Load, tons", "Notes"], ("East", "600", "z"), ("West", "790.0", "w"))
        issues = conflicting_values([first, second])
        self.assertEqual(len(issues), 1)
        self.assertIn("EAST, Peak load (tons) / Peak Load, tons: 612 and 600", issues[0])
        self.assertNotIn("WEST", issues[0])
        self.assertEqual(conflicting_values([first], [second])[0].count("disagree"), 1)
        self.assertEqual(conflicting_values([first]), [])

    def test_rows_named_by_several_columns_and_rounding(self):
        header = ["Wall", "Level", "Shear"]
        first = table("a.xlsx", header, ("W1", "L1", 10.26), ("W1", "L2", 5.0), ("W2", "L1", 7.0))
        second = table("b.xlsx", header, ("W1", "L1", 10.3), ("W1", "L2", 6.0), ("W2", "L1", 7))
        issues = conflicting_values([first, second])
        self.assertEqual(len(issues), 1)
        self.assertIn("W1 / L2, Shear: 5.0 and 6.0", issues[0])
        self.assertNotIn("10.3", issues[0])

    def test_report_numbers_are_traced_to_sources_and_other_files(self):
        documents = [
            Document("memo.docx", "Load 1,250 kN, factor 1.35, see 3.2.1, dated 2026-05-01. Result 47.31 and 888.", []),
            Document("calc.xlsx", "Result\t47.3099", []),
        ]
        issues = report_numbers(documents, number_index(["The load is 1250 kN with 1.35."]))
        self.assertEqual(len(issues), 1)
        self.assertIn("1 numbers", issues[0])
        self.assertIn("888", issues[0])

    def test_tables_match_by_content_when_headings_differ(self):
        made = table("report.xlsx", ["Mark", "Tonnage"], ("CT-1", 410), ("CT-2", 520), ("CT-3", 630), ("CT-4", 700), ("CT-5", 810))
        source = table("criteria.csv", ["Equipment tag", "Design capacity"],
                       ("CT-01", 410), ("CT-02", 520), ("CT-03", 640), ("CT-04", 700), ("CT-05", 810))
        issues = conflicting_values([made], [source])
        self.assertEqual(len(issues), 1)
        self.assertIn("CT-3, Tonnage / Design capacity: 630 and 640", issues[0])
        unrelated = table("b.csv", ["Equipment tag", "Year"], ("CT-01", 1), ("CT-02", 2), ("CT-03", 3), ("CT-04", 4), ("CT-05", 5))
        self.assertEqual(conflicting_values([made], [unrelated]), [])

    def test_units_and_direction_may_differ(self):
        made = table("a.xlsx", ["Beam", "Shear (kN)", "Span (m)"], ("B-1", 100, 6.0), ("B-2", 200, 8.0))
        same = table("b.xlsx", ["Beam", "Shear (kips)", "Span (ft)"], ("B-1", 22.5, 19.7), ("B-2", 45.0, 26.2))
        self.assertEqual(conflicting_values([made, same]), [])
        wrong = table("b.xlsx", ["Beam", "Shear (kips)"], ("B-1", 22.5), ("B-2", 60.0))
        self.assertIn("B-2, Shear (kN) / Shear (kips): 200 and 60.0", conflicting_values([made, wrong])[0])
        turned = table("c.xlsx", ["Property", "B-1", "B-2"], ("Shear (kN)", 100, 250), ("Span (m)", 6.0, 8.0))
        self.assertIn("B-2, Shear (kN): 200 and 250", conflicting_values([made, turned])[0])

    def test_plain_row_numbers_are_not_names(self):
        first = table("a.xlsx", ["#", "Area"], ("1", 5), ("2", 6), ("Total", 11))
        second = table("b.xlsx", ["#", "Area"], ("1", 9), ("2", 8), ("Total", 17))
        self.assertEqual(conflicting_values([first, second]), [])

    def test_names_units_and_quantities(self):
        self.assertEqual({item_key(name) for name in ("CT-01", "ct 1", "CT1", "Ct.001")}, {"ct1"})
        self.assertNotEqual(item_key("CT-10"), item_key("CT-1"))
        self.assertEqual(heading("Qty. of Pipe (LF)"), heading("Pipe quantity [ft]")[:1] + ("lf",))
        self.assertEqual(heading("Check in")[1], "")
        self.assertEqual(heading("PeakLoad_tons"), (frozenset({"peak", "load"}), "tons"))
        self.assertEqual(heading("Shear (kN)"), (frozenset({"shear"}), "kn"))
        self.assertEqual(heading("max_unit_shear_plf"), (frozenset({"maximum", "unit", "shear"}), "plf"))
        self.assertTrue(same_quantity("10 ft", "3.05 m"))
        self.assertFalse(same_quantity("10 ft", "3.5 m"))

    def test_sentence_that_contradicts_a_table(self):
        loads = table("a.xlsx", ["Plant", "Peak load (tons)"], ("EAST", 600), ("WEST", 790))
        for text, expected in (
            ("The EAST peak load is 612 tons.", 1), ("The EAST peak load is 600 tons.", 0),
            ("The EAST and WEST peak loads are 612 tons.", 0), ("The EAST opened in 1998.", 0),
        ):
            with self.subTest(text=text):
                memo = Document("memo.docx", text, [])
                self.assertEqual(len(prose_conflicts([loads, memo], {"memo.docx"})), expected)

    def test_missing_rows_are_found_without_a_list(self):
        rows = [(wall, station, 1.5) for wall in ("W1", "W2", "W3") for station in (0, 10, 20, 30)]
        made = table("shear.xlsx", ["Wall", "Station", "Shear"], *(row for row in rows if row[:2] != ("W2", 20)))
        self.assertIn("1 of 12 combinations of Wall and Station have no row, such as W2 / 20", incomplete_grids([made])[0])
        self.assertEqual(incomplete_grids([table("shear.xlsx", ["Wall", "Station", "Shear"], *rows)]), [])
        numbered = table("piles.csv", ["Pile", "Load"], *((f"P-{n}", 5) for n in range(1, 9) if n != 6))
        self.assertIn("P1 to P8 skips P6", incomplete_grids([numbered])[0])

    def test_lists_of_different_lengths_are_not_gaps(self):
        rows = [("P1", n) for n in range(1, 11)] + [("P2", n) for n in range(1, 9)]
        self.assertEqual(incomplete_grids([table("a.csv", ["Package", "Order"], *rows)]), [])
        rows.remove(("P2", 4))
        self.assertIn("P2 / 4", incomplete_grids([table("a.csv", ["Package", "Order"], *rows)])[0])

    def test_property_list_for_one_item_is_compared_with_the_table_of_all(self):
        payload = workbook([["WetBulb_F", 74], ["PeakLoad_tons", 612], ["Range_F", 7.5]], "Basis")
        made = [read_document("CALC_EAST.xlsx", payload), read_document("CALC_WEST.xlsx", payload)]
        source = table("criteria.docx", ["Plant", "Peak block load (tons)"], ("EAST", "600.0"), ("WEST", "612.0"))
        issues = listed_conflicts(made, [source])
        self.assertEqual(len(issues), 1)
        self.assertIn("PeakLoad_tons is 612, Peak block load (tons) for EAST is 600.0", issues[0])

    def test_one_form_filled_in_for_different_things_is_not_a_conflict(self):
        header = ["Method", "Annual"]
        first = table("CALC_EAST.xlsx", header, ("Evaporation", 6046), ("Drift", 5.6), ("Cycles", 3), ("Index", 1.5))
        second = table("CALC_WEST.xlsx", header, ("Evaporation", 9161), ("Drift", 6.8), ("Cycles", 3), ("Index", 1.5))
        self.assertEqual(conflicting_values([first, second]), [])
        copied = table("report.docx", header, ("Evaporation", 6064), ("Drift", 5.6), ("Cycles", 3), ("Index", 1.5), ("Other", 2))
        original = table("EAST.xlsx", header, ("Evaporation", 6046), ("Drift", 5.6), ("Cycles", 3), ("Index", 1.5), ("Other", 2))
        self.assertIn("6046 and 6064", conflicting_values([original, copied])[0])

    def test_stated_maximum_must_match_its_column(self):
        shears = table("a.xlsx", ["Wall", "unit_shear_plf"], *((f"W{n}", n * 100.0) for n in range(1, 6)))
        for stated, expected in ((60.4, 1), (500, 0), (505, 0)):
            with self.subTest(stated=stated):
                summary = table("a.xlsx", ["Level", "max_unit_shear_plf"], ("L1", 100), ("L2", stated), place="Mesh")
                self.assertEqual(len(extremes([shears, summary])), expected)
        water = table("b.xlsx", ["Zone", "Applied water"], ("A", 1.0), ("B", 2.0), ("C", 3.0), ("All", 6.0))
        total = table("b.xlsx", ["Basis", "Total applied water"], ("Year", 6.0), ("Limit", 6.0), place="Sum")
        self.assertEqual(extremes([water, total]), [])

    def test_items_listed_only_in_a_source(self):
        made = table("schedule.xlsx", ["Footing", "Size"], *((f"F-{n}", 2) for n in range(1, 8)))
        source = table("grid.csv", ["Mark", "Column"], *((f"F-{n}", "C") for n in range(1, 10)))
        self.assertIn("grid.csv (Loads) lists 7 of these items and also F-8, F-9", items_left_out([made], [source], {})[0])
        marks = {"plan.pdf": item_marks("Footings F-1 F-2 F-3, F-4; F-5 F-6 F-7 F-8 see S-101")}
        issue = items_left_out([made], [], marks)[0]
        self.assertIn("plan.pdf lists 7 of these items and also F-8.", issue)
        self.assertEqual(items_left_out([made], [], {"plan.pdf": item_marks("Footings F-1 F-2 F-90")}), [])
        panels = {"walls.pdf": item_marks("Panels F-1 F-2 F-3 F-4 F-5 F-6 F-7 F-8")}
        self.assertEqual(items_left_out([made], [], panels), [])

    def test_report_arithmetic(self):
        for text, confirmed, wrong in (
            ("16/(1 + 0.92) x log10[(1,850 + 900)/1,850] = 1.435 in", {"1.435"}, 0),
            ("q = 0.5 × 120 × 3 = 180 psf", {"180"}, 0), ("d = π × 0.5²/4 = 0.196 m2", {"0.196"}, 0),
            ("30/40 = 75%", {"75"}, 0), ("2(3 + 4) = 14", {"14"}, 0), ("208 - 58 = 160", set(), 1),
            ("12 ft x 3 ft = 40 sf", set(), 1), ("5 ft + 6 in = 5.5 ft", set(), 0), ("200 kN × 1.5 = 0.3 MN", set(), 0),
            ("see 3.2.1 = 4", set(), 0), ("a = b + c = 5", set(), 0), ("1/0 = 5", set(), 0),
        ):
            with self.subTest(text=text):
                found = check_calculations(text)
                self.assertEqual((found[0], len(found[1])), (confirmed, wrong), found)

    def test_explained_results_are_not_listed(self):
        memo = Document("memo.docx", (
            "Settlement: 12.5 x 0.434 = 5.425 inches.\nThis exceeds the 1.0 inch limit by 4.425 inches (5.425 inches).\n"
            "The bearing pressure is 7.77 ksf."
        ), [])
        issues = report_numbers([memo], {"12.5", "0.434", "1.0"})
        self.assertEqual(len(issues), 1)
        self.assertIn("1 numbers", issues[0])
        self.assertIn("7.77", issues[0])
        wrong = Document("memo.docx", "Trees: 208 - 58 = 160 needed.", [])
        self.assertIn("208 - 58 = 160, but it works out to 150", report_numbers([wrong], {"208", "58", "160"})[0])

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
            (Path(root) / "specs" / "Spec_Rev1.md").write_text("Old\n\n| Plant | Load |\n|---|---|\n| EAST | 600 |\n| WEST | 790 |")
            (Path(root) / "specs" / "Spec_Rev2.md").write_text("Rev 2 supersedes Rev 1.")

            def write():
                (Path(root) / "out").mkdir()
                (Path(root) / "out" / "pack.xlsx").write_bytes(workbook([["Plant", "Load"], ["EAST", 612], ["WEST", 790]]))
                (Path(root) / "scratch.xlsx").write_bytes(workbook([["Plant", "Load"], ["EAST", 1], ["WEST", 2]]))
                return "first"

            agent, response = self.run_agent(root, "Save it as out/pack.xlsx.", write, "second")
        self.assertEqual(response, "second")
        self.assertIn("Spec_Rev1.md | ", agent.messages[1]["content"])
        sent = [str(m["content"]) for m in agent.messages if SELF_CHECK in str(m["content"])]
        self.assertEqual(len(sent), 1)
        self.assertIn("EAST, Load: 612 and 600", sent[0])
        self.assertNotIn("scratch", sent[0])
        self.assertNotIn("612", "\n".join(agent.session.logs))

    def test_files_inside_an_archive_are_checked(self):
        with tempfile.TemporaryDirectory() as root:
            def write():
                with zipfile.ZipFile(Path(root) / "pack.zip", "w") as archive:
                    archive.writestr("a.csv", "Wall,Shear\nW1,5\nW2,6\n")
                    archive.writestr("b.csv", "Wall,Shear\nW1,5\nW2,7\n")
                return "first"

            agent, _ = self.run_agent(root, "Save it as pack.zip.", write, "second")
        self.assertTrue(any("W2, Shear: 6 and 7" in str(m["content"]) for m in agent.messages))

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
