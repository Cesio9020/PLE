"""Apply a project's own sequence of cost additions to direct costs."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

MAX_ITEMS = 2000
MAX_STEPS = 50
DIRECT, SUBTOTAL = "direct", "subtotal"


def _amount(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InputError(f"{label} must be a finite number")
    return float(value)


def _tiers(value: object, label: str) -> list[tuple[float, float]]:
    """Return (upper bound, rate) pairs; only the last bound may be open."""
    tiers = []
    for index, raw in enumerate(sequence(value, label)):
        item = mapping(raw, f"{label}[{index}]")
        check_keys(item, {"up_to", "rate"}, {"up_to", "rate"}, f"{label}[{index}]")
        bound = math.inf if item["up_to"] is None else number(item["up_to"], f"{label}[{index}].up_to")
        if tiers and bound <= tiers[-1][0]:
            raise InputError(f"{label} bounds must increase, with null only for the last")
        tiers.append((bound, _amount(item["rate"], f"{label}[{index}].rate")))
    if not tiers:
        raise InputError(f"{label} must not be empty")
    return tiers


def _tiered(base: float, tiers: list[tuple[float, float]], method: str, label: str) -> float:
    if base < 0:
        raise InputError(f"{label}: tiers need a base that is not negative")
    if base > tiers[-1][0]:
        raise InputError(f"{label}: the base {base:g} is above the last tier")
    if method == "whole_amount":
        return base * next(rate for bound, rate in tiers if base <= bound)
    total, lower = 0.0, 0.0
    for bound, rate in tiers:
        total += max(0.0, min(base, bound) - lower) * rate
        lower = bound
    return total


def calculate_cost_buildup(data: object) -> dict[str, Any]:
    """Return each addition for every item and the project, in the order supplied.

    Every step names what it applies to, because applying a percentage to a different
    base or in a different order changes the total. There are no built-in rates.
    """
    data = mapping(data, "input")
    check_keys(data, {"items", "steps"}, {"items", "steps", "currency", "round_each_step_to", "evidence", "stated_totals"}, "input")
    places = data.get("round_each_step_to")
    if places is not None and (isinstance(places, bool) or not isinstance(places, int) or not 0 <= places <= 6):
        raise InputError("round_each_step_to must be an integer from 0 to 6, or omitted")

    def rounded(value: float) -> float:
        if places is None:
            return value
        return float(Decimal(repr(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))

    missing: list[str] = []

    def evidence(item: dict, label: str) -> str | None:
        if item.get("evidence") is None:
            missing.append(f"{label}.evidence")
            return None
        return text(item["evidence"], f"{label}.evidence")

    general_evidence = evidence(data, "input")
    items, categories = [], set()
    raw_items = sequence(data["items"], "items")
    if not 1 <= len(raw_items) <= MAX_ITEMS:
        raise InputError(f"items must contain 1 to {MAX_ITEMS} entries")
    for index, raw in enumerate(raw_items):
        label = f"items[{index}]"
        item = mapping(raw, label)
        check_keys(item, {"id", "amounts"}, {"id", "amounts", "evidence"}, label)
        name = text(item["id"], f"{label}.id")
        if any(name == other["id"] for other in items):
            raise InputError(f"{label}.id {name!r} is repeated")
        amounts = {
            text(key, f"{label}.amounts key"): _amount(value, f"{label}.amounts.{key}")
            for key, value in mapping(item["amounts"], f"{label}.amounts").items()
        }
        if not amounts:
            raise InputError(f"{label}.amounts must not be empty")
        categories |= set(amounts)
        items.append({"id": name, "amounts": amounts, "evidence": evidence(item, label)})
    if categories & {DIRECT, SUBTOTAL}:
        raise InputError("direct and subtotal are reserved and cannot name an amount")

    values = [{**item["amounts"], DIRECT: math.fsum(item["amounts"].values())} for item in items]
    known, steps = categories | {DIRECT, SUBTOTAL}, []
    raw_steps = sequence(data["steps"], "steps")
    if len(raw_steps) > MAX_STEPS:
        raise InputError(f"steps must contain at most {MAX_STEPS} entries")
    running = [value[DIRECT] for value in values]
    for index, raw in enumerate(raw_steps):
        label = f"steps[{index}]"
        step = mapping(raw, label)
        kinds = {"rate", "factor", "tiers", "amount"} & set(step)
        check_keys(step, {"name"}, {"name", "applies_to", "rate", "factor", "tiers", "tier_method", "amount", "evidence"}, label)
        name = text(step["name"], f"{label}.name")
        if name in known:
            raise InputError(f"{label}.name {name!r} is already used")
        if len(kinds) != 1:
            raise InputError(f"{label} needs exactly one of rate, factor, tiers or amount")
        kind = kinds.pop()
        base_names: list[str] = []
        if kind != "amount":
            base_names = [text(value, f"{label}.applies_to") for value in sequence(step.get("applies_to"), f"{label}.applies_to")]
            unknown = [value for value in base_names if value not in known]
            if not base_names or unknown or len(set(base_names)) != len(base_names):
                raise InputError(
                    f"{label}.applies_to must list different amounts or earlier steps, direct or subtotal"
                    + (f"; unknown: {', '.join(unknown)}" if unknown else "")
                )
            if (SUBTOTAL in base_names and len(base_names) > 1) or (DIRECT in base_names and set(base_names) & categories):
                raise InputError(f"{label}.applies_to would count an amount twice")
        elif "applies_to" in step:
            raise InputError(f"{label}: a fixed amount has no applies_to")
        bases = [
            before if base_names == [SUBTOTAL] else math.fsum(value.get(key, 0.0) for key in base_names)
            for value, before in zip(values, running)
        ]
        if kind == "rate":
            rate = _amount(step["rate"], f"{label}.rate")
            added, how = [base * rate for base in bases], f"{rate:g} x ({' + '.join(base_names)})"
        elif kind == "factor":
            factor = number(step["factor"], f"{label}.factor")
            added, how = [base * (factor - 1) for base in bases], f"({factor:g} - 1) x ({' + '.join(base_names)})"
        else:
            # Project-wide additions are shared out in proportion to each item's base.
            shares = bases if kind == "tiers" else running
            whole = math.fsum(shares)
            if whole <= 0:
                raise InputError(f"{label}: a project-wide addition needs a positive base to share out")
            if kind == "tiers":
                method = text(step.get("tier_method"), f"{label}.tier_method")
                if method not in ("progressive", "whole_amount"):
                    raise InputError(f"{label}.tier_method must be progressive or whole_amount")
                addition = _tiered(whole, _tiers(step["tiers"], f"{label}.tiers"), method, label)
                how = f"{method} tiers on the project's {' + '.join(base_names)}, shared in proportion"
            else:
                addition, how = _amount(step["amount"], f"{label}.amount"), "fixed project amount, shared in proportion"
            added = [addition * share / whole for share in shares]
        added = [rounded(value) for value in added]
        for value, extra in zip(values, added):
            value[name] = extra
        running = [before + extra for before, extra in zip(running, added)]
        known.add(name)
        steps.append({
            "name": name, "calculation": how, "base": math.fsum(bases) if kind != "amount" else None,
            "added": math.fsum(added), "subtotal": math.fsum(running), "evidence": evidence(step, label),
        })

    total = math.fsum(running)
    comparisons = []
    for name, stated in mapping(data.get("stated_totals", {}), "stated_totals").items():
        name, stated = text(name, "stated_totals key"), _amount(stated, f"stated_totals.{name}")
        found = {"project": total, **{step["name"]: step["added"] for step in steps},
                 **{item["id"]: value for item, value in zip(items, running)}}.get(name)
        if found is None:
            raise InputError(f"stated_totals.{name} is not project, an item or a step")
        base_tol = (
            0.51 if places == 0
            else (0.015 if (places is not None and places >= 2) or abs(found) < 5.0 else 0.51)
        )
        comparisons.append({
            "name": name, "stated": stated, "calculated": found, "difference": stated - found,
            "agrees": abs(stated - found) <= max(base_tol, 1e-6 * abs(found)),
        })
    return {
        "status": "partial", "currency": data.get("currency"), "evidence": general_evidence, "missing_evidence": missing,
        "direct": math.fsum(value[DIRECT] for value in values), "steps": steps, "total": total,
        "items": [
            {"id": item["id"], **{key: value[key] for key in value}, "total": final}
            for item, value, final in zip(items, values, running)
        ],
        "stated_total_checks": comparisons,
        "limitations": (
            "Arithmetic only. It does not establish that quantities, rates, order, bases, tiers or location factors are the "
            "ones the project requires, or that a cost is not already included in another."
        ),
    }
