"""Focused tests of the partial MV route and bend geometry tools."""

import asyncio
from io import StringIO
import math
import unittest

import ezdxf
import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.conveyance_route import check_conveyance_route
from engineering.electrical.cable_design.conveyance_geometry import analyze_conveyance_geometry
from harness import Agent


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


    def test_geometry_dispatch(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def read_file(self, path):
                return {"geometry.yaml": yaml.safe_dump(geometry_input()).encode(),
                        "plan.dxf": drawing([(0, 0), (100, 0), (100, 100)])}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

            async def log(self, _text):
                pass

        session = FakeSession()
        arguments = {"input_path": "geometry.yaml", "output_path": "report.json"}
        message = asyncio.run(Agent(session).run_tool("analyze_conveyance_geometry", arguments))
        self.assertIn("Checker status: partial", message)
        self.assertIn("limitations", session.writes["report.json"])
        for path in ("geometry.yaml", "/work/plan.dxf"):
            message = asyncio.run(Agent(session).run_tool("analyze_conveyance_geometry", {**arguments, "output_path": path}))
            self.assertIn("output_path must differ", message)


if __name__ == "__main__":
    unittest.main()
