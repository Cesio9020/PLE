"""Tests for equipment-list matching and source selection."""

import asyncio
import io
import json
import unittest

from openpyxl import Workbook
import yaml

from engineering.common.validation import InputError
from engineering.electrical.interconnection.equipment_list import check_equipment_list
from harness import Agent


def workbook_bytes(formula=False):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Inverters"
    sheet.append(["Manufacturer", "Model"])
    sheet.append(["Acme", "INV-100"])
    sheet.append(["Other", "=1+1" if formula else "INV-200"])
    pcs = workbook.create_sheet("PCS")
    pcs.append(["Manufacturer", "Model"])
    pcs.append(["Acme", "PCS-1"])
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def config():
    return {
        "xlsx_path": "catalog.xlsx",
        "edition": "2025-Q2",
        "edition_effective_date": "2025-04-30",
        "review_date": "2025-07-14",
        "current_edition_confirmed": True,
        "edition_evidence": "cover and publication register",
        "catalog_complete": True,
        "catalog_evidence": "reviewed listing tabs",
        "ranges": [
            {"sheet_name": "Inverters", "manufacturer_column": "A", "model_column": "B",
             "first_data_row": 2, "last_data_row": 3},
            {"sheet_name": "PCS", "manufacturer_column": "A", "model_column": "B",
             "first_data_row": 2, "last_data_row": 2},
        ],
        "components": [
            {"site": "Site A", "component": "inverter", "manufacturer": " acme ",
             "model": "inv-100", "evidence": "as-built page 2"},
            {"site": "Site B", "component": "inverter", "manufacturer": "Acme",
             "model": "INV-300", "evidence": "field substitution",
             "previous": {"manufacturer": "Acme", "model": "INV-100",
                          "evidence": "original checklist"}},
            {"site": "Site B", "component": "PCS", "manufacturer": "Acme",
             "model": "PCS-1", "evidence": "equipment inventory"},
        ],
    }


class EquipmentListTests(unittest.TestCase):
    def test_match_absence_and_substitution(self):
        report = check_equipment_list(config(), workbook_bytes())
        first, second, third = report["components"]
        self.assertEqual(first["model_comparison"], "model_found")
        self.assertEqual(first["matching_rows"][0]["model_cell"], "B2")
        self.assertEqual(second["model_comparison"], "model_not_found")
        self.assertTrue(second["identity_changed"])
        self.assertEqual(third["matching_rows"][0]["sheet_name"], "PCS")

    def test_unconfirmed_edition_or_incomplete_catalog(self):
        data = config()
        data["catalog_complete"] = False
        report = check_equipment_list(data, workbook_bytes())
        self.assertEqual(report["components"][0]["model_comparison"], "model_found")
        self.assertEqual(report["components"][1]["model_comparison"], "inconclusive")
        data["current_edition_confirmed"] = False
        report = check_equipment_list(data, workbook_bytes())
        self.assertEqual(report["components"][0]["model_comparison"], "inconclusive")
        self.assertEqual(len(report["components"][0]["matching_rows"]), 1)

    def test_rejects_bad_sources_and_ambiguous_inputs(self):
        with self.assertRaisesRegex(InputError, "formula"):
            check_equipment_list(config(), workbook_bytes(formula=True))
        data = config()
        data["ranges"][0]["last_data_row"] = 4
        with self.assertRaisesRegex(InputError, "reported row count"):
            check_equipment_list(data, workbook_bytes())
        data = config()
        data["edition_effective_date"] = "2026-01-01"
        with self.assertRaisesRegex(InputError, "must not be after"):
            check_equipment_list(data, workbook_bytes())
        data = config()
        data["components"].append(data["components"][0])
        with self.assertRaisesRegex(InputError, "duplicates"):
            check_equipment_list(data, workbook_bytes())

    def test_missing_confirmation_flags_do_not_hide_observed_rows(self):
        data = config()
        del data["current_edition_confirmed"]
        data["catalog_complete"] = None
        report = check_equipment_list(data, workbook_bytes())
        self.assertEqual(report["missing_inputs"], ["catalog_complete", "current_edition_confirmed"])
        self.assertEqual(report["components"][0]["model_comparison"], "inconclusive")
        self.assertEqual(len(report["components"][0]["matching_rows"]), 1)
        data["current_edition_confirmed"] = True
        report = check_equipment_list(data, workbook_bytes())
        self.assertEqual(report["components"][0]["model_comparison"], "model_found")
        self.assertEqual(report["components"][1]["model_comparison"], "inconclusive")
        data["catalog_complete"] = True
        report = check_equipment_list(data, workbook_bytes())
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["components"][1]["model_comparison"], "model_not_found")
        data["catalog_complete"] = "unknown"
        with self.assertRaises(InputError):
            check_equipment_list(data, workbook_bytes())

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.files = {
                    "config.yaml": yaml.safe_dump(config()).encode(),
                    "catalog.xlsx": workbook_bytes(),
                }
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_equipment_list", {"input_path": "config.yaml", "output_path": "report.json"},
        ))
        self.assertIn("Checker status: partial", message)
        report = json.loads(session.writes["report.json"])
        self.assertEqual(report["components"][1]["model_comparison"], "model_not_found")
        data = config()
        data["current_edition_confirmed"] = None
        session.files["config.yaml"] = yaml.safe_dump(data).encode()
        message = asyncio.run(Agent(session).run_tool(
            "check_equipment_list", {"input_path": "config.yaml", "output_path": "partial.json"},
        ))
        self.assertIn("Checker status: partial", message)
        report = json.loads(session.writes["partial.json"])
        self.assertEqual(report["missing_inputs"], ["current_edition_confirmed"])
        self.assertEqual(report["components"][0]["model_comparison"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
