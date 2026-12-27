"""Compare values between deliverables, sources and the agent's list of required rows."""

from __future__ import annotations

from collections import Counter
from difflib import get_close_matches
from itertools import combinations, product
import json
from pathlib import PurePosixPath
import re
from typing import Any

from engineering.common.self_check.documents import Document, Table

SHOWN = 8
MAX_REQUIRED = 20_000
NUMBER = re.compile(r"(?<![\w.,/:#-])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w:]|[.,/-]\d)")
FREE_TEXT = re.compile(r"note|remark|comment|description|source|evidence|reference|status|basis|title", re.I)
PROSE = {".docx", ".md", ".pdf", ".txt"}


def _label(value: Any) -> str:
    return " ".join(re.sub(r"[^a-z0-9%]+", " ", str(value).lower()).split())


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.fullmatch(r"\s*[$€£]?\s*([-+]?[\d,]*\.?\d+)\s*(?:[a-z%°\"'][\w%°/.\"']*)?\s*", str(value), re.I)
    return float(match.group(1).replace(",", "")) if match and re.search(r"\d", match.group(1)) else None


def _decimals(value: Any) -> int:
    match = re.search(r"\.(\d+)", str(value))
    return len(match.group(1)) if match else 0


def _same(first: Any, second: Any) -> bool:
    a, b = _number(first), _number(second)
    if a is None or b is None:
        return _label(first) == _label(second)
    places = min(_decimals(first), _decimals(second))
    return abs(a - b) <= 0.501 * 10 ** -places + 1e-9 * abs(a)


def _records(table: Table, headers: list[str]) -> dict[tuple[str, ...], list[Any]] | None:
    """Index a table by some of its columns, or return None if they do not identify its rows."""
    labels = [_label(item) for item in table.header]
    at = [labels.index(header) for header in headers]
    result: dict[tuple[str, ...], list[Any]] = {}
    for row in table.rows:
        key = tuple(_label(row[index]) if index < len(row) and row[index] is not None else "" for index in at)
        if not all(key):
            continue
        if key in result:
            return None
        result[key] = row
    return result or None


def conflicting_values(documents: list[Document], sources: list[Document] | None = None) -> list[str]:
    """Return values that differ between tables describing the same items.

    Compares the documents with each other, or with `sources` when given.
    """
    def tables_of(items: list[Document], limit: int) -> list[tuple[str, Table]]:
        return [(item.name, table) for item in items for table in item.tables if len(table.rows) <= 5000][:limit]

    own = tables_of(documents, 120)
    pairs = combinations(own, 2) if sources is None else product(own, tables_of(sources, 300))
    issues = []
    for (first_name, first), (second_name, second) in pairs:
        labels = [_label(item) for item in first.header]
        others = [_label(item) for item in second.header]
        shared = [item for item in labels if item and labels.count(item) == 1 and others.count(item) == 1]
        if len(shared) < 2:
            continue
        named = []
        for item in shared:
            index = labels.index(item)
            cells = [row[index] for row in first.rows if index < len(row) and row[index] not in (None, "")]
            if cells and not FREE_TEXT.search(item) and sum(_number(cell) is None for cell in cells) >= 0.8 * len(cells):
                named.append(item)
        # One naming column if it is enough, otherwise all of them together.
        for keys in [*([item] for item in named), named if len(named) > 1 else []]:
            if not keys:
                continue
            left, right = _records(first, keys), _records(second, keys)
            if not left or not right:
                continue
            common = [key for key in left if key in right]
            if len(common) < 2:
                break
            found = []
            for item in shared:
                if item in keys or FREE_TEXT.search(item):
                    continue
                a, b = labels.index(item), others.index(item)
                for key in common:
                    one = left[key][a] if a < len(left[key]) else None
                    two = right[key][b] if b < len(right[key]) else None
                    if one in (None, "") or two in (None, "") or max(len(str(one)), len(str(two))) > 30 or _same(one, two):
                        continue
                    # In a two-column list, wording and dates differ for good reasons; numbers should not.
                    if min(len(labels), len(others)) < 3 and (_number(one) is None or _number(two) is None):
                        continue
                    found.append(f"{' / '.join(key)}, {first.header[a]}: {one} and {two}")
            if found:
                issues.append(
                    f"{first_name} ({first.place}) and {second_name} ({second.place}) disagree: " + "; ".join(found[:SHOWN])
                    + (f"; and {len(found) - SHOWN} more" if len(found) > SHOWN else "")
                )
            break
    return issues[:12]


def number_index(texts: list[str]) -> set[str]:
    """Return the distinct numbers in some texts, without thousands separators."""
    return {match.group().replace(",", "").lstrip("+") for text in texts for match in NUMBER.finditer(text)}


def untraced_numbers(documents: list[Document], known: set[str]) -> list[str]:
    """Return report numbers that appear in no project file and no other deliverable.

    Many are results the agent calculated, so this is a list to recheck, not a list of errors.
    """
    issues = []
    values: dict[int, set[str]] = {}

    def rounded(places: int) -> set[str]:
        if places not in values:
            values[places] = {f"{abs(float(item)):.{places}f}" for item in known if len(item) < 18}
        return values[places]

    for document in documents:
        if PurePosixPath(document.name).suffix.lower() not in PROSE:
            continue
        for other in documents:
            if other is not document:
                extra = number_index([other.text]) - known
                if extra:
                    known |= extra
                    values.clear()
        found: list[str] = []
        repeated = Counter(match.group().replace(",", "") for match in NUMBER.finditer(document.text))
        for match in NUMBER.finditer(document.text):
            text = match.group().replace(",", "").lstrip("+-")
            digits = text.replace(".", "").lstrip("0")
            if len(digits) < 3 or ("." not in text and 1900 <= int(text) <= 2100):
                continue
            if f"{float(text):.{_decimals(text)}f}" in rounded(_decimals(text)):
                continue
            around = " ".join(document.text[max(0, match.start() - 45):match.end() + 25].split())
            entry = f"{match.group()} (\"{around}\")"
            if not any(item.startswith(f"{match.group()} ") for item in found):
                found.append(entry + (f" x{repeated[text]}" if repeated[text] > 1 else ""))
        if found:
            issues.append(
                f"{document.name}: {len(found)} numbers are in no project file and no other deliverable. Recheck that each is a "
                "correct calculation and not a misreading: " + "; ".join(found[:12])
                + (f"; and {len(found) - 12} more" if len(found) > 12 else "")
            )
    return issues


def required_row_issues(required: Any, documents: list[Document]) -> list[str]:
    """Compare tables with the rows the agent listed as required.

    `required` is a list of {"file", "sheet" (optional), "columns", and "rows" or "combinations"}.
    """
    if not isinstance(required, list):
        return ["the list of required rows must be a JSON list"]
    issues = []
    for number, item in enumerate(required[:50], 1):
        label = f"required rows entry {number}"
        try:
            name, columns = str(item["file"]), [str(value) for value in item["columns"]]
            if not columns or ("rows" in item) == ("combinations" in item):
                raise ValueError("give columns, and either rows or combinations")
            if "rows" in item:
                wanted = [tuple(row) if isinstance(row, list) else (row,) for row in item["rows"]]
            else:
                size = 1
                for choices in item["combinations"]:
                    size *= len(choices)
                if size > MAX_REQUIRED:
                    raise ValueError(f"more than {MAX_REQUIRED} combinations")
                wanted = list(product(*item["combinations"]))
            if any(len(row) != len(columns) for row in wanted):
                raise ValueError("each row needs one value for each column")
        except (KeyError, TypeError, ValueError) as exc:
            issues.append(f"{label} cannot be used: {type(exc).__name__}: {exc}")
            continue
        base = PurePosixPath(name).name.lower()
        document = next((entry for entry in documents if PurePosixPath(entry.name).name.lower() == base), None)
        if document is None:
            issues.append(f"{label}: {name} is not among the finished files")
            continue
        sheet = item.get("sheet")
        tables = [table for table in document.tables if sheet is None or _label(table.place) == _label(sheet)]
        fitting = [table for table in tables if {_label(column) for column in columns} <= {_label(head) for head in table.header}]
        if not fitting:
            issues.append(
                f"{label}: {name}" + (f", sheet {sheet!r}," if sheet else "") + f" has no table with the columns {', '.join(columns)}"
                + (f"; it has {', '.join(filter(None, tables[0].header[:20]))}" if tables else "")
            )
            continue
        actual: Counter[tuple[str, ...]] = Counter()
        for table in fitting:
            heads = [_label(head) for head in table.header]
            at = [heads.index(_label(column)) for column in columns]
            for row in table.rows:
                values = [row[index] if index < len(row) else None for index in at]
                if all(value not in (None, "") for value in values):
                    actual[tuple(_key(value) for value in values)] += 1
        keys = {tuple(_key(value) for value in row): row for row in wanted}
        missing = [row for key, row in keys.items() if key not in actual]
        extra = [key for key in actual if key not in keys]
        repeated = [key for key, count in actual.items() if count > 1 and key in keys]
        shown = f"{name} ({fitting[0].place})"
        if missing:
            issues.append(f"{shown}: {len(missing)} of {len(keys)} required rows are missing, such as "
                          + "; ".join(" / ".join(map(str, row)) for row in missing[:SHOWN]))
            for index, column in enumerate(columns):
                names = {str(row[index]) for row in keys.values()}
                present = {key[index] for key in actual}
                absent = [value for value in sorted(names) if _key(value) not in present]
                near = []
                for value in absent:
                    match = get_close_matches(_key(value), sorted(present - {_key(other) for other in names}), 1, 0.6)
                    if match:
                        near.append(f"{value} may be written as {match[0]}")
                if near:
                    issues.append(f"{shown}, column {column}: names differ from the source: {'; '.join(near[:SHOWN])}")
        if extra and item.get("exact", True):
            issues.append(f"{shown}: {len(extra)} rows are not on the required list, such as "
                          + "; ".join(" / ".join(key) for key in extra[:SHOWN]))
        if repeated:
            issues.append(f"{shown}: rows given more than once: " + "; ".join(" / ".join(key) for key in repeated[:SHOWN]))
    return issues


def _key(value: Any) -> str:
    """Normalize a row key without hiding a different spelling."""
    number = _number(value) if not isinstance(value, str) or re.fullmatch(r"\s*[-+]?[\d.]+\s*", value) else None
    return f"{number:g}" if number is not None else " ".join(str(value).split()).casefold()


def checklist_issues(text: str) -> list[str]:
    """Return requirements in the agent's checklist that are still open."""
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")] for line in text.splitlines()
        if line.lstrip().startswith("|") and not re.fullmatch(r"[\s|:-]+", line)
    ]
    if len(rows) < 2:
        return ["the requirements checklist has no table rows"] if text.strip() else []
    header = [_label(cell) for cell in rows[0]]
    status = next((index for index, cell in enumerate(header) if "status" in cell), len(header) - 1)
    closed = re.compile(r"\b(?:done|met|complete[d]?|yes|ok|pass(?:ed)?|closed|verified|satisfied|n/?a|not applicable)\b|[✓✔✅☑]|\[x\]", re.I)
    unsettled = re.compile(r"\b(?:not (?:done|met|complete|verified|yet)|in ?complete|partial\w*|pending|open|to ?do|tbd|no)\b", re.I)
    pending = []
    for row in rows[1:]:
        state = row[status] if status < len(row) else ""
        if unsettled.search(state) or not closed.search(state):
            pending.append(f"{row[0]} {row[1][:90] if len(row) > 1 else ''} [{state or 'no status'}]")
    if not pending:
        return []
    return [
        f"{len(pending)} of {len(rows) - 1} checklist requirements are not marked as met: " + "; ".join(pending[:SHOWN])
        + (f"; and {len(pending) - SHOWN} more" if len(pending) > SHOWN else "")
    ]


def parse_required(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None
