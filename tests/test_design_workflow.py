"""Tests for declared design coverage, evidence and feasibility-before-cost gates."""

import asyncio
import copy
import hashlib
import json
import unittest

import yaml

from engineering.common.design_workflow import review_design_workflow
from engineering.common.validation import InputError
from harness import Agent


def example():
    files = {"criteria.txt": b"synthetic limit", "results.json": b"synthetic reviewed results",
             "schedule.xlsx": b"synthetic independently reviewed deliverable"}
    roles = ("criteria", "analysis", "deliverable")
    config = {
        "evidence": "synthetic workflow",
        "sources": [{"id": role, "role": role, "path": path,
                     "sha256": hashlib.sha256(content).hexdigest(), "locator": "synthetic selection"}
                    for role, (path, content) in zip(roles, files.items())],
        "requirements": [{"id": "deflection", "description": "synthetic", "hard": True,
                          "cases": ["A", "B"], "operator": "le", "limit": 1.6, "unit": "in",
                          "source_ids": ["criteria"]}],
        "candidates": [{
            "id": "complete",
            "observations": [{"requirement_id": "deflection", "case": case, "value": value,
                              "unit": "in", "verification": "verified", "evidence_ids": ["analysis"],
                              "evidence": "synthetic independently checked value"}
                             for case, value in (("A", 1.2), ("B", 1.6))],
            "deliverables": [{"evidence_id": "deliverable", "requirement_ids": ["deflection"],
                              "verification": "verified", "evidence": "synthetic consistency review"}],
            "cost": {"value": 10, "unit": "USD", "verification": "verified",
                     "evidence_ids": ["analysis"], "evidence": "synthetic cost"},
        }],
    }
    return config, files


class DesignWorkflowTests(unittest.TestCase):
    def test_failed_cheap_candidate_cannot_win(self):
        config, files = example()
        cheap = copy.deepcopy(config["candidates"][0])
        cheap["id"], cheap["cost"]["value"] = "cheap", 1
        cheap["observations"][1]["value"] = 2
        config["candidates"].append(cheap)
        report = review_design_workflow(config, files)
        self.assertEqual(report["selection"]["candidate_ids"], ["complete"])
        self.assertEqual(report["candidates"][1]["status"], "not_feasible_within_declared_checks")
        self.assertEqual(report["candidates"][1]["checks"][1]["status"], "failed")

    def test_missing_cases_unverified_evidence_and_deliverables_block_selection(self):
        for change in ("case", "verification", "hash", "deliverable", "deliverable_review", "value"):
            config, files = example()
            candidate = config["candidates"][0]
            if change == "case":
                candidate["observations"].pop()
            elif change == "verification":
                candidate["observations"][0]["verification"] = "unverified"
            elif change == "hash":
                files["results.json"] = b"changed result"
            elif change == "deliverable":
                candidate["deliverables"] = []
            elif change == "deliverable_review":
                candidate["deliverables"][0]["verification"] = "unverified"
            else:
                candidate["observations"][0].update(value=None, verification="unverified")
            with self.subTest(change=change):
                report = review_design_workflow(config, files)
                self.assertEqual(report["candidates"][0]["status"], "unverified")
                self.assertEqual(report["selection"]["candidate_ids"], [])

    def test_cost_is_not_invented_for_eligible_candidate(self):
        config, files = example()
        del config["candidates"][0]["cost"]
        report = review_design_workflow(config, files)
        self.assertEqual(report["candidates"][0]["status"], "within_declared_hard_checks")
        self.assertEqual(report["selection"]["status"], "eligible_candidate_costs_unverified")
        self.assertEqual(report["selection"]["candidate_ids"], [])

    def test_boolean_model_check_blocks_numerically_passing_candidate(self):
        config, files = example()
        config["requirements"].append({
            "id": "connectivity", "description": "synthetic model review", "hard": True,
            "cases": ["model"], "operator": "is_true", "limit": True, "unit": "boolean",
            "source_ids": ["criteria"],
        })
        candidate = config["candidates"][0]
        candidate["observations"].append({
            "requirement_id": "connectivity", "case": "model", "value": False, "unit": "boolean",
            "verification": "verified", "evidence_ids": ["analysis"], "evidence": "known disconnected component",
        })
        candidate["deliverables"][0]["requirement_ids"].append("connectivity")
        report = review_design_workflow(config, files)
        self.assertEqual(report["candidates"][0]["status"], "not_feasible_within_declared_checks")

    def test_invalid_units_duplicates_and_verified_missing_value_are_rejected(self):
        for change in ("unit", "duplicate", "unknown", "missing", "boolean_number", "no_hard"):
            config, files = example()
            observations = config["candidates"][0]["observations"]
            if change == "unit":
                observations[0]["unit"] = "mm"
            elif change == "duplicate":
                observations[1] = copy.deepcopy(observations[0])
            elif change == "unknown":
                observations[0]["requirement_id"] = "undeclared"
            elif change == "missing":
                observations[0]["value"] = None
            elif change == "boolean_number":
                observations[0]["value"] = True
            else:
                config["requirements"][0]["hard"] = False
            with self.subTest(change=change), self.assertRaises(InputError):
                review_design_workflow(config, files)

    def test_dispatch_protects_evidence_and_writes_review(self):
        config, files = example()

        class Session:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, path):
                return yaml.safe_dump(config).encode() if path == "in.yaml" else files[path.removeprefix("/work/")]

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = Session()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool("review_design_workflow", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("Checker status: partial", result)
        self.assertEqual(json.loads(session.writes["out.json"])["selection"]["candidate_ids"], ["complete"])
        for path in ("./in.yaml", "./criteria.txt", "/work/schedule.xlsx"):
            result = asyncio.run(agent.run_tool("review_design_workflow", {"input_path": "in.yaml", "output_path": path}))
            self.assertIn("output_path must differ", result)
            self.assertNotIn(path, session.writes)
