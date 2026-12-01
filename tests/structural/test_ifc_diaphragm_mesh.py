"""Tests for flat IFC diaphragm meshing."""

import asyncio
import hashlib
import json
import unittest

import ifcopenshell
import ifcopenshell.guid
import yaml

from engineering.structural.steel_beams.beam_checks import InputError
from engineering.structural.diaphragms.ifc_diaphragm_mesh import mesh_ifc_slab
from harness import Agent


def example():
    model = ifcopenshell.file(schema="IFC4")
    unit = model.createIfcSIUnit(None, "LENGTHUNIT", None, "METRE")
    units = model.createIfcUnitAssignment([unit])
    origin = model.createIfcCartesianPoint((0., 0., 0.))
    axis = model.createIfcAxis2Placement3D(origin, None, None)
    context = model.createIfcGeometricRepresentationContext(None, "Model", 3, 1e-5, axis, None)
    model.createIfcProject(ifcopenshell.guid.new(), None, "synthetic", None, None, None, None, [context], units)

    def polyline(coords):
        points = [model.createIfcCartesianPoint((x * 0.3048, y * 0.3048)) for x, y in coords]
        return model.createIfcPolyline(points + [points[0]])

    outer = polyline([(0, 0), (20, 0), (20, 20), (0, 20)])
    inner = polyline([(5, 5), (5, 10), (10, 10), (10, 5)])
    profile = model.createIfcArbitraryProfileDefWithVoids("AREA", None, outer, [inner])
    direction = model.createIfcDirection((0., 0., 1.))
    solid = model.createIfcExtrudedAreaSolid(profile, axis, direction, 0.1)
    representation = model.createIfcShapeRepresentation(context, "Body", "SweptSolid", [solid])
    shape = model.createIfcProductDefinitionShape(None, None, [representation])
    slab = model.createIfcSlab(ifcopenshell.guid.new(), None, "synthetic roof", None, None, None, shape, None, "ROOF")
    config = {"evidence": "synthetic slab", "ifc_path": "roof.ifc", "slab_global_id": slab.GlobalId,
              "mesh_size_ft": 5, "g_prime_kip_per_in": 30}
    return config, model.to_string().encode()


class IfcDiaphragmMeshTests(unittest.TestCase):
    def test_selects_cells_and_excludes_opening(self):
        config, contents = example()
        report = mesh_ifc_slab(config, contents)
        self.assertAlmostEqual(report["footprint_area_sf"], 375)
        self.assertEqual(len(report["cells"]), 15)
        self.assertNotIn([1, 1], [c["grid"] for c in report["cells"]])
        self.assertEqual(len(report["openings_ft"]), 1)
        self.assertEqual(report["source"]["sha256"], hashlib.sha256(contents).hexdigest())

    def test_invalid_guid_and_excessive_grid_fail_explicitly(self):
        config, contents = example()
        config["slab_global_id"] = "missing"
        with self.assertRaisesRegex(InputError, "exactly one"):
            mesh_ifc_slab(config, contents)
        config, contents = example()
        config["mesh_size_ft"] = 0.001
        with self.assertRaisesRegex(InputError, "exceeds 20000"):
            mesh_ifc_slab(config, contents)

    def test_harness_dispatch(self):
        config, contents = example()

        class FakeSession:
            async def log(self, message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config).encode() if path == "input" else contents

            async def write_file(self, path, value):
                self.output = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "mesh_ifc_diaphragm", {"input_path": "input", "output_path": "out"}))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(len(json.loads(session.output)["cells"]), 15)


if __name__ == "__main__":
    unittest.main()
