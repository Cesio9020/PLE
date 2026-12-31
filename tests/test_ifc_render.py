from __future__ import annotations

import asyncio
from io import BytesIO
import posixpath
import unittest

import ifcopenshell
import numpy as np
from PIL import Image

from engineering.common.validation import InputError
from engineering.common.visual_geometry.ifc_render import render_ifc_views
from harness_tools import common


def _box_ifc(include_missing_rep: bool = False) -> tuple[bytes, dict[str, str]]:
    """Create a minimal valid IFC4 model with a slab, wall, pipe and cable tray."""
    model = ifcopenshell.file(schema="IFC4")
    project = model.create_entity("IfcProject", GlobalId=ifcopenshell.guid.new(), Name="Test")
    length = model.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    units = model.create_entity("IfcUnitAssignment", Units=[length])
    project.UnitsInContext = units

    origin = model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    zdir = model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    xdir = model.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    world = model.create_entity("IfcAxis2Placement3D", Location=origin, Axis=zdir, RefDirection=xdir)
    ctx = model.create_entity(
        "IfcGeometricRepresentationContext",
        ContextIdentifier="Model",
        ContextType="Model",
        CoordinateSpaceDimension=3,
        Precision=1e-5,
        WorldCoordinateSystem=world,
    )
    body_ctx = model.create_entity(
        "IfcGeometricRepresentationSubContext",
        ContextIdentifier="Body",
        ContextType="Model",
        ParentContext=ctx,
        TargetView="MODEL_VIEW",
    )
    project.RepresentationContexts = [ctx]

    site = model.create_entity("IfcSite", GlobalId=ifcopenshell.guid.new(), Name="Site")
    building = model.create_entity("IfcBuilding", GlobalId=ifcopenshell.guid.new(), Name="B1")
    storey = model.create_entity("IfcBuildingStorey", GlobalId=ifcopenshell.guid.new(), Name="L1", Elevation=0.0)
    model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=project, RelatedObjects=[site])
    model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=site, RelatedObjects=[building])
    model.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=building, RelatedObjects=[storey])

    def add_box(cls_name: str, name: str, pos: tuple[float, float, float], size: tuple[float, float, float]) -> str:
        dx, dy, dz = size
        loc = model.create_entity("IfcCartesianPoint", Coordinates=pos)
        ax = model.create_entity("IfcAxis2Placement3D", Location=loc, Axis=zdir, RefDirection=xdir)
        placement = model.create_entity("IfcLocalPlacement", RelativePlacement=ax)
        profile = model.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=dx, YDim=dy)
        solid = model.create_entity(
            "IfcExtrudedAreaSolid", SweptArea=profile, ExtrudedDirection=zdir, Depth=dz,
        )
        shape = model.create_entity(
            "IfcShapeRepresentation", ContextOfItems=body_ctx, RepresentationIdentifier="Body",
            RepresentationType="SweptSolid", Items=[solid],
        )
        rep = model.create_entity("IfcProductDefinitionShape", Representations=[shape])
        el = model.create_entity(
            cls_name, GlobalId=ifcopenshell.guid.new(), Name=name, ObjectPlacement=placement, Representation=rep,
        )
        model.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(),
                            RelatingStructure=storey, RelatedElements=[el])
        return el.GlobalId

    ids = {
        "slab": add_box("IfcSlab", "FloorSlab", (0.0, 0.0, -0.2), (10.0, 6.0, 0.2)),
        "wall": add_box("IfcWall", "NorthWall", (0.0, 2.8, 0.0), (10.0, 0.3, 3.0)),
        "pipe": add_box("IfcPipeSegment", "ChilledPipe", (0.0, 0.0, 2.6), (8.0, 0.25, 0.25)),
        "tray": add_box("IfcCableCarrierSegment", "MainTray", (0.0, -1.2, 2.8), (8.0, 0.6, 0.15)),
        "opening": add_box("IfcOpeningElement", "Void", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)),
    }
    if include_missing_rep:
        ghost = model.create_entity("IfcPipeSegment", GlobalId=ifcopenshell.guid.new(), Name="NoGeom")
        model.create_entity("IfcRelContainedInSpatialStructure", GlobalId=ifcopenshell.guid.new(),
                            RelatingStructure=storey, RelatedElements=[ghost])
        ids["ghost"] = ghost.GlobalId
    return model.to_string().encode("utf-8"), ids


class IfcRenderTests(unittest.TestCase):
    def test_sheet_and_single_views(self):
        source, ids = _box_ifc(include_missing_rep=True)
        sheet = render_ifc_views("model.ifc", source)
        self.assertEqual(sheet.metadata["schema"], "IFC4")
        self.assertEqual(sheet.metadata["source_length_unit"], "metre")
        self.assertEqual(sheet.metadata["rendered_count"], 4)  # opening & NoGeom excluded
        self.assertEqual(set(sheet.metadata["class_counts"]), {
            "IfcSlab", "IfcWall", "IfcPipeSegment", "IfcCableCarrierSegment",
        })
        self.assertEqual(sheet.metadata["view_size_px"], [1800, 1350])
        self.assertIn("plotted in metres", sheet.summary)
        with Image.open(BytesIO(sheet.contents)) as img:
            self.assertEqual(img.size, (1800, 1350))
            self.assertEqual(img.format, "PNG")

        for view in ("plan", "front", "side", "iso"):
            single = render_ifc_views("model.ifc", source, view=view, labels=False)
            self.assertEqual(single.metadata["view"], view)
            with Image.open(BytesIO(single.contents)) as img:
                self.assertEqual(img.size, (1400, 1050))
                arr = np.asarray(img)
                # Ensure geometry was actually drawn (not a blank canvas).
                self.assertGreater(np.std(arr), 10.0)

        self.assertNotIn(ids["opening"], sheet.metadata["class_counts"])

    def test_class_filter_and_highlight(self):
        source, ids = _box_ifc()
        filtered = render_ifc_views("model.ifc", source, view="plan", ifc_classes=["IfcFlowSegment"])
        self.assertEqual(filtered.metadata["rendered_count"], 2)
        self.assertEqual(set(filtered.metadata["class_counts"]), {"IfcPipeSegment", "IfcCableCarrierSegment"})

        plain = render_ifc_views("model.ifc", source, view="iso", labels=False)
        highlighted = render_ifc_views(
            "model.ifc", source, view="iso", highlight_ids=[ids["pipe"], "missing-guid"], labels=True,
        )
        self.assertEqual(highlighted.metadata["highlight_missing_ids"], ["missing-guid"])
        with Image.open(BytesIO(plain.contents)) as a, Image.open(BytesIO(highlighted.contents)) as b:
            diff = np.abs(np.asarray(a, dtype=int) - np.asarray(b, dtype=int)).mean()
            self.assertGreater(diff, 1.0)

    def test_invalid_inputs(self):
        source, _ = _box_ifc()
        with self.assertRaises(InputError):
            render_ifc_views("bad.ifc", b"not an ifc")
        with self.assertRaises(InputError):
            render_ifc_views("model.ifc", source, view="diagonal")
        with self.assertRaises(InputError):
            render_ifc_views("model.ifc", source, ifc_classes=["IfcNonExistentClass"])
        with self.assertRaises(InputError):
            render_ifc_views("model.ifc", source, max_elements=0)
        with self.assertRaises(InputError):
            render_ifc_views("model.ifc", source, exclude_classes=["IfcNonExistentClass"])
        with self.assertRaises(InputError):
            render_ifc_views("model.ifc", source, z_range_m=[3.0, 2.0])
        with self.assertRaises(InputError):
            render_ifc_views("model.ifc", source, z_range_m=[1.0])

    def test_exclude_classes_and_z_range_slice(self):
        source, _ = _box_ifc()
        no_arch = render_ifc_views(
            "model.ifc", source, view="plan", exclude_classes=["IfcSlab", "IfcWall"],
        )
        self.assertEqual(no_arch.metadata["rendered_count"], 2)
        self.assertEqual(
            set(no_arch.metadata["class_counts"]),
            {"IfcPipeSegment", "IfcCableCarrierSegment"},
        )

        upper = render_ifc_views("model.ifc", source, view="plan", z_range_m=[2.5, 3.2])
        self.assertEqual(upper.metadata["z_range_m"], [2.5, 3.2])
        self.assertEqual(upper.metadata["rendered_count"], 3)
        self.assertNotIn("IfcSlab", upper.metadata["class_counts"])

        mep_slice = render_ifc_views(
            "model.ifc", source, view="plan", exclude_classes=["IfcWall"], z_range_m=[2.5, 3.2],
        )
        self.assertEqual(mep_slice.metadata["rendered_count"], 2)
        self.assertEqual(
            set(mep_slice.metadata["class_counts"]),
            {"IfcPipeSegment", "IfcCableCarrierSegment"},
        )

    def test_dispatch_queues_image_and_guards_limits(self):
        source, ids = _box_ifc()

        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def read_file(self, _path):
                return source

            async def write_file(self, path, content):
                self.writes[path] = content
                return len(content)

        class FakeAgent:
            def __init__(self):
                self.session = FakeSession()
                self.pending_images = []
                self.sheets_viewed = 0

            def path(self, p):
                return posixpath.normpath(posixpath.join("/work", p))

        agent = FakeAgent()
        result = asyncio.run(common.dispatch(
            agent,
            "render_ifc_views",
            {"ifc_path": "out/model.ifc", "highlight_ids": [ids["pipe"]], "output_path": "out/preview.png"},
            lambda text, limit=30000: text[:limit],
        ))
        self.assertIn("Image is supplied in the following user message.", result)
        self.assertIn("Saved ", result)
        self.assertEqual(len(agent.pending_images), 1)
        self.assertTrue(agent.pending_images[0][1].startswith("data:image/png;base64,"))
        self.assertEqual(agent.sheets_viewed, 0)
        self.assertTrue(agent.session.writes["out/preview.png"].startswith(b"\x89PNG"))

        with self.assertRaises(InputError):
            asyncio.run(common.dispatch(
                agent,
                "render_ifc_views",
                {"ifc_path": "out/model.ifc", "output_path": "out/model.ifc"},
                lambda text, limit=30000: text[:limit],
            ))

        agent.pending_images.extend([("x", "y")] * 3)
        with self.assertRaises(InputError):
            asyncio.run(common.dispatch(
                agent,
                "render_ifc_views",
                {"ifc_path": "out/model.ifc"},
                lambda text, limit=30000: text[:limit],
            ))


if __name__ == "__main__":
    unittest.main()
