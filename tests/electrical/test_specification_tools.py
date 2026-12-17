"""Tests for source-linked specification and IFC tools."""

import asyncio
from hashlib import sha256
from io import BytesIO
import unittest
import zipfile

import ifcopenshell
import ifcopenshell.guid
from openpyxl import Workbook
import yaml

from engineering.common.validation import InputError
from engineering.common.word_document import create_word_package
from engineering.electrical.specifications.generator_steps import check_generator_steps
from engineering.electrical.specifications.ifc_extract import extract_electrical_ifc
from engineering.electrical.specifications.package import HEADERS, review_spec_package
from engineering.electrical.specifications.ufgs import (
    create_ufgs_docx, inspect_ufgs, review_ufgs_decisions, review_ufgs_flags,
)
from harness import Agent


GUIDE = b"""<?xml version="1.0" encoding="windows-1252"?>
<SEC><SCN>SECTION 26 20 00</SCN><STL>EXAMPLE</STL>
<PRT><TTL>PART 1   GENERAL</TTL><SPT><TTL>GENERAL</TTL>
<NTE><NPR>NOTE: choose the option.</NPR></NTE>
<TXT>This original guide sentence is long enough to verify source retention.</TXT>
[<TXT>Select <MET>one metre</MET> <ENG>three feet</ENG>.</TXT>]
</SPT></PRT><PRT><TTL>PART 2   PRODUCTS</TTL></PRT>
<PRT><TTL>PART 3   EXECUTION</TTL></PRT></SEC>"""


def edits():
    inspection = inspect_ufgs({"source_path": "guide.SEC", "source_evidence": "test"}, GUIDE)
    original = next(row for row in inspection["blocks"] if row["text"].startswith("This original"))
    paragraphs = ["SECTION 26 20 00", "EXAMPLE", "2026", "PART 1   GENERAL",
                  "1.1 GENERAL", original["text"], "PART 2   PRODUCTS", "Not used.",
                  "PART 3   EXECUTION", "Not used.", "-- End of Section --"]
    return {"source_path": "guide.SEC", "source_evidence": "test", "source_sha256": sha256(GUIDE).hexdigest(),
            "paragraphs": [{"text": p, "source_id": original["id"] if p == original["text"] else None,
                            "evidence": "test"} for p in paragraphs]}


def flagged_draft(section="SECTION 26 20 00"):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in (
        section, "Select three feet [choice].", "NOTE: unresolved.", "Xylophone [quartz nebula]."
    ))
    return create_word_package(
        ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
         f"<w:body>{body}</w:body></w:document>").encode()
    )


def step_input():
    return {"basis_evidence": "GSB-01", "generator_evidence": "data sheet", "limits_evidence": "standard",
            "alternator_kva": 100, "xd2": 0.1, "rated_power_factor": 0.8, "standby_kw": 80,
            "max_dip_pct": 5, "max_recovery_s": 1,
            "loads": [{"tag": "E", "starting_kva": 20, "running_kva": 10, "emergency": True,
                       "evidence": "schedule"},
                      {"tag": "M", "starting_kva": 40, "running_kva": 20, "emergency": False,
                       "evidence": "schedule"}],
            "steps": [["E"], ["M"]]}


def model_bytes():
    model = ifcopenshell.file(schema="IFC4")
    make = model.create_entity
    gid = ifcopenshell.guid.new
    metre = make("IfcSIUnit", UnitType="LENGTHUNIT", Prefix="MILLI", Name="METRE")
    units = make("IfcUnitAssignment", Units=[metre])
    make("IfcProject", GlobalId=gid(), Name="Test", UnitsInContext=units)
    origin = make("IfcCartesianPoint", Coordinates=(0., 0., 0.))
    axis = make("IfcAxis2Placement3D", Location=origin)
    context = make("IfcGeometricRepresentationContext", ContextType="Model", CoordinateSpaceDimension=3,
                   Precision=1e-5, WorldCoordinateSystem=axis)

    def placement(x, y, z):
        point = make("IfcCartesianPoint", Coordinates=(float(x), float(y), float(z)))
        return make("IfcLocalPlacement", RelativePlacement=make("IfcAxis2Placement3D", Location=point))

    def shape(item, identifier, kind):
        rep = make("IfcShapeRepresentation", ContextOfItems=context, RepresentationIdentifier=identifier,
                   RepresentationType=kind, Items=[item])
        return make("IfcProductDefinitionShape", Representations=[rep])

    profile = make("IfcRectangleProfileDef", ProfileType="AREA", XDim=3048., YDim=3048.)
    solid = make("IfcExtrudedAreaSolid", SweptArea=profile, Position=axis,
                 ExtrudedDirection=make("IfcDirection", DirectionRatios=(0., 0., 1.)), Depth=3048.)
    space = make("IfcSpace", GlobalId=gid(), Name="Room", ObjectPlacement=placement(0, 0, 0),
                 Representation=shape(solid, "Body", "SweptSolid"), CompositionType="ELEMENT")
    fixture = make("IfcLightFixture", GlobalId=gid(), Name="Lamp", ObjectPlacement=placement(0, 0, 3048))
    line = make("IfcPolyline", Points=[origin, make("IfcCartesianPoint", Coordinates=(3048., 0., 0.))])
    conduit = make("IfcCableCarrierSegment", GlobalId=gid(), Name="Conduit",
                   ObjectPlacement=placement(3048, 0, 0), Representation=shape(line, "Axis", "Curve3D"))
    return model.to_string().encode(), space.GlobalId, fixture.GlobalId, conduit.GlobalId


class SpecificationToolsTests(unittest.TestCase):
    def test_guide_index_and_explicit_edits(self):
        report = inspect_ufgs({"source_path": "guide.SEC", "source_evidence": "test"}, GUIDE)
        choice = next(row for row in report["blocks"] if row["text"].startswith("Select"))
        self.assertIn("<MET>", choice["xml"])
        self.assertIn("<ENG>", choice["xml"])
        self.assertIn("[", choice["preceding_text"])
        docx = create_ufgs_docx(edits(), GUIDE)
        with zipfile.ZipFile(BytesIO(docx)) as archive:
            self.assertIn(b"1.1 GENERAL", archive.read("word/document.xml"))
        bad = edits()
        bad["paragraphs"][5]["text"] += " [choice]"
        with self.assertRaisesRegex(InputError, "unresolved"):
            create_ufgs_docx(bad, GUIDE)
        bad = edits()
        bad["source_sha256"] = "outdated"
        with self.assertRaisesRegex(InputError, "does not match"):
            create_ufgs_docx(bad, GUIDE)

    def test_guide_dispositions_require_coverage_and_flag_unresolved_choices(self):
        inspection = inspect_ufgs({"source_path": "guide.SEC", "source_evidence": "test"}, GUIDE)
        choices = [{"source_id": block["id"], "action": "retain", "evidence": "test"}
                   for block in inspection["blocks"] if "NTE" not in block["ancestors"]]
        request = {"source_path": "guide.SEC", "source_evidence": "test",
                   "source_sha256": inspection["sha256"], "decisions": choices[:-1]}
        result = review_ufgs_decisions(request, GUIDE)
        self.assertTrue(result["undecided_source_ids"])
        self.assertTrue(any("markup" in issue for issue in result["issues"]))
        request["decisions"] = choices
        choice = next(row for row in choices if row["source_id"] == next(
            block["id"] for block in inspection["blocks"] if block["text"].startswith("Select")))
        choice.update({"action": "edit", "text": "Select three feet."})
        result = review_ufgs_decisions(request, GUIDE)
        self.assertEqual(result["comparison"], "all_indexed_blocks_decided")
        request["decisions"].append(choices[0])
        with self.assertRaisesRegex(InputError, "uniquely"):
            review_ufgs_decisions(request, GUIDE)

    def test_flagged_draft_is_linked_to_candidate_markup_without_guessing(self):
        data = {"source_path": "guide.SEC", "source_evidence": "test",
                "draft_path": "draft.docx", "draft_evidence": "test"}
        result = review_ufgs_flags(data, GUIDE, flagged_draft())
        self.assertEqual(result["flagged_count"], 3)
        choice = result["flags"][0]
        self.assertEqual(choice["paragraph_number"], 2)
        candidate = choice["guide_candidates"][0]
        self.assertIn("<ENG>three feet</ENG>", candidate["xml"])
        self.assertIn("[", candidate["preceding_text"])
        self.assertIn("]", candidate["following_text"])
        self.assertEqual(result["flags"][1]["reasons"], ["note_marker"])
        self.assertEqual(result["flags"][2]["guide_candidates"], [])
        self.assertIn("not verified provenance", result["limitations"])
        with self.assertRaisesRegex(InputError, "does not match"):
            review_ufgs_flags(data, GUIDE, flagged_draft("SECTION 26 51 00"))

    def test_flag_review_dispatch_protects_both_sources(self):
        data = {"source_path": "guide.SEC", "source_evidence": "test",
                "draft_path": "draft.docx", "draft_evidence": "test"}

        class FakeSession:
            workdir = "/filesystem"
            files = {"guide.SEC": GUIDE, "draft.docx": flagged_draft(), "input.yaml": yaml.safe_dump(data).encode()}
            writes = {}

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

            async def log(self, _text):
                pass

        session = FakeSession()
        agent = Agent(session)
        message = asyncio.run(agent.run_tool(
            "review_ufgs_flags", {"input_path": "input.yaml", "output_path": "flags.json"}))
        self.assertIn("Checker status: partial", message)
        self.assertIn('"flagged_count": 3', session.writes["flags.json"])
        for path in ("guide.SEC", "draft.docx", "input.yaml"):
            message = asyncio.run(agent.run_tool(
                "review_ufgs_flags", {"input_path": "input.yaml", "output_path": path}))
            self.assertIn("must differ", message)

    def test_generator_sequence_calculation_and_omissions(self):
        result = check_generator_steps(step_input())
        self.assertAlmostEqual(result["steps"][0]["voltage_dip_pct"], 200 / 102)
        self.assertAlmostEqual(result["steps"][1]["voltage_dip_pct"], 400 / 105)
        self.assertAlmostEqual(result["steps"][1]["recovery_s"], 0.6 + 0.08 * 400 / 105)
        self.assertEqual(result["comparison"], "supplied_sequence_within_limits")
        incomplete = step_input()
        incomplete["steps"] = [["M"]]
        result = check_generator_steps(incomplete)
        self.assertEqual(result["comparison"], "issues_found")
        self.assertEqual(len(result["issues"]), 2)
        duplicate = step_input()
        duplicate["steps"] = [["E"], ["M", "E"]]
        with self.assertRaisesRegex(InputError, "more than once"):
            check_generator_steps(duplicate)

    def test_generator_caller_supplied_transfer_order(self):
        data = step_input()
        data["step_order_constraints"] = [
            {"id": "transfer-order", "before": ["E"], "after": ["M"], "evidence": "test"}
        ]
        result = check_generator_steps(data)
        self.assertEqual(result["step_order_checks"][0]["comparison"], "ordered")
        data["steps"] = [["E", "M"]]
        result = check_generator_steps(data)
        self.assertEqual(result["comparison"], "issues_found")
        self.assertEqual(result["step_order_checks"][0]["comparison"], "not_ordered")
        data["steps"] = [["E"]]
        result = check_generator_steps(data)
        self.assertEqual(result["step_order_checks"][0]["comparison"], "inconclusive")
        data["step_order_constraints"][0]["after"] = ["unknown"]
        with self.assertRaisesRegex(InputError, "unknown load tag"):
            check_generator_steps(data)

    def test_ifc_units_positions_space_and_axis(self):
        source, room, light, conduit = model_bytes()
        result = extract_electrical_ifc({"source_path": "model.ifc", "source_evidence": "test"}, source)
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["spaces"][0]["guid"], room)
        self.assertAlmostEqual(result["spaces"][0]["area_ft2"], 100)
        self.assertEqual(result["fixtures"][0]["guid"], light)
        self.assertEqual(result["fixtures"][0]["geometric_space_candidates"], [room])
        self.assertEqual(result["fixtures"][0]["position_ft"], [0, 0, 10])
        self.assertEqual(result["raceway_segments"][0]["guid"], conduit)
        self.assertAlmostEqual(result["raceway_segments"][0]["axis_length_ft"], 10)
        self.assertEqual(result["raceway_segments"][0]["axis_points_ft"][0], [10, 0, 0])
        request = {"source_path": "model.ifc", "source_evidence": "test",
                   "routes": [{"id": "F1", "segment_guids": [conduit], "evidence": "reviewed"}]}
        self.assertAlmostEqual(extract_electrical_ifc(request, source)["routes"][0]["length_ft"], 10)
        request["routes"][0]["segment_guids"].append(conduit)
        with self.assertRaisesRegex(InputError, "selected more than once"):
            extract_electrical_ifc(request, source)

    def test_ifc_storey_disambiguates_shared_floor_ceiling(self):
        source, room_guid, light_guid, _ = model_bytes()
        model = ifcopenshell.file.from_string(source.decode())
        room = model.by_guid(room_guid)
        light = model.by_guid(light_guid)
        lower = model.create_entity("IfcBuildingStorey", GlobalId=ifcopenshell.guid.new(), Name="Lower",
                                    CompositionType="ELEMENT")
        upper = model.create_entity("IfcBuildingStorey", GlobalId=ifcopenshell.guid.new(), Name="Upper",
                                    CompositionType="ELEMENT")
        position = model.create_entity("IfcCartesianPoint", Coordinates=(0., 0., 3048.))
        axis = model.create_entity("IfcAxis2Placement3D", Location=position)
        placement = model.create_entity("IfcLocalPlacement", RelativePlacement=axis)
        other = model.create_entity("IfcSpace", GlobalId=ifcopenshell.guid.new(), Name="Upper room",
                                    ObjectPlacement=placement, Representation=room.Representation,
                                    CompositionType="ELEMENT")
        model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(),
                            RelatingObject=lower, RelatedObjects=[room])
        model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(),
                            RelatingObject=upper, RelatedObjects=[other])
        model.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(),
                            RelatingStructure=lower, RelatedElements=[light])
        report = extract_electrical_ifc({"source_path": "model.ifc", "source_evidence": "test"},
                                        model.to_string().encode())
        fixture = report["fixtures"][0]
        self.assertEqual(len(fixture["geometric_space_candidates"]), 2)
        self.assertEqual(fixture["eligible_space_candidates"], [room_guid])
        self.assertEqual(fixture["storey_guid"], lower.GlobalId)
        self.assertEqual(report["issues"], [])

    def test_fixture_inventory_uses_reference_and_preserves_unresolved(self):
        source, room_guid, light_guid, _ = model_bytes()
        model = ifcopenshell.file.from_string(source.decode())
        light = model.by_guid(light_guid)
        light.ObjectType = "not-the-reference"
        property_value = model.create_entity(
            "IfcPropertySingleValue", Name="Reference",
            NominalValue=model.create_entity("IfcLabel", "L1"))
        pset = model.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(),
                                   Name="Pset_LightFixtureTypeCommon", HasProperties=[property_value])
        model.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(),
                            RelatedObjects=[light], RelatingPropertyDefinition=pset)
        missing_ref = model.create_entity("IfcLightFixture", GlobalId=ifcopenshell.guid.new(),
                                          Name="Missing reference", ObjectType="L1",
                                          ObjectPlacement=light.ObjectPlacement)
        unplaced = model.create_entity("IfcLightFixture", GlobalId=ifcopenshell.guid.new(), Name="Unplaced")
        result = extract_electrical_ifc({"source_path": "model.ifc", "source_evidence": "test"},
                                        model.to_string().encode())
        self.assertEqual(result["model_fixture_count"], 3)
        self.assertEqual(result["fixture_inventory"], [{
            "space_guid": room_guid, "reference": "L1", "quantity": 1, "fixture_guids": [light_guid],
        }])
        unresolved = {row["guid"]: row["reasons"] for row in result["unresolved_fixtures"]}
        self.assertEqual(unresolved[missing_ref.GlobalId], ["missing_or_invalid_reference"])
        self.assertEqual(unresolved[unplaced.GlobalId], ["unsupported_placement"])
        self.assertTrue(any("unsupported local placement" in issue for issue in result["issues"]))

    def test_fixture_inventory_excludes_ambiguous_room(self):
        source, room_guid, light_guid, _ = model_bytes()
        model = ifcopenshell.file.from_string(source.decode())
        room = model.by_guid(room_guid)
        model.create_entity("IfcSpace", GlobalId=ifcopenshell.guid.new(), Name="Overlapping",
                            ObjectPlacement=room.ObjectPlacement, Representation=room.Representation,
                            CompositionType="ELEMENT")
        report = extract_electrical_ifc({"source_path": "model.ifc", "source_evidence": "test"},
                                        model.to_string().encode())
        self.assertEqual(report["fixture_inventory"], [])
        self.assertEqual(report["unresolved_fixtures"], [{
            "guid": light_guid, "reasons": ["missing_or_invalid_reference", "space_assignment_not_unique"],
        }])

    def test_nested_package_and_unresolved_choices(self):
        wb = Workbook()
        wb.remove(wb.active)
        for name, headers in HEADERS.items():
            sheet = wb.create_sheet(name)
            sheet.append(list(headers) + ["extra"])
            if name not in ("Register", "Findings"):
                sheet.append(["example"])
        output = BytesIO()
        wb.save(output)
        archive = BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("specs/section.docx", create_ufgs_docx(edits(), GUIDE))
            z.writestr("design_basis.xlsx", output.getvalue())
        data = {"archive_path": "package.zip", "source_evidence": "test",
                "sections": [{"path": "specs/section.docx", "number": "26 20 00"}],
                "known_sections": ["26 20 00", "26 08 00"]}
        report = review_spec_package(data, archive.getvalue())
        self.assertEqual(report["comparison"], "structure_matches")
        self.assertEqual(len(report["sheets"]), 7)
        self.assertEqual(report["sheets"]["Feeders"]["nonempty_rows"], 1)
        modified = edits()
        modified["paragraphs"][4]["text"] = "1.1 SECTION 26 08 00"
        modified["paragraphs"][5]["text"] += " NOTE: review."
        archive = BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("specs/section.docx", create_ufgs_docx(modified, GUIDE))
            z.writestr("design_basis.xlsx", output.getvalue())
        report = review_spec_package(data, archive.getvalue())
        self.assertTrue(any("NOTE:" in issue for issue in report["issues"]))
        self.assertFalse(any("unlisted section" in issue for issue in report["issues"]))

    def test_harness_dispatch_generator(self):
        class FakeSession:
            workdir = "/filesystem"

            async def read_file(self, path):
                return yaml.safe_dump(step_input()).encode()

            async def write_file(self, path, contents):
                self.result = contents
                return len(contents)

            async def log(self, _text):
                pass

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_generator_steps", {"input_path": "steps.yaml", "output_path": "result.json"}))
        self.assertIn("partial", message)
        self.assertIn("supplied_sequence_within_limits", session.result)

    def test_harness_dispatch_guide_and_ifc(self):
        model, _, _, _ = model_bytes()

        class FakeSession:
            workdir = "/filesystem"
            files = {"guide.SEC": GUIDE, "model.ifc": model,
                     "guide.yaml": yaml.safe_dump({"source_path": "guide.SEC", "source_evidence": "test"}).encode(),
                     "edit.yaml": yaml.safe_dump(edits()).encode(),
                     "ifc.yaml": yaml.safe_dump({"source_path": "model.ifc", "source_evidence": "test"}).encode()}
            writes = {}

            async def read_file(self, path):
                return self.files[path]

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

            async def log(self, _text):
                pass

        session = FakeSession()
        for name, input_path, output_path in (
            ("inspect_ufgs", "guide.yaml", "guide.json"),
            ("create_ufgs_docx", "edit.yaml", "guide.docx"),
            ("extract_electrical_ifc", "ifc.yaml", "model.json"),
        ):
            result = asyncio.run(Agent(session).run_tool(name, {"input_path": input_path, "output_path": output_path}))
            self.assertIn("Wrote", result)
            self.assertIn(output_path, session.writes)
        collision = asyncio.run(Agent(session).run_tool(
            "inspect_ufgs", {"input_path": "guide.yaml", "output_path": "guide.SEC"}))
        self.assertIn("must differ", collision)


if __name__ == "__main__":
    unittest.main()
