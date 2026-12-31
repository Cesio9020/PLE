"""Tests for visual and structural engineering file diffing (PDF, IFC, XLSX, DOCX, DXF, JSON)."""

from __future__ import annotations

import io
import json
import unittest
import zipfile

import ezdxf
import ifcopenshell
from openpyxl import Workbook
from PIL import Image

from engineering.common.file_diff import diff_engineering_files
from engineering.common.validation import InputError
from tests.test_drawing_aids import pdf_with


def _simple_ifc(pipe_x: float, pipe_name: str = "P1", add_second: bool = False) -> tuple[bytes, str]:
    m = ifcopenshell.file(schema="IFC4")
    p = m.create_entity("IfcProject", GlobalId="0000000000000000000001", Name="T")
    length = m.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    p.UnitsInContext = m.create_entity("IfcUnitAssignment", Units=[length])
    o = m.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0))
    z = m.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0))
    x = m.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0))
    w = m.create_entity("IfcAxis2Placement3D", Location=o, Axis=z, RefDirection=x)
    c = m.create_entity(
        "IfcGeometricRepresentationContext", ContextIdentifier="Model", ContextType="Model",
        CoordinateSpaceDimension=3, Precision=1e-5, WorldCoordinateSystem=w,
    )
    b = m.create_entity(
        "IfcGeometricRepresentationSubContext", ContextIdentifier="Body", ContextType="Model",
        ParentContext=c, TargetView="MODEL_VIEW",
    )
    p.RepresentationContexts = [c]

    def box(gid: str, name: str, pos: tuple[float, float, float]) -> None:
        pl = m.create_entity(
            "IfcLocalPlacement",
            RelativePlacement=m.create_entity(
                "IfcAxis2Placement3D",
                Location=m.create_entity("IfcCartesianPoint", Coordinates=pos), Axis=z, RefDirection=x,
            ),
        )
        pr = m.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=1.0, YDim=0.2)
        so = m.create_entity("IfcExtrudedAreaSolid", SweptArea=pr, ExtrudedDirection=z, Depth=0.2)
        sh = m.create_entity(
            "IfcShapeRepresentation", ContextOfItems=b, RepresentationIdentifier="Body",
            RepresentationType="SweptSolid", Items=[so],
        )
        re = m.create_entity("IfcProductDefinitionShape", Representations=[sh])
        m.create_entity("IfcPipeSegment", GlobalId=gid, Name=name, ObjectPlacement=pl, Representation=re)

    gid1 = "1111111111111111111111"
    box(gid1, pipe_name, (pipe_x, 0.0, 1.0))
    if add_second:
        box("2222222222222222222222", "P2", (3.0, 0.0, 1.0))
    return m.to_string().encode("utf-8"), gid1


def _simple_docx(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "word/document.xml",
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>",
        )
    return buf.getvalue()


class FileDiffTests(unittest.TestCase):
    def test_pdf_visual_and_text_diff(self):
        a = pdf_with(b"2 w 40 40 m 200 40 l S BT /F1 12 Tf 40 80 Td (REV A - 100 GPM) Tj ET")
        b = pdf_with(b"2 w 40 40 m 200 40 l S 250 40 m 350 120 l S BT /F1 12 Tf 40 80 Td (REV B - 150 GPM) Tj ET")
        res = diff_engineering_files("revA.pdf", a, "revB.pdf", b)
        self.assertEqual(res.report["kind"], "pdf")
        self.assertFalse(res.report["identical_pixels"])
        self.assertGreater(res.report["added_pixel_count"], 50)
        self.assertGreater(res.report["changed_region_count"], 0)
        self.assertIn("REV A - 100 GPM", res.report["removed_text"])
        self.assertIn("REV B - 150 GPM", res.report["added_text"])
        self.assertIsNotNone(res.visual_png)
        with Image.open(io.BytesIO(res.visual_png)) as img:
            self.assertEqual(img.format, "PNG")

    def test_ifc_diff_detects_moved_renamed_and_added_products(self):
        a, gid1 = _simple_ifc(0.0, "PipeOld", add_second=False)
        b, _ = _simple_ifc(0.25, "PipeNew", add_second=True)
        res = diff_engineering_files("a.ifc", a, "b.ifc", b, ifc_tolerance_mm=1.0)
        self.assertEqual(res.report["kind"], "ifc")
        self.assertEqual(res.report["added_count"], 1)
        self.assertEqual(res.report["removed_count"], 0)
        self.assertEqual(res.report["attribute_change_count"], 1)
        self.assertEqual(res.report["geometry_change_count"], 1)
        self.assertEqual(res.report["geometry_changes"][0]["id"], gid1)
        self.assertAlmostEqual(res.report["geometry_changes"][0]["max_bounds_delta_mm"], 250.0, places=1)

    def test_xlsx_docx_dxf_json_and_text_diffs(self):
        def wb_bytes(val: int, extra_sheet: bool = False) -> bytes:
            wb = Workbook()
            ws = wb.active
            ws.title = "Loads"
            ws["A1"] = "Load"
            ws["B1"] = val
            if extra_sheet:
                wb.create_sheet("Notes")["A1"] = "Added"
            b = io.BytesIO()
            wb.save(b)
            return b.getvalue()

        rx = diff_engineering_files("a.xlsx", wb_bytes(10), "b.xlsx", wb_bytes(15, True))
        self.assertEqual(rx.report["added_sheets"], ["Notes"])
        self.assertEqual(rx.report["cell_change_count"], 1)
        self.assertEqual(rx.report["cell_changes"][0]["cell"], "Loads!B1")

        rd = diff_engineering_files(
            "a.docx", _simple_docx(["Clause 1", "Limit is 50"]),
            "b.docx", _simple_docx(["Clause 1", "Limit is 40"]),
        )
        self.assertEqual(rd.report["change_block_count"], 1)

        def make_dxf(length: float, label: str) -> bytes:
            doc = ezdxf.new("R2010", setup=True)
            msp = doc.modelspace()
            msp.add_line((0, 0), (length, 0), dxfattribs={"layer": "L1"})
            msp.add_text(label, dxfattribs={"insert": (0, 1), "layer": "L1"})
            s = io.StringIO()
            doc.write(s)
            return s.getvalue().encode("utf-8")

        rdxf = diff_engineering_files("a.dxf", make_dxf(10.0, "OLD"), "b.dxf", make_dxf(12.5, "NEW"))
        self.assertEqual(rdxf.report["added_texts"], ["NEW"])
        self.assertEqual(rdxf.report["removed_texts"], ["OLD"])
        self.assertAlmostEqual(rdxf.report["layer_deltas"][0]["length_delta"], 2.5, places=3)

        rj = diff_engineering_files("a.json", json.dumps({"a": 1, "b": 2}).encode(), "b.json", json.dumps({"a": 1, "b": 3}).encode())
        self.assertEqual(rj.report["change_count"], 1)

        with self.assertRaises(InputError):
            diff_engineering_files("a.txt", b"x", "b.txt", b"y", max_changes=0)


if __name__ == "__main__":
    unittest.main()
