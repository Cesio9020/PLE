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
    def test_missing_case_evidence_only_blocks_that_case(self):
        data = example()
        other = copy.deepcopy(data["cases"][0])
        other["id"] = "X-"
        data["cases"].append(other)
        del data["cases"][0]["evidence"]
        report = screen_seismic_envelopes(data)
        first, second = [case["checks"][0] for case in report["cases"]]
        self.assertIn({"case_id": "X+", "field": "evidence"}, report["missing_inputs"])
        self.assertEqual(first["envelope"], 100)
        self.assertEqual(first["comparison"], "not_evaluated")
        self.assertEqual(second["comparison"], "pass")
        data["cases"][0]["checks"][0]["models"]["flexible"]["magnitude"] = 110
        self.assertEqual(screen_seismic_envelopes(data)["cases"][0]["checks"][0]["comparison"], "not_evaluated")
        data["cases"][0]["evidence"] = "case"
        self.assertEqual(screen_seismic_envelopes(data)["cases"][0]["checks"][0]["comparison"], "fail")

    def test_missing_global_basis_or_evidence_withholds_comparisons(self):
        data = example()
        del data["basis"]
        data["evidence"] = None
        report = screen_seismic_envelopes(data)
        self.assertIn({"field": "basis"}, report["missing_inputs"])
        self.assertIn({"field": "evidence"}, report["missing_inputs"])
        self.assertEqual(report["cases"][0]["checks"][0]["envelope"], 100)
        self.assertEqual(report["cases"][0]["checks"][0]["comparison"], "not_evaluated")
        data["basis"] = "invalid"
        with self.assertRaises(InputError):
            screen_seismic_envelopes(data)
        data["basis"] = "LRFD"
        data["cases"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            screen_seismic_envelopes(data)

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

    def test_missing_models_and_capacities_do_not_create_false_passes(self):
        data = example()
        del data["cases"][0]["checks"][0]["models"]["rigid"]
        report = screen_seismic_envelopes(data)
        check = report["cases"][0]["checks"][0]
        self.assertEqual(report["missing_inputs"],
                         [{"case_id": "X+", "check_id": "deck", "field": "models.rigid.magnitude"}])
        self.assertEqual(check["known_maximum"], 100)
        self.assertIsNone(check["envelope"])
        self.assertIsNone(check["governing_models"])
        self.assertEqual(check["comparison"], "not_evaluated")
        data["cases"][0]["checks"][0]["models"]["flexible"]["magnitude"] = 101
        self.assertEqual(screen_seismic_envelopes(data)["cases"][0]["checks"][0]["comparison"], "fail")
        data["cases"][0]["checks"][0]["capacity"] = None
        self.assertEqual(screen_seismic_envelopes(data)["cases"][0]["checks"][0]["comparison"], "not_evaluated")
        data = example()
        report = screen_seismic_envelopes(data)
        self.assertEqual(report["missing_inputs"], [])
        self.assertEqual(report["cases"][0]["checks"][0]["comparison"], "pass")

    def test_invalid_inputs(self):
        data = example()
        data["cases"][0]["checks"][0]["models"]["rigid"]["magnitude"] = -1
        with self.assertRaisesRegex(InputError, "non-negative"):
            screen_seismic_envelopes(data)
        data = example()
        data["cases"].append(copy.deepcopy(data["cases"][0]))
        with self.assertRaisesRegex(InputError, "duplicate case"):
            screen_seismic_envelopes(data)
        data = example()
        data["cases"][0]["checks"][0]["capacity_evidence"] = ""
        with self.assertRaisesRegex(InputError, "capacity_evidence"):
            screen_seismic_envelopes(data)

    def test_missing_capacity_evidence_keeps_envelope_and_other_checks(self):
        data = example()
        checks = data["cases"][0]["checks"]
        second = copy.deepcopy(checks[0])
        second["id"] = "collector"
        checks.append(second)
        del checks[0]["capacity_evidence"]
        report = screen_seismic_envelopes(data)
        first, second = report["cases"][0]["checks"]
        self.assertIn({"case_id": "X+", "check_id": "deck", "field": "capacity_evidence"},
                      report["missing_inputs"])
        self.assertEqual(first["capacity"], 100)
        self.assertEqual(first["envelope"], 100)
        self.assertEqual(first["comparison"], "not_evaluated")
        self.assertEqual(second["comparison"], "pass")
        checks[0]["models"]["flexible"]["magnitude"] = 110
        self.assertEqual(screen_seismic_envelopes(data)["cases"][0]["checks"][0]["comparison"], "not_evaluated")
        checks[0]["capacity_evidence"] = "synthetic capacity"
        self.assertEqual(screen_seismic_envelopes(data)["cases"][0]["checks"][0]["comparison"], "fail")

    def test_missing_model_evidence_withholds_pass_but_retains_evidenced_failures(self):
        data = example()
        check = data["cases"][0]["checks"][0]
        check["models"]["rigid"]["evidence"] = None
        check["models"]["rigid"]["magnitude"] = 110
        report = screen_seismic_envelopes(data)
        result = report["cases"][0]["checks"][0]
        self.assertIn({"case_id": "X+", "check_id": "deck", "field": "models.rigid.evidence"},
                      report["missing_inputs"])
        self.assertEqual(result["envelope"], 110)
        self.assertEqual(result["governing_models"], ["rigid"])
        self.assertEqual(result["comparison"], "not_evaluated")
        check["models"]["flexible"]["magnitude"] = 101
        self.assertEqual(screen_seismic_envelopes(data)["cases"][0]["checks"][0]["comparison"], "fail")
        check["models"]["rigid"]["evidence"] = "synthetic rigid"
        self.assertEqual(screen_seismic_envelopes(data)["cases"][0]["checks"][0]["comparison"], "fail")
        check["models"]["rigid"]["evidence"] = ""
        with self.assertRaises(InputError):
            screen_seismic_envelopes(data)

    def test_harness_dispatch_and_protection(self):
        class FakeSession:
            workdir = "/work"

            def __init__(self):
                self.writes = {}
                self.data = example()

            async def log(self, _message):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(self.data).encode()

            async def write_file(self, path, contents):
                self.writes[path] = contents
                return len(contents)

        session = FakeSession()
        agent = Agent(session)
        result = asyncio.run(agent.run_tool(
            "screen_seismic_envelopes", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("supplied demands and capacities are unverified", result)
        self.assertEqual(json.loads(session.writes["out.json"])["cases"][0]["checks"][0]["envelope"], 100)
        del session.data["cases"][0]["checks"][0]["models"]["rigid"]
        result = asyncio.run(agent.run_tool(
            "screen_seismic_envelopes", {"input_path": "in.yaml", "output_path": "partial.json"}))
        self.assertIn("supplied demands and capacities are unverified", result)
        check = json.loads(session.writes["partial.json"])["cases"][0]["checks"][0]
        self.assertEqual(check["comparison"], "not_evaluated")
        session.data = example()
        del session.data["cases"][0]["checks"][0]["capacity_evidence"]
        result = asyncio.run(agent.run_tool(
            "screen_seismic_envelopes", {"input_path": "in.yaml", "output_path": "missing-evidence.json"}))
        self.assertIn("supplied demands and capacities are unverified", result)
        report = json.loads(session.writes["missing-evidence.json"])
        self.assertEqual(report["cases"][0]["checks"][0]["envelope"], 100)
        self.assertEqual(report["cases"][0]["checks"][0]["comparison"], "not_evaluated")
        self.assertIn({"case_id": "X+", "check_id": "deck", "field": "capacity_evidence"},
                      report["missing_inputs"])
        result = asyncio.run(agent.run_tool(
            "screen_seismic_envelopes", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
