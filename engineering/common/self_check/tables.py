"""Match tables by what they contain, and find values and rows that disagree."""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations, product
import math
from pathlib import PurePosixPath
import re
from typing import Any, Iterable, NamedTuple

from engineering.common.self_check.documents import LIST_HEADER, Document, Table
from engineering.common.self_check.quantities import UNITS, decimals, heading, item_key, measure, same_quantity

SHOWN = 8
MAX_ROWS = 5000
FREE_TEXT = re.compile(r"note|remark|comment|description|source|evidence|reference|status|basis|title|\bdate\b", re.I)
GENERIC = frozenset({"mark", "item", "number", "name", "code", "label", "element", "member", "component"})
COUNTERS = frozenset({"item", "number", "mark", "row", "line", "sheet", "page", "#"})  # headings of row numbers
NUMBERED = re.compile(r"^(.*?)(\d+)$")


def _names(keys: Iterable[str]) -> bool:
    """Return whether most of some keys are names rather than plain row numbers."""
    keys = list(keys)
    return sum(any(character.isalpha() for character in key) for key in keys) >= 0.5 * len(keys)


class Column(NamedTuple):
    name: str
    words: frozenset[str]
    unit: str
    cells: list[Any]
    keys: list[str]
    distinct: frozenset[str]
    numeric: bool
    free: bool


class Grid(NamedTuple):
    name: str  # "file (sheet)"
    columns: list[Column]
    rows: int


def _grid(name: str, table: Table) -> Grid | None:
    rows = [row for row in table.rows[:MAX_ROWS] if any(cell not in (None, "") for cell in row)]
    if len(rows) < 2 or len(table.rows) > MAX_ROWS:
        return None
    columns = []
    for index, title in enumerate(table.header[:60]):
        cells = [row[index] if index < len(row) else None for row in rows]
        filled = [cell for cell in cells if cell not in (None, "")]
        if not title or not filled:
            continue
        words, unit = heading(title)
        keys = [item_key(cell) if cell not in (None, "") else "" for cell in cells]
        columns.append(Column(
            title, words, unit, cells, keys, frozenset(filter(None, keys)),
            sum(measure(cell) is not None for cell in filled) >= 0.8 * len(filled),
            bool(FREE_TEXT.search(title)) or sum(len(str(cell)) > 40 for cell in filled) > 0.5 * len(filled),
        ))
    return Grid(f"{name} ({table.place})", columns, len(rows)) if len(columns) >= 2 else None


def _turned(table: Table) -> Table | None:
    """Return a small table with its rows and columns exchanged."""
    if not 2 <= len(table.rows) <= 40 or not 3 <= len(table.header) <= 40:
        return None
    width = len(table.header)
    header = [table.header[0], *(str(row[0]) if row and row[0] is not None else "" for row in table.rows)]
    rows = [[table.header[at], *(row[at] if at < len(row) else None for row in table.rows)] for at in range(1, width)]
    return Table(table.place, header, rows)


def grids(documents: Iterable[Document], limit: int) -> list[Grid]:
    found = []
    for document in documents:
        for table in document.tables:
            grid = _grid(document.name, table)
            if grid:
                found.append(grid)
            if len(found) >= limit:
                return found
    return found


def _turned_grids(documents: Iterable[Document], limit: int) -> list[Grid]:
    turned = (
        _grid(document.name, other) for document in documents for table in document.tables if (other := _turned(table))
    )
    return [grid for _, grid in zip(range(limit), filter(None, turned))]


def _index(grid: Grid, columns: list[Column]) -> dict[tuple[str, ...], int] | None:
    """Return each row's position by its names, or None if they repeat."""
    result: dict[tuple[str, ...], int] = {}
    for row in range(grid.rows):
        key = tuple(column.keys[row] for column in columns)
        if not all(key):
            continue
        if key in result:
            return None
        result[key] = row
    return result or None


def _naming_columns(first: Grid, second: Grid) -> list[tuple[Column, Column]]:
    """Pair the columns that hold the same names, whatever their headings."""
    pairs = []
    for one in first.columns:
        for two in second.columns:
            if one.free or two.free or one.numeric != two.numeric:
                continue
            if not one.numeric and not (_names(one.distinct) and _names(two.distinct)):
                continue
            shared = len(one.distinct & two.distinct)
            if not one.numeric and not _names(one.distinct & two.distinct):
                continue
            smaller = min(len(one.distinct), len(two.distinct))
            # Numbers such as levels or stations count as names only under the same heading.
            if shared >= (1 if one.words == two.words else 2) and shared >= (0.8 if one.numeric else 0.5) * smaller and (
                not one.numeric or (one.words and one.words == two.words)
            ):
                pairs.append((one.numeric, -(one.words == two.words), -shared, len(pairs), one, two))
    pairs.sort(key=lambda item: item[:4])
    chosen: list[tuple[Column, Column]] = []
    for *_, one, two in pairs:
        if all(one is not a and two is not b for a, b in chosen):
            chosen.append((one, two))
    return chosen


def _aligned(first: Grid, second: Grid) -> tuple[list[tuple[Column, Column]], list[tuple[str, int, int]]] | None:
    """Return the naming columns used and the rows that name the same item."""
    pairs = _naming_columns(first, second)
    if not pairs or pairs[0][0].numeric:
        return None
    options = (
        [[pair] for pair in pairs if not pair[0].numeric]
        + [
            list(combo)
            for size in range(2, min(len(pairs), 4) + 1)
            for combo in combinations(pairs, size)
            if not combo[0][0].numeric
        ]
        + [pairs[:size] for size in range(5, len(pairs) + 1)]
    )
    for used in options:
        left, right = _index(first, [one for one, _ in used]), _index(second, [two for _, two in used])
        if left and right:
            rows = [
                (" / ".join(str(one.cells[at]) for one, _ in used), at, right[key]) for key, at in left.items() if key in right
            ]
            if len(rows) >= 2:
                return used, rows
    return None


def _one_word_apart(first: str, second: str) -> bool:
    """Return whether two file names differ in one word, such as CALC_NORTH and CALC_SOUTH."""
    one, two = (re.findall(r"[a-z0-9]+", PurePosixPath(name.rsplit(" (", 1)[0]).stem.lower()) for name in (first, second))
    return len(one) == len(two) >= 2 and sum(a != b for a, b in zip(one, two)) == 1


def _disagreements(first: Grid, second: Grid, same_form: bool = False) -> str:
    aligned = _aligned(first, second)
    if not aligned:
        return ""
    used, rows = aligned
    taken = {id(column) for pair in used for column in pair}
    options = []
    for one in first.columns:
        for two in second.columns:
            if id(one) in taken or id(two) in taken or one.free or two.free or one.numeric != two.numeric:
                continue
            if one.words <= COUNTERS or two.words <= COUNTERS:
                continue
            if one.unit and two.unit and UNITS[one.unit][0] != UNITS[two.unit][0]:
                continue
            both = [(name, one.cells[a], two.cells[b]) for name, a, b in rows
                    if one.cells[a] not in (None, "") and two.cells[b] not in (None, "")]
            if not both:
                continue
            differ = [item for item in both if not same_quantity(item[1], item[2], one.unit, two.unit)]
            agree = 1 - len(differ) / len(both)
            if one.words and one.words == two.words:
                rank = 0
            elif not one.numeric:
                continue
            elif one.words and two.words and (one.words < two.words or two.words < one.words) and agree >= 0.5:
                rank = 1
            elif agree >= 0.75 and len(both) >= 4 and len({item_key(value) for _, value, _ in both}) >= 3:
                rank = 2  # nearly every value agrees, so the headings must mean the same thing
            else:
                continue
            options.append((rank, -agree, len(options), one, two, differ))
    options.sort(key=lambda item: item[:3])
    needed = 0.8 if _one_word_apart(first.name, second.name) else 0.5
    if same_form and options and sum(-agree for _, agree, *_ in options) < needed * len(options):
        return ""  # the same form filled in for different things, such as one file for each building
    found: list[str] = []
    done: set[int] = set()
    small = min(len(first.columns), len(second.columns)) < 3
    for *_, one, two, differ in options:
        if id(one) in done or id(two) in done:
            continue
        done |= {id(one), id(two)}
        titles = one.name if one.name == two.name else f"{one.name} / {two.name}"
        for name, a, b in differ:
            if max(len(str(a)), len(str(b))) > 30:
                continue
            # In a two-column list, wording and dates differ for good reasons; numbers should not.
            if small and (measure(a) is None or measure(b) is None):
                continue
            found.append(f"{name}, {titles}: {a} and {b}")
    if not found:
        return ""
    return f"{first.name} and {second.name} disagree: " + "; ".join(found[:SHOWN]) + (
        f"; and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
    )


def conflicting_values(documents: list[Document], sources: list[Document] | None = None) -> list[str]:
    """Return values that differ between tables describing the same items.

    Compares the documents with each other, or with `sources` when given. Tables
    are matched by the items they list, so their headings, units and direction may
    differ.
    """
    own = grids(documents, 80)
    others = own if sources is None else grids(sources, 250)
    pairs = list(combinations(own, 2)) if sources is None else list(product(own, others))
    pairs += product(own, _turned_grids(documents if sources is None else sources, 60))
    pairs += [] if sources is None else product(_turned_grids(documents, 40), others)
    issues, seen = [], set()
    for first, second in pairs:
        if first.name == second.name or (first.name, second.name) in seen:
            continue
        same_form = sources is None and [column.name for column in first.columns] == [column.name for column in second.columns]
        issue = _disagreements(first, second, same_form)
        if issue:
            seen |= {(first.name, second.name), (second.name, first.name)}
            issues.append(issue)
            if len(issues) >= 12:
                break
    return issues


def listed_conflicts(documents: list[Document], sources: list[Document]) -> list[str]:
    """Compare property lists for one item, named in the file or sheet name, with tables of all items."""
    issues = []
    others = grids([*documents, *sources], 300)
    for document in documents:
        for table in document.tables:
            if table.header != LIST_HEADER:
                continue
            subject = f"{PurePosixPath(document.name).stem} {table.place}"
            tokens = {item_key(token) for token in re.split(r"[\s_]+", subject) if len(token) >= 2 and not token.isdigit()}
            properties = [(name, value, *heading(name)) for name, value in table.rows if measure(value)]
            for grid in others:
                if grid.name.startswith(document.name):
                    continue
                found = []
                for column in grid.columns:
                    row = next((at for at, key in enumerate(column.keys) if key in tokens and column.keys.count(key) == 1), None)
                    if column.numeric or column.free or row is None:
                        continue
                    for name, value, words, unit in properties:
                        if len(words) < 2:
                            continue
                        same = [other for other in grid.columns if other.numeric and other.words == words] or [
                            # One extra word, as in "design load" and "design block load", if the unit agrees.
                            other for other in grid.columns if other.numeric and unit and other.unit == unit
                            and len(other.words ^ words) == 1 and len(other.words & words) >= 2
                        ]
                        for other in same if len(same) == 1 else []:
                            stated = other.cells[row]
                            if measure(stated) and not same_quantity(value, stated, unit, other.unit):
                                found.append(f"{name} is {value}, {other.name} for {column.cells[row]} is {stated}")
                    break
                if found:
                    issues.append(f"{document.name} ({table.place}) and {grid.name} disagree: " + "; ".join(found[:SHOWN]))
    return issues[:10]


def extremes(documents: list[Document]) -> list[str]:
    """Return stated maxima, minima and totals that no related column supports."""
    issues = []
    kinds = {"maximum": max, "peak": max, "highest": max, "minimum": min, "lowest": min, "total": sum, "sum": sum}
    own = grids(documents, 80)
    for grid in own:
        stated = [(column.name, column.words, column.unit, column.cells) for column in grid.columns if column.numeric]
        if [column.name for column in grid.columns] == LIST_HEADER:
            stated = [(str(name), *heading(str(name)), [value]) for name, value in zip(*(c.cells for c in grid.columns))]
        for title, words, unit, cells in stated:
            kind = next((word for word in words if word in kinds), None)
            subject = words - {kind}
            values = [cell for cell in cells if measure(cell)]
            if kind is None or not subject or not values:
                continue
            for other in own:
                column = next((item for item in other.columns if item.numeric and item.words == subject and other is not grid), None)
                if column is None or (unit and column.unit and UNITS[unit][0] != UNITS[column.unit][0]):
                    continue
                numbers = [found[0] for cell in column.cells if (found := measure(cell))]
                if len(numbers) < 4:
                    continue
                actual = kinds[kind](numbers)
                if kinds[kind] is max:
                    actual = max(numbers, key=abs)
                scale = UNITS[column.unit][1] / UNITS[unit][1] if unit and column.unit else 1
                # A column that ends in its own total adds up to twice the items.
                accepted = [actual * scale, *([actual * scale / 2] if kinds[kind] is sum else [])]
                if all(abs(abs(measure(cell)[0]) - abs(right)) > 0.02 * abs(right) for cell in values for right in accepted):
                    issues.append(
                        f"{grid.name} gives {title} as {', '.join(map(str, values[:4]))}, but the {kind} of {column.name} in "
                        f"{other.name} is {actual:g}"
                    )
                break
    return issues[:8]


def prose_conflicts(documents: list[Document], prose: set[str]) -> list[str]:
    """Return sentences that give one item's table value differently."""
    lookup: dict[str, list[tuple[Grid, Column, int]]] = defaultdict(list)
    for grid in grids(documents, 80):
        names = next((column for column in grid.columns if not column.numeric and not column.free
                      and len(column.distinct) == len([key for key in column.keys if key])), None)
        if names is None:
            continue
        for row, cell in enumerate(names.cells):
            if isinstance(cell, str) and re.search(r"\d|[A-Z]{2}", cell) and 2 <= len(cell.strip()) <= 25:
                for column in grid.columns:
                    if column.numeric and len(column.words) >= 2 and measure(column.cells[row]):
                        lookup[cell.strip()].append((grid, column, row))
    issues = []
    for document in documents:
        if document.name not in prose:
            continue
        for sentence in re.split(r"(?<=[.;!?])\s+|\n", document.text):
            if len(sentence) > 400:
                continue
            named = [name for name in lookup if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", sentence)]
            if len(named) != 1:
                continue
            rest = sentence.replace(named[0], " ")
            numbers = re.findall(r"(?<![\w.,-])(\d[\d,]*(?:\.\d+)?)\s*([A-Za-z][\w/²³]*)?", rest)
            words = heading(rest)[0]
            for grid, column, row in lookup[named[0]]:
                if len(numbers) == 1 and column.words <= words and not grid.name.startswith(document.name):
                    stated = " ".join(filter(None, numbers[0]))
                    stated = stated if measure(stated) else numbers[0][0]
                    if not same_quantity(stated, column.cells[row], "", column.unit):
                        issues.append(
                            f"{document.name} says \"{' '.join(sentence.split())[:160]}\", but {grid.name} gives {column.name} "
                            f"{column.cells[row]} for {named[0]}"
                        )
                        break
    return issues[:10]


def incomplete_grids(documents: list[Document]) -> list[str]:
    """Return combinations a table leaves out although it covers nearly all of them, and gaps in numbering."""
    issues = []
    for grid in grids(documents, 80):
        leading = []
        for column in grid.columns:
            decimal = any(isinstance(cell, float) and not cell.is_integer() for cell in column.cells)
            if column.free or decimal or not all(column.keys):
                break
            leading.append(column)
        for size in (2, 3):
            used = leading[:size]
            if len(used) < size:
                break
            rows = set(zip(*(column.keys for column in used)))
            choices = [list(dict.fromkeys(column.keys)) for column in used]
            whole = 1
            for values in choices:
                whole *= len(values)
            tails: set[tuple[str, ...]] = set()
            order = [measure(key) for key in choices[-1]]
            if whole <= 20_000 and all(order):
                # Lists of different lengths are normal: only gaps inside a group count.
                position = {key: value[0] for key, value in zip(choices[-1], order) if value}
                spans: dict[tuple[str, ...], list[float]] = defaultdict(list)
                for row in rows:
                    spans[row[:-1]].append(position[row[-1]])
                tails = {
                    row for row in product(*choices) if row not in rows and row[:-1] in spans
                    and not min(spans[row[:-1]]) < position[row[-1]] < max(spans[row[:-1]])
                }
                rows |= tails
            if len(rows) - len(tails) != grid.rows or any(not 2 <= len(values) < grid.rows for values in choices):
                continue
            if 0.7 <= len(rows) / whole < 1 and whole <= 2000:
                shown = [{key: str(cell) for key, cell in zip(column.keys, column.cells)} for column in used]
                missing = [
                    " / ".join(names[key] for names, key in zip(shown, row)) for row in product(*choices) if row not in rows
                ]
                issues.append(
                    f"{grid.name}: {len(missing)} of {whole} combinations of {' and '.join(column.name for column in used)} have no "
                    f"row, such as {'; '.join(missing[:SHOWN])}"
                )
            break
        for column in grid.columns:
            if column.numeric or column.free:
                continue
            series: dict[str, set[int]] = defaultdict(set)
            for key in column.distinct:
                match = NUMBERED.match(key)
                if match and len(match.group(2)) <= 4:
                    series[match.group(1)].add(int(match.group(2)))
            for prefix, numbers in series.items():
                gaps = sorted(set(range(min(numbers), max(numbers) + 1)) - numbers)
                if len(numbers) >= 5 and 0 < len(gaps) <= 0.2 * len(numbers):
                    issues.append(
                        f"{grid.name}, column {column.name}: the numbering of {prefix.upper()}{min(numbers)} to {prefix.upper()}"
                        f"{max(numbers)} skips {', '.join(f'{prefix.upper()}{gap}' for gap in gaps[:SHOWN])}"
                    )
                    break
    return issues[:10]


def items_left_out(
    documents: list[Document], sources: list[Document], marks: dict[str, tuple[set[str], set[str]]],
) -> list[str]:
    """Return items that a source lists but the matching deliverable table does not.

    `marks` holds the item names and the words of each source that is not a
    spreadsheet. The heading must fit too, since one code can name two kinds of thing.
    """
    issues, reported = [], set()
    listed = [(grid.name, column) for grid in grids(sources, 250) for column in grid.columns if not column.numeric and not column.free]
    for grid in grids(documents, 80):
        for column in grid.columns:
            own = column.distinct
            coded = [key for key in own if re.search(r"\d", key)]
            if column.numeric or column.free or len(own) < 4 or not _names(own) or len(coded) < 0.8 * len(own):
                continue
            shapes = Counter(re.sub(r"\d+", "9", key) for key in own)
            candidates = [
                (name, other.distinct, other.cells, other.keys) for name, other in listed
                if column.words & other.words or column.words <= GENERIC or other.words <= GENERIC
            ]
            candidates += [
                (name, frozenset(map(item_key, found)), sorted(found), [item_key(item) for item in sorted(found)])
                for name, (found, words) in marks.items() if column.words <= GENERIC or column.words & words
            ]
            best = None
            for name, items, cells, keys in candidates:
                extra = {key for key in items - own if re.sub(r"\d+", "9", key) in shapes}
                covered = len(own & items) / len(own)
                if covered >= 0.7 and 0 < len(extra) <= len(own) and (best is None or (covered, -len(extra)) > best[0]):
                    names = {key: str(cell) for key, cell in zip(keys, cells)}
                    best = ((covered, -len(extra)), name, len(own & items), sorted(names[key] for key in extra))
            if best and (best[1], tuple(best[3])) not in reported:
                _, name, common, extra = best
                reported.add((name, tuple(extra)))
                issues.append(
                    f"{grid.name}, column {column.name}: {name} lists {common} of these items and also {', '.join(extra[:SHOWN])}"
                    + (f" and {len(extra) - SHOWN} more" if len(extra) > SHOWN else "") + ". Check whether they belong here"
                )
            break
    return issues[:8]


def item_marks(text: str) -> tuple[set[str], set[str]]:
    """Return the item names in a text, such as W-12, CT-1 or F-C6, and its words."""
    words = set(re.findall(r"[a-z]{3,}", text.lower()))
    found = re.findall(r"(?<![\w.-])[A-Z]{1,5}(?:-[A-Z]{0,3}\d{1,4}[A-Z]?|\d{1,4}[A-Z]?)(?:-\d{1,3})?(?![\w-])", text)
    return set(found) if len(found) < 200_000 else set(), words | {word.removesuffix("s") for word in words}


_SUMMARY_KEY_RE = re.compile(r"^(?:(?:sub|grand)?totals?|sum|overall)$")
_PLACEHOLDER_CELL_RE = re.compile(r"^\s*(?:tbd|to\s+be\s+determined|todo|to\s+do|fixme|placeholder|\?\?\?+)\s*$", re.I)
_DRAFT_NOTE_RE = re.compile(
    r"\(\s*wait[, ]\s*"
    r"|\b(?:FIXME|TODO)\s*[:\-]"
    r"|\[\s*(?:TODO|TBD|FIXME|INSERT\b|FILL\b|PLACEHOLDER\b)[^\]]*\]"
    r"|<+\s*(?:TODO|TBD|FIXME|INSERT\b|FILL\b|PLACEHOLDER\b)[^>]*>+",
    re.I,
)
_GRID_COORD_RE = re.compile(r"^[A-Z]{1,2}[-/]?0?\d{1,2}$", re.I)
_MARK_ID_RE = re.compile(r"^[A-Za-z]{1,6}[-_]?\d{1,4}[A-Za-z0-9\-]*$")
_PCT_HEADER_RE = re.compile(r"(?:^|[_\s(\[])(?:pct|percent|percentage)(?:$|[_\s)\]])|\(%\)|\[%\]", re.I)
_PROSE_NUM_RE = re.compile(r"(?<![\w.,/:#-])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w:]|[.,/-]\d)")

COUNT_WORDS = frozenset({"count", "counts", "quantity", "quantities", "number", "total", "sum"})
EXTENSIVE_WORDS = COUNT_WORDS | frozenset({
    "cost", "costs", "amount", "amounts", "extended", "ext", "area", "volume", "length", "weight", "mass", "load", "demand",
    "flow", "hours",
})
INTENSIVE_WORDS = frozenset({
    "rate", "unit", "pack", "list", "catalog", "catalogue", "base", "price", "factor", "ratio", "percent", "pct",
    "efficiency", "voltage", "current", "temperature", "pressure", "elevation", "height", "depth", "thickness", "diameter",
    "width", "size", "speed", "velocity", "density", "modulus", "stress", "grade", "slope", "angle", "index", "year",
    "page", "sheet", "row", "line", "step", "stage", "phase", "minimum", "maximum", "peak", "average", "lowest", "highest",
})
LOCATOR_WORDS = frozenset({
    "sheet", "sheets", "drawing", "drawings", "page", "plan", "bay", "bays", "grid", "room", "rooms", "zone", "zones",
    "area", "location", "level", "floor", "storey", "story", "sector", "building", "condition",
})
COMP_WORDS = frozenset({"sku", "part", "parts", "catalog", "catalogue", "material", "component", "model", "stock"})
CASE_WORDS = frozenset({"case", "combo", "combination", "scenario", "alternative", "option", "trial", "iteration", "run"})


def _is_summary_row(grid: Grid, row: int) -> bool:
    """Return whether `row` is a trailing Total / Subtotal / Sum summary row."""
    return any(
        not col.numeric and bool(_SUMMARY_KEY_RE.match(col.keys[row]))
        for col in grid.columns[:3]
    )


def _key_heading_affinity(first: Column, second: Column) -> bool:
    return (
        bool(first.words and first.words == second.words)
        or bool(first.words & second.words)
        or (bool(first.words) and bool(second.words) and first.words <= GENERIC and second.words <= GENERIC)
    )


def _is_extensive_column(col: Column) -> bool:
    if not col.numeric or col.free or not (col.words & EXTENSIVE_WORDS):
        return False
    if col.words & (INTENSIVE_WORDS - {"price", "line"}):
        return False
    if "price" in col.words and not (col.words & {"extended", "ext", "total", "line"}):
        return False
    if "line" in col.words and not (col.words & {"total", "cost", "amount", "extended", "ext"}):
        return False
    return True


def _is_count_column(col: Column) -> bool:
    return (
        col.numeric and not col.free and bool(col.words & COUNT_WORDS)
        and not bool(col.words & INTENSIVE_WORDS)
        and not bool(col.words & {"cost", "costs", "amount", "amounts", "price", "usd"})
    )


def rollup_and_census_conflicts(documents: list[Document]) -> list[str]:
    """Check summary-vs-detail group-by rollups and multi-column active censuses across deliverable tables."""
    own = [grid for grid in grids(documents, 80) if [c.name for c in grid.columns] != LIST_HEADER]
    issues: list[str] = []
    seen_rollup: set[tuple[str, str, str, str]] = set()

    # 1) 1-key summary table vs repeating detail table group-by sum check
    for summary in own:
        for detail in own:
            if summary is detail or summary.name == detail.name or _one_word_apart(summary.name, detail.name):
                continue
            if [c.name for c in summary.columns] == [c.name for c in detail.columns]:
                continue
            if any(bool(c.words & CASE_WORDS) for c in detail.columns):
                continue
            for s_key in summary.columns:
                if s_key.numeric or s_key.free or not _names(s_key.distinct):
                    continue
                s_rows: dict[str, int] = {}
                s_unique = True
                for r in range(summary.rows):
                    if _is_summary_row(summary, r) or not s_key.keys[r]:
                        continue
                    if s_key.keys[r] in s_rows:
                        s_unique = False
                        break
                    s_rows[s_key.keys[r]] = r
                if not s_unique or len(s_rows) < 3:
                    continue
                for d_key in detail.columns:
                    if d_key.numeric or d_key.free or not _names(d_key.distinct) or not _key_heading_affinity(s_key, d_key):
                        continue
                    d_groups: dict[str, list[int]] = defaultdict(list)
                    d_active = 0
                    for r in range(detail.rows):
                        if _is_summary_row(detail, r) or not d_key.keys[r]:
                            continue
                        d_groups[d_key.keys[r]].append(r)
                        d_active += 1
                    if d_active <= len(d_groups) or len(d_groups) < 3:
                        continue
                    shared = set(s_rows) & set(d_groups)
                    if len(shared) < 3 or len(shared) < 0.5 * min(len(s_rows), len(d_groups)):
                        continue
                    detail_has_comp = any(
                        not c.numeric and c is not d_key and bool(c.words & COMP_WORDS) for c in detail.columns
                    )
                    detail_is_spatial = (
                        any(c is not d_key and bool(c.words & LOCATOR_WORDS) for c in detail.columns)
                        and not detail_has_comp
                    )
                    for s_num in summary.columns:
                        if not _is_extensive_column(s_num):
                            continue
                        for d_num in detail.columns:
                            if not _is_extensive_column(d_num):
                                continue
                            if (summary.name, detail.name, s_num.name, d_num.name) in seen_rollup:
                                continue
                            if s_num.unit and d_num.unit and UNITS[s_num.unit][0] != UNITS[d_num.unit][0]:
                                continue
                            core_s = s_num.words - {"total", "sum", "overall", "net"}
                            core_d = d_num.words - {"total", "sum", "overall", "net"}
                            both_counts = _is_count_column(s_num) and _is_count_column(d_num)
                            if not ((core_s and core_s == core_d) or both_counts):
                                continue
                            if detail_has_comp and both_counts:
                                continue
                            scale = UNITS[d_num.unit][1] / UNITS[s_num.unit][1] if s_num.unit and d_num.unit else 1.0
                            compared = 0
                            matched = 0
                            max_matched = 0
                            diffs: list[str] = []
                            for key in sorted(shared):
                                s_cell = s_num.cells[s_rows[key]]
                                s_meas = measure(s_cell)
                                d_vals = [m[0] for r in d_groups[key] if (m := measure(d_num.cells[r])) is not None]
                                if s_meas is None or not d_vals:
                                    continue
                                compared += 1
                                d_total = sum(d_vals) * scale
                                d_max = max(d_vals) * scale
                                tol = max(
                                    0.501 * 10 ** -decimals(s_cell),
                                    0.005 * max(abs(s_meas[0]), abs(d_total)),
                                    1e-6,
                                )
                                if abs(s_meas[0] - d_max) <= tol and len(d_vals) > 1:
                                    max_matched += 1
                                if abs(s_meas[0] - d_total) <= tol:
                                    matched += 1
                                else:
                                    label = str(s_key.cells[s_rows[key]]).strip()
                                    diffs.append(f"{label} ({s_cell} vs sum {d_total:g})")
                            if compared < 3:
                                continue
                            confirmed = (matched >= 2 and matched / compared >= 0.34) or (
                                detail_is_spatial and both_counts and matched >= 1
                                and len(shared) >= 0.65 * min(len(s_rows), len(d_groups))
                            )
                            if not confirmed or (max_matched > matched and matched < 0.5 * compared):
                                continue
                            s_pos = {
                                k for k, r in s_rows.items()
                                if (m := measure(s_num.cells[r])) is not None and m[0] > 0
                            }
                            d_pos = {
                                k for k, rs in d_groups.items()
                                if sum(m[0] for r in rs if (m := measure(d_num.cells[r])) is not None) > 0
                            }
                            if len(shared) >= 0.6 * max(len(s_pos), len(d_pos), 1):
                                for k in sorted(s_pos - set(d_groups)):
                                    label = str(s_key.cells[s_rows[k]]).strip()
                                    diffs.append(f"{label} ({s_num.cells[s_rows[k]]} in {summary.name}, absent in {detail.name})")
                                for k in sorted(d_pos - set(s_rows)):
                                    label = str(d_key.cells[d_groups[k][0]]).strip()
                                    d_tot = sum(m[0] for r in d_groups[k] if (m := measure(d_num.cells[r])) is not None) * scale
                                    diffs.append(f"{label} (sum {d_tot:g} in {detail.name}, absent in {summary.name})")
                            if diffs:
                                seen_rollup.add((summary.name, detail.name, s_num.name, d_num.name))
                                titles = s_num.name if s_num.name == d_num.name else f"{s_num.name} / {d_num.name}"
                                issues.append(
                                    f"{summary.name} and {detail.name} group-by rollup disagree on {titles}: "
                                    + "; ".join(diffs[:SHOWN])
                                    + (f"; and {len(diffs) - SHOWN} more" if len(diffs) > SHOWN else "")
                                )
                                if len(issues) >= 10:
                                    return issues

    # 2) 2-column composite census & BOM assembly count divisibility check
    for first, second in combinations(own, 2):
        if first.name == second.name or _one_word_apart(first.name, second.name):
            continue
        if any(bool(c.words & CASE_WORDS) for g in (first, second) for c in g.columns):
            continue
        paired = [
            (a, b) for a, b in _naming_columns(first, second)
            if not a.numeric and _key_heading_affinity(a, b)
            and not (a.words & {"sheet", "sheets", "page", "bay", "bays"} and b.words & {"sheet", "sheets", "page", "bay", "bays"})
        ]
        if len(paired) < 2:
            continue
        (a1, b1), (a2, b2) = paired[:2]
        q1 = next((c for c in first.columns if _is_count_column(c)), None)
        q2 = next((c for c in second.columns if _is_count_column(c)), None)

        def collect_pairs(
            grid: Grid, c1: Column, c2: Column, q_col: Column | None,
        ) -> tuple[set[tuple[str, str]], dict[tuple[str, str], list[float]], dict[tuple[str, str], str], bool]:
            active: set[tuple[str, str]] = set()
            vals: dict[tuple[str, str], list[float]] = defaultdict(list)
            disp: dict[tuple[str, str], str] = {}
            rows_seen = 0
            for r in range(grid.rows):
                if _is_summary_row(grid, r) or not c1.keys[r] or not c2.keys[r]:
                    continue
                pair = (c1.keys[r], c2.keys[r])
                if q_col is not None:
                    m = measure(q_col.cells[r])
                    if m is None or m[0] <= 0:
                        continue
                    vals[pair].append(m[0])
                active.add(pair)
                disp.setdefault(pair, f"{str(c1.cells[r]).strip()} / {str(c2.cells[r]).strip()}")
                rows_seen += 1
            return active, vals, disp, rows_seen > len(active)

        pairs_1, vals_1, disp_1, rep_1 = collect_pairs(first, a1, a2, q1)
        pairs_2, vals_2, disp_2, rep_2 = collect_pairs(second, b1, b2, q2)
        if len(pairs_1) < 3 or len(pairs_2) < 3:
            continue
        smaller, larger = min(len(pairs_1), len(pairs_2)), max(len(pairs_1), len(pairs_2))
        shared = pairs_1 & pairs_2
        if smaller < 0.6 * larger or len(shared) < max(3, int(0.6 * smaller)):
            continue

        if pairs_1 != pairs_2 and (len(pairs_1 - pairs_2) + len(pairs_2 - pairs_1)) <= 0.45 * larger:
            only_1 = [disp_1[p] for p in sorted(pairs_1 - pairs_2)]
            only_2 = [disp_2[p] for p in sorted(pairs_2 - pairs_1)]
            parts = []
            if only_1:
                parts.append(f"only in {first.name}: {', '.join(only_1[:6])}")
            if only_2:
                parts.append(f"only in {second.name}: {', '.join(only_2[:6])}")
            issues.append(
                f"{first.name} and {second.name} disagree on active {a1.name}/{a2.name} combinations "
                f"({len(pairs_1)} vs {len(pairs_2)} pairs; {'; '.join(parts)})"
            )

        if q1 is None or q2 is None or not (rep_1 or rep_2):
            continue
        comp_1 = any(not c.numeric and id(c) not in {id(a1), id(a2)} and bool(c.words & COMP_WORDS) for c in first.columns)
        comp_2 = any(not c.numeric and id(c) not in {id(b1), id(b2)} and bool(c.words & COMP_WORDS) for c in second.columns)

        if not comp_1 and not comp_2:
            matched = 0
            diffs = []
            for p in sorted(shared):
                s1, s2 = sum(vals_1[p]), sum(vals_2[p])
                if abs(s1 - s2) <= max(1e-6, 0.005 * max(abs(s1), abs(s2))):
                    matched += 1
                else:
                    diffs.append(f"{disp_1[p]} ({s1:g} vs {s2:g})")
            if matched >= 2 and matched / len(shared) >= 0.34 and diffs:
                issues.append(
                    f"{first.name} and {second.name} disagree on {a1.name}/{a2.name} summed counts: "
                    + "; ".join(diffs[:SHOWN])
                )
        elif comp_1 != comp_2:
            loc_grid, loc_vals, loc_disp = (second, vals_2, disp_2) if comp_1 else (first, vals_1, disp_1)
            bom_grid, bom_vals = (first, vals_1) if comp_1 else (second, vals_2)
            int_pairs: list[tuple[tuple[str, str], int, list[int], int]] = []
            for p in sorted(shared):
                n_loc = sum(loc_vals[p])
                q_bom = bom_vals[p]
                if not q_bom or abs(n_loc - round(n_loc)) > 1e-6 or round(n_loc) <= 0:
                    continue
                if any(abs(v - round(v)) > 1e-6 or round(v) <= 0 for v in q_bom):
                    continue
                n_int = int(round(n_loc))
                q_ints = [int(round(v)) for v in q_bom]
                int_pairs.append((p, n_int, q_ints, math.gcd(*q_ints)))
            divisible = [item for item in int_pairs if item[3] % item[1] == 0]
            if len(int_pairs) >= 3 and len(divisible) >= max(2, int(0.5 * len(int_pairs))):
                bad: list[str] = []
                by_mark: dict[str, list[tuple[tuple[str, str], int, list[int], int]]] = defaultdict(list)
                for p, n_int, q_ints, g_val in int_pairs:
                    if g_val % n_int != 0:
                        bad.append(f"{loc_disp[p]} ({loc_grid.name} count {n_int} vs {bom_grid.name} quantities {q_ints})")
                    else:
                        by_mark[p[0]].append((p, n_int, q_ints, g_val // n_int))
                for mark_items in by_mark.values():
                    if len(mark_items) >= 2 and any(mult == 1 for *_, mult in mark_items):
                        for p, n_int, q_ints, mult in mark_items:
                            if mult > 1:
                                bad.append(
                                    f"{loc_disp[p]} ({loc_grid.name} count {n_int} vs {bom_grid.name} quantities {q_ints})"
                                )
                if bad:
                    issues.append(
                        f"{bom_grid.name} and {loc_grid.name} carry incompatible {a1.name}/{a2.name} counts: "
                        + "; ".join(bad[:SHOWN])
                        + (f"; and {len(bad) - SHOWN} more" if len(bad) > SHOWN else "")
                    )
        if len(issues) >= 10:
            break
    return issues[:10]


def uniform_locator_columns(documents: list[Document]) -> list[str]:
    """Flag placeholder tokens and uniform grid-bay locator columns across itemized tables."""
    issues: list[str] = []
    grid_exclude = frozenset({
        "spacing", "size", "module", "width", "length", "height", "system", "utility", "power", "voltage", "frequency",
        "code", "type", "mode", "status", "tie", "loss", "resistance", "current", "fault",
    })
    for grid in grids(documents, 80):
        if [c.name for c in grid.columns] == LIST_HEADER:
            continue
        for col in grid.columns:
            bad_rows = [
                r + 1 for r, cell in enumerate(col.cells)
                if cell not in (None, "") and _PLACEHOLDER_CELL_RE.match(str(cell))
            ]
            if bad_rows:
                sample = str(col.cells[bad_rows[0] - 1]).strip()
                issues.append(
                    f"{grid.name}, column {col.name}: {len(bad_rows)} placeholder cell(s) ({sample!r} at data row "
                    f"{', '.join(map(str, bad_rows[:5]))})"
                )
        if grid.rows < 8:
            continue
        has_variety = any(len(c.distinct) >= 3 for c in grid.columns if not c.numeric)
        has_drawing_context = any(
            bool(c.words & {"sheet", "sheets", "drawing", "drawings", "plan", "page", "count", "counts", "quantity", "condition"})
            for c in grid.columns
        )
        for col in grid.columns:
            if col.numeric or col.free or col.words & grid_exclude:
                continue
            is_bay_or_grid = (
                bool(col.words & {"bay", "bays"})
                or ("grid" in col.words and col.words <= {"grid", "cell", "reference", "location", "column", "line", "mark"})
            )
            if not is_bay_or_grid:
                continue
            active_keys = [col.keys[r] for r in range(grid.rows) if not _is_summary_row(grid, r) and col.keys[r]]
            if len(active_keys) >= 8 and len(set(active_keys)) == 1 and has_variety:
                raw_val = next(str(col.cells[r]).strip() for r in range(grid.rows) if col.keys[r])
                if has_drawing_context or len(active_keys) >= 15 or bool(_GRID_COORD_RE.match(raw_val)):
                    issues.append(
                        f"{grid.name}, column {col.name}: all {len(active_keys)} rows have the identical value {raw_val!r}. "
                        "Verify each item's actual gridline/bay coordinates on the drawings rather than using a uniform default"
                    )
    return issues[:8]


def grouped_assembly_anomalies(documents: list[Document]) -> list[str]:
    """Detect missing or mismatched box/ring hardware across grouped BOM assembly tables."""
    own = [grid for grid in grids(documents, 80) if [c.name for c in grid.columns] != LIST_HEADER]
    issues: list[str] = []
    box_words = frozenset({"box", "backbox", "jbox"})
    box_exclude = frozenset({"tap", "tapoff", "breaker", "disconnect", "panel", "gearbox", "glove"})
    ring_words = frozenset({"ring", "mudring"})
    ring_exclude = frozenset({"oring", "gasket", "seal", "bearing", "piston"})
    mount_context = frozenset({
        "ring", "mudring", "plate", "cover", "faceplate", "hood", "receptacle", "duplex", "outlet", "gfci", "switch",
        "detector", "device", "gang", "masonry", "stud", "conduit",
    })

    for bom in own:
        q_col = next((c for c in bom.columns if _is_count_column(c)), None)
        if q_col is None or bom.rows < 6:
            continue
        key_cands = [
            c for c in bom.columns
            if not c.numeric and not c.free and not (c.words & COMP_WORDS)
            and not (c.words & {"unit", "units", "uom", "category", "role"})
            and 2 <= len(c.distinct) < 0.85 * bom.rows
        ]
        if not key_cands:
            continue
        key_cols = key_cands[:2] if len(key_cands) >= 2 else key_cands[:1]
        key_ids = {id(c) for c in key_cols}
        comp_cols = [c for c in bom.columns if not c.numeric and id(c) not in key_ids]
        if not comp_cols:
            continue

        group_box: dict[tuple[str, ...], int] = defaultdict(int)
        group_ring: dict[tuple[str, ...], int] = defaultdict(int)
        group_rows: dict[tuple[str, ...], int] = defaultdict(int)
        group_disp: dict[tuple[str, ...], str] = {}
        mark_disp: dict[str, str] = {}
        total_box_rows = 0
        has_context = False

        for r in range(bom.rows):
            if _is_summary_row(bom, r):
                continue
            gkey = tuple(c.keys[r] for c in key_cols)
            if not all(gkey):
                continue
            m = measure(q_col.cells[r])
            if m is None or m[0] <= 0 or abs(m[0] - round(m[0])) > 1e-6:
                continue
            qty = int(round(m[0]))
            group_rows[gkey] += 1
            group_disp.setdefault(gkey, " / ".join(str(c.cells[r]).strip() for c in key_cols))
            mark_disp.setdefault(gkey[0], str(key_cols[0].cells[r]).strip())
            row_text = " ".join(str(c.cells[r]) for c in comp_cols if c.cells[r] not in (None, ""))
            tokens = set(re.findall(r"[a-z0-9]+", row_text.lower()))
            if tokens & mount_context:
                has_context = True
            if (tokens & box_words) and not (tokens & box_exclude):
                group_box[gkey] += qty
                total_box_rows += 1
            elif (tokens & ring_words) and not (tokens & ring_exclude):
                group_ring[gkey] += qty

        if len(group_rows) < 3 or sum(group_rows.values()) < 1.5 * len(group_rows):
            continue
        if total_box_rows < 2 or not has_context:
            continue

        # Optional pairing with a 2-key location/instance table for box-per-location check
        loc_counts: dict[tuple[str, ...], int] = {}
        loc_name = ""
        if len(key_cols) == 2:
            for other in own:
                if other is bom or any(not c.numeric and bool(c.words & COMP_WORDS) for c in other.columns):
                    continue
                oq = next((c for c in other.columns if _is_count_column(c)), None)
                if oq is None:
                    continue
                paired = {id(a): b for a, b in _naming_columns(bom, other)}
                if id(key_cols[0]) in paired and id(key_cols[1]) in paired:
                    oc1, oc2 = paired[id(key_cols[0])], paired[id(key_cols[1])]
                    temp: dict[tuple[str, ...], float] = defaultdict(float)
                    for r in range(other.rows):
                        if _is_summary_row(other, r) or not oc1.keys[r] or not oc2.keys[r]:
                            continue
                        om = measure(oq.cells[r])
                        if om is not None and om[0] > 0:
                            temp[(oc1.keys[r], oc2.keys[r])] += om[0]
                    if len(temp.keys() & group_rows.keys()) >= 3:
                        loc_counts = {
                            k: int(round(v)) for k, v in temp.items() if abs(v - round(v)) <= 1e-6 and round(v) > 0
                        }
                        loc_name = other.name
                        break

        box_loc_pairs = [g for g in group_rows if group_box[g] > 0 and g in loc_counts]
        one_box_baseline = (
            len(box_loc_pairs) >= 2
            and sum(group_box[g] == loc_counts[g] for g in box_loc_pairs) >= 0.5 * len(box_loc_pairs)
        )

        anomalies: list[str] = []
        for g in sorted(group_rows):
            b_qty, r_qty = group_box[g], group_ring[g]
            if r_qty > 0 and b_qty == 0:
                anomalies.append(f"{group_disp[g]} has mounting ring (qty {r_qty}) with no box")
            elif b_qty > 0 and r_qty > 0 and b_qty != r_qty:
                anomalies.append(f"{group_disp[g]} pairs box qty {b_qty} with ring qty {r_qty}")
            if one_box_baseline and b_qty > 0 and g in loc_counts and b_qty > loc_counts[g] and b_qty % loc_counts[g] == 0:
                ratio = b_qty // loc_counts[g]
                anomalies.append(
                    f"{group_disp[g]} allocates {ratio} boxes per location ({b_qty} boxes for {loc_counts[g]} in {loc_name})"
                )

        if len(key_cols) == 2:
            by_mark: dict[str, list[tuple[str, ...]]] = defaultdict(list)
            for g in sorted(group_rows):
                by_mark[g[0]].append(g)
            for mkey, groups in by_mark.items():
                with_box = [group_disp[g].split(" / ", 1)[-1] for g in groups if group_box[g] > 0]
                no_box = [group_disp[g].split(" / ", 1)[-1] for g in groups if group_box[g] == 0]
                if with_box and no_box:
                    anomalies.append(
                        f"{mark_disp[mkey]} includes a box in {', '.join(with_box[:3])} "
                        f"but omits any box in {', '.join(no_box[:3])}"
                    )

        if anomalies:
            issues.append(
                f"{bom.name} assembly hardware anomalies: " + "; ".join(anomalies[:SHOWN])
                + (f"; and {len(anomalies) - SHOWN} more" if len(anomalies) > SHOWN else "")
            )
    return issues[:6]


def missing_prose_totals(documents: list[Document], prose: set[str]) -> list[str]:
    """Check whether companion summary/basis narratives state the grand totals of priced BOM/cost tables."""
    prose_docs = [doc for doc in documents if doc.name in prose]
    if not prose_docs:
        return []
    prose_nums: list[float] = []
    for doc in prose_docs:
        for match in _PROSE_NUM_RE.finditer(doc.text):
            try:
                prose_nums.append(abs(float(match.group().replace(",", ""))))
            except ValueError:
                continue

    time_words = frozenset({"year", "years", "month", "months", "hour", "hours", "bin", "day", "step", "time", "period", "age"})
    item_words = COMP_WORDS | frozenset({
        "mark", "item", "device", "equipment", "quantity", "count", "takeoff", "bom", "purchase", "description",
    })
    cost_exclude = frozenset({
        "unit", "pack", "list", "catalog", "catalogue", "base", "rate", "per", "factor", "index", "ratio", "percent",
        "pct", "annual", "yearly", "monthly", "hourly", "npv", "pv", "lcc", "present", "discount", "life",
    })

    issues: list[str] = []
    for grid in grids(documents, 80):
        if any(grid.name.startswith(doc.name) for doc in prose_docs):
            continue
        if [c.name for c in grid.columns] == LIST_HEADER or grid.rows < 3:
            continue
        if grid.columns[0].numeric or bool(grid.columns[0].words & time_words):
            continue
        if not any(bool(c.words & item_words) for c in grid.columns):
            continue

        q_col = next((c for c in grid.columns if _is_count_column(c)), None)
        cand_cols: list[Column] = []
        for col in grid.columns:
            if not col.numeric or col.free or (col.words & cost_exclude):
                continue
            is_ext_cost = (
                bool(col.words & {"cost", "costs", "amount", "amounts"})
                or ("price" in col.words and bool(col.words & {"extended", "ext", "total", "line"}))
                or (col.words in ({"extended"}, {"line", "total"}, {"ext", "total"}) and any(
                    c is not col and bool(c.words & {"price", "cost", "rate"}) for c in grid.columns
                ))
            )
            if is_ext_cost:
                cand_cols.append(col)

        for col in cand_cols:
            # Skip `col` if a sibling column equals `qty * col` (meaning `col` is the unit rate).
            if q_col is not None and any(
                other is not col
                and sum(
                    1 for r in range(grid.rows)
                    if not _is_summary_row(grid, r)
                    and (qm := measure(q_col.cells[r])) is not None
                    and (cm := measure(col.cells[r])) is not None
                    and (om := measure(other.cells[r])) is not None
                    and om[0] > 0
                    and abs(qm[0] * cm[0] - om[0]) <= max(0.05, 0.01 * abs(om[0]))
                ) >= max(2, int(0.5 * grid.rows))
                for other in cand_cols
            ):
                continue

            vals = [
                m[0] for r in range(grid.rows)
                if not _is_summary_row(grid, r) and (m := measure(col.cells[r])) is not None
            ]
            if len(vals) < 3 or any(v < 0 for v in vals):
                continue
            grand_total = sum(vals)
            if grand_total <= 0:
                continue
            tol = max(0.05, 0.001 * grand_total)
            if not any(abs(num - grand_total) <= tol for num in prose_nums):
                shown_prose = ", ".join(doc.name for doc in prose_docs[:3])
                issues.append(
                    f"{grid.name} column {col.name} sums to {grand_total:,.2f}, which is not stated in {shown_prose}. "
                    "Ensure companion basis/summary narratives report and match the final table totals"
                )
    return issues[:6]


def draft_note_issues(documents: list[Document]) -> list[str]:
    """Flag internal draft self-talk or unreplaced author notes left inside deliverable tables or prose."""
    issues: list[str] = []
    for doc in documents:
        table_hits: list[str] = []
        for table in doc.tables:
            for r_idx, row in enumerate(table.rows[:MAX_ROWS], 1):
                for cell in row:
                    if cell in (None, ""):
                        continue
                    text = str(cell).strip()
                    if _DRAFT_NOTE_RE.search(text):
                        table_hits.append(f"{table.place} row {r_idx}: {text[:70]!r}")
                        if len(table_hits) >= 4:
                            break
                if len(table_hits) >= 4:
                    break
        if table_hits:
            issues.append(
                f"{doc.name}: internal draft note or unreplaced placeholder found in table cell(s) "
                f"({'; '.join(table_hits[:3])}) — replace with clean final engineering text"
            )
            continue
        if PurePosixPath(doc.name).suffix.lower() in {".md", ".docx", ".txt"} and doc.text:
            match = _DRAFT_NOTE_RE.search(doc.text)
            if match:
                span_lo = max(0, match.start() - 20)
                span_hi = min(len(doc.text), match.end() + 40)
                snippet = " ".join(doc.text[span_lo:span_hi].split())
                issues.append(
                    f"{doc.name}: internal draft note or unreplaced placeholder in text ({snippet!r}) — "
                    "replace with clean final engineering prose"
                )
    return issues[:6]


def schedule_logic_issues(documents: list[Document]) -> list[str]:
    """Check finish >= start, duration consistency, and finish-to-start predecessor timing in schedules."""
    issues: list[str] = []
    exclude_time = frozenset({
        "offset", "lag", "pressure", "temperature", "temp", "voltage", "current", "elevation", "station", "cost",
    })
    pred_words = frozenset({
        "predecessor", "predecessors", "depends", "dependency", "dependencies", "prereq", "prerequisites", "after",
    })
    id_words = frozenset({"activity", "task", "step", "id", "item", "stage", "operation"})
    none_tokens = frozenset({"", "NONE", "N/A", "NA", "-", "—", "0", "NIL", "START", "NULL"})

    for grid in grids(documents, 80):
        if [c.name for c in grid.columns] == LIST_HEADER or grid.rows < 3:
            continue
        start_col = next(
            (c for c in grid.columns if c.numeric and "start" in c.words and not (c.words & exclude_time)),
            None,
        )
        if start_col is None:
            continue
        finish_col = next(
            (
                c for c in grid.columns
                if c is not start_col and c.numeric and bool(c.words & {"finish", "end", "completion"})
                and not (c.words & exclude_time)
                and (not start_col.unit or not c.unit or UNITS[start_col.unit][0] == UNITS[c.unit][0])
            ),
            None,
        )
        if finish_col is None:
            continue
        f_scale = UNITS[finish_col.unit][1] / UNITS[start_col.unit][1] if start_col.unit and finish_col.unit else 1.0
        dur_col = next(
            (
                c for c in grid.columns
                if c not in (start_col, finish_col) and c.numeric and bool(c.words & {"duration", "span"})
                and (not start_col.unit or not c.unit or UNITS[start_col.unit][0] == UNITS[c.unit][0])
            ),
            None,
        )
        d_scale = (
            UNITS[dur_col.unit][1] / UNITS[start_col.unit][1]
            if dur_col is not None and start_col.unit and dur_col.unit else 1.0
        )
        pred_col = next((c for c in grid.columns if not c.numeric and bool(c.words & pred_words)), None)
        id_col = None
        for cand in grid.columns:
            if cand.numeric or cand.free or cand is pred_col or not (cand.words & id_words):
                continue
            vals = [str(cand.cells[r]).strip().upper() for r in range(grid.rows) if not _is_summary_row(grid, r) and cand.cells[r] not in (None, "")]
            if len(vals) >= 3 and len(vals) == len(set(vals)):
                id_col = cand
                break

        problems: list[str] = []
        row_times: dict[int, tuple[float, float, str]] = {}
        by_id: dict[str, tuple[float, float, str]] = {}
        dur_records: list[tuple[str, float, float, float]] = []

        for r in range(grid.rows):
            if _is_summary_row(grid, r):
                continue
            sm = measure(start_col.cells[r])
            fm = measure(finish_col.cells[r])
            if sm is None or fm is None:
                continue
            s_val = sm[0]
            f_val = fm[0] * f_scale
            label = (
                str(id_col.cells[r]).strip()
                if id_col is not None and id_col.cells[r] not in (None, "")
                else f"row {r + 1}"
            )
            row_times[r] = (s_val, f_val, label)
            if id_col is not None and id_col.cells[r] not in (None, ""):
                by_id[str(id_col.cells[r]).strip().upper()] = (s_val, f_val, label)
            tol = max(1e-5, 1e-4 * max(abs(s_val), abs(f_val), 1.0))
            if f_val < s_val - tol:
                problems.append(f"{label} finishes at {f_val:g} before start {s_val:g}")
            if dur_col is not None:
                dm = measure(dur_col.cells[r])
                if dm is not None and dm[0] >= 0:
                    dur_records.append((label, s_val, f_val, dm[0] * d_scale))

        if dur_records:
            exact_matches = sum(
                1 for _, s_v, f_v, d_v in dur_records
                if abs((f_v - s_v) - d_v) <= max(1e-3, 0.01 * max(abs(d_v), 1.0))
            )
            strict_exact = len(dur_records) >= 3 and exact_matches >= 0.75 * len(dur_records)
            for label, s_v, f_v, d_v in dur_records:
                dtol = max(1e-3, 0.01 * max(abs(d_v), 1.0))
                span = f_v - s_v
                if span >= -1e-5 and span < d_v - dtol:
                    problems.append(f"{label} span ({span:g}) is shorter than duration ({d_v:g})")
                elif strict_exact and abs(span - d_v) > dtol:
                    problems.append(f"{label} finish - start ({span:g}) != duration ({d_v:g})")

        if id_col is not None and pred_col is not None and by_id:
            parsed_preds: list[tuple[int, list[str]]] = []
            valid_refs = 0
            for r in row_times:
                raw_p = str(pred_col.cells[r] or "").strip()
                if raw_p.upper() in none_tokens:
                    continue
                toks = [t.strip() for t in re.split(r"[,;\s]+", raw_p) if t.strip() and t.strip().upper() not in none_tokens]
                parsed_preds.append((r, toks))
                valid_refs += sum(1 for t in toks if t.upper() in by_id)
            for r, toks in parsed_preds:
                s_val, _, label = row_times[r]
                own_id = str(id_col.cells[r]).strip().upper()
                for tok in toks:
                    utok = tok.upper()
                    if utok in by_id:
                        _, p_fin, p_label = by_id[utok]
                        if utok == own_id:
                            problems.append(f"{label} lists itself as predecessor")
                        elif s_val < p_fin - max(1e-5, 1e-4 * max(abs(p_fin), 1.0)):
                            problems.append(f"{label} starts at {s_val:g} before predecessor {p_label} finishes at {p_fin:g}")
                    elif valid_refs >= 2 and not re.search(r"(?:FS|SS|FF|SF)\b|[+-]\d", utok, re.I):
                        problems.append(f"{label} cites unknown predecessor {tok!r}")

        if problems:
            issues.append(
                f"{grid.name} schedule logic error(s): " + "; ".join(problems[:SHOWN])
                + (f"; and {len(problems) - SHOWN} more" if len(problems) > SHOWN else "")
            )
    return issues[:6]


def percent_scale_anomalies(documents: list[Document]) -> list[str]:
    """Flag *_pct / (%) numeric columns holding unformatted small fractions (e.g. 0.095 instead of 9.5)."""
    issues: list[str] = []
    tiny_pct_subjects = frozenset({
        "drift", "thd", "slip", "strain", "slope", "grade", "carbon", "sulfur", "moisture", "impurity",
    })
    for grid in grids(documents, 80):
        if [c.name for c in grid.columns] == LIST_HEADER:
            continue
        for col in grid.columns:
            if not col.numeric or col.free or (col.words & tiny_pct_subjects):
                continue
            if not _PCT_HEADER_RE.search(col.name):
                continue
            if any("%" in str(cell) for cell in col.cells if cell not in (None, "")):
                continue
            pos_vals: list[float] = []
            for r in range(grid.rows):
                if _is_summary_row(grid, r) or col.cells[r] in (None, ""):
                    continue
                m = measure(col.cells[r])
                if m is not None and m[0] > 0:
                    pos_vals.append(m[0])
            if len(pos_vals) >= 2 and all(0.005 <= v < 0.5 for v in pos_vals):
                sample = pos_vals[0]
                issues.append(
                    f"{grid.name}, column {col.name}: values are small decimal fractions ({sample:g}, ...) without '%'. "
                    f"Confirm whether the schema/formulas expect percentage points ({sample * 100:g}) or decimal fractions ({sample:g})"
                )
    return issues[:6]


def dxf_schedule_conflicts(documents: list[Document]) -> list[str]:
    """Flag deliverable DXF drawings that include many item marks from a companion schedule table yet omit others."""
    dxf_docs = [doc for doc in documents if doc.name.lower().endswith(".dxf") and doc.text.strip()]
    if not dxf_docs:
        return []
    dxf_key_sets: list[tuple[Document, set[str]]] = []
    for doc in dxf_docs:
        tokens = {item_key(tok) for tok in re.findall(r"[A-Za-z]{1,6}[-_]?\d{1,4}[A-Za-z0-9\-]*", doc.text)}
        if len(tokens) >= 3:
            dxf_key_sets.append((doc, tokens))
    if not dxf_key_sets:
        return []

    issues: list[str] = []
    for grid in grids(documents, 80):
        if grid.name.lower().split(" (", 1)[0].endswith(".dxf"):
            continue
        if [c.name for c in grid.columns] == LIST_HEADER or grid.rows < 4:
            continue
        id_col = grid.columns[0]
        if id_col.numeric or id_col.free:
            continue
        marks: dict[str, str] = {}
        code_like = 0
        unique = True
        for r in range(grid.rows):
            if _is_summary_row(grid, r) or not id_col.keys[r]:
                continue
            raw = str(id_col.cells[r]).strip()
            if id_col.keys[r] in marks:
                unique = False
                break
            marks[id_col.keys[r]] = raw
            if _MARK_ID_RE.match(raw):
                code_like += 1
        if not unique or len(marks) < 4 or code_like < 0.8 * len(marks):
            continue
        for doc, dxf_keys in dxf_key_sets:
            shared = set(marks) & dxf_keys
            missing = set(marks) - dxf_keys
            if len(shared) >= max(3, int(0.4 * len(marks))) and 1 <= len(missing) <= int(0.6 * len(marks)):
                missing_labels = [marks[k] for k in sorted(missing)[:6]]
                issues.append(
                    f"{doc.name} contains {len(shared)} of {len(marks)} {id_col.name} mark(s) from {grid.name} "
                    f"but omits {', '.join(missing_labels)}"
                    + (f" and {len(missing) - 6} more" if len(missing) > 6 else "")
                )
    return issues[:6]


_NONFINITE_CELL_RE = re.compile(r"^\s*(?:[+-]?(?:nan|inf|infinity)|#(?:div/0!|num!|value!|ref!|name\?))\s*$", re.I)
_PASS_VERDICT_RE = re.compile(r"^\s*(?:pass(?:ed|es)?|ok|acceptable|adequate|compliant|satisf(?:ied|actory))\s*$", re.I)
_DCR_HEADER_RE = re.compile(
    r"^(?:dcr|u[._]?c|demand[_\s/]+capacity(?:[_\s]+ratio)?|utilization(?:[_\s]+ratio)?|interaction[_\s]+ratio)$",
    re.I,
)
_DCR_PCT_HEADER_RE = re.compile(r"^(?:dcr|utilization)[_\s]*(?:pct|percent|\(%\))$", re.I)
_FS_ACTUAL_RE = re.compile(r"^(?:fs|fos|factor[_\s]+of[_\s]+safety|safety[_\s]+factor)(?:[_\s]+actual)?$", re.I)
_FS_REQ_RE = re.compile(r"^(?:min|req|required|target|allowable)[_\s]+(?:fs|fos|factor[_\s]+of[_\s]+safety|safety[_\s]+factor)$", re.I)
_VERDICT_HEADER_RE = re.compile(r"\b(?:status|pass[_\s/]*fail|result|verdict|compliance|adequacy|check)\b", re.I)


def physics_status_contradictions(documents: list[Document]) -> list[str]:
    """Flag non-finite NaN/Inf table cells and quantitative DCR/FS violations marked PASS/OK."""
    issues: list[str] = []
    for grid in grids(documents, 80):
        if [c.name for c in grid.columns] == LIST_HEADER or grid.rows < 1:
            continue
        id_col = grid.columns[0]
        # 1) Non-finite / spreadsheet-error strings in any table cell
        bad_nf: list[str] = []
        for col in grid.columns:
            for r, cell in enumerate(col.cells):
                if isinstance(cell, str) and _NONFINITE_CELL_RE.match(cell):
                    row_lbl = str(id_col.cells[r]).strip() or f"row {r + 1}"
                    bad_nf.append(f"{row_lbl}.{col.name}={cell.strip()}")
                elif isinstance(cell, float) and not math.isfinite(cell):
                    row_lbl = str(id_col.cells[r]).strip() or f"row {r + 1}"
                    bad_nf.append(f"{row_lbl}.{col.name}={cell}")
        if bad_nf:
            issues.append(f"{grid.name} contains non-finite or error value(s): {', '.join(bad_nf[:6])}")

        verdict_cols = [c for c in grid.columns if not c.numeric and _VERDICT_HEADER_RE.search(c.name)]
        if not verdict_cols:
            continue
        v_col = verdict_cols[0]
        dcr_cols = [c for c in grid.columns if _DCR_HEADER_RE.match(c.name.strip())]
        dcr_pct_cols = [c for c in grid.columns if _DCR_PCT_HEADER_RE.match(c.name.strip())]
        fs_cols = [c for c in grid.columns if _FS_ACTUAL_RE.match(c.name.strip())]
        fs_req_cols = [c for c in grid.columns if _FS_REQ_RE.match(c.name.strip())]

        contradictions: list[str] = []
        for r in range(grid.rows):
            if _is_summary_row(grid, r):
                continue
            verdict_txt = str(v_col.cells[r] or "").strip()
            if not _PASS_VERDICT_RE.match(verdict_txt):
                continue
            row_lbl = str(id_col.cells[r]).strip() or f"row {r + 1}"
            for dc in dcr_cols:
                m = measure(dc.cells[r])
                if m is not None and "%" not in str(dc.cells[r]) and 1.005 < m[0] < 20.0:
                    contradictions.append(f"{row_lbl} ({dc.name}={m[0]:g} > 1.0 but {v_col.name}={verdict_txt!r})")
            for dpc in dcr_pct_cols:
                m = measure(dpc.cells[r])
                if m is not None and m[0] > 100.5:
                    contradictions.append(f"{row_lbl} ({dpc.name}={m[0]:g}% > 100% but {v_col.name}={verdict_txt!r})")
            if fs_cols and fs_req_cols:
                m_fs = measure(fs_cols[0].cells[r])
                m_req = measure(fs_req_cols[0].cells[r])
                if m_fs is not None and m_req is not None and m_req[0] > 0 and 0 < m_fs[0] < m_req[0] * 0.995:
                    contradictions.append(
                        f"{row_lbl} ({fs_cols[0].name}={m_fs[0]:g} < {fs_req_cols[0].name}={m_req[0]:g} "
                        f"but {v_col.name}={verdict_txt!r})"
                    )
        if contradictions:
            issues.append(
                f"{grid.name} marks failing demand/safety checks as passing: "
                + "; ".join(contradictions[:5])
            )
    return issues[:8]


_DRAWING_INDEX_TITLE_RE = re.compile(
    r"\b(?:drawing|sheet)\s+(?:index|list|register|schedule)\b|\bindex\s+of\s+(?:drawings|sheets)\b",
    re.I,
)
_ROSTER_CHANGE_ACTION_RE = re.compile(
    r"^\s*(?:add(?:ed)?|new|insert(?:ed)?|delet(?:e|ed)|remov(?:e|ed)|omit(?:ted)?)\s*$",
    re.I,
)
_ACTIVE_ISSUE_RE = re.compile(
    r"^\s*(?:yes|true|1|replace(?:d)?|revis(?:e|ed)|reissue(?:d)?|add(?:ed)?|new|updat(?:e|ed))\s*$",
    re.I,
)
_INACTIVE_ISSUE_RE = re.compile(
    r"^\s*(?:no|false|0|unchanged|none|keep|existing|n/?a|not\s+issued|-+)\s*$",
    re.I,
)
_METHOD_KEY_RE = re.compile(
    r"\b(?:analysis[_ ]?method|idealiz\w+|idealis\w+|model(?:ing)?[_ ]?(?:method|type|approach|basis|assumption)|"
    r"design[_ ]?(?:method|basis)|turbulence[_ ]?model|flow[_ ]?regime|formulation)\b",
    re.I,
)
_CLASSIFICATION_TERMS_RE = re.compile(
    r"\b(?:semi[- ]?rigid|rigid|flexible|tributary|linear|nonlinear|non[- ]?linear|elastic|plastic|inelastic|"
    r"orthotropic|isotropic|finite[- ]?element|fem|membrane|plate|shell|dynamic|static|modal|"
    r"response[- ]?spectrum|time[- ]?history|steady[- ]?state|transient|les|rans|urans|laminar|turbulent|"
    r"asd|lrfd|allowable[- ]?stress|strength[- ]?design)\b",
    re.I,
)
_REV_MARKS_JSON_RE = re.compile(r'"revision_marks_usd"\s*:\s*([0-9]+(?:\.[0-9]+)?)')


def drawing_index_and_ledger_issues(documents: list[Document]) -> list[str]:
    """Check drawing-index transitive closure when sheets are added/removed, and revision-mark ledger counts."""
    issues: list[str] = []
    own = [grid for grid in grids(documents, 80) if [c.name for c in grid.columns] != LIST_HEADER]

    # Track per-package replaced/added counts from sheet index tables and revision-log counts
    index_pkg_counts: dict[str, tuple[int, int, str]] = {}  # pkg -> (n_replaced, n_added, grid_name)
    rev_log_pkg_counts: dict[str, tuple[int, str]] = {}  # pkg -> (n_rows, grid_name)

    for grid in own:
        pkg_col = next((c for c in grid.columns if not c.numeric and bool(c.words & {"package", "pkg", "volume", "bid"})), None)
        sheet_col = next(
            (c for c in grid.columns if not c.numeric and not c.free and bool(c.words & {"sheet", "drawing"}) and not bool(c.words & {"name", "title"})),
            None,
        )
        title_col = next(
            (c for c in grid.columns if not c.numeric and bool(c.words & {"name", "title", "description"}) and c is not sheet_col),
            None,
        )
        action_cols = [
            c for c in grid.columns
            if not c.numeric and c not in (pkg_col, sheet_col, title_col)
            and bool(c.words & {"action", "issue", "status", "disposition", "included"})
        ]

        # Track revision_log rows per package
        if "revision" in grid.name.lower() and "log" in grid.name.lower() and sheet_col is not None:
            by_pkg_rev: dict[str, set[str]] = defaultdict(set)
            for r in range(grid.rows):
                if _is_summary_row(grid, r) or not sheet_col.keys[r]:
                    continue
                pk = str(pkg_col.cells[r]).strip().upper() if (pkg_col is not None and pkg_col.cells[r] not in (None, "")) else "ALL"
                by_pkg_rev[pk].add(sheet_col.keys[r])
            for pk, sset in by_pkg_rev.items():
                rev_log_pkg_counts[pk] = (len(sset), grid.name)

        if sheet_col is None or title_col is None or not action_cols:
            continue

        by_pkg_added: dict[str, list[str]] = defaultdict(list)
        by_pkg_replaced: dict[str, int] = defaultdict(int)
        by_pkg_index_rows: dict[str, list[tuple[str, str, str]]] = defaultdict(list)

        for r in range(grid.rows):
            if _is_summary_row(grid, r) or not sheet_col.keys[r]:
                continue
            pk = str(pkg_col.cells[r]).strip().upper() if (pkg_col is not None and pkg_col.cells[r] not in (None, "")) else "ALL"
            s_no = str(sheet_col.cells[r]).strip()
            s_title = str(title_col.cells[r] or "").strip()
            act_vals = [str(ac.cells[r] or "").strip() for ac in action_cols]

            is_roster_change = any(_ROSTER_CHANGE_ACTION_RE.match(v) for v in act_vals)
            is_active = is_roster_change or any(_ACTIVE_ISSUE_RE.match(v) for v in act_vals)
            is_inactive = not is_active and all(_INACTIVE_ISSUE_RE.match(v) for v in act_vals if v)

            if is_roster_change:
                by_pkg_added[pk].append(s_no)
            elif is_active:
                by_pkg_replaced[pk] += 1

            if _DRAWING_INDEX_TITLE_RE.search(s_title) and is_inactive:
                shown_state = "/".join(v for v in act_vals if v) or "UNCHANGED"
                by_pkg_index_rows[pk].append((s_no, s_title, shown_state))

        for pk, added_list in sorted(by_pkg_added.items()):
            index_pkg_counts[pk] = (by_pkg_replaced[pk], len(added_list), grid.name)
            for idx_no, idx_title, idx_state in by_pkg_index_rows.get(pk, []):
                pkg_label = f"package {pk} " if pk != "ALL" else ""
                issues.append(
                    f"{grid.name}: {pkg_label}adds/removes sheet(s) ({', '.join(added_list[:4])}), which changes the "
                    f"contract drawing list, yet Drawing/Sheet Index row {idx_no!r} ({idx_title!r}) is marked "
                    f"{idx_state!r} — verify whether {idx_no!r} itself must be re-issued (REPLACE / YES) and included "
                    "in the issue plan, revision log, and sheet/mark fee counts"
                )

    # Reconcile revision_marks_usd in JSON/prose ledgers against (replaced + added) revision_log counts
    if index_pkg_counts:
        multi_pkg = [pk for pk in index_pkg_counts if pk != "ALL"]
        for doc in documents:
            if not doc.text or "revision_marks_usd" not in doc.text:
                continue
            matches = [float(m.group(1)) for m in _REV_MARKS_JSON_RE.finditer(doc.text)]
            for amount in matches:
                if amount <= 0:
                    continue
                for pk, (n_rep, n_add, idx_gname) in sorted(index_pkg_counts.items()):
                    if n_rep <= 0 or n_add <= 0:
                        continue
                    n_tot = rev_log_pkg_counts.get(pk, (n_rep + n_add, idx_gname))[0]
                    if n_tot <= n_rep:
                        continue
                    unit_if_rep = amount / n_rep
                    unit_if_tot = amount / n_tot
                    is_rep_int = unit_if_rep >= 20.0 and abs(unit_if_rep - round(unit_if_rep)) <= 1e-5
                    is_tot_int = abs(unit_if_tot - round(unit_if_tot)) <= 1e-5
                    if is_rep_int and (
                        not is_tot_int
                        or (int(round(unit_if_rep)) % 10 == 0 and int(round(unit_if_tot)) % 5 != 0)
                    ):
                        rate_int = int(round(unit_if_rep))
                        # Avoid cross-package false match if multiple packages exist and pk isn't mentioned in doc
                        if len(multi_pkg) >= 2 and pk not in doc.text.upper():
                            continue
                        pkg_note = f" ({pk})" if pk != "ALL" else ""
                        issues.append(
                            f"{doc.name}{pkg_note}: revision_marks_usd ({amount:,.2f}) equals {n_rep} * {rate_int} "
                            f"(replaced sheets only), whereas {n_tot} sheets ({n_rep} replaced + {n_add} added) carry "
                            f"revision marks ({n_tot} * {rate_int} = {n_tot * rate_int:,.2f}) — verify whether the "
                            "revision-mark fee applies to all issued sheets in the amendment (replaced + added)"
                        )
    return issues[:6]


def entity_set_parity_issues(documents: list[Document]) -> list[str]:
    """Flag sibling deliverable tables that list nearly identical unique coded primary-key sets but differ by 1-3 items."""
    own = [grid for grid in grids(documents, 80) if [c.name for c in grid.columns] != LIST_HEADER]
    issues: list[str] = []
    subset_name_hint = re.compile(
        r"\b(?:tie[-_ ]?down|exception|violation|clash|conflict|fail|defect|outlier|gap|missing|added|new|overflow|non[-_ ]?concur)\b",
        re.I,
    )
    register_col_hint = re.compile(r"\b(?:clause|section|citation|requirement|criterion)\b", re.I)

    def primary_id_set(grid: Grid) -> tuple[Column | None, Column | None, dict[tuple[str, ...], str]]:
        if grid.rows < 4 or subset_name_hint.search(grid.name):
            return None, None, {}
        if any(bool(c.words & CASE_WORDS) or register_col_hint.search(c.name) for c in grid.columns):
            return None, None, {}
        pkg_col = next(
            (c for c in grid.columns[:3] if not c.numeric and not c.free and bool(c.words & {"package", "pkg"})),
            None,
        )
        for col in grid.columns[:3]:
            if col is pkg_col or col.numeric or col.free or not (col.words - GENERIC):
                continue
            entries: dict[tuple[str, ...], str] = {}
            coded = 0
            unique = True
            for r in range(grid.rows):
                if _is_summary_row(grid, r) or not col.keys[r]:
                    continue
                raw_id = str(col.cells[r]).strip()
                pk = str(pkg_col.cells[r]).strip().upper() if (pkg_col is not None and pkg_col.cells[r] not in (None, "")) else ""
                k_tuple = (pk, col.keys[r]) if pkg_col is not None else (col.keys[r],)
                if k_tuple in entries:
                    unique = False
                    break
                entries[k_tuple] = f"{pk}:{raw_id}" if pk else raw_id
                if _MARK_ID_RE.match(raw_id):
                    coded += 1
            if unique and len(entries) >= 5 and coded >= 0.85 * len(entries):
                return pkg_col, col, entries
        return None, None, {}

    extracted = [(g, *primary_id_set(g)) for g in own]
    extracted = [(g, pcol, icol, ents) for g, pcol, icol, ents in extracted if icol is not None]

    for (g1, p1, c1, e1), (g2, p2, c2, e2) in combinations(extracted, 2):
        if g1.name == g2.name or _one_word_apart(g1.name, g2.name):
            continue
        if (p1 is None) != (p2 is None):
            continue
        if not (c1.words and c2.words and (c1.words == c2.words or bool((c1.words - GENERIC) & (c2.words - GENERIC)))):
            continue
        s1, s2 = set(e1), set(e2)
        shared = s1 & s2
        larger = max(len(s1), len(s2))
        sym_diff = s1 ^ s2
        if len(shared) >= 0.85 * larger and 1 <= len(sym_diff) <= min(3, max(1, int(0.15 * larger))):
            only_1 = [e1[k] for k in sorted(s1 - s2)]
            only_2 = [e2[k] for k in sorted(s2 - s1)]
            parts = []
            if only_1:
                parts.append(f"only in {g1.name}: {', '.join(only_1)}")
            if only_2:
                parts.append(f"only in {g2.name}: {', '.join(only_2)}")
            issues.append(
                f"{g1.name} and {g2.name} list nearly identical {c1.name} sets ({len(s1)} vs {len(s2)} items, "
                f"{len(shared)} shared) but differ by {len(sym_diff)} item(s) ({'; '.join(parts)}) — verify whether "
                "both tables must cover the exact same item set"
            )
            if len(issues) >= 6:
                break
    return issues


def basis_summary_value_issues(documents: list[Document]) -> list[str]:
    """Flag key-value summary/basis rows where engineering classification keywords appear only in source/notes, not value."""
    issues: list[str] = []
    key_hdr_re = re.compile(r"^\s*(?:item|parameter|property|field|metric|criterion|attribute|setting|key)\s*$", re.I)
    val_hdr_re = re.compile(r"^\s*(?:value|result|selection|selected|adopted|design|setting)\s*$", re.I)
    src_hdr_re = re.compile(r"\b(?:source|reference|basis|note|notes|evidence|citation|comment|remark)\b", re.I)

    for doc in documents:
        for table in doc.tables:
            hdr = [str(h or "").strip() for h in table.header]
            if not 3 <= len(hdr) <= 5:
                continue
            if not (key_hdr_re.match(hdr[0]) and val_hdr_re.match(hdr[1]) and any(src_hdr_re.search(h) for h in hdr[2:])):
                continue
            for row in table.rows[:200]:
                if len(row) < 3 or row[0] in (None, "") or row[1] in (None, ""):
                    continue
                k_txt = str(row[0]).strip()
                v_txt = str(row[1]).strip()
                s_txt = " ".join(str(c) for c in row[2:] if c not in (None, "")).strip()
                if not k_txt or not v_txt or not s_txt:
                    continue
                if not _METHOD_KEY_RE.search(k_txt):
                    continue
                if _CLASSIFICATION_TERMS_RE.search(v_txt):
                    continue
                found_in_src = list(dict.fromkeys(m.group(0) for m in _CLASSIFICATION_TERMS_RE.finditer(s_txt)))
                if found_in_src:
                    shown_terms = ", ".join(repr(t) for t in found_in_src[:3])
                    issues.append(
                        f"{PurePosixPath(doc.name).name} ({table.place}): summary row {k_txt!r} has value {v_txt!r} "
                        f"while standard engineering classification term(s) ({shown_terms}) appear only in the "
                        f"'{hdr[2]}' column — automated basis-table parsers read only the '{hdr[1]}' column, so "
                        f"include the engineering classification term directly inside '{hdr[1]}' (e.g. "
                        f"'{found_in_src[0]} ({v_txt})')"
                    )
                    if len(issues) >= 6:
                        return issues
    return issues
