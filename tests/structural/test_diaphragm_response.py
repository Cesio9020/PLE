"""Tests for partial wall-load and support-relative drift review."""

import asyncio
import copy
import json
import unittest
from io import BytesIO

import yaml
from openpyxl import load_workbook

from engineering.structural.diaphragms.diaphragm_response import (
    create_diaphragm_response_workbook, review_diaphragm_response,
)
from engineering.structural.steel_beams.beam_checks import InputError
from harness import Agent


def example():
    extraction = {
        "evidence": "synthetic", "report_path": "analysis.json", "station_fractions": [0.25, 0.5, 0.75],
        "walls": [
            {"id": "S", "axis": "x", "fixed_ft": 0, "start_ft": 0, "end_ft": 10,
             "spring_ids": ["a", "b"], "evidence": "synthetic"},
            {"id": "E", "axis": "y", "fixed_ft": 10, "start_ft": 0, "end_ft": 5,
             "spring_ids": ["c"], "evidence": "synthetic"},
        ],
        "bar_groups": [{"id": "chord", "bar_ids": ["bar"], "evidence": "synthetic"}],
    }
    config = {
        "evidence": "=synthetic", "extraction": extraction, "model_path": "model.json",
        "wind_report_path": "wind.json", "case_basis": "ASD", "case_basis_evidence": "synthetic ASD",
        "expected_cases": ["W01"], "expected_cases_evidence": "synthetic case list",
        "wall_panels": [
            {"line": "S", "evidence": "synthetic", "panels": [
                {"id": "S1", "start_ft": 0, "end_ft": 4, "evidence": "synthetic"},
                {"id": "S2", "start_ft": 4, "end_ft": 10, "evidence": "synthetic"}]},
            {"line": "E", "evidence": "synthetic", "panels": [
                {"id": "E1", "start_ft": 0, "end_ft": 5, "evidence": "synthetic"}]},
        ],
    }
    springs = [
        {"id": "a", "node": [0, 0], "axis": "x", "k_kip_per_in": 1},
        {"id": "b", "node": [2, 0], "axis": "x", "k_kip_per_in": 3},
        {"id": "c", "node": [2, 1], "axis": "y", "k_kip_per_in": 2},
    ]
    loads = [{"node": [0, 0], "x_kips": 1, "y_kips": 0}]
    model = {"mesh_size_ft": 5, "cells": [{"grid": [0, 0]}, {"grid": [1, 0]}], "bars": [{"id": "bar"}],
             "springs": springs, "load_cases": [{"name": "W01", "nodal_loads": copy.deepcopy(loads)}]}
    displacements = [
        {"node": node, "x_in": x, "y_in": y}
        for node, x, y in (([0, 0], 1, 0), ([1, 0], 0, 0), ([2, 0], 3, 0),
                           ([0, 1], -1, -1), ([1, 1], 0, 0), ([2, 1], 0, 2))
    ]
    reactions = [{"id": s["id"], "node": s["node"], "axis": s["axis"], "reaction_kips": value}
                 for s, value in zip(springs, (-1, -9, -4))]
    analysis = {"status": "partial", "mesh_size_ft": 5, "load_cases": [
        {"name": "W01", "evidence": "synthetic", "nodal_displacements": displacements,
         "spring_reactions": reactions,
         "cell_unit_shears": [{"grid": [0, 0], "unit_shear_plf": -3},
                              {"grid": [1, 0], "unit_shear_plf": 7}],
         "bar_axial_forces": [{"id": "bar", "axial_force_kips": 8}]}]}
    wind = {"status": "partial", "load_cases": [{
        "name": "W01", "evidence": "synthetic", "nodal_loads": loads,
        "panels": [{"panel_id": ident, "wall_id": wall, "roof_line_load_plf": value}
                   for ident, wall, value in (("S1", "S", 5), ("S2", "S", -2), ("E1", "E", 4))],
        "patches": [{"patch_id": ident + "-B1", "panel_id": ident, "wall_id": wall, "roof_force_lb": force}
                    for ident, wall, force in (("S1", "S", 20), ("S2", "S", -12), ("E1", "E", 20))],
    }]}
    return config, analysis, model, wind


def encode(value):
    return json.dumps(value).encode()


class DiaphragmResponseTests(unittest.TestCase):
    def test_signed_wall_sum_and_weighted_support_drift(self):
        config, analysis, model, wind = example()
        report = review_diaphragm_response(config, encode(analysis), encode(model), encode(wind))
        case = report["load_cases"][0]
        self.assertEqual(case["wall_line_loads"][0]["signed_roof_force_lb"], 8)
        self.assertEqual(case["wall_line_loads"][0]["line_load_plf"], 0.8)
        self.assertEqual(case["wall_line_loads"][1]["line_load_plf"], 4)
        self.assertAlmostEqual(case["drift"][0]["support_mean_in"], 2.5)
        self.assertAlmostEqual(case["drift"][0]["deflection_in"], 3.5)
        self.assertEqual(case["drift"][1]["support_mean_in"], 2)
        self.assertEqual(case["drift"][1]["deflection_in"], 3)
        self.assertEqual(report["extraction"]["load_cases"][0]["stations"][1]["comparison"],
                         "inconclusive_tied_cells")

    def test_incomplete_or_inconsistent_reports_are_rejected(self):
        changes = [
            (lambda c, a, m, w: c["expected_cases"].append("W02"), "must match expected_cases"),
            (lambda c, a, m, w: m.update(mesh_size_ft=10), "mesh sizes differ"),
            (lambda c, a, m, w: m["cells"].append({"grid": [3, 0]}), "cell shears must match"),
            (lambda c, a, m, w: m["bars"].append({"id": "extra"}), "bar forces must match"),
            (lambda c, a, m, w: m["load_cases"][0]["nodal_loads"][0].update(x_kips=2), "nodal loads differ"),
            (lambda c, a, m, w: a["load_cases"][0]["nodal_displacements"].pop(), "displacement nodes must match"),
            (lambda c, a, m, w: a["load_cases"][0]["spring_reactions"][0].update(reaction_kips=0), "inconsistent"),
            (lambda c, a, m, w: c["wall_panels"][0]["panels"][0].update(end_ft=3), "without gaps"),
            (lambda c, a, m, w: w["load_cases"][0]["patches"][0].update(roof_force_lb=19), "patch forces disagree"),
            (lambda c, a, m, w: w["load_cases"][0]["panels"].pop(), "wind panels must match"),
            (lambda c, a, m, w: m["springs"].append({**m["springs"][0], "id": "unassigned"}), "exactly once"),
            (lambda c, a, m, w: c.update(case_basis="LRFD"), "must be ASD"),
        ]
        for change, message in changes:
            config, analysis, model, wind = example()
            change(config, analysis, model, wind)
            with self.subTest(message=message), self.assertRaisesRegex(InputError, message):
                review_diaphragm_response(config, encode(analysis), encode(model), encode(wind))

    def test_multiple_cases_remain_separate(self):
        config, analysis, model, wind = example()
        config["expected_cases"].append("W02")
        for report in (analysis, model, wind):
            second = copy.deepcopy(report["load_cases"][0])
            second["name"] = "W02"
            report["load_cases"].append(second)
        wind["load_cases"][1]["panels"][0]["roof_line_load_plf"] = 10
        wind["load_cases"][1]["patches"][0]["roof_force_lb"] = 40
        result = review_diaphragm_response(config, encode(analysis), encode(model), encode(wind))
        self.assertEqual([case["wall_line_loads"][0]["line_load_plf"] for case in result["load_cases"]],
                         [0.8, 2.8])
        wind["load_cases"][1]["patches"][0]["patch_id"] = "other"
        with self.assertRaisesRegex(InputError, "patch inventory differs"):
            review_diaphragm_response(config, encode(analysis), encode(model), encode(wind))

    def test_workbook_preserves_unresolved_station(self):
        config, analysis, model, wind = example()
        config["extraction"]["evidence"] = "=untrusted text"
        workbook = load_workbook(BytesIO(create_diaphragm_response_workbook(
            config, encode(analysis), encode(model), encode(wind))))
        self.assertEqual(workbook["Review"]["B2"].data_type, "s")
        self.assertIsNone(workbook["Station shears"]["D3"].value)
        self.assertEqual(workbook["Station shears"]["E3"].value, "inconclusive_tied_cells")
        self.assertEqual(workbook["Wall line loads"]["D2"].value, 0.8)
        self.assertEqual(workbook["Relative drift"]["D2"].value, 3.5)

    def test_harness_dispatch_and_failure_does_not_write(self):
        config, analysis, model, wind = example()

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return {"input": yaml.safe_dump(config).encode(), "analysis.json": encode(analysis),
                        "model.json": encode(model), "wind.json": encode(wind)}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        for name in ("review_diaphragm_response", "create_diaphragm_response_workbook"):
            message = asyncio.run(Agent(session).run_tool(name, {"input_path": "input", "output_path": "out"}))
            self.assertIn("partial", message)
            self.assertIn("out", session.writes)
            session.writes.clear()
        wind["load_cases"][0]["patches"] = copy.deepcopy(wind["load_cases"][0]["patches"][:-1])
        message = asyncio.run(Agent(session).run_tool(
            "create_diaphragm_response_workbook", {"input_path": "input", "output_path": "out"}))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})


if __name__ == "__main__":
    unittest.main()
