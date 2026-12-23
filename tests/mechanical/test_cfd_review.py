"""Focused tests for partial CFD review tools."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.mechanical.cfd_review import (
    analyze_cfd_log, estimate_cfd_runtime, review_cfd_configuration, review_cfd_mesh,
)
from harness import Agent


LOG = b"""Time = 1
GAMG: Solving for p, Initial residual = 0.1, Final residual = 0.01, No Iterations 2
Time = 2
GAMG: Solving for p, Initial residual = 0.2, Final residual = 0.02, No Iterations 2
ExecutionTime = 9 s  ClockTime = 10 s
"""
DICT = b"""/* comment */ FoamFile { version 2.0; }
application fireFoam;
adjustTimeStep no;
maxCo 1.0; // a comment
"""


def log_request():
    return {"log_path": "log.txt", "fields": ["p", "U"], "window_start": 1,
            "time_basis": "iteration", "diameter_m": 4,
            "frequency_coefficient": 2, "correlation_source": "example",
            "observed_period_s": 1.1, "period_source": "monitor observation"}


def config_request():
    return {"dictionary_path": "controlDict", "rules": [
        {"key": "application", "operator": "equals", "expected": "fireFoam", "source": "standard"},
        {"key": "adjustTimeStep", "operator": "equals", "expected": "yes", "source": "standard"},
        {"key": "maxCo", "operator": "at_most", "expected": 0.9, "source": "standard"},
        {"key": "maxDeltaT", "operator": "at_most", "expected": 0.01, "source": "reference"},
    ]}


def mesh_request():
    return {"run_mesh_id": "fine", "run_mesh_source": "run log", "study_mesh_id": "fine",
            "study_mesh_source": "study", "run_treatment": "LES", "study_treatment": "LES",
            "heat_release_w": 30.1e6, "density_kg_m3": 1.204, "specific_heat_j_kg_k": 1005,
            "temperature_k": 293.15, "gravity_m_s2": 9.81, "cell_size_m": 0.5,
            "index_min": 5, "index_max": 10, "criteria_source": "QA procedure",
            "resolved_tke": {"fraction": 0.84, "minimum_fraction": 0.8, "averaging_periods": 20,
                             "minimum_periods": 10, "source": "study and probe window"}}


def runtime_request():
    return {"benchmark_wall_s": 9000, "benchmark_simulated_s": 40, "target_simulated_s": 60,
            "case_count": 4, "benchmark_source": "benchmark run",
            "conditions": [{"name": "same hardware", "status": "met", "evidence": "schedule"},
                           {"name": "similar solver", "status": "unknown", "evidence": "not established"}],
            "time_step": {"observed": 0.003, "limit": 0.01, "source": "benchmark"},
            "courant": {"observed": 0.89, "limit": 0.9, "source": "benchmark"}}


class CfdReviewTests(unittest.TestCase):
    def test_log_residuals_and_caller_observed_period(self):
        result = analyze_cfd_log(log_request(), LOG)
        p, u = result["residuals"]
        self.assertEqual((p["sample_count"], p["initial_min"], p["initial_max"]), (2, 0.1, 0.2))
        self.assertEqual(p["last"]["time"], 2)
        self.assertEqual(u["status"], "no_samples_in_window")
        self.assertEqual(result["last_clock_time_s"], 10)
        self.assertEqual(result["expected_period_s"], 1)
        self.assertAlmostEqual(result["observed"]["period_difference_percent"], 10)
        self.assertEqual(result["time_basis"], "iteration")
        self.assertIn("caller-supplied", result["limitations"])
        data = log_request()
        del data["period_source"]
        with self.assertRaises(InputError):
            analyze_cfd_log(data, LOG)
        with self.assertRaisesRegex(InputError, "invalid or unlocated residual"):
            analyze_cfd_log(log_request(), LOG + b"Time = 3\nGAMG: Solving for p, Initial residual = nan, Final residual = 0.1\n")

    def test_config_comparison_and_unsupported_input(self):
        report = review_cfd_configuration(config_request(), DICT)
        self.assertEqual([x["comparison"] for x in report["rules"]],
                         ["matches", "differs", "differs", "missing"])
        for source in (b"application fireFoam; application other;",
                       b'#include "other"\napplication fireFoam;',
                       b"application fireFoam; dangling",
                       b"broken { setting yes;"):
            with self.assertRaises(InputError):
                review_cfd_configuration(config_request(), source)
        data = config_request()
        data["rules"][2]["key"] = "application"
        self.assertEqual(review_cfd_configuration(data, DICT)["rules"][2]["comparison"], "not_numeric")

    def test_log_missing_inputs_preserve_independent_results(self):
        data = log_request()
        del data["diameter_m"]
        report = analyze_cfd_log(data, LOG)
        self.assertEqual(report["missing_inputs"], ["diameter_m"])
        self.assertEqual(report["residuals"][0]["sample_count"], 2)
        self.assertIsNone(report["expected_period_s"])
        self.assertAlmostEqual(report["observed"]["frequency_hz"], 1 / 1.1)
        self.assertIsNone(report["observed"]["period_difference_percent"])
        data["diameter_m"] = 4
        data["window_start"] = None
        data["frequency_coefficient"] = None
        report = analyze_cfd_log(data, LOG)
        self.assertEqual(report["missing_inputs"], ["window_start", "frequency_coefficient"])
        self.assertEqual(report["last_clock_time_s"], 10)
        self.assertEqual(report["residuals"][0]["status"], "not_evaluated_missing_inputs")
        self.assertIsNone(report["residuals"][0]["sample_count"])
        data["window_start"] = 1
        data["frequency_coefficient"] = 2
        data["observed_period_s"] = None
        report = analyze_cfd_log(data, LOG)
        self.assertEqual(report["missing_inputs"], ["observed_period_s"])
        self.assertEqual(report["expected_period_s"], 1)
        self.assertIsNone(report["observed"]["frequency_hz"])
        data["observed_period_s"] = 1.1
        self.assertEqual(analyze_cfd_log(data, LOG)["missing_inputs"], [])
        data["diameter_m"] = -1
        with self.assertRaises(InputError):
            analyze_cfd_log(data, LOG)
        data["diameter_m"] = None
        with self.assertRaisesRegex(InputError, "invalid or unlocated residual"):
            analyze_cfd_log(data, LOG + b"Time = 3\nGAMG: Solving for p, Initial residual = nan, Final residual = 0.1\n")

    def test_incomplete_configuration_rules_do_not_block_other_rules(self):
        data = config_request()
        del data["rules"][0]["expected"]
        data["rules"][1]["operator"] = None
        report = review_cfd_configuration(data, DICT)
        self.assertEqual(report["missing_inputs"], ["rules[0].expected", "rules[1].operator"])
        self.assertEqual(report["rules"][0]["actual"], "fireFoam")
        self.assertEqual(report["rules"][0]["comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["rules"][1]["comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["rules"][2]["comparison"], "differs")
        self.assertEqual(report["rules"][3]["comparison"], "missing")
        data["rules"][0]["expected"] = "fireFoam"
        data["rules"][1]["operator"] = "equals"
        report = review_cfd_configuration(data, DICT)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["rules"][0]["comparison"], "matches")
        data["rules"][1]["operator"] = None
        data["rules"][1]["expected"] = []
        with self.assertRaises(InputError):
            review_cfd_configuration(data, DICT)
        data["rules"][1]["expected"] = "yes"
        data["rules"][1]["operator"] = "unsupported"
        with self.assertRaises(InputError):
            review_cfd_configuration(data, DICT)

    def test_mesh_treatment_identity_and_window(self):
        data = mesh_request()
        result = review_cfd_mesh(data)
        expected = (30.1e6 / (1.204 * 1005 * 293.15 * math.sqrt(9.81))) ** 0.4
        self.assertAlmostEqual(result["characteristic_diameter_m"], expected)
        self.assertTrue(result["index_within_supplied_band"])
        self.assertTrue(result["resolved_tke"]["window_meets_limit"])
        self.assertEqual(result["les_evidence_applicable_to_run"], "possible_unverified")
        data["run_treatment"] = "RANS"
        data["resolved_tke"]["averaging_periods"] = 3
        result = review_cfd_mesh(data)
        self.assertEqual(result["les_evidence_applicable_to_run"], "not_established")
        self.assertFalse(result["resolved_tke"]["window_meets_limit"])
        data["run_mesh_id"] = "other"
        self.assertEqual(review_cfd_mesh(data)["mesh_identity"], "different")
        data["run_mesh_id"] = None
        self.assertEqual(review_cfd_mesh(data)["mesh_identity"], "unknown")
        data["resolved_tke"]["fraction"] = 1.2
        with self.assertRaises(InputError):
            review_cfd_mesh(data)

    def test_refined_scale_and_reported_basis(self):
        data = mesh_request()
        data["refinement"] = {"background_cell_m": 0.5, "additional_levels": 2,
                              "linear_factor_per_level": 2, "source": "mesh study"}
        data["reported_basis"] = {"diameter_m": 3.76, "source": "report appendix"}
        result = review_cfd_mesh(data)
        refinement = result["refinement"]
        self.assertEqual(refinement["nominal_local_cell_m"], 0.125)
        self.assertEqual(refinement["representative_scale_review"], "required")
        self.assertAlmostEqual(refinement["nominal_local_resolution_index"], result["resolution_index"] * 4)
        self.assertTrue(result["index_within_supplied_band"])
        self.assertFalse(refinement["local_index_within_supplied_band"])
        self.assertAlmostEqual(result["reported_basis"]["calculated_minus_reported_m"],
                               result["characteristic_diameter_m"] - 3.76)
        data["refinement"]["additional_levels"] = 0
        self.assertEqual(review_cfd_mesh(data)["refinement"]["representative_scale_review"],
                         "no_scale_difference_reported")
        data["refinement"]["additional_levels"] = True
        with self.assertRaises(InputError):
            review_cfd_mesh(data)

    def test_missing_band_and_tke_inputs_preserve_independent_results(self):
        data = mesh_request()
        data["refinement"] = {"background_cell_m": 0.5, "additional_levels": 1,
                              "linear_factor_per_level": 2, "source": "mesh study"}
        data["ambient_scenarios"] = [{"id": "warm", "temperature_k": 300, "density_kg_m3": 1.2,
                                      "source": "synthetic"}]
        del data["index_min"]
        data["resolved_tke"]["fraction"] = None
        result = review_cfd_mesh(data)
        self.assertEqual(result["missing_inputs"], ["index_min", "resolved_tke.fraction"])
        self.assertGreater(result["resolution_index"], 0)
        self.assertIsNone(result["index_within_supplied_band"])
        self.assertIsNone(result["refinement"]["local_index_within_supplied_band"])
        self.assertIsNone(result["ambient_scenarios"][0]["index_within_supplied_band"])
        self.assertIsNone(result["resolved_tke"]["fraction_meets_limit"])
        self.assertTrue(result["resolved_tke"]["window_meets_limit"])
        data["index_min"] = 5
        data["resolved_tke"]["fraction"] = 0.84
        del data["resolved_tke"]["minimum_periods"]
        result = review_cfd_mesh(data)
        self.assertTrue(result["index_within_supplied_band"])
        self.assertTrue(result["resolved_tke"]["fraction_meets_limit"])
        self.assertIsNone(result["resolved_tke"]["window_meets_limit"])
        data["resolved_tke"]["minimum_periods"] = 10
        self.assertEqual(review_cfd_mesh(data)["missing_inputs"], [])
        data["index_max"] = 4
        with self.assertRaises(InputError):
            review_cfd_mesh(data)
        data["index_max"] = None
        data["resolved_tke"]["minimum_fraction"] = 1.2
        with self.assertRaises(InputError):
            review_cfd_mesh(data)

    def test_probe_membership_requires_region_bounds(self):
        data = mesh_request()
        data["probe_region"] = {"height_fraction_dstar": 0.75, "radial_distance_m": 0,
                                "region_radius_m": None, "region_height_m": None,
                                "source": "study and region bounds"}
        result = review_cfd_mesh(data)
        self.assertEqual(result["probe_region"]["position"], "unknown")
        self.assertAlmostEqual(result["probe_region"]["height_above_source_m"],
                               0.75 * result["characteristic_diameter_m"])
        data["probe_region"].update(region_radius_m=1, region_height_m=4)
        self.assertEqual(review_cfd_mesh(data)["probe_region"]["position"], "inside")
        data["probe_region"].update(radial_distance_m=2, region_height_m=None)
        self.assertEqual(review_cfd_mesh(data)["probe_region"]["position"], "outside")

    def test_ambient_sensitivity_requires_explicit_paired_density(self):
        data = mesh_request()
        data["ambient_scenarios"] = [
            {"id": "hot_fixed_density", "temperature_k": 315.15, "density_kg_m3": 1.204,
             "source": "temperature envelope and assumed fixed density"},
            {"id": "hot_fixed_pressure", "temperature_k": 315.15,
             "density_kg_m3": 1.204 * 293.15 / 315.15,
             "source": "illustrative ideal-gas fixed-pressure assumption"},
        ]
        result = review_cfd_mesh(data)
        fixed_density, fixed_pressure = result["ambient_scenarios"]
        self.assertLess(fixed_density["characteristic_diameter_m"], result["characteristic_diameter_m"])
        self.assertAlmostEqual(fixed_pressure["characteristic_diameter_m"],
                               result["characteristic_diameter_m"])
        del data["ambient_scenarios"][0]["density_kg_m3"]
        with self.assertRaises(InputError):
            review_cfd_mesh(data)

    def test_runtime_assumptions_and_margins(self):
        data = runtime_request()
        result = estimate_cfd_runtime(data)
        self.assertEqual(result["projected_case_wall_s"], 13500)
        self.assertEqual(result["projected_matrix_wall_s"], 54000)
        self.assertEqual(result["basis_status"], "unknown")
        self.assertAlmostEqual(result["courant"]["margin"], 0.01)
        data["conditions"][1]["status"] = "met"
        self.assertEqual(estimate_cfd_runtime(data)["basis_status"], "met_by_caller")
        data["courant"]["observed"] = 0.91
        self.assertEqual(estimate_cfd_runtime(data)["basis_status"], "not_met")
        data["case_count"] = True
        with self.assertRaises(InputError):
            estimate_cfd_runtime(data)

    def test_runtime_missing_inputs_do_not_hide_known_checks(self):
        data = runtime_request()
        data["conditions"][1]["status"] = "met"
        del data["case_count"]
        data["time_step"]["observed"] = None
        report = estimate_cfd_runtime(data)
        self.assertEqual(report["missing_inputs"], ["case_count", "time_step.observed"])
        self.assertEqual(report["projected_case_wall_s"], 13500)
        self.assertIsNone(report["projected_matrix_wall_s"])
        self.assertIsNone(report["time_step"]["within_limit"])
        self.assertTrue(report["courant"]["within_limit"])
        self.assertEqual(report["basis_status"], "unknown")
        data["courant"]["observed"] = 0.91
        self.assertEqual(estimate_cfd_runtime(data)["basis_status"], "not_met")
        data["courant"]["observed"] = 0.89
        data["time_step"]["observed"] = 0.003
        data["case_count"] = 4
        report = estimate_cfd_runtime(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["projected_matrix_wall_s"], 54000)
        self.assertEqual(report["basis_status"], "met_by_caller")
        data["benchmark_simulated_s"] = None
        report = estimate_cfd_runtime(data)
        self.assertIsNone(report["projected_case_wall_s"])
        self.assertIsNone(report["projected_matrix_wall_s"])
        self.assertTrue(report["time_step"]["within_limit"])
        data["time_step"]["limit"] = -1
        with self.assertRaises(InputError):
            estimate_cfd_runtime(data)
        data["time_step"]["limit"] = 0.01
        data["benchmark_simulated_s"] = 40
        for field in ("benchmark_wall_s", "target_simulated_s"):
            original = data.pop(field)
            report = estimate_cfd_runtime(data)
            self.assertIn(field, report["missing_inputs"])
            self.assertIsNone(report["projected_case_wall_s"])
            data[field] = original
        data["time_step"]["observed"] = 0
        self.assertTrue(estimate_cfd_runtime(data)["time_step"]["within_limit"])
        data["case_count"] = 0
        with self.assertRaises(InputError):
            estimate_cfd_runtime(data)

    def test_dispatch_and_protect_sources(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.files = {"log.yaml": yaml.safe_dump(log_request()).encode(), "log.txt": LOG,
                              "config.yaml": yaml.safe_dump(config_request()).encode(), "controlDict": DICT,
                              "mesh.yaml": yaml.safe_dump(mesh_request()).encode(),
                              "runtime.yaml": yaml.safe_dump(runtime_request()).encode()}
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
        for tool, path in (("analyze_cfd_log", "log.yaml"), ("review_cfd_configuration", "config.yaml"),
                           ("review_cfd_mesh", "mesh.yaml"), ("estimate_cfd_runtime", "runtime.yaml")):
            output = tool + ".json"
            message = asyncio.run(agent.run_tool(tool, {"input_path": path, "output_path": output}))
            self.assertIn("Checker status: partial", message)
            self.assertEqual(json.loads(session.writes[output])["status"], "partial")
        message = asyncio.run(agent.run_tool("review_cfd_configuration",
                             {"input_path": "config.yaml", "output_path": "./controlDict"}))
        self.assertIn("output_path must differ", message)
        self.assertNotIn("./controlDict", session.writes)
        partial = mesh_request()
        partial["index_max"] = None
        partial["resolved_tke"]["averaging_periods"] = None
        session.files["partial_mesh.yaml"] = yaml.safe_dump(partial).encode()
        asyncio.run(agent.run_tool("review_cfd_mesh",
                    {"input_path": "partial_mesh.yaml", "output_path": "partial_mesh.json"}))
        report = json.loads(session.writes["partial_mesh.json"])
        self.assertIsNone(report["index_within_supplied_band"])
        self.assertTrue(report["resolved_tke"]["fraction_meets_limit"])
        self.assertIsNone(report["resolved_tke"]["window_meets_limit"])
        runtime = runtime_request()
        del runtime["case_count"]
        runtime["courant"]["limit"] = None
        session.files["partial_runtime.yaml"] = yaml.safe_dump(runtime).encode()
        asyncio.run(agent.run_tool("estimate_cfd_runtime",
                    {"input_path": "partial_runtime.yaml", "output_path": "partial_runtime.json"}))
        report = json.loads(session.writes["partial_runtime.json"])
        self.assertEqual(report["projected_case_wall_s"], 13500)
        self.assertIsNone(report["projected_matrix_wall_s"])
        self.assertIsNone(report["courant"]["within_limit"])
        partial_log = log_request()
        partial_log["diameter_m"] = None
        session.files["partial_log.yaml"] = yaml.safe_dump(partial_log).encode()
        asyncio.run(agent.run_tool("analyze_cfd_log",
                    {"input_path": "partial_log.yaml", "output_path": "partial_log.json"}))
        report = json.loads(session.writes["partial_log.json"])
        self.assertEqual(report["missing_inputs"], ["diameter_m"])
        self.assertEqual(report["residuals"][0]["sample_count"], 2)
        self.assertIsNone(report["expected_period_s"])
        partial_config = config_request()
        partial_config["rules"][0]["expected"] = None
        session.files["partial_config.yaml"] = yaml.safe_dump(partial_config).encode()
        asyncio.run(agent.run_tool("review_cfd_configuration",
                    {"input_path": "partial_config.yaml", "output_path": "partial_config.json"}))
        report = json.loads(session.writes["partial_config.json"])
        self.assertEqual(report["rules"][0]["comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(report["rules"][0]["actual"], "fireFoam")
        self.assertEqual(report["rules"][1]["comparison"], "differs")


if __name__ == "__main__":
    unittest.main()
