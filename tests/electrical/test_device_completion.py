"""Completion checks for the issued data-hall device takeoff contract."""

import asyncio
from pathlib import Path
import tempfile
import unittest

from engineering.electrical.device_takeoff.package_contract import (
    BOM_HEADERS, LOCATION_HEADERS, REGISTER_HEADERS, TAKEOFF_HEADERS, device_takeoff_package_contract,
)
from harness import named_deliverables
from tests.test_completion_checks import LocalSession, ReplyAgent
from tests.test_package_review import archive


def instruction():
    return (
        "Device takeoff and priced bill of materials for a data hall -- ec_0205_d100\n"
        "Write `output/submission.zip` containing takeoff.csv, locations.csv, bom.csv, "
        "register.csv and basis.md; follow the takeoff criteria manual.\n"
        + "\n".join(", ".join(headers) for headers in (TAKEOFF_HEADERS, LOCATION_HEADERS, BOM_HEADERS))
    )


def package():
    return {
        "takeoff.csv": (",".join(TAKEOFF_HEADERS) + "\n").encode(),
        "locations.csv": (",".join(LOCATION_HEADERS) + "\n").encode(),
        "bom.csv": (",".join(BOM_HEADERS) + "\n").encode(),
        "register.csv": (",".join(REGISTER_HEADERS) + "\n").encode(),
        "basis.md": b"# Draft basis\n",
    }


class DeviceCompletionTests(unittest.TestCase):
    def test_recognizes_exact_task_and_explicit_schema_only(self):
        source = instruction()
        self.assertIsNotNone(device_takeoff_package_contract(source, named_deliverables(source)))
        for changed in (source.replace("ec_0205_d100", "other"),
                        source.replace("grid_bay", "location"),
                        source.replace("takeoff criteria manual", "other criteria")):
            self.assertIsNone(device_takeoff_package_contract(changed, named_deliverables(changed)))
        self.assertIsNone(device_takeoff_package_contract(source, ["output/submission.zip", "/x/output/submission.zip"]))

    def test_missing_and_invalid_csv_cannot_be_accepted(self):
        files = package()
        del files["bom.csv"]
        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir()
            Path(root, "output", "submission.zip").write_bytes(archive(files))
            agent = ReplyAgent(LocalSession(root, instruction()))
            result = asyncio.run(agent.run())
            self.assertEqual(agent.attempts, 3)
            self.assertIn("bom.csv: required file missing", result)
            self.assertIn("Unverified agent summary", result)
            files["bom.csv"] = b"wrong,header\n"
            Path(root, "output", "submission.zip").write_bytes(archive(files))
            result = asyncio.run(ReplyAgent(LocalSession(root, instruction())).run())
            self.assertIn("bom.csv: CSV headers differ", result)
            self.assertIn("Unverified agent summary", result)

    def test_repair_is_rechecked_before_final_answer(self):
        good = package()
        incomplete = dict(good)
        del incomplete["basis.md"]

        class RepairAgent(ReplyAgent):
            async def complete(self, *args, **kwargs):
                reply = await super().complete(*args, **kwargs)
                if self.attempts == 2:
                    Path(self.session.workdir, "output", "submission.zip").write_bytes(archive(good))
                return reply

        with tempfile.TemporaryDirectory() as root:
            Path(root, "output").mkdir()
            Path(root, "output", "submission.zip").write_bytes(archive(incomplete))
            agent = RepairAgent(LocalSession(root, instruction()))
            self.assertEqual(asyncio.run(agent.run()), "The result is ready.")
            self.assertEqual(agent.attempts, 2)


if __name__ == "__main__":
    unittest.main()
