"""Tests for calling the settlement calculator through the harness."""

import asyncio
import copy
import json
import unittest

import yaml

from harness import Agent
from .test_footing_settlement_review import numeric_source, sample_review
from .test_geotechnical_checks import sample_input


class FakeSession:
    def __init__(self) -> None:
        self.files = {
            "settlement.yaml": yaml.safe_dump(sample_input()).encode("utf-8"),
            "footings.yaml": yaml.safe_dump(sample_review()).encode("utf-8"),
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


class SettlementToolTests(unittest.TestCase):
    def test_tool_writes_partial_settlement_report(self) -> None:
        session = FakeSession()
        result = asyncio.run(
            Agent(session).run_tool(
                "check_clay_settlement",
                {
                    "input_path": "settlement.yaml",
                    "output_path": "settlement-report.json",
                },
            )
        )
        report = json.loads(session.writes["settlement-report.json"])

        self.assertIn("Checker status: partial", result)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(
            report["layers"][0]["evidence"], "boring B-1, lab sheet 2"
        )
        self.assertEqual(
            report["layers"][0]["numeric_provenance"]["thickness_m"][
                "source_file"
            ],
            "project-record.pdf",
        )

    def test_footing_review_tool_writes_partial_report(self) -> None:
        session = FakeSession()
        result = asyncio.run(
            Agent(session).run_tool(
                "check_footing_settlement_review",
                {
                    "input_path": "footings.yaml",
                    "output_path": "footing-report.json",
                },
            )
        )
        report = json.loads(session.writes["footing-report.json"])

        self.assertIn("Checker status: partial", result)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(len(report["footings"]), 2)
        self.assertEqual(len(report["monitoring"]["points"]), 1)
        self.assertEqual(
            report["footings"][0]["numeric_provenance"][
                "immediate_settlement_mm"
            ]["used_unit"],
            "mm",
        )

    def test_invalid_yaml_does_not_write_report(self) -> None:
        session = FakeSession()
        session.files["invalid.yaml"] = b"layers: ["
        result = asyncio.run(
            Agent(session).run_tool(
                "check_clay_settlement",
                {"input_path": "invalid.yaml", "output_path": "report.json"},
            )
        )

        self.assertIn("error:", result)
        self.assertNotIn("report.json", session.writes)

    def test_footing_review_reports_selected_monitoring_difference(self) -> None:
        session = FakeSession()
        data = sample_review()
        points = data["monitoring_points"]
        required_ids = data["required_monitoring_point_ids"]
        assert isinstance(points, list) and isinstance(required_ids, list)
        point = copy.deepcopy(points[0])
        point["id"] = "MP-2"
        point["footing_id"] = "F2"
        point["readings"][1]["cumulative_downward_settlement_mm"] = 3.5
        point["readings"][1]["numeric_provenance"][
            "cumulative_downward_settlement_mm"
        ] = numeric_source(3.5, "mm")
        points.append(point)
        required_ids.append("MP-2")
        data["monitoring_comparisons"] = [{
            "point_a": "MP-1", "point_b": "MP-2", "date": "2025-01-11",
            "pair_evidence": "monitoring schedule, sheet 1",
            "common_baseline_evidence": "monitoring log, notes",
        }]
        session.files["footings.yaml"] = yaml.safe_dump(data).encode()
        asyncio.run(Agent(session).run_tool(
            "check_footing_settlement_review",
            {"input_path": "footings.yaml", "output_path": "footing-report.json"},
        ))
        report = json.loads(session.writes["footing-report.json"])
        self.assertAlmostEqual(
            report["monitoring"]["comparisons"][0]["difference_mm"], 1.5
        )

    def test_repeated_provenance_errors_give_schema_and_evidence_guidance(self) -> None:
        session = FakeSession()
        data = sample_input()
        data["numeric_provenance"] = []
        session.files["invalid.yaml"] = yaml.safe_dump(data).encode()
        agent = Agent(session)
        args = {"input_path": "invalid.yaml", "output_path": "report.json"}

        async def run_checks():
            return [
                await agent.run_tool("check_clay_settlement", args)
                for _ in range(3)
            ]

        results = asyncio.run(run_checks())
        self.assertIn("must be a mapping", results[0])
        self.assertIn("containing only settlement_limit_mm", results[0])
        self.assertIn("Each layer has its own", results[0])
        self.assertNotIn("Repeated settlement input failures", results[1])
        self.assertIn("Repeated settlement input failures", results[2])
        self.assertIn("instead of guessing", results[2])
        self.assertNotIn("report.json", session.writes)


if __name__ == "__main__":
    unittest.main()
