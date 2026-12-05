"""Tests for explicitly supplied seismic-model envelope screening."""

import asyncio
import copy
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.seismic.envelope import screen_seismic_envelopes
from harness import Agent


def example():
    return {
        "project_id": "synthetic", "basis": "LRFD", "evidence": "synthetic scenario",
        "cases": [{
            "id": "X+", "evidence": "synthetic case", "checks": [{
                "id": "deck", "unit": "plf", "capacity": 100,
                "capacity_evidence": "synthetic capacity",
                "models": {
                    "flexible": {"magnitude": 80, "evidence": "synthetic flexible"},
                    "rigid": {"magnitude": 100, "evidence": "synthetic rigid"},
                    "semi_rigid": {"magnitude": 100, "evidence": "synthetic semi-rigid"},
                },
            }],
        }],
    }


class SeismicEnvelopeTests(unittest.TestCase):
    def test_per_case_envelope_and_capacity_boundary(self):
        data = example()
        second = copy.deepcopy(data["cases"][0])
        second["id"] = "X-"
        second["checks"][0]["models"]["flexible"]["magnitude"] = 100.01
        data["cases"].append(second)
        report = screen_seismic_envelopes(data)
        first, second = [case["checks"][0] for case in report["cases"]]
        self.assertEqual(first["comparison"], "pass")
        self.assertEqual(first["governing_models"], ["rigid", "semi_rigid"])
        self.assertEqual(second["comparison"], "fail")
        self.assertEqual(second["governing_models"], ["flexible"])
        self.assertEqual(report["status"], "partial")

    def test_missing_model_and_invalid_inputs(self):
        data = example()
        del data["cases"][0]["checks"][0]["models"]["rigid"]
        with self.assertRaisesRegex(InputError, "missing: rigid"):
            screen_seismic_envelopes(data)
        data = example()
        data["cases"][0]["checks"][0]["models"]["rigid"]["magnitude"] = -1
        with self.assertRaisesRegex(InputError, "non-negative"):
            screen_seismic_envelopes(data)
        data = example()
        data["cases"].append(copy.deepcopy(data["cases"][0]))
        with self.assertRaisesRegex(InputError, "duplicate case"):
            screen_seismic_envelopes(data)

    def test_harness_dispatch_and_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "screen_seismic_envelopes", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("supplied demands and capacities are unverified", result)
        self.assertEqual(json.loads(session.writes["out.json"])["cases"][0]["checks"][0]["envelope"], 100)
        result = asyncio.run(agent.run_tool(
            "screen_seismic_envelopes", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
