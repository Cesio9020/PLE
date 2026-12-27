"""Tests for explicitly supplied site IFC generation."""

import asyncio
import json
import unittest

import yaml

from engineering.civil.site_layout.site_ifc import create_site_ifc
from engineering.common.validation import InputError
from harness import Agent


def example():
    return {
        "project_name": "Synthetic site", "site_name": "SITE", "surface_depth_m": 0.5,
        "ifc_names": {"building_set": "Example_Building", "id": "Id", "type": "Use", "phase": "Phase",
                      "gross_floor_area": "FloorArea", "site_set": "Example_Site", "networks": "NetworkData"},
        "buildings": [
            {"id": "Hall", "type": "data_hall", "phase": 1,
             "footprint": {"x_min": -10, "y_min": 0, "x_max": 50, "y_max": 75},
             "height_m": 9, "storeys": 2},
            {"id": "Basin", "type": "stormwater_retention", "phase": 1,
             "footprint": {"x_min": 55, "y_min": 0, "x_max": 65, "y_max": 10},
             "height_m": 0, "storeys": 0},
        ],
        "networks": [
            {"id": "road", "type": "road", "phase": 1, "width_m": 6,
             "geom": [[0, -10], [0, 0]]},
            {"id": "mv", "type": "mv_power", "phase": 1,
             "geom": [[50, 20], [60, 20]]},
        ],
        "graph": {"nodes": ["Hall", "Basin", "GATE"], "edges": [
            {"u": "GATE", "v": "Hall", "type": "utility_feed", "via": "mv"},
        ]},
    }


class SiteIFCTests(unittest.TestCase):
    def test_project_specific_names_and_depth_have_no_defaults(self):
        for key, message in (("ifc_names", "project's IFC requirements"), ("surface_depth_m", "surface_depth_m is required")):
            data = example()
            del data[key]
            with self.subTest(key=key), self.assertRaisesRegex(InputError, message):
                create_site_ifc(data)

    def test_ifc_parser_and_tessellation_when_available(self):
        try:
            import ifcopenshell
            import ifcopenshell.geom
            import ifcopenshell.util.element
            import ifcopenshell.validate
        except ImportError:
            self.skipTest("optional IfcOpenShell validation dependency is not installed")
        data = example()
        data["buildings"][0]["id"] = "Hall O'Brien \\ Café"
        data["graph"]["nodes"][0] = data["buildings"][0]["id"]
        data["graph"]["edges"][0]["v"] = data["buildings"][0]["id"]
        model = ifcopenshell.file.from_string(create_site_ifc(data))
        logger = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(model, logger, express_rules=True)
        self.assertEqual(logger.statements, [])
        self.assertEqual(model.schema, "IFC4")
        self.assertEqual(len(model.by_type("IfcProject")), 1)
        buildings = model.by_type("IfcBuilding")
        self.assertEqual(len(buildings), 2)
        settings = ifcopenshell.geom.settings()
        shapes = {}
        for building in buildings:
            shape = ifcopenshell.geom.create_shape(settings, building)
            vertices = shape.geometry.verts
            shapes[building.Name] = (
                min(vertices[0::3]), max(vertices[0::3]),
                min(vertices[1::3]), max(vertices[1::3]),
                min(vertices[2::3]), max(vertices[2::3]),
            )
        hall = buildings[0]
        self.assertEqual(shapes[hall.Name], (-10, 50, 0, 75, 0, 9))
        self.assertEqual(shapes["Basin"], (55, 65, 0, 10, -0.5, 0))
        self.assertEqual(len(ifcopenshell.util.element.get_decomposition(hall)), 2)
        self.assertEqual(ifcopenshell.util.element.get_psets(hall)["Example_Building"]["FloorArea"], 9000)
        payload = json.loads(ifcopenshell.util.element.get_psets(model.by_type("IfcSite")[0])["Example_Site"]["NetworkData"])
        self.assertEqual(payload["graph"], data["graph"])

    def test_buildings_storeys_groundwork_and_networks_serialized(self):
        data = example()
        data["buildings"][0]["id"] = "Hall O'Brien"
        data["graph"]["nodes"][0] = "Hall O'Brien"
        data["graph"]["edges"][0]["v"] = "Hall O'Brien"
        result = create_site_ifc(data)
        self.assertIn("FILE_SCHEMA(('IFC4'))", result)
        self.assertIn("IFCTEXT('Hall O''Brien')", result)
        self.assertIn("IFCREAL(9000.)", result)
        self.assertIn("IFCCARTESIANPOINT((0.,0.,-0.5))", result)
        self.assertEqual(result.count("=IFCBUILDINGSTOREY("), 2)

    def test_rejects_invalid_geometry_and_graph(self):
        data = example()
        data["buildings"][0]["footprint"]["x_max"] = -10
        with self.assertRaisesRegex(InputError, "positive width"):
            create_site_ifc(data)
        data = example()
        data["networks"][0]["geom"][1] = data["networks"][0]["geom"][0]
        with self.assertRaisesRegex(InputError, "zero-length"):
            create_site_ifc(data)
        data = example()
        data["graph"]["edges"][0]["via"] = "road"
        with self.assertRaisesRegex(InputError, "mv_power"):
            create_site_ifc(data)
        data = example()
        data["buildings"][1]["storeys"] = 1
        with self.assertRaisesRegex(InputError, "zero height"):
            create_site_ifc(data)

    def test_harness_dispatch_writes_ifc(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, data):
                self.writes[path] = data
                return len(data)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "create_site_ifc", {"input_path": "in.yaml", "output_path": "out.ifc"},
        ))
        self.assertIn("site feasibility and compliance are not checked", result)
        self.assertTrue(session.writes["out.ifc"].startswith("ISO-10303-21;"))


if __name__ == "__main__":
    unittest.main()
