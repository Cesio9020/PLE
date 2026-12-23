"""Tests for explicitly modeled IFC ports and dimensioned IFC grid controls."""

import asyncio
import json
import unittest

import ifcopenshell
import ifcopenshell.api
import numpy as np
import yaml

from engineering.common.validation import InputError
from engineering.common.visual_geometry.ifc_grid import ifc_grid_intersection
from engineering.mechanical.mep_ifc_routes import review_ifc_mep_routes
from harness import Agent
from tests.mechanical.test_mep_ifc_routes import drawing, drawing_observations, fixture


def grid_fixture(model):
    grid = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcGrid", name="Grid")
    grid.ObjectPlacement = model.createIfcLocalPlacement(
        None, model.createIfcAxis2Placement3D(model.createIfcCartesianPoint((0.0, 0.0, 0.0))))

    def axis(tag, first, last):
        curve = model.createIfcPolyline([
            model.createIfcCartesianPoint(tuple(float(value) for value in point))
            for point in (first, last)
        ])
        return model.createIfcGridAxis(tag, curve, True)

    grid.UAxes = [axis("A", [0, -100], [0, 1100]), axis("B", [1000, -100], [1000, 1100])]
    grid.VAxes = [axis("1", [-100, 0], [1100, 0]), axis("2", [-100, 1000], [1100, 1000])]
    return grid


def port_fixture():
    model, products, data = fixture()
    data.pop("ifc_class")
    data["product_ids"] = [products[0].GlobalId, products[1].GlobalId]
    fitting = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcCableCarrierFitting", name="Bend")
    terminal = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcFlowTerminal", name="Terminal")
    owners = [products[0], products[0], fitting, fitting, products[1], products[1], terminal]
    points = [(0, 50, 50), (1000, 50, 50), (1000, 50, 50), (1000, 100, 50),
              (1000, 100, 50), (1000, 1050, 50), (1001, 1050, 50)]
    ports = []
    for owner, point in zip(owners, points):
        port = ifcopenshell.api.run("system.add_port", model, element=owner)
        position = model.createIfcAxis2Placement3D(model.createIfcCartesianPoint(tuple(float(x) for x in point)))
        port.ObjectPlacement = model.createIfcLocalPlacement(None, position)
        ports.append(port)
    for first, second in ((1, 2), (3, 4), (5, 6)):
        ifcopenshell.api.run("system.connect_port", model, port1=ports[first], port2=ports[second])
    config = {
        "additional_product_ids": [fitting.GlobalId, terminal.GlobalId],
        "internal_connections": [
            {"port_ids": [ports[a].GlobalId, ports[b].GlobalId], "evidence": "synthetic internal route"}
            for a, b in ((0, 1), (2, 3), (4, 5))
        ],
        "entry_port_id": ports[0].GlobalId, "target_port_ids": [ports[6].GlobalId], "max_port_gap_mm": 1,
    }
    data["port_topology"] = config
    return model, products, fitting, terminal, ports, data


class IfcRouteTopologyTests(unittest.TestCase):
    def test_port_axis_review_exposes_midspan_port_in_connected_path(self):
        model, products, _, _, ports, data = port_fixture()
        data["port_axis_review"] = {"tolerance_mm": 1, "evidence": "synthetic placement tolerance"}
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertTrue(result["port_topology"]["targets"][0]["external_gap_screened_path_found"])
        by_id = {row["product_id"]: row for row in result["port_axis_review"]["products"]}
        self.assertEqual(by_id[products[0].GlobalId]["status"], "aligned_candidates")
        turn = by_id[products[1].GlobalId]
        self.assertEqual(turn["status"], "review_required")
        midspan = next(row for row in turn["ports"] if row["id"] == ports[4].GlobalId)
        self.assertAlmostEqual(midspan["distance_to_axis_mm"], 0)
        self.assertEqual(midspan["candidate_endpoint_indices"], [])
        ports[4].ObjectPlacement.RelativePlacement.Location.Coordinates = (1000.0, 50.0, 50.0)
        result = review_ifc_mep_routes(data, model.to_string().encode())
        by_id = {row["product_id"]: row for row in result["port_axis_review"]["products"]}
        self.assertEqual(by_id[products[1].GlobalId]["status"], "aligned_candidates")

    def test_port_axis_review_handles_missing_duplicate_and_unsupported_geometry(self):
        model, products, _, _, ports, data = port_fixture()
        data["port_axis_review"] = {"tolerance_mm": 1, "evidence": "synthetic"}
        ports[0].ObjectPlacement = None
        review = review_ifc_mep_routes(data, model.to_string().encode())["port_axis_review"]
        self.assertEqual(review["products"][0]["status"], "inconclusive")
        model, products, _, _, ports, data = port_fixture()
        data["port_axis_review"] = {"tolerance_mm": 1, "evidence": "synthetic"}
        duplicate = ifcopenshell.api.run("system.add_port", model, element=products[0])
        duplicate.ObjectPlacement = ports[0].ObjectPlacement
        review = review_ifc_mep_routes(data, model.to_string().encode())["port_axis_review"]
        self.assertEqual(review["products"][0]["status"], "review_required")
        products[1].Representation = None
        review = review_ifc_mep_routes(data, model.to_string().encode())["port_axis_review"]
        self.assertEqual(review["products"][1]["status"], "inconclusive")
        self.assertEqual(len(review["products"][1]["ports"]), 2)
        del data["port_topology"]
        with self.assertRaisesRegex(InputError, "requires port_topology"):
            review_ifc_mep_routes(data, model.to_string().encode())

    def test_port_axis_review_tolerance_boundary_and_short_axis(self):
        model, _, _, _, ports, data = port_fixture()
        self.assertNotIn("port_axis_review", review_ifc_mep_routes(data, model.to_string().encode()))
        data["port_axis_review"] = {"tolerance_mm": 1, "evidence": "synthetic"}
        ports[0].ObjectPlacement.RelativePlacement.Location.Coordinates = (1.0, 50.0, 50.0)
        review = review_ifc_mep_routes(data, model.to_string().encode())["port_axis_review"]
        self.assertEqual(review["products"][0]["status"], "aligned_candidates")
        ports[0].ObjectPlacement.RelativePlacement.Location.Coordinates = (1.01, 50.0, 50.0)
        review = review_ifc_mep_routes(data, model.to_string().encode())["port_axis_review"]
        self.assertEqual(review["products"][0]["status"], "review_required")
        data["port_axis_review"]["tolerance_mm"] = 1000
        review = review_ifc_mep_routes(data, model.to_string().encode())["port_axis_review"]
        self.assertEqual(review["products"][0]["status"], "inconclusive")

    def test_port_axis_review_ambiguous_owner_and_absent_ports(self):
        model, products, _, _, ports, data = port_fixture()
        data["port_axis_review"] = {"tolerance_mm": 1, "evidence": "synthetic"}
        data["port_topology"]["internal_connections"] = []
        model.createIfcRelNests(ifcopenshell.guid.new(), None, None, None, products[1], [ports[1]])
        review = review_ifc_mep_routes(data, model.to_string().encode())["port_axis_review"]
        self.assertEqual(review["products"][0]["status"], "inconclusive")
        model, products, _, _, _, data = port_fixture()
        data["port_axis_review"] = {"tolerance_mm": 1, "evidence": "synthetic"}
        data["port_topology"] = {}
        for relation in list(model.by_type("IfcRelNests")):
            if relation.RelatingObject == products[0]:
                model.remove(relation)
        review = review_ifc_mep_routes(data, model.to_string().encode())["port_axis_review"]
        self.assertEqual(review["products"][0]["status"], "review_required")
        self.assertEqual(review["products"][0]["ports"], [])

    def test_selected_contact_checks_local_mesh_faces_not_only_port_gap(self):
        model, products, data = fixture()
        matrix = np.eye(4)
        matrix[:2, :2] = [[0, -1], [1, 0]]
        matrix[:3, 3] = [1.05, 0.5, 0]
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=products[1], matrix=matrix)
        ports = []
        for owner in products[:2]:
            port = ifcopenshell.api.run("system.add_port", model, element=owner)
            point = model.createIfcCartesianPoint((1000.0, 50.0, 50.0))
            port.ObjectPlacement = model.createIfcLocalPlacement(None, model.createIfcAxis2Placement3D(point))
            ports.append(port)
        ifcopenshell.api.run("system.connect_port", model, port1=ports[0], port2=ports[1])
        del data["ifc_class"]
        data["product_ids"] = [product.GlobalId for product in products[:2]]
        joint = {"port_ids": [port.GlobalId for port in ports], "plane_axis": "x",
                 "window_radius_mm": 100, "minimum_area_mm2": 9999, "evidence": "synthetic face"}
        data["port_topology"] = {
            "contact_review": {"plane_tolerance_mm": 0.01, "max_port_gap_mm": 0.01, "joints": [joint]},
        }
        contact = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]["contact_review"]["joints"][0]
        self.assertAlmostEqual(contact["contact_area_mm2"], 10000)
        self.assertEqual(contact["status"], "area_at_or_above_minimum")
        matrix[1, 3] = 0.55
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=products[1], matrix=matrix)
        contact = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]["contact_review"]["joints"][0]
        self.assertAlmostEqual(contact["contact_area_mm2"], 5000)
        self.assertEqual(contact["status"], "area_below_minimum")
        matrix[0, 3] = 1.25
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=products[1], matrix=matrix)
        contact = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]["contact_review"]["joints"][0]
        self.assertEqual(contact["contact_area_mm2"], 0)
        self.assertEqual(contact["status"], "area_below_minimum")
        products[1].Representation = None
        contact = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]["contact_review"]["joints"][0]
        self.assertEqual(contact["status"], "inconclusive")
        self.assertTrue(contact["issues"])
        ports[1].ObjectPlacement.RelativePlacement.Location.Coordinates = (1000.1, 50.0, 50.0)
        contact = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]["contact_review"]["joints"][0]
        self.assertEqual(contact["status"], "inconclusive")
        self.assertIn("port_gap_unavailable_or_exceeds_limit", contact["issues"])

    def test_explicit_relations_fittings_terminals_and_gap_threshold(self):
        model, _, fitting, terminal, ports, data = port_fixture()
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertEqual(len(topology["connections"]), 3)
        self.assertTrue(all(len(item["relations"]) == 2 for item in topology["connections"]))
        self.assertTrue(all(not item["issues"] for item in topology["connections"]))
        self.assertEqual({item["id"] for item in topology["products"]} & {fitting.GlobalId, terminal.GlobalId},
                         {fitting.GlobalId, terminal.GlobalId})
        self.assertTrue(topology["targets"][0]["modeled_path_found"])
        self.assertTrue(topology["targets"][0]["external_gap_screened_path_found"])
        self.assertEqual(topology["connections"][-1]["gap_mm"], 1)
        data["port_topology"]["max_port_gap_mm"] = 0.999
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertTrue(topology["targets"][0]["modeled_path_found"])
        self.assertFalse(topology["targets"][0]["external_gap_screened_path_found"])
        self.assertTrue(topology["connections"][-1]["gap_exceeds_tolerance"])

    def test_missing_ports_and_unasserted_internal_paths_remain_unverified(self):
        model, products, data = fixture()
        data["port_topology"] = {}
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertEqual(set(topology["products_without_ports"]), {product.GlobalId for product in products})
        self.assertEqual(topology["connections"], [])
        self.assertIsNone(topology["reachable_port_ids"])
        model, _, _, _, _, data = port_fixture()
        data["port_topology"]["internal_connections"] = []
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertFalse(topology["targets"][0]["modeled_path_found"])
        self.assertFalse(topology["targets"][0]["external_gap_screened_path_found"])

    def test_selected_product_or_port_guid_must_be_unique_in_the_ifc(self):
        model, products, data = fixture()
        model.by_type("IfcProject")[0].GlobalId = products[0].GlobalId
        data["port_topology"] = {}
        with self.assertRaisesRegex(InputError, "unique within the IFC"):
            review_ifc_mep_routes(data, model.to_string().encode())
        model, products, _, _, ports, data = port_fixture()
        model.by_type("IfcProject")[0].GlobalId = ports[0].GlobalId
        with self.assertRaisesRegex(InputError, "unique within the model"):
            review_ifc_mep_routes(data, model.to_string().encode())

    def test_ambiguous_owner_and_multiple_peers_do_not_create_paths(self):
        model, products, _, _, ports, data = port_fixture()
        model.createIfcRelNests(ifcopenshell.guid.new(), None, None, None, products[1], [ports[1]])
        data["port_topology"]["internal_connections"] = []
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertTrue(next(port for port in topology["ports"] if port["id"] == ports[1].GlobalId)
                        ["ownership_ambiguous"])
        self.assertTrue(any("missing_or_ambiguous_port_owner" in item["issues"] for item in topology["connections"]))
        model, products, _, _, ports, data = port_fixture()
        extra = ifcopenshell.api.run("system.add_port", model, element=products[2])
        model.createIfcRelConnectsPorts(ifcopenshell.guid.new(), None, None, None, ports[1], extra, None)
        data["port_topology"]["additional_product_ids"].append(products[2].GlobalId)
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertTrue(any("port_has_multiple_peers" in item["issues"] for item in topology["connections"]))
        self.assertFalse(topology["targets"][0]["modeled_path_found"])

    def test_missing_port_placement_and_selection_boundary(self):
        model, _, _, terminal, ports, data = port_fixture()
        ports[6].ObjectPlacement = None
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertTrue(topology["targets"][0]["modeled_path_found"])
        self.assertFalse(topology["targets"][0]["external_gap_screened_path_found"])
        self.assertIsNone(topology["connections"][-1]["gap_mm"])
        data["port_topology"]["additional_product_ids"].remove(terminal.GlobalId)
        del data["port_topology"]["target_port_ids"]
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        boundary = next(item for item in topology["connections"] if not item["both_selected"])
        self.assertIn(terminal.GlobalId, sum(boundary["port_owner_ids"], []))
        with self.assertRaisesRegex(InputError, "must belong to selected"):
            data["port_topology"]["target_port_ids"] = [ports[6].GlobalId]
            review_ifc_mep_routes(data, model.to_string().encode())

    def test_selected_entry_port_is_compared_to_2d_and_3d_drawing_points(self):
        model, _, _, _, ports, data = port_fixture()
        data["drawing_entry"] = drawing()
        result = review_ifc_mep_routes(data, model.to_string().encode())["entry_port_comparison"]
        self.assertEqual(result["status"], "within_tolerance_candidate")
        self.assertEqual(result["dimensions_checked"], 2)
        data["drawing_entry"].update(model_elevation_mm=55, elevation_evidence="synthetic elevation")
        result = review_ifc_mep_routes(data, model.to_string().encode())["entry_port_comparison"]
        self.assertEqual(result["status"], "outside_tolerance")
        self.assertAlmostEqual(result["distance_mm"], 5)
        ports[0].ObjectPlacement = None
        result = review_ifc_mep_routes(data, model.to_string().encode())["entry_port_comparison"]
        self.assertEqual(result["status"], "unverified")
        self.assertIn("position unavailable", result["reason"])

    def test_port_placements_follow_rotated_parent(self):
        model, products, _, _, ports, data = port_fixture()
        port = ports[5]
        port.ObjectPlacement.PlacementRelTo = products[1].ObjectPlacement
        port.ObjectPlacement.RelativePlacement.Location.Coordinates = (500.0, 0.0, 50.0)
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        record = next(item for item in topology["ports"] if item["id"] == port.GlobalId)
        np.testing.assert_allclose(record["position_mm"], [1000, 1050, 50], atol=1e-8)
        self.assertAlmostEqual(topology["connections"][-1]["gap_mm"], 1)

    def test_unselected_or_inconsistent_realizing_element_blocks_graph_edge(self):
        model, products, _, _, ports, data = port_fixture()
        rels = [rel for rel in model.by_type("IfcRelConnectsPorts")
                if {rel.RelatingPort.GlobalId, rel.RelatedPort.GlobalId} == {ports[1].GlobalId, ports[2].GlobalId}]
        for relation in rels:
            relation.RealizingElement = products[2]
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertTrue(any("realizing_element_outside_selection" in item["issues"] for item in topology["connections"]))
        self.assertFalse(topology["targets"][0]["modeled_path_found"])
        data["port_topology"]["additional_product_ids"].append(products[2].GlobalId)
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertTrue(topology["targets"][0]["modeled_path_found"])
        rels[0].RealizingElement = None
        topology = review_ifc_mep_routes(data, model.to_string().encode())["port_topology"]
        self.assertTrue(any("inconsistent_realizing_element" in item["issues"] for item in topology["connections"]))
        self.assertFalse(topology["targets"][0]["modeled_path_found"])

    def test_ifc_grid_controls_and_rotated_grid_placement(self):
        model, _, data = fixture()
        grid = grid_fixture(model)
        document, images, options = drawing_observations()
        data["drawing_observations"] = options
        for control, axes in zip(options["controls"], (("A", "1"), ("B", "1"), ("A", "2"))):
            del control["model_point_mm"]
            control["ifc_grid"] = {"grid_id": grid.GlobalId, "u_axis": axes[0], "v_axis": axes[1]}
        result = review_ifc_mep_routes(data, model.to_string().encode(), yaml.safe_dump(document).encode(), images)
        np.testing.assert_allclose(result["drawing_entry"]["model_point_mm"], [0, 50], atol=1e-8)
        self.assertEqual(result["drawing_observation_review"]["selected_observations"][1]["ifc_grid"]["u_axis"], "A")
        matrix = np.eye(4)
        matrix[:2, :2] = [[0, -1], [1, 0]]
        matrix[:3, 3] = [2, 3, 0]
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=grid, matrix=matrix)
        point = ifc_grid_intersection(model, {"grid_id": grid.GlobalId, "u_axis": "B", "v_axis": "1"})["point_mm"]
        np.testing.assert_allclose(point, [2000, 4000], atol=1e-8)

    def test_unavailable_or_ambiguous_grid_does_not_invent_coordinates(self):
        model, _, data = fixture()
        grid = grid_fixture(model)
        document, images, options = drawing_observations()
        data["drawing_observations"] = options
        control = options["controls"][0]
        del control["model_point_mm"]
        control["ifc_grid"] = {"grid_id": grid.GlobalId, "u_axis": "missing", "v_axis": "1"}
        result = review_ifc_mep_routes(data, model.to_string().encode(), yaml.safe_dump(document).encode(), images)
        self.assertIsNone(result["drawing_entry"])
        self.assertTrue(any("grid resolution failed" in issue["issue"]
                            for issue in result["drawing_observation_review"]["issues"]))
        control["ifc_grid"]["u_axis"] = "A"
        grid.UAxes = [*grid.UAxes, grid.UAxes[0]]
        result = review_ifc_mep_routes(data, model.to_string().encode(), yaml.safe_dump(document).encode(), images)
        self.assertIsNone(result["drawing_entry"])
        self.assertTrue(any("match exactly once" in issue["issue"]
                            for issue in result["drawing_observation_review"]["issues"]))

    def test_grid_axis_must_intersect_in_represented_extents(self):
        model, _, _ = fixture()
        grid = grid_fixture(model)
        grid.VAxes[0].AxisCurve.Points[0].Coordinates = (2000.0, 0.0)
        grid.VAxes[0].AxisCurve.Points[1].Coordinates = (3000.0, 0.0)
        with self.assertRaisesRegex(InputError, "represented extents"):
            ifc_grid_intersection(model, {"grid_id": grid.GlobalId, "u_axis": "A", "v_axis": "1"})

    def test_topology_available_through_registered_tool(self):
        model, _, _, _, _, data = port_fixture()

        class FakeSession:
            workdir = "/project"

            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return {"input": yaml.safe_dump(data).encode(), "model.ifc": model.to_string().encode()}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "review_mep_routes", {"input_path": "input", "output_path": "report.json"}))
        self.assertIn("partial", result)
        self.assertIn("Port topology: 7 selected ports", result)
        self.assertIn("Entry-port comparison: unverified", result)
        self.assertTrue(json.loads(session.writes["report.json"])["port_topology"]["targets"][0]["modeled_path_found"])
