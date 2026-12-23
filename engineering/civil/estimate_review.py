"""Reconcile caller-transcribed estimate quantities and price schedule choices."""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP, localcontext
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _decimal(value: object, label: str, *, positive: bool = False) -> Decimal:
    value = number(value, label, allow_zero=not positive)
    if value > 1e12:
        raise InputError(f"{label} exceeds the supported range")
    return Decimal(str(value))


def review_estimate(data: object) -> dict[str, Any]:
    with localcontext() as context:
        context.prec = 800
        return _review_estimate(data)


def _review_estimate(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "extension_rounding", "rows", "bond"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["basis_evidence"], "basis_evidence")
    extension_rounding = text(data["extension_rounding"], "extension_rounding")
    if extension_rounding not in {"cent", "dollar"}:
        raise InputError("extension_rounding must be cent or dollar")
    quantum = Decimal("0.01") if extension_rounding == "cent" else Decimal("1")
    rows = sequence(data["rows"], "rows")
    if not 1 <= len(rows) <= 1000:
        raise InputError("rows must contain 1 to 1000 entries")
    results = []
    seen = set()
    for i, raw in enumerate(rows):
        label = f"rows[{i}]"
        row = mapping(raw, label)
        fields = {"id", "unit", "original_quantity", "original_unit_price", "original_amount",
                  "planned_quantity", "quantity_rounding", "price_mode", "scheduled_unit_price",
                  "plan_evidence", "price_evidence"}
        check_keys(row, fields - {"scheduled_unit_price"}, fields, label)
        ident = text(row["id"], f"{label}.id")
        if ident.casefold() in seen:
            raise InputError(f"{label}.id must be unique")
        seen.add(ident.casefold())
        unit = text(row["unit"], f"{label}.unit")
        old_qty = None if row["original_quantity"] is None else _decimal(row["original_quantity"], f"{label}.original_quantity")
        old_rate = None if row["original_unit_price"] is None else _decimal(row["original_unit_price"], f"{label}.original_unit_price")
        old_amount = None if row["original_amount"] is None else _decimal(row["original_amount"], f"{label}.original_amount")
        proposed = None if row["planned_quantity"] is None else _decimal(row["planned_quantity"], f"{label}.planned_quantity")
        if (old_qty is None) != (old_amount is None):
            raise InputError(f"{label}: existing rows need both original quantity and amount")
        rounding = text(row["quantity_rounding"], f"{label}.quantity_rounding")
        if rounding not in {"none", "ceil_ft"} or (rounding == "ceil_ft" and unit not in {"ft", "LF"}):
            raise InputError(f"{label}: quantity_rounding must be none or ceil_ft for unit ft or LF")
        if proposed is not None and rounding == "ceil_ft":
            proposed = proposed.to_integral_value(rounding=ROUND_CEILING)
        qty = old_qty if proposed is None else proposed
        mode = text(row["price_mode"], f"{label}.price_mode")
        if mode not in {"unit_rate", "actual", "unmatched"}:
            raise InputError(f"{label}.price_mode must be unit_rate, actual or unmatched")
        rate = (None if row.get("scheduled_unit_price") is None
                else _decimal(row["scheduled_unit_price"], f"{label}.scheduled_unit_price"))
        if mode != "unit_rate" and rate is not None:
            raise InputError(f"{label}: scheduled_unit_price is allowed only for unit_rate")
        plan_source = text(row["plan_evidence"], f"{label}.plan_evidence")
        price_source = text(row["price_evidence"], f"{label}.price_evidence")
        amount = ((qty * rate).quantize(quantum, rounding=ROUND_HALF_UP)
                  if mode == "unit_rate" and qty is not None and rate is not None
                  else old_amount if mode != "unit_rate" else None)
        unresolved = qty is None or amount is None
        results.append({
            "id": ident, "unit": unit, "original_quantity": None if old_qty is None else str(old_qty),
            "reconciled_quantity": None if qty is None else str(qty),
            "original_unit_price": None if old_rate is None else str(old_rate),
            "scheduled_unit_price": None if rate is None else str(rate),
            "original_amount": None if old_amount is None else str(old_amount),
            "reconciled_amount": None if amount is None else str(amount),
            "amount_change": None if amount is None else str(amount - (old_amount or Decimal(0))),
            "price_mode": mode, "schedule_flag": mode == "unmatched", "unresolved": unresolved,
            "plan_evidence": plan_source, "price_evidence": price_source,
        })
    unresolved_row_ids = [row["id"] for row in results if row["unresolved"]]
    missing_unit_rate_row_ids = [
        row["id"] for row in results if row["price_mode"] == "unit_rate" and row["scheduled_unit_price"] is None
    ]
    known_amounts = [
        Decimal(row["reconciled_amount"])
        for row in results if row["reconciled_amount"] is not None
    ]
    known_subtotal = sum(known_amounts, Decimal(0)) if known_amounts else None
    subtotal = None if unresolved_row_ids else known_subtotal
    bond_result = None
    missing_bond_inputs: list[str] = []
    if data["bond"] is not None:
        bond = mapping(data["bond"], "bond")
        fields = {"other_sections_total", "multiplier", "rounding_increment", "rounding", "evidence"}
        check_keys(bond, {"evidence"}, fields, "bond")
        missing_bond_inputs = [f"bond.{key}" for key in sorted(fields - {"evidence"}) if bond.get(key) is None]
        other = (_decimal(bond["other_sections_total"], "bond.other_sections_total")
                 if bond.get("other_sections_total") is not None else None)
        multiplier = (_decimal(bond["multiplier"], "bond.multiplier", positive=True)
                      if bond.get("multiplier") is not None else None)
        increment = (_decimal(bond["rounding_increment"], "bond.rounding_increment", positive=True)
                     if bond.get("rounding_increment") is not None else None)
        method = text(bond["rounding"], "bond.rounding") if bond.get("rounding") is not None else None
        if method is not None and method not in {"up", "nearest"}:
            raise InputError("bond.rounding must be up or nearest")
        bond_evidence = text(bond["evidence"], "bond.evidence")
        raw_bond = ((subtotal + other) * multiplier
                    if subtotal is not None and other is not None and multiplier is not None else None)
        rounded = ((raw_bond / increment).to_integral_value(
            rounding=ROUND_CEILING if method == "up" else ROUND_HALF_UP) * increment
            if raw_bond is not None and increment is not None and method is not None else None)
        bond_result = {"unrounded": None if raw_bond is None else str(raw_bond),
                       "rounded": None if rounded is None else str(rounded), "evidence": bond_evidence}
    return {
        "status": "incomplete" if unresolved_row_ids or missing_bond_inputs else "partial",
        "basis_evidence": evidence, "extension_rounding": extension_rounding, "rows": results,
        "unresolved_row_ids": unresolved_row_ids,
        "missing_unit_rate_row_ids": missing_unit_rate_row_ids,
        "missing_bond_inputs": missing_bond_inputs,
        "known_amounts_subtotal": None if known_subtotal is None else str(known_subtotal),
        "reconciled_subtotal": None if subtotal is None else str(subtotal), "bond": bond_result,
        "limitations": "Uses caller-transcribed quantities, pricing matches and evidence. It does not "
        "read drawings or schedules, find omitted items, verify quantities or prices, or establish that "
        "the submitted row list is complete. Actual and unmatched schedule items retain the carried "
        "amount; a new item without an applicable price remains unresolved. The known-amounts subtotal "
        "excludes unresolved amounts and is not a complete estimate or bond basis. Monetary values are "
        "decimal strings and unit-rate line amounts are rounded half-up using the supplied increment.",
    }
