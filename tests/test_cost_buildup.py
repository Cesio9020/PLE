"""Tests for the project cost build-up tool."""

import asyncio
import json
from pathlib import Path
import re
import tempfile
import unittest

import yaml

from engineering.common.cost_buildup import calculate_cost_buildup
from engineering.common.validation import InputError
from harness import Agent
from tests.test_completion_checks import LocalSession


def example(*steps, **extra):
    return {"items": [{"id": "A", "amounts": {"labor": 100, "material": 300}}, {"id": "B", "amounts": {"labor": 100}}],
            "steps": list(steps), **extra}


OVERHEAD = {"name": "overhead", "rate": 0.1, "applies_to": ["labor"]}
PROFIT = {"name": "profit", "rate": 0.2, "applies_to": ["subtotal"]}


class CostBuildupTests(unittest.TestCase):
    def test_order_and_base_decide_the_total(self):
        self.assertAlmostEqual(calculate_cost_buildup(example(OVERHEAD, PROFIT))["total"], (500 + 20) * 1.2)
        self.assertAlmostEqual(calculate_cost_buildup(example(PROFIT, OVERHEAD))["total"], 500 * 1.2 + 20)
        chained = {"name": "fee", "rate": 0.5, "applies_to": ["direct", "overhead"]}
        report = calculate_cost_buildup(example(OVERHEAD, PROFIT, chained))
        self.assertAlmostEqual(report["steps"][2]["base"], 520)
        self.assertAlmostEqual(report["items"][0]["total"], 410 * 1.2 + 205)
        self.assertAlmostEqual(sum(item["total"] for item in report["items"]), report["total"])

    def test_factor_fixed_amount_and_tiers(self):
        factor = {"name": "escalation", "factor": 1.03, "applies_to": ["subtotal"]}
        self.assertAlmostEqual(calculate_cost_buildup(example(factor))["total"], 515)
        fixed = calculate_cost_buildup(example({"name": "permit", "amount": 50}))
        self.assertAlmostEqual(fixed["items"][0]["permit"], 40)
        for method, expected in (("progressive", 200 * 0.1 + 300 * 0.05), ("whole_amount", 500 * 0.05)):
            tiers = {"name": "bond", "applies_to": ["subtotal"], "tier_method": method,
                     "tiers": [{"up_to": 200, "rate": 0.1}, {"up_to": None, "rate": 0.05}]}
            with self.subTest(method=method):
                report = calculate_cost_buildup(example(tiers))
                self.assertAlmostEqual(report["steps"][0]["added"], expected)
                self.assertAlmostEqual(report["items"][1]["bond"], expected / 5)

    def test_rounding_and_stated_totals(self):
        step = {"name": "fee", "rate": 1 / 3, "applies_to": ["direct"]}
        report = calculate_cost_buildup(example(step, round_each_step_to=2, stated_totals={"project": 700, "fee": 166.66}))
        self.assertEqual([item["fee"] for item in report["items"]], [133.33, 33.33])
        self.assertEqual([check["agrees"] for check in report["stated_total_checks"]], [False, True])

    def test_ambiguous_or_double_counted_bases_are_refused(self):
        for step, message in (
            ({"name": "x", "rate": 0.1}, "applies_to"), ({"name": "x", "rate": 0.1, "applies_to": ["fuel"]}, "unknown: fuel"),
            ({"name": "x", "rate": 0.1, "applies_to": ["direct", "labor"]}, "twice"),
            ({"name": "x", "rate": 0.1, "applies_to": ["subtotal", "direct"]}, "twice"),
            ({"name": "x", "rate": 0.1, "factor": 1.1, "applies_to": ["direct"]}, "exactly one"),
            ({"name": "labor", "rate": 0.1, "applies_to": ["direct"]}, "already used"),
            ({"name": "x", "applies_to": ["direct"], "tiers": [{"up_to": None, "rate": 0.1}]}, "tier_method"),
            ({"name": "x", "applies_to": ["direct"], "tier_method": "progressive", "tiers": [{"up_to": 100, "rate": 0.1}]},
             "above the last tier"),
        ):
            with self.subTest(message=message, step=step), self.assertRaisesRegex(InputError, message):
                calculate_cost_buildup(example(step))

    def test_missing_evidence_is_listed_without_blocking_the_arithmetic(self):
        report = calculate_cost_buildup(example(PROFIT))
        self.assertIn("steps[0].evidence", report["missing_evidence"])
        self.assertAlmostEqual(report["total"], 600)

    def test_guide_example_runs_through_the_agent(self):
        guide = (Path(__file__).parents[1] / "engineering/common/README.md").read_text()
        text = re.search(r"## Cost build-up.*?```yaml\n(.*?)```", guide, re.S).group(1)
        data = yaml.safe_load(text)
        with tempfile.TemporaryDirectory() as root:
            Path(root, "in.yaml").write_text(text)
            arguments = {"input_path": f"{root}/in.yaml", "output_path": f"{root}/out.json"}
            result = asyncio.run(Agent(LocalSession(root, "test")).run_tool("calculate_cost_buildup", arguments))
            report = json.loads(Path(root, "out.json").read_text())
        self.assertIn("arithmetic only", result)
        self.assertEqual([step["name"] for step in report["steps"]], [step["name"] for step in data["steps"]])
        self.assertTrue(report["stated_total_checks"])


if __name__ == "__main__":
    unittest.main()
