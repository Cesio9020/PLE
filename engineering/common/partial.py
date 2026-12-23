"""Helpers for reporting missing inputs without masking invalid values."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, TypedDict

from engineering.common.validation import number


class MissingInputRecord(TypedDict):
    path: str
    state: Literal["omitted", "null"]
    required_for: str


class MissingInputTracker:
    """Track unavailable inputs while leaving dependency decisions to callers."""

    def __init__(self) -> None:
        self._records: dict[str, MissingInputRecord] = {}

    def is_missing(
        self,
        source: Mapping[str, object],
        key: str,
        *,
        path: str,
        required_for: str,
    ) -> bool:
        if key in source and source[key] is not None:
            self._records.pop(path, None)
            return False
        self._records[path] = {
            "path": path,
            "state": "null" if key in source else "omitted",
            "required_for": required_for,
        }
        return True

    def optional_number(
        self,
        source: Mapping[str, object],
        key: str,
        *,
        path: str,
        required_for: str,
        allow_zero: bool = False,
    ) -> float | None:
        if self.is_missing(source, key, path=path, required_for=required_for):
            return None
        return number(source[key], path, allow_zero=allow_zero)

    @property
    def records(self) -> list[MissingInputRecord]:
        return [dict(self._records[path]) for path in sorted(self._records)]
