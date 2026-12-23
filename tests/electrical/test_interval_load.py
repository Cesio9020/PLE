"""Focused tests for interval selection, completeness and review evidence."""

import asyncio
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook
import yaml

from engineering.common.validation import InputError
from engineering.electrical.interconnection.interval_load import check_interval_load, check_interval_load_workbook
from harness import Agent


def sample_config():
    return {
        "csv_path": "readings.csv",
        "source_evidence": "meter workbook, sheet 1",
        "criteria_evidence": "procedure, section 4",
        "period_start": "2025-01-01T00:00:00",
        "period_end_exclusive": "2025-01-02T00:00:00",
        "cadence_minutes": 60,
        "window_start": "10:00",
        "window_end": "16:00",
        "window_end_inclusive": False,
        "capacity_kw": 500,
        "capacity_evidence": "application, page 1",
        "exclusions": [],
        "exclusions_confirmed": True,
        "exclusions_review_evidence": "reviewed event log",
    }


def sample_csv():
    start = datetime(2025, 1, 1)
    rows = ["timestamp,load_kw"]
    for hour in range(24):
        load = 100 if hour == 3 else 800 if hour == 11 else 300 if hour == 16 else 1000
        rows.append(f"{(start + timedelta(hours=hour)).isoformat()},{load}")
    return "\n".join(rows) + "\n"


def sample_workbook_config():
    config = sample_config()
    del config["csv_path"]
    config.update({
        "xlsx_path": "readings.xlsx",
        "sheet_name": "Intervals",
        "timestamp_column": "B",
        "load_column": "D",
        "first_data_row": 3,
        "last_data_row": 26,
    })
    return config


def sample_workbook(changes=None):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Intervals"
    sheet["B2"] = "interval start"
    sheet["D2"] = "load kW"
    start = datetime(2025, 1, 1)
    for hour in range(24):
        sheet.cell(hour + 3, 2, start + timedelta(hours=hour))
        load = 100 if hour == 3 else 800 if hour == 11 else 300 if hour == 16 else 1000
        sheet.cell(hour + 3, 4, load)
    for cell, value in (changes or {}).items():
        sheet[cell] = value
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


class IntervalLoadTests(unittest.TestCase):
    def test_selects_daytime_and_explicit_endpoint(self):
        config = sample_config()
        report = check_interval_load(config, sample_csv())
        self.assertEqual(report["comparison"], "pass")
        self.assertEqual(report["minimum_load_kw"], 800)
        self.assertEqual(report["minimum_timestamp"], "2025-01-01T11:00:00")
        self.assertEqual(report["selected_interval_count"], 6)
        config["window_end_inclusive"] = True
        report = check_interval_load(config, sample_csv())
        self.assertEqual(report["comparison"], "fail")
        self.assertEqual(report["minimum_load_kw"], 300)
        self.assertEqual(report["selected_interval_count"], 7)

    def test_exclusion_and_missing_data(self):
        config = sample_config()
        csv_text = sample_csv().replace("2025-01-01T11:00:00,800\n", "")
        self.assertEqual(check_interval_load(config, csv_text)["comparison"], "inconclusive")
        config["exclusions"] = [{
            "start": "2025-01-01T11:00:00",
            "end_exclusive": "2025-01-01T12:00:00",
            "reason": "documented switching",
            "evidence": "event log row 1",
        }]
        report = check_interval_load(config, csv_text)
        self.assertEqual(report["comparison"], "pass")
        self.assertEqual(report["excluded_interval_count"], 1)
        self.assertEqual(report["minimum_load_kw"], 1000)
        config["exclusions_confirmed"] = False
        self.assertEqual(check_interval_load(config, csv_text)["comparison"], "inconclusive")

    def test_missing_capacity_preserves_observed_minimum(self):
        config = sample_config()
        del config["capacity_kw"]
        config["capacity_evidence"] = None
        report = check_interval_load(config, sample_csv())
        self.assertEqual(report["minimum_load_kw"], 800)
        self.assertTrue(report["minimum_complete"])
        self.assertIsNone(report["capacity_kw"])
        self.assertEqual(report["missing_inputs"], ["capacity_kw", "capacity_evidence"])
        self.assertEqual(report["comparison"], "inconclusive")
        config["capacity_kw"] = 500
        self.assertEqual(check_interval_load(config, sample_csv())["comparison"], "inconclusive")
        config["capacity_evidence"] = "application"
        self.assertEqual(check_interval_load(config, sample_csv())["comparison"], "pass")
        config["capacity_kw"] = -1
        with self.assertRaises(InputError):
            check_interval_load(config, sample_csv())

    def test_missing_review_inputs_preserve_observations_without_comparison(self):
        config = sample_config()
        del config["exclusions_confirmed"]
        config["exclusions_review_evidence"] = None
        del config["criteria_evidence"]
        report = check_interval_load(config, sample_csv())
        self.assertEqual(report["minimum_load_kw"], 800)
        self.assertEqual(report["selected_interval_count"], 6)
        self.assertFalse(report["minimum_complete"])
        self.assertEqual(report["comparison"], "inconclusive")
        self.assertEqual(report["missing_inputs"], [
            "criteria_evidence", "exclusions_confirmed", "exclusions_review_evidence",
        ])
        config["criteria_evidence"] = "procedure"
        config["exclusions_confirmed"] = True
        config["capacity_kw"] = 900
        self.assertEqual(check_interval_load(config, sample_csv())["comparison"], "inconclusive")
        config["exclusions_review_evidence"] = "review"
        self.assertEqual(check_interval_load(config, sample_csv())["comparison"], "fail")
        config["source_evidence"] = None
        report = check_interval_load(config, sample_csv())
        self.assertEqual(report["comparison"], "inconclusive")
        self.assertFalse(report["minimum_complete"])
        config["source_evidence"] = ""
        with self.assertRaises(InputError):
            check_interval_load(config, sample_csv())
        config["source_evidence"] = "source"
        config["exclusions_confirmed"] = "yes"
        with self.assertRaises(InputError):
            check_interval_load(config, sample_csv())

    def test_known_failure_survives_missing_intervals_but_not_unconfirmed_exclusions(self):
        config = sample_config()
        config["capacity_kw"] = 900
        csv_text = sample_csv().replace("2025-01-01T10:00:00,1000\n", "")
        report = check_interval_load(config, csv_text)
        self.assertEqual(report["minimum_load_kw"], 800)
        self.assertFalse(report["minimum_complete"])
        self.assertEqual(report["comparison"], "fail")
        config["capacity_kw"] = 500
        self.assertEqual(check_interval_load(config, csv_text)["comparison"], "inconclusive")
        config["capacity_kw"] = 900
        config["exclusions_confirmed"] = False
        self.assertEqual(check_interval_load(config, csv_text)["comparison"], "inconclusive")

    def test_empty_window_and_invalid_series(self):
        config = sample_config()
        config["window_start"], config["window_end"] = "10:01", "10:59"
        self.assertEqual(check_interval_load(config, sample_csv())["comparison"], "inconclusive")
        config = sample_config()
        with self.assertRaisesRegex(InputError, "duplicates"):
            check_interval_load(config, sample_csv() + "2025-01-01T11:00:00,800\n")
        with self.assertRaisesRegex(InputError, "finite"):
            check_interval_load(config, sample_csv().replace("11:00:00,800", "11:00:00,nan"))
        with self.assertRaisesRegex(InputError, "off cadence"):
            check_interval_load(config, sample_csv().replace("11:00:00,800", "11:15:00,800"))

    def test_harness_dispatch_writes_report(self):
        class FakeSession:
            def __init__(self):
                self.workdir = "/filesystem"
                self.files = {
                    "config.yaml": yaml.safe_dump(sample_config()).encode(),
                    "readings.csv": sample_csv().encode(),
                }
                self.writes = {}

            async def log(self, _text):
                pass

            async def exec(self, _command, _timeout):
                return {"exit_code": 0, "output": "distinct\n", "timed_out": False}

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "check_interval_load",
            {"input_path": "config.yaml", "output_path": "report.json"},
        ))
        self.assertIn("Comparison: pass", result)
        self.assertEqual(json.loads(session.writes["report.json"])["minimum_load_kw"], 800)
        config = sample_config()
        del config["exclusions_review_evidence"]
        session.files["config.yaml"] = yaml.safe_dump(config).encode()
        result = asyncio.run(Agent(session).run_tool(
            "check_interval_load",
            {"input_path": "config.yaml", "output_path": "partial.json"},
        ))
        self.assertIn("Comparison: inconclusive", result)
        self.assertEqual(json.loads(session.writes["partial.json"])["minimum_load_kw"], 800)

    def test_harness_rejects_output_aliases_of_configuration_and_source(self):
        class FileSession:
            def __init__(self, workdir):
                self.workdir = workdir
                self.writes = []
                self.fail_check = False

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return Path(path).read_bytes()

            async def write_file(self, path, data):
                self.writes.append(path)
                content = data.encode() if isinstance(data, str) else data
                Path(path).write_bytes(content)
                return len(content)

            async def exec(self, command, timeout):
                if self.fail_check:
                    return {"exit_code": 1, "output": "permission denied", "timed_out": False}
                process = await asyncio.create_subprocess_shell(
                    command, cwd=self.workdir, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
                return {"exit_code": process.returncode,
                        "output": (stdout + stderr).decode(), "timed_out": False}

        for extension in ("csv", "xlsx"):
            with self.subTest(source_type=extension), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "sub").mkdir()
                source = root / f"meter $readings.{extension}"
                original_source = sample_csv().encode() if extension == "csv" else sample_workbook()
                source.write_bytes(original_source)
                config = sample_config() if extension == "csv" else sample_workbook_config()
                config[f"{extension}_path"] = str(source)
                config_path = root / "config.yaml"
                original_config = yaml.safe_dump(config).encode()
                config_path.write_bytes(original_config)
                symbolic = root / "symbolic"
                symbolic.symlink_to(source)
                hardlink = root / "hardlink"
                os.link(source, hardlink)
                config_link = root / "config-link"
                config_link.symlink_to(config_path)
                session = FileSession(str(root))
                for output in (config_path, root / "sub" / ".." / "config.yaml",
                               config_link, source, symbolic, hardlink):
                    with self.subTest(output=output):
                        result = asyncio.run(Agent(session).run_tool(
                            "check_interval_load",
                            {"input_path": str(config_path), "output_path": str(output)},
                        ))
                        self.assertIn("output_path must differ", result)
                        self.assertEqual(session.writes, [])
                        self.assertEqual(config_path.read_bytes(), original_config)
                        self.assertEqual(source.read_bytes(), original_source)

                report_path = root / "report.json"
                report_path.write_text("old report")
                session.fail_check = True
                result = asyncio.run(Agent(session).run_tool(
                    "check_interval_load",
                    {"input_path": str(config_path), "output_path": str(report_path)},
                ))
                self.assertIn("could not check output_path against inputs: permission denied", result)
                self.assertEqual(session.writes, [])
                self.assertEqual(report_path.read_text(), "old report")

                session.fail_check = False
                result = asyncio.run(Agent(session).run_tool(
                    "check_interval_load",
                    {"input_path": str(config_path), "output_path": str(report_path)},
                ))
                self.assertIn("Comparison: pass", result)
                self.assertEqual(json.loads(report_path.read_text())["minimum_load_kw"], 800)
                self.assertEqual(config_path.read_bytes(), original_config)
                self.assertEqual(source.read_bytes(), original_source)
                new_report = root / "new report.json"
                result = asyncio.run(Agent(session).run_tool(
                    "check_interval_load",
                    {"input_path": str(config_path), "output_path": str(new_report)},
                ))
                self.assertIn("Comparison: pass", result)
                self.assertEqual(json.loads(new_report.read_text())["minimum_load_kw"], 800)

    def test_workbook_matches_csv_and_reports_cells(self):
        report = check_interval_load_workbook(sample_workbook_config(), sample_workbook())
        csv_report = check_interval_load(sample_config(), sample_csv())
        for key in ("comparison", "minimum_load_kw", "minimum_timestamp", "selected_interval_count"):
            self.assertEqual(report[key], csv_report[key])
        self.assertEqual(report["workbook"]["sheet_name"], "Intervals")
        self.assertEqual(report["minimum_timestamp_cell"], "B14")
        self.assertEqual(report["minimum_load_cell"], "D14")
        self.assertNotIn("csv_path", report)
        config = sample_workbook_config()
        config["capacity_kw"] = None
        report = check_interval_load_workbook(config, sample_workbook())
        self.assertEqual(report["comparison"], "inconclusive")
        self.assertEqual(report["missing_inputs"], ["capacity_kw"])
        self.assertEqual(report["minimum_load_cell"], "D14")
        config["capacity_kw"] = 500
        config["criteria_evidence"] = None
        report = check_interval_load_workbook(config, sample_workbook())
        self.assertEqual(report["missing_inputs"], ["criteria_evidence"])
        self.assertFalse(report["minimum_complete"])
        self.assertEqual(report["minimum_load_cell"], "D14")

    def test_workbook_rejects_bad_selection_and_unverified_values(self):
        config = sample_workbook_config()
        with self.assertRaisesRegex(InputError, "could not read XLSX workbook"):
            check_interval_load_workbook(config, b"not an xlsx file")
        config["sheet_name"] = "Missing"
        with self.assertRaisesRegex(InputError, "not found"):
            check_interval_load_workbook(config, sample_workbook())
        config = sample_workbook_config()
        config["load_column"] = "B"
        with self.assertRaisesRegex(InputError, "must differ"):
            check_interval_load_workbook(config, sample_workbook())
        config = sample_workbook_config()
        with self.assertRaisesRegex(InputError, "row 14 load must be numeric"):
            check_interval_load_workbook(config, sample_workbook({"D14": None}))
        with self.assertRaisesRegex(InputError, "row 14 contains a formula"):
            check_interval_load_workbook(config, sample_workbook({"D14": "=400+400"}))
        with self.assertRaisesRegex(InputError, "duplicates"):
            check_interval_load_workbook(config, sample_workbook({"B14": datetime(2025, 1, 1, 10)}))
        config["last_data_row"] = 27
        with self.assertRaisesRegex(InputError, "reported row count"):
            check_interval_load_workbook(config, sample_workbook())
        config["last_data_row"] = 25
        report = check_interval_load_workbook(config, sample_workbook())
        self.assertEqual(report["comparison"], "inconclusive")
        self.assertEqual(report["missing_nonexcluded_interval_count"], 1)

    def test_workbook_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.workdir = "/filesystem"
                self.files = {
                    "config.yaml": yaml.safe_dump(sample_workbook_config()).encode(),
                    "readings.xlsx": sample_workbook(),
                }
                self.writes = {}

            async def log(self, _text):
                pass

            async def exec(self, _command, _timeout):
                return {"exit_code": 0, "output": "distinct\n", "timed_out": False}

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "check_interval_load",
            {"input_path": "config.yaml", "output_path": "report.json"},
        ))
        self.assertIn("Comparison: pass", result)
        report = json.loads(session.writes["report.json"])
        self.assertEqual(report["minimum_load_cell"], "D14")


if __name__ == "__main__":
    unittest.main()
