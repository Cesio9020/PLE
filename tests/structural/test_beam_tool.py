"""Tests for invoking the beam checker through the harness tool dispatcher."""

import asyncio
import json
from pathlib import Path
import unittest

from harness import Agent


class FakeSession:
    def __init__(self) -> None:
        example = (
            Path(__file__).parents[2]
            / "engineering"
            / "structural"
            / "examples"
            / "simply_supported_beam.yaml"
        )
        self.files = {"beam.yaml": example.read_bytes()}
        self.writes: dict[str, bytes] = {}

    async def log(self, _text: str) -> None:
        pass

    async def read_file(self, path: str) -> bytes:
        return self.files[path]

    async def write_file(self, path: str, data: str | bytes) -> int:
        contents = data.encode() if isinstance(data, str) else data
        self.writes[path] = contents
        return len(contents)


class BeamToolTests(unittest.TestCase):
    def test_tool_writes_limited_scope_report(self) -> None:
        session = FakeSession()
        result = asyncio.run(
            Agent(session).run_tool(
                "check_steel_beam",
                {"input_path": "beam.yaml", "output_path": "beam-report.json"},
            )
        )

        report = json.loads(session.writes["beam-report.json"])
        self.assertIn("Wrote", result)
        self.assertEqual(report["status"], "partial")
        self.assertIn(
            "lateral_torsional_buckling",
            {
                check["id"]
                for combination in report["combinations"]
                for check in combination["checks"]
            },
        )

    def test_invalid_yaml_returns_error_without_writing_report(self) -> None:
        session = FakeSession()
        session.files["invalid.yaml"] = b"not: [valid"

        result = asyncio.run(
            Agent(session).run_tool(
                "check_steel_beam",
                {
                    "input_path": "invalid.yaml",
                    "output_path": "beam-report.json",
                },
            )
        )

        self.assertIn("error: ParserError:", result)
        self.assertNotIn("beam-report.json", session.writes)


if __name__ == "__main__":
    unittest.main()
