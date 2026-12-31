"""Tests for symbol matching, line tracing, DXF pages and scanned text in drawing views."""

import asyncio
from io import BytesIO, StringIO
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import ezdxf
from PIL import Image, ImageDraw, ImageFont

from engineering.common.validation import InputError
from engineering.common.visual_geometry.drawing_view import drawing_view
from engineering.common.visual_geometry.scan_text import number_differences, read_scan
from harness import Agent, DRAWING_CHECK, SECOND_READING, TRANSCRIBE
from tests.test_agent_loop import ScriptedAgent, answer
from tests.test_completion_checks import LocalSession
from tests.test_drawing_images import pdf_bytes


def pdf_with(content):
    """Return a one-page 7.2 x 3.6 inch PDF (1440 x 720 pixels) with this drawing content."""
    base = pdf_bytes(text=False)
    start = base.index(b"5 0 obj")
    body = b"5 0 obj\n<< /Length %d >>\nstream\n%s\nendstream\nendobj\n" % (len(content), content)
    # PDFium rebuilds the cross-reference table when it does not match.
    return base[:start] + body + b"trailer << /Size 6 /Root 1 0 R >>\n%%EOF"


def pixels(x, y):
    return [x * 200 / 72, 720 - y * 200 / 72]


def dxf_bytes(build):
    document = ezdxf.new("R2010", setup=True)
    document.units = ezdxf.units.M
    build(document)
    stream = StringIO()
    document.write(stream)
    return stream.getvalue().encode()


class SymbolTests(unittest.TestCase):
    @staticmethod
    def symbol(x, y, turned=False):
        lines = ((0, 0, 0, 14), (0, 14, 9, 14)) if not turned else ((0, 0, 14, 0), (14, 0, 14, -9))
        return b" ".join(b"%g %g m %g %g l S" % (x + a, y + b, x + c, y + d) for a, b, c, d in lines)

    def test_matches_include_turned_symbols_and_set_lookalikes_apart(self):
        places = [(40, 40), (120, 40), (200, 40), (300, 120)]
        content = b"2 w " + b" ".join(self.symbol(*place) for place in places)
        content += b" " + self.symbol(400, 200, turned=True)
        content += b" 420 60 m 440 60 l S"  # only resembles one stroke
        left, bottom = pixels(36, 36)
        right, top = pixels(53, 58)
        view = drawing_view("plan.pdf", pdf_with(content), find_like_px=[int(left), int(top), int(right), int(bottom)])
        self.assertIn("5 close matches (red) and 1 possible", view.notes)
        self.assertIn("; 6? [", view.notes)
        self.assertNotEqual(view.contents, view.clean)

    @staticmethod
    def flag(x, y, angle=0.0, size=1.0, mirrored=False):
        turn = math.radians(angle)
        parts = []
        for x0, y0, x1, y1 in ((0, -10, 0, 10), (0, 10, 10, 5), (10, 5, 0, 0)):
            ends = []
            for a, b in ((x0, y0), (x1, y1)):
                a, b = (-a if mirrored else a) * size, b * size
                ends += [x + a * math.cos(turn) - b * math.sin(turn), y + a * math.sin(turn) + b * math.cos(turn)]
            parts.append("%.3f %.3f m %.3f %.3f l S" % tuple(ends))
        return " ".join(parts).encode()

    def test_other_angles_sizes_and_mirror_images_are_found_as_possible(self):
        content = b"1.5 w " + b" ".join([
            self.flag(60, 60), self.flag(140, 60), self.flag(220, 60, angle=45), self.flag(300, 60, size=1.4),
            self.flag(380, 60, mirrored=True), b"60 180 m 100 180 l S",
        ])
        left, bottom = pixels(56, 47)
        right, top = pixels(74, 73)
        notes = drawing_view(
            "p.pdf", pdf_with(content), find_like_px=[int(left), int(top), int(right), int(bottom)],
        ).notes
        self.assertIn("2 close matches (red) and 3 possible", notes)
        self.assertRegex(notes, r"turned 45 degrees(?:;|\n)")
        self.assertRegex(notes, r"1\.45 times the size")
        self.assertRegex(notes, r"\d mirrored")

    def test_repeated_shapes_are_counted_without_being_asked_for(self):
        square = lambda x, y, side=8: b"%g %g %g %g re S" % (x, y, side, side)
        content = b"1 w " + b" ".join(square(40 * n, 30) for n in range(1, 8)) + b" " + square(300, 200, 20)
        self.assertNotIn("Identical small shapes", drawing_view("letter.pdf", pdf_with(content)).notes)
        with patch("engineering.common.visual_geometry.drawing_view.LARGE_SHEET_PX", 1000):
            view = drawing_view("sheet.pdf", pdf_with(content))
            half = drawing_view("sheet.pdf", pdf_with(content), crop_px=[0, 0, 470, 720])
        self.assertTrue(view.drawing)
        self.assertIn("- 7 of 22 x 22 px", view.notes)
        self.assertIn("- 4 of 22 x 22 px", half.notes)
        self.assertNotIn("56 x 56", view.notes)

    def test_symbols_on_neighbouring_crop_edges_are_counted_once(self):
        source = pdf_with(b"2 w " + b" ".join(self.symbol(x, 40) for x in (40, 120, 200)))
        left, bottom = pixels(36, 36)
        right, top = pixels(53, 58)
        box = [int(left), int(top), int(right), int(bottom)]
        edge = int((left + right) / 2) + 222  # through the middle symbol
        counts = [
            drawing_view("plan.pdf", source, crop_px=crop, find_like_px=box).notes.count(" [") for crop in
            ([0, 0, edge, 720], [edge, 0, 1440, 720])
        ]
        self.assertEqual(sum(counts), 3)

    def test_own_marks_are_numbered_and_checked(self):
        view = drawing_view("plan.pdf", pdf_bytes(), crop_px=[0, 0, 700, 720], marks_px=[[10, 10], [900, 10]], grid=True)
        self.assertIn("1 of your 2 marks", view.notes)
        self.assertNotEqual(view.contents, view.clean)
        for bad in ([], [[1]], [[1, 9999]], [["a", 1]]):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                drawing_view("plan.pdf", pdf_bytes(), marks_px=bad)

    def test_find_similar_caps_at_limit_instead_of_raising(self):
        import numpy as np
        from engineering.common.visual_geometry.template_match import find_similar

        region = np.full((240, 240), 255.0, dtype=np.float32)
        for row in range(4):
            for col in range(3):
                y0, x0 = 15 + row * 55, 15 + col * 70
                region[y0:y0 + 16, x0:x0 + 16] = 0.0
                region[y0 + 4:y0 + 12, x0 + 4:x0 + 12] = 255.0
        template = region[11:35, 11:35].copy()
        matches = find_similar(region, template, limit=5)
        self.assertEqual(len(matches), 5)


class TraceTests(unittest.TestCase):
    content = (
        b"BT /F1 10 Tf 60 106 Td (LINE A 150) Tj ET BT /F1 10 Tf 210 190 Td (LINE B 100) Tj ET 1 w "
        b"40 100 m 300 100 l S 300 100 m 300 40 l S "  # line A with a corner
        b"150 100 m 150 60 l S "  # its branch
        b"200 20 m 200 200 l S "  # line B only crosses A
        b"310 40 m 400 40 l S "  # beyond a 10 point break
        b"3 w 40 100 m 40 200 l S"  # touches A but is a different style
    )

    def trace(self, **options):
        return drawing_view("plan.pdf", pdf_with(self.content), trace_from=pixels(100, 100), **options).notes

    def test_joins_touching_lines_but_not_crossings_or_other_styles(self):
        notes = self.trace()
        self.assertIn("3 joined segments", notes)
        length = (260 + 60 + 40) / 72
        self.assertIn(f"= {length:.2f} in", notes)
        self.assertEqual(notes.split("Open ends: ")[1].split(".")[0].count("["), 3)
        self.assertIn("LINE A 150", notes.split("Stored text within")[1])

    def test_gap_is_crossed_only_when_allowed(self):
        self.assertIn("4 joined segments", self.trace(trace_gap_px=40))
        with self.assertRaisesRegex(InputError, "trace_gap_px"):
            self.trace(trace_gap_px=5000)

    def test_label_nearer_another_line_is_flagged(self):
        content = b"BT /F1 10 Tf 60 122 Td (TAG 7) Tj ET 1 w 40 100 m 300 100 l S 40 118 m 300 118 l S"
        notes = drawing_view("p.pdf", pdf_with(content), trace_from=pixels(200, 100)).notes
        self.assertRegex(notes, r"\(another line is closer\): TAG 7")

    def test_start_must_be_on_a_stored_line(self):
        with self.assertRaisesRegex(InputError, "no straight line found within"):
            drawing_view("plan.pdf", pdf_with(self.content), trace_from=[1300, 60])
        image = BytesIO()
        Image.new("RGB", (50, 50), "white").save(image, "PNG")
        with self.assertRaisesRegex(InputError, "no clear dark lines"):
            drawing_view("scan.png", image.getvalue(), trace_from=[5, 5])

    def test_straight_breaks_are_jumped_and_reported(self):
        content = (
            b"1 w 40 100 m 100 100 l S 112 100 m 200 100 l S 212 100 m 300 100 l S "  # two 12 point breaks
            b"312 106 m 380 106 l S "  # beside the line, not ahead of it
            b"340 100 m 400 100 l S"  # beyond a 40 point break
        )
        notes = drawing_view("p.pdf", pdf_with(content), trace_from=pixels(60, 100)).notes
        self.assertIn("across 2 short breaks", notes)
        self.assertIn(f"= {260 / 72:.2f} in", notes)

    def test_scanned_line_is_followed_around_corners_but_not_across(self):
        image = Image.new("RGB", (900, 700), "white")
        draw = ImageDraw.Draw(image)
        draw.line([(100, 300), (600, 300), (600, 550)], fill="black", width=4)
        draw.line([(350, 60), (350, 640)], fill="black", width=4)  # only crosses
        draw.line([(100, 400), (300, 400)], fill="black", width=11)
        draw.line([(700, 100), (800, 273)], fill="black", width=4)  # 60 degrees
        stream = BytesIO()
        image.rotate(0.4, fillcolor="white").save(stream, "PNG")  # as skewed as a real scan
        for start, bounds in (((200, 301), (100, 300, 600, 550)), ((750, 185), (700, 100, 800, 273))):
            with self.subTest(start=start):
                notes = drawing_view("scan.png", stream.getvalue(), trace_from=list(start)).notes
                self.assertIn("found by image analysis", notes)
                found = [int(v) for v in re.search(r"within \[([-\d, ]+)\]; total", notes)[1].split(",")]
                for value, expected in zip(found, bounds):
                    self.assertAlmostEqual(value, expected, delta=12)


class DxfTests(unittest.TestCase):
    @staticmethod
    def build(document):
        space = document.modelspace()
        space.add_line((0, 0), (10, 0))
        space.add_lwpolyline([(10, 0), (10, 5)])
        space.add_text("BEAM ≥ B-1", height=0.3, dxfattribs={"insert": (2, 0.2), "color": 2})
        space.add_mtext("two words", dxfattribs={"insert": (2, 4), "char_height": 0.3})
        block = document.blocks.new("TAG")
        block.add_text("IN BLOCK", height=0.3)
        space.add_blockref("TAG", (6, 3))

    def test_layout_shows_exact_text_and_drawing_coordinates(self):
        view = drawing_view("plan.dxf", dxf_bytes(self.build))
        texts = {line[2]: line for line in view.metadata["text_lines"]}
        self.assertEqual(set(texts), {"BEAM ≥ B-1", "two words", "IN BLOCK"})
        number = r"(-?\d+\.\d+)"
        scale = re.search(rf"x = {number} \+ px \* {number} and y = {number} - py \* {number}", view.notes)
        self.assertIsNotNone(scale)
        x0, k, y0, _ = map(float, scale.groups())
        left, _, _, _, bottom = texts["IN BLOCK"]
        self.assertAlmostEqual(x0 + left * k, 6, places=2)
        self.assertAlmostEqual(y0 - bottom * k, 3, places=2)
        self.assertIn("TAG x 1", view.notes)
        with Image.open(BytesIO(view.contents)) as image:
            self.assertLess(image.convert("L").getextrema()[0], 100)

        # The same coordinates let a line be traced around its corner.
        start = [(5 - x0) / k, y0 / k]
        self.assertIn("2 joined segments", drawing_view("plan.dxf", dxf_bytes(self.build), trace_from=start).notes)

    def test_works_without_installed_fonts(self):
        from engineering.common.visual_geometry import dxf_pages
        from ezdxf.fonts import fonts

        dxf_pages.dxf_to_pdf.cache_clear()
        with patch.object(fonts, "font_manager", type(fonts.font_manager)()):
            view = drawing_view("plan.dxf", dxf_bytes(self.build))
        self.assertIn("IN BLOCK", {line[2] for line in view.metadata["text_lines"]})
        dxf_pages.dxf_to_pdf.cache_clear()

    def test_broken_or_empty_files_are_reported(self):
        for source, message in ((b"not a drawing", "could not open DXF"), (dxf_bytes(lambda _: None), "nothing to draw")):
            with self.subTest(message=message), self.assertRaisesRegex(InputError, message):
                drawing_view("plan.dxf", source)

    def test_unicode_engineering_symbols_render_without_question_marks(self):
        from engineering.common.visual_geometry import dxf_pages

        encoded = dxf_pages._pdf_safe_text("∅250 ≥ 100 ≤ 200 Δ5 10′ 6″ 4Ω")
        self.assertNotIn(b"?", encoded)
        self.assertEqual(encoded, b'DIA 250 >= 100 <= 200 d5 10\' 6" 4ohm')
        self.assertEqual(dxf_pages.dxf_to_pdf.cache_info().maxsize, 1)

        def build_symbols(document):
            space = document.modelspace()
            space.add_line((0, 0), (10, 0))
            space.add_text("∅250 ≥ 100", height=0.3, dxfattribs={"insert": (1, 1)})

        raw = dxf_bytes(build_symbols)
        pdf, pages, _ = dxf_pages.dxf_to_pdf(raw, 200)
        self.assertIn(b"DIA 250 >= 100", pdf)
        self.assertEqual({line[2] for line in pages[0].texts}, {"∅250 ≥ 100"})


class ScanTests(unittest.TestCase):
    header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"

    @staticmethod
    def scan():
        image = Image.new("RGB", (700, 200), "white")
        ImageDraw.Draw(image).text((40, 60), "PIPE SIZE 150", fill="black", font=ImageFont.load_default(48))
        stream = BytesIO()
        image.save(stream, "PNG")
        return stream.getvalue()

    def view(self, result, crop=(0, 0, 700, 200), reading="SECOND", source=None):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "scan.png").write_bytes(source or self.scan())
            session = LocalSession(root, "test")
            agent = Agent(session)
            agent.read_again = AsyncMock(return_value=reading)
            if result is not None:
                session.exec = AsyncMock(return_value=result)
                session.write_file = AsyncMock()
            arguments = {"path": "scan.png", **({"crop_px": list(crop)} if crop else {})}
            return asyncio.run(agent.run_tool("view_image", arguments)), agent

    @staticmethod
    def word(left, top, width, height, confidence, text, line=1):
        return f"5\t1\t1\t1\t{line}\t1\t{left}\t{top}\t{width}\t{height}\t{confidence}\t{text}\n"

    def test_recognized_lines_use_source_pixels_and_flag_weak_numbers(self):
        tsv = self.header + self.word(20, 10, 30, 9, 95, "PIPE") + self.word(60, 10, 20, 9, 41, "150")
        scan = read_scan(tsv, [100, 200, 300, 400], 2, (400, 400))
        self.assertIn("[110,205] PIPE 150 (uncertain)", scan.notes)
        self.assertTrue(scan.doubtful)
        self.assertFalse(read_scan(tsv.replace("41", "96"), [0, 0, 9, 9], 1, (9, 9)).doubtful)
        self.assertTrue(read_scan(self.header, [0, 0, 9, 9], 1, (9, 9)).doubtful)

    def test_sideways_lettering_is_placed_and_noise_is_dropped(self):
        output = (
            "#turn 0\n" + self.header + self.word(10, 10, 50, 10, 95, "TITLE") + self.word(200, 50, 10, 60, 20, "|=", 2)
            # The view is 300 x 200; turned by 90 degrees, its top right corner becomes the top left.
            + "#turn 90\n" + self.header + self.word(50, 90, 60, 10, 92, "DN150") + self.word(150, 100, 9, 9, 30, "x7", 2)
        )
        scan = read_scan(output, [0, 0, 300, 200], 1, (300, 200))
        self.assertIn("[200,50] DN150 (sideways)", scan.notes)
        self.assertIn("[10,10] TITLE", scan.notes)
        self.assertNotIn("|=", scan.notes)
        self.assertNotIn("x7", scan.notes)

    def test_second_reading_is_automatic_for_crops_with_numbers_or_doubt(self):
        sure = {"exit_code": 0, "output": self.header + self.word(20, 10, 30, 9, 95, "R150")}
        words = {"exit_code": 0, "output": self.header + self.word(20, 10, 30, 9, 95, "NORTH")}
        missing = {"exit_code": 127, "output": ""}
        for result, crop, expected in ((sure, True, 1), (words, True, 0), (missing, True, 1), (sure, False, 0)):
            with self.subTest(code=result["exit_code"], crop=crop, expected=expected):
                text, agent = self.view(result, (0, 0, 700, 200) if crop else None)
                self.assertEqual(agent.read_again.await_count, expected)
                self.assertEqual("SECOND" in text, bool(expected))
                if expected:
                    self.assertEqual(agent.read_again.await_args.args[0], TRANSCRIBE)
                self.assertEqual(agent.no_text_recognition, result is missing)

    def test_numbers_found_by_one_reader_only_are_listed(self):
        result = {"exit_code": 0, "output": self.header + self.word(20, 10, 30, 9, 95, "R12.50 S0.5")}
        text, _ = self.view(result, reading=f"{SECOND_READING}: at [120,45] R12.60, slope 0.5\nCompare it.")
        self.assertIn("Only text recognition: 12.50. Only the second reading: 12.60.", text)
        self.assertIn("same numbers", number_differences("DN 150", "150 at [3, 9]"))
        self.assertEqual(number_differences("NORTH", "north"), "")

    def test_hybrid_scanned_pdf_with_sparse_stamp_triggers_ocr(self):
        # 7.2 x 3.6 inch PDF containing a full-page raster image plus one stamped text line.
        img_stream = b"\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff"  # 2x2 white RGB
        content = b"q 518.4 0 0 259.2 0 0 cm /Im0 Do Q BT /F1 12 Tf 20 20 Td (APPROVED) Tj ET"
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 518.4 259.2] "
                b"/Resources << /Font << /F1 4 0 R >> /XObject << /Im0 6 0 R >> >> /Contents 5 0 R >>"
            ),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
            (
                b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 "
                b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Length %d >>\nstream\n%s\nendstream"
                % (len(img_stream), img_stream)
            ),
        ]
        out, offsets = bytearray(b"%PDF-1.4\n"), []
        for idx, body in enumerate(objects, 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n%s\nendobj\n" % (idx, body)
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
        out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
        out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)

        hybrid_view = drawing_view("hybrid.pdf", bytes(out))
        self.assertTrue(hybrid_view.metadata["has_raster_scan"])
        self.assertEqual(len(hybrid_view.metadata["text_lines"]), 1)
        self.assertTrue(hybrid_view.readable_scan)

        vector_view = drawing_view("vector.pdf", pdf_bytes())
        self.assertFalse(vector_view.metadata["has_raster_scan"])
        self.assertFalse(vector_view.readable_scan)

    @unittest.skipUnless(shutil.which("tesseract"), "Tesseract is not installed")
    def test_real_tesseract_reads_small_and_sideways_lettering(self):
        text, _ = self.view(None)
        self.assertIn("PIPE SIZE 150", text)
        image = Image.new("RGB", (700, 400), "white")
        ImageDraw.Draw(image).text((60, 60), "SLOPE 0.75", fill="black", font=ImageFont.load_default(15))
        label = Image.new("RGB", (300, 60), "white")
        ImageDraw.Draw(label).text((10, 5), "RISER 4250", fill="black", font=ImageFont.load_default(36))
        image.paste(label.rotate(90, expand=True, fillcolor="white"), (500, 50))
        stream = BytesIO()
        image.save(stream, "PNG")
        text, _ = self.view(None, crop=(0, 0, 700, 400), source=stream.getvalue())
        self.assertIn("SLOPE 0.75", text)
        self.assertRegex(text, r"\[5\d\d,\d+\] RISER 4250 \(sideways\)")
        self.assertEqual(list(Path("/tmp").glob("ple-view-*")), [])


class DrawingCheckTests(unittest.TestCase):
    def run_agent(self, *views):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "sheet.pdf").write_bytes(pdf_bytes())
            script = [answer(call=("view_image", json.dumps({"path": "sheet.pdf", **view}))) for view in views]
            agent = ScriptedAgent(LocalSession(root, "Count the valves."), [*script, "first", "second"])
            with patch("engineering.common.visual_geometry.drawing_view.LARGE_SHEET_PX", 1000):
                response = asyncio.run(agent.run())
        return response, sum(DRAWING_CHECK in str(message["content"]) for message in agent.messages)

    def test_unchecked_drawings_are_sent_back_once(self):
        self.assertEqual(self.run_agent({}), ("second", 1))
        self.assertEqual(self.run_agent({}, {"marks_px": [[5, 5]]}), ("first", 0))
        self.assertEqual(self.run_agent(), ("first", 0))


if __name__ == "__main__":
    unittest.main()
