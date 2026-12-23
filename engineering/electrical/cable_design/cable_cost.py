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
    optional = {"inventory_complete", "quantity_break_ft", "conductor_discount_fraction"}
    check_keys(data, keys - optional, keys, "input")
    evidence = text(data["evidence"], "evidence")
    missing_inputs = [key for key in ("inventory_complete", "quantity_break_ft", "conductor_discount_fraction")
                      if data.get(key) is None]
    complete = data.get("inventory_complete")
    if complete is not None and not isinstance(complete, bool):
        raise InputError("inventory_complete must be a boolean")
    threshold = (_decimal(data["quantity_break_ft"], "quantity_break_ft", allow_zero=False)
                 if data.get("quantity_break_ft") is not None else None)
    discount = (_decimal(data["conductor_discount_fraction"], "conductor_discount_fraction")
                if data.get("conductor_discount_fraction") is not None else None)
    if discount is not None and discount > 1:
        raise InputError("conductor_discount_fraction must not exceed 1")
    lines = sequence(data["lines"], "lines")
    if not lines or len(lines) > 10000:
        raise InputError("lines must contain between 1 and 10000 entries")
    parsed = []
    known_conductor_length = Decimal(0)
    conductor_quantities_complete = True
    seen = set()
    for index, raw in enumerate(lines):
        label = f"lines[{index}]"
        line = mapping(raw, label)
        fields = {"id", "category", "quantity", "material_usd_per_unit", "labor_usd_per_unit", "evidence"}
        numeric_fields = {"quantity", "material_usd_per_unit", "labor_usd_per_unit"}
        check_keys(line, fields - numeric_fields, fields, label)
        ident = text(line["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another line")
        seen.add(ident)
        category = text(line["category"], f"{label}.category")
        if category not in ("conductor", "termination", "raceway"):
            raise InputError(f"{label}.category must be conductor, termination, or raceway")
        missing = [key for key in ("quantity", "material_usd_per_unit", "labor_usd_per_unit")
                   if line.get(key) is None]
        missing_inputs.extend(f"{label}.{key}" for key in missing)
        quantity = _decimal(line["quantity"], f"{label}.quantity") if line.get("quantity") is not None else None
        material = (_decimal(line["material_usd_per_unit"], f"{label}.material_usd_per_unit")
                    if line.get("material_usd_per_unit") is not None else None)
        labor = (_decimal(line["labor_usd_per_unit"], f"{label}.labor_usd_per_unit")
                 if line.get("labor_usd_per_unit") is not None else None)
        if category == "conductor":
            if quantity is None:
                conductor_quantities_complete = False
            else:
                known_conductor_length += quantity
        parsed.append((ident, category, quantity, material, labor, text(line["evidence"], f"{label}.evidence"), missing))
    # A partial inventory can already prove a threshold was reached, but cannot
    # determine a complete project total.
    break_status = ("applies" if threshold is not None and known_conductor_length >= threshold else
                    "not_reached" if threshold is not None and complete is True and conductor_quantities_complete
                    else "inconclusive")
    provisional = break_status == "inconclusive" and threshold is not None and conductor_quantities_complete
    multiplier = (Decimal(1) - discount if break_status == "applies" and discount is not None else
                  Decimal(1) if break_status == "not_reached" or provisional or discount == 0 else None)
    output = []
    material_costs = []
    labor_costs = []
    for ident, category, quantity, material, labor, source, missing in parsed:
        factor = multiplier if category == "conductor" else Decimal(1)
        material_cost = (quantity * material * factor
                         if quantity is not None and material is not None and factor is not None else None)
        labor_cost = (quantity * labor * factor
                      if quantity is not None and labor is not None and factor is not None else None)
        material_costs.append(material_cost)
        labor_costs.append(labor_cost)
        installed = material_cost + labor_cost if material_cost is not None and labor_cost is not None else None
        output.append({
            "id": ident, "category": category, "evidence": source, "missing_inputs": missing,
            "material_usd": str(material_cost) if material_cost is not None else None,
            "labor_usd": str(labor_cost) if labor_cost is not None else None,
            "installed_usd": str(installed) if installed is not None else None,
        })
    known_material = sum((cost for cost in material_costs if cost is not None), Decimal(0))
    known_labor = sum((cost for cost in labor_costs if cost is not None), Decimal(0))
    material_total = known_material if all(cost is not None for cost in material_costs) else None
    labor_total = known_labor if all(cost is not None for cost in labor_costs) else None
    installed_total = material_total + labor_total if material_total is not None and labor_total is not None else None
    return {
        "status": "partial", "missing_inputs": missing_inputs, "evidence": evidence, "inputs": dict(data),
        "known_conductor_length_ft": str(known_conductor_length),
        "conductor_length_ft": str(known_conductor_length) if conductor_quantities_complete else None,
        "quantity_break": break_status,
        "lines": output,
        "available_listed_material_usd": str(known_material), "available_listed_labor_usd": str(known_labor),
        "listed_material_usd": str(material_total) if material_total is not None else None,
        "listed_labor_usd": str(labor_total) if labor_total is not None else None,
        "listed_installed_usd": str(installed_total) if installed_total is not None else None,
        "listed_cost_status": ("incomplete" if installed_total is None else
                               "provisional_undiscounted" if provisional else "calculated"),
        "complete_project_total": complete is True and not missing_inputs and break_status != "inconclusive",
        "limitations": (
            "Arithmetic ledger only; quantities and prices must be extracted and verified "
            "independently. Conductor quantities must include all phase, neutral and grounding "
            "feet. Raceway quantities must reflect actual scope; termination quantities must "
            "match the vendor's pricing unit. A partial inventory does not establish project cost "
            "or a global minimum. When a known listed length is below the break but inventory "
            "completeness is uncertain, listed totals are undiscounted and provisional. "
            "Available subtotals omit uncalculated costs and can themselves be provisional."
        ),
    }
