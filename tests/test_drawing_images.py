"""Tests for bounded drawing-image delivery to the agent."""

import asyncio
import base64
import copy
import importlib
from io import BytesIO
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

import httpx2 as httpx
import openai
from PIL import Image

from engineering.common.visual_geometry.drawing_images import prepare_image_view
from engineering.common.visual_geometry.pdf_pages import page_notes, prepare_page_view
from engineering.common.validation import InputError
from harness import Agent, Reply, response_input
from tests.test_completion_checks import LocalSession


def image_bytes():
    image = Image.frombytes("RGB", (300, 200), random.Random(5).randbytes(300 * 200 * 3))
    result = BytesIO()
    image.save(result, format="PNG")
    return result.getvalue()


def pdf_bytes(rotate=0, pages=1, text=True):
    """Build a 7.2 x 3.6 inch page with two labels and a black square at its top left corner."""
    content = b"0 230 30 30 re f\n"
    if text:
        content += b"BT /F1 10 Tf 40 200 Td (PIPE 12.50 IN) Tj ET BT /F1 10 Tf 400 40 Td (SLOPE 0.5%) Tj ET"
    kids = " ".join(f"{4 + n} 0 R" for n in range(pages))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        *[(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 518.4 259.2] /Rotate {rotate} "
           f"/Resources << /Font << /F1 3 0 R >> >> /Contents {4 + pages} 0 R >>").encode()] * pages,
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
    ]
    result = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(result))
        result += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(result)
    result += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    result += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return result + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start)


class PdfPageTests(unittest.TestCase):
    def test_crop_returns_matching_image_and_whole_text_lines(self):
        source = pdf_bytes()
        metadata, content = prepare_page_view(source)
        self.assertEqual(metadata["source_size_px"], [1440, 720])
        left, top, text, *_ = metadata["text_lines"][0]
        self.assertEqual(text, "PIPE 12.50 IN")
        # The crop starts part-way through the number, which must not become "2.50".
        metadata, content = prepare_page_view(source, 1, [left + 90, top - 30, left + 290, top + 30], 4)
        self.assertEqual([line[2] for line in metadata["text_lines"]], ["PIPE 12.50 IN"])
        self.assertEqual(Image.open(BytesIO(content)).size, (800, 240))
        self.assertIn("PIPE 12.50 IN", page_notes(metadata))
        self.assertNotIn("SLOPE", page_notes(metadata))

    def test_rotated_page_text_and_image_share_coordinates(self):
        for rotate in (0, 90, 180, 270):
            with self.subTest(rotate=rotate):
                metadata, _ = prepare_page_view(pdf_bytes(rotate))
                left, top, *_ = next(line for line in metadata["text_lines"] if "SLOPE" in line[2])
                width, height = metadata["source_size_px"]
                box = [max(0, left - 20), max(0, top - 20), min(width, left + 20), min(height, top + 20)]
                metadata, content = prepare_page_view(pdf_bytes(rotate), 1, box)
                self.assertEqual([line[2] for line in metadata["text_lines"]], ["SLOPE 0.5%"])
                self.assertLess(Image.open(BytesIO(content)).convert("L").getextrema()[0], 100)

    def test_page_choice_and_missing_text_are_explicit(self):
        with self.assertRaisesRegex(InputError, "page must be an integer from 1 to 2"):
            prepare_page_view(pdf_bytes(pages=2))
        self.assertEqual(prepare_page_view(pdf_bytes(pages=2), 2)[0]["page"], 2)
        self.assertIn("No text is stored", page_notes(prepare_page_view(pdf_bytes(text=False))[0]))
        with self.assertRaisesRegex(InputError, "could not open PDF"):
            prepare_page_view(b"%PDF-1.4 broken")

    def test_reduced_overview_withholds_text_and_says_how_to_cover_the_sheet(self):
        notes = page_notes({
            "page": 1, "page_count": 1, "crop_px": [0, 0, 7200, 4800], "text_lines": [(1, 1, "SECRET 5", 9, 9)],
        })
        self.assertIn("reduced 4.0 times", notes)
        self.assertIn("5 x 3 crops", notes)
        self.assertNotIn("SECRET", notes)

    def test_agent_views_pdf_and_gets_an_independent_second_reading(self):
        seen = []

        async def complete(helper, tool_choice="auto", **_kwargs):
            seen.append((helper.messages, tool_choice))
            helper.tokens_used += 7
            reply = Reply()
            reply.text, reply.finish = "12.50 in", "stop"
            return reply

        with tempfile.TemporaryDirectory() as root, patch.object(Agent, "complete", complete):
            Path(root, "plan.pdf").write_bytes(pdf_bytes())
            agent = Agent(LocalSession(root, "Private task text"))
            result = asyncio.run(agent.run_tool("view_image", {
                "path": "plan.pdf", "crop_px": [0, 0, 700, 300], "second_reading": "What size is the pipe?",
            }))
        self.assertIn("PIPE 12.50 IN", result)
        self.assertIn("fresh reader of this view only: 12.50 in", result)
        self.assertEqual((len(agent.pending_images), agent.tokens_used), (1, 7))
        messages, choice = seen[0]
        self.assertEqual(choice, "none")
        self.assertEqual(messages[1]["content"][1]["image_url"]["url"], agent.pending_images[0][1])
        self.assertNotIn("Private task text", json.dumps(messages))
        self.assertNotIn("PIPE 12.50 IN", json.dumps(messages))

    def test_failed_second_reading_still_shows_the_view(self):
        with tempfile.TemporaryDirectory() as root, patch.object(
            Agent, "complete", side_effect=openai.OpenAIError("down"),
        ):
            Path(root, "plan.pdf").write_bytes(pdf_bytes())
            agent = Agent(LocalSession(root, "test"))
            result = asyncio.run(agent.run_tool("view_image", {"path": "plan.pdf", "second_reading": "Size?"}))
        self.assertIn("Second reading not available", result)
        self.assertEqual(len(agent.pending_images), 1)


class DrawingImageTests(unittest.TestCase):
    def setUp(self):
        # These views have no text; without this they would ask the model for a second reading.
        automatic = patch("harness.MAX_AUTOMATIC_READINGS", 0)
        automatic.start()
        self.addCleanup(automatic.stop)

    def test_large_photo_is_sent_as_jpeg_instead_of_refused(self):
        photo = BytesIO()
        Image.frombytes("RGB", (1500, 1200), random.Random(3).randbytes(1500 * 1200 * 3)).save(photo, "JPEG", quality=85)
        _, content = prepare_image_view(photo.getvalue())
        self.assertEqual(Image.open(BytesIO(content)).format, "JPEG")

    def test_existing_shared_module_imports_remain_compatible(self):
        names = {
            "drawing_images": ("image_box", "inspect_image", "prepare_image_view"),
            "drawing_observations": ("drawing_source_paths", "review_drawing_observations"),
            "drawing_review": ("extract_review_markups", "trace_drawing_impacts"),
            "ifc_geometry": ("check_ifc_geometry_candidates", "review_ifc_schema"),
        }
        for module, functions in names.items():
            old = importlib.import_module(f"engineering.common.{module}")
            new = importlib.import_module(f"engineering.common.visual_geometry.{module}")
            for name in functions:
                with self.subTest(module=module, name=name):
                    self.assertIs(getattr(old, name), getattr(new, name))

    def test_crop_and_image_rejection(self):
        source = image_bytes()
        metadata, content = prepare_image_view(source, [20, 10, 70, 50])
        self.assertEqual(metadata["source_size_px"], [300, 200])
        self.assertEqual(metadata["crop_px"], [20, 10, 70, 50])
        self.assertEqual(Image.open(BytesIO(content)).size, (50, 40))
        for invalid in ([0, 0, 301, 100], [10, 10, 10, 11], [True, 0, 2, 2], [0, 0, 1]):
            with self.subTest(invalid=invalid), self.assertRaises(InputError):
                prepare_image_view(source, invalid)
        with self.assertRaisesRegex(InputError, "could not read image"):
            prepare_image_view(b"not an image")

    def test_explicit_crop_zoom_and_limits(self):
        source = image_bytes()
        metadata, content = prepare_image_view(source, [20, 10, 70, 50], 3)
        self.assertEqual(metadata["crop_px"], [20, 10, 70, 50])
        self.assertEqual(metadata["view_size_px"], [150, 120])
        self.assertEqual(Image.open(BytesIO(content)).size, (150, 120))
        for zoom in (0, 5, True, 1.5):
            with self.subTest(zoom=zoom), self.assertRaisesRegex(InputError, "zoom must"):
                prepare_image_view(source, [0, 0, 20, 20], zoom)
        with self.assertRaisesRegex(InputError, "requires an explicit crop"):
            prepare_image_view(source, zoom=2)
        large = BytesIO()
        Image.new("RGB", (500, 10)).save(large, "PNG")
        with self.assertRaisesRegex(InputError, "must not exceed 1800"):
            prepare_image_view(large.getvalue(), [0, 0, 500, 10], 4)

    def test_tool_turn_supplies_image_then_releases_bytes(self):
        class FakeAgent(Agent):
            def __init__(self, session):
                super().__init__(session)
                self.turns = 0
                self.sent = []
                self.estimates = []

            async def complete(self, *args, **kwargs):
                self.sent.append(copy.deepcopy(self.messages))
                self.estimates.append(self.estimate_prompt_tokens())
                reply = Reply()
                self.turns += 1
                if self.turns == 1:
                    reply.calls = {
                        0: {"id": "image", "name": "view_image",
                            "arguments": json.dumps({"path": "sheet.png", "crop_px": [20, 10, 70, 50], "zoom": 2}),
                            "extra": {}, "function_extra": {}},
                        1: {"id": "text", "name": "read_file",
                            "arguments": json.dumps({"path": "note.txt"}),
                            "extra": {}, "function_extra": {}},
                    }
                    reply.finish = "tool_calls"
                else:
                    reply.text = "Image examined."
                    reply.finish = "stop"
                return reply

        with tempfile.TemporaryDirectory() as root:
            Path(root, "sheet.png").write_bytes(image_bytes())
            Path(root, "note.txt").write_text("Example")
            agent = FakeAgent(LocalSession(root, "Review the image."))
            self.assertEqual(asyncio.run(agent.run()), "Image examined.")
            messages = agent.sent[1]
            self.assertEqual([m["role"] for m in messages[-4:]], ["assistant", "tool", "tool", "user"])
            self.assertIn("crop [20, 10, 70, 50]", messages[-3]["content"])
            self.assertEqual(messages[-2]["content"], "Example")
            parts = messages[-1]["content"]
            uri = parts[1]["image_url"]["url"]
            self.assertTrue(uri.startswith("data:image/png;base64,"))
            decoded = base64.b64decode(uri.split(",", 1)[1])
            self.assertEqual(Image.open(BytesIO(decoded)).size, (100, 80))
            self.assertIn("zoom 2", messages[-3]["content"])
            converted = response_input(messages)[-1]["content"]
            self.assertEqual(converted[0]["type"], "input_text")
            self.assertEqual(converted[1], {"type": "input_image", "image_url": uri, "detail": "high"})
            self.assertGreaterEqual(agent.estimates[1] - agent.estimates[0], 4096)
            self.assertLess(agent.estimates[1] - agent.estimates[0], 5000)
            self.assertNotIn("data:image/png;base64,", json.dumps(agent.messages))

    def test_invalid_image_does_not_queue_an_image(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "broken.png").write_bytes(b"not an image")
            agent = Agent(LocalSession(root, "Review image"))
            result = asyncio.run(agent.run_tool("view_image", {"path": "broken.png"}))
            self.assertIn("error:", result)
            self.assertEqual(agent.pending_images, [])

    def test_batch_limit_is_explicit(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "sheet.png").write_bytes(image_bytes())
            agent = Agent(LocalSession(root, "Review image"))
            for _ in range(4):
                result = asyncio.run(agent.run_tool(
                    "view_image", {"path": "sheet.png", "crop_px": [0, 0, 10, 10]}))
                self.assertIn("Image is supplied", result)
            result = asyncio.run(agent.run_tool("view_image", {"path": "sheet.png"}))
            self.assertIn("at most four images", result)
            self.assertEqual(len(agent.pending_images), 4)

    def test_chat_sdk_sends_multimodal_message(self):
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            chunk = {
                "id": "test", "object": "chat.completion.chunk", "created": 0, "model": "test",
                "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}],
            }
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

        async def exercise(root):
            agent = Agent(LocalSession(root, "Review image"))
            agent.responses = False
            uri = "data:image/png;base64," + base64.b64encode(image_bytes()).decode()
            messages = [{"role": "user", "content": [
                {"type": "text", "text": "Inspect this drawing."},
                {"type": "image_url", "image_url": {"url": uri}},
            ]}]
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
                client = openai.AsyncOpenAI(base_url="http://test/v1", api_key="test", http_client=http)
                with patch("harness.client", client):
                    reply = await agent.stream(messages, "auto", 0)
            self.assertEqual(reply.text, "ok")
            self.assertEqual(requests[0]["messages"], messages)

        with tempfile.TemporaryDirectory() as root:
            asyncio.run(exercise(root))


if __name__ == "__main__":
    unittest.main()
