"""Tests for calling the fill-compaction checker through the harness."""

import asyncio
import json
import unittest

import yaml

from harness import Agent
from .test_earthwork_checks import sample_review


class FakeSession:
    def __init__(self) -> None:
        self.files = {
            "compaction.yaml": yaml.safe_dump(sample_review()).encode("utf-8")
        }
        self.writes: dict[str, bytes] = {}

    async def log(self, _text: str) -> None:
        pass

    async def read_file(self, path: str) -> bytes:
        return self.files[path]

    async def write_file(self, path: str, data: str | bytes) -> int:
        contents = data.encode() if isinstance(data, str) else data
        self.writes[path] = contents
        return len(contents)


class FillCompactionToolTests(unittest.TestCase):
    def test_tool_writes_review_report(self) -> None:
        session = FakeSession()
        result = asyncio.run(
            Agent(session).run_tool(
                "check_fill_compaction_acceptance",
                {
                    "input_path": "compaction.yaml",
                    "output_path": "compaction-report.json",
                },
            )
        )
        report = json.loads(session.writes["compaction-report.json"])

        self.assertIn("Checker status: partial", result)
        self.assertEqual(
            report["criteria_outcome"], "does_not_meet_recorded_criteria"
        )
        self.assertEqual(report["tests"][0]["id"], "T-01")


if __name__ == "__main__":
    unittest.main()
