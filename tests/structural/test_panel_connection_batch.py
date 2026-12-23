"""Tests for traceable partial panel-connection batch reports."""

import asyncio
import copy
import hashlib
import json
import unittest
from io import BytesIO

import yaml
from openpyxl import load_workbook

from engineering.structural.diaphragms.panel_connection_batch import (
    create_panel_connection_review_workbook, screen_panel_connection_batch,
)
from engineering.structural.steel_beams.beam_checks import InputError
from harness import Agent


def example():
    criteria = {"basis": "ASD", "embed_capacity_kip": 4.2, "max_embed_spacing_ft": 8,
                "minimum_embeds": 2, "base_capacity_kip_per_ft": 1.4,
                "tie_down_capacity_kip": 88, "unit_weight_kip_per_ft3": 0.15,
                "dead_load_factor": 0.6, "evidence": "synthetic criteria"}
    panels = [
        {"panel_id": ident, "wall_id": wall,
         "geometry": {"length_ft": 10, "thickness_in": 8, "top_ft": 22, "deck_ft": 20,
                      "evidence": "synthetic geometry"},
         "embeds": {"locations_ft": None, "evidence": "layout unknown"},
         "tie_down": {"pair_provided": None, "evidence": "tie unknown"}}
        for ident, wall in (("A", "S"), ("B", "E"))
    ]
    config = {"evidence": "=synthetic", "analysis_path": "analysis.json", "pier_report_path": "piers.json",
              "case_basis": "ASD", "case_basis_evidence": "synthetic ASD loads",
              "expected_cases": ["W01", "W02"], "expected_cases_evidence": "synthetic cases",
              "criteria": criteria, "panels": panels}
    legs = [
        {"id": ident, "panel": panel, "wall": wall, "status": "mapped", "s0_ft": start, "s1_ft": end,
         "node": node, "thickness_in": 8, "k_kip_per_in": 10}
        for ident, panel, wall, node, start, end in (
            ("a1", "A", "S", [0, 0], 0, 4), ("a2", "A", "S", [1, 0], 6, 10),
            ("b1", "B", "E", [2, 0], 0, 10))
    ]
    springs = [{"id": leg["id"], "node": leg["node"],
                "axis": "y" if leg["panel"] == "B" else "x", "k_kip_per_in": 10} for leg in legs]
    pier = {"status": "partial", "mapping_status": "mapped", "unresolved_leg_ids": [],
            "mesh_size_ft": 5, "deck_height_ft": 20, "legs": legs, "springs": springs}
    cases = []
    for name, forces in (("W01", [4, -3, -2]), ("W02", [-7, 2, 5])):
        cases.append({"name": name, "evidence": "synthetic case", "spring_reactions": [
            {"id": spring["id"], "node": spring["node"], "axis": spring["axis"], "reaction_kips": force}
            for spring, force in zip(springs, forces)]})
    analysis = {"status": "partial", "mesh_size_ft": 5, "load_cases": cases}
    return config, analysis, pier


def run(config, analysis, pier):
    return screen_panel_connection_batch(config, json.dumps(analysis).encode(), json.dumps(pier).encode())


def weld_review():
    fields = {"weld_type": "fillet", "size_in": 0.25, "electrode": "E70XX",
              "visual_inspection_scope": "all field welds", "magnetic_particle_scope": "E1 welds",
              "magnetic_particle_fraction": 0.1}
    return {"requirements": {**fields, "evidence": "synthetic requirements"},
            "proposed": {key: None for key in fields} | {"evidence": "=not established"}}


class PanelConnectionBatchTests(unittest.TestCase):
    def test_signed_coincident_sums_and_unknown_details(self):
        config, analysis, pier = example()
        report = run(config, analysis, pier)
        a, b = report["panels"]
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["sources"]["analysis"]["sha256"], hashlib.sha256(json.dumps(analysis).encode()).hexdigest())
        self.assertEqual([case["panel_shear_kip"] for case in a["load_cases"]], [1, -5])
        self.assertEqual([case["panel_shear_kip"] for case in b["load_cases"]], [-2, 5])
        self.assertEqual(a["spring_reactions"][0]["reactions"][1]["reaction_kips"], -3)
        self.assertEqual(a["load_cases"][0]["embed_group"]["status"], "not_evaluated")
        self.assertEqual(a["load_cases"][0]["stability"]["status"], "not_evaluated")
        self.assertEqual(a["load_cases"][0]["base_shear"]["status"], "pass")

    def test_rejects_missing_inconsistent_and_duplicate_inputs(self):
        changes = [
            (lambda c, a, p: a["load_cases"].pop(), "match expected_cases"),
            (lambda c, a, p: a["load_cases"][0]["spring_reactions"].pop(), "match the mapped"),
            (lambda c, a, p: a["load_cases"][0]["spring_reactions"][0].update(node=[2, 0]), "node does not match"),
            (lambda c, a, p: a["load_cases"][0]["spring_reactions"][0].update(axis="y"), "axis does not match"),
            (lambda c, a, p: p.update(mapping_status="inconclusive_node_ties"), "fully mapped"),
            (lambda c, a, p: p.update(mesh_size_ft=10), "different mesh sizes"),
            (lambda c, a, p: c["panels"][0]["geometry"].update(thickness_in=9), "thickness differs"),
            (lambda c, a, p: c["panels"][0]["geometry"].update(length_ft=9), "leg extents"),
            (lambda c, a, p: p["legs"][1].update(s0_ft=3), "leg extents"),
            (lambda c, a, p: c["panels"][0]["geometry"].update(deck_ft=19), "deck height differs"),
            (lambda c, a, p: c["panels"][0].update(wall_id="E"), "wall does not match"),
            (lambda c, a, p: c["panels"].pop(), "match the panel IDs"),
            (lambda c, a, p: p["springs"][0].update(k_kip_per_in=11), "different stiffnesses"),
            (lambda c, a, p: c["expected_cases"].append("W01"), "distinct case names"),
            (lambda c, a, p: c.update(case_basis="LRFD"), "must be ASD"),
        ]
        for change, message in changes:
            config, analysis, pier = example()
            change(config, analysis, pier)
            with self.subTest(message=message), self.assertRaisesRegex(InputError, message):
                run(config, analysis, pier)

    def test_workbook_keeps_unknowns_and_untrusted_text(self):
        config, analysis, pier = example()
        workbook = load_workbook(BytesIO(create_panel_connection_review_workbook(
            config, json.dumps(analysis).encode(), json.dumps(pier).encode())))
        self.assertEqual(workbook["Review"]["B2"].value, "=synthetic")
        self.assertEqual(workbook["Review"]["B2"].data_type, "s")
        self.assertIsNone(workbook["Panels"]["H2"].value)
        self.assertEqual(workbook["Panels"]["I2"].value, "not_evaluated")
        self.assertEqual(workbook["Panel cases"]["C2"].value, 1)
        self.assertIsNone(workbook["Panel cases"]["D2"].value)
        self.assertEqual(workbook["Panel cases"]["E2"].value, "not_evaluated")
        self.assertEqual(workbook["Spring reactions"].max_row, 7)

    def test_missing_criteria_propagate_to_panels_and_workbook(self):
        config, analysis, pier = example()
        del config["criteria"]["base_capacity_kip_per_ft"]
        report = run(config, analysis, pier)
        self.assertIn("criteria.base_capacity_kip_per_ft", report["panels"][0]["missing_inputs"])
        self.assertEqual(report["panels"][0]["load_cases"][0]["base_shear"]["status"], "not_evaluated")
        workbook = load_workbook(BytesIO(create_panel_connection_review_workbook(
            config, json.dumps(analysis).encode(), json.dumps(pier).encode())))
        self.assertIn("criteria.base_capacity_kip_per_ft", workbook["Panels"]["P2"].value)
        self.assertEqual(workbook["Panel cases"]["G2"].value, "not_evaluated")

    def test_missing_panel_evidence_propagates_to_batch_and_workbook(self):
        config, analysis, pier = example()
        config["panels"][0]["geometry"]["evidence"] = None
        report = run(config, analysis, pier)
        first, second = report["panels"]
        self.assertIn("geometry.evidence", first["missing_inputs"])
        self.assertEqual(first["load_cases"][0]["panel_shear_kip"], 1)
        self.assertEqual(first["load_cases"][0]["base_shear"]["status"], "not_evaluated")
        self.assertEqual(second["load_cases"][0]["base_shear"]["status"], "pass")
        workbook = load_workbook(BytesIO(create_panel_connection_review_workbook(
            config, json.dumps(analysis).encode(), json.dumps(pier).encode())))
        self.assertIn("geometry.evidence", workbook["Panels"]["P2"].value)
        self.assertEqual(workbook["Panel cases"]["G2"].value, "not_evaluated")
        self.assertEqual(workbook["Panel cases"]["G4"].value, "pass")

    def test_weld_review_preserves_unknowns_and_compares_only_supplied_notation(self):
        config, analysis, pier = example()
        config["weld_review"] = weld_review()
        config["weld_review"]["proposed"].update(
            weld_type="FILLET", size_in=0.25, electrode="E7018",
            magnetic_particle_fraction=0.05)
        review = run(config, analysis, pier)["weld_review"]
        rows = {row["field"]: row for row in review["comparisons"]}
        self.assertEqual(rows["weld_type"]["comparison"], "matches_notation")
        self.assertEqual(rows["size_in"]["comparison"], "matches_value")
        self.assertEqual(rows["electrode"]["comparison"], "different_notation")
        self.assertEqual(rows["magnetic_particle_fraction"]["comparison"], "different_value")
        self.assertEqual(rows["visual_inspection_scope"]["comparison"], "not_provided")
        workbook = load_workbook(BytesIO(create_panel_connection_review_workbook(
            config, json.dumps(analysis).encode(), json.dumps(pier).encode())))
        sheet = workbook["Weld detail review"]
        self.assertEqual(sheet["B3"].value, 0.25)
        self.assertIsNone(sheet["C5"].value)
        self.assertEqual(sheet["D5"].value, "not_provided")
        self.assertEqual(sheet["B9"].value, "=not established")
        self.assertEqual(sheet["B9"].data_type, "s")

    def test_weld_review_rejects_invalid_values_without_output(self):
        config, analysis, pier = example()
        config["weld_review"] = weld_review()
        for field, value in (("size_in", 0), ("magnetic_particle_fraction", 1.01),
                             ("magnetic_particle_fraction", True), ("electrode", "")):
            invalid = copy.deepcopy(config)
            invalid["weld_review"]["requirements"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(InputError):
                run(invalid, analysis, pier)
        config["weld_review"]["proposed"]["magnetic_particle_fraction"] = -0.1

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return {"input": yaml.safe_dump(config).encode(), "analysis.json": json.dumps(analysis).encode(),
                        "piers.json": json.dumps(pier).encode()}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "create_panel_connection_review_workbook", {"input_path": "input", "output_path": "out"}))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})

    def test_harness_dispatch_and_no_output_on_failure(self):
        config, analysis, pier = example()

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return {"input": yaml.safe_dump(config).encode(), "analysis.json": json.dumps(analysis).encode(),
                        "piers.json": json.dumps(pier).encode()}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        for name in ("screen_panel_connection_batch", "create_panel_connection_review_workbook"):
            message = asyncio.run(Agent(session).run_tool(name, {"input_path": "input", "output_path": "out"}))
            self.assertIn("panel review only", message)
            self.assertIn("out", session.writes)
            session.writes.clear()
        analysis["load_cases"] = copy.deepcopy(analysis["load_cases"][:1])
        message = asyncio.run(Agent(session).run_tool(
            "create_panel_connection_review_workbook", {"input_path": "input", "output_path": "out"}))
        self.assertIn("error:", message)
        self.assertEqual(session.writes, {})


if __name__ == "__main__":
    unittest.main()
