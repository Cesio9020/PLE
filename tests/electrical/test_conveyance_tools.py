"""Focused tests of partial MV route and cost workbook tools."""

import ast
import asyncio
from io import BytesIO, StringIO
import json
import math
import operator
import re
import unittest

from openpyxl import Workbook, load_workbook
import ezdxf
import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.conveyance_route import check_conveyance_route
from engineering.electrical.cable_design.conveyance_workbook import HEADERS, create_conveyance_workbook
from engineering.electrical.cable_design.conveyance_geometry import analyze_conveyance_geometry
from engineering.electrical.cable_design.conveyance_coverage import review_conveyance_coverage
from harness import Agent


def template():
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, headers in HEADERS.items():
        workbook.create_sheet(name).append(headers.split())
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def requirements():
    return {
        "evidence": "synthetic requirements",
        "alternatives": {
            f"C{n:02}": (["RMC", "EMT", "TRAY-EN", "TRAY-LD"] if n == 5
                         else ["CEDB", "UEDB", "DBC", "HDD", "OH"])
            for n in range(1, 8)
        },
    }


def coverage_input(**extra):
    return {
        "workbook_path": "w.xlsx",
        "evidence": "synthetic",
        "requirements": requirements(),
        "protection_requirements": {
            "structure_kinds": ["MH"], "allowed_systems": ["slope", "box"], "evidence": "synthetic",
        },
        **extra,
    }


def route_criteria():
    return {
        "evidence": "synthetic tree protection criteria",
        "tree_radius_ft_per_dbh_in": 1,
        "excavation_tree_zone": "prohibited",
        "methods": {
            "CE": {"location": "underground", "excavation_width_required": True,
                   "tree_zone": "prohibited", "evidence": "synthetic trench rule"},
            "HDD": {"location": "underground", "excavation_width_required": False,
                    "tree_zone": "minimum_cover", "minimum_cover_in": 48,
                    "evidence": "synthetic bore rule"},
            "JS": {"location": "underground", "excavation_width_required": False,
                   "tree_zone": "inconclusive", "evidence": "synthetic method rule"},
        },
    }


def cost_input():
    rows = {name: [] for name in HEADERS if name != "Markups"}
    for n in range(1, 8):
        item = f"C{n:02}"
        typ = "RMC" if n == 5 else "CEDB"
        rows["Items"].append({"item_id": item, "recommended_type": typ, "cable_size": "4/0",
                              "sets": 1, "design_current_a": 100, "ampacity_per_set_a": 150,
                              "route_length_ft": 100})
        rows["Alternatives"].append({"item_id": item, "type": typ, "admissible": "Y",
                                     "governing_clause": "example", "length_ft": 100,
                                     "recommended": "Y"})
        rows["Takeoff"].append({"item_id": item, "type": typ, "code": "TEST", "quantity": 1,
                                "unit": "each", "labor_mh": 1, "labor_usd": 100,
                                "equipment_usd": 0, "material_usd": 0, "subcontract_usd": 0})
    rows["LaborRates"].append({"class": "wireman", "base_usd": 20, "fringe_usd": 8, "burden_pct": 0.1})
    return {"template_path": "template.xlsx", "rows": rows, "bond_duration_months": 15,
            "requirements": requirements(),
            "bond_schedule": {
                "evidence": "synthetic bond schedule",
                "tiers": [{"upper_bound_usd": 1000, "rate": 0.05},
                          {"upper_bound_usd": None, "rate": 0.02}],
                "included_months": 6, "additional_monthly_rate": 0.005,
            },
            "markups": {"jooh_pct": 0.095, "hooh_pct": 0.045, "profit_pct": 0.07,
                        "escalation_factor": 1.02, "contingency_pct": 0.05, "sioh_pct": 0.057,
                        "area_cost_factor_applied": 1, "wage_determination": "example"}}


def arithmetic_formula(formula, cells):
    expression = re.sub(r"\b[A-Z]+[0-9]+\b", lambda match: str(cells[match.group()]), formula[1:])
    operations = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                  ast.Div: operator.truediv}

    def calculate(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in operations:
            return operations[type(node.op)](calculate(node.left), calculate(node.right))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("MIN", "MAX"):
            return {"MIN": min, "MAX": max}[node.func.id](*(calculate(arg) for arg in node.args))
        raise ValueError(f"unsupported test formula: {ast.dump(node)}")

    return calculate(ast.parse(expression, mode="eval").body)


def drawing(points):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 2
    doc.modelspace().add_lwpolyline(points, dxfattribs={"layer": "selected"})
    output = StringIO()
    doc.write(output)
    return output.getvalue().encode()


def geometry_input():
    return {"source_path": "plan.dxf", "source_evidence": "synthetic plan", "layer": "selected",
            "vertices": [{"kind": "bend", "radius_ft": 25, "evidence": "synthetic"}],
            "riser_elbows": [{"end": "start", "radius_ft": 3, "vertical_straight_ft": 4,
                              "evidence": "synthetic"},
                             {"end": "end", "radius_ft": 3, "vertical_straight_ft": 4,
                              "evidence": "synthetic"}]}


class ConveyanceTests(unittest.TestCase):
    def test_partial_geometry_keeps_independent_bends_and_straights(self):
        data = geometry_input()
        del data["vertices"][0]["radius_ft"]
        data["riser_elbows"][0]["vertical_straight_ft"] = None
        result = analyze_conveyance_geometry(data, drawing([(0, 0), (100, 0), (100, 100)]))
        self.assertIn("vertices[0].radius_ft", result["missing_inputs"])
        self.assertIn("riser_elbows[0].vertical_straight_ft", result["missing_inputs"])
        self.assertEqual(result["plan_bends"][0]["angle_deg"], 90)
        self.assertIsNone(result["plan_bends"][0]["tangent_ft"])
        self.assertTrue(all(row["length_ft"] is None for row in result["plan_straights"]))
        self.assertAlmostEqual(result["riser_elbows"][1]["arc_length_ft"], 3 * math.pi / 2)
        self.assertIsNone(result["centerline_length_ft"])
        data["vertices"][0]["radius_ft"] = 25
        result = analyze_conveyance_geometry(data, drawing([(0, 0), (100, 0), (100, 100)]))
        self.assertEqual([row["length_ft"] for row in result["plan_straights"]], [72, 72])
        self.assertIsNone(result["centerline_length_ft"])
        data["vertices"][0]["radius_ft"] = -1
        with self.assertRaises(InputError):
            analyze_conveyance_geometry(data, drawing([(0, 0), (100, 0), (100, 100)]))

    def test_unknown_bend_does_not_hide_impossible_known_tangency(self):
        data = geometry_input()
        data["vertices"][0]["radius_ft"] = None
        data["riser_elbows"][0]["radius_ft"] = 10
        with self.assertRaisesRegex(InputError, "cannot accommodate"):
            analyze_conveyance_geometry(data, drawing([(0, 0), (5, 0), (5, 100)]))

    def test_unknown_bend_does_not_block_distant_straight(self):
        data = geometry_input()
        data["vertices"] = [
            {"kind": "bend", "radius_ft": None, "evidence": "synthetic"},
            {"kind": "bend", "radius_ft": 25, "evidence": "synthetic"},
        ]
        result = analyze_conveyance_geometry(data, drawing([(0, 0), (100, 0), (100, 100), (200, 100)]))
        self.assertIsNone(result["plan_straights"][1]["length_ft"])
        self.assertEqual(result["plan_straights"][2]["length_ft"], 72)
        self.assertAlmostEqual(result["plan_bends"][1]["tangent_ft"], 25)
        self.assertIsNone(result["centerline_length_ft"])

    def test_workbook_accepts_caller_defined_items_and_bond_schedule(self):
        data = cost_input()
        for sheet in ("Items", "Alternatives", "Takeoff"):
            for row in data["rows"][sheet]:
                row["item_id"] = "FEED-" + row["item_id"]
        data["requirements"] = {
            "evidence": "synthetic requirements",
            "alternatives": {
                row["item_id"]: [row["type"]] for row in data["rows"]["Alternatives"]
            },
        }
        data["bond_schedule"] = {
            "evidence": "synthetic bond schedule",
            "tiers": [{"upper_bound_usd": 500, "rate": 0.02},
                      {"upper_bound_usd": None, "rate": 0.01}],
            "included_months": 6,
            "additional_monthly_rate": 0.005,
        }
        workbook = load_workbook(BytesIO(create_conveyance_workbook(data, template())))
        self.assertAlmostEqual(
            arithmetic_formula(workbook["Markups"]["B5"].value, {"B12": 1000, "B11": 8}),
            15.15 / 1000,
        )
        report = review_conveyance_coverage(
            {"workbook_path": "w.xlsx", "evidence": "synthetic",
             "requirements": data["requirements"]},
            create_conveyance_workbook(data, template()),
        )
        self.assertFalse(any("unknown or missing item_id" in issue for issue in report["issues"]))
        self.assertTrue(any("FEED-C01" in issue for issue in report["issues"]))
        self.assertEqual(report["protection_review"], "not_evaluated")
        headings = "\n".join(f"# {item}\n{types[0]} labor hours rates cost per foot"
                             for item, types in data["requirements"]["alternatives"].items())
        report = review_conveyance_coverage(
            {"workbook_path": "w.xlsx", "evidence": "synthetic",
             "requirements": data["requirements"], "report_path": "report.md"},
            create_conveyance_workbook(data, template()), headings.encode(),
        )
        self.assertEqual(report["report_review"]["status"], "selected_signals_present_unverified")

    def test_requirements_and_bond_terms_must_be_explicit_and_valid(self):
        data = cost_input()
        del data["requirements"]
        with self.assertRaisesRegex(InputError, "requirements"):
            create_conveyance_workbook(data, template())
        data = cost_input()
        data["requirements"]["alternatives"]["c01"] = ["CEDB"]
        with self.assertRaisesRegex(InputError, "distinct ignoring case"):
            create_conveyance_workbook(data, template())
        data = cost_input()
        data["requirements"]["alternatives"][" C01 "] = ["CEDB"]
        with self.assertRaisesRegex(InputError, "distinct ignoring case"):
            create_conveyance_workbook(data, template())
        data = cost_input()
        data["bond_schedule"]["tiers"] = [
            {"upper_bound_usd": 1000, "rate": 0.02},
            {"upper_bound_usd": 500, "rate": 0.01},
            {"upper_bound_usd": None, "rate": 0.005},
        ]
        with self.assertRaisesRegex(InputError, "must increase"):
            create_conveyance_workbook(data, template())
        data["bond_schedule"]["tiers"][-1]["upper_bound_usd"] = 2000
        with self.assertRaisesRegex(InputError, "must increase"):
            create_conveyance_workbook(data, template())
        data["bond_schedule"]["tiers"][1]["upper_bound_usd"] = 1500
        with self.assertRaisesRegex(InputError, "final bond tier"):
            create_conveyance_workbook(data, template())

    def test_dxf_geometry_bend_tangencies_and_terminal_risers(self):
        result = analyze_conveyance_geometry(geometry_input(), drawing([(0, 0), (100, 0), (100, 100)]))
        self.assertEqual([part["length_ft"] for part in result["plan_straights"]], [72, 72])
        self.assertAlmostEqual(result["plan_bends"][0]["angle_deg"], 90)
        self.assertEqual(result["plan_bends"][0]["entry_ft"], [75, 0])
        self.assertAlmostEqual(result["plan_bends"][0]["exit_ft"][0], 100)
        self.assertAlmostEqual(result["plan_bends"][0]["exit_ft"][1], 25)
        self.assertAlmostEqual(result["centerline_length_ft"], 144 + 25 * math.pi / 2 + 3 * math.pi + 8)
        with self.assertRaisesRegex(InputError, "cannot accommodate"):
            analyze_conveyance_geometry(geometry_input(), drawing([(0, 0), (20, 0), (20, 20)]))
        data = geometry_input()
        data["vertices"][0] = {"kind": "straight", "evidence": "synthetic"}
        with self.assertRaisesRegex(InputError, "not a straight-through"):
            analyze_conveyance_geometry(data, drawing([(0, 0), (100, 0), (100, 100)]))

    def test_adjacent_bends_share_straight_tangent_space(self):
        data = geometry_input()
        data["riser_elbows"] = []
        data["vertices"] = [{"kind": "bend", "radius_ft": 25, "evidence": "synthetic"}] * 2
        route = drawing([(0, 0), (100, 0), (100, 100), (200, 100)])
        result = analyze_conveyance_geometry(data, route)
        self.assertAlmostEqual(result["plan_straights"][1]["length_ft"], 50)
        self.assertAlmostEqual(result["centerline_length_ft"], 200 + 25 * math.pi)
        route = drawing([(0, 0), (100, 0), (100, 40), (200, 40)])
        with self.assertRaisesRegex(InputError, "cannot accommodate"):
            analyze_conveyance_geometry(data, route)

    def test_route_tree_protection_and_continuity(self):
        data = {
            "evidence": "synthetic",
            "route_criteria": route_criteria(),
            "segments": [
                {"id": "trench", "method": "CE", "points_ft": [[0, 0], [10, 0]],
                 "excavation_width_ft": 2, "cover_in": 36, "evidence": "plan"},
                {"id": "bore", "method": "HDD", "points_ft": [[11, 0], [20, 0]],
                 "excavation_width_ft": 0, "cover_in": 47, "evidence": "plan"},
            ],
            "trees": [
                {"id": "T1", "point_ft": [5, 5], "dbh_in": 5, "status": "retained", "evidence": "survey"},
                {"id": "T2", "point_ft": [15, 1], "dbh_in": 2, "status": "retained", "evidence": "survey"},
                {"id": "T3", "point_ft": [5, 0], "dbh_in": 10, "status": "removed", "evidence": "survey"},
            ],
            "excavations": [{"id": "pit", "point_ft": [15, 4], "radius_ft": 3, "evidence": "plan"}],
        }
        result = check_conveyance_route(data)
        self.assertEqual(result["length_ft"], 19)
        self.assertFalse(result["segments"][1]["continuous_from_previous"])
        self.assertEqual(result["segments"][0]["tree_interactions"][0]["comparison"], "fail")
        self.assertEqual(result["segments"][1]["tree_interactions"][0]["comparison"], "fail")
        self.assertEqual(result["excavations"][0]["tree_interactions"][0]["tree_id"], "T2")
        data["segments"][1]["cover_in"] = 48
        self.assertEqual(check_conveyance_route(data)["segments"][1]["tree_interactions"][0]["comparison"], "pass")
        data["segments"][1]["method"] = "JS"
        self.assertEqual(check_conveyance_route(data)["segments"][1]["tree_interactions"][0]["comparison"], "inconclusive")

    def test_selected_utility_clearances(self):
        data = {
            "evidence": "synthetic",
            "route_criteria": route_criteria(),
            "segments": [{"id": "S", "method": "CE", "points_ft": [[0, 0], [100, 0]],
                          "excavation_width_ft": 4, "cover_in": 36, "evidence": "plan"}],
            "trees": [], "excavations": [],
            "utility_checks": [
                {"id": "parallel", "segment_id": "S", "relation": "parallel",
                 "points_ft": [[0, 7], [100, 7]], "route_width_in": 36, "route_height_in": 24,
                 "route_top_depth_in": 36, "utility_diameter_in": 12, "utility_top_depth_in": 72,
                 "minimum_clearance_ft": 5, "criteria_evidence": "synthetic clearance",
                 "evidence": "survey and profile"},
                {"id": "crossing", "segment_id": "S", "relation": "crossing",
                 "points_ft": [[50, -5], [50, 5]], "route_width_in": 36, "route_height_in": 24,
                 "route_top_depth_in": 36, "utility_diameter_in": 12, "utility_top_depth_in": 72,
                 "minimum_clearance_in": 12, "criteria_evidence": "synthetic clearance",
                 "evidence": "survey and profile"},
            ],
        }
        parallel, crossing = check_conveyance_route(data)["utility_checks"]
        self.assertEqual(parallel["horizontal_edge_clearance_ft"], 5)
        self.assertEqual(parallel["comparison"], "pass")
        self.assertEqual(crossing["vertical_edge_clearance_in"], 12)
        self.assertEqual(crossing["comparison"], "pass")
        data["utility_checks"][0]["minimum_clearance_ft"] = 6
        self.assertEqual(check_conveyance_route(data)["utility_checks"][0]["comparison"], "fail")
        data["utility_checks"][0]["minimum_clearance_ft"] = 0
        with self.assertRaisesRegex(InputError, "minimum_clearance_ft"):
            check_conveyance_route(data)
        data["utility_checks"][0]["minimum_clearance_ft"] = 5
        data["utility_checks"][1]["utility_top_depth_in"] = 71
        self.assertEqual(check_conveyance_route(data)["utility_checks"][1]["comparison"], "fail")
        data["utility_checks"][1]["points_ft"] = [[50, 5], [50, 10]]
        with self.assertRaisesRegex(InputError, "must intersect"):
            check_conveyance_route(data)

    def test_route_uses_evidenced_caller_defined_tree_and_utility_rules(self):
        data = {
            "evidence": "synthetic route", "route_criteria": route_criteria(),
            "segments": [{"id": "S", "method": "HDD", "points_ft": [[0, 0], [100, 0]],
                          "excavation_width_ft": 0, "cover_in": 48, "evidence": "synthetic"}],
            "trees": [{"id": "T", "point_ft": [50, 6], "dbh_in": 5,
                       "status": "retained", "evidence": "synthetic"}],
            "excavations": [],
        }
        data["route_criteria"]["tree_radius_ft_per_dbh_in"] = 2
        data["route_criteria"]["methods"]["HDD"]["minimum_cover_in"] = 60
        report = check_conveyance_route(data)
        self.assertEqual(report["segments"][0]["tree_interactions"][0]["comparison"], "fail")
        data["segments"][0]["cover_in"] = 60
        self.assertEqual(check_conveyance_route(data)["segments"][0]["tree_interactions"][0]["comparison"], "pass")
        data["route_criteria"]["methods"]["alternate"] = data["route_criteria"]["methods"].pop("HDD")
        data["segments"][0]["method"] = "alternate"
        self.assertEqual(check_conveyance_route(data)["segments"][0]["tree_interactions"][0]["comparison"], "pass")
        data["excavations"] = [{"id": "pit", "point_ft": [50, 6], "radius_ft": 1, "evidence": "synthetic"}]
        data["route_criteria"]["excavation_tree_zone"] = "inconclusive"
        self.assertEqual(check_conveyance_route(data)["excavations"][0]["tree_interactions"][0]["comparison"],
                         "inconclusive")
        del data["route_criteria"]["methods"]["alternate"]["minimum_cover_in"]
        report = check_conveyance_route(data)
        self.assertIn("route_criteria.methods.alternate.minimum_cover_in", report["missing_inputs"])
        self.assertEqual(report["segments"][0]["tree_interactions"][0]["comparison"], "inconclusive_missing_inputs")
        data["route_criteria"]["methods"]["aerial"] = {
            "location": "overhead", "excavation_width_required": False,
            "tree_zone": "not_evaluated", "evidence": "synthetic overhead rule",
        }
        del data["route_criteria"]["methods"]["alternate"]
        data["segments"][0].update(method="aerial", cover_in=None)
        self.assertEqual(check_conveyance_route(data)["segments"][0]["tree_zone_screen"], "not_evaluated")
        data["route_criteria"]["methods"]["aerial"]["tree_zone"] = "prohibited"
        with self.assertRaisesRegex(InputError, "overhead tree interactions"):
            check_conveyance_route(data)
        del data["route_criteria"]
        with self.assertRaisesRegex(InputError, "route_criteria"):
            check_conveyance_route(data)

    def test_missing_cover_or_utility_inputs_preserve_independent_results(self):
        data = {
            "evidence": "synthetic", "route_criteria": route_criteria(),
            "segments": [{"id": "S", "method": "HDD", "points_ft": [[0, 0], [100, 0]],
                          "excavation_width_ft": 0, "evidence": "plan"}],
            "trees": [{"id": "T", "point_ft": [50, 1], "dbh_in": 2,
                       "status": "retained", "evidence": "survey"}],
            "excavations": [],
            "utility_checks": [
                {"id": "parallel", "segment_id": "S", "relation": "parallel",
                 "points_ft": [[0, 7], [100, 7]], "route_width_in": 36,
                 "utility_diameter_in": 12, "minimum_clearance_ft": 5,
                 "criteria_evidence": "standard", "evidence": "survey"},
                {"id": "crossing", "segment_id": "S", "relation": "crossing",
                 "points_ft": [[50, -5], [50, 5]], "route_height_in": 24,
                 "route_top_depth_in": 36, "utility_diameter_in": 12,
                 "utility_top_depth_in": 72, "minimum_clearance_in": 12,
                 "criteria_evidence": None, "evidence": "survey"},
            ],
        }
        result = check_conveyance_route(data)
        self.assertEqual(result["length_ft"], 100)
        self.assertIn("segments[0].cover_in", result["missing_inputs"])
        self.assertEqual(result["segments"][0]["tree_interactions"][0]["comparison"], "inconclusive_missing_inputs")
        self.assertEqual(result["utility_checks"][0]["comparison"], "pass")
        self.assertEqual(result["utility_checks"][1]["vertical_edge_clearance_in"], 12)
        self.assertEqual(result["utility_checks"][1]["comparison"], "not_evaluated_missing_inputs")
        del data["utility_checks"][0]["minimum_clearance_ft"]
        result = check_conveyance_route(data)
        self.assertEqual(result["utility_checks"][0]["horizontal_edge_clearance_ft"], 5)
        self.assertEqual(result["utility_checks"][0]["comparison"], "not_evaluated_missing_inputs")
        del data["utility_checks"][0]["utility_diameter_in"]
        result = check_conveyance_route(data)
        self.assertEqual(result["utility_checks"][0]["centerline_distance_ft"], 7)
        self.assertIsNone(result["utility_checks"][0]["horizontal_edge_clearance_ft"])
        data["utility_checks"][1]["criteria_evidence"] = "standard"
        del data["utility_checks"][1]["utility_top_depth_in"]
        result = check_conveyance_route(data)
        self.assertIsNone(result["utility_checks"][1]["vertical_edge_clearance_in"])
        self.assertEqual(result["utility_checks"][1]["comparison"], "not_evaluated_missing_inputs")
        data["utility_checks"][1]["route_width_in"] = -1
        with self.assertRaises(InputError):
            check_conveyance_route(data)
        del data["utility_checks"][1]["route_width_in"]
        data["segments"][0]["method"] = "CE"
        data["segments"][0]["excavation_width_ft"] = 2
        self.assertEqual(check_conveyance_route(data)["segments"][0]["tree_interactions"][0]["comparison"], "fail")

    def test_workbook_live_formulas_and_inputs(self):
        workbook = load_workbook(BytesIO(create_conveyance_workbook(cost_input(), template())), data_only=False)
        self.assertEqual(set(workbook.sheetnames), set(HEADERS))
        self.assertEqual(workbook["LaborRates"]["G2"].value, "=D2*(1+F2)+E2")
        self.assertIn("SUMIFS(Takeoff!", workbook["Alternatives"]["G2"].value)
        self.assertEqual(workbook["Alternatives"]["S2"].value, "=(Q2+R2)*Markups!$B$8")
        self.assertEqual(workbook["Alternatives"]["U2"].value, "=T2/E2")
        self.assertIn("MAX(B11-6,0)", workbook["Markups"]["B5"].value)
        self.assertIn("Alternatives!$N$2:$N$8", workbook["Markups"]["B12"].value)
        self.assertEqual(workbook["Markups"]["B11"].value, 15)
        self.assertTrue(all(workbook["Alternatives"].cell(2, col).data_type == "f" for col in range(6, 22)))
        self.assertEqual(workbook["Items"]["I2"].data_type, "f")

    def test_cost_rejects_missing_recommendation_and_takeoff(self):
        data = cost_input()
        data["rows"]["Alternatives"][0]["recommended"] = "N"
        with self.assertRaisesRegex(InputError, "exactly one"):
            create_conveyance_workbook(data, template())
        data = cost_input()
        data["rows"]["Takeoff"].pop()
        with self.assertRaisesRegex(InputError, "each alternative"):
            create_conveyance_workbook(data, template())

    def test_bond_formula_across_tiers_and_duration(self):
        workbook = load_workbook(BytesIO(create_conveyance_workbook(cost_input(), template())))
        formula = workbook["Markups"]["B5"].value
        for basis, premium in ((500, 25), (1000, 50), (2000, 70), (3000, 90)):
            self.assertAlmostEqual(arithmetic_formula(formula, {"B12": basis, "B11": 6}), premium / basis)
            self.assertAlmostEqual(arithmetic_formula(formula, {"B12": basis, "B11": 8}),
                                   premium * 1.01 / basis)

    def test_labor_allocation_propagates_rates_and_hours(self):
        data = cost_input()
        data["rows"]["LaborRates"].append(
            {"class": "foreman", "base_usd": 40, "fringe_usd": 12, "burden_pct": 0.2})
        data["rows"]["Takeoff"][0].pop("labor_usd")
        data["rows"]["Takeoff"][0]["labor_mh"] = 10
        data["labor_allocations"] = [{"takeoff_row": 2, "crew": [
            {"class": "wireman", "share": 0.6}, {"class": "foreman", "share": 0.4}]}]
        workbook = load_workbook(BytesIO(create_conveyance_workbook(data, template())))
        rate_formula = workbook["LaborRates"]["G2"].value
        second_formula = workbook["LaborRates"]["G3"].value
        takeoff_formula = workbook["Takeoff"]["G2"].value
        second_rate = arithmetic_formula(second_formula, {"D3": 40, "F3": 0.2, "E3": 12})
        for base, expected in ((20, 420), (30, 486)):
            rate = arithmetic_formula(rate_formula, {"D2": base, "F2": 0.1, "E2": 8})
            expression = takeoff_formula.replace("LaborRates!$G$2", str(rate)).replace(
                "LaborRates!$G$3", str(second_rate))
            self.assertAlmostEqual(arithmetic_formula(expression, {"F2": 10}), expected)
        data["labor_allocations"][0]["crew"][0]["share"] = 0.5
        with self.assertRaisesRegex(InputError, "shares must total"):
            create_conveyance_workbook(data, template())

    def test_workbook_coverage_reports_missing_items_pulls_and_citations(self):
        data = cost_input()
        payload = create_conveyance_workbook(data, template())
        report = review_conveyance_coverage(coverage_input(), payload)
        self.assertEqual(report["comparison"], "issues_found")
        self.assertTrue(any("C01: no cable pulls" in issue for issue in report["issues"]))
        self.assertTrue(any("C05: expected one EMT alternative" in issue for issue in report["issues"]))

        self.assertTrue(any("Register citation" in issue for issue in report["issues"]))

        rows = data["rows"]
        for n in range(1, 8):
            item = f"C{n:02}"
            rows["Segments"].append({"item_id": item, "seg_no": 1, "method": "RMC" if n == 5 else "CE",
                                      "route": "0,0; 1,0"})
            rows["Pulls"].append({"item_id": item, "pull_id": "P1", "from_id": "START", "to_id": "END",
                                   "length_ft": 1, "max_tension_lb": 1, "max_sidewall_lb_per_ft": 0,
                                   "jam_ratio": 3, "fill_pct": 30})
            types = {"RMC", "EMT", "TRAY-EN", "TRAY-LD"} if n == 5 else {"CEDB", "UEDB", "DBC", "HDD", "OH"}
            current = "RMC" if n == 5 else "CEDB"
            for typ in sorted(types - {current}):
                rows["Alternatives"].append({"item_id": item, "type": typ, "admissible": "N",
                                             "governing_clause": "example", "length_ft": 100, "recommended": "N"})
                rows["Takeoff"].append({"item_id": item, "type": typ, "code": "TEST", "quantity": 1,
                                        "unit": "each", "labor_mh": 1, "labor_usd": 1,
                                        "equipment_usd": 0, "material_usd": 0, "subcontract_usd": 0})
        rows["Register"].append({"req_id": "R1", "document": "example", "clause": "1",
                                 "requirement": "example", "applies_to": "ALL"})
        payload = create_conveyance_workbook(data, template())
        report = review_conveyance_coverage(coverage_input(), payload)
        self.assertEqual(report["comparison"], "selected_coverage_present", report["issues"])
        rows["Structures"].append({"item_id": "C01", "structure_id": "MH1", "kind": "MH",
                                   "x_ft": 0.5, "y_ft": 0, "protective_system": "box"})
        payload = create_conveyance_workbook(data, template())
        report = review_conveyance_coverage(coverage_input(), payload)
        self.assertTrue(any("C01: pulls do not connect" in issue for issue in report["issues"]))
        rows["Pulls"][0]["to_id"] = "MH1"
        rows["Pulls"].append({**rows["Pulls"][0], "pull_id": "P2", "from_id": "MH1", "to_id": "END"})
        payload = create_conveyance_workbook(data, template())
        report = review_conveyance_coverage(coverage_input(), payload)
        self.assertEqual(report["comparison"], "selected_coverage_present", report["issues"])

    def test_markdown_report_flags_placeholders_missing_types_and_tables(self):
        workbook = create_conveyance_workbook(cost_input(), template())
        data = coverage_input(report_path="report.md")
        sections = []
        for item in (f"C{n:02}" for n in range(1, 8)):
            types = "RMC EMT TRAY-EN TRAY-LD" if item == "C05" else "CEDB UEDB DBC HDD OH"
            sections.append(f"## {item}\n{types}\nLabor hours 5; rates $10; cost $20/LF.\n")
        report = review_conveyance_coverage(data, workbook, "\n".join(sections).encode())
        self.assertEqual(report["report_review"]["status"], "selected_signals_present_unverified")
        self.assertEqual(report["report_review"]["issues"], [])
        sections[1] = "## C02\nRecommended CEDB\n...\n"
        report = review_conveyance_coverage(data, workbook, "\n".join(sections).encode())
        problems = report["report_review"]["issues"]
        self.assertTrue(any("C02" in issue and "placeholder" in issue for issue in problems))
        self.assertTrue(any("C02" in issue and "UEDB" in issue for issue in problems))
        self.assertTrue(any("C02" in issue and "labor hours" in issue for issue in problems))
        self.assertTrue(any("C02" in issue and "cost per linear foot" in issue for issue in problems))
        with self.assertRaisesRegex(InputError, "report bytes"):
            review_conveyance_coverage(data, workbook)
        with self.assertRaisesRegex(InputError, "UTF-8"):
            review_conveyance_coverage(data, workbook, b"\xff")
        with self.assertRaisesRegex(InputError, "Markdown"):
            review_conveyance_coverage({**data, "report_path": "report.pdf"}, workbook, b"PDF")
        report = review_conveyance_coverage(data, workbook, b"## C01\n...\n")
        self.assertTrue(any("C02" in issue and "heading" in issue
                            for issue in report["report_review"]["issues"]))
        report = review_conveyance_coverage(coverage_input(), workbook)
        self.assertEqual(report["report_review"]["status"], "not_reviewed")

    def test_workbook_coverage_flags_text_markup_used_in_cost_arithmetic(self):
        workbook = load_workbook(BytesIO(create_conveyance_workbook(cost_input(), template())))
        workbook["Alternatives"]["T2"] = "=(Q2+R2+S2)*Markups!$B$9*Markups!$B$10"
        workbook["Alternatives"]["T3"] = '=IF(A3="*Markups!B10",1,2)'
        workbook["Alternatives"]["K3"] = 100
        workbook["LaborRates"]["G2"] = 42
        output = BytesIO()
        workbook.save(output)
        report = review_conveyance_coverage(
            coverage_input(), output.getvalue())
        self.assertTrue(any("Alternatives!T2" in issue and "Markups!B10" in issue
                            for issue in report["issues"]), report["issues"])
        self.assertTrue(any("Alternatives!K3" in issue and "formula" in issue
                            for issue in report["issues"]), report["issues"])
        self.assertTrue(any("LaborRates!G2" in issue and "formula" in issue
                            for issue in report["issues"]), report["issues"])
        self.assertFalse(any("Alternatives!T3" in issue and "Markups!B10" in issue
                             for issue in report["issues"]), report["issues"])

    def test_workbook_coverage_flags_route_and_recommended_length_conflicts(self):
        data = cost_input()
        data["rows"]["Segments"].extend([
            {"item_id": "C01", "seg_no": 1, "method": "CE", "route": "0,0; 10,0"},
            {"item_id": "C01", "seg_no": 2, "method": "CE", "route": "11,0; 20,0"},
        ])
        data["rows"]["Structures"].append(
            {"item_id": "C01", "structure_id": "MH1", "kind": "MH", "x_ft": 5, "y_ft": 7})
        data["rows"]["Alternatives"][0]["length_ft"] = 200
        report = review_conveyance_coverage(
            coverage_input(),
            create_conveyance_workbook(data, template()))
        self.assertTrue(any("C01" in issue and "segments" in issue and "gap" in issue
                            for issue in report["issues"]), report["issues"])
        self.assertTrue(any("C01" in issue and "MH1" in issue and "route" in issue
                            for issue in report["issues"]), report["issues"])
        self.assertTrue(any("C01" in issue and "length" in issue and "200" in issue
                            for issue in report["issues"]), report["issues"])

    def test_workbook_coverage_flags_unprotected_manhole(self):
        data = cost_input()
        data["rows"]["Structures"].append(
            {"item_id": "C01", "structure_id": "MH1", "kind": "MH", "protective_system": "none"})
        report = review_conveyance_coverage(
            coverage_input(),
            create_conveyance_workbook(data, template()))
        self.assertTrue(any("C01" in issue and "MH1" in issue and "protective system" in issue
                            for issue in report["issues"]), report["issues"])
        data["rows"]["Structures"][0]["protective_system"] = "box"
        report = review_conveyance_coverage(
            coverage_input(),
            create_conveyance_workbook(data, template()))
        self.assertFalse(any("C01" in issue and "MH1" in issue and "protective system" in issue
                             for issue in report["issues"]), report["issues"])

    def test_workbook_route_screen_handles_rounding_and_invalid_geometry(self):
        data = cost_input()
        data["rows"]["Segments"].extend([
            {"item_id": "C01", "seg_no": 1, "method": "CE", "route": "0,0; 10,0"},
            {"item_id": "C01", "seg_no": 2, "method": "CE", "route": "10.1,0; 20,0"},
        ])
        data["rows"]["Structures"].append(
            {"item_id": "C01", "structure_id": "MH1", "kind": "MH", "x_ft": 5, "y_ft": 0.1})
        data["rows"]["Alternatives"][0]["length_ft"] = 100.05
        review = lambda: review_conveyance_coverage(
            coverage_input(),
            create_conveyance_workbook(data, template()))["issues"]
        issues = review()
        self.assertFalse(any("endpoint gap" in issue or "from the supplied plan route" in issue
                             or "reconcile measurement bases" in issue for issue in issues), issues)
        data["rows"]["Segments"][1]["route"] = "not a route"
        issues = review()
        self.assertTrue(any("invalid or unsupported route" in issue for issue in issues), issues)
        self.assertFalse(any("from the supplied plan route" in issue for issue in issues), issues)

    def test_workbook_coverage_flags_duplicate_self_and_disconnected_pulls(self):
        data = cost_input()
        rows = data["rows"]
        rows["Segments"].append({"item_id": "C01", "seg_no": 1, "method": "CE", "route": "0,0; 1,0"})
        base_pull = {"item_id": "C01", "length_ft": 1, "max_tension_lb": 1,
                     "max_sidewall_lb_per_ft": 0, "jam_ratio": 3, "fill_pct": 30}
        rows["Pulls"].append({**base_pull, "pull_id": "P1", "from_id": "START", "to_id": "END"})
        rows["Structures"].extend([
            {"item_id": "C01", "structure_id": "R1", "kind": "RISER_POLE"},
            {"item_id": "C01", "structure_id": "R2", "kind": "RISER_POLE"},
        ])
        for extra, expected in (
            ({"pull_id": "P2", "from_id": "END", "to_id": "START"}, "duplicate pull connection"),
            ({"pull_id": "P2", "from_id": "START", "to_id": "START"}, "same endpoint"),
            ({"pull_id": "P2", "from_id": "R1", "to_id": "R2"}, "pulls do not connect"),
        ):
            with self.subTest(extra=extra):
                rows["Pulls"].append({**base_pull, **extra})
                payload = create_conveyance_workbook(data, template())
                report = review_conveyance_coverage(
                    coverage_input(), payload)
                self.assertTrue(any("C01:" in issue and expected in issue for issue in report["issues"]),
                                report["issues"])
                rows["Pulls"].pop()

    def test_workbook_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def read_file(self, path):
                return template() if path == "template.xlsx" else yaml.safe_dump(cost_input()).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

            async def log(self, _text):
                pass

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "create_conveyance_workbook", {"input_path": "in.yaml", "output_path": "out.xlsx"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(load_workbook(BytesIO(session.writes["out.xlsx"]))["Alternatives"]["K2"].value,
                         "=SUM(G2:J2)")

    def test_geometry_and_coverage_dispatch(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def read_file(self, path):
                if path == "geometry.yaml":
                    return yaml.safe_dump(geometry_input()).encode()
                if path == "plan.dxf":
                    return drawing([(0, 0), (100, 0), (100, 100)])
                if path == "coverage.yaml":
                    return yaml.safe_dump(coverage_input(report_path="report.md")).encode()
                if path == "w.xlsx":
                    return create_conveyance_workbook(cost_input(), template())
                if path == "report.md":
                    return b"## C01\n...\n"
                raise ValueError(f"unexpected path {path}")

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

            async def log(self, _text):
                pass

        session = FakeSession()
        for name, input_path in (("analyze_conveyance_geometry", "geometry.yaml"),
                                 ("review_conveyance_coverage", "coverage.yaml")):
            message = asyncio.run(Agent(session).run_tool(name, {"input_path": input_path, "output_path": name}))
            self.assertIn("Checker status: partial", message)
            self.assertIn("limitations", session.writes[name])
        report = json.loads(session.writes["review_conveyance_coverage"])
        self.assertEqual(report["report_review"]["status"], "issues_found")
        for path in ("coverage.yaml", "./w.xlsx", "/work/report.md"):
            message = asyncio.run(Agent(session).run_tool(
                "review_conveyance_coverage", {"input_path": "coverage.yaml", "output_path": path}))
            self.assertIn("output_path must differ", message)


if __name__ == "__main__":
    unittest.main()
