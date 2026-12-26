"""Tests for conservative candidate programme generation."""

import asyncio
import csv
import json
from io import StringIO
import unittest

import yaml

from engineering.civil.construction_planning.frame_schedule_generator import generate_frame_schedule
from engineering.common.validation import InputError
from harness import Agent
from tests.civil.test_frame_programme import csv_bytes, example


def fixture():
    config, sources, _, temporary = example()
    issued = list(csv.DictReader(StringIO(sources["activity_list_path"].decode())))
    for row in issued:
        row["crew_type"] = "test"
    sources["activity_list_path"] = csv_bytes(issued)
    zones = list(csv.DictReader(StringIO(sources["zone_work_schedule_path"].decode())))
    for row in zones:
        row.update({"scaffold_height_ft": 20, "clear_height_ft": 14})
    sources["zone_work_schedule_path"] = csv_bytes(zones)
    parameters = list(csv.DictReader(StringIO(sources["parameter_path"].decode())))
    next(p for p in parameters if p["parameter"] == "programme_deadline_days")["value"] = "100"
    sources["parameter_path"] = csv_bytes(parameters)
    for item in temporary.values():
        item["scaffold"] = {"base_width_ft": 3}
    sources["temporary_works_path"] = json.dumps({"zone_lifts": temporary}).encode()
    config.pop("programme_path")
    sources.pop("programme_path")
    config["additional_role_dependencies"] = {
        "COL": [], "SCAF": [], "SHOR": ["COL", "SCAF"], "RBAR": ["SHOR"],
        "POUR": ["RBAR"], "STRK": ["POUR"], "SCST": ["STRK"],
    }
    config["role_dependencies_evidence"] = "synthetic sequence"
    return config, sources


class FrameScheduleGeneratorTests(unittest.TestCase):
    def test_additional_ordering_is_supplied_not_assumed(self):
        config, sources = fixture()
        config["additional_role_dependencies"]["SCAF"] = ["COL"]
        result = generate_frame_schedule(config, sources)
        self.assertEqual(result["additional_role_dependencies"]["SCAF"], ["COL"])
        rows = list(csv.DictReader(StringIO(result["programme_csv"])))
        column = next(row for row in rows if row["zone"] == "A" and row["activity_type"] == "COL")
        scaffold = next(row for row in rows if row["zone"] == "A" and row["activity_type"] == "SCAF")
        self.assertGreaterEqual(int(scaffold["start_day"]), int(column["finish_day"]))
        config["additional_role_dependencies"]["COL"] = ["SCST"]
        with self.assertRaisesRegex(InputError, "role order"):
            generate_frame_schedule(config, sources)

    def test_missing_mix_row_is_an_explicit_error(self):
        config, sources = fixture()
        zones = list(csv.DictReader(StringIO(sources["zone_work_schedule_path"].decode())))
        zones[0]["mix_id"] = "MISSING"
        sources["zone_work_schedule_path"] = csv_bytes(zones)
        with self.assertRaisesRegex(InputError, "no row for mix 'MISSING'"):
            generate_frame_schedule(config, sources)

    def test_schedule_uses_project_activity_codes(self):
        config, sources = fixture()
        baseline = list(csv.DictReader(StringIO(generate_frame_schedule(config, sources)["programme_csv"])))
        steps = ("columns", "scaffold", "shoring", "reinforcement", "pour", "strike", "scaffold_strike")
        renamed = {role: f"{role}-X" for role in config["additional_role_dependencies"]}
        config["activity_codes"] = dict(zip(steps, renamed.values()))
        config["additional_role_dependencies"] = {
            renamed[role]: [renamed[item] for item in items]
            for role, items in config["additional_role_dependencies"].items()}
        rows = list(csv.DictReader(StringIO(sources["activity_list_path"].decode())))
        for row in rows:
            row["activity_type"] = renamed[row["activity_type"]]
        sources["activity_list_path"] = csv_bytes(rows)
        result = generate_frame_schedule(config, sources)
        programme = list(csv.DictReader(StringIO(result["programme_csv"])))
        self.assertEqual([{**row, "activity_type": renamed[row["activity_type"]]} for row in baseline], programme)
        self.assertEqual(result["programme_review"]["activity_mismatches"], [])

    def test_candidate_covers_activities_and_checks_shared_resources(self):
        config, sources = fixture()
        original = sources["temporary_works_path"]
        result = generate_frame_schedule(config, sources)
        rows = list(csv.DictReader(StringIO(result["programme_csv"])))
        self.assertEqual(len(rows), 14)
        self.assertEqual(len({r["activity_id"] for r in rows}), 14)
        report = result["programme_review"]
        self.assertTrue(report["resource_inventory_complete"])
        self.assertEqual(report["completion_comparison"], "pass")
        self.assertFalse(report["dependency_violations"])
        self.assertFalse(report["overlapping_zone_lifts"])
        self.assertTrue(all(v == "pass" for day in report["daily_resources"] for v in day["comparisons"].values()))
        self.assertTrue(all(z["strike_comparison"] == "pass" and z["reshore_comparison"] == "pass"
                            for z in report["zone_lifts"]))
        self.assertEqual(sources["temporary_works_path"], original)
        scaffold = next(r for r in rows if r["activity_type"] == "SCAF")
        self.assertEqual(float(scaffold["workspace_volume_cf"]), 20 * 3 * 20)
        occupancy = list(csv.DictReader(StringIO(result["occupancy_report_csv"])))
        for item in occupancy:
            zone_rows = [r for r in rows if r["zone"] == item["zone"] and r["level"] == item["level"]]
            self.assertEqual(int(item["occupied_from_day"]), min(int(r["start_day"]) for r in zone_rows))
            self.assertEqual(int(item["occupied_to_day"]), max(int(r["finish_day"]) for r in zone_rows))
            self.assertEqual(int(item["shored_to_day"]), int(next(r["finish_day"] for r in zone_rows if r["activity_type"] == "STRK")))
            self.assertAlmostEqual(float(item["crane_hours_total"]), sum(float(r["crane_hours"]) for r in zone_rows))
        self.assertEqual(result["status"], "candidate_not_approved")

    def test_no_reshore_uses_full_age(self):
        config, sources = fixture()
        temp = json.loads(sources["temporary_works_path"])
        temp["zone_lifts"]["L2-A"]["reshore"] = {"required": "no"}
        sources["temporary_works_path"] = json.dumps(temp).encode()
        report = generate_frame_schedule(config, sources)["programme_review"]
        zone = next(z for z in report["zone_lifts"] if z["zone_lift"] == "L2-A")
        self.assertEqual(zone["concrete_age_days"], 28)
        self.assertEqual(zone["reshore_comparison"], "not_applicable")

    def test_missing_design_and_unplaceable_work_are_explicit_errors(self):
        config, sources = fixture()
        temp = json.loads(sources["temporary_works_path"])
        temp["zone_lifts"].pop("L2-B")
        sources["temporary_works_path"] = json.dumps(temp).encode()
        with self.assertRaisesRegex(InputError, "exactly the issued zone-lifts"):
            generate_frame_schedule(config, sources)
        config, sources = fixture()
        parameters = list(csv.DictReader(StringIO(sources["parameter_path"].decode())))
        next(p for p in parameters if p["parameter"] == "programme_deadline_days")["value"] = "5"
        sources["parameter_path"] = csv_bytes(parameters)
        with self.assertRaisesRegex(InputError, "does not prove infeasibility"):
            generate_frame_schedule(config, sources)

    def test_harness_dispatch(self):
        config, sources = fixture()

        class FakeSession:
            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config).encode() if path == "input" else sources[path]

            async def write_file(self, path, value):
                self.output = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "generate_frame_schedule", {"input_path": "input", "output_path": "candidate"}))
        self.assertIn("not construction approval", message)
        self.assertEqual(json.loads(session.output)["status"], "candidate_not_approved")


if __name__ == "__main__":
    unittest.main()
