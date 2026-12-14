"""Shared validation helpers for limited-scope civil engineering checks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math


class InputError(ValueError):
    """Raised when check inputs are invalid or outside the supported scope."""


def mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(
        isinstance(key, str) for key in value
    ):
        raise InputError(f"{label} must be a mapping with string keys")
    return value


def sequence(value: object, label: str) -> Sequence[object]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes, bytearray))
    ):
        raise InputError(f"{label} must be a list")
    return value


def check_keys(
    value: Mapping[str, object],
    required: set[str],
    allowed: set[str],
    label: str,
) -> None:
    missing = required - value.keys()
    extra = value.keys() - allowed
    if missing:
        raise InputError(f"{label} is missing: {', '.join(sorted(missing))}")
    if extra:
        raise InputError(f"{label} has unknown fields: {', '.join(sorted(extra))}")


def number(
    value: object, label: str, *, allow_zero: bool = False
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a number")
    try:
        numeric_value = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be finite") from exc
    if not math.isfinite(numeric_value) or (
        numeric_value < 0 if allow_zero else numeric_value <= 0
    ):
        condition = "non-negative" if allow_zero else "greater than zero"
        raise InputError(f"{label} must be finite and {condition}")
    return numeric_value


def signed_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite number")
    return result


def text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{label} must be a non-empty string")
    return value.strip()
