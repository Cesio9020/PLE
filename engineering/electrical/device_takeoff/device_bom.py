"""Price explicitly supplied device assemblies and compute carton purchases."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _integer(value: object, label: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= 1_000_000_000:
        raise InputError(f"{label} must be an integer from {minimum} to 1000000000")
    return value


def _decimal(value: object, label: str) -> Decimal:
    result = Decimal(str(number(value, label, allow_zero=True)))
    if result > 1_000_000_000:
        raise InputError(f"{label} exceeds the supported range")
    return result


def calculate_device_bom(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {"evidence", "spare_fraction", "spare_evidence", "items", "assemblies"}
    check_keys(data, fields - {"spare_fraction", "spare_evidence"}, fields, "input")
    evidence = text(data["evidence"], "evidence")
    missing_inputs = [key for key in ("spare_fraction", "spare_evidence") if data.get(key) is None]
    spare = _decimal(data["spare_fraction"], "spare_fraction") if data.get("spare_fraction") is not None else None
    if spare is not None and spare > 1:
        raise InputError("spare_fraction must not exceed 1")
    spare_evidence = (text(data["spare_evidence"], "spare_evidence")
                      if data.get("spare_evidence") is not None else None)
    raw_items = sequence(data["items"], "items")
    if not raw_items or len(raw_items) > 10000:
        raise InputError("items must contain between 1 and 10000 entries")
    items: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(raw_items):
        label = f"items[{index}]"
        item = mapping(raw, label)
        item_fields = {"line_item", "description", "unit", "carton", "price_evidence", "bands"}
        check_keys(item, item_fields - {"carton"}, item_fields | {"capabilities", "capability_evidence"}, label)
        ident = text(item["line_item"], f"{label}.line_item")
        if ident in items:
            raise InputError(f"{label}.line_item duplicates another item")
        if item.get("carton") is None:
            missing_inputs.append(f"{label}.carton")
        raw_bands = sequence(item["bands"], f"{label}.bands")
        if not raw_bands or len(raw_bands) > 100:
            raise InputError(f"{label}.bands must contain between 1 and 100 entries")
        bands = []
        expected_min = 1
        for band_index, raw_band in enumerate(raw_bands):
            band_label = f"{label}.bands[{band_index}]"
            band = mapping(raw_band, band_label)
            bf = {"minimum", "maximum", "unit_price"}
            check_keys(band, bf - {"unit_price"}, bf, band_label)
            minimum = _integer(band["minimum"], f"{band_label}.minimum")
            maximum = band["maximum"]
            if maximum is not None:
                maximum = _integer(maximum, f"{band_label}.maximum")
            if minimum != expected_min or (maximum is not None and maximum < minimum):
                raise InputError(f"{band_label} must continue the preceding quantity band without gaps or overlaps")
            if (maximum is None) != (band_index == len(raw_bands) - 1):
                raise InputError(f"{label}.bands must end with exactly one unbounded band")
            price = (_decimal(band["unit_price"], f"{band_label}.unit_price")
                     if band.get("unit_price") is not None else None)
            if price is None:
                missing_inputs.append(f"{band_label}.unit_price")
            elif price != price.quantize(Decimal("0.01")):
                raise InputError(f"{band_label}.unit_price must be in whole cents")
            bands.append({"minimum": minimum, "maximum": maximum, "unit_price": price})
            if maximum is not None:
                expected_min = maximum + 1
        items[ident] = {
            "description": text(item["description"], f"{label}.description"),
            "unit": text(item["unit"], f"{label}.unit"),
            "carton": _integer(item["carton"], f"{label}.carton") if item.get("carton") is not None else None,
            "price_evidence": text(item["price_evidence"], f"{label}.price_evidence"),
            "bands": bands,
        }
        if "capabilities" in item or "capability_evidence" in item:
            from engineering.electrical.device_takeoff.assembly_review import _tokens

            items[ident]["capabilities"] = (
                sorted(_tokens(item["capabilities"], f"{label}.capabilities", allow_empty=True))
                if item.get("capabilities") is not None else None
            )
            items[ident]["capability_evidence"] = (
                text(item["capability_evidence"], f"{label}.capability_evidence")
                if item.get("capability_evidence") is not None else None
            )

    raw_assemblies = sequence(data["assemblies"], "assemblies")
    if not raw_assemblies or len(raw_assemblies) > 10000:
        raise InputError("assemblies must contain between 1 and 10000 entries")
    requirements: dict[str, int] = defaultdict(int)
    attribution = []
    assembly_reviews = []
    seen_pairs: set[tuple[str, str]] = set()
    for index, raw in enumerate(raw_assemblies):
        label = f"assemblies[{index}]"
        assembly = mapping(raw, label)
        af = {"type_mark", "condition", "device_count", "evidence", "items"}
        check_keys(assembly, af, af | {"review"}, label)
        mark = text(assembly["type_mark"], f"{label}.type_mark")
        condition = text(assembly["condition"], f"{label}.condition")
        if mark == "(PURCHASE)" or condition == "(STOCK)":
            raise InputError(f"{label} uses a reserved purchase-row identifier")
        pair = (mark, condition)
        if pair in seen_pairs:
            raise InputError(f"{label} duplicates a type-mark and condition pair")
        seen_pairs.add(pair)
        count = _integer(assembly["device_count"], f"{label}.device_count")
        source = text(assembly["evidence"], f"{label}.evidence")
        parts = sequence(assembly["items"], f"{label}.items")
        if not parts or len(parts) > 10000:
            raise InputError(f"{label}.items must contain between 1 and 10000 entries")
        seen_parts = set()
        review_items = []
        for part_index, raw_part in enumerate(parts):
            part_label = f"{label}.items[{part_index}]"
            part = mapping(raw_part, part_label)
            pf = {"line_item", "per_device"}
            check_keys(part, pf, pf, part_label)
            ident = text(part["line_item"], f"{part_label}.line_item")
            if ident not in items:
                raise InputError(f"{part_label}.line_item is not in the supplied price inventory")
            if ident in seen_parts:
                raise InputError(f"{part_label}.line_item duplicates another assembly item")
            seen_parts.add(ident)
            quantity = count * _integer(part["per_device"], f"{part_label}.per_device")
            requirements[ident] += quantity
            if requirements[ident] > 1_000_000_000:
                raise InputError(f"required quantity for {ident!r} exceeds the supported range")
            attribution.append({"line_item": ident, "type_mark": mark, "condition": condition,
                                "quantity": quantity, "assembly_evidence": source})
            if "review" in assembly:
                review_items.append({
                    "line_item": ident, "per_device": part["per_device"],
                    "capabilities": items[ident].get("capabilities"),
                    "evidence": items[ident].get("capability_evidence"),
                })
        if "review" in assembly:
            from engineering.electrical.device_takeoff.assembly_review import review_device_assembly

            review = mapping(assembly["review"], f"{label}.review")
            check_keys(review, set(), {"requirements", "forbidden"}, f"{label}.review")
            assembly_reviews.append(review_device_assembly({
                "type_mark": mark, "condition": condition, "evidence": source,
                "items": review_items, "requirements": review.get("requirements"), "forbidden": review.get("forbidden"),
            }))

    rates: dict[str, Decimal | None] = {}
    details = []
    spare_ratio = spare.as_integer_ratio() if spare is not None and spare_evidence is not None else None
    for ident, quantity in requirements.items():
        item = items[ident]
        band = next(b for b in item["bands"] if b["minimum"] <= quantity and
                    (b["maximum"] is None or quantity <= b["maximum"]))
        rates[ident] = band["unit_price"]
        purchased = None
        if spare_ratio is not None and item["carton"] is not None:
            spare_numerator, spare_denominator = spare_ratio
            required_with_spare = quantity * (spare_denominator + spare_numerator)
            carton_denominator = spare_denominator * item["carton"]
            cartons = (required_with_spare + carton_denominator - 1) // carton_denominator
            purchased = cartons * item["carton"]
        details.append({
            "line_item": ident, "required_quantity": quantity, "carton": item["carton"],
            "purchase_quantity": purchased, "band_minimum": band["minimum"],
            "band_maximum": band["maximum"], "unit_price": f"{rates[ident]:.2f}" if rates[ident] is not None else None,
            "price_evidence": item["price_evidence"],
        })

    def row(ident: str, mark: str, condition: str, quantity: int | None) -> dict[str, Any]:
        item = items[ident]
        rate = rates[ident]
        return {
            "line_item": ident, "description": item["description"], "for_type_mark": mark,
            "condition": condition, "quantity": quantity, "unit": item["unit"],
            "unit_price": f"{rate:.2f}" if rate is not None else None,
            "extended_price": f"{rate * quantity:.2f}" if rate is not None and quantity is not None else None,
        }

    attribution_rows = [row(part["line_item"], part["type_mark"], part["condition"], part["quantity"])
                        for part in attribution]
    purchase_rows = [row(detail["line_item"], "(PURCHASE)", "(STOCK)", detail["purchase_quantity"])
                     for detail in details]
    known_basket = sum((Decimal(part["extended_price"]) for part in attribution_rows
                        if part["extended_price"] is not None), Decimal(0))
    known_purchase = sum((Decimal(part["extended_price"]) for part in purchase_rows
                          if part["extended_price"] is not None), Decimal(0))
    basket = known_basket if all(part["extended_price"] is not None for part in attribution_rows) else None
    purchase_total = known_purchase if all(part["extended_price"] is not None for part in purchase_rows) else None
    review_issues = sum(
        sum(check["comparison"] == "not_demonstrated" for check in (review["requirements"] or []))
        + sum(check["comparison"] == "present" for check in (review["forbidden"] or []))
        for review in assembly_reviews
    )
    review_unknowns = sum(
        (1 if review["requirements"] is None else sum(
            check["comparison"] in {"not_evaluated_missing_inputs", "inconclusive_missing_inputs"}
            for check in review["requirements"]))
        + (1 if review["forbidden"] is None else sum(
            check["comparison"] in {"not_evaluated_missing_inputs", "inconclusive_missing_inputs"}
            for check in review["forbidden"]))
        for review in assembly_reviews
    )
    reviews_with_missing_inputs = sum(bool(review["missing_inputs"]) for review in assembly_reviews)
    return {
        "status": "partial", "evidence": evidence, "spare_fraction": str(spare) if spare is not None else None,
        "missing_inputs": missing_inputs,
        "spare_evidence": spare_evidence, "assembly_requirements": attribution,
        "item_totals": details, "bom_rows": attribution_rows + purchase_rows,
        "basket_total_usd": f"{basket:.2f}" if basket is not None else None,
        "purchase_total_usd": f"{purchase_total:.2f}" if purchase_total is not None else None,
        "known_basket_total_usd": f"{known_basket:.2f}", "known_purchase_total_usd": f"{known_purchase:.2f}",
        "assembly_reviews": assembly_reviews,
        "assembly_review_summary": {
            "reviewed_pairs": len(assembly_reviews), "total_pairs": len(raw_assemblies),
            "issues": review_issues, "inconclusive_checks": review_unknowns,
            "reviews_with_missing_inputs": reviews_with_missing_inputs,
            "comparison": ("issues_found" if review_issues else
                           "not_reviewed" if not assembly_reviews else
                           "inconclusive_missing_inputs" if review_unknowns or reviews_with_missing_inputs else
                           "partially_reviewed" if len(assembly_reviews) < len(raw_assemblies) else
                           "selected_requirements_matched_unverified"),
        },
        "limitations": (
            "Arithmetic only: device counts, condition assignments, assembly selections, item "
            "multiplicities, applicable spare rules, source evidence and price bands are supplied "
            "by the caller and not verified. The same spare fraction is applied to every listed "
            "item, including any labour item. Known subtotals omit rows with unknown prices or purchase quantities. "
            "Optional assembly reviews compare only supplied "
            "capability tags and selected requirements; missing tags are not proof of failure. "
            "No drawing takeoff, catalogue applicability, code "
            "compliance, completeness or minimum-cost selection is established."
        ),
    }
