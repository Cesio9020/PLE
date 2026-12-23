"""Tests for literal source-row extraction."""

import asyncio
from io import BytesIO
import json
import unittest

from openpyxl import Workbook
import yaml

from engineering.common.validation import InputError
from engineering.electrical.source_rows import extract_source_rows
from harness import Agent


def config(source_format="xlsx"):
    data = {
        "source_path": "source.xlsx" if source_format == "xlsx" else "source.csv",
        "source_format": source_format, "source_evidence": "synthetic source",
        "header_row": 2, "first_data_row": 3, "last_data_row": 3,
        "columns": [
            {"name": "circuit", "column": "A", "expected_header": "circuit",
             "unit": "identifier", "allow_blank": False},
            {"name": "load", "column": "C", "expected_header": "load",
             "unit": "A", "allow_blank": False},
        ],
    }
    if source_format == "xlsx":
        data["sheet_name"] = "Data"
    return data


def workbook(formula=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "Data"
    sheet.append(["synthetic"])
    sheet.append(["circuit", "unused", "load"])
    sheet.append(["F1", "x", "=2+3" if formula else 5])
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


class SourceRowTests(unittest.TestCase):
    def test_missing_source_evidence_and_unit_preserve_literal_values(self):
        data = config()
        del data["source_evidence"]
        data["columns"][1]["unit"] = None
        result = extract_source_rows(data, workbook())
        self.assertEqual(result["missing_inputs"], ["source_evidence", "columns[1].unit"])
        self.assertEqual(result["rows"][0]["values"]["load"],
                         {"value": 5, "source_cell": "Data!C3", "unit": None})
        self.assertEqual(result["rows"][0]["values"]["circuit"]["unit"], "identifier")
        data["columns"][1]["expected_header"] = "wrong"
        with self.assertRaisesRegex(InputError, "header"):
            extract_source_rows(data, workbook())
        data["columns"][1]["expected_header"] = "load"
        data["columns"][1]["unit"] = ""
        with self.assertRaises(InputError):
            extract_source_rows(data, workbook())

    def test_xlsx_coordinates_and_formula_rejection(self):
        result = extract_source_rows(config(), workbook())
        self.assertEqual(result["rows"][0]["values"]["load"], {
            "value": 5, "source_cell": "Data!C3", "unit": "A",
        })
        self.assertEqual(len(result["sha256"]), 64)
        with self.assertRaisesRegex(InputError, "formula"):
            extract_source_rows(config(), workbook(formula=True))

    def test_csv_preserves_text_and_rejects_wrong_header(self):
        data = config("csv")
        source = b'# comment\ncircuit,unused,load\n"F,1",x,5\n'
        result = extract_source_rows(data, source)
        self.assertEqual(result["rows"][0]["values"]["circuit"]["value"], "F,1")
        self.assertEqual(result["rows"][0]["values"]["load"]["value"], "5")
        data["columns"][1]["expected_header"] = "wrong"
        with self.assertRaisesRegex(InputError, "header"):
            extract_source_rows(data, source)

    def test_missing_and_blank_values_are_errors(self):
        with self.assertRaisesRegex(InputError, "blank"):
            extract_source_rows(config("csv"), b'# comment\ncircuit,unused,load\nF1,x,\n')
        data = config("csv")
        data["last_data_row"] = 4
        with self.assertRaisesRegex(InputError, "every requested"):
            extract_source_rows(data, b'# comment\ncircuit,unused,load\nF1,x,5\n')

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config()).encode() if path == "in.yaml" else workbook()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "extract_source_rows", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["rows"][0]["values"]["load"]["value"], 5)


if __name__ == "__main__":
    unittest.main()
