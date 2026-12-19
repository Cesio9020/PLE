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
from engineering.common.validation import InputError
from harness import Agent, Reply, response_input
from tests.test_completion_checks import LocalSession


def image_bytes():
    image = Image.frombytes("RGB", (300, 200), random.Random(5).randbytes(300 * 200 * 3))
    result = BytesIO()
    image.save(result, format="PNG")
    return result.getvalue()


class DrawingImageTests(unittest.TestCase):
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
            self.assertEqual(converted[1], {"type": "input_image", "image_url": uri})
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
