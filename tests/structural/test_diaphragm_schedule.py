"""Tests for partial structural result schedule extraction."""

import asyncio
from io import BytesIO
import json
import unittest

from openpyxl import load_workbook
import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.diaphragms.diaphragm_schedule import summarize_diaphragm
from engineering.structural.diaphragms.diaphragm_workbook import create_diaphragm_review_workbook
from harness import Agent


def example():
    config = {"evidence": "synthetic mapping", "report_path": "analysis.json",
              "station_fractions": [0.25, 0.5, 0.75],
              "walls": [{"id": "S", "axis": "x", "fixed_ft": 0, "start_ft": 0, "end_ft": 10,
                         "spring_ids": ["p1", "p2"], "evidence": "synthetic wall"}],
              "bar_groups": [{"id": "chord", "bar_ids": ["b1", "b2"], "evidence": "synthetic chord"}]}
    report = {"status": "partial", "mesh_size_ft": 5, "load_cases": [
        {"name": "W01", "spring_reactions": [{"id": "p1", "axis": "x", "reaction_kips": -3},
                                               {"id": "p2", "axis": "x", "reaction_kips": -7}],
         "cell_unit_shears": [{"grid": [0, 0], "unit_shear_plf": -3},
                              {"grid": [1, 0], "unit_shear_plf": 7}],
         "bar_axial_forces": [{"id": "b1", "axial_force_kips": 4},
                              {"id": "b2", "axial_force_kips": -8}]}]}
    return config, json.dumps(report).encode()


class DiaphragmScheduleTests(unittest.TestCase):
    def test_extracts_magnitudes_and_marks_ambiguous_tie(self):
        config, contents = example()
        case = summarize_diaphragm(config, contents)["load_cases"][0]
        self.assertEqual(case["walls"][0]["reaction_kips"], 10)
        self.assertEqual(case["bar_groups"][0]["force_kips"], 8)
        self.assertEqual([x["unit_shear_plf"] for x in case["stations"]], [3, None, 7])
        self.assertEqual(case["stations"][1]["comparison"], "inconclusive_tied_cells")

    def test_missing_mapping_and_axes_are_rejected(self):
        config, contents = example()
        config["walls"][0]["spring_ids"].append("missing")
        with self.assertRaisesRegex(InputError, "missing springs"):
            summarize_diaphragm(config, contents)
        config, contents = example()
        config["walls"][0]["axis"] = "y"
        with self.assertRaisesRegex(InputError, "spring axes"):
            summarize_diaphragm(config, contents)

    def test_explicit_tie_choice_preserves_candidates_and_evidence(self):
        config, contents = example()
        config["station_cell_choices"] = [{
            "case": "W01", "line": "S", "station_frac": 0.5,
            "grid": [1, 0], "evidence": "synthetic reviewed policy",
        }]
        station = summarize_diaphragm(config, contents)["load_cases"][0]["stations"][1]
        self.assertEqual(station["unit_shear_plf"], 7)
        self.assertEqual(station["comparison"], "user_selected_unverified")
        self.assertEqual(station["selection_evidence"], "synthetic reviewed policy")
        self.assertEqual([x["unit_shear_plf"] for x in station["candidate_cells"]], [3, 7])

    def test_rejects_bad_or_unused_station_choices(self):
        config, contents = example()
        choice = {"case": "W01", "line": "S", "station_frac": 0.5,
                  "grid": [1, 0], "evidence": "synthetic policy"}
        cases = [
            ([{**choice, "grid": [2, 0]}], "not a nearest candidate"),
            ([{**choice, "station_frac": 0.25}], "does not have an ambiguous"),
            ([{**choice, "case": "other"}], "unmatched choices"),
            ([choice, choice], "duplicates a station choice"),
            ([{**choice, "evidence": ""}], "non-empty string"),
        ]
        for choices, error in cases:
            config["station_cell_choices"] = choices
            with self.subTest(error=error), self.assertRaisesRegex(InputError, error):
                summarize_diaphragm(config, contents)

    def test_station_policy_applies_across_cases_without_inventing_a_rule(self):
        config, contents = example()
        report = json.loads(contents)
        second = json.loads(json.dumps(report["load_cases"][0]))
        second["name"] = "W02"
        second["cell_unit_shears"][1]["unit_shear_plf"] = 9
        report["load_cases"].append(second)
        config["station_cell_policies"] = [{
            "line": "S", "station_frac": 0.5, "grid": [1, 0],
            "evidence": "synthetic reviewed selection",
        }]
        result = summarize_diaphragm(config, json.dumps(report).encode())
        self.assertEqual([case["stations"][1]["unit_shear_plf"] for case in result["load_cases"]], [7, 9])
        self.assertTrue(all(case["stations"][1]["comparison"] == "user_selected_unverified"
                            for case in result["load_cases"]))
        config["station_cell_policies"][0]["grid"] = [3, 0]
        with self.assertRaisesRegex(InputError, "not a nearest candidate"):
            summarize_diaphragm(config, json.dumps(report).encode())
        config["station_cell_policies"][0]["grid"] = [1, 0]
        config["station_cell_choices"] = [{
            "case": "W01", "line": "S", "station_frac": 0.5,
            "grid": [0, 0], "evidence": "other selection",
        }]
        with self.assertRaisesRegex(InputError, "both a case choice and a station policy"):
            summarize_diaphragm(config, json.dumps(report).encode())

    def test_review_workbook_preserves_unresolved_values_and_strings(self):
        config, contents = example()
        config["evidence"] = "=untrusted text"
        workbook = load_workbook(BytesIO(create_diaphragm_review_workbook(config, contents)))
        self.assertEqual(workbook["Review"]["B2"].value, "=untrusted text")
        self.assertEqual(workbook["Review"]["B2"].data_type, "s")
        self.assertEqual(workbook["Wall reactions"]["C2"].value, 10)
        self.assertIsNone(workbook["Station shears"]["D3"].value)
        self.assertEqual(workbook["Station shears"]["E3"].value, "inconclusive_tied_cells")
        self.assertEqual(workbook["Station shears"]["J3"].value, 4)
        self.assertEqual(workbook["Review"]["B6"].value, 1)
        self.assertEqual(workbook["Station candidates"].max_row, 5)
        self.assertEqual(workbook["Chord forces"]["C2"].value, 8)
        config["station_cell_choices"] = [{
            "case": "W01", "line": "S", "station_frac": 0.5,
            "grid": [0, 0], "evidence": "synthetic policy",
        }]
        workbook = load_workbook(BytesIO(create_diaphragm_review_workbook(config, contents)))
        self.assertEqual(workbook["Station shears"]["D3"].value, 3)
        self.assertEqual(workbook["Station shears"]["E3"].value, "user_selected_unverified")
        self.assertEqual(workbook["Station shears"]["G3"].value, "synthetic policy")

    def test_harness_dispatch(self):
        config, contents = example()

        class FakeSession:
            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config).encode() if path == "input" else contents

            async def write_file(self, path, value):
                self.output = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "summarize_diaphragm_results", {"input_path": "input", "output_path": "out"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.output)["load_cases"][0]["walls"][0]["reaction_kips"], 10)
        message = asyncio.run(Agent(session).run_tool(
            "create_diaphragm_review_workbook", {"input_path": "input", "output_path": "out"}))
        self.assertIn("review workbook only", message)
        workbook = load_workbook(BytesIO(session.output))
        self.assertEqual(workbook["Station shears"]["E3"].value, "inconclusive_tied_cells")
        session.output = None
        config["station_cell_choices"] = [{
            "case": "W01", "line": "S", "station_frac": 0.5,
            "grid": [2, 0], "evidence": "synthetic policy",
        }]
        message = asyncio.run(Agent(session).run_tool(
            "create_diaphragm_review_workbook", {"input_path": "input", "output_path": "out"}))
        self.assertIn("error:", message)
        self.assertIsNone(session.output)


if __name__ == "__main__":
    unittest.main()
