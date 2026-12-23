"""Tests for shared partial-input tracking."""

import unittest

from engineering.common.partial import MissingInputTracker
from engineering.common.validation import InputError


class MissingInputTrackerTests(unittest.TestCase):
    def test_records_omitted_and_null_but_not_explicit_zero(self) -> None:
        tracker = MissingInputTracker()
        source = {"null_value": None, "zero": 0}

        self.assertIsNone(tracker.optional_number(
            source, "omitted", path="request.omitted", required_for="total",
        ))
        self.assertIsNone(tracker.optional_number(
            source, "null_value", path="request.null_value", required_for="total",
        ))
        self.assertEqual(tracker.optional_number(
            source, "zero", path="request.zero", required_for="total", allow_zero=True,
        ), 0)
        self.assertEqual(tracker.records, [
            {"path": "request.null_value", "state": "null", "required_for": "total"},
            {"path": "request.omitted", "state": "omitted", "required_for": "total"},
        ])

    def test_invalid_present_value_is_rejected_not_recorded_as_missing(self) -> None:
        tracker = MissingInputTracker()
        with self.assertRaisesRegex(InputError, "must be finite and non-negative"):
            tracker.optional_number(
                {"value": -1}, "value", path="value", required_for="total", allow_zero=True,
            )
        self.assertEqual(tracker.records, [])


if __name__ == "__main__":
    unittest.main()
