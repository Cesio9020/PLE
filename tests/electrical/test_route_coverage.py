"""Tests for circuit schedule, plan and riser coverage."""

import asyncio
from io import BytesIO, StringIO
import json
import unittest

import ezdxf
from openpyxl import Workbook
import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.route_coverage import check_route_coverage
from harness import Agent


def config():
    return {
        "schedule": {"source_path": "loads.xlsx", "source_evidence": "schedule",
                     "sheet_name": "Loads", "header_row": 1, "first_data_row": 2,
                     "last_data_row": 3, "circuit_column": "A", "sheet_column": "B"},
        "riser": {"source_path": "riser.dxf", "source_evidence": "riser",
                  "text_layer": "E-TEXT"},
        "plans": [{"sheet": "E-1", "source_path": "plan.dxf", "source_evidence": "plan"}],
        "route_layer_prefix": "E-RTE-", "termination_allowance_each_ft": 8,
        "allowance_evidence": "owner standard",
    }


def workbook(rows=None):
    book = Workbook()
    sheet = book.active
    sheet.title = "Loads"
    sheet.append(["circuit", "routed on sheet"])
    for row in rows if rows is not None else [("B-01", "E-1"), ("F-01", "E-1")]:
        sheet.append(row)
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def dxf(*, labels=(), routes=(), curved=False):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 2
    model = doc.modelspace()
    for label in labels:
        model.add_text(label, dxfattribs={"layer": "E-TEXT"})
    for circuit in routes:
        model.add_lwpolyline([(0, 0, 0.1 if curved else 0), (3, 4, 0)],
                             format="xyb", dxfattribs={"layer": "E-RTE-" + circuit})
    stream = StringIO()
    doc.write(stream)
    return stream.getvalue().encode()


def sources():
    return {"loads.xlsx": workbook(), "riser.dxf": dxf(labels=("B-01 RISE 12'", "F-01 RISE 2.5'")),
            "plan.dxf": dxf(routes=("B-01", "F-01"))}


class RouteCoverageTests(unittest.TestCase):
    def test_extract_risers_and_measure_all_selected_circuits(self):
        result = check_route_coverage(config(), sources())
        self.assertEqual(result["coverage"], "complete_within_selected_sources")
        self.assertEqual([r["measurement"]["length_ft_rounded_up"] for r in result["circuits"]], [33, 24])
        self.assertEqual(result["circuits"][0]["circuit_cell"], "Loads!A2")
        self.assertEqual(result["circuits"][0]["riser_callouts"][0]["text"], "B-01 RISE 12'")
        self.assertTrue(result["circuits"][0]["riser_callouts"][0]["entity_handle"])
        self.assertEqual(len(result["source_sha256"]), 3)

    def test_missing_duplicate_unrecognized_and_extra_callouts_are_not_success(self):
        src = sources()
        src["riser.dxf"] = dxf(labels=("B-01 RISE 12'", "B-01 RISE 13'", "F-01 RISE 2 ft", "X RISE 5'"))
        result = check_route_coverage(config(), src)
        self.assertEqual(result["coverage"], "incomplete")
        self.assertIn("found 2", result["circuits"][0]["issues"][0])
        self.assertIn("found 0", result["circuits"][1]["issues"][0])
        self.assertTrue(any("Unrecognized" in issue for issue in result["global_issues"]))
        self.assertTrue(any("without a selected schedule" in issue for issue in result["global_issues"]))
        self.assertTrue(all(row["measurement"]["horizontal_ft"] == 5 for row in result["circuits"]))
        self.assertTrue(all(row["measurement"]["unrounded_length_ft"] is None for row in result["circuits"]))

    def test_missing_allowance_preserves_coverage_and_riser_measurement(self):
        data = config()
        del data["termination_allowance_each_ft"]
        data["allowance_evidence"] = None
        result = check_route_coverage(data, sources())
        self.assertEqual(result["coverage"], "complete_within_selected_sources")
        self.assertIn("termination_allowance_each_ft", result["missing_inputs"])
        self.assertIn("allowance_evidence", result["missing_inputs"])
        self.assertEqual(result["circuits"][0]["measurement"]["horizontal_ft"], 5)
        self.assertEqual(result["circuits"][0]["measurement"]["vertical_ft"], 12)
        self.assertIsNone(result["circuits"][0]["measurement"]["length_ft_rounded_up"])
        data["termination_allowance_each_ft"] = -1
        with self.assertRaises(InputError):
            check_route_coverage(data, sources())
        data["termination_allowance_each_ft"] = 1e308
        with self.assertRaisesRegex(InputError, "supported numeric range"):
            check_route_coverage(data, sources())

    def test_one_missing_riser_does_not_block_another_circuit(self):
        src = sources()
        src["riser.dxf"] = dxf(labels=("F-01 RISE 2.5'",))
        result = check_route_coverage(config(), src)
        first, second = result["circuits"]
        self.assertEqual(result["coverage"], "incomplete")
        self.assertEqual(first["measurement"]["horizontal_ft"], 5)
        self.assertIsNone(first["measurement"]["length_ft_rounded_up"])
        self.assertEqual(second["measurement"]["length_ft_rounded_up"], 24)

    def test_duplicate_schedule_wrong_sheet_and_missing_route(self):
        src = sources()
        src["loads.xlsx"] = workbook([("B-01", "E-1"), ("b-01", "E-2")])
        result = check_route_coverage(config(), src)
        self.assertEqual(result["coverage"], "incomplete")
        self.assertIn("Duplicate schedule", result["circuits"][0]["issues"][0])
        src = sources()
        src["loads.xlsx"] = workbook([("B-01", "E-2"), ("F-01", "E-1")])
        src["plan.dxf"] = dxf(routes=("B-01",))
        result = check_route_coverage(config(), src)
        self.assertTrue(any("not supplied" in issue for issue in result["circuits"][0]["issues"]))
        self.assertTrue(any("not scheduled" in issue for issue in result["circuits"][0]["issues"]))
        self.assertTrue(any("found 0" in issue for issue in result["circuits"][1]["issues"]))

    def test_duplicate_layers_and_unsupported_geometry_are_not_measured(self):
        data = config()
        data["plans"].append({"sheet": "E-2", "source_path": "other.dxf", "source_evidence": "other"})
        src = sources()
        src["other.dxf"] = dxf(routes=("B-01",))
        src["plan.dxf"] = dxf(routes=("B-01", "F-01"), curved=True)
        result = check_route_coverage(data, src)
        self.assertIn("found 2", result["circuits"][0]["issues"][0])
        self.assertTrue(any("curved" in issue for issue in result["circuits"][1]["issues"]))
        self.assertEqual(result["coverage"], "incomplete")

    def test_reject_duplicate_sources(self):
        data = config()
        data["plans"][0]["source_path"] = "riser.dxf"
        with self.assertRaisesRegex(InputError, "distinct"):
            check_route_coverage(data, sources())

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config()).encode() if path == "in.yaml" else sources()[path]

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_route_coverage", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Coverage: complete_within_selected_sources", message)
        self.assertEqual(len(json.loads(session.writes["out.json"])["circuits"]), 2)


if __name__ == "__main__":
    unittest.main()
