"""Tests that evaluator logs exclude task-derived content."""

import asyncio
from contextlib import redirect_stderr
from io import StringIO
import json
import sys
import unittest
from unittest.mock import AsyncMock, patch

import taskbridge
from harness import Agent, Reply, StreamCut
from tests.test_completion_checks import LocalSession


SENTINEL = "SYNTHETIC_TASK_CONTENT"


class LoggingSafetyTests(unittest.TestCase):
    def test_tool_arguments_and_unknown_names_are_not_logged(self):
        async def exercise():
            session = LocalSession("/", "synthetic instruction")
            agent = Agent(session)
            result = await agent.run_tool(SENTINEL, {"content": SENTINEL})
            self.assertIn("no tool", result)
            await agent.run_tool("mcp_find", {"query": SENTINEL})
            self.assertTrue(session.logs)
            self.assertTrue(any("mcp_find" in message for message in session.logs))
            self.assertNotIn(SENTINEL, "\n".join(session.logs))

        asyncio.run(exercise())

    def test_retry_logs_error_category_not_provider_message(self):
        async def exercise():
            session = LocalSession("/", "synthetic instruction")
            agent = Agent(session)
            reply = Reply()
            reply.finish = "stop"
            agent.stream = AsyncMock(side_effect=[StreamCut(SENTINEL), reply])
            agent.record = AsyncMock()
            with patch("harness.RETRY_WAITS", [0]):
                self.assertIs(await agent.complete(), reply)
            self.assertIn("StreamCut", "\n".join(session.logs))
            self.assertNotIn(SENTINEL, "\n".join(session.logs))

        asyncio.run(exercise())

    def test_mcp_connection_logs_omit_server_names_and_errors(self):
        async def exercise():
            session = LocalSession("/", "synthetic instruction")
            session.mcp_servers = [{"fail": True}, {"fail": False}]

            class Server:
                def __init__(self, _session, spec):
                    self.name = SENTINEL
                    self.tools = []
                    self.fail = spec["fail"]

                async def start(self):
                    if self.fail:
                        raise taskbridge.TaskError(SENTINEL)

            with patch("harness.MCPServer", Server):
                await Agent(session).connect_mcp()
            self.assertIn("TaskError", "\n".join(session.logs))
            self.assertIn("connected", "\n".join(session.logs))
            self.assertNotIn(SENTINEL, "\n".join(session.logs))

        asyncio.run(exercise())

    def test_notes_failure_logs_omit_provider_message(self):
        async def exercise():
            session = LocalSession("/", "synthetic instruction")
            agent = Agent(session)
            agent.messages = [{"role": "user", "content": "synthetic"} for _ in range(18)]
            agent.stream = AsyncMock(side_effect=StreamCut(SENTINEL))
            self.assertFalse(await agent.compact())
            self.assertIn("StreamCut", "\n".join(session.logs))
            self.assertNotIn(SENTINEL, "\n".join(session.logs))

        asyncio.run(exercise())

    def test_failed_handler_does_not_log_or_send_exception_content(self):
        async def exercise(has_summary):
            class WebSocket:
                def __init__(self):
                    self.sent = []

                async def recv(self):
                    return json.dumps({"type": "task", "instruction": "synthetic"})

                async def send(self, message):
                    self.sent.append(json.loads(message))

                def __aiter__(self):
                    return self

                async def __anext__(self):
                    await asyncio.Event().wait()
                    raise StopAsyncIteration

            async def handler(session):
                if has_summary:
                    session.final_message = "summary"
                raise ValueError(SENTINEL)

            ws = WebSocket()
            stderr = StringIO()
            with redirect_stderr(stderr):
                await taskbridge._session(ws, handler)
            output = stderr.getvalue() + json.dumps(ws.sent)
            self.assertNotIn(SENTINEL, output)
            self.assertIn("ValueError", output)
            self.assertEqual(ws.sent[-1]["type"], "done" if has_summary else "error")

        for has_summary in (False, True):
            with self.subTest(has_summary=has_summary):
                asyncio.run(exercise(has_summary))

    def test_invalid_frame_content_is_not_logged(self):
        class WebSocket:
            def __aiter__(self):
                return self

            async def __anext__(self):
                if hasattr(self, "received"):
                    raise StopAsyncIteration
                self.received = True
                return SENTINEL

        stderr = StringIO()
        with redirect_stderr(stderr):
            asyncio.run(taskbridge.Session(WebSocket(), {"instruction": "synthetic"})._read())
        self.assertIn("not a JSON object", stderr.getvalue())
        self.assertNotIn(SENTINEL, stderr.getvalue())

    def test_subprocess_stderr_is_not_logged(self):
        async def exercise():
            session = LocalSession("/", "synthetic instruction")
            stderr = StringIO()
            with redirect_stderr(stderr):
                result = await taskbridge.run_process(
                    [sys.executable, "-c", f"import sys; sys.stderr.write('{SENTINEL}')"],
                    session,
                )
            self.assertEqual(result.code, 0)
            self.assertIn(SENTINEL, result.stderr)
            self.assertNotIn(SENTINEL, stderr.getvalue() + "\n".join(session.logs))

        asyncio.run(exercise())
