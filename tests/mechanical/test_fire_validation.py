"""Focused tests for partial fire simulation validation."""

import asyncio
from hashlib import sha256
import io
import json
import math
import unittest
import zipfile

import yaml

from engineering.common.validation import InputError
from engineering.common.review_document import create_review_document
from engineering.mechanical.fire_validation import (
    analyze_fire_timeseries, compare_fire_validation, review_fire_assembly,
)
from harness import Agent


CSV = b"# synthetic\nminutes,mean,point\n0,20,20\n10,30,40\n20,50,60\n"


def series_request():
    return {
        "series_path": "run.csv", "time_column": "minutes", "time_unit": "min",
        "temperature_unit": "C", "criteria": [
            {"id": "mean", "column": "mean", "baseline": 20, "limit_rise": 20, "evidence": "test mean"},
            {"id": "point", "column": "point", "baseline": 20, "limit_rise": 10, "evidence": "test point"},
        ],
    }


def validation_request():
    return {
        "prediction": 112, "prediction_source": "simulation",
        "test_value": 100, "test_source": "original lab report", "unit": "min",
        "acceptance_fraction": 0.1, "criterion_source": "procedure",
        "uncertainty_components": [
            {"id": "numerical", "value": 4, "source": "procedure"},
            {"id": "input", "value": 6, "source": "procedure"},
            {"id": "test", "value": 5, "source": "procedure"},
        ],
    }


def assembly_request():
    def claim(value, unit, source):
        return {"value": value, "unit": unit, "source": source}
    return {"assembly_id": "synthetic", "attributes": [
        {"name": "leaf", "test": claim(50, "mm", "lab"), "model": claim(50, "mm", "run"),
         "certification": claim(50, "mm", "certificate")},
        {"name": "ties", "test": claim("steel", "description", "lab"),
         "model": claim("steel", "description", "run"),
         "certification": claim("steel", "description", "certificate")},
    ]}


class FireValidationTests(unittest.TestCase):
    def test_interpolates_crossings_and_values(self):
        result = analyze_fire_timeseries(series_request(), CSV)
        mean, point = result["criteria"]
        self.assertEqual(mean["crossing_time"], 15)
        self.assertEqual(point["crossing_time"], 5)
        self.assertEqual(point["values_at_crossing"]["mean"], 25)
        self.assertEqual(point["bracket_times"], [0, 10])
        self.assertEqual(result["governing_criteria"], ["point"])
        self.assertEqual(result["sample_count"], 3)
        self.assertEqual(result["time_unit"], "min")

    def test_exact_censored_unreached_and_bad_samples(self):
        request = series_request()
        request["criteria"][0]["limit_rise"] = 10
        self.assertEqual(analyze_fire_timeseries(request, CSV)["criteria"][0]["crossing_time"], 10)
        request["criteria"][0]["baseline"] = 40
        request["criteria"][0]["limit_rise"] = 20
        self.assertEqual(analyze_fire_timeseries(request, CSV)["criteria"][0]["crossing_status"], "not_reached")
        request["criteria"][0]["baseline"] = 0
        request["criteria"][0]["limit_rise"] = 20
        result = analyze_fire_timeseries(request, CSV)
        self.assertEqual(result["criteria"][0]["crossing_status"], "at_or_before_first_sample")
        self.assertIsNone(result["criteria"][0]["crossing_time"])
        self.assertEqual(result["governing_criteria"], [])
        for bad in (b"minutes,mean,point\n0,20,20\n0,21,21\n",
                    b"minutes,mean,point\n0,20,20\n1,nan,21\n",
                    b"minutes,mean,mean\n0,20,20\n1,21,21\n"):
            with self.assertRaises(InputError):
                analyze_fire_timeseries(series_request(), bad)

    def test_incomplete_criterion_preserves_crossings_but_not_governance(self):
        request = series_request()
        del request["criteria"][0]["baseline"]
        request["criteria"][0]["limit_rise"] = None
        result = analyze_fire_timeseries(request, CSV)
        mean, point = result["criteria"]
        self.assertEqual(result["missing_inputs"], ["criteria[0].baseline", "criteria[0].limit_rise"])
        self.assertEqual(mean["missing_inputs"], ["baseline", "limit_rise"])
        self.assertEqual(mean["crossing_status"], "not_evaluated_missing_inputs")
        self.assertIsNone(mean["crossing_time"])
        self.assertEqual(point["crossing_time"], 5)
        self.assertEqual(point["values_at_crossing"]["mean"], 25)
        self.assertEqual(result["governing_criteria"], [])
        self.assertEqual(result["governing_criteria_status"], "inconclusive_missing_inputs")

        request["criteria"][0].update(baseline=20, limit_rise=20)
        result = analyze_fire_timeseries(request, CSV)
        self.assertEqual(result["missing_inputs"], [])
        self.assertEqual(result["governing_criteria"], ["point"])
        self.assertEqual(result["governing_criteria_status"], "observed")

    def test_missing_column_and_invalid_supplied_criteria(self):
        request = series_request()
        request["criteria"][0]["column"] = None
        result = analyze_fire_timeseries(request, CSV)
        self.assertEqual(result["criteria"][0]["threshold"], 40)
        self.assertEqual(result["criteria"][1]["crossing_time"], 5)
        self.assertEqual(result["missing_inputs"], ["criteria[0].column"])
        self.assertEqual(result["governing_criteria_status"], "inconclusive_missing_inputs")
        request["criteria"][0]["column"] = "missing_column"
        with self.assertRaisesRegex(InputError, "CSV missing columns"):
            analyze_fire_timeseries(request, CSV)
        request["criteria"][0]["column"] = None
        request["criteria"][0]["limit_rise"] = 0
        with self.assertRaises(InputError):
            analyze_fire_timeseries(request, CSV)

    def test_validation_signed_error_independent_comparisons_and_boundary(self):
        result = compare_fire_validation(validation_request())
        self.assertEqual(result["signed_error"], 12)
        self.assertEqual(result["acceptance_limit"], 10)
        self.assertFalse(result["primary_criterion_met"])
        self.assertFalse(result["within_uncertainty"])
        self.assertAlmostEqual(result["validation_uncertainty"], math.sqrt(77))
        self.assertEqual(result["maximum_prediction_meeting_criterion"], 110)
        data = validation_request()
        data["prediction"] = 90
        result = compare_fire_validation(data)
        self.assertEqual(result["signed_error"], -10)
        self.assertTrue(result["primary_criterion_met"])
        self.assertFalse(result["within_uncertainty"])
        data["test_value"] = 118
        data["prediction"] = 129.8
        result = compare_fire_validation(data)
        self.assertTrue(result["primary_criterion_met"])
        self.assertEqual(result["maximum_prediction_meeting_criterion"], 129.8)

    def test_amendment_needs_three_caller_references(self):
        data = validation_request()
        data["amendment"] = {
            "value": 110, "source": "client", "reissued_report": None,
            "calibration_certificate": None, "supersession_statement": None,
        }
        result = compare_fire_validation(data)
        self.assertEqual(result["adopted_test_value"], 100)
        self.assertFalse(result["amendment"]["documentation_supplied_by_caller"])
        data["use_amendment"] = True
        with self.assertRaisesRegex(InputError, "requires caller-supplied"):
            compare_fire_validation(data)
        data["amendment"].update(reissued_report="lab amendment", calibration_certificate="certificate",
                                 supersession_statement="lab amendment section 1")
        result = compare_fire_validation(data)
        self.assertEqual(result["adopted_test_value"], 110)
        self.assertIn("not verified", result["limitations"])
        data["test_value"] = 0
        with self.assertRaises(InputError):
            compare_fire_validation(data)

    def test_incomplete_comparisons_are_independent(self):
        data = validation_request()
        data["acceptance_fraction"] = None
        result = compare_fire_validation(data)
        self.assertEqual(result["missing_inputs"], ["acceptance_fraction"])
        self.assertEqual(result["signed_error"], 12)
        self.assertIsNone(result["primary_criterion_met"])
        self.assertIsNone(result["maximum_prediction_meeting_criterion"])
        self.assertFalse(result["within_uncertainty"])
        data["acceptance_fraction"] = 0.1
        del data["uncertainty_components"][1]["value"]
        result = compare_fire_validation(data)
        self.assertEqual(result["missing_inputs"], ["uncertainty_components[1].value"])
        self.assertFalse(result["primary_criterion_met"])
        self.assertAlmostEqual(result["known_component_rss_subtotal"], math.hypot(4, 5))
        self.assertIsNone(result["validation_uncertainty"])
        self.assertIsNone(result["within_uncertainty"])
        data["uncertainty_components"][1]["value"] = 6
        self.assertEqual(compare_fire_validation(data)["missing_inputs"], [])
        data["prediction"] = None
        del data["uncertainty_components"]
        result = compare_fire_validation(data)
        self.assertEqual(result["missing_inputs"], ["prediction", "uncertainty_components"])
        self.assertIsNone(result["uncertainty_components"])
        self.assertEqual(result["maximum_prediction_meeting_criterion"], 110)
        self.assertIsNone(result["signed_error"])
        self.assertIsNone(result["primary_criterion_met"])
        data["test_value"] = None
        data["prediction"] = 0
        data["acceptance_fraction"] = 0
        result = compare_fire_validation(data)
        self.assertIn("test_value", result["missing_inputs"])
        self.assertNotIn("prediction", result["missing_inputs"])
        self.assertNotIn("acceptance_fraction", result["missing_inputs"])
        self.assertIsNone(result["maximum_prediction_meeting_criterion"])
        data["amendment"] = {
            "value": 110, "source": "client", "reissued_report": "reissue",
            "calibration_certificate": "certificate", "supersession_statement": "statement",
        }
        data["use_amendment"] = True
        result = compare_fire_validation(data)
        self.assertEqual(result["signed_error"], -110)
        self.assertFalse(result["primary_criterion_met"])
        data["uncertainty_components"] = []
        with self.assertRaises(InputError):
            compare_fire_validation(data)
        data["uncertainty_components"] = validation_request()["uncertainty_components"]
        data["uncertainty_components"][0]["value"] = -1
        with self.assertRaises(InputError):
            compare_fire_validation(data)

    def test_assembly_mismatch_units_and_missing(self):
        data = assembly_request()
        self.assertEqual(review_fire_assembly(data)["attributes"][0]["comparison"], "agree_unverified")
        data["attributes"][0]["model"]["value"] = 55
        data["attributes"][0]["certification"] = None
        data["attributes"][1]["model"]["unit"] = "other"
        result = review_fire_assembly(data)
        self.assertEqual(result["attributes"][0]["comparison"], "different_values_incomplete")
        self.assertEqual(result["attributes"][1]["comparison"], "incomparable_units")
        data["attributes"][0]["model"] = None
        self.assertEqual(review_fire_assembly(data)["attributes"][0]["comparison"], "missing")

    def test_assembly_coverage_distinguishes_declared_inventory_and_model(self):
        data = assembly_request()
        self.assertEqual(review_fire_assembly(data)["coverage"]["comparison"], "not_declared")
        data["model_scope"] = "companion run"
        data["required_attributes"] = ["LEAF", "ties", "cavity"]
        report = review_fire_assembly(data)
        self.assertEqual(report["model_scope"], "companion run")
        self.assertEqual(report["coverage"]["missing_attributes"], ["cavity"])
        self.assertEqual(report["coverage"]["comparison"], "missing_required_attributes")
        data["required_attributes"].pop()
        data["attributes"][1]["model"] = None
        report = review_fire_assembly(data)
        self.assertEqual(report["coverage"]["comparison"], "required_attributes_present_unverified")
        self.assertEqual(report["attributes"][1]["comparison"], "missing")
        data["required_attributes"] = ["ties", "TIES"]
        with self.assertRaisesRegex(InputError, "distinct names"):
            review_fire_assembly(data)

    def test_existing_document_tool_can_cite_review_reports(self):
        report = compare_fire_validation(validation_request())
        report_bytes = json.dumps(report).encode()
        document = create_review_document(
            {"title": "Synthetic validation", "sources": [
                {"id": "run", "path": "run.csv", "locator": "temperature series"},
                {"id": "calc", "path": "report.json", "locator": "signed error"},
            ], "sections": [{"heading": "Findings", "paragraphs": [
                {"text": "Signed error: +12 min; independent review required.", "source_ids": ["run", "calc"]},
            ]}]},
            {"run.csv": CSV, "report.json": report_bytes},
        )
        with zipfile.ZipFile(io.BytesIO(document)) as package:
            xml = package.read("word/document.xml").decode()
        self.assertIn("DRAFT FOR REVIEW - UNSIGNED", xml)
        self.assertIn("Signed error: +12 min", xml)
        self.assertIn(sha256(CSV).hexdigest(), xml)
        self.assertIn(sha256(report_bytes).hexdigest(), xml)

    def test_all_dispatch_paths_and_source_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.files = {
                    "series.yaml": yaml.safe_dump(series_request()).encode(), "run.csv": CSV,
                    "validation.yaml": yaml.safe_dump(validation_request()).encode(),
                    "assembly.yaml": yaml.safe_dump(assembly_request()).encode(),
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
        agent = Agent(session)
        for name, path in (("analyze_fire_timeseries", "series.yaml"),
                           ("compare_fire_validation", "validation.yaml"),
                           ("review_fire_assembly", "assembly.yaml")):
            result = asyncio.run(agent.run_tool(name, {"input_path": path, "output_path": name + ".json"}))
            self.assertIn("Checker status: partial", result)
            self.assertEqual(json.loads(session.writes[name + ".json"])["status"], "partial")
            if name == "review_fire_assembly":
                self.assertIn("Assembly coverage: not_declared", result)
        result = asyncio.run(agent.run_tool("analyze_fire_timeseries",
                             {"input_path": "series.yaml", "output_path": "./run.csv"}))
        self.assertIn("output_path must differ", result)
        self.assertNotIn("./run.csv", session.writes)
        partial = validation_request()
        partial["uncertainty_components"] = None
        session.files["partial.yaml"] = yaml.safe_dump(partial).encode()
        asyncio.run(agent.run_tool("compare_fire_validation",
                    {"input_path": "partial.yaml", "output_path": "partial.json"}))
        report = json.loads(session.writes["partial.json"])
        self.assertEqual(report["missing_inputs"], ["uncertainty_components"])
        self.assertFalse(report["primary_criterion_met"])
        self.assertIsNone(report["within_uncertainty"])
        series = series_request()
        series["criteria"][0]["baseline"] = None
        session.files["partial_series.yaml"] = yaml.safe_dump(series).encode()
        asyncio.run(agent.run_tool("analyze_fire_timeseries",
                    {"input_path": "partial_series.yaml", "output_path": "partial_series.json"}))
        report = json.loads(session.writes["partial_series.json"])
        self.assertEqual(report["missing_inputs"], ["criteria[0].baseline"])
        self.assertEqual(report["criteria"][1]["crossing_time"], 5)
        self.assertEqual(report["governing_criteria_status"], "inconclusive_missing_inputs")


if __name__ == "__main__":
    unittest.main()
