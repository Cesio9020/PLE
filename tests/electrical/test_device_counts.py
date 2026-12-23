"""Tests for explicitly reviewed device observations."""

import asyncio
import io
import json
import unittest
import zipfile

import yaml

from engineering.common.validation import InputError
from engineering.electrical.device_takeoff.device_counts import aggregate_device_observations
from harness import Agent


def example():
    return {
        "evidence": "synthetic drawing review",
        "legend": [
            {"type_mark": "R1", "description": "duplex", "evidence": "synthetic legend"},
            {"type_mark": "R2", "description": "quad", "evidence": "synthetic legend"},
        ],
        "observations": [
            {"id": "a", "sheet": "E-1", "grid_bay": "A1", "type_mark": "R1",
             "condition": "DRY-STUD", "count": 2, "disposition": "counted", "evidence": "plan"},
            {"id": "b", "sheet": "E-1", "grid_bay": "A1", "type_mark": "R1",
             "condition": "DRY-STUD", "count": 3, "disposition": "counted", "evidence": "keyed note"},
            {"id": "c", "sheet": "E-2", "grid_bay": "A1", "type_mark": "R1",
             "condition": None, "count": 2, "disposition": "reference", "evidence": "match line"},
            {"id": "d", "sheet": "E-1", "grid_bay": "A1", "type_mark": "R1",
             "condition": None, "count": 1, "disposition": "deleted", "evidence": "addendum"},
            {"id": "e", "sheet": "E-1", "grid_bay": "B1", "type_mark": None,
             "condition": None, "count": 1, "disposition": "unresolved", "evidence": "plan",
             "symbol_description": "unrecognized triangle"},
        ],
    }


def takeoff_zip(rows, locations=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("takeoff.csv", "type_mark,description,quantity\n" + rows)
        if locations is not None:
            archive.writestr("locations.csv", locations)
    return buffer.getvalue()


LOCATION_HEADER = "sheet,type_mark,grid_bay,condition,count\n"


class DeviceObservationTests(unittest.TestCase):
    def test_missing_count_keeps_known_subtotals_and_scoped_reconciliation(self):
        data = example()
        del data["observations"][1]["count"]
        data["observations"].pop()
        data["takeoff_reconciliation"] = {
            "archive_path": "out.zip",
            "checks": [{"type_mark": "R1", "mode": "minimum"}],
            "location_checks": [{"type_mark": "R1", "sheet": "E-1", "mode": "exact"},
                                {"type_mark": "R1", "sheet": "E-2", "mode": "exact"}],
        }
        source = takeoff_zip("R1,duplex,5\n", LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,5\n")
        report = aggregate_device_observations(data, source)
        self.assertIn("observations[1].count", report["missing_inputs"])
        self.assertIsNone(report["takeoff_rows"][0]["quantity"])
        self.assertEqual(report["takeoff_rows"][0]["known_quantity"], 2)
        self.assertIsNone(report["location_rows"][0]["count"])
        self.assertEqual(report["location_rows"][0]["known_count"], 2)
        self.assertIsNone(report["condition_totals"][0]["count"])
        rec = report["takeoff_reconciliation"]
        self.assertEqual(rec["checks"][0]["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(rec["checks"][0]["known_reviewed_count"], 2)
        self.assertEqual([x["comparison"] for x in rec["location_checks"]],
                         ["inconclusive_missing_inputs", "matches_reviewed_count"])
        self.assertEqual(rec["inconclusive_count"], 2)
        source = takeoff_zip("R1,duplex,1\n", LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,1\n")
        rec = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        self.assertEqual(rec["checks"][0]["comparison"], "below_reviewed_minimum")
        self.assertEqual(rec["location_checks"][0]["comparison"], "differs_from_reviewed_count")
        data["observations"][1]["count"] = 3
        self.assertEqual(aggregate_device_observations(data, source)["takeoff_rows"][0]["quantity"], 5)
        data["observations"][1]["count"] = -1
        with self.assertRaises(InputError):
            aggregate_device_observations(data, source)

    def test_unresolved_unknown_count_does_not_hide_minimum_or_claim_exact(self):
        data = example()
        data["observations"][-1]["count"] = None
        data["takeoff_reconciliation"] = {
            "archive_path": "out.zip", "checks": [{"type_mark": "R1", "mode": "minimum"}],
            "location_checks": [{"type_mark": "R1", "sheet": "E-1", "mode": "exact"},
                                {"type_mark": "R1", "sheet": "E-2", "mode": "exact"}],
        }
        source = takeoff_zip("R1,duplex,5\n", LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,5\n")
        report = aggregate_device_observations(data, source)
        self.assertIsNone(report["unresolved_symbols"][0]["count"])
        rec = report["takeoff_reconciliation"]
        self.assertEqual(rec["checks"][0]["comparison"], "at_least_reviewed_count")
        self.assertIsNone(rec["checks"][0]["unresolved_count_in_scope"])
        self.assertEqual([x["comparison"] for x in rec["location_checks"]],
                         ["inconclusive_missing_inputs", "matches_reviewed_count"])

    def test_missing_count_only_affects_relevant_mark_and_condition(self):
        data = example()
        data["observations"].pop()
        data["observations"][0]["count"] = None
        data["observations"].append({
            "id": "f", "sheet": "E-2", "grid_bay": "B1", "type_mark": "R2",
            "condition": "DAMP", "count": 4, "disposition": "counted", "evidence": "plan",
        })
        data["observations"][2]["count"] = None
        data["takeoff_reconciliation"] = {
            "archive_path": "out.zip", "checks": [{"type_mark": "R2", "mode": "exact"}],
            "location_checks": [{"type_mark": "R1", "condition": "DRY-STUD", "mode": "minimum"},
                                {"type_mark": "R2", "condition": "DAMP", "mode": "exact"}],
        }
        source = takeoff_zip("R2,quad,4\n", LOCATION_HEADER + "E-2,R2,B1,DAMP,4\n")
        report = aggregate_device_observations(data, source)
        self.assertEqual(report["takeoff_rows"][1]["quantity"], 4)
        self.assertEqual(report["condition_totals"][1]["count"], 4)
        self.assertIn("observations[2].count", report["missing_inputs"])
        rec = report["takeoff_reconciliation"]
        self.assertEqual(rec["checks"][0]["comparison"], "matches_reviewed_count")
        self.assertEqual([row["comparison"] for row in rec["location_checks"]],
                         ["below_reviewed_minimum", "matches_reviewed_count"])

    def test_aggregate_zero_marks_exclusions_and_unknown_symbols(self):
        result = aggregate_device_observations(example())
        self.assertEqual([row["quantity"] for row in result["takeoff_rows"]], [5, 0])
        self.assertEqual(result["location_rows"], [{
            "sheet": "E-1", "type_mark": "R1", "grid_bay": "A1",
            "condition": "DRY-STUD", "count": 5,
        }])
        self.assertEqual(len(result["excluded_observations"]), 2)
        self.assertEqual(result["unresolved_symbols"][0]["grid_bay"], "B1")
        self.assertEqual(result["condition_totals"][0]["count"], 5)

    def test_unknown_type_and_duplicate_observation_are_rejected(self):
        data = example()
        data["observations"][0]["type_mark"] = "UNKNOWN"
        with self.assertRaisesRegex(InputError, "not in the supplied legend"):
            aggregate_device_observations(data)
        data = example()
        data["observations"][1]["id"] = "a"
        with self.assertRaisesRegex(InputError, "duplicates another observation"):
            aggregate_device_observations(data)

    def test_unresolved_symbol_cannot_be_credited_to_a_mark(self):
        data = example()
        data["observations"][-1]["type_mark"] = "R1"
        with self.assertRaisesRegex(InputError, "must not have a type mark"):
            aggregate_device_observations(data)

    def test_selected_marks_reconcile_against_final_takeoff(self):
        data = example()
        data["takeoff_reconciliation"] = {
            "archive_path": "output/submission.zip",
            "checks": [{"type_mark": "R1", "mode": "minimum"},
                       {"type_mark": "R2", "mode": "exact"}],
        }
        source = takeoff_zip("R1,duplex,4\n")
        result = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        self.assertEqual([x["comparison"] for x in result["checks"]],
                         ["below_reviewed_minimum", "inconclusive_unresolved_symbols"])
        self.assertEqual(result["checks"][0]["reviewed_count"], 5)
        self.assertEqual(result["checks"][1]["reported_count"], 0)
        source = takeoff_zip("R1,duplex,6\nR2,quad,1\n")
        result = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        self.assertEqual([x["comparison"] for x in result["checks"]],
                         ["at_least_reviewed_count", "inconclusive_unresolved_symbols"])
        data["takeoff_reconciliation"]["checks"][0]["mode"] = "exact"
        result = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        self.assertEqual(result["checks"][0]["comparison"], "inconclusive_unresolved_symbols")
        data["observations"].pop()
        result = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        self.assertEqual([x["comparison"] for x in result["checks"]],
                         ["differs_from_reviewed_count", "differs_from_reviewed_count"])

    def test_exact_checks_account_for_unresolved_symbols_in_scope(self):
        data = example()
        data["takeoff_reconciliation"] = {
            "archive_path": "output/submission.zip",
            "checks": [{"type_mark": "R1", "mode": "exact"}],
            "location_checks": [
                {"type_mark": "R1", "sheet": "E-1", "mode": "exact"},
                {"type_mark": "R1", "sheet": "E-2", "mode": "exact"},
                {"type_mark": "R1", "condition": "DRY-STUD", "mode": "exact"},
            ],
        }
        source = takeoff_zip("R1,duplex,5\n", LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,5\n")
        result = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        self.assertEqual(result["checks"][0]["comparison"], "inconclusive_unresolved_symbols")
        self.assertEqual([row["comparison"] for row in result["location_checks"]], [
            "inconclusive_unresolved_symbols", "matches_reviewed_count", "inconclusive_unresolved_symbols",
        ])
        self.assertEqual([row["unresolved_count_in_scope"] for row in result["location_checks"]], [1, 0, 1])
        self.assertEqual(result["issue_count"], 0)
        self.assertEqual(result["inconclusive_count"], 3)
        source = takeoff_zip("R1,duplex,4\n", LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,4\n")
        result = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        self.assertEqual(result["checks"][0]["comparison"], "differs_from_reviewed_count")
        self.assertEqual(result["location_checks"][0]["comparison"], "differs_from_reviewed_count")
        self.assertEqual(result["issue_count"], 3)
        self.assertEqual(result["inconclusive_count"], 0)

    def test_reconciliation_rejects_ambiguous_or_malformed_takeoff(self):
        data = example()
        data["takeoff_reconciliation"] = {
            "archive_path": "output/submission.zip",
            "checks": [{"type_mark": "R1", "mode": "minimum"}],
        }
        for rows in ("R1,duplex,2\nR1,duplex,3\n", "R1,duplex,-1\n", "R1,duplex,1.5\n"):
            with self.subTest(rows=rows), self.assertRaises(InputError):
                aggregate_device_observations(data, takeoff_zip(rows))
        with self.assertRaises(InputError):
            aggregate_device_observations(data, b"not a zip")
        data["takeoff_reconciliation"]["checks"][0]["type_mark"] = "unknown"
        with self.assertRaisesRegex(InputError, "not in the supplied legend"):
            aggregate_device_observations(data, takeoff_zip(""))

    def test_selected_location_groups_reconcile_across_bays_sheets_and_conditions(self):
        data = example()
        data["observations"].append({
            "id": "f", "sheet": "E-2", "grid_bay": "B1", "type_mark": "R1",
            "condition": "DAMP", "count": 1, "disposition": "counted", "evidence": "plan",
        })
        data["takeoff_reconciliation"] = {
            "archive_path": "output/submission.zip", "checks": [],
            "location_checks": [
                {"type_mark": "R1", "sheet": "E-1", "mode": "minimum"},
                {"type_mark": "R1", "condition": "DRY-STUD", "mode": "exact"},
                {"type_mark": "R1", "sheet": "E-2", "mode": "minimum"},
                {"type_mark": "R2", "condition": "DAMP", "mode": "exact"},
            ],
        }
        source = takeoff_zip("R1,duplex,6\n", LOCATION_HEADER +
                             "E-1,R1,A1,DRY-STUD,2\nE-1,R1,B1,DRY-STUD,2\n"
                             "E-1,R1,B1,DAMP,1\nE-2,R1,B1,DRY-STUD,2\n"
                             "E-2,R2,B1,DAMP,0\n")
        result = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        rows = result["location_checks"]
        self.assertEqual([row["comparison"] for row in rows], [
            "at_least_reviewed_count", "inconclusive_unresolved_symbols",
            "at_least_reviewed_count", "inconclusive_unresolved_symbols",
        ])
        self.assertTrue(rows[3]["row_present"])
        self.assertEqual(result["issue_count"], 0)
        data["takeoff_reconciliation"]["location_checks"][0]["sheet"] = "E-1.png"
        data["observations"][0]["sheet"] = "E-1.png"
        result = aggregate_device_observations(data, source)["takeoff_reconciliation"]
        self.assertEqual(result["location_checks"][0]["comparison"], "below_reviewed_minimum")
        self.assertFalse(result["location_checks"][0]["row_present"])
        self.assertEqual(result["issue_count"], 1)

    def test_location_reconciliation_rejects_bad_rows_and_checks(self):
        data = example()
        data["takeoff_reconciliation"] = {
            "archive_path": "output/submission.zip", "checks": [],
            "location_checks": [{"type_mark": "R1", "sheet": "E-1", "mode": "minimum"}],
        }
        for contents in (
            "wrong,header\n", LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,-1\n",
            LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,1.5\n",
            LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,1\nE-1,R1,A1,DRY-STUD,2\n",
            LOCATION_HEADER + "E-1,R1,A1,DRY-STUD\n",
        ):
            with self.subTest(contents=contents), self.assertRaises(InputError):
                aggregate_device_observations(data, takeoff_zip("", contents))
        with self.assertRaises(InputError):
            aggregate_device_observations(data, takeoff_zip(""))
        check = data["takeoff_reconciliation"]["location_checks"][0]
        check["condition"] = "DRY-STUD"
        with self.assertRaisesRegex(InputError, "exactly one"):
            aggregate_device_observations(data, takeoff_zip("", LOCATION_HEADER))
        del check["condition"]
        data["takeoff_reconciliation"]["location_checks"].append(dict(check))
        with self.assertRaisesRegex(InputError, "duplicates another location check"):
            aggregate_device_observations(data, takeoff_zip("", LOCATION_HEADER))

    def test_harness_dispatch(self):
        class FakeSession:
            workdir = "/project"

            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "aggregate_device_observations", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["takeoff_rows"][0]["quantity"], 5)

    def test_harness_reconciliation_protects_the_archive(self):
        data = example()
        data["takeoff_reconciliation"] = {
            "archive_path": "output/submission.zip",
            "checks": [{"type_mark": "R1", "mode": "minimum"}],
            "location_checks": [{"type_mark": "R1", "sheet": "E-1", "mode": "minimum"}],
        }

        class FakeSession:
            workdir = "/project"

            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return {"in.yaml": yaml.safe_dump(data).encode(),
                        "output/submission.zip": takeoff_zip(
                            "R1,duplex,3\n", LOCATION_HEADER + "E-1,R1,A1,DRY-STUD,1\n")}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool(
            "aggregate_device_observations", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("below_reviewed_minimum", message)
        self.assertEqual(json.loads(session.writes["out.json"])["takeoff_reconciliation"]["issue_count"], 2)
        message = asyncio.run(agent.run_tool(
            "aggregate_device_observations",
            {"input_path": "in.yaml", "output_path": "/project/output/submission.zip"}))
        self.assertIn("output_path must differ", message)


if __name__ == "__main__":
    unittest.main()
