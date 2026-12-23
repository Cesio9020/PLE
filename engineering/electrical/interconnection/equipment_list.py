"""Compare documented installed equipment with selected workbook listings."""

from __future__ import annotations

from datetime import date
import io
from typing import Any
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from engineering.common.validation import InputError, check_keys, mapping, sequence, text


def _date(value: object, label: str) -> date:
    value = text(value, label)
    try:
        result = date.fromisoformat(value)
    except ValueError as exc:
        raise InputError(f"{label} must be a YYYY-MM-DD date") from exc
    if result.isoformat() != value:
        raise InputError(f"{label} must be a YYYY-MM-DD date")
    return result


def _identity(data: object, label: str, *, prior: bool = False) -> dict[str, str]:
    item = mapping(data, label)
    keys = {"manufacturer", "model", "evidence"}
    if not prior:
        keys |= {"site", "component"}
    check_keys(item, keys, keys, label)
    return {key: text(item[key], f"{label}.{key}") for key in sorted(keys)}


def _key(item: dict[str, str]) -> tuple[str, str]:
    return item["manufacturer"].casefold(), item["model"].casefold()


def _column(value: object, label: str) -> int:
    column = text(value, label)
    try:
        index = column_index_from_string(column)
    except ValueError as exc:
        raise InputError(f"{label} must be an Excel column letter") from exc
    if index > 16384:
        raise InputError(f"{label} exceeds the XLSX column limit")
    return index


def check_equipment_list(data: object, workbook_bytes: bytes) -> dict[str, Any]:
    """Compare model identities without deciding eligibility or approval."""
    data = mapping(data, "input")
    keys = {
        "xlsx_path", "edition", "edition_effective_date", "review_date",
        "current_edition_confirmed", "edition_evidence", "catalog_complete",
        "catalog_evidence", "ranges", "components",
    }
    optional = {"current_edition_confirmed", "catalog_complete"}
    check_keys(data, keys - optional, keys, "input")
    path = text(data["xlsx_path"], "xlsx_path")
    edition = text(data["edition"], "edition")
    effective = _date(data["edition_effective_date"], "edition_effective_date")
    review = _date(data["review_date"], "review_date")
    if effective > review:
        raise InputError("edition_effective_date must not be after review_date")
    current = data.get("current_edition_confirmed")
    complete = data.get("catalog_complete")
    if (current is not None and not isinstance(current, bool)) or (
        complete is not None and not isinstance(complete, bool)
    ):
        raise InputError("current_edition_confirmed and catalog_complete must be booleans or null")
    missing_inputs = [name for name in sorted(optional) if data.get(name) is None]
    edition_evidence = text(data["edition_evidence"], "edition_evidence")
    catalog_evidence = text(data["catalog_evidence"], "catalog_evidence")

    selections = sequence(data["ranges"], "ranges")
    if not selections:
        raise InputError("ranges must contain at least one selected range")
    raw_components = sequence(data["components"], "components")
    if not raw_components:
        raise InputError("components must contain at least one installed component")
    components = []
    seen_components: set[tuple[str, str]] = set()
    for index, raw in enumerate(raw_components):
        label = f"components[{index}]"
        component = mapping(raw, label)
        required = {"site", "component", "manufacturer", "model", "evidence"}
        check_keys(component, required, required | {"previous"}, label)
        installed = _identity({k: component[k] for k in required}, label)
        identifier = (installed["site"].casefold(), installed["component"].casefold())
        if identifier in seen_components:
            raise InputError(f"{label} duplicates a site and component")
        seen_components.add(identifier)
        previous = _identity(component["previous"], f"{label}.previous", prior=True) if "previous" in component else None
        components.append((installed, previous))

    try:
        workbook = load_workbook(io.BytesIO(workbook_bytes), read_only=True, data_only=False)
    except (BadZipFile, KeyError, ValueError, ParseError) as exc:
        raise InputError(f"could not read XLSX workbook: {exc}") from exc
    catalog: dict[tuple[str, str], list[dict[str, object]]] = {}
    selected_rows: set[tuple[str, int]] = set()
    range_reports = []
    try:
        for index, raw in enumerate(selections):
            label = f"ranges[{index}]"
            selection = mapping(raw, label)
            fields = {"sheet_name", "manufacturer_column", "model_column", "first_data_row", "last_data_row"}
            check_keys(selection, fields, fields, label)
            sheet_name = text(selection["sheet_name"], f"{label}.sheet_name")
            if sheet_name not in workbook.sheetnames:
                raise InputError(f"worksheet {sheet_name!r} not found")
            manufacturer_col = _column(selection["manufacturer_column"], f"{label}.manufacturer_column")
            model_col = _column(selection["model_column"], f"{label}.model_column")
            if manufacturer_col == model_col:
                raise InputError(f"{label} manufacturer and model columns must differ")
            rows = []
            for field in ("first_data_row", "last_data_row"):
                value = selection[field]
                if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1_048_576:
                    raise InputError(f"{label}.{field} must be a valid positive XLSX row number")
                rows.append(value)
            first, last = rows
            if first > last or last - first + 1 > 100_000:
                raise InputError(f"{label} must contain at most 100000 increasing rows")
            if len(selected_rows) + last - first + 1 > 100_000:
                raise InputError("all ranges together must contain at most 100000 rows")
            sheet = workbook[sheet_name]
            if sheet.max_row is not None and last > sheet.max_row:
                raise InputError(f"{label}.last_data_row exceeds the worksheet's reported row count")
            low, high = sorted((manufacturer_col, model_col))
            if (last - first + 1) * (high - low + 1) > 1_000_000:
                raise InputError(f"{label} spans too many worksheet cells")
            count = 0
            for row_number, cells in enumerate(
                sheet.iter_rows(min_row=first, max_row=last, min_col=low, max_col=high), first
            ):
                if (sheet_name, row_number) in selected_rows:
                    raise InputError(f"{label} overlaps an earlier range at row {row_number}")
                selected_rows.add((sheet_name, row_number))
                manufacturer_cell = cells[manufacturer_col - low]
                model_cell = cells[model_col - low]
                if manufacturer_cell.data_type == "f" or model_cell.data_type == "f":
                    raise InputError(f"{label} row {row_number} contains a formula")
                manufacturer = text(manufacturer_cell.value, f"{label} row {row_number} manufacturer")
                model = text(model_cell.value, f"{label} row {row_number} model")
                key = (manufacturer.casefold(), model.casefold())
                catalog.setdefault(key, []).append({
                    "sheet_name": sheet_name,
                    "manufacturer_cell": f"{get_column_letter(manufacturer_col)}{row_number}",
                    "model_cell": f"{get_column_letter(model_col)}{row_number}",
                    "manufacturer": manufacturer,
                    "model": model,
                })
                count += 1
            if count != last - first + 1:
                raise InputError(f"{label} did not provide every selected row")
            range_reports.append({
                "sheet_name": sheet_name,
                "manufacturer_column": get_column_letter(manufacturer_col),
                "model_column": get_column_letter(model_col),
                "first_data_row": first,
                "last_data_row": last,
            })
    finally:
        workbook.close()

    results = []
    for installed, previous in components:
        matches = catalog.get(_key(installed), [])
        if not current:
            outcome = "inconclusive"
        elif matches:
            outcome = "model_found"
        elif complete:
            outcome = "model_not_found"
        else:
            outcome = "inconclusive"
        results.append({
            "installed": installed,
            "previous": previous,
            "identity_changed": None if previous is None else _key(installed) != _key(previous),
            "model_comparison": outcome,
            "matching_rows": matches,
        })
    return {
        "status": "partial",
        "xlsx_path": path,
        "edition": edition,
        "edition_effective_date": effective.isoformat(),
        "review_date": review.isoformat(),
        "current_edition_confirmed": current,
        "edition_evidence": edition_evidence,
        "catalog_complete": complete,
        "catalog_evidence": catalog_evidence,
        "missing_inputs": missing_inputs,
        "ranges": range_reports,
        "components": results,
        "limitations": (
            "Exact manufacturer/model comparison after trimming and case folding only. "
            "The selected ranges, source evidence, current edition, and installed inventory "
            "are caller-supplied and not independently verified. Firmware, protective-device "
            "coverage, certification conditions, waiver eligibility, and permission to operate "
            "are not determined."
        ),
    }
