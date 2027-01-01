"""Find spreadsheet formulas and values that need a second look."""

from __future__ import annotations

import io
import re
from typing import Any

from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter

from engineering.common.self_check.quantities import UNITS, unit_of

MAX_CELLS = 200_000
SHOWN = 6
TOTAL = re.compile(r"^\s*(?:grand |sub[- ]?)?total\b|^\s*sum\b", re.I)
MEASURE = re.compile(r"^\s*[-+]?[\d,]*\.?\d+\s*([a-z°][a-z0-9°/]*)\s*$", re.I)
# "#N/A" is omitted because engineering schedules use it deliberately.
WORKBOOK_ERRORS = frozenset({"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#NUM!", "#NULL!"})


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _listed(cells: list[str]) -> str:
    return ", ".join(cells[:SHOWN]) + (f" and {len(cells) - SHOWN} more" if len(cells) > SHOWN else "")


def _populated_bounds(sheet: Any) -> tuple[int, int]:
    """Return true populated (max_row, max_col), ignoring empty full-column/full-row style dimensions."""
    raw_cells = getattr(sheet, "_cells", None)
    if isinstance(raw_cells, dict):
        max_r, max_c = 0, 0
        for (r, c), cell in raw_cells.items():
            if cell.value is not None:
                if r > max_r:
                    max_r = r
                if c > max_c:
                    max_c = c
        return max_r, max_c
    return int(sheet.max_row or 0), int(sheet.max_column or 0)


def workbook_issues(name: str, payload: bytes) -> list[str]:
    """Return likely mistakes in one .xlsx deliverable, each with example cells."""
    formulas = load_workbook(io.BytesIO(payload))
    values = load_workbook(io.BytesIO(payload), data_only=True)
    issues: list[str] = []
    bounds = {sheet.title: _populated_bounds(sheet) for sheet in formulas.worksheets}
    if sum(r * c for r, c in bounds.values()) > MAX_CELLS:
        return []
    unsaved: list[str] = []
    for sheet in formulas.worksheets:
        max_r, max_c = bounds[sheet.title]
        if max_r == 0 or max_c == 0:
            continue
        results = values[sheet.title]
        where = f"{name}, sheet {sheet.title!r}"
        errors, typed, different, textual, mixed, totals = [], [], [], [], [], []
        for column in range(1, max_c + 1):
            letter = get_column_letter(column)
            cells = [sheet.cell(row, column).value for row in range(1, max_r + 1)]
            result_cells = [results.cell(row, column) for row in range(1, max_r + 1)]
            shown = [cell.value for cell in result_cells]
            is_formula = [isinstance(cell, str) and cell.startswith("=") for cell in cells]
            errors += [
                f"{letter}{row} ({value})"
                for row, value in enumerate(shown, 1)
                if isinstance(value, str) and value.strip() in WORKBOOK_ERRORS
            ]
            unsaved += [
                f"{sheet.title}!{letter}{row}"
                for row, (made, rcell) in enumerate(zip(is_formula, result_cells), 1)
                if made and rcell.value is None and rcell.data_type != "str"
            ]
            for index in range(1, len(cells) - 1):
                above, here, below = cells[index - 1:index + 2]
                if not (is_formula[index - 1] and is_formula[index + 1]):
                    continue
                expected = Translator(above, f"{letter}{index}").translate_formula(f"{letter}{index + 2}")
                if expected != below:
                    continue  # the neighbours do not follow one pattern
                if _is_number(here):
                    typed.append(f"{letter}{index + 1}")
                elif is_formula[index] and here != Translator(above, f"{letter}{index}").translate_formula(f"{letter}{index + 1}"):
                    different.append(f"{letter}{index + 1}")
            numbers = sum(_is_number(value) for value in shown)
            as_text = [f"{letter}{row}" for row, value in enumerate(shown, 1)
                       if isinstance(value, str) and re.fullmatch(r"\s*[-+]?[\d,]*\.?\d+\s*", value)]
            # A column of mostly text numbers is normally item numbers.
            if len(as_text) < numbers:
                textual += as_text
            kinds: dict[str, set[str]] = {}
            for value in shown:
                match = MEASURE.match(value) if isinstance(value, str) else None
                unit = unit_of(match.group(1)) if match else ""
                if unit:
                    kinds.setdefault(UNITS[unit][0], set()).add(unit)
            filled = sum(value is not None for value in shown[1:])
            measures = sum(isinstance(value, str) and bool(MEASURE.match(value)) for value in shown)
            if measures < 3 or measures < 0.8 * filled:
                kinds = {}  # a list of different properties, not a column of one quantity
            mixed += [f"column {letter} ({', '.join(sorted(units))})" for units in kinds.values() if len(units) > 1]
        for row in range(2, max_r + 1):
            label = next((sheet.cell(row, column).value for column in range(1, max_c + 1)
                          if isinstance(sheet.cell(row, column).value, str)), None)
            if not label or label.startswith("=") or not TOTAL.match(label):
                continue
            for column in range(1, max_c + 1):
                stated = sheet.cell(row, column).value
                if not _is_number(stated):
                    continue
                block, at = [], row - 1
                while at >= 1 and _is_number(results.cell(at, column).value):
                    block.append(results.cell(at, column).value)
                    at -= 1
                if len(block) < 2:
                    continue
                size = max(abs(stated), 1e-9)
                # A grand total over a block that includes its own subtotals is twice the items.
                if all(abs(stated - total) > max(0.005 * size, 0.51 if float(stated).is_integer() else 0.0051)
                       for total in (sum(block), sum(block) / 2)):
                    totals.append(f"{get_column_letter(column)}{row} says {stated:g}, the numbers above add to {sum(block):g}")
        for found, text in (
            (errors, "spreadsheet formula error values"),
            (typed, "typed numbers inside a column of formulas"),
            (different, "formulas that do not follow the pattern of the rows around them"),
            (textual, "numbers stored as text, which sums and graders skip"),
            (mixed, "different units in one column"),
            (totals, "typed totals that do not match"),
        ):
            if found:
                issues.append(f"{where}: {text}: {_listed(found)}")
    if unsaved:
        issues.append(
            f"{name}: {len(unsaved)} formulas have no saved result, so other programs read them as empty ({_listed(unsaved)}). "
            "Recalculate and save, for example with LibreOffice: soffice --headless --convert-to xlsx --outdir <new folder> <file>, "
            "then check the values"
        )
    return issues
