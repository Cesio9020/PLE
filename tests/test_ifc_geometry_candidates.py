"""Tests for independent, partial IFC bounding-box screening."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import ifcopenshell
import ifcopenshell.api
import yaml

from engineering.common.visual_geometry.ifc_geometry import check_ifc_geometry_candidates, review_ifc_schema
from engineering.common.validation import InputError
from harness import Agent


def example():
    return {
        "surface_depth_m": 0.5,
        "buildings": [
            {"id": "Hall", "footprint": {"x_min": -10, "y_min": 0, "x_max": 50, "y_max": 75}, "height_m": 9},
            {"id": "Basin", "footprint": {"x_min": 55, "y_min": 0, "x_max": 65, "y_max": 10}, "height_m": 0},
        ],
    }


def create_site_ifc(layout):
    """Build a minimal valid IFC4 model with extruded polygonal IfcBuilding solids."""
    model = ifcopenshell.file(schema="IFC4")
    project = model.create_entity("IfcProject", GlobalId=ifcopenshell.guid.new(), Name="Synthetic site")
    length = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    project.UnitsInContext = model.create_entity("IfcUnitAssignment", Units=[length])
    origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    zdir = model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    xdir = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    world = model.create_entity("IfcAxis2Placement3D", Location=origin, Axis=zdir, RefDirection=xdir)
    ctx = model.create_entity(
        "IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model",
        CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=world,
    )
    body = model.create_entity(
        "IfcGeometricRepresentationSubContext", ContextIdentifier="Body", ContextType="Model",
        ParentContext=ctx, TargetView="MODEL_VIEW",
    )
    project.RepresentationContexts = [ctx]
    site = model.create_entity("IfcSite", GlobalId=ifcopenshell.guid.new(), Name="SITE")
    model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=project, RelatedObjects=[site])
    buildings = []
    for item in layout["buildings"]:
        fp = item["footprint"]
        pts = [
            model.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y)))
            for x, y in (
                (fp["x_min"], fp["y_min"]), (fp["x_max"], fp["y_min"]),
                (fp["x_max"], fp["y_max"]), (fp["x_min"], fp["y_max"]),
                (fp["x_min"], fp["y_min"]),
            )
        ]
        curve = model.create_entity("IfcPolyline", Points=pts)
        profile = model.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=curve)
        depth = float(item["height_m"]) if item["height_m"] > 0 else float(layout["surface_depth_m"])
        solid = model.create_entity(
            "IfcExtrudedAreaSolid", SweptArea=profile, Position=world, ExtrudedDirection=zdir, Depth=depth,
        )
        shape = model.create_entity(
            "IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body",
            RepresentationType="SweptSolid", Items=[solid],
        )
        rep = model.create_entity("IfcProductDefinitionShape", Representations=[shape])
        placement = model.create_entity("IfcLocalPlacement", RelativePlacement=world)
        bld = model.create_entity(
            "IfcBuilding", GlobalId=ifcopenshell.guid.new(), Name=item["id"],
            ObjectPlacement=placement, Representation=rep,
        )
        buildings.append(bld)
    model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=site, RelatedObjects=buildings)
    return model.to_string()


def fixture(x_min):
    layout = example()
    layout["buildings"][1]["footprint"]["x_min"] = x_min
    layout["buildings"][1]["height_m"] = 3
    source = create_site_ifc(layout).encode()
    model = ifcopenshell.file.from_string(source.decode())
    ids = [item.GlobalId for item in model.by_type("IfcBuilding")]
    data = {"ifc_path": "model.ifc", "product_ids": ids,
            "overlap_tolerance_mm": 2, "evidence": "synthetic selected buildings"}
    return data, source


class IFCGeometryCandidatesTests(unittest.TestCase):
    def test_schema_review_requires_no_geometry_and_reports_invalid_model(self):
        model = ifcopenshell.api.run("project.create_file", version="IFC4")
        project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Project")
        valid = model.to_string()
        data = {"ifc_path": "model.ifc", "evidence": "synthetic IFC"}
        self.assertEqual(review_ifc_schema(data, valid.encode())["schema_issue_count"], 0)
        invalid = valid.replace(f"'{project.GlobalId}'", "$", 1)
        report = review_ifc_schema(data, invalid.encode())
        self.assertGreater(report["schema_issue_count"], 0)
        self.assertTrue(report["schema_issues"])
        with self.assertRaisesRegex(InputError, "missing STEP"):
            review_ifc_schema(data, b"not IFC")

    def test_schema_review_reports_direct_inherited_and_uncontained_elements(self):
        model = ifcopenshell.api.run("project.create_file", version="IFC4")
        storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name="Storey")
        direct = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingElementProxy", name="Direct")
        inherited = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingElementProxy", name="Child")
        uncontained = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingElementProxy", name="Orphan")
        ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[direct])
        ifcopenshell.api.run("aggregate.assign_object", model, relating_object=direct, products=[inherited])
        result = review_ifc_schema({"ifc_path": "model.ifc", "evidence": "synthetic hierarchy"},
                                   model.to_string().encode())["spatial_containment"]
        self.assertEqual(result["element_count"], 3)
        self.assertEqual(result["counts"],
                         {"direct": 1, "inherited": 1, "uncontained": 1, "ambiguous": 0, "cyclic": 0})
        self.assertEqual(result["unresolved"][0]["id"], uncontained.GlobalId)
        self.assertFalse(result["unresolved_truncated"])

    def test_schema_review_dispatch_protects_source(self):
        model = ifcopenshell.api.run("project.create_file", version="IFC4")
        ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Project")
        data = {"ifc_path": "model.ifc", "evidence": "synthetic IFC"}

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
        message = asyncio.run(agent.run_tool(
            "review_ifc_schema", {"input_path": "input", "output_path": "report.json"}))
        self.assertIn("0 schema issues", message)
        message = asyncio.run(agent.run_tool(
            "review_ifc_schema", {"input_path": "input", "output_path": "/project/model.ifc"}))
        self.assertIn("error:", message)
        self.assertNotIn("/project/model.ifc", session.writes)

    def test_inventory_detects_size_variants_in_wrong_rows(self):
        layout = example()
        for building, width in zip(layout["buildings"], (0.6, 0.8)):
            building["footprint"] = {"x_min": 0, "y_min": 0, "x_max": width, "y_max": 1.2}
            building["height_m"] = 2
        model = ifcopenshell.file.from_string(create_site_ifc(layout))
        standard, wide = [item.Representation for item in model.by_type("IfcBuilding")]
        for x, y, representation in [(0, 0, wide), (2, 0, wide),
                                      (0, 3, standard), (2, 3, standard)]:
            point = model.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y), 0.0))
            axis = model.create_entity("IfcAxis2Placement3D", Location=point)
            placement = model.create_entity("IfcLocalPlacement", RelativePlacement=axis)
            model.create_entity("IfcFurniture", GlobalId=ifcopenshell.guid.new(), ObjectType="Rack",
                                PredefinedType="USERDEFINED", Representation=representation,
                                ObjectPlacement=placement)
        data = {
            "ifc_path": "model.ifc", "ifc_class": "IfcFurniture", "object_type": "Rack",
            "overlap_tolerance_mm": 2, "evidence": "synthetic row schedule",
            "inventory": {
                "expected_count": 4, "size_tolerance_mm": 1,
                "sizes": [
                    {"name": "standard", "dimensions_mm": [600, 1200, 2000], "count": 2},
                    {"name": "wide", "dimensions_mm": [800, 1200, 2000], "count": 2},
                ],
                "rows": [
                    {"name": "A", "bounds_min_mm": [0, 0], "bounds_max_mm": [4000, 1200],
                     "count": 2, "size_counts": {"standard": 1, "wide": 1}},
                    {"name": "B", "bounds_min_mm": [0, 3000], "bounds_max_mm": [4000, 4200],
                     "count": 2, "size_counts": {"standard": 1, "wide": 1}},
                ],
            },
        }
        source = model.to_string().encode()
        inventory = check_ifc_geometry_candidates(data, source)["inventory"]
        self.assertTrue(inventory["count_matches"])
        self.assertTrue(all(size["count_matches"] for size in inventory["sizes"]))
        rows = inventory["rows"]
        self.assertFalse(rows["matches"])
        self.assertTrue(all(row["count_matches"] for row in rows["regions"]))
        self.assertEqual([[size["observed_count"] for size in row["sizes"]]
                          for row in rows["regions"]], [[0, 2], [2, 0]])
        self.assertTrue(all(not row["size_counts_match"] for row in rows["regions"]))

        data["inventory"]["rows"][0]["size_counts"] = {"standard": 0, "wide": 2}
        data["inventory"]["rows"][1]["size_counts"] = {"standard": 2, "wide": 0}
        self.assertTrue(check_ifc_geometry_candidates(data, source)["inventory"]["rows"]["matches"])
        del data["inventory"]["rows"][1]["size_counts"]
        rows = check_ifc_geometry_candidates(data, source)["inventory"]["rows"]
        self.assertTrue(rows["matches"])
        self.assertNotIn("size_counts_match", rows["regions"][1])

    def test_inventory_rejects_inconsistent_row_size_counts(self):
        data, source = fixture(49)
        data["inventory"] = {
            "expected_count": 2, "size_tolerance_mm": 1,
            "sizes": [{"name": "a", "dimensions_mm": [60000, 75000, 9000], "count": 1},
                      {"name": "b", "dimensions_mm": [60000, 75000, 3000], "count": 1}],
            "rows": [{"name": "A", "bounds_min_mm": [0, 0], "bounds_max_mm": [100000, 100000],
                      "count": 2, "size_counts": {"a": 2, "b": 0}}],
        }
        with self.assertRaisesRegex(InputError, "size totals"):
            check_ifc_geometry_candidates(data, source)
        data["inventory"]["rows"][0]["size_counts"] = {"a": 1}
        with self.assertRaisesRegex(InputError, "size names"):
            check_ifc_geometry_candidates(data, source)
        data["inventory"]["rows"][0]["size_counts"] = {"a": 0, "b": 1}
        with self.assertRaisesRegex(InputError, "sum to the row count"):
            check_ifc_geometry_candidates(data, source)
        del data["inventory"]["sizes"]
        del data["inventory"]["size_tolerance_mm"]
        with self.assertRaisesRegex(InputError, "size_counts requires sizes"):
            check_ifc_geometry_candidates(data, source)

    def test_inventory_row_size_screen_reports_ambiguous_and_unmatched(self):
        data, source = fixture(49)
        data["inventory"] = {
            "expected_count": 2, "size_tolerance_mm": 1,
            "sizes": [{"name": "a", "dimensions_mm": [60000, 75000, 9000], "count": 1},
                      {"name": "b", "dimensions_mm": [75000, 60000, 9000], "count": 1}],
            "rows": [{"name": "A", "bounds_min_mm": [0, 0], "bounds_max_mm": [200000, 100000],
                      "count": 2, "size_counts": {"a": 1, "b": 1}}],
        }
        rows = check_ifc_geometry_candidates(data, source)["inventory"]["rows"]
        self.assertFalse(rows["matches"])
        self.assertTrue(rows["regions"][0]["count_matches"])
        self.assertEqual(len(rows["regions"][0]["ambiguous_size_ids"]), 1)
        self.assertEqual(len(rows["regions"][0]["unmatched_size_ids"]), 1)
        self.assertFalse(rows["regions"][0]["size_counts_match"])

    def test_six_expected_rows_detect_four_populated_rows(self):
        layout = example()
        layout["buildings"][0]["footprint"] = {"x_min": 0, "y_min": 0, "x_max": 0.6, "y_max": 1.2}
        layout["buildings"][0]["height_m"] = 2
        model = ifcopenshell.file.from_string(create_site_ifc(layout))
        shape = model.by_type("IfcBuilding")[0].Representation
        for offset in (0.0, 0.0, 3.0, 6.0, 9.0, 9.0):
            point = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, offset, 0.0))
            axis = model.create_entity("IfcAxis2Placement3D", Location=point)
            placement = model.create_entity("IfcLocalPlacement", RelativePlacement=axis)
            model.create_entity("IfcFurniture", GlobalId=ifcopenshell.guid.new(), ObjectType="Rack",
                                PredefinedType="USERDEFINED", Representation=shape, ObjectPlacement=placement)
        data = {
            "ifc_path": "model.ifc", "ifc_class": "IfcFurniture", "object_type": "Rack",
            "overlap_tolerance_mm": 2, "evidence": "synthetic six-row layout",
            "inventory": {"expected_count": 6, "rows": [
                {"name": str(index + 1), "bounds_min_mm": [0, index * 3000],
                 "bounds_max_mm": [600, index * 3000 + 1200], "count": 1}
                for index in range(6)
            ]},
        }
        inventory = check_ifc_geometry_candidates(data, model.to_string().encode())["inventory"]
        self.assertTrue(inventory["count_matches"])
        self.assertEqual([row["observed_count"] for row in inventory["rows"]["regions"]], [2, 1, 1, 2, 0, 0])
        self.assertFalse(inventory["rows"]["matches"])

    def test_inventory_row_counts_detect_wrong_distribution_with_correct_total(self):
        data, source = fixture(49)
        data["inventory"] = {
            "expected_count": 2,
            "rows": [
                {"name": "A", "bounds_min_mm": [0, -1000], "bounds_max_mm": [100000, 50000], "count": 1},
                {"name": "B", "bounds_min_mm": [0, 60000], "bounds_max_mm": [100000, 80000], "count": 1},
            ],
        }
        inventory = check_ifc_geometry_candidates(data, source)["inventory"]
        self.assertTrue(inventory["count_matches"])
        self.assertEqual([row["observed_count"] for row in inventory["rows"]["regions"]], [2, 0])
        self.assertFalse(inventory["rows"]["matches"])
        self.assertEqual(inventory["rows"]["outside_ids"], [])
        self.assertEqual(inventory["rows"]["ambiguous_ids"], [])
        data["inventory"]["rows"][0]["bounds_min_mm"][1] = 30000
        data["inventory"]["rows"][1]["bounds_min_mm"][1] = -1000
        data["inventory"]["rows"][1]["bounds_max_mm"][1] = 10000
        inventory = check_ifc_geometry_candidates(data, source)["inventory"]
        self.assertTrue(inventory["rows"]["matches"])
        self.assertEqual([row["observed_count"] for row in inventory["rows"]["regions"]], [1, 1])

    def test_inventory_row_screen_reports_ambiguous_and_outside_centres(self):
        data, source = fixture(49)
        data["inventory"] = {
            "expected_count": 2,
            "rows": [
                {"name": "A", "bounds_min_mm": [20000, 37500], "bounds_max_mm": [21000, 40000], "count": 1},
                {"name": "B", "bounds_min_mm": [19000, 37000], "bounds_max_mm": [20000, 38000], "count": 1},
            ],
        }
        rows = check_ifc_geometry_candidates(data, source)["inventory"]["rows"]
        self.assertFalse(rows["matches"])
        self.assertEqual(rows["ambiguous_ids"], [data["product_ids"][0]])
        self.assertEqual(rows["outside_ids"], [data["product_ids"][1]])
        self.assertEqual([row["observed_count"] for row in rows["regions"]], [0, 0])

    def test_inventory_row_screen_rejects_bad_regions(self):
        data, source = fixture(49)
        region = {"name": "A", "bounds_min_mm": [-1, 0], "bounds_max_mm": [1, 2], "count": 2}
        data["inventory"] = {"expected_count": 2, "rows": [region]}
        region["bounds_min_mm"] = [True, 0]
        with self.assertRaisesRegex(InputError, "finite number"):
            check_ifc_geometry_candidates(data, source)
        region["bounds_min_mm"] = [float("nan"), 0]
        with self.assertRaisesRegex(InputError, "finite number"):
            check_ifc_geometry_candidates(data, source)
        region["bounds_min_mm"] = [1, 0]
        with self.assertRaisesRegex(InputError, "minimum.*less than"):
            check_ifc_geometry_candidates(data, source)
        region["bounds_min_mm"] = [-1, 0]
        region["count"] = 1
        with self.assertRaisesRegex(InputError, "row counts must sum"):
            check_ifc_geometry_candidates(data, source)
        region["count"] = 1
        data["inventory"]["rows"].append(dict(region))
        with self.assertRaisesRegex(InputError, "names must be distinct"):
            check_ifc_geometry_candidates(data, source)

    def test_inventory_detects_wrong_distribution_with_correct_total(self):
        layout = example()
        layout["buildings"][0]["footprint"] = {"x_min": 0, "y_min": 0, "x_max": 0.6, "y_max": 1.2}
        layout["buildings"][0]["height_m"] = 2
        model = ifcopenshell.file.from_string(create_site_ifc(layout))
        shape = model.by_type("IfcBuilding")[0].Representation
        for _ in range(128):
            model.create_entity("IfcFurniture", GlobalId=ifcopenshell.guid.new(), ObjectType="Rack",
                                PredefinedType="USERDEFINED", Representation=shape)
        data = {"ifc_path": "model.ifc", "ifc_class": "IfcFurniture", "object_type": "Rack",
                "overlap_tolerance_mm": 2, "evidence": "synthetic cabinet schedule",
                "inventory": {"expected_count": 128, "size_tolerance_mm": 1, "sizes": [
                    {"name": "standard", "dimensions_mm": [600, 1200, 2000], "count": 119},
                    {"name": "wide", "dimensions_mm": [800, 1200, 2000], "count": 9},
                ]}}
        report = check_ifc_geometry_candidates(data, model.to_string().encode())["inventory"]
        self.assertTrue(report["count_matches"])
        self.assertEqual([item["observed_count"] for item in report["sizes"]], [128, 0])
        self.assertTrue(all(not item["count_matches"] for item in report["sizes"]))

    def test_inventory_detects_missing_count_and_size_variant(self):
        layout = example()
        for building in layout["buildings"]:
            building["height_m"] = 2
            building["footprint"] = {"x_min": 0, "y_min": 0, "x_max": 0.6, "y_max": 1.2}
        source = create_site_ifc(layout).encode()
        data = {"ifc_path": "model.ifc", "ifc_class": "IfcBuilding",
                "overlap_tolerance_mm": 2, "evidence": "synthetic schedule",
                "inventory": {"expected_count": 3, "size_tolerance_mm": 1, "sizes": [
                    {"name": "standard", "dimensions_mm": [1200, 600, 2000], "count": 2},
                    {"name": "wide", "dimensions_mm": [800, 1200, 2000], "count": 1},
                ], "rows": [
                    {"name": "A", "bounds_min_mm": [-1, -1], "bounds_max_mm": [1000, 2000], "count": 2},
                    {"name": "B", "bounds_min_mm": [2000, -1], "bounds_max_mm": [3000, 2000], "count": 1},
                ]}}
        report = check_ifc_geometry_candidates(data, source)["inventory"]
        self.assertFalse(report["count_matches"])
        self.assertEqual(report["observed_count"], 2)
        self.assertEqual([item["observed_count"] for item in report["sizes"]], [2, 0])
        self.assertTrue(report["sizes"][0]["count_matches"])
        self.assertFalse(report["sizes"][1]["count_matches"])
        self.assertEqual([row["observed_count"] for row in report["rows"]["regions"]], [2, 0])

    def test_inventory_reports_missing_and_ambiguous_products(self):
        data, source = fixture(49)
        del data["product_ids"]
        data.update(ifc_class="IfcFurniture", inventory={
            "expected_count": 2,
            "rows": [{"name": "A", "bounds_min_mm": [0, 0],
                      "bounds_max_mm": [1000, 1000], "count": 2}],
        }, solid_intersections=True)
        report = check_ifc_geometry_candidates(data, source)
        self.assertEqual(report["inventory"]["observed_count"], 0)
        self.assertFalse(report["inventory"]["count_matches"])
        self.assertFalse(report["inventory"]["rows"]["matches"])
        self.assertEqual(report["inventory"]["rows"]["regions"][0]["observed_count"], 0)
        self.assertEqual(report["solid_intersections"], [])

        data["ifc_class"] = "IfcBuilding"
        data["inventory"] = {"expected_count": 2, "size_tolerance_mm": 1, "sizes": [
            {"name": "a", "dimensions_mm": [60000, 75000, 9000], "count": 1},
            {"name": "b", "dimensions_mm": [75000, 60000, 9000], "count": 1},
        ]}
        report = check_ifc_geometry_candidates(data, source)["inventory"]
        self.assertEqual(len(report["ambiguous_ids"]), 1)
        self.assertEqual(len(report["unmatched_ids"]), 1)
        self.assertEqual([item["observed_count"] for item in report["sizes"]], [0, 0])

    def test_inventory_rejects_inconsistent_input(self):
        data, source = fixture(49)
        data["inventory"] = {"expected_count": 2, "size_tolerance_mm": 1, "sizes": [
            {"name": "standard", "dimensions_mm": [600, 1200, 2000], "count": 1},
        ]}
        with self.assertRaisesRegex(InputError, "must sum"):
            check_ifc_geometry_candidates(data, source)
        data["inventory"] = {"expected_count": True}
        with self.assertRaisesRegex(InputError, "integer"):
            check_ifc_geometry_candidates(data, source)

    def test_class_selection_exposes_scaled_placement_overlap(self):
        layout = example()
        for building in layout["buildings"]:
            building["height_m"] = 2
            building["footprint"] = {"x_min": 0, "y_min": 0, "x_max": 0.6, "y_max": 1}
        layout["buildings"][1]["footprint"]["x_min"] = 0.0006
        layout["buildings"][1]["footprint"]["x_max"] = 0.6006
        model = ifcopenshell.file.from_string(create_site_ifc(layout))
        for building in model.by_type("IfcBuilding"):
            building.ObjectType = "Rack"
        data = {"ifc_path": "model.ifc", "ifc_class": "IfcBuilding", "object_type": "Rack",
                "overlap_tolerance_mm": 2, "evidence": "synthetic 600 mm adjacent racks"}
        report = check_ifc_geometry_candidates(data, model.to_string().encode())
        self.assertEqual(len(report["products"]), 2)
        self.assertAlmostEqual(report["candidate_pairs"][0]["bounds_overlap_mm"][0], 599.4)

        layout["buildings"][1]["footprint"]["x_min"] = 0.6
        layout["buildings"][1]["footprint"]["x_max"] = 1.2
        model = ifcopenshell.file.from_string(create_site_ifc(layout))
        for building in model.by_type("IfcBuilding"):
            building.ObjectType = "Rack"
        self.assertEqual(check_ifc_geometry_candidates(data, model.to_string().encode())["candidate_pairs"], [])

    def test_class_selection_rejects_ambiguous_or_empty_selection(self):
        data, source = fixture(49)
        data["ifc_class"] = "IfcBuilding"
        with self.assertRaisesRegex(InputError, "exactly one"):
            check_ifc_geometry_candidates(data, source)
        del data["product_ids"]
        data["object_type"] = "not present"
        with self.assertRaisesRegex(InputError, "2 to 300 products"):
            check_ifc_geometry_candidates(data, source)
        del data["object_type"]
        data["ifc_class"] = "IfcNotARealClass"
        with self.assertRaisesRegex(InputError, "unknown IFC class"):
            check_ifc_geometry_candidates(data, source)

    def test_class_selection_does_not_truncate_large_models(self):
        data, source = fixture(49)
        model = ifcopenshell.file.from_string(source.decode())
        for _ in range(301):
            model.create_entity("IfcFurniture", GlobalId=ifcopenshell.guid.new(), ObjectType="Rack")
        del data["product_ids"]
        data.update(ifc_class="IfcFurniture", object_type="Rack")
        with self.assertRaisesRegex(InputError, "2 to 300 products"):
            check_ifc_geometry_candidates(data, model.to_string().encode())

    def test_overlap_threshold_and_real_world_coordinates(self):
        data, source = fixture(49.997)
        report = check_ifc_geometry_candidates(data, source)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["schema_issue_count"], 0)
        self.assertEqual(len(report["candidate_pairs"]), 1)
        self.assertAlmostEqual(report["candidate_pairs"][0]["bounds_overlap_mm"][0], 3)
        self.assertEqual(report["products"][0]["bounds_min_m"], [-10, 0, 0])
        self.assertIn("not proof of solid intersection", report["limitations"])
        data, source = fixture(49.999)
        self.assertEqual(check_ifc_geometry_candidates(data, source)["candidate_pairs"], [])

    def test_invalid_or_missing_selected_product(self):
        data, source = fixture(49)
        with self.assertRaisesRegex(InputError, "IFC parsing failed"):
            check_ifc_geometry_candidates(data, b"not an IFC")
        data["product_ids"][0] = "not-a-global-id"
        with self.assertRaisesRegex(InputError, "not found"):
            check_ifc_geometry_candidates(data, source)

    def test_optional_ifc_intersections_use_supplied_tolerance(self):
        data, source = fixture(49.997)
        data["solid_intersections"] = True
        report = check_ifc_geometry_candidates(data, source)
        self.assertEqual(len(report["solid_intersections"]), 1)
        hit = report["solid_intersections"][0]
        self.assertEqual({hit["first"], hit["second"]}, set(data["product_ids"]))
        self.assertAlmostEqual(hit["reported_penetration_mm"], 3)
        self.assertAlmostEqual(hit["tessellated_bounds_overlap_mm"][0], 3)
        self.assertTrue(hit["tessellated_bounds_exceed_tolerance"])
        data, source = fixture(49.999)
        data["solid_intersections"] = True
        self.assertEqual(check_ifc_geometry_candidates(data, source)["solid_intersections"], [])
        data["solid_intersections"] = "yes"
        with self.assertRaisesRegex(InputError, "boolean"):
            check_ifc_geometry_candidates(data, source)

    def test_engine_hit_is_retained_when_tessellated_bounds_only_touch(self):
        data, source = fixture(50)
        data["solid_intersections"] = True
        model = ifcopenshell.file.from_string(source.decode())
        first, second = [model.by_guid(ident) for ident in data["product_ids"]]
        clash = SimpleNamespace(a=first.wrapped_data, b=second.wrapped_data,
                                distance=0.033, clash_type=0)
        with patch("ifcopenshell.geom.tree") as tree:
            tree.return_value.clash_intersection_many.return_value = [clash]
            report = check_ifc_geometry_candidates(data, source)
        self.assertEqual(report["candidate_pairs"], [])
        self.assertEqual(len(report["solid_intersections"]), 1)
        hit = report["solid_intersections"][0]
        self.assertAlmostEqual(hit["reported_penetration_mm"], 33)
        self.assertAlmostEqual(hit["tessellated_bounds_overlap_mm"][0], 0)
        self.assertFalse(hit["tessellated_bounds_exceed_tolerance"])

    def test_intersection_screen_rejects_bounding_box_false_positive(self):
        data, source = fixture(49)
        model = ifcopenshell.file.from_string(source.decode())
        basin = model.by_guid(data["product_ids"][1])
        curve = basin.Representation.Representations[0].Items[0].SweptArea.OuterCurve
        curve.Points = [model.createIfcCartesianPoint(point) for point in
                        [(49.0, 90.0), (65.0, 74.0), (65.0, 90.0), (49.0, 90.0)]]
        data["solid_intersections"] = True
        report = check_ifc_geometry_candidates(data, model.to_string().encode())
        self.assertEqual(len(report["candidate_pairs"]), 1)
        self.assertEqual(report["solid_intersections"], [])

    def test_harness_dispatch_and_input_protection(self):
        data, source = fixture(49)
        del data["product_ids"]
        data["ifc_class"] = "IfcBuilding"
        data["solid_intersections"] = True
        data["inventory"] = {"expected_count": 3, "rows": [
            {"name": "A", "bounds_min_mm": [0, 0], "bounds_max_mm": [100000, 50000], "count": 2},
            {"name": "B", "bounds_min_mm": [0, 60000], "bounds_max_mm": [100000, 80000], "count": 1},
        ]}

        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return source if path == "model.ifc" else yaml.safe_dump(data).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "check_ifc_geometry_candidates", {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("1 bounding-box candidates", result)
        self.assertIn("IFC geometry-engine solid-intersection candidates: 1", result)
        self.assertIn("2 observed / 3 expected", result)
        self.assertIn("Rows: A 2/2; B 0/1", result)
        report = json.loads(session.writes["out.json"])
        self.assertEqual(len(report["candidate_pairs"]), 1)
        self.assertEqual(len(report["solid_intersections"]), 1)
        data["inventory"]["size_tolerance_mm"] = 1
        data["inventory"]["sizes"] = [
            {"name": "a", "dimensions_mm": [60000, 75000, 9000], "count": 2},
            {"name": "b", "dimensions_mm": [60000, 75000, 3000], "count": 1},
        ]
        data["inventory"]["rows"][0]["size_counts"] = {"a": 1, "b": 1}
        data["inventory"]["rows"][1]["size_counts"] = {"a": 1, "b": 0}
        result = asyncio.run(Agent(session).run_tool(
            "check_ifc_geometry_candidates", {"input_path": "input.yaml", "output_path": "out.json"}))
        self.assertIn("Row-size mismatches:", result)
        self.assertFalse(json.loads(session.writes["out.json"])["inventory"]["rows"]["matches"])
        result = asyncio.run(Agent(session).run_tool(
            "check_ifc_geometry_candidates", {"input_path": "input.yaml", "output_path": "./model.ifc"}))
        self.assertIn("output_path must differ from the input and IFC paths", result)

    def test_all_products_and_cross_set_solid_clashes_and_placeholders(self):
        model = ifcopenshell.file(schema="IFC4")
        project = model.create_entity("IfcProject", GlobalId=ifcopenshell.guid.new(), Name="Test")
        length = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
        project.UnitsInContext = model.create_entity("IfcUnitAssignment", Units=[length])
        origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
        zdir = model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
        xdir = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
        world = model.create_entity("IfcAxis2Placement3D", Location=origin, Axis=zdir, RefDirection=xdir)
        ctx = model.create_entity(
            "IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model",
            CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=world,
        )
        body = model.create_entity(
            "IfcGeometricRepresentationSubContext", ContextIdentifier="Body", ContextType="Model",
            ParentContext=ctx, TargetView="MODEL_VIEW",
        )
        project.RepresentationContexts = [ctx]
        site = model.create_entity("IfcSite", GlobalId=ifcopenshell.guid.new(), Name="Site")
        building = model.create_entity("IfcBuilding", GlobalId=ifcopenshell.guid.new(), Name="{b_id_str}")
        storey = model.create_entity("IfcBuildingStorey", GlobalId=ifcopenshell.guid.new(), Name="L1", Elevation=0.0)
        model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=project, RelatedObjects=[site])
        model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=site, RelatedObjects=[building])
        model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=building, RelatedObjects=[storey])

        def add_box(cls_name: str, name: str, pos: tuple[float, float, float], size: tuple[float, float, float]) -> str:
            loc = model.create_entity("IfcCartesianPoint", Coordinates=pos)
            ax = model.create_entity("IfcAxis2Placement3D", Location=loc, Axis=zdir, RefDirection=xdir)
            placement = model.create_entity("IfcLocalPlacement", RelativePlacement=ax)
            profile = model.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=size[0], YDim=size[1])
            solid = model.create_entity("IfcExtrudedAreaSolid", SweptArea=profile, ExtrudedDirection=zdir, Depth=size[2])
            shape = model.create_entity(
                "IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body",
                RepresentationType="SweptSolid", Items=[solid],
            )
            rep = model.create_entity("IfcProductDefinitionShape", Representations=[shape])
            el = model.create_entity(
                cls_name, GlobalId=ifcopenshell.guid.new(), Name=name, ObjectPlacement=placement, Representation=rep,
            )
            model.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(),
                                RelatingStructure=storey, RelatedElements=[el])
            return el.GlobalId

        # Two walls overlapping each other (within set_b) + one pipe piercing both walls + one element with null geometry
        wall1 = add_box("IfcWall", "W1", (0.0, 0.0, 0.0), (4.0, 0.3, 3.0))
        add_box("IfcWall", "W2", (1.8, 0.0, 0.0), (0.3, 2.0, 3.0))
        pipe = add_box("IfcPipeSegment", "P1", (0.0, 0.0, 1.5), (5.0, 0.2, 0.2))
        ghost = model.create_entity("IfcPipeSegment", GlobalId=ifcopenshell.guid.new(), Name="GhostPipe")
        model.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(),
                            RelatingStructure=storey, RelatedElements=[ghost])
        source = model.to_string().encode("utf-8")

        schema_report = review_ifc_schema({"ifc_path": "model.ifc", "evidence": "test"}, source)
        self.assertEqual(schema_report["placeholder_name_count"], 1)
        self.assertEqual(schema_report["placeholder_names"][0]["value"], "{b_id_str}")
        self.assertEqual(schema_report["geometry_summary"]["elements_without_representation"], 1)

        all_report = check_ifc_geometry_candidates(
            {"ifc_path": "model.ifc", "all_products": True, "overlap_tolerance_mm": 1,
             "solid_intersections": True, "evidence": "whole model"},
            source,
        )
        self.assertEqual(len(all_report["products"]), 3)
        self.assertGreaterEqual(all_report["solid_intersection_count"], 2)

        cross_report = check_ifc_geometry_candidates(
            {
                "ifc_path": "model.ifc",
                "set_a": {"ifc_classes": ["IfcFlowSegment"]},
                "set_b": {"ifc_classes": ["IfcWall"]},
                "overlap_tolerance_mm": 1,
                "solid_intersections": True,
                "evidence": "MEP vs walls",
            },
            source,
        )
        # GhostPipe lacks geometry and is skipped cleanly rather than aborting.
        self.assertEqual(cross_report["unscreened_count"], 1)
        self.assertEqual(cross_report["unscreened_products"][0]["id"], ghost.GlobalId)
        # Only pipe vs walls appear (not wall1 vs wall2).
        hit_pairs = {frozenset((hit["first"], hit["second"])) for hit in cross_report["solid_intersections"]}
        self.assertIn(frozenset((pipe, wall1)), hit_pairs)
        self.assertTrue(all(pipe in pair for pair in hit_pairs))

    def test_enclosed_aabb_ifc2x3_and_length_unit(self):
        def make_model(schema: str, prefix: str | None) -> tuple[bytes, str, str]:
            model = ifcopenshell.file(schema=schema)
            project = model.create_entity("IfcProject", GlobalId=ifcopenshell.guid.new(), Name="Test")
            unit_kwargs = {"UnitType": "LENGTHUNIT", "Name": "METRE"}
            if prefix:
                unit_kwargs["Prefix"] = prefix
            length = model.create_entity("IfcSIUnit", **unit_kwargs)
            project.UnitsInContext = model.create_entity("IfcUnitAssignment", Units=[length])
            scale = 1000.0 if prefix == "MILLI" else 1.0
            origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
            zdir = model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
            xdir = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
            world = model.create_entity("IfcAxis2Placement3D", Location=origin, Axis=zdir, RefDirection=xdir)
            ax2d = model.create_entity(
                "IfcAxis2Placement2D", Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0)),
            )
            ctx = model.create_entity(
                "IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model",
                CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=world,
            )
            body = model.create_entity(
                "IfcGeometricRepresentationSubContext", ContextIdentifier="Body", ContextType="Model",
                ParentContext=ctx, TargetView="MODEL_VIEW",
            )
            project.RepresentationContexts = [ctx]

            def add_box(cls_name: str, name: str, pos: tuple[float, float, float], size: tuple[float, float, float]) -> str:
                loc = model.create_entity("IfcCartesianPoint", Coordinates=tuple(v * scale for v in pos))
                ax = model.create_entity("IfcAxis2Placement3D", Location=loc, Axis=zdir, RefDirection=xdir)
                placement = model.create_entity("IfcLocalPlacement", RelativePlacement=ax)
                profile = model.create_entity(
                    "IfcRectangleProfileDef", ProfileType="AREA", Position=ax2d,
                    XDim=size[0] * scale, YDim=size[1] * scale,
                )
                solid = model.create_entity(
                    "IfcExtrudedAreaSolid", SweptArea=profile, Position=world,
                    ExtrudedDirection=zdir, Depth=size[2] * scale,
                )
                shape = model.create_entity(
                    "IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body",
                    RepresentationType="SweptSolid", Items=[solid],
                )
                rep = model.create_entity("IfcProductDefinitionShape", Representations=[shape])
                el = model.create_entity(
                    cls_name, GlobalId=ifcopenshell.guid.new(), Name=name, ObjectPlacement=placement, Representation=rep,
                )
                return el.GlobalId

            # Flush-embedded inner box inside outer box (same 4m X span).
            outer = add_box("IfcWall", "OuterWall", (0.0, 0.0, 0.0), (4.0, 0.4, 3.0))
            inner = add_box("IfcFlowSegment", "FlushEmbedded", (0.0, 0.0, 1.4), (4.0, 0.2, 0.2))
            return model.to_string().encode("utf-8"), outer, inner

        ifc4_bytes, outer4, inner4 = make_model("IFC4", None)
        schema_report = review_ifc_schema({"ifc_path": "m4.ifc", "evidence": "unit check"}, ifc4_bytes)
        self.assertEqual(schema_report["schema"], "IFC4")
        self.assertEqual(schema_report["length_unit"], "metre")

        report4 = check_ifc_geometry_candidates(
            {"ifc_path": "m4.ifc", "all_products": True, "overlap_tolerance_mm": 1,
             "solid_intersections": True, "evidence": "flush embedded check"},
            ifc4_bytes,
        )
        self.assertEqual(report4["length_unit"], "metre")
        self.assertFalse(report4["schema_validation_skipped"])
        self.assertEqual(
            report4["solid_intersection_count"] + report4["enclosed_aabb_candidate_count"], 1,
        )
        # Verify the enclosed AABB fallback catches pairs missed by the engine.
        with patch("ifcopenshell.geom.tree") as mock_tree:
            mock_tree.return_value.clash_intersection_many.return_value = []
            fallback = check_ifc_geometry_candidates(
                {"ifc_path": "m4.ifc", "product_ids": [outer4, inner4], "overlap_tolerance_mm": 1,
                 "solid_intersections": True, "evidence": "engine miss check"},
                ifc4_bytes,
            )
        self.assertEqual(fallback["enclosed_aabb_candidate_count"], 1)
        self.assertEqual(
            {fallback["enclosed_aabb_candidates"][0]["first"], fallback["enclosed_aabb_candidates"][0]["second"]},
            {outer4, inner4},
        )

        # IFC2X3 model with millimetre units: works in all_products and with explicit allow_ifc2x3=True.
        ifc2x3_bytes, outer2, inner2 = make_model("IFC2X3", "MILLI")
        report2 = check_ifc_geometry_candidates(
            {"ifc_path": "m2x3.ifc", "all_products": True, "overlap_tolerance_mm": 1, "evidence": "ifc2x3 check"},
            ifc2x3_bytes,
        )
        self.assertEqual(report2["schema"], "IFC2X3")
        self.assertEqual(report2["length_unit"], "millimetre")
        self.assertTrue(report2["schema_validation_skipped"])
        self.assertEqual(report2["candidate_pair_count"], 1)

        with self.assertRaisesRegex(InputError, "IFC4"):
            check_ifc_geometry_candidates(
                {"ifc_path": "m2x3.ifc", "product_ids": [outer2, inner2],
                 "overlap_tolerance_mm": 1, "evidence": "strict ifc4"},
                ifc2x3_bytes,
            )
        report2_legacy = check_ifc_geometry_candidates(
            {"ifc_path": "m2x3.ifc", "product_ids": [outer2, inner2], "allow_ifc2x3": True,
             "overlap_tolerance_mm": 1, "evidence": "explicit allow ifc2x3"},
            ifc2x3_bytes,
        )
        self.assertTrue(report2_legacy["schema_validation_skipped"])
        self.assertEqual(report2_legacy["candidate_pair_count"], 1)

    def test_touching_contacts_and_min_clearance_screening(self):
        model = ifcopenshell.file(schema="IFC4")
        project = model.create_entity("IfcProject", GlobalId=ifcopenshell.guid.new(), Name="Test")
        length = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
        project.UnitsInContext = model.create_entity("IfcUnitAssignment", Units=[length])
        origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
        zdir = model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
        xdir = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
        world = model.create_entity("IfcAxis2Placement3D", Location=origin, Axis=zdir, RefDirection=xdir)
        ctx = model.create_entity(
            "IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model",
            CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=world,
        )
        body = model.create_entity(
            "IfcGeometricRepresentationSubContext", ContextIdentifier="Body", ContextType="Model",
            ParentContext=ctx, TargetView="MODEL_VIEW",
        )
        project.RepresentationContexts = [ctx]

        def add_box(cls_name: str, name: str, pos: tuple[float, float, float], size: tuple[float, float, float]) -> str:
            loc = model.create_entity("IfcCartesianPoint", Coordinates=pos)
            ax = model.create_entity("IfcAxis2Placement3D", Location=loc, Axis=zdir, RefDirection=xdir)
            placement = model.create_entity("IfcLocalPlacement", RelativePlacement=ax)
            profile = model.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=size[0], YDim=size[1])
            solid = model.create_entity("IfcExtrudedAreaSolid", SweptArea=profile, ExtrudedDirection=zdir, Depth=size[2])
            shape = model.create_entity(
                "IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body",
                RepresentationType="SweptSolid", Items=[solid],
            )
            rep = model.create_entity("IfcProductDefinitionShape", Representations=[shape])
            el = model.create_entity(
                cls_name, GlobalId=ifcopenshell.guid.new(), Name=name, ObjectPlacement=placement, Representation=rep,
            )
            return el.GlobalId

        # Wall y=[-0.2, 0.2], z=[0, 3]; Floor touches Wall at z=0.
        wall = add_box("IfcWall", "HostWall", (0.0, 0.0, 0.0), (10.0, 0.4, 3.0))
        floor = add_box("IfcSlab", "HostFloor", (0.0, 0.0, -0.2), (10.0, 4.0, 0.2))
        # Two pipes meeting face-to-face with identical coplanar cross-sections at x=0 (away from wall).
        butt_a = add_box("IfcPipeSegment", "ButtA", (-0.5, 1.5, 1.5), (1.0, 0.2, 0.2))
        butt_b = add_box("IfcPipeSegment", "ButtB", (0.5, 1.5, 1.5), (1.0, 0.2, 0.2))
        # Pipes spaced along X at various distances from Wall's y=+0.2 face.
        p_touch = add_box("IfcPipeSegment", "Touch0mm", (-3.0, 0.3, 1.0), (0.2, 0.2, 0.2))      # y=0.200 (0mm touch)
        p_sub = add_box("IfcPipeSegment", "SubTol0.5mm", (-2.0, 0.2995, 1.0), (0.2, 0.2, 0.2))  # y=0.1995 (0.5mm overlap)
        p_gap1 = add_box("IfcPipeSegment", "Gap1mm", (-1.0, 0.301, 1.0), (0.2, 0.2, 0.2))       # y=0.201 (1mm gap)
        p_gap10 = add_box("IfcPipeSegment", "Gap10mm", (1.0, 0.310, 1.0), (0.2, 0.2, 0.2))      # y=0.210 (10mm gap)
        p_hard = add_box("IfcPipeSegment", "HardClash10mm", (2.0, 0.290, 1.0), (0.2, 0.2, 0.2)) # y=0.190 (10mm overlap)
        source = model.to_string().encode("utf-8")

        cross_data = {
            "ifc_path": "mep.ifc",
            "set_a": {"ifc_classes": ["IfcFlowSegment"]},
            "set_b": {"ifc_classes": ["IfcWall", "IfcSlab"]},
            "overlap_tolerance_mm": 2,
            "solid_intersections": True,
            "check_touching": True,
            "min_clearance_mm": 5.0,
            "evidence": "cross-set MEP vs structure clearance check",
        }
        cross = check_ifc_geometry_candidates(cross_data, source)
        self.assertEqual(cross["solid_intersection_count"], 1)
        self.assertEqual({cross["solid_intersections"][0]["first"], cross["solid_intersections"][0]["second"]}, {p_hard, wall})
        self.assertEqual(cross["solid_intersections"][0]["first_class"] != "", True)

        touch_by_pair = {frozenset((h["first"], h["second"])): h for h in cross["touching_contacts"]}
        self.assertEqual(set(touch_by_pair), {frozenset((p_touch, wall)), frozenset((p_sub, wall))})
        self.assertEqual(touch_by_pair[frozenset((p_touch, wall))]["contact_kind"], "touching_or_near_zero")
        self.assertEqual(touch_by_pair[frozenset((p_touch, wall))]["reported_distance_mm"], 0.0)
        self.assertEqual(touch_by_pair[frozenset((p_sub, wall))]["contact_kind"], "sub_tolerance_overlap")
        self.assertAlmostEqual(touch_by_pair[frozenset((p_sub, wall))]["min_axis_overlap_mm"], 0.5, places=2)

        clear_by_pair = {frozenset((h["first"], h["second"])): h for h in cross["clearance_violations"]}
        self.assertEqual(
            set(clear_by_pair),
            {frozenset((p_touch, wall)), frozenset((p_sub, wall)), frozenset((p_gap1, wall))},
        )
        self.assertNotIn(frozenset((p_gap10, wall)), clear_by_pair)
        self.assertTrue(clear_by_pair[frozenset((p_touch, wall))]["touching_or_overlapping"])
        self.assertEqual(clear_by_pair[frozenset((p_touch, wall))]["clearance_mm"], 0.0)
        self.assertFalse(clear_by_pair[frozenset((p_gap1, wall))]["touching_or_overlapping"])
        self.assertAlmostEqual(clear_by_pair[frozenset((p_gap1, wall))]["clearance_mm"], 1.0, places=2)

        # Whole-model check_touching catches identical coplanar butt joints and wall-to-floor contact too.
        whole = check_ifc_geometry_candidates(
            {"ifc_path": "mep.ifc", "all_products": True, "overlap_tolerance_mm": 2,
             "solid_intersections": True, "check_touching": True, "evidence": "whole model touching"},
            source,
        )
        whole_pairs = {frozenset((h["first"], h["second"])) for h in whole["touching_contacts"]}
        self.assertIn(frozenset((butt_a, butt_b)), whole_pairs)
        self.assertIn(frozenset((wall, floor)), whole_pairs)
        self.assertIn(frozenset((p_touch, wall)), whole_pairs)

        # Clearance check without solid_intersections still reports deep overlaps at clearance_mm=0.0.
        clear_only = check_ifc_geometry_candidates(
            {"ifc_path": "mep.ifc", "set_a": {"product_ids": [p_hard, p_gap10]},
             "set_b": {"product_ids": [wall]}, "overlap_tolerance_mm": 2,
             "min_clearance_mm": 2.0, "evidence": "clearance only"},
            source,
        )
        self.assertEqual(clear_only["clearance_violation_count"], 1)
        self.assertEqual(clear_only["clearance_violations"][0]["clearance_mm"], 0.0)
        self.assertTrue(clear_only["clearance_violations"][0]["touching_or_overlapping"])

        # Validation errors.
        with self.assertRaisesRegex(InputError, "boolean"):
            check_ifc_geometry_candidates({**cross_data, "check_touching": "yes"}, source)
        with self.assertRaisesRegex(InputError, "greater than zero"):
            check_ifc_geometry_candidates({**cross_data, "min_clearance_mm": 0}, source)
        with self.assertRaisesRegex(InputError, "greater than zero"):
            check_ifc_geometry_candidates({**cross_data, "min_clearance_mm": -1}, source)

        # Harness dispatch surfaces touching and clearance counts in its summary line.
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return source if path == "mep.ifc" else yaml.safe_dump(cross_data).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        msg = asyncio.run(Agent(FakeSession()).run_tool(
            "check_ifc_geometry_candidates", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Touching/sub-tolerance contacts (0 mm): 2.", msg)
        self.assertIn("Clearance violations (< 5.0 mm): 3.", msg)


if __name__ == "__main__":
    unittest.main()
