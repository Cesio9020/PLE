"""Match tables by what they contain, and find values and rows that disagree."""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations, product
from pathlib import PurePosixPath
import re
from typing import Any, Iterable, NamedTuple

from engineering.common.self_check.documents import LIST_HEADER, Document, Table
from engineering.common.self_check.quantities import UNITS, heading, item_key, measure, same_quantity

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
    options = [[pair] for pair in pairs if not pair[0].numeric] + [pairs[:size] for size in range(2, len(pairs) + 1)]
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
