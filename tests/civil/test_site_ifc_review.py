"""Tests for independently parsing and reviewing site IFC files."""

import asyncio
import json
import unittest

import ifcopenshell
import yaml

from engineering.civil.site_layout.site_ifc import create_site_ifc
from engineering.civil.site_layout.site_ifc_review import check_site_ifc
from engineering.common.validation import InputError
from harness import Agent
from tests.civil.test_site_ifc import example


class SiteIFCReviewTests(unittest.TestCase):
    def test_roundtrip_tessellates_and_checks_actual_ifc(self):
        layout = example()
        source = create_site_ifc(layout).encode()
        report = check_site_ifc(layout, source)
        self.assertEqual(report["comparison"], "pass", report["issues"])
        self.assertTrue(all(b["comparison"] == "pass" for b in report["buildings"]))

    def test_detects_changed_geometry_storeys_and_network(self):
        layout = example()
        model = ifcopenshell.file.from_string(create_site_ifc(layout))
        building = model.by_type("IfcBuilding")[0]
        solid = building.Representation.Representations[0].Items[0]
        solid.Depth = 8.0
        storey = model.by_type("IfcBuildingStorey")[1]
        storey.Elevation = 4.0
        site = model.by_type("IfcSite")[0]
        pset = next(r.RelatingPropertyDefinition for r in site.IsDefinedBy
                    if r.is_a("IfcRelDefinesByProperties"))
        pset.HasProperties[0].NominalValue.wrappedValue = '{"networks":[],"graph":{}}'
        report = check_site_ifc(layout, model.to_string().encode())
        self.assertEqual(report["comparison"], "fail")
        self.assertIn("IFC network JSON differs from the layout", report["issues"])
        errors = report["buildings"][0]["issues"]
        self.assertIn("storey elevations differ from layout", errors)
        self.assertIn("tessellated footprint, height or volume differs from layout", errors)

    def test_invalid_ifc_is_an_explicit_error(self):
        with self.assertRaisesRegex(InputError, "IFC parsing failed"):
            check_site_ifc(example(), b"not an IFC file")

    def test_detects_wrong_property_type_even_with_equal_value(self):
        layout = example()
        model = ifcopenshell.file.from_string(create_site_ifc(layout))
        building = model.by_type("IfcBuilding")[0]
        pset = next(r.RelatingPropertyDefinition for r in building.IsDefinedBy
                    if r.is_a("IfcRelDefinesByProperties"))
        phase = next(p for p in pset.HasProperties if p.Name == "Phase")
        phase.NominalValue = model.create_entity("IfcReal", 1.0)
        report = check_site_ifc(layout, model.to_string().encode())
        self.assertIn("layout property types differ from required types", report["buildings"][0]["issues"])

    def test_detects_missing_building_placement_express_rule(self):
        layout = example()
        model = ifcopenshell.file.from_string(create_site_ifc(layout))
        model.by_type("IfcBuilding")[0].ObjectPlacement = None
        report = check_site_ifc(layout, model.to_string().encode())
        self.assertEqual(report["comparison"], "fail")
        self.assertGreater(report["schema_validation_issue_count"], 0)

    def test_harness_dispatch_reads_model(self):
        layout = example()
        model = create_site_ifc(layout).encode()

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, message):
                pass

            async def read_file(self, path):
                return model if path == "model.ifc" else yaml.safe_dump({
                    "layout": layout, "ifc_path": "model.ifc",
                }).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        result = asyncio.run(Agent(session).run_tool(
            "check_site_ifc", {"input_path": "input.yaml", "output_path": "result.json"},
        ))
        self.assertIn("comparison: pass", result)
        self.assertEqual(json.loads(session.writes["result.json"])["comparison"], "pass")


if __name__ == "__main__":
    unittest.main()
