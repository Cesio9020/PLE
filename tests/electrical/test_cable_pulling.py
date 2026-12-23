"""Tests for the documented three-cable pulling model."""

import asyncio
import json
import math
import unittest

import yaml

from engineering.common.validation import InputError
from engineering.electrical.cable_design.cable_pulling import check_cable_pull
from harness import Agent


def example():
    return {
        "evidence": "synthetic geometry and issued vendor model",
        "cable_diameter_in": 1.5, "conduit_inside_diameter_in": 5.0,
        "weight_per_cable_lb_per_ft": 1.17, "conductor_area_cmil": 350000,
        "load_bearing_conductors": 2, "tension_coefficient_lb_per_cmil": 0.006,
        "tension_cap_lb": 10000, "initial_tension_lb": 100,
        "max_sidewall_lb_per_ft": 600, "minimum_bend_radius_in": 18,
        "fill_limit_pct": 40, "jam_ratio_min": 2.8, "jam_ratio_max": 3.2,
        "sections": [
            {"id": "long", "kind": "straight", "length_ft": 200, "friction": 0.35, "evidence": "plan"},
            {"id": "bend", "kind": "bend", "angle_deg": 90, "radius_in": 36,
             "friction": 0.35, "evidence": "plan"},
            {"id": "short", "kind": "straight", "length_ft": 50, "friction": 0.35, "evidence": "plan"},
        ],
    }


class CablePullingTests(unittest.TestCase):
    def test_both_directions_tension_and_sidewall(self):
        result = check_cable_pull(example())
        wc = 1 + (4 / 3) * (1.5 / (5 - 1.5)) ** 2
        force = wc * 0.35 * 3 * 1.17
        factor = math.exp(wc * 0.35 * math.pi / 2)
        forward, reverse = result["directions"]
        bend_out = (100 + 200 * force) * factor
        self.assertAlmostEqual(forward["max_tension_lb"], bend_out + 50 * force)
        self.assertAlmostEqual(reverse["max_tension_lb"], (100 + 50 * force) * factor + 200 * force)
        self.assertAlmostEqual(forward["max_sidewall_lb_per_ft"], (3 * wc - 2) * bend_out / (3 * 3))
        self.assertEqual(result["lower_tension_direction"], "reverse")
        self.assertEqual(result["allowable_tension_lb"], 4200)
        self.assertEqual(result["fill_comparison"], "pass")

    def test_jam_boundaries_fill_and_triangular_configuration(self):
        data = example()
        data["cable_diameter_in"] = 1
        for diameter in (2.8, 3.2):
            data["conduit_inside_diameter_in"] = diameter
            self.assertEqual(check_cable_pull(data)["jam_comparison"], "fail")
        data["conduit_inside_diameter_in"] = 2.5
        result = check_cable_pull(data)
        self.assertEqual(result["configuration"], "triangular")
        self.assertEqual(result["fill_comparison"], "fail")
        wc = 1 / math.sqrt(1 - (1 / 1.5) ** 2)
        bend = result["directions"][0]["sections"][1]
        self.assertAlmostEqual(bend["sidewall_lb_per_ft"], wc * bend["leaving_tension_lb"] / 6)

    def test_limits_and_unsupported_geometry_are_explicit(self):
        data = example()
        data["tension_cap_lb"] = 101
        data["max_sidewall_lb_per_ft"] = 1
        data["minimum_bend_radius_in"] = 40
        result = check_cable_pull(data)
        self.assertEqual(result["directions"][0]["tension_comparison"], "fail")
        self.assertEqual(result["directions"][0]["sidewall_comparison"], "fail")
        self.assertEqual(result["directions"][0]["sections"][1]["radius_comparison"], "fail")
        data["sections"][0]["kind"] = "vertical"
        with self.assertRaisesRegex(InputError, "straight or bend"):
            check_cable_pull(data)
        data = example()
        data["conduit_inside_diameter_in"] = 3.0
        with self.assertRaisesRegex(InputError, "exceed twice"):
            check_cable_pull(data)

    def test_missing_limits_preserve_pull_calculations_without_claiming_pass(self):
        data = example()
        complete = check_cable_pull(data)
        for key in ("conductor_area_cmil", "load_bearing_conductors", "tension_coefficient_lb_per_cmil",
                    "tension_cap_lb", "max_sidewall_lb_per_ft", "minimum_bend_radius_in",
                    "fill_limit_pct", "jam_ratio_min", "jam_ratio_max"):
            del data[key]
        result = check_cable_pull(data)
        self.assertEqual(len(result["missing_inputs"]), 9)
        self.assertEqual(result["lower_tension_direction"], complete["lower_tension_direction"])
        self.assertEqual(result["directions"][0]["max_tension_lb"], complete["directions"][0]["max_tension_lb"])
        self.assertEqual(result["fill_pct"], complete["fill_pct"])
        self.assertIsNone(result["allowable_tension_lb"])
        self.assertEqual(result["fill_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(result["jam_comparison"], "not_evaluated_missing_inputs")
        for direction in result["directions"]:
            self.assertEqual(direction["tension_comparison"], "not_evaluated_missing_inputs")
            self.assertEqual(direction["sidewall_comparison"], "not_evaluated_missing_inputs")
            self.assertEqual(direction["sections"][1]["radius_comparison"], "not_evaluated_missing_inputs")

    def test_known_tension_limit_can_fail_but_not_pass_without_other_limit(self):
        data = example()
        data["tension_cap_lb"] = 101
        data["conductor_area_cmil"] = None
        result = check_cable_pull(data)
        self.assertIsNone(result["allowable_tension_lb"])
        self.assertEqual(result["known_tension_limits_lb"], {"conductor": None, "cap": 101})
        self.assertEqual(result["directions"][0]["tension_comparison"], "fail")
        data["tension_cap_lb"] = 10000
        self.assertEqual(check_cable_pull(data)["directions"][0]["tension_comparison"],
                         "not_evaluated_missing_inputs")
        data["conductor_area_cmil"] = 350000
        del data["tension_cap_lb"]
        data["tension_coefficient_lb_per_cmil"] = 0.00001
        self.assertEqual(check_cable_pull(data)["directions"][0]["tension_comparison"], "fail")

    def test_approximation_preserves_missing_limits_and_invalid_inputs_still_fail(self):
        data = example()
        data["sections"][1]["kind"] = "vertical_bend_approx"
        data["tension_cap_lb"] = None
        data["max_sidewall_lb_per_ft"] = None
        result = check_cable_pull(data)
        self.assertEqual(result["directions"][0]["tension_comparison"], "not_evaluated_missing_inputs")
        self.assertEqual(result["directions"][0]["sidewall_comparison"], "not_evaluated_missing_inputs")
        data["fill_limit_pct"] = -1
        with self.assertRaises(InputError):
            check_cable_pull(data)

    def test_harness_dispatch(self):
        class FakeSession:
            def __init__(self):
                self.writes = {}

            async def log(self, _text):
                pass

            async def read_file(self, _path):
                return yaml.safe_dump(example()).encode()

            async def write_file(self, path, value):
                self.writes[path] = value
                return len(value)

        session = FakeSession()
        message = asyncio.run(Agent(session).run_tool(
            "check_cable_pull", {"input_path": "in.yaml", "output_path": "out.json"},
        ))
        self.assertIn("Checker status: partial", message)
        self.assertEqual(json.loads(session.writes["out.json"])["lower_tension_direction"], "reverse")

    def test_external_riser_uses_reviewed_direction_results_and_peak(self):
        data = example()
        data["tension_cap_lb"] = 200
        data["sections"] = [{
            "id": "riser", "kind": "external", "evidence": "independent synthetic calculation",
            "forward": {"entering_tension_lb": 100, "leaving_tension_lb": 120,
                        "max_tension_lb": 300, "max_sidewall_lb_per_ft": 650},
            "reverse": {"entering_tension_lb": 100, "leaving_tension_lb": 80,
                        "max_tension_lb": 100, "max_sidewall_lb_per_ft": 50},
        }]
        result = check_cable_pull(data)
        forward, reverse = result["directions"]
        self.assertEqual(forward["max_tension_lb"], 300)
        self.assertEqual(forward["exit_tension_lb"], 120)
        self.assertEqual(forward["tension_comparison"], "fail")
        self.assertEqual(forward["sidewall_comparison"], "fail")
        self.assertEqual(reverse["exit_tension_lb"], 80)
        self.assertEqual(result["lower_tension_direction"], "reverse")
        data["sections"][0]["forward"]["entering_tension_lb"] = 101
        with self.assertRaisesRegex(InputError, "entering tension does not match"):
            check_cable_pull(data)

    def test_vertical_straight_up_down_and_slack(self):
        data = example()
        data["sections"] = [{"id": "rise", "kind": "vertical_straight", "length_ft": 10,
                             "forward_direction": "up", "evidence": "synthetic riser"}]
        forward, reverse = check_cable_pull(data)["directions"]
        self.assertAlmostEqual(forward["exit_tension_lb"], 100 + 3 * 1.17 * 10)
        self.assertAlmostEqual(reverse["exit_tension_lb"], 100 - 3 * 1.17 * 10)
        self.assertEqual(reverse["max_tension_lb"], 100)
        data["sections"][0]["forward_direction"] = "down"
        self.assertAlmostEqual(check_cable_pull(data)["directions"][0]["exit_tension_lb"], 64.9)
        data["sections"][0]["length_ft"] = 100
        with self.assertRaisesRegex(InputError, "negative calculated tension"):
            check_cable_pull(data)

    def test_vertical_bend_is_an_explicit_approximation(self):
        data = example()
        data["sections"] = [{"id": "elbow", "kind": "vertical_bend_approx", "angle_deg": 90,
                             "radius_in": 36, "friction": 0.35, "evidence": "synthetic elbow"}]
        result = check_cable_pull(data)
        wc = 1 + (4 / 3) * (1.5 / (5 - 1.5)) ** 2
        self.assertAlmostEqual(result["directions"][0]["exit_tension_lb"], 100 * math.exp(wc * 0.35 * math.pi / 2))
        self.assertEqual(result["directions"][0]["tension_comparison"], "inconclusive_approximate_model")
        self.assertEqual(result["directions"][0]["sidewall_comparison"], "inconclusive_approximate_model")
        self.assertIn("approximation", result["limitations"])


if __name__ == "__main__":
    unittest.main()
