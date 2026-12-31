"""Tests for general 2D DXF geometry, block, text and Shapely spatial inspection."""

from __future__ import annotations

from io import StringIO
import math
import unittest

import ezdxf

from engineering.common.validation import InputError
from engineering.common.visual_geometry.dxf_inspect import inspect_dxf_geometry


def _sample_dxf() -> bytes:
    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.M
    doc.layers.add("PARCEL")
    doc.layers.add("BLDG")
    doc.layers.add("PIPES")
    doc.layers.add("WALLS")
    doc.layers.add("HIDDEN_LAYER")
    doc.layers.get("HIDDEN_LAYER").off()

    msp = doc.modelspace()
    # Parcel polygon 0..20 x 0..10 (area=200, perim=60)
    msp.add_lwpolyline([(0, 0), (20, 0), (20, 10), (0, 10)], close=True, dxfattribs={"layer": "PARCEL"})
    # Building inside parcel: 2..12 x 2..8 (area=60)
    msp.add_lwpolyline([(2, 2), (12, 2), (12, 8), (2, 8)], close=True, dxfattribs={"layer": "BLDG"})
    # Out-of-bounds building extending past x=20
    msp.add_lwpolyline([(18, 2), (22, 2), (22, 5), (18, 5)], close=True, dxfattribs={"layer": "BLDG"})
    # Wall along y=5 from x=0..15, and pipes: one crossing wall, one 0.5m away, one touching at y=5
    msp.add_line((0, 5), (15, 5), dxfattribs={"layer": "WALLS"})
    msp.add_line((5, 3), (5, 7), dxfattribs={"layer": "PIPES"})       # crosses wall
    msp.add_line((8, 5.5), (10, 5.5), dxfattribs={"layer": "PIPES"})  # 0.5m clearance
    msp.add_line((12, 5), (12, 7), dxfattribs={"layer": "PIPES"})     # 0m touch at y=5
    msp.add_circle((3, 3), radius=1.0, dxfattribs={"layer": "HIDDEN_LAYER"})

    # Text & formatted MTEXT
    msp.add_text("NORTH WALL", dxfattribs={"insert": (1, 9), "layer": "WALLS"})
    msp.add_mtext(r"{\fArial|b1;PIPE DN150\PSLOPE 1%}", dxfattribs={"insert": (5, 7), "layer": "PIPES"})

    # Block with attribute and geometry
    blk = doc.blocks.new("VALVE")
    blk.add_circle((0, 0), radius=0.5)
    ref = msp.add_blockref("VALVE", (6, 5), dxfattribs={"layer": "PIPES", "rotation": 90})
    ref.add_attrib("TAG", "V-101", insert=(6, 5.5))

    buf = StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")


class DxfInspectTests(unittest.TestCase):
    def test_inventory_units_layers_blocks_and_cleaned_text(self):
        raw = _sample_dxf()
        report = inspect_dxf_geometry("site.dxf", raw)
        self.assertEqual(report["units"], "Meters")
        self.assertAlmostEqual(report["unit_to_meters"], 1.0)
        self.assertEqual(report["block_counts"], {"VALVE": 1})
        self.assertEqual(report["inserts"][0]["attribs"], {"TAG": "V-101"})

        layers = {lyr["name"]: lyr for lyr in report["layers"]}
        self.assertAlmostEqual(layers["PARCEL"]["total_area"], 200.0, places=2)
        self.assertAlmostEqual(layers["PARCEL"]["total_length"], 60.0, places=2)
        self.assertFalse(layers["HIDDEN_LAYER"]["on"])
        self.assertEqual(layers["HIDDEN_LAYER"]["total_area"], 0.0)  # off layer skipped by default

        # Including off layers measures the circle (pi * r^2)
        with_off = inspect_dxf_geometry("site.dxf", raw, include_off_layers=True)
        off_layers = {lyr["name"]: lyr for lyr in with_off["layers"]}
        self.assertAlmostEqual(off_layers["HIDDEN_LAYER"]["total_area"], math.pi, places=2)

        text_vals = {t["text"] for t in report["texts"]}
        self.assertIn("NORTH WALL", text_vals)
        self.assertIn("V-101", text_vals)
        self.assertTrue(any("PIPE DN150" in t and "SLOPE 1%" in t for t in text_vals))

    def test_spatial_overlap_touch_clearance_and_containment(self):
        raw = _sample_dxf()
        report = inspect_dxf_geometry(
            "site.dxf",
            raw,
            explode_blocks=False,
            spatial_checks=[
                {"name": "bldg_in_parcel", "layer_a": "BLDG", "layer_b": "PARCEL", "mode": "containment"},
                {"name": "pipe_cross_wall", "layer_a": "PIPES", "layer_b": "WALLS", "mode": "overlap"},
                {"name": "pipe_touch_wall", "layer_a": "PIPES", "layer_b": "WALLS", "mode": "touch"},
                {"name": "pipe_clear_wall", "layer_a": "PIPES", "layer_b": "WALLS", "mode": "clearance", "min_clearance": 1.0},
            ],
        )
        by_name = {r["name"]: r for r in report["spatial_results"]}
        self.assertEqual(by_name["bldg_in_parcel"]["inside_count"], 1)
        self.assertEqual(by_name["bldg_in_parcel"]["outside_count"], 1)
        self.assertTrue(by_name["bldg_in_parcel"]["outside"][0]["partially_inside"])

        self.assertEqual(by_name["pipe_cross_wall"]["hit_count"], 1)  # only the crossing pipe
        self.assertEqual(by_name["pipe_touch_wall"]["hit_count"], 2)  # crossing + 0m touching pipe
        self.assertEqual(by_name["pipe_clear_wall"]["hit_count"], 3)  # crossing + touch + 0.5m clearance

    def test_invalid_inputs(self):
        raw = _sample_dxf()
        with self.assertRaises(InputError):
            inspect_dxf_geometry("bad.dxf", b"not a dxf")
        with self.assertRaises(InputError):
            inspect_dxf_geometry("site.dxf", raw, layout="NoSuchLayout")
        with self.assertRaises(InputError):
            inspect_dxf_geometry("site.dxf", raw, spatial_checks=[{"layer_a": "A", "layer_b": "B", "mode": "bad"}])


if __name__ == "__main__":
    unittest.main()
