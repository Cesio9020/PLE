"""Tests for explicitly selected DXF circuit routes."""

import asyncio
from io import StringIO
import json
import unittest

import ezdxf
import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.route_lengths import measure_dxf_routes
from harness import Agent


def config():
    return {
        "source_path": "plan.dxf", "source_evidence": "synthetic plan",
        "termination_allowance_each_ft": 8, "allowance_evidence": "synthetic standard",
        "routes": [
            {"circuit": "F1", "layer": "E-RTE-F1", "vertical_ft": 2.5,
             "vertical_evidence": "synthetic riser"},
        ],
    }


def drawing(*, units=2, bulge=0, closed=False, extra=False, second=False):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = units
    model = doc.modelspace()
    model.add_lwpolyline([(0, 0, bulge), (3, 4, 0), (3, 6, 0)],
                         format="xyb", close=closed, dxfattribs={"layer": "E-RTE-F1"})
    if extra:
        model.add_line((0, 0), (1, 0), dxfattribs={"layer": "E-RTE-F1"})
    if second:
        model.add_lwpolyline([(0, 0), (0, 4)], dxfattribs={"layer": "E-RTE-F2"})
    out = StringIO()
    doc.write(out)
    return out.getvalue().encode()


class RouteLengthTests(unittest.TestCase):
    def test_missing_rise_preserves_other_route_and_measured_segments(self):
        data = config()
        del data["routes"][0]["vertical_ft"]
        data["routes"][0]["vertical_evidence"] = None
        data["routes"].append({"circuit": "F2", "layer": "E-RTE-F2",
                               "vertical_ft": 0, "vertical_evidence": "no rise"})
        result = measure_dxf_routes(data, drawing(second=True))
        first, second = result["routes"]
        self.assertEqual(first["horizontal_ft"], 7)
        self.assertEqual(first["termination_allowance_total_ft"], 16)
        self.assertIsNone(first["unrounded_length_ft"])
        self.assertIsNone(first["length_ft_rounded_up"])
        self.assertIn("routes[0].vertical_ft", result["missing_inputs"])
        self.assertIn("routes[0].vertical_evidence", result["missing_inputs"])
        self.assertEqual(second["length_ft_rounded_up"], 20)
        data["routes"][0]["vertical_ft"] = -1
        with self.assertRaises(InputError):
            measure_dxf_routes(data, drawing(second=True))

    def test_missing_allowance_or_evidence_withholds_complete_length(self):
        data = config()
        del data["termination_allowance_each_ft"]
        result = measure_dxf_routes(data, drawing())
        self.assertEqual(result["routes"][0]["horizontal_ft"], 7)
        self.assertIsNone(result["routes"][0]["termination_allowance_total_ft"])
        self.assertIsNone(result["routes"][0]["length_ft_rounded_up"])
        self.assertIn("termination_allowance_each_ft", result["missing_inputs"])
        data["termination_allowance_each_ft"] = 8
        data["allowance_evidence"] = None
        result = measure_dxf_routes(data, drawing())
        self.assertEqual(result["routes"][0]["termination_allowance_total_ft"], 16)
        self.assertIsNone(result["routes"][0]["length_ft_rounded_up"])
        data["allowance_evidence"] = "standard"
        data["routes"][0]["vertical_evidence"] = None
        self.assertIsNone(measure_dxf_routes(data, drawing())["routes"][0]["unrounded_length_ft"])
        data["allowance_evidence"] = ""
        with self.assertRaises(InputError):
            measure_dxf_routes(data, drawing())
        data["allowance_evidence"] = "standard"
        data["termination_allowance_each_ft"] = 1e308
        with self.assertRaisesRegex(InputError, "supported numeric range"):
            measure_dxf_routes(data, drawing())

    def test_measure_diagonal_segments_rise_and_allowances(self):
        result = measure_dxf_routes(config(), drawing())
        route = result["routes"][0]
        self.assertEqual([s["length_ft"] for s in route["segments"]], [5, 2])
        self.assertEqual(route["horizontal_ft"], 7)
        self.assertEqual(route["unrounded_length_ft"], 25.5)
        self.assertEqual(route["length_ft_rounded_up"], 26)
        self.assertEqual(len(result["sha256"]), 64)
        self.assertTrue(route["entity_handle"])

    def test_unsupported_geometry_and_units_fail_explicitly(self):
        for kwargs, message in [
            ({"bulge": 0.1}, "curved"), ({"closed": True}, "open"),
            ({"extra": True}, "exactly one"), ({"units": 1}, "feet"),
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(InputError, message):
                measure_dxf_routes(config(), drawing(**kwargs))
        data = config()
        data["routes"][0]["layer"] = "missing"
        with self.assertRaisesRegex(InputError, "exactly one"):
            measure_dxf_routes(data, drawing())

    def test_duplicate_selection_is_rejected(self):
        data = config()
        data["routes"].append(dict(data["routes"][0], circuit="other", layer="e-rte-f1"))
        with self.assertRaisesRegex(InputError, "duplicates"):
            measure_dxf_routes(data, drawing())

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config()).encode() if path == "in.yaml" else drawing()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "measure_dxf_routes", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["routes"][0]["length_ft_rounded_up"], 26)


if __name__ == "__main__":
    unittest.main()
