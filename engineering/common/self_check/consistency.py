"""Compare values between deliverables, sources and the agent's list of required rows."""

from __future__ import annotations

from collections import Counter
from difflib import get_close_matches
from itertools import product
import json
import math
from pathlib import PurePosixPath
import re
from typing import Any

from engineering.common.self_check.calculations import check_calculations, follows_from
from engineering.common.self_check.documents import Document
from engineering.common.self_check.quantities import decimals, label, measure

SHOWN = 8
MAX_REQUIRED = 20_000
NUMBER = re.compile(r"(?<![\w.,/:#-])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w:]|[.,/-]\d)")
PROSE = {".docx", ".md", ".pdf", ".txt"}


def number_index(texts: list[str]) -> set[str]:
    """Return the distinct numbers in some texts, without thousands separators."""
    return {match.group().replace(",", "").lstrip("+") for text in texts for match in NUMBER.finditer(text)}


def _table_column_sums(document: Document) -> set[str]:
    """Return non-summary column sums of numeric columns in `document.tables`."""
    sums: set[str] = set()
    summary_re = re.compile(r"^\s*(?:(?:sub|grand)[\s_-]*)?totals?\s*$|^\s*sum\s*$|^\s*overall\s*$", re.I)
    for table in document.tables:
        if len(table.rows) < 2:
            continue
        summary_rows = {
            r_idx for r_idx, row in enumerate(table.rows)
            if any(
                idx < len(row) and row[idx] not in (None, "") and summary_re.match(str(row[idx]))
                for idx in range(min(2, len(row)))
            )
        }
        for c_idx in range(min(len(table.header), 60)):
            nums: list[float] = []
            non_num = 0
            for r_idx, row in enumerate(table.rows):
                if r_idx in summary_rows or c_idx >= len(row) or row[c_idx] in (None, ""):
                    continue
                found = measure(row[c_idx])
                if found is not None:
                    nums.append(found[0])
                else:
                    non_num += 1
            if len(nums) >= 2 and len(nums) >= 4 * non_num:
                total = sum(nums)
                if math.isfinite(total) and abs(total) < 1e15:
                    sums.add(f"{abs(total):.6f}".rstrip("0").rstrip(".") or "0")
    return sums


def report_numbers(documents: list[Document], known: set[str]) -> list[str]:
    """Recalculate the arithmetic in reports and return numbers that nothing explains.

    A number is explained by a project file, another deliverable, arithmetic shown in the
    report, or a simple relation to numbers in the same sentence.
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
                extra = (number_index([other.text]) | _table_column_sums(other)) - known
                if extra:
                    known |= extra
                    values.clear()
        confirmed, wrong = check_calculations(document.text)
        if wrong:
            issues.append(f"{document.name}: arithmetic that does not work out: " + "; ".join(wrong[:SHOWN])
                          + (f"; and {len(wrong) - SHOWN} more" if len(wrong) > SHOWN else ""))
        explained = set(confirmed)
        open_items: dict[str, str] = {}
        for sentence in re.split(r"(?<=[.;!?])\s+(?=[A-Z(])|\n", document.text):
            beside = [match.group().replace(",", "").lstrip("+-") for match in NUMBER.finditer(sentence)]
            for text in beside:
                digits = text.replace(".", "").lstrip("0")
                if len(digits) < 3 or ("." not in text and 1900 <= int(text) <= 2100) or text in explained:
                    continue
                if f"{float(text):.{decimals(text)}f}" in rounded(decimals(text)):
                    continue
                if follows_from(text, [item for item in beside if item != text and item not in open_items]):
                    explained.add(text)
                    open_items.pop(text, None)
                else:
                    at = sentence.replace(",", "").find(text)
                    around = " ".join(sentence.replace(",", "")[max(0, at - 45):at + len(text) + 25].split())
                    open_items.setdefault(text, around)
        if open_items:
            shown = [f"{text} (\"{around}\")" for text, around in open_items.items()]
            issues.append(
                f"{document.name}: {len(shown)} numbers are in no project file, no other deliverable and no arithmetic shown. "
                "Recheck where each comes from: " + "; ".join(shown[:12])
                + (f"; and {len(shown) - 12} more" if len(shown) > 12 else "")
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
        entry_name = f"required rows entry {number}"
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
            issues.append(f"{entry_name} cannot be used: {type(exc).__name__}: {exc}")
            continue
        base = PurePosixPath(name).name.lower()
        document = next((entry for entry in documents if PurePosixPath(entry.name).name.lower() == base), None)
        if document is None:
            issues.append(f"{entry_name}: {name} is not among the finished files")
            continue
        sheet = item.get("sheet")
        tables = [table for table in document.tables if sheet is None or label(table.place) == label(sheet)]
        fitting = [table for table in tables if {label(column) for column in columns} <= {label(head) for head in table.header}]
        if not fitting:
            issues.append(
                f"{entry_name}: {name}" + (f", sheet {sheet!r}," if sheet else "") + f" has no table with the columns {', '.join(columns)}"
                + (f"; it has {', '.join(filter(None, tables[0].header[:20]))}" if tables else "")
            )
            continue
        actual: Counter[tuple[str, ...]] = Counter()
        for table in fitting:
            heads = [label(head) for head in table.header]
            at = [heads.index(label(column)) for column in columns]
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
    number = measure(value) if not isinstance(value, str) or re.fullmatch(r"\s*[-+]?[\d.]+\s*", value) else None
    return f"{number[0]:g}" if number is not None else " ".join(str(value).split()).casefold()


def checklist_issues(text: str) -> list[str]:
    """Return requirements in the agent's checklist that are still open."""
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")] for line in text.splitlines()
        if line.lstrip().startswith("|") and not re.fullmatch(r"[\s|:-]+", line)
    ]
    if len(rows) < 2:
        return ["the requirements checklist has no table rows"] if text.strip() else []
    header = [label(cell) for cell in rows[0]]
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
