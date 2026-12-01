"""Focused tests for flexible diaphragm statics and harness dispatch."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.diaphragms.diaphragm import check_flexible_diaphragm
from harness import Agent


def example():
    return {
        "diaphragm_id": "D1", "span_ft": 100, "evidence": "synthetic geometry",
        "support_a_walls": [
            {"wall_id": "A1", "fraction": 0.25, "evidence": "synthetic distribution"},
            {"wall_id": "A2", "fraction": 0.75, "evidence": "synthetic distribution"},
        ],
        "support_b_walls": [{"wall_id": "B", "fraction": 1, "evidence": "synthetic distribution"}],
        "load_cases": [{
            "name": "wind-positive", "evidence": "synthetic load case",
            "loads": [{"id": "wall", "type": "uniform_pressure", "start_ft": 0, "end_ft": 100,
                       "pressure_psf": 20, "tributary_height_ft": 10, "evidence": "synthetic pressure"}],
        }],
    }


class FlexibleDiaphragmTests(unittest.TestCase):
    def test_uniform_pressure_and_wall_allocations(self):
        case = check_flexible_diaphragm(example())["load_cases"][0]
        self.assertEqual(case["total_applied_force_lb"], 20000)
        self.assertEqual(case["support_reactions_lb"], {"A": -10000, "B": -10000})
        self.assertEqual([w["applied_load_lb"] for w in case["wall_loads"]], [2500, 7500, 10000])
        self.assertEqual(case["peak_absolute_shear_lb"], 10000)

    def test_point_jump_and_partial_uniform_load(self):
        data = example()
        data["load_cases"][0]["loads"] = [
            {"id": "P", "type": "point", "position_ft": 25, "force_lb": 1200, "evidence": "P"},
            {"id": "Q", "type": "uniform_line", "start_ft": 0, "end_ft": 40,
             "line_load_plf": -100, "evidence": "Q"},
        ]
        case = check_flexible_diaphragm(data)["load_cases"][0]
        self.assertAlmostEqual(case["total_applied_force_lb"], -2800)
        self.assertAlmostEqual(case["support_reactions_lb"]["A"], 2300)
        self.assertAlmostEqual(case["support_reactions_lb"]["B"], 500)
        station = [v for v in case["shear_at_stations"] if v["position_ft"] == 25]
        self.assertEqual([v["shear_lb"] for v in station], [-200, 1000])
        self.assertEqual(case["peak_absolute_shear_lb"], 2300)

    def test_load_cases_are_not_combined_or_unsigned(self):
        data = example()
        reverse = copy.deepcopy(data["load_cases"][0])
        reverse["name"] = "wind-negative"
        reverse["loads"][0]["pressure_psf"] = -20
        data["load_cases"].append(reverse)
        positive, negative = check_flexible_diaphragm(data)["load_cases"]
        self.assertEqual(positive["wall_loads"][0]["applied_load_lb"], 2500)
        self.assertEqual(negative["wall_loads"][0]["applied_load_lb"], -2500)
        self.assertEqual(negative["peak_absolute_shear_lb"], 10000)

    def test_invalid_fractions_supports_loads_and_numeric_overflow(self):
        data = example()
        data["support_a_walls"][0]["fraction"] = 0.5
        with self.assertRaisesRegex(InputError, "sum to 1"):
            check_flexible_diaphragm(data)
        data = example()
        data["support_b_walls"][0]["wall_id"] = "A1"
        with self.assertRaisesRegex(InputError, "duplicate wall_id"):
            check_flexible_diaphragm(data)
        data = example()
        data["load_cases"][0]["loads"] = [{"id": "P", "type": "point", "position_ft": 100,
                                            "force_lb": 1, "evidence": "synthetic"}]
        with self.assertRaisesRegex(InputError, "strictly inside"):
            check_flexible_diaphragm(data)
        data = example()
        data["load_cases"][0]["loads"][0]["pressure_psf"] = float("nan")
        with self.assertRaises(InputError):
            check_flexible_diaphragm(data)
        data = example()
        data["load_cases"][0]["loads"][0]["pressure_psf"] = 1e308
        with self.assertRaisesRegex(InputError, "numeric range"):
            check_flexible_diaphragm(data)

    def test_harness_dispatch_and_invalid_input(self):
        class FakeSession:
            def __init__(self):
                self.files = {"input": yaml.safe_dump(example()).encode()}
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_flexible_diaphragm", {"input_path": "input", "output_path": "report"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["report"])["load_cases"][0]["peak_absolute_shear_lb"], 10000)
        session.files["invalid"] = b"span_ft: -1\n"
        message = asyncio.run(Agent(session).run_tool(
            "check_flexible_diaphragm", {"input_path": "invalid", "output_path": "bad"}))
        self.assertIn("error:", message)
        self.assertNotIn("bad", session.writes)


if __name__ == "__main__":
    unittest.main()
