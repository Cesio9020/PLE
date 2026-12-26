"""Tests for output discovery, repairs, progress checks, review, retries and token limits."""

import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import harness
from harness import Agent, Reply, StreamCut, named_deliverables
from harness_tools import SPECIALIST_TOOLS
from harness_tools.guides import GROUPS, tool_guide
from tests.test_completion_checks import LocalSession


class TimedSession(LocalSession):
    def __init__(self, workdir, instruction, left):
        super().__init__(workdir, instruction)
        self.left = left
        self.limits = {}

    def time_left(self):
        return self.left

    async def usage(self, *_args):
        pass


def answer(text="", call=None):
    reply = Reply()
    reply.text, reply.finish = text, "tool_calls" if call else "stop"
    if call:
        reply.calls[0] = {
            "id": "call_0", "name": call[0], "arguments": call[1], "extra": {}, "function_extra": {},
        }
    return reply


class ScriptedAgent(Agent):
    """Replies from a script; a callable step runs first and returns the text."""

    def __init__(self, session, script):
        super().__init__(session)
        self.script = iter(script)
        self.turns = 0

    async def complete(self, *_args, **_kwargs):
        self.turns += 1
        step = next(self.script)
        return step if isinstance(step, Reply) else answer(step() if callable(step) else step)


class OutputDiscoveryTests(unittest.TestCase):
    def test_common_output_wordings(self):
        for instruction, expected in (
            ("Put it in a memo to Lee for my signature, dated 10/31/2026, saved as Letters/Out/Memo_10-31.docx.",
             ["Letters/Out/Memo_10-31.docx"]),
            ('Prepare a schedule saved as "Panel Schedule.xlsx".', ["Panel Schedule.xlsx"]),
            ("Write your findings to `/app/output/findings.md`.", ["/app/output/findings.md"]),
            ("## Deliverables\n- `memo.docx`: the reply\n2. **`loads.xlsx`** with totals\n"
             "- `notes.md` (optional)\n## Inputs\n- `source.pdf`", ["memo.docx", "loads.xlsx"]),
        ):
            with self.subTest(instruction=instruction):
                self.assertEqual(named_deliverables(instruction), expected)

    def test_inputs_archive_members_and_prohibited_paths_are_not_outputs(self):
        for instruction in (
            "Read the memo saved as old.docx.",
            "Give me a summary; the estimate is saved as old.xlsx.",
            "Do not write your notes to `project/input.xlsx`.",
            "## Deliverables\n- `sheet_<id>.pdf` for each sheet",
            "## Inputs\n- `source.pdf`",
        ):
            with self.subTest(instruction=instruction):
                self.assertEqual(named_deliverables(instruction), [])
        self.assertEqual(
            named_deliverables("Write `output/pack.zip`.\n## Deliverables\n1. `schedule.xlsx`"),
            ["output/pack.zip"],
        )

    def test_relative_output_is_found_below_a_project_folder(self):
        with tempfile.TemporaryDirectory() as root:
            agent = Agent(LocalSession(root, "test"))
            name = "letters/result.json"
            Path(root, "result.json").write_text("{}")
            self.assertEqual(len(asyncio.run(agent.deliverable_issues([name]))), 1)
            path = Path(root, "project", name)
            path.parent.mkdir(parents=True)
            path.write_text("{}")
            self.assertEqual(asyncio.run(agent.deliverable_issues([name])), [])


class RepairTests(unittest.TestCase):
    def run_agent(self, issues, left):
        agent = ScriptedAgent(TimedSession("/", "Save it as result.json.", left), ["done"] * 20)
        agent.deliverable_issues = AsyncMock(side_effect=issues)
        agent.review = AsyncMock(return_value="")
        return agent, asyncio.run(agent.run())

    def test_repairs_continue_only_with_progress_and_time(self):
        changing = [[f"{n} missing"] for n in range(20, 0, -1)]
        for issues, left, turns in (
            (changing, 10_000, 1 + harness.MAX_REPAIRS),
            ([["same"]] * 20, 10_000, 3),
            (changing, harness.FINISH_MARGIN_SEC + 60, 3),
        ):
            with self.subTest(left=left, first=issues[0]):
                agent, response = self.run_agent(issues, left)
                self.assertEqual(agent.turns, turns)
                self.assertIn("Unverified agent summary", response)

    def test_later_repair_is_accepted(self):
        agent, response = self.run_agent([["a"], ["b"], ["c"], [], []], 10_000)
        self.assertEqual((agent.turns, response), (4, "done"))


class ProgressTests(unittest.TestCase):
    def test_each_check_runs_once_and_is_quiet_when_files_are_ready(self):
        session = TimedSession("/", "test", 10_000)
        agent = Agent(session)
        agent.time_total = 10_000
        agent.deliverable_issues = AsyncMock(return_value=["result.json: missing"])

        def note(left, names=("result.json",)):
            session.left = left
            return asyncio.run(agent.progress_note(list(names)))

        self.assertEqual(note(9_000), "")
        self.assertIn("result.json: missing", note(6_000))
        self.assertEqual(note(5_900), "")
        agent.deliverable_issues.return_value = []
        self.assertEqual(note(2_500), "")
        self.assertIn("little time is left", note(500))
        self.assertEqual(note(400), "")
        agent.progress_checks = 0
        self.assertIn("complete first version", note(6_000, ()))

    def test_short_tasks_are_not_interrupted(self):
        agent = Agent(TimedSession("/", "test", 100))
        agent.time_total = 1_200
        self.assertEqual(asyncio.run(agent.progress_note([])), "")


class ReviewTests(unittest.TestCase):
    def run_agent(self, reviewer_replies, script, left=10_000):
        seen = []

        async def complete(helper, tool_choice="auto", **_kwargs):
            seen.append((helper, tool_choice))
            step = reviewer_replies[min(len(seen), len(reviewer_replies)) - 1]
            if isinstance(step, Exception):
                raise step
            helper.tokens_used += 10
            return step

        agent = ScriptedAgent(TimedSession("/", "Size the beam.", left), script)
        with patch.object(Agent, "complete", complete):
            return agent, asyncio.run(agent.run()), seen

    def test_findings_go_back_once_and_reviewer_has_no_write_tools(self):
        agent, response, seen = self.run_agent(
            [answer(call=("write_file", '{"path": "x", "content": "y"}')), answer("B2 says 5, source says 6.")],
            ["first summary", "corrected summary"],
        )
        self.assertEqual(response, "corrected summary")
        self.assertEqual(len(seen), 2)
        helper = seen[0][0]
        self.assertEqual({t["function"]["name"] for t in helper.tools}, harness.REVIEW_TOOLS)
        self.assertIn("not available", helper.messages[3]["content"])
        self.assertIn("first summary", helper.messages[1]["content"])
        self.assertIn("source says 6", agent.messages[-2]["content"])
        self.assertEqual(agent.tokens_used, 20)
        self.assertNotIn("source says 6", "\n".join(agent.session.logs))

    def test_clean_or_failed_review_keeps_the_answer(self):
        for reply in (answer("NO FINDINGS."), StreamCut("down")):
            with self.subTest(reply=type(reply).__name__):
                agent, response, seen = self.run_agent([reply], ["summary"])
                self.assertEqual((response, agent.turns, len(seen)), ("summary", 1, 1))

    def test_reviewer_is_made_to_report_at_its_step_limit(self):
        with patch("harness.REVIEW_STEPS", 3):
            _, _, seen = self.run_agent([answer(call=("bash", "{"))], ["summary"])
        self.assertEqual([choice for _, choice in seen], ["auto", "auto", "none"])

    def test_review_is_skipped_when_little_time_remains(self):
        _, response, seen = self.run_agent([answer("x")], ["summary"], left=600)
        self.assertEqual((response, seen), ("summary", []))


class RetryTests(unittest.TestCase):
    def complete(self, failures, left, error=None):
        agent = Agent(TimedSession("/", "test", left))
        good = answer("ok")
        agent.stream = AsyncMock(side_effect=[error or StreamCut("busy")] * failures + [good])
        agent.record = AsyncMock()
        sleep = AsyncMock()
        with patch("harness.asyncio.sleep", sleep):
            result = asyncio.run(agent.complete())
        return result is good, [call.args[0] for call in sleep.await_args_list]

    def test_long_outage_is_survived_while_time_remains(self):
        ok, waits = self.complete(12, 20_000)
        self.assertTrue(ok)
        self.assertEqual(len(waits), 12)
        for wait, base in zip(waits, [*harness.RETRY_WAITS, *[harness.RETRY_WAITS[-1]] * 7]):
            self.assertTrue(base <= wait <= base * 1.25 + 0.1, (wait, base))

    def test_outage_limit_and_missing_deadline_stop_retries(self):
        with patch("harness.MAX_OUTAGE_SEC", 0), self.assertRaises(StreamCut):
            self.complete(6, 20_000)
        with self.assertRaises(StreamCut):
            self.complete(6, None)

    def test_retry_after_is_respected_within_a_limit(self):
        for header, expected in (("40", 40), ("9999", 300)):
            error = StreamCut("busy")
            error.response = SimpleNamespace(headers={"retry-after": header})
            _, waits = self.complete(1, 20_000, error)
            self.assertEqual(waits, [expected])


class TokenLimitTests(unittest.TestCase):
    def test_run_wraps_up_before_the_token_limit(self):
        agent = ScriptedAgent(TimedSession("/", "test", 10_000), ["final summary"])
        agent.tokens_used = harness.TOKEN_STOP
        self.assertEqual(asyncio.run(agent.run()), "final summary")
        self.assertIn("token limit", agent.messages[-1]["content"])

    def test_usage_counts_reasoning_reported_only_in_the_total(self):
        agent = Agent(TimedSession("/", "test", 10_000))
        reply = answer("ok")
        reply.usage = SimpleNamespace(prompt_tokens=100, completion_tokens=5, total_tokens=130)
        asyncio.run(agent.record(reply))
        self.assertEqual(agent.tokens_used, 130)


class GuideTests(unittest.TestCase):
    def read(self, path, root):
        return asyncio.run(Agent(LocalSession(root, "test")).run_tool("read_file", {"path": path}))

    def test_guides_are_readable_although_the_container_lacks_them(self):
        with tempfile.TemporaryDirectory() as root:
            index = self.read("engineering/electrical/README.md", root)
            self.assertIn("#<tool name or heading>", index)
            self.assertIn("check_raceway_circuit", index)
            section = self.read("engineering/electrical/README.md#check_raceway_circuit", root)
            self.assertTrue(section.startswith("## Raceway circuit comparison"))
            self.assertIn("```yaml", section)
            self.assertIn("No section matches", self.read("engineering/civil/README.md#nothing", root))
            self.assertIn("no such file", self.read("project/README.md", root))
            own = Path(root, "engineering", "civil", "README.md")
            own.parent.mkdir(parents=True)
            own.write_text("project file")
            self.assertEqual(self.read("engineering/civil/README.md", root), "project file")

    def test_every_offered_tool_has_reachable_input_instructions(self):
        for definitions in GROUPS.values():
            for item in definitions:
                name, description = item["function"]["name"], item["function"]["description"]
                with self.subTest(tool=name):
                    self.assertTrue(tool_guide(name) or "requires" in description or "requiring" in description)

    def test_rejected_input_names_the_guide(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "in.yaml").write_text("unknown: 1")
            result = asyncio.run(Agent(LocalSession(root, "test")).run_tool(
                "check_raceway_circuit", {"input_path": f"{root}/in.yaml", "output_path": f"{root}/out.json"},
            ))
        self.assertIn("engineering/electrical/README.md#check_raceway_circuit", result)


class GeneralModeTests(unittest.TestCase):
    def setUp(self):
        mode = patch("harness.HARNESS_MODE", "general")
        mode.start()
        self.addCleanup(mode.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        self.checklist = Path(self.root, "checklist.md")
        path = patch("harness.CHECKLIST_PATH", str(self.checklist))
        path.start()
        self.addCleanup(path.stop)

    def test_specialist_tools_are_looked_up_instead_of_offered(self):
        agent = Agent(LocalSession(self.root, "test"))
        offered = {t["function"]["name"] for t in agent.tools}
        prompt = agent.instructions("", 3600)
        for definitions in SPECIALIST_TOOLS.values():
            for item in definitions:
                name = item["function"]["name"]
                self.assertNotIn(name, offered)
                self.assertIn(name, prompt)
                self.assertIn("parameters:", agent.find_engineering_tools(name))
        self.assertIn("check_voltage_drop_circuit", agent.find_engineering_tools("voltage drop"))
        self.assertIn("no specialist tool", agent.find_engineering_tools("zzz"))

    def test_lookup_runs_the_same_tool_as_a_direct_call(self):
        Path(self.root, "in.yaml").write_text("unknown: 1")
        agent = Agent(LocalSession(self.root, "test"))
        arguments = {"input_path": f"{self.root}/in.yaml", "output_path": f"{self.root}/out.json"}
        direct = asyncio.run(agent.run_tool("check_raceway_circuit", arguments))
        looked_up = asyncio.run(agent.run_tool(
            "run_engineering_tool", {"tool": "check_raceway_circuit", "arguments": arguments},
        ))
        self.assertEqual(looked_up, direct)
        self.assertIn("no specialist tool", asyncio.run(agent.run_tool(
            "run_engineering_tool", {"tool": "bash", "arguments": {"command": "true"}},
        )))

    def reminders(self):
        script = [answer(call=("bash", '{"command": "true"}'))] * 4 + ["done"]
        agent = ScriptedAgent(TimedSession(self.root, "test", 600), script)
        with patch("harness.CHECKLIST_TURN", 2):
            asyncio.run(agent.run())
        return sum("No checklist" in str(m["content"]) for m in agent.messages)

    def test_missing_checklist_is_mentioned_once(self):
        self.assertEqual(self.reminders(), 1)
        self.checklist.write_text("| 1 | schedule |")
        self.assertEqual(self.reminders(), 0)

    def test_checklist_survives_context_removal(self):
        self.checklist.write_text("| 1 | exact wall names |")
        agent = Agent(LocalSession(self.root, "test"))
        agent.messages = [{"role": "user", "content": "synthetic"} for _ in range(18)]
        agent.stream = AsyncMock(return_value=answer("notes"))
        self.assertTrue(asyncio.run(agent.compact()))
        self.assertIn("exact wall names", agent.messages[2]["content"])


if __name__ == "__main__":
    unittest.main()
