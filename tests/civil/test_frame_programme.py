"""Tests for source-backed frame programme review."""

import asyncio
import csv
from io import StringIO
import json
import unittest

import yaml

from engineering.civil.construction_planning.frame_programme import SOURCE_KEYS, check_frame_programme
from engineering.common.validation import InputError
from harness import Agent


def csv_bytes(rows):
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode()


def example():
    issued, programme, zones, cores = [], [], [], []
    roles = ["COL", "SCAF", "SHOR", "RBAR", "POUR", "STRK", "SCST"]
    timings = [(0, 1), (0, 1), (1, 3), (3, 4), (4, 5), (12, 13), (13, 14)]
    dependencies = [[], [], ["COL", "SCAF"], ["SHOR"], ["RBAR"], ["POUR"], ["STRK"]]
    temps = {}
    for zone in ("A", "B"):
        zone_lift = "L2-" + zone
        zones.append({"zone_lift": zone_lift, "zone": zone, "level": "L2", "area_sf": 1000,
                      "face_length_ft": 20, "mix_id": "M", "laydown_units": 5})
        cores.append({"zone_id": zone, "stair_core": "yes"})
        temps[zone_lift] = {"reshore": {"required": "yes", "install_day": 12, "remove_day": 33}}
        for role, (start, finish), deps in zip(roles, timings, dependencies):
            ident = zone_lift + "." + role
            predecessors = ";".join(zone_lift + "." + d for d in deps)
            crane = 6 if role == "COL" else 0
            issued.append({"activity_id": ident, "zone_lift": zone_lift, "zone": zone, "level": "L2",
                           "activity_type": role, "duration_days": finish - start, "crane_hours": crane,
                           "predecessors": predecessors})
            programme.append({"activity_id": ident, "zone": zone, "level": "L2", "activity_type": role,
                              "predecessors": predecessors, "duration_days": finish - start, "start_day": start,
                              "finish_day": finish, "crew": "test", "crane_hours": crane, "workspace_volume_cf": 1000})
    parameters = {
        "programme_deadline_days": 40, "crane_shift_hours": 10, "crew_cap": 8,
        "shoring_stock_sf": 1800, "scaffold_stock_ft": 35, "reshore_stock_fraction": 0.25,
        "laydown_capacity_units": 6, "egress_cores_shored_max": 1,
    }
    sources = {
        "activity_list_path": csv_bytes(issued), "zone_work_schedule_path": csv_bytes(zones),
        "zone_schedule_path": csv_bytes(cores),
        "mix_schedule_path": csv_bytes([{"mix_id": "M", "strike_days": 7, "full_strength_days": 28}]),
        "parameter_path": csv_bytes([{"parameter": k, "value": v, "unit": "synthetic", "clause": "test"}
                                     for k, v in parameters.items()]),
        "programme_path": csv_bytes(programme),
        "temporary_works_path": json.dumps({"zone_lifts": temps}).encode(),
    }
    return {"evidence": "synthetic test", **{key: key for key in SOURCE_KEYS}}, sources, programme, temps


class FrameProgrammeTests(unittest.TestCase):
    def test_missing_one_mix_row_preserves_other_zone_and_resource_checks(self):
        config, sources, _, _ = example()
        zones = list(csv.DictReader(sources["zone_work_schedule_path"].decode().splitlines()))
        zones[1]["mix_id"] = "MISSING"
        sources["zone_work_schedule_path"] = csv_bytes(zones)

        report = check_frame_programme(config, sources)
        by_id = {item["zone_lift"]: item for item in report["zone_lifts"]}
        self.assertEqual(by_id["L2-A"]["strike_comparison"], "pass")
        self.assertEqual(by_id["L2-B"]["comparison"], "inconclusive")
        self.assertEqual(by_id["L2-B"]["strike_comparison"], "inconclusive")
        self.assertEqual(by_id["L2-B"]["reshore_comparison"], "inconclusive")
        self.assertIsNone(by_id["L2-B"]["required_age_days"])
        self.assertIn("mix schedule", " ".join(by_id["L2-B"]["missing_inputs"]))
        self.assertIn("mix schedule", " ".join(report["missing_inputs"]))
        self.assertTrue(report["resource_inventory_complete"])
        self.assertEqual(report["completion_comparison"], "inconclusive")
        self.assertEqual(report["daily_resources"][0]["comparisons"]["crane"], "fail")

    def test_invalid_present_mix_values_remain_errors(self):
        config, sources, _, _ = example()
        mixes = list(csv.DictReader(sources["mix_schedule_path"].decode().splitlines()))
        mixes[0]["strike_days"] = "invalid"
        sources["mix_schedule_path"] = csv_bytes(mixes)
        with self.assertRaises(InputError):
            check_frame_programme(config, sources)

    def test_project_activity_codes_give_the_same_review(self):
        config, sources, _, _ = example()
        baseline = check_frame_programme(config, sources)
        names = {"columns": "COL", "scaffold": "SCAF", "shoring": "SHOR", "reinforcement": "RBAR",
                 "pour": "POUR", "strike": "STRK", "scaffold_strike": "SCST"}
        codes = {step: f"T{index}" for index, step in enumerate(names)}
        for key in ("activity_list_path", "programme_path"):
            rows = list(csv.DictReader(sources[key].decode().splitlines()))
            for row in rows:
                row["activity_type"] = next(codes[step] for step, role in names.items() if role == row["activity_type"])
            sources[key] = csv_bytes(rows)
        with self.assertRaisesRegex(InputError, "activity_codes"):
            check_frame_programme(config, sources)
        config["activity_codes"] = codes
        report = check_frame_programme(config, sources)
        self.assertEqual(report["activity_mismatches"], [])
        for key in ("daily_resources", "zone_lifts", "completion_comparison"):
            self.assertEqual(report[key], baseline[key])

    def test_detects_daily_shared_limits_and_correct_strike_age(self):
        config, sources, _, _ = example()
        result = check_frame_programme(config, sources)
        self.assertTrue(result["resource_inventory_complete"])
        self.assertEqual(result["daily_resources"][0]["crane_hours"], 12)
        self.assertEqual(result["daily_resources"][0]["comparisons"]["crane"], "fail")
        day = result["daily_resources"][1]
        self.assertEqual(day["comparisons"]["shoring"], "fail")
        self.assertEqual(day["comparisons"]["scaffold"], "fail")
        self.assertEqual(day["comparisons"]["laydown"], "fail")
        self.assertEqual(day["comparisons"]["egress"], "fail")
        self.assertEqual(result["daily_resources"][12]["shoring_sf"], 2500)
        self.assertEqual(result["daily_resources"][13]["shoring_sf"], 500)
        self.assertEqual(result["daily_resources"][13]["comparisons"]["egress"], "fail")
        self.assertEqual(result["zone_lifts"][0]["concrete_age_days"], 7)
        self.assertEqual(result["zone_lifts"][0]["strike_comparison"], "pass")
        self.assertEqual(result["last_included_work_finish_day"], 33)

    def test_incomplete_or_inconsistent_schedule_never_passes_resources(self):
        config, sources, programme, _ = example()
        programme.pop()
        sources["programme_path"] = csv_bytes(programme)
        report = check_frame_programme(config, sources)
        self.assertEqual(report["missing_activity_ids"], ["L2-B.SCST"])
        self.assertFalse(report["resource_inventory_complete"])
        self.assertEqual(report["completion_comparison"], "inconclusive")
        self.assertEqual(report["daily_resources"][0]["comparisons"]["crane"], "inconclusive")
        config, sources, programme, _ = example()
        row = next(r for r in programme if r["activity_id"] == "L2-A.SHOR")
        row["start_day"], row["finish_day"] = 0, 2
        sources["programme_path"] = csv_bytes(programme)
        report = check_frame_programme(config, sources)
        self.assertTrue(report["dependency_violations"])
        self.assertFalse(report["resource_inventory_complete"])

    def test_early_strike_reshoring_and_dependency_declaration(self):
        config, sources, programme, temps = example()
        row = next(r for r in programme if r["activity_id"] == "L2-A.STRK")
        row["start_day"], row["finish_day"], row["predecessors"] = 11, 12, ""
        temps["L2-A"]["reshore"]["install_day"] = 12
        temps["L2-A"]["reshore"]["remove_day"] = 32
        sources["programme_path"] = csv_bytes(programme)
        sources["temporary_works_path"] = json.dumps({"zone_lifts": temps}).encode()
        result = check_frame_programme(config, sources)
        self.assertEqual(result["zone_lifts"][0]["strike_comparison"], "fail")
        self.assertEqual(result["zone_lifts"][0]["reshore_comparison"], "fail")
        self.assertTrue(any(x["field"] == "predecessors" for x in result["activity_mismatches"]))

    def test_no_reshore_requires_full_strength_and_invalid_rows_fail(self):
        config, sources, _, temps = example()
        temps["L2-A"]["reshore"] = {"required": "no"}
        sources["temporary_works_path"] = json.dumps({"zone_lifts": temps}).encode()
        self.assertEqual(check_frame_programme(config, sources)["zone_lifts"][0]["required_age_days"], 28)
        sources["programme_path"] = b"activity_id,activity_id\nx,x\n"
        with self.assertRaisesRegex(InputError, "unique column"):
            check_frame_programme(config, sources)

    def test_harness_reads_sources_and_writes_report(self):
        config, sources, _, _ = example()

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config).encode() if path == "input.yaml" else sources[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_frame_programme", {"input_path": "input.yaml", "output_path": "report.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["report.json"])["daily_resources"][0]["comparisons"]["crane"], "fail")


if __name__ == "__main__":
    unittest.main()
