"""Cost an explicitly supplied installation inventory with one conductor quantity break."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _decimal(value: object, label: str, *, allow_zero: bool = True) -> Decimal:
    number(value, label, allow_zero=allow_zero)
    return Decimal(str(value))


def calculate_cable_cost(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"evidence", "inventory_complete", "quantity_break_ft", "conductor_discount_fraction", "lines"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["evidence"], "evidence")
    complete = data["inventory_complete"]
    if not isinstance(complete, bool):
        raise InputError("inventory_complete must be a boolean")
    threshold = _decimal(data["quantity_break_ft"], "quantity_break_ft", allow_zero=False)
    discount = _decimal(data["conductor_discount_fraction"], "conductor_discount_fraction")
    if discount > 1:
        raise InputError("conductor_discount_fraction must not exceed 1")
    lines = sequence(data["lines"], "lines")
    if not lines or len(lines) > 10000:
        raise InputError("lines must contain between 1 and 10000 entries")
    parsed = []
    conductor_length = Decimal(0)
    seen = set()
    for index, raw in enumerate(lines):
        label = f"lines[{index}]"
        line = mapping(raw, label)
        fields = {"id", "category", "quantity", "material_usd_per_unit", "labor_usd_per_unit", "evidence"}
        check_keys(line, fields, fields, label)
        ident = text(line["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another line")
        seen.add(ident)
        category = text(line["category"], f"{label}.category")
        if category not in ("conductor", "termination", "raceway"):
            raise InputError(f"{label}.category must be conductor, termination, or raceway")
        quantity = _decimal(line["quantity"], f"{label}.quantity")
        material = _decimal(line["material_usd_per_unit"], f"{label}.material_usd_per_unit")
        labor = _decimal(line["labor_usd_per_unit"], f"{label}.labor_usd_per_unit")
        if category == "conductor":
            conductor_length += quantity
        parsed.append((ident, category, quantity, material, labor, text(line["evidence"], f"{label}.evidence")))
    # A partial inventory can already prove a threshold was reached, but cannot
    # determine a complete project total.
    break_status = "applies" if conductor_length >= threshold else "not_reached" if complete else "inconclusive"
    multiplier = Decimal(1) - discount if break_status == "applies" else Decimal(1)
    output = []
    material_total = Decimal(0)
    labor_total = Decimal(0)
    for ident, category, quantity, material, labor, source in parsed:
        factor = multiplier if category == "conductor" else Decimal(1)
        material_cost = quantity * material * factor
        labor_cost = quantity * labor * factor
        material_total += material_cost
        labor_total += labor_cost
        output.append({
            "id": ident, "category": category, "evidence": source,
            "material_usd": str(material_cost), "labor_usd": str(labor_cost),
            "installed_usd": str(material_cost + labor_cost),
        })
    return {
        "status": "partial", "evidence": evidence, "inputs": dict(data),
        "conductor_length_ft": str(conductor_length), "quantity_break": break_status,
        "lines": output,
        "listed_material_usd": str(material_total),
        "listed_labor_usd": str(labor_total),
        "listed_installed_usd": str(material_total + labor_total),
        "complete_project_total": complete and break_status != "inconclusive",
        "limitations": (
            "Arithmetic ledger only; quantities and prices must be extracted and verified "
            "independently. Conductor quantities must include all phase, neutral and grounding "
            "feet. Raceway quantities must reflect actual scope; termination quantities must "
            "match the vendor's pricing unit. A partial inventory does not establish project cost "
            "or a global minimum. When the break is inconclusive, listed totals are undiscounted "
            "and provisional."
        ),
    }
