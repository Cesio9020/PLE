"""Tests for 3D IFC routing connectivity, slope/elevation and property-set auditing."""

from __future__ import annotations

import unittest

import ifcopenshell
import ifcopenshell.api

from engineering.common.validation import InputError
from engineering.common.visual_geometry.ifc_connectivity import check_ifc_connectivity


def _build_piping_ifc() -> tuple[bytes, dict[str, str]]:
    m = ifcopenshell.file(schema="IFC4")
    p = m.create_entity("IfcProject", GlobalId=ifcopenshell.guid.new(), Name="Test")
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

    def add_pipe(name: str, pos: tuple[float, float, float], axis_dir: tuple[float, float, float], length_m: float, diam_mm: float | None = 100.0):
        # Extrude circular profile along axis_dir
        norm = sum(v * v for v in axis_dir) ** 0.5
        ud = tuple(v / norm for v in axis_dir)
        # pick perpendicular ref dir
        ref = (0.0, 1.0, 0.0) if abs(ud[0]) > 0.9 else (1.0, 0.0, 0.0)
        ax = m.create_entity(
            "IfcAxis2Placement3D",
            Location=m.create_entity("IfcCartesianPoint", Coordinates=pos),
            Axis=m.create_entity("IfcDirection", DirectionRatios=ud),
            RefDirection=m.create_entity("IfcDirection", DirectionRatios=ref),
        )
        pl = m.create_entity("IfcLocalPlacement", RelativePlacement=ax)
        prof = m.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=0.05)
        solid = m.create_entity("IfcExtrudedAreaSolid", SweptArea=prof, ExtrudedDirection=z, Depth=length_m)
        sh = m.create_entity(
            "IfcShapeRepresentation", ContextOfItems=b, RepresentationIdentifier="Body",
            RepresentationType="SweptSolid", Items=[solid],
        )
        rep = m.create_entity("IfcProductDefinitionShape", Representations=[sh])
        el = m.create_entity("IfcPipeSegment", GlobalId=ifcopenshell.guid.new(), Name=name, ObjectPlacement=pl, Representation=rep)
        if diam_mm is not None:
            pset = ifcopenshell.api.run("pset.add_pset", m, product=el, name="Pset_PipeSegmentCommon")
            ifcopenshell.api.run("pset.edit_pset", m, pset=pset, properties={"NominalDiameter": diam_mm})
        return el

    # Connected sloped run: Seg1 (0..4m, 2% slope) + Seg2 (4.005..8.005m, 5mm gap, 2% slope)
    s1 = add_pipe("Seg1", (0.0, 0.0, 2.0), (1.0, 0.0, -0.02), 4.0, diam_mm=150.0)
    s2 = add_pipe("Seg2", (4.005, 0.0, 1.92), (1.0, 0.0, -0.02), 4.0, diam_mm=150.0)
    # Floating isolated flat pipe (0% slope, missing Pset_PipeSegmentCommon!)
    s3 = add_pipe("FloatingPipe", (0.0, 5.0, 2.0), (1.0, 0.0, 0.0), 3.0, diam_mm=None)

    return m.to_string().encode("utf-8"), {"s1": s1.GlobalId, "s2": s2.GlobalId, "s3": s3.GlobalId}


class IfcConnectivityTests(unittest.TestCase):
    def test_connectivity_components_slopes_and_pset_audit(self):
        raw, ids = _build_piping_ifc()
        report = check_ifc_connectivity(
            "pipes.ifc",
            raw,
            ifc_classes=["IfcPipeSegment"],
            gap_tolerance_mm=15.0,
            required_psets=["Pset_PipeSegmentCommon.NominalDiameter"],
            min_slope_pct=1.0,
            max_slope_pct=5.0,
        )
        self.assertEqual(report["element_count"], 3)
        self.assertEqual(report["component_count"], 2)
        self.assertEqual(report["components"][0]["element_count"], 2)
        self.assertEqual(report["isolated_count"], 1)
        self.assertEqual(report["isolated_elements"][0]["id"], ids["s3"])
        self.assertEqual(report["open_end_count"], 2)

        # FloatingPipe has 0% slope -> flagged as outlier (< 1.0%)
        self.assertEqual(report["slope_outlier_count"], 1)
        self.assertEqual(report["slope_outliers"][0]["id"], ids["s3"])

        # Property audit catches missing Pset_PipeSegmentCommon.NominalDiameter on FloatingPipe
        audit = report["property_audit"][0]
        self.assertEqual(audit["present_count"], 2)
        self.assertEqual(audit["missing_count"], 1)
        self.assertEqual(audit["missing_ids"], [ids["s3"]])

    def test_invalid_inputs(self):
        raw, _ = _build_piping_ifc()
        with self.assertRaises(InputError):
            check_ifc_connectivity("bad.ifc", b"nope")
        with self.assertRaises(InputError):
            check_ifc_connectivity("pipes.ifc", raw, ifc_classes=["IfcNotReal"])
        with self.assertRaises(InputError):
            check_ifc_connectivity("pipes.ifc", raw, min_slope_pct=5.0, max_slope_pct=1.0)


if __name__ == "__main__":
    unittest.main()
