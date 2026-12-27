"""Recalculate the arithmetic written out in reports."""

from __future__ import annotations

import math
import re

from engineering.common.self_check.quantities import UNITS, decimals, unit_of

TOLERANCE = 0.015  # shown inputs are rounded
FUNCTIONS = {"sqrt": math.sqrt, "√": math.sqrt, "log10": math.log10, "log": math.log10, "ln": math.log, "exp": math.exp}
TOKEN = re.compile(
    r"\s*(?:(?P<number>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)|(?P<name>log10|[A-Za-zµ°][A-Za-z0-9²³°/]*)"
    r"|(?P<sign>[-−–+*×·/÷^()\[\]{}%√π²³]))"
)
SIGNS = {"−": "-", "–": "-", "×": "*", "·": "*", "÷": "/", "[": "(", "{": "(", "]": ")", "}": ")"}
RESULT = re.compile(r"\s*[$€£]?\s*([-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(%|[A-Za-z][\w/²³]*)?")
# Ratios between a result and its shown inputs that a unit change explains.
_RATIOS = (
    12, 144, 1728, 9, 27, 43560, 1000, 1e6, 100, 1e4, 60, 3600, 3.6, 3.28084, 10.7639, 25.4, 304.8, 4.44822, 6.89476, 47.8803,
    14.5939, 7.48052, 448.831, 62.4, 9.81, 32.2, 500, 8.33, 3412, 3.412, 0.7457,
)
CONVERSIONS = [*_RATIOS, *(1 / ratio for ratio in _RATIOS)]


class _Unreadable(ValueError):
    pass


class _Mixed(ValueError):
    """Two units of one kind, such as feet and inches, in one calculation."""


def _tokens(text: str) -> list[str]:
    """Split arithmetic into numbers, signs and functions, dropping units that follow a number."""
    result: list[str] = []
    units: dict[str, str] = {}
    at = 0
    while text[at:].strip():
        match = TOKEN.match(text, at)
        if not match:
            raise _Unreadable
        at = match.end()
        if match.group("number"):
            result.append(match.group("number").replace(",", ""))
        elif match.group("sign"):
            result.append(SIGNS.get(match.group("sign"), match.group("sign")))
        else:
            name = match.group("name").lower()
            after_number = bool(result) and (result[-1][-1].isdigit() or result[-1] in ")%")
            if name == "x" and after_number:
                result.append("*")
            elif name in FUNCTIONS or name == "pi":
                result.append(name)
            elif not (after_number and unit_of(name)):
                raise _Unreadable
            else:
                kind = UNITS[unit_of(name)][0]
                if units.setdefault(kind, unit_of(name)) != unit_of(name):
                    raise _Mixed
    return result


def _value(tokens: list[str]) -> float:
    """Evaluate tokens by the usual order of operations."""
    at = 0

    def peek() -> str:
        return tokens[at] if at < len(tokens) else ""

    def take() -> str:
        nonlocal at
        at += 1
        return tokens[at - 1]

    def total() -> float:
        value = product()
        while peek() in ("+", "-"):
            value = value + product() if take() == "+" else value - product()
        return value

    def product() -> float:
        value = signed()
        while peek() in ("*", "/") or peek() == "(" or peek() in FUNCTIONS or peek() in ("pi", "π"):
            if peek() == "/":
                take()
                value /= signed()
            else:
                if peek() == "*":
                    take()
                value *= signed()
        return value

    def signed() -> float:
        if peek() in ("-", "+"):
            return -signed() if take() == "-" else signed()
        return power()

    def power() -> float:
        value = atom()
        while peek() in ("^", "%", "²", "³"):
            sign = take()
            value = value ** signed() if sign == "^" else value / 100 if sign == "%" else value ** (2 if sign == "²" else 3)
        return value

    def atom() -> float:
        token = take() if peek() else ""
        if token == "(":
            value = total()
            if not peek() or take() != ")":
                raise _Unreadable
            return value
        if token in ("pi", "π"):
            return math.pi
        if token in FUNCTIONS:
            return FUNCTIONS[token](atom())
        try:
            return float(token)
        except ValueError:
            raise _Unreadable from None

    value = total()
    if at != len(tokens) or not math.isfinite(value):
        raise _Unreadable
    return value


def _written(text: str) -> tuple[float, str] | None:
    """Return the value and wording of the longest calculation at the end of some text."""
    starts = [match.start() for match in re.finditer(r"(?<![\w.,])(?:[\d(\[{√π]|sqrt|log|ln|exp|pi)", text)]
    for start in starts[:40]:
        try:
            tokens = _tokens(text[start:])
            if sum(token[0].isdigit() for token in tokens) < 2 or not any(token in "+-*/^" for token in tokens[1:]):
                return None
            return _value(tokens), " ".join(text[start:].split())
        except _Mixed:
            return None
        except (_Unreadable, ValueError, ZeroDivisionError, OverflowError, IndexError):
            continue
    return None


def check_calculations(text: str) -> tuple[set[str], list[str]]:
    """Return results that follow from the arithmetic shown, and descriptions of those that do not.

    Only complete arithmetic such as `2 x (3 + 4) = 14` is read. A difference that a
    unit conversion would explain is left out.
    """
    confirmed: set[str] = set()
    wrong: list[str] = []
    for line in text.splitlines():
        parts = re.split(r"[=≈]", line[:4000])
        for left, right in zip(parts, parts[1:]):
            result = RESULT.match(right)
            if not result or re.match(r"\s*[-+*×x/÷^(]", right[result.end():]):
                continue  # the right side is itself a calculation
            calculation = _written(left[-400:])
            if calculation is None:
                continue
            value, shown = calculation
            stated = float(result.group(1).replace(",", "").replace("−", "-"))
            if result.group(2) == "%" and "%" not in shown:
                value *= 100
            room = max(0.51 * 10 ** -decimals(result.group(1)), TOLERANCE * abs(value))
            if abs(value - stated) <= room:
                confirmed.add(result.group(1).replace(",", "").lstrip("-−"))
            elif value and stated and not any(abs(value / stated / ratio - 1) < 0.02 for ratio in CONVERSIONS):
                wrong.append(f"{shown} = {result.group(1)}, but it works out to {value:.6g}")
    return confirmed, list(dict.fromkeys(wrong))


def follows_from(value: str, others: list[str]) -> bool:
    """Return whether a number is a sum, difference, product or ratio of two numbers beside it."""
    target, room = float(value), 0.51 * 10 ** -decimals(value)
    numbers = [float(other) for other in others[:14]]
    for index, a in enumerate(numbers):
        for b in numbers[index + 1:]:
            made = [a + b, abs(a - b), a * b, *([a / b] if b else []), *([b / a] if a else [])]
            if any(abs(item - target) <= room for item in made):
                return True
    return False
