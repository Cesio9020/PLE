"""Tests for rectangular pure-shear roof panels and generated load cases."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.diaphragms.roof_shear_model import solve_roof_shear_model
from harness import Agent


def example():
    return {
        "evidence": "synthetic single-panel check",
        "nx": 1, "ny": 1, "dx_ft": 6, "dy_ft": 30,
        "regularization_k_kip_per_in": 1e-8,
        "panels": [{"grid": [0, 0], "strip_g_prime_kip_per_in": [30, 30]}],
        "bars": [
            {"id": "bottom", "start": [0, 0], "end": [1, 0], "ea_kip": 1000},
            {"id": "top", "start": [0, 1], "end": [1, 1], "ea_kip": 1000},
            {"id": "left", "start": [0, 0], "end": [0, 1], "ea_kip": 1000},
            {"id": "right", "start": [1, 0], "end": [1, 1], "ea_kip": 1000},
        ],
        "springs": [
            {"id": f"{axis}{i}{j}", "node": [i, j], "axis": axis, "k_kip_per_in": 100}
            for axis in ("x", "y") for i in (0, 1) for j in (0, 1)
        ],
        "load_cases": [
            {"name": "x-area", "evidence": "synthetic", "direction": "x",
             "distribution": "area", "force_kip": 12, "eccentricity_ft": 3},
            {"name": "y-edge", "evidence": "synthetic", "direction": "y",
             "distribution": "opposite_edges", "force_kip": 20, "eccentricity_ft": -1},
        ],
    }


class RoofShearModelTests(unittest.TestCase):
    def test_force_and_torsion_equilibrium_for_both_load_distributions(self):
        result = solve_roof_shear_model(example())
        self.assertEqual(result["status"], "partial")
        for case, expected_moment in zip(result["load_cases"], (36, -20)):
            self.assertAlmostEqual(case["applied_moment_kip_ft"], expected_moment)
            self.assertLess(max(abs(v) for v in case["force_equilibrium_residual_kip"]), 1e-9)
            self.assertLess(abs(case["moment_equilibrium_residual_kip_ft"]), 1e-8)
            self.assertEqual(case["load_path_status"], "within_2_percent_screen")
            moment = sum(
                ((s["node"][0] * 6 - 3) if s["axis"] == "y" else
                 -(s["node"][1] * 30 - 15)) * s["reaction_kip"]
                for s in case["spring_reactions"])
            self.assertAlmostEqual(moment, -expected_moment, delta=1e-6)

    def test_single_panel_shear_and_series_stiffness(self):
        data = example()
        data["bars"] = []
        data["springs"] = [s for s in data["springs"]
                           if s["axis"] == "y" or s["node"][1] == 0]
        data["load_cases"] = [{"name": "x", "evidence": "synthetic", "direction": "x",
                               "distribution": "area", "force_kip": 12, "eccentricity_ft": 0}]
        uniform = solve_roof_shear_model(data)["load_cases"][0]
        # Half the total area force enters at the unsprung top edge: 6 kip / 6 ft.
        self.assertAlmostEqual(uniform["panel_unit_shears"][0]["unit_shear_plf"], 1000, delta=1e-4)
        data["panels"][0]["strip_g_prime_kip_per_in"] = [12, 24]
        mixed = solve_roof_shear_model(data)["load_cases"][0]
        self.assertAlmostEqual(mixed["panel_unit_shears"][0]["effective_g_prime_kip_per_in"], 16)
        self.assertAlmostEqual(mixed["panel_unit_shears"][0]["unit_shear_plf"], 1000, delta=1e-4)
        self.assertGreater(mixed["nodal_displacements"][2]["x_in"],
                           uniform["nodal_displacements"][2]["x_in"])

    def test_disconnected_panel_flags_regularization_load_path(self):
        data = example()
        data["bars"] = []
        data["springs"] = [s for s in data["springs"]
                           if s["axis"] == "y" or s["node"][1] == 0]
        data["panels"][0]["strip_g_prime_kip_per_in"] = [30, 0]
        result = solve_roof_shear_model(data)["load_cases"][0]
        self.assertIsNone(result["panel_unit_shears"][0]["unit_shear_plf"])
        self.assertEqual(result["load_path_status"], "review_required")
        self.assertGreater(result["regularization_fraction_of_applied_force"], 0.02)

    def test_opening_screen_flags_interior_elements_but_not_boundary_contact(self):
        data = {
            "evidence": "synthetic opening", "nx": 2, "ny": 2, "dx_ft": 6, "dy_ft": 6,
            "regularization_k_kip_per_in": 1e-8,
            "panels": [{"grid": [i, j], "strip_g_prime_kip_per_in": [30]}
                       for i in range(2) for j in range(2)],
            "bars": [
                {"id": "cross-x", "start": [0, 1], "end": [1, 1], "ea_kip": 1000},
                {"id": "cross-y", "start": [1, 0], "end": [1, 1], "ea_kip": 1000},
                {"id": "edge", "start": [0, 0], "end": [1, 0], "ea_kip": 1000},
            ],
            "springs": [{"id": f"{axis}-{i}-{j}", "node": [i, j], "axis": axis, "k_kip_per_in": 100}
                        for axis in ("x", "y") for i in range(3) for j in range(3)],
            "load_cases": [{"name": "x", "evidence": "synthetic", "direction": "x",
                            "distribution": "area", "force_kip": 12, "eccentricity_ft": 0}],
            "openings": [{"id": "O1", "bounds_ft": [3, 3, 9, 9], "evidence": "synthetic"}],
        }
        review = solve_roof_shear_model(data)["opening_review"]
        self.assertEqual(review["status"], "review_required")
        self.assertEqual(sum(c["kind"] == "active_panel" for c in review["conflicts"]), 4)
        self.assertEqual({c["bar_id"] for c in review["conflicts"] if c["kind"] == "bar_crossing"},
                         {"cross-x", "cross-y"})
        self.assertEqual({c["spring_id"] for c in review["conflicts"] if c["kind"] == "spring_inside"},
                         {"x-1-1", "y-1-1"})
        data["openings"][0]["bounds_ft"] = [0, 0, 6, 6]
        data["panels"][0]["strip_g_prime_kip_per_in"] = [0]
        self.assertEqual(solve_roof_shear_model(data)["opening_review"]["status"],
                         "no_conflicts_detected")
        data["openings"][0]["bounds_ft"] = [0, 0, 6 + 1e-8, 6 + 1e-8]
        self.assertEqual(solve_roof_shear_model(data)["opening_review"]["status"], "review_required")
        data["opening_tolerance_ft"] = 1e-6
        self.assertEqual(solve_roof_shear_model(data)["opening_review"]["status"],
                         "no_conflicts_detected")
        del data["opening_tolerance_ft"]
        del data["openings"]
        self.assertEqual(solve_roof_shear_model(data)["opening_review"]["status"], "not_checked")

    def test_opening_geometry_requires_valid_bounds(self):
        data = example()
        data["openings"] = [{"id": "O1", "bounds_ft": [0, 0, 7, 5], "evidence": "synthetic"}]
        with self.assertRaisesRegex(InputError, "within the roof"):
            solve_roof_shear_model(data)
        data["openings"][0]["bounds_ft"] = [0, 0, 6, 5]
        data["opening_tolerance_ft"] = 2.5
        with self.assertRaisesRegex(InputError, "tolerance is too large"):
            solve_roof_shear_model(data)

    def test_split_framing_bar_preserves_axial_response_and_equilibrium(self):
        data = example()
        data["panels"][0]["strip_g_prime_kip_per_in"] = [0]
        data["bars"] = [data["bars"][0]]
        data["load_cases"][0]["point_loads"] = [
            {"id": "asymmetric", "position_ft": [0, 0], "force_kip": 4,
             "evidence": "synthetic concentrated force"}
        ]
        baseline = solve_roof_shear_model(data)["load_cases"][0]
        self.assertAlmostEqual(baseline["bar_axial_forces"][0]["axial_force_kip"],
                               -4000 / 9200, delta=1e-8)
        split = copy.deepcopy(data)
        split["bars"] = []
        split["framing_nodes"] = [{"id": "mid", "position_ft": [3, 0], "evidence": "synthetic"}]
        split["framing_bars"] = [
            {"id": "left", "start": {"grid": [0, 0]}, "end": {"framing_node": "mid"},
             "ea_kip": 1000, "evidence": "synthetic"},
            {"id": "right", "start": {"framing_node": "mid"}, "end": {"grid": [1, 0]},
             "ea_kip": 1000, "evidence": "synthetic"},
        ]
        case = solve_roof_shear_model(split)["load_cases"][0]
        for before, after in zip(baseline["nodal_displacements"], case["nodal_displacements"]):
            self.assertAlmostEqual(before["x_in"], after["x_in"], delta=1e-7)
            self.assertAlmostEqual(before["y_in"], after["y_in"], delta=1e-7)
        for force in case["bar_axial_forces"]:
            self.assertAlmostEqual(force["axial_force_kip"],
                                   baseline["bar_axial_forces"][0]["axial_force_kip"], delta=1e-6)
        self.assertAlmostEqual(case["moment_equilibrium_residual_kip_ft"], 0, delta=1e-7)
        self.assertEqual(case["framing_node_displacements"][0]["id"], "mid")
        split["panels"][0]["strip_g_prime_kip_per_in"] = [30]
        with self.assertRaisesRegex(InputError, "compatibility is not implemented"):
            solve_roof_shear_model(split)

    def test_extra_framing_crossing_is_reported(self):
        data = example()
        data["panels"][0]["strip_g_prime_kip_per_in"] = [0]
        data["openings"] = [{"id": "O1", "bounds_ft": [2, 10, 4, 20], "evidence": "synthetic"}]
        data["framing_nodes"] = [
            {"id": "a", "position_ft": [0, 15], "evidence": "synthetic"},
            {"id": "b", "position_ft": [6, 15], "evidence": "synthetic"},
        ]
        data["framing_bars"] = [
            {"id": "cross", "start": {"framing_node": "a"}, "end": {"framing_node": "b"},
             "ea_kip": 1000, "evidence": "synthetic"}
        ]
        conflicts = solve_roof_shear_model(data)["opening_review"]["conflicts"]
        self.assertEqual([(c["bar_id"], c["interior_length_ft"]) for c in conflicts], [("cross", 2)])

    def test_small_load_on_an_unsupported_dof_is_not_treated_as_usable(self):
        data = {
            "evidence": "synthetic isolated corner", "nx": 8, "ny": 8, "dx_ft": 6, "dy_ft": 6,
            "element_formulation": "integrated_shear",
            "panels": [{"grid": [i, j], "strip_g_prime_kip_per_in": [0 if (i, j) == (7, 7) else 30]}
                       for i in range(8) for j in range(8)],
            "bars": [], "regularization_k_kip_per_in": 1e-8,
            "springs": [{"id": f"{axis}-{i}-{j}", "axis": axis, "node": [i, j], "k_kip_per_in": 100}
                        for axis in ("x", "y") for i in range(9) for j in range(9)
                        if not (axis == "x" and (i, j) == (8, 8))],
            "load_cases": [{"name": "area", "evidence": "synthetic", "direction": "x",
                            "distribution": "area", "force_kip": 12, "eccentricity_ft": 0}],
        }
        case = solve_roof_shear_model(data)["load_cases"][0]
        self.assertLess(case["regularization_fraction_of_applied_force"], 0.02)
        self.assertEqual(case["load_path_status"], "review_required")
        self.assertTrue(any(d["node"] == (8, 8) and d["axis"] == "x"
                            for d in case["unsupported_loaded_dofs"]))

    def test_additional_point_force_preserves_resultant_and_inherent_moment(self):
        data = example()
        for case in data["load_cases"]:
            case["point_loads"] = [
                {"id": "equipment", "position_ft": [1.5, 6], "force_kip": 4,
                 "evidence": "synthetic equipment force"},
            ]
        xcase, ycase = solve_roof_shear_model(data)["load_cases"]
        self.assertAlmostEqual(xcase["force_kip"], 16)
        self.assertAlmostEqual(xcase["inherent_point_moment_kip_ft"], 36)
        self.assertAlmostEqual(xcase["applied_moment_kip_ft"], 84)
        self.assertAlmostEqual(ycase["force_kip"], 24)
        self.assertAlmostEqual(ycase["inherent_point_moment_kip_ft"], -6)
        self.assertAlmostEqual(ycase["applied_moment_kip_ft"], -30)
        for case in (xcase, ycase):
            self.assertLess(max(abs(v) for v in case["force_equilibrium_residual_kip"]), 1e-9)
            self.assertLess(abs(case["moment_equilibrium_residual_kip_ft"]), 1e-8)
            self.assertEqual(case["load_path_status"], "within_2_percent_screen")
        data["load_cases"][0]["point_loads"][0]["position_ft"] = [7, 6]
        with self.assertRaisesRegex(InputError, "outside the roof"):
            solve_roof_shear_model(data)

    def test_integrated_shear_avoids_a_constant_shear_mechanism(self):
        bars = [
            {"id": f"h-{i}-{j}", "start": [i, j], "end": [i + 1, j], "ea_kip": 200000}
            for j in (0, 2) for i in range(2)
        ] + [
            {"id": f"v-{i}-{j}", "start": [i, j], "end": [i, j + 1], "ea_kip": 90000}
            for i in range(3) for j in range(2)
        ]
        springs = [
            {"id": f"{axis}-{i}-{j}", "axis": axis, "node": [i, j], "k_kip_per_in": 100}
            for axis in ("x", "y") for i in (0, 2) for j in (0, 2)
        ]
        data = {
            "evidence": "synthetic framing", "nx": 2, "ny": 2, "dx_ft": 6, "dy_ft": 6,
            "panels": [{"grid": [i, j], "strip_g_prime_kip_per_in": [30]}
                       for i in range(2) for j in range(2)],
            "bars": bars, "springs": springs, "regularization_k_kip_per_in": 1e-8,
            "load_cases": [{"name": "wind", "evidence": "synthetic", "direction": "x",
                            "distribution": "opposite_edges", "force_kip": 12, "eccentricity_ft": 0}],
        }
        constant = solve_roof_shear_model(data)["load_cases"][0]
        self.assertEqual(constant["load_path_status"], "review_required")
        data["element_formulation"] = "integrated_shear"
        integrated = solve_roof_shear_model(data)
        self.assertEqual(integrated["element_formulation"], "integrated_shear")
        case = integrated["load_cases"][0]
        self.assertEqual(case["load_path_status"], "within_2_percent_screen")
        self.assertLess(max(abs(v) for v in case["force_equilibrium_residual_kip"]), 1e-8)
        self.assertTrue(all(p["max_abs_shear_plf"] >= abs(p["unit_shear_plf"])
                            for p in case["panel_unit_shears"]))
        self.assertTrue(any(p["max_abs_shear_plf"] > abs(p["unit_shear_plf"]) + 1e-6
                            for p in case["panel_unit_shears"]))
        data["element_formulation"] = "unknown"
        with self.assertRaisesRegex(InputError, "element_formulation"):
            solve_roof_shear_model(data)

    def test_active_panel_area_load_preserves_force_and_reports_shifted_moment(self):
        data = {
            "evidence": "synthetic partial roof", "nx": 2, "ny": 2, "dx_ft": 6, "dy_ft": 6,
            "panels": [{"grid": [i, j], "strip_g_prime_kip_per_in": [0 if (i, j) == (1, 1) else 30]}
                       for i in range(2) for j in range(2)],
            "bars": [], "regularization_k_kip_per_in": 1e-8,
            "springs": [{"id": f"{axis}-{i}-{j}", "axis": axis, "node": [i, j], "k_kip_per_in": 100}
                        for axis in ("x", "y") for i in range(3) for j in range(3)],
            "load_cases": [{"name": "area", "evidence": "synthetic", "direction": "x",
                            "distribution": "area", "area_basis": "active_panels",
                            "force_kip": 12, "eccentricity_ft": 0}],
        }
        case = solve_roof_shear_model(data)["load_cases"][0]
        self.assertAlmostEqual(case["force_kip"], 12)
        self.assertAlmostEqual(case["inherent_distributed_moment_kip_ft"], 12)
        self.assertAlmostEqual(case["applied_moment_kip_ft"], 12)
        self.assertLess(max(abs(v) for v in case["force_equilibrium_residual_kip"]), 1e-9)
        self.assertLess(abs(case["moment_equilibrium_residual_kip_ft"]), 1e-8)
        for panel in data["panels"]:
            panel["strip_g_prime_kip_per_in"] = [0]
        with self.assertRaisesRegex(InputError, "without active panels"):
            solve_roof_shear_model(data)

    def test_bar_sign_and_invalid_panels(self):
        data = example()
        before = solve_roof_shear_model(data)["load_cases"][0]["bar_axial_forces"]
        reversed_data = copy.deepcopy(data)
        for bar in reversed_data["bars"]:
            bar["start"], bar["end"] = bar["end"], bar["start"]
        after = solve_roof_shear_model(reversed_data)["load_cases"][0]["bar_axial_forces"]
        for first, second in zip(before, after):
            self.assertAlmostEqual(first["axial_force_kip"], second["axial_force_kip"])
        data["panels"] = []
        with self.assertRaisesRegex(InputError, "every rectangular grid panel"):
            solve_roof_shear_model(data)

    def test_dispatch_and_overwrite_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("solve_roof_shear_model", {
            "input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(len(json.loads(session.writes["out.json"])["load_cases"]), 2)
        message = asyncio.run(agent.run_tool("solve_roof_shear_model", {
            "input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ", message)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
