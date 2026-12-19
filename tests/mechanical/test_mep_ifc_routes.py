"""IFC route and independently supplied drawing registration screens."""

import asyncio
from hashlib import sha256
from io import BytesIO
import json
import unittest

import ifcopenshell.api
import numpy as np
from PIL import Image
import yaml

from engineering.common.validation import InputError
from engineering.mechanical.mep_ifc_routes import _segment_distance, review_ifc_mep_routes
from harness import Agent


def fixture():
    model = ifcopenshell.api.run("project.create_file", version="IFC4")
    ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Project")
    ifcopenshell.api.run("unit.assign_unit", model, length={"is_metric": True, "raw": "MILLIMETERS"})
    context = ifcopenshell.api.run("context.add_context", model, context_type="Model")
    body = ifcopenshell.api.run("context.add_context", model, context_type="Model",
                               context_identifier="Body", target_view="MODEL_VIEW", parent=context)
    segments = []
    for name, x, y, z, angle, width in (
        ("main", 500, 50, 0, 0, 1000),
        ("turn", 1000, 550, 0, 90, 1000),
        ("upper", 500, 50, 500, 0, 1000),
        ("ambiguous", 3000, 50, 0, 0, 100),
    ):
        origin = model.createIfcCartesianPoint((0.0, 0.0))
        profile = model.createIfcRectangleProfileDef("AREA", None, model.createIfcAxis2Placement2D(origin),
                                                      float(width), 100.0)
        position = model.createIfcAxis2Placement3D(model.createIfcCartesianPoint((0.0, 0.0, 0.0)))
        solid = model.createIfcExtrudedAreaSolid(profile, position, model.createIfcDirection((0.0, 0.0, 1.0)), 100.0)
        rep = model.createIfcShapeRepresentation(body, "Body", "SweptSolid", [solid])
        product = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcCableCarrierSegment", name=name)
        ifcopenshell.api.run("geometry.assign_representation", model, product=product, representation=rep)
        matrix = np.eye(4)
        if angle:
            matrix[:2, :2] = [[0, -1], [1, 0]]
        matrix[:3, 3] = [x / 1000, y / 1000, z / 1000]
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=product, matrix=matrix)
        segments.append(product)
    data = {"ifc_path": "model.ifc", "ifc_class": "IfcCableCarrierSegment",
            "evidence": "selected synthetic tray", "connection_tolerance_mm": 0.001}
    return model, segments, data


def drawing():
    return {
        "point": [5, 5], "evidence": "synthetic plan entry", "tolerance_mm": 0.001,
        "max_control_residual_mm": 0.001,
        "controls": [
            {"drawing_point": [0, 0], "model_point_mm": [-5, 55], "evidence": "grid A1"},
            {"drawing_point": [1000, 0], "model_point_mm": [-5, -945], "evidence": "grid A2"},
            {"drawing_point": [0, 1000], "model_point_mm": [995, 55], "evidence": "grid B1"},
        ],
    }


def drawing_observations():
    buffer = BytesIO()
    Image.new("RGB", (128, 128), "white").save(buffer, "PNG")
    image = buffer.getvalue()
    positions = {"entry": [10, 10], "a": [20, 20], "b": [100, 20], "c": [20, 100]}
    observations = []
    for ident, (x, y) in positions.items():
        observations.append({
            "id": ident, "source_path": "plan.png", "box_px": [x - 2, y - 2, x + 2, y + 2],
            "entity": ident, "property": "marker", "location": "synthetic plan",
            "state": "observed", "value": ident, "unit": None, "unit_basis": "not_applicable",
            "unit_note_box_px": None, "unit_expected": False,
        })
    document = {"sources": [{"path": "plan.png", "sha256": sha256(image).hexdigest()}],
                "observations": observations}

    def point(ident, coordinates):
        return {"observation_id": ident, "point_px": positions[ident], "drawing_point_mm": coordinates,
                "coordinate_evidence": "synthetic dimension chain"}

    options = {
        "path": "observations.yaml", "entry": point("entry", [0, 50]),
        "controls": [
            {**point(ident, coord), "model_point_mm": coord, "model_evidence": "synthetic IFC grid"}
            for ident, coord in (("a", [0, 0]), ("b", [1000, 0]), ("c", [0, 1000]))
        ],
        "tolerance_mm": 0.001, "max_control_residual_mm": 0.001, "allow_reflection": False,
    }
    return document, {"plan.png": image}, options


class IfcMepRoutesTests(unittest.TestCase):
    def test_selected_body_elevations_with_unknown_and_tolerance(self):
        model, products, data = fixture()
        data.pop("ifc_class")
        data["product_ids"] = [p.GlobalId for p in (products[0], products[2], products[3])]
        data["vertical_envelope"] = {
            "lower_z_mm": 0, "upper_z_mm": 100, "tolerance_mm": 0, "evidence": "synthetic section",
        }
        source = model.to_string().encode()
        report = review_ifc_mep_routes(data, source)["vertical_envelope"]
        by_id = {p["product_id"]: p for p in report["products"]}
        self.assertEqual(report["comparison"], "outside")
        self.assertEqual(by_id[products[0].GlobalId]["comparison"], "within")
        self.assertEqual(by_id[products[2].GlobalId]["comparison"], "outside")
        self.assertEqual(by_id[products[2].GlobalId]["above_mm"], 500)
        self.assertEqual(by_id[products[3].GlobalId]["comparison"], "inconclusive")
        data["product_ids"] = [products[0].GlobalId]
        data["vertical_envelope"]["lower_z_mm"] = 1
        data["vertical_envelope"]["tolerance_mm"] = 1
        self.assertEqual(review_ifc_mep_routes(data, source)["vertical_envelope"]["comparison"], "within")
        data["vertical_envelope"]["tolerance_mm"] = 0
        self.assertEqual(review_ifc_mep_routes(data, source)["vertical_envelope"]["comparison"], "outside")
        data["vertical_envelope"]["lower_z_mm"] = 100
        with self.assertRaisesRegex(InputError, "lower_z_mm"):
            review_ifc_mep_routes(data, source)

    def test_axis_only_does_not_establish_body_envelope(self):
        model, products, data = fixture()
        product = products[0]
        body = product.Representation.Representations[0]
        line = model.createIfcPolyline([
            model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
            model.createIfcCartesianPoint((1000.0, 0.0, 0.0)),
        ])
        axis = model.createIfcShapeRepresentation(body.ContextOfItems, "Axis", "Curve3D", [line])
        product.Representation.Representations = (*product.Representation.Representations, axis)
        data.pop("ifc_class")
        data["product_ids"] = [product.GlobalId]
        data["vertical_envelope"] = {
            "lower_z_mm": -1000, "upper_z_mm": 1000, "tolerance_mm": 0, "evidence": "synthetic section",
        }
        report = review_ifc_mep_routes(data, model.to_string().encode())["vertical_envelope"]
        self.assertEqual(report["comparison"], "inconclusive")
        self.assertIsNone(report["products"][0]["body_min_z_mm"])

    def test_exact_row_coverage_and_unsupported_geometry(self):
        model, products, data = fixture()
        del data["ifc_class"]
        data["product_ids"] = [products[0].GlobalId]
        data["row_coverage"] = {
            "reach_mm": 50, "minimum_fraction": 0.8,
            "rows": [{"id": "A", "start_mm": [0, 0], "end_mm": [1500, 0], "evidence": "plan"}],
        }
        source = model.to_string().encode()
        report = review_ifc_mep_routes(data, source)["row_coverage"]
        self.assertAlmostEqual(report["rows"][0]["extracted_axes_coverage_fraction"], 2 / 3)
        self.assertFalse(report["rows"][0]["extracted_axes_meet_fraction"])
        self.assertIsNone(report["rows"][0]["gap_screened_axes_coverage_fraction"])
        data["product_ids"].append(products[3].GlobalId)
        report = review_ifc_mep_routes(data, source)["row_coverage"]
        self.assertEqual(report["unsupported_product_ids"], [products[3].GlobalId])
        self.assertIsNone(report["rows"][0]["extracted_axes_meet_fraction"])
        data["product_ids"] = [products[0].GlobalId]
        angle = np.sqrt(0.5)
        matrix = np.eye(4)
        matrix[:2, :2] = [[angle, -angle], [angle, angle]]
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=products[0], matrix=matrix)
        report = review_ifc_mep_routes(data, model.to_string().encode())["row_coverage"]
        self.assertEqual(report["non_orthogonal_segment_ids"], [products[0].GlobalId + ":0"])
        self.assertIsNone(report["rows"][0]["extracted_axes_meet_fraction"])

    def test_gap_screened_coverage_excludes_unreachable_product(self):
        model, products, data = fixture()
        ports = []
        for product in products[:2]:
            ports.append([ifcopenshell.api.run("system.add_port", model, element=product) for _ in range(2)])
        del data["ifc_class"]
        data["product_ids"] = [p.GlobalId for p in products[:2]]
        data["port_topology"] = {
            "entry_port_id": ports[0][0].GlobalId, "max_port_gap_mm": 0,
            "internal_connections": [
                {"port_ids": [a.GlobalId, b.GlobalId], "evidence": "assumed straight segment"}
                for a, b in ports
            ],
        }
        data["row_coverage"] = {
            "reach_mm": 100, "minimum_fraction": 0.8,
            "rows": [{"id": "A", "start_mm": [1000, 0], "end_mm": [1000, 1050], "evidence": "plan"}],
        }
        report = review_ifc_mep_routes(data, model.to_string().encode())["row_coverage"]["rows"][0]
        self.assertEqual(report["extracted_axes_coverage_fraction"], 1)
        self.assertGreater(report["gap_screened_axes_coverage_fraction"], 0)
        self.assertLess(report["gap_screened_axes_coverage_fraction"], 0.2)
        self.assertFalse(report["gap_screened_axes_meet_fraction"])

    def test_extracts_rotated_circular_extrusion_and_profile_offset(self):
        model, _, data = fixture()
        profile = model.createIfcCircleProfileDef(
            "AREA", None, model.createIfcAxis2Placement2D(
                model.createIfcCartesianPoint((20.0, -10.0))), 100.0)
        position = model.createIfcAxis2Placement3D(model.createIfcCartesianPoint((10.0, 30.0, 40.0)))
        solid = model.createIfcExtrudedAreaSolid(profile, position, model.createIfcDirection((0.0, 0.0, 1.0)), 1000.0)
        body = next(rep.ContextOfItems for rep in model.by_type("IfcShapeRepresentation")
                    if rep.RepresentationIdentifier == "Body")
        rep = model.createIfcShapeRepresentation(body, "Body", "SweptSolid", [solid])
        pipe = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcPipeSegment", name="pipe")
        ifcopenshell.api.run("geometry.assign_representation", model, product=pipe, representation=rep)
        matrix = np.eye(4)
        matrix[:3, :3] = [[0, 0, 1], [1, 0, 0], [0, 1, 0]]
        matrix[:3, 3] = [1, 2, 3]
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=pipe, matrix=matrix)
        data.pop("ifc_class")
        data["product_ids"] = [pipe.GlobalId]
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertEqual(result["unsupported"], [])
        segment = result["segments"][0]
        self.assertEqual(segment["method"], "inferred_circular_extrusion_axis")
        np.testing.assert_allclose(segment["start_mm"], [1040, 2030, 3020], atol=1e-8)
        np.testing.assert_allclose(segment["end_mm"], [2040, 2030, 3020], atol=1e-8)
        np.testing.assert_allclose(segment["body_bounds_min_mm"], [1040, 1930, 2920], atol=1e-8)
        np.testing.assert_allclose(segment["body_bounds_max_mm"], [2040, 2130, 3120], atol=1e-8)

        diagonal = np.sqrt(0.5)
        rotation = np.array([[diagonal, -diagonal, 0], [diagonal, diagonal, 0], [0, 0, 1]])
        matrix[:3, :3] = rotation @ matrix[:3, :3]
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=pipe, matrix=matrix)
        segment = review_ifc_mep_routes(data, model.to_string().encode())["segments"][0]
        start = np.array([1000 + 10 * diagonal, 2000 + 70 * diagonal, 3020])
        end = np.array([1000 + 1010 * diagonal, 2000 + 1070 * diagonal, 3020])
        extent = np.array([100 * diagonal, 100 * diagonal, 100])
        np.testing.assert_allclose(segment["body_bounds_min_mm"], start - extent, atol=1e-8)
        np.testing.assert_allclose(segment["body_bounds_max_mm"], end + extent, atol=1e-8)

        solid.Depth = 200.0
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertEqual(result["segments"], [])
        self.assertIn("length must exceed", result["unsupported"][0]["reason"])
        solid.Depth = 1000.0
        solid.SweptArea = model.createIfcCircleHollowProfileDef(
            "AREA", None, profile.Position, 100.0, 5.0)
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertEqual(result["unsupported"], [])
        segment = result["segments"][0]
        self.assertEqual(segment["method"], "inferred_hollow_circular_extrusion_axis")
        np.testing.assert_allclose(segment["start_mm"], start, atol=1e-8)
        np.testing.assert_allclose(segment["end_mm"], end, atol=1e-8)
        np.testing.assert_allclose(segment["body_bounds_min_mm"], start - extent, atol=1e-8)
        np.testing.assert_allclose(segment["body_bounds_max_mm"], end + extent, atol=1e-8)

        solid.SweptArea.WallThickness = 100.0
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertEqual(result["segments"], [])
        self.assertIn("wall thickness", result["unsupported"][0]["reason"])

    def test_inferred_axes_rotated_placement_and_unsupported_geometry(self):
        model, products, data = fixture()
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertEqual(result["selected_product_count"], 4)
        self.assertEqual(len(result["segments"]), 3)
        self.assertEqual(result["unsupported"][0]["id"], products[3].GlobalId)
        self.assertIn("ambiguous", result["unsupported"][0]["reason"])
        main, turn, upper = result["segments"]
        np.testing.assert_allclose(main["start_mm"], [0, 50, 50], atol=1e-8)
        np.testing.assert_allclose(main["end_mm"], [1000, 50, 50], atol=1e-8)
        np.testing.assert_allclose(turn["start_mm"], [1000, 50, 50], atol=1e-8)
        np.testing.assert_allclose(turn["end_mm"], [1000, 1050, 50], atol=1e-8)
        self.assertEqual(main["method"], "inferred_longest_rectangular_dimension")
        self.assertEqual(result["proximity_candidate_count"], 1)
        self.assertEqual(len(result["candidate_components"]), 2)
        self.assertEqual(result["body_proximity_candidate_count"], 1)
        self.assertEqual(len(result["body_candidate_components"]), 2)
        self.assertEqual(upper["start_mm"][2], 550)

    def test_body_bounds_screen_flags_touching_boxes_and_wall_entry_as_candidates(self):
        model, products, data = fixture()
        matrix = np.eye(4)
        matrix[:2, :2] = [[0, -1], [1, 0]]
        matrix[:3, 3] = [1, 0.6, 0]
        ifcopenshell.api.run("geometry.edit_object_placement", model, product=products[1], matrix=matrix)
        data["drawing_entry"] = drawing()
        data["drawing_entry"]["point"] = [55, 5]
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertEqual(result["proximity_candidate_count"], 0)
        self.assertEqual(result["body_proximity_candidate_count"], 1)
        entry = result["drawing_entry"]
        self.assertEqual(entry["proximity_candidate_segments"], [])
        self.assertEqual(set(entry["body_proximity_candidate_segments"]),
                         {products[0].GlobalId + ":0", products[2].GlobalId + ":0"})
        self.assertAlmostEqual(entry["nearest_body_bounds_distance_mm"], 0, places=8)

    def test_selects_ids_and_respects_ifc_units(self):
        model, products, data = fixture()
        del data["ifc_class"]
        data["product_ids"] = [products[0].GlobalId, products[2].GlobalId]
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertEqual(result["selected_product_count"], 2)
        self.assertEqual(result["proximity_candidate_count"], 0)
        unit = ifcopenshell.util.unit.get_project_unit(model, "LENGTHUNIT")
        unit.Prefix = None
        result = review_ifc_mep_routes(data, model.to_string().encode())
        np.testing.assert_allclose(result["segments"][0]["end_mm"], [1000000, 50000, 50000], atol=1e-8)
        data["product_ids"].append(products[0].GlobalId)
        with self.assertRaisesRegex(InputError, "distinct"):
            review_ifc_mep_routes(data, model.to_string().encode())

    def test_crossing_axes_and_elevation_separation(self):
        first = np.array([0.0, 0.0, 0.0]), np.array([10.0, 0.0, 0.0])
        cross = np.array([5.0, -5.0, 0.0]), np.array([5.0, 5.0, 0.0])
        self.assertEqual(_segment_distance(*first, *cross), 0)
        self.assertEqual(_segment_distance(*first, cross[0] + [0, 0, 2], cross[1] + [0, 0, 2]), 2)

    def test_drawing_registration_plan_and_3d_do_not_conflate_elevation(self):
        model, products, data = fixture()
        data["drawing_entry"] = drawing()
        plan = review_ifc_mep_routes(data, model.to_string().encode())["drawing_entry"]
        np.testing.assert_allclose(plan["model_point_mm"], [0, 50], atol=1e-8)
        self.assertEqual(plan["dimensions_checked"], 2)
        self.assertEqual(len(plan["proximity_candidate_segments"]), 2)
        data["drawing_entry"].update(model_elevation_mm=50, elevation_evidence="synthetic section")
        spatial = review_ifc_mep_routes(data, model.to_string().encode())["drawing_entry"]
        self.assertEqual(spatial["dimensions_checked"], 3)
        self.assertEqual(spatial["proximity_candidate_segments"], [products[0].GlobalId + ":0"])
        self.assertEqual(set(spatial["candidate_reachable_segments"]),
                         {products[0].GlobalId + ":0", products[1].GlobalId + ":0"})

    def test_control_residual_and_collinearity_are_explicit_failures(self):
        model, _, data = fixture()
        entry = data["drawing_entry"] = drawing()
        entry["controls"][2]["drawing_point"] = [2000, 0]
        with self.assertRaisesRegex(InputError, "non-collinear"):
            review_ifc_mep_routes(data, model.to_string().encode())
        data["drawing_entry"] = entry = drawing()
        entry["controls"].append({"drawing_point": [1000, 1000], "model_point_mm": [1000, -900],
                                  "evidence": "inconsistent grid"})
        with self.assertRaisesRegex(InputError, "residual exceeds"):
            review_ifc_mep_routes(data, model.to_string().encode())
        data["drawing_entry"] = drawing()
        data["drawing_entry"]["model_elevation_mm"] = 50
        with self.assertRaisesRegex(InputError, "must be supplied together"):
            review_ifc_mep_routes(data, model.to_string().encode())

    def test_explicit_polyline_and_three_dimensional_crossing(self):
        model, products, data = fixture()
        product = products[0]
        rep = product.Representation.Representations[0]
        rep.RepresentationIdentifier = "Axis"
        rep.RepresentationType = "Curve3D"
        points = [model.createIfcCartesianPoint(point) for point in
                  [(-500.0, 0.0, 50.0), (0.0, 0.0, 50.0), (500.0, 0.0, 50.0)]]
        rep.Items = [model.createIfcPolyline(points)]
        result = review_ifc_mep_routes(data, model.to_string().encode())
        main = [segment for segment in result["segments"] if segment["product_id"] == product.GlobalId]
        self.assertEqual(len(main), 2)
        self.assertTrue(all(segment["method"] == "ifc_axis_polyline" for segment in main))
        np.testing.assert_allclose(main[0]["start_mm"], [0, 50, 50], atol=1e-8)
        self.assertEqual(len(result["candidate_components"]), 2)

    def test_two_dimensional_axis_is_unverified_not_invented_at_zero_elevation(self):
        model, products, data = fixture()
        rep = products[0].Representation.Representations[0]
        rep.RepresentationIdentifier = "Axis"
        points = [model.createIfcCartesianPoint(point) for point in [(0.0, 0.0), (1000.0, 0.0)]]
        rep.Items = [model.createIfcPolyline(points)]
        result = review_ifc_mep_routes(data, model.to_string().encode())
        self.assertIn(products[0].GlobalId, [item["id"] for item in result["unsupported"]])
        self.assertNotIn(products[0].GlobalId, [item["product_id"] for item in result["segments"]])

    def test_source_linked_entry_is_rigid_and_explicitly_missing_elevation(self):
        model, products, data = fixture()
        document, images, options = drawing_observations()
        data["drawing_observations"] = options
        raw = yaml.safe_dump(document).encode()
        result = review_ifc_mep_routes(data, model.to_string().encode(), raw, images)
        entry = result["drawing_entry"]
        self.assertEqual(entry["registration"], "rigid_2d")
        self.assertEqual(entry["dimensions_checked"], 2)
        self.assertEqual(len(entry["proximity_candidate_segments"]), 2)
        trace = result["drawing_observation_review"]
        self.assertEqual(trace["observations_sha256"], sha256(raw).hexdigest())
        self.assertEqual(trace["selected_observations"][0]["source_sha256"], sha256(images["plan.png"]).hexdigest())
        self.assertEqual(trace["issues"][0]["issue"], "elevation_not_established")
        self.assertEqual(trace["status"], "review_required")

        elevation = {**document["observations"][0], "id": "elevation", "entity": "elevation",
                     "value": "50", "unit": "mm", "unit_basis": "callout", "unit_expected": True}
        document["observations"].append(elevation)
        options["elevation"] = {"observation_id": "elevation", "model_elevation_mm": 50,
                                "model_evidence": "synthetic datum"}
        result = review_ifc_mep_routes(data, model.to_string().encode(), yaml.safe_dump(document).encode(), images)
        self.assertEqual(result["drawing_entry"]["dimensions_checked"], 3)
        self.assertEqual(result["drawing_entry"]["proximity_candidate_segments"], [products[0].GlobalId + ":0"])
        self.assertEqual(result["drawing_observation_review"]["status"], "unverified")
        elevation.update(state="unreadable", value=None, unit=None, unit_basis="not_stated")
        result = review_ifc_mep_routes(data, model.to_string().encode(), yaml.safe_dump(document).encode(), images)
        self.assertEqual(result["drawing_entry"]["dimensions_checked"], 2)
        self.assertTrue(any("elevation_not_established" in issue["issue"]
                            for issue in result["drawing_observation_review"]["issues"]))

    def test_unclear_and_conflicting_observations_block_entry_comparison(self):
        model, _, data = fixture()
        document, images, options = drawing_observations()
        data["drawing_observations"] = options
        buffer = BytesIO()
        Image.new("RGB", (128, 128), "black").save(buffer, "PNG")
        images["other-plan.png"] = buffer.getvalue()
        document["sources"].append({"path": "other-plan.png", "sha256": sha256(images["other-plan.png"]).hexdigest()})
        document["observations"].append({**document["observations"][0], "id": "conflict", "value": "different",
                                         "source_path": "other-plan.png"})
        result = review_ifc_mep_routes(data, model.to_string().encode(), yaml.safe_dump(document).encode(), images)
        self.assertIsNone(result["drawing_entry"])
        self.assertTrue(any("different_transcribed_values" in issue["issue"]
                            for issue in result["drawing_observation_review"]["issues"]))
        related = result["drawing_observation_review"]["related_observations"]
        self.assertIn("other-plan.png", [observation["source_path"] for observation in related])
        document["observations"].pop()
        document["sources"].pop()
        document["observations"][0].update(state="unreadable", value=None)
        options["entry"].update(point_px=None, drawing_point_mm=None, coordinate_evidence=None)
        result = review_ifc_mep_routes(data, model.to_string().encode(), yaml.safe_dump(document).encode(), images)
        self.assertIsNone(result["drawing_entry"])
        self.assertTrue(any("unreadable" in issue["issue"] for issue in result["drawing_observation_review"]["issues"]))

    def test_observation_geometry_and_rigid_registration_are_checked(self):
        model, _, data = fixture()
        document, images, options = drawing_observations()
        data["drawing_observations"] = options
        raw = yaml.safe_dump(document).encode()
        options["entry"]["point_px"] = [120, 120]
        with self.assertRaisesRegex(InputError, "inside the observation box"):
            review_ifc_mep_routes(data, model.to_string().encode(), raw, images)
        options["entry"]["point_px"] = [10, 10]
        options["controls"][1]["model_point_mm"] = [2000, 0]
        result = review_ifc_mep_routes(data, model.to_string().encode(), raw, images)
        self.assertIsNone(result["drawing_entry"])
        self.assertTrue(any("residual exceeds" in issue["issue"] for issue in result["drawing_observation_review"]["issues"]))
        with self.assertRaisesRegex(InputError, "SHA-256 mismatch"):
            review_ifc_mep_routes(data, model.to_string().encode(), raw, {"plan.png": images["plan.png"] + b"x"})

    def test_reflection_requires_explicit_permission(self):
        model, _, data = fixture()
        document, images, options = drawing_observations()
        data["drawing_observations"] = options
        options["controls"][1]["model_point_mm"] = [-1000, 0]
        raw = yaml.safe_dump(document).encode()
        result = review_ifc_mep_routes(data, model.to_string().encode(), raw, images)
        self.assertIsNone(result["drawing_entry"])
        self.assertTrue(any("residual exceeds" in issue["issue"]
                            for issue in result["drawing_observation_review"]["issues"]))
        options["allow_reflection"] = True
        result = review_ifc_mep_routes(data, model.to_string().encode(), raw, images)
        self.assertAlmostEqual(result["drawing_entry"]["transform_determinant"], -1)

    def test_dispatch_preserves_ifc_and_legacy_mode(self):
        model, _, data = fixture()
        data["vertical_envelope"] = {
            "lower_z_mm": 0, "upper_z_mm": 100, "tolerance_mm": 0, "evidence": "synthetic section",
        }
        data["row_coverage"] = {
            "reach_mm": 50, "minimum_fraction": 0.8,
            "rows": [{"id": "A", "start_mm": [0, 0], "end_mm": [1500, 0], "evidence": "plan"}],
        }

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
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("review_mep_routes", {"input_path": "input", "output_path": "report.json"}))
        self.assertIn("partial", message)
        self.assertIn("Vertical envelope comparison: outside", message)
        report = json.loads(session.writes["report.json"])
        self.assertEqual(report["selected_product_count"], 4)
        self.assertIsNone(report["row_coverage"]["rows"][0]["extracted_axes_meet_fraction"])
        message = asyncio.run(agent.run_tool("review_mep_routes", {"input_path": "input", "output_path": "/project/model.ifc"}))
        self.assertIn("error:", message)
        self.assertNotIn("/project/model.ifc", session.writes)

    def test_dispatch_reads_and_protects_observation_sources(self):
        model, _, data = fixture()
        document, images, options = drawing_observations()
        data["drawing_observations"] = options

        class FakeSession:
            workdir = "/project"

            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return {"input": yaml.safe_dump(data).encode(), "model.ifc": model.to_string().encode(),
                        "observations.yaml": yaml.safe_dump(document).encode(),
                        "/project/plan.png": images["plan.png"]}[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool("review_mep_routes", {"input_path": "input", "output_path": "report.json"}))
        self.assertIn("partial", message)
        self.assertEqual(json.loads(session.writes["report.json"])["drawing_entry"]["registration"], "rigid_2d")
        for path in ("/project/plan.png", "./observations.yaml"):
            message = asyncio.run(agent.run_tool("review_mep_routes", {"input_path": "input", "output_path": path}))
            self.assertIn("error:", message)
            self.assertNotIn(path, session.writes)
