"""Tests for missing-input-aware roof erection screening."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.diaphragms.roof_erection import screen_roof_erection
from harness import Agent


def example():
    return {
        "panel_id": "P1", "span_count": 2, "span_ft": 8,
        "geometry_evidence": "synthetic panel layout",
        "bearing_in": 2, "minimum_bearing_in": 1.5,
        "bearing_evidence": "synthetic bearing and minimum",
        "load_pattern": "equal_uniform_all_spans",
        "total_uniform_load_psf": 35, "deflection_uniform_load_psf": 30,
        "load_evidence": "synthetic erection loads",
        "uniform_capacity_psf": 80, "capacity_span_count": 2, "capacity_span_ft": 8,
        "capacity_evidence": "synthetic two-span capacity",
        "deflection_coefficient": 0.006, "coefficient_span_count": 2,
        "elastic_modulus_psi": 29000000, "inertia_in4_per_ft": 0.25,
        "deflection_limit_in": 0.5, "deflection_evidence": "synthetic coefficient and limit",
        "properties_evidence": "synthetic elastic properties",
    }


class RoofErectionTests(unittest.TestCase):
    def test_complete_inputs_execute_each_check_and_record_failures(self):
        data = example()
        report = screen_roof_erection(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual({name: row["status"] for name, row in report["checks"].items()},
                         {"bearing": "passes_screen", "uniform_strength": "passes_screen",
                          "uniform_deflection": "passes_screen"})
        self.assertAlmostEqual(report["checks"]["uniform_deflection"]["demand_in"],
                               0.006 * (30 / 12) * 96**4 / (29000000 * 0.25))
        data.update(bearing_in=1, total_uniform_load_psf=81, deflection_limit_in=0.01)
        report = screen_roof_erection(data)
        self.assertTrue(all(row["status"] == "fails_screen" for row in report["checks"].values()))
        self.assertEqual(report["status"], "partial")

    def test_missing_values_are_reported_and_independent_checks_run(self):
        data = example()
        del data["total_uniform_load_psf"]
        data["capacity_evidence"] = None
        data["bearing_in"] = None
        report = screen_roof_erection(data)
        self.assertEqual(report["missing_inputs"], ["bearing_in", "capacity_evidence", "total_uniform_load_psf"])
        self.assertEqual(report["checks"]["bearing"]["status"], "not_evaluated")
        self.assertEqual(report["checks"]["uniform_strength"]["missing_inputs"],
                         ["capacity_evidence", "total_uniform_load_psf"])
        self.assertEqual(report["checks"]["uniform_deflection"]["status"], "passes_screen")
        empty = screen_roof_erection({})
        self.assertTrue(empty["missing_inputs"])
        self.assertTrue(all(row["status"] == "not_evaluated" for row in empty["checks"].values()))

    def test_mismatched_span_bases_do_not_produce_comparisons(self):
        data = example()
        data.update(capacity_span_count=3, capacity_span_ft=6, coefficient_span_count=3)
        report = screen_roof_erection(data)
        strength = report["checks"]["uniform_strength"]
        self.assertEqual(strength["status"], "not_evaluated")
        self.assertEqual(len(strength["issues"]), 2)
        self.assertNotIn("capacity_psf", strength)
        self.assertEqual(report["checks"]["uniform_deflection"]["status"], "not_evaluated")
        self.assertTrue(report["checks"]["uniform_deflection"]["issues"])
        self.assertEqual(report["checks"]["bearing"]["status"], "passes_screen")
        del data["capacity_evidence"]
        del data["deflection_limit_in"]
        partial = screen_roof_erection(data)["checks"]
        self.assertIn("capacity_evidence", partial["uniform_strength"]["missing_inputs"])
        self.assertEqual(len(partial["uniform_strength"]["issues"]), 2)
        self.assertIn("deflection_limit_in", partial["uniform_deflection"]["missing_inputs"])
        self.assertTrue(partial["uniform_deflection"]["issues"])
        self.assertNotIn("conditional_deflection_in", partial["uniform_deflection"])

    def test_missing_deflection_limit_or_evidence_preserves_conditional_displacement(self):
        data = example()
        del data["deflection_limit_in"]
        data["properties_evidence"] = None
        check = screen_roof_erection(data)["checks"]["uniform_deflection"]
        self.assertAlmostEqual(check["conditional_deflection_in"],
                               0.006 * (30 / 12) * 96**4 / (29000000 * 0.25))
        self.assertEqual(check["status"], "not_evaluated")
        self.assertNotIn("demand_in", check)
        data["load_pattern"] = None
        self.assertNotIn("conditional_deflection_in", screen_roof_erection(data)["checks"]["uniform_deflection"])
        data["load_pattern"] = "equal_uniform_all_spans"
        data["elastic_modulus_psi"] = 1e308
        data["inertia_in4_per_ft"] = 1e308
        with self.assertRaisesRegex(InputError, "numeric range"):
            screen_roof_erection(data)
        data["elastic_modulus_psi"] = -1
        with self.assertRaises(InputError):
            screen_roof_erection(data)

    def test_reject_invalid_or_unsupported_inputs_and_numeric_overflow(self):
        for field, value in [("load_pattern", "point"), ("span_count", True),
                             ("bearing_in", -1), ("span_ft", float("nan")),
                             ("geometry_evidence", " ")]:
            data = example()
            data[field] = value
            with self.subTest(field=field), self.assertRaises(InputError):
                screen_roof_erection(data)
        data = example()
        data["typo"] = 1
        with self.assertRaisesRegex(InputError, "unknown fields"):
            screen_roof_erection(data)
        data = example()
        data.update(elastic_modulus_psi=1e308, inertia_in4_per_ft=1e308)
        with self.assertRaisesRegex(InputError, "numeric range"):
            screen_roof_erection(data)

    def test_harness_dispatch_reports_missing_and_protects_input(self):
        data = example()
        del data["total_uniform_load_psf"]

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return {"input.yaml": yaml.safe_dump(data).encode()}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("screen_roof_erection",
                                             {"input_path": "input.yaml", "output_path": "report.json"}))
        self.assertIn("1 missing inputs", message)
        self.assertEqual(json.loads(session.writes["report.json"])["missing_inputs"], ["total_uniform_load_psf"])
        message = asyncio.run(agent.run_tool("screen_roof_erection",
                                             {"input_path": "input.yaml", "output_path": "./input.yaml"}))
        self.assertIn("output_path must differ", message)
        self.assertNotIn("./input.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
