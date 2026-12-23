"""Verify the partial jointed-wall segment solver."""

import asyncio
import json
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.structural.seismic.jointed_wall import analyze_jointed_wall_segment
from harness import Agent


def example():
    return {
        "segment_id": "VP-1",
        "evidence": "DAP-2 Rev 1 Appendix A",
        "height_ft": 28,
        "concrete_strength_psi": 6000,
        "panels": [
            {"id": f"P{i}", "length_ft": 10, "thickness_in": 8, "evidence": "DAP-2 Appendix A"}
            for i in range(1, 5)
        ],
        "joints": [
            {"id": f"J{i}", "stiffness_kip_per_in": 960, "evidence": "DAP-2 Appendix A"}
            for i in range(1, 4)
        ],
    }


class JointedWallTests(unittest.TestCase):
    def test_missing_joint_or_panel_dimension_keeps_known_section_properties(self):
        data = example()
        data["joints"][0]["stiffness_kip_per_in"] = None
        del data["panels"][1]["length_ft"]
        report = analyze_jointed_wall_segment(data)
        self.assertIn("joints[0].stiffness_kip_per_in", report["missing_inputs"])
        self.assertIn("panels[1].length_ft", report["missing_inputs"])
        self.assertEqual(report["analysis_status"], "not_evaluated_missing_inputs")
        self.assertIsNone(report["segment_stiffness_kip_per_in"])
        self.assertEqual(report["section_properties"][0]["area_in2"], 960)
        self.assertEqual(report["section_properties"][0]["cracked_inertia_in4"], 576000)
        self.assertIsNone(report["section_properties"][1]["area_in2"])
        self.assertIsNone(report["panels"][0]["lateral_shear_kip_per_kip"])
        self.assertIsNone(report["joints"][1]["shear_kip_per_kip"])
        data["panels"][1]["length_ft"] = 10
        data["joints"][0]["stiffness_kip_per_in"] = 960
        self.assertAlmostEqual(analyze_jointed_wall_segment(data)["segment_stiffness_kip_per_in"], 1279.4, delta=0.1)

    def test_missing_material_or_height_does_not_hide_section_geometry_or_invalid_values(self):
        data = example()
        del data["concrete_strength_psi"]
        data["height_ft"] = None
        report = analyze_jointed_wall_segment(data)
        self.assertEqual(report["section_properties"][0]["area_in2"], 960)
        self.assertIsNone(report["section_properties"][0]["axial_stiffness_kip_per_in"])
        self.assertIsNone(report["segment_stiffness_kip_per_in"])
        data["joints"][0]["stiffness_kip_per_in"] = -1
        with self.assertRaises(InputError):
            analyze_jointed_wall_segment(data)

    def test_missing_evidence_withholds_unit_response_and_keeps_conditional_properties(self):
        data = example()
        del data["evidence"]
        data["panels"][0]["evidence"] = None
        del data["joints"][0]["evidence"]
        report = analyze_jointed_wall_segment(data)
        self.assertEqual(report["missing_inputs"], ["evidence", "panels[0].evidence", "joints[0].evidence"])
        self.assertEqual(report["section_properties"][0]["area_in2"], 960)
        self.assertIsNotNone(report["section_properties"][0]["axial_stiffness_kip_per_in"])
        self.assertIsNone(report["segment_stiffness_kip_per_in"])
        data["panels"][0]["evidence"] = ""
        with self.assertRaises(InputError):
            analyze_jointed_wall_segment(data)

    def test_independent_property_dependencies(self):
        data = example()
        del data["height_ft"]
        report = analyze_jointed_wall_segment(data)
        self.assertIsNotNone(report["section_properties"][0]["flexural_rigidity_kip_in2"])
        self.assertIsNone(report["section_properties"][0]["axial_stiffness_kip_per_in"])
        data = example()
        del data["concrete_strength_psi"]
        report = analyze_jointed_wall_segment(data)
        self.assertEqual(report["section_properties"][0]["cracked_inertia_in4"], 576000)
        self.assertIsNone(report["section_properties"][0]["flexural_rigidity_kip_in2"])
        data = example()
        data["panels"][0]["thickness_in"] = None
        report = analyze_jointed_wall_segment(data)
        self.assertIsNone(report["section_properties"][0]["area_in2"])
        self.assertEqual(report["section_properties"][1]["area_in2"], 960)

    def test_published_jointed_and_isolated_examples(self):
        data = example()
        report = analyze_jointed_wall_segment(data)
        self.assertAlmostEqual(report["segment_stiffness_kip_per_in"], 1279.4, delta=0.1)
        self.assertAlmostEqual(report["joints"][0]["shear_kip_per_kip"], 0.2630, delta=0.00005)
        self.assertAlmostEqual(report["joints"][1]["shear_kip_per_kip"], 0.2527, delta=0.00005)
        self.assertAlmostEqual(report["panels"][0]["base_moment_kip_in_per_kip"], 88.91, delta=0.01)
        self.assertAlmostEqual(abs(report["panels"][0]["axial_kip_per_kip"]), 0.2630, delta=0.00005)
        self.assertAlmostEqual(sum(p["lateral_shear_kip_per_kip"] for p in report["panels"]), 1)
        for joint in data["joints"]:
            joint["stiffness_kip_per_in"] = 0
        isolated = analyze_jointed_wall_segment(data)
        self.assertAlmostEqual(isolated["segment_stiffness_kip_per_in"], 769.2, delta=0.1)
        self.assertTrue(all(joint["shear_kip_per_kip"] == 0 for joint in isolated["joints"]))

    def test_invalid_joint_panel_and_numeric_inputs(self):
        data = example()
        data["joints"].pop()
        with self.assertRaisesRegex(InputError, "one entry"):
            analyze_jointed_wall_segment(data)
        data = example()
        data["panels"][1]["id"] = data["panels"][0]["id"]
        with self.assertRaisesRegex(InputError, "duplicate panel"):
            analyze_jointed_wall_segment(data)
        data = example()
        data["panels"][0]["length_ft"] = 1e200
        with self.assertRaisesRegex(InputError, "numeric range"):
            analyze_jointed_wall_segment(data)
        data = example()
        data["joints"][0]["stiffness_kip_per_in"] = -1
        with self.assertRaisesRegex(InputError, "non-negative"):
            analyze_jointed_wall_segment(data)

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
            "analyze_jointed_wall_segment", {"input_path": "in.yaml", "output_path": "out.json"}))
        self.assertIn("unit response is not a design check", result)
        self.assertAlmostEqual(json.loads(session.writes["out.json"])["segment_stiffness_kip_per_in"],
                               1279.4, delta=0.1)
        session.data["joints"][0]["stiffness_kip_per_in"] = None
        asyncio.run(agent.run_tool(
            "analyze_jointed_wall_segment", {"input_path": "in.yaml", "output_path": "partial.json"}))
        partial = json.loads(session.writes["partial.json"])
        self.assertIsNone(partial["segment_stiffness_kip_per_in"])
        self.assertEqual(partial["section_properties"][0]["area_in2"], 960)
        result = asyncio.run(agent.run_tool(
            "analyze_jointed_wall_segment", {"input_path": "in.yaml", "output_path": "./in.yaml"}))
        self.assertIn("output_path must differ from input_path", result)
        self.assertNotIn("./in.yaml", session.writes)


if __name__ == "__main__":
    unittest.main()
