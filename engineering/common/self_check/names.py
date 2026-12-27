"""Collect the names a project gives its walls, rooms and equipment, and check that they are used."""

from __future__ import annotations

from collections import defaultdict
import re

from engineering.common.self_check.documents import Document
from engineering.common.self_check.quantities import item_key
from engineering.common.self_check.tables import GENERIC, Column, Grid, grids

MAX_CHARS = 3000
LONG_TEXT = 150_000  # codes and standards, whose naming rules are about other things
OUTDATED = re.compile(r"supersed|cancel+ed|obsolete|withdrawn|(?:^|/)[^/]*archive[^/]*/", re.I)
IDENTITY = re.compile(
    r"\b(?:mark|id|tag|line|panel|plant|building|block|zone|level|floor|storey|story|room|space|grid|member|equipment|circuit"
    r"|feeder|pier|pile|footing|column|beam|wall|chord|system|sheet|area|site|pad|scenario|case|bus|breaker|pump|tower|chiller)s?\b",
    re.I,
)
NAMING = re.compile(
    r"\b(?:are|is|be) (?:identified|designated|named|numbered|labell?ed|tagged|referred to)\b|naming convention", re.I,
)
CODE = re.compile(r"(?<![\w.-])[A-Z]{1,4}-?\d{0,3}[A-Z]?(?![\w-])")
ROWS = re.compile(
    r"\bone row (?:per|for)\b|\bstations? (?:are|is|shall be) report|\b(?:reported|listed|tabulated) (?:at|for) (?:each|every|the following)", re.I,
)


def is_outdated(name: str) -> bool:
    return bool(OUTDATED.search(name.replace("_", " ")))


def _names_things(column: Column) -> bool:
    """Return whether nearly all entries contain a letter, unlike times, item numbers and quantities."""
    lettered = sum(any(character.isalpha() for character in key) for key in column.distinct)
    return not column.unit and not column.words & {"unit", "units"} and lettered >= 0.9 * len(column.distinct)


def _naming_column(column: Column) -> bool:
    """Return whether a column holds short names rather than numbers, wording or categories."""
    cells = [str(cell).strip() for cell in column.cells if cell not in (None, "")]
    if column.numeric or column.free or not column.words or not 3 <= len(column.distinct) <= 80 or not _names_things(column):
        return False
    if sum(len(cell) <= 16 for cell in cells) < 0.9 * len(cells):
        return False
    coded = sum(bool(re.search(r"\d", cell)) or (cell.isupper() and len(cell) <= 6) for cell in cells) >= 0.6 * len(cells)
    return coded and (bool(IDENTITY.search(" ".join(column.words))) or bool(column.words & GENERIC))


def _shown(column: Column, limit: int = 24) -> str:
    names = list(dict.fromkeys(str(cell).strip() for cell in column.cells if cell not in (None, "")))
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def official_names(documents: list[Document], marks: dict[str, tuple[set[str], set[str]]]) -> str:
    """Return the name lists found in current project tables, and statements on names and required rows."""
    current = [document for document in documents if not is_outdated(document.name)]
    used = {name: {item_key(mark) for mark in found} for name, (found, _) in marks.items() if not is_outdated(name)}
    lists: dict[frozenset[str], tuple[Column, list[str]]] = {}
    for grid in grids(current, 250):
        for column in grid.columns:
            if _naming_column(column):
                lists.setdefault(column.distinct, (column, []))[1].append(grid.name)
    ranked = sorted(
        lists.items(), key=lambda item: -len(item[1][1]) - sum(len(item[0] & found) >= 0.5 * len(item[0]) for found in used.values()),
    )
    lines, covered = [], []
    for names, (column, places) in ranked:
        if any(names <= other for other in covered):
            continue
        covered.append(names)
        lines.append(f"- {column.name}: {_shown(column)} [{places[0]}]")
    statements = []
    for document in current:
        count = 0
        if len(document.text) > LONG_TEXT:
            continue
        text = re.sub(r"(?<![.:;!?])\n(?=\S)", " ", document.text)  # join wrapped lines
        for sentence in re.split(r"(?<=[.;!?])\s+|\n", text):
            if count >= 3 or not 25 <= len(sentence) <= 700:
                continue
            naming = NAMING.search(sentence) and ("as follows" in sentence or len(set(CODE.findall(sentence))) >= 3)
            if naming or ROWS.search(sentence):
                statements.append(f"- {document.name}: \"{' '.join(sentence.split())[:300]}\"")
                count += 1
    parts = []
    if lines:
        parts.append("Names listed in project tables:\n" + "\n".join(lines[:12]))
    if statements:
        parts.append("Statements about names and required rows:\n" + "\n".join(statements[:12]))
    if not parts:
        return ""
    text = "\n".join(parts)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit("\n", 1)[0] + "\n- (more not shown)"
    return (
        "Names found automatically in the current project files. Use the governing document's names exactly and in every file, "
        "without shortening, merging or renaming them. The lists can be incomplete or belong to another subject.\n" + text
    )


def _related(first: Column, second: Column) -> bool:
    """Return whether two headings can name the same kind of thing, such as line and wall_line."""
    one, two = first.words, second.words
    return one == two or one < two or two < one


def name_mismatches(documents: list[Document], sources: list[Document]) -> list[str]:
    """Return columns whose names do not agree with the same kind of name elsewhere.

    Between deliverables, a shorter list is normal, so both must have names that the
    other lacks. Against a source, names that the source does not have are reported.
    """
    def columns(items: list[Document], limit: int) -> list[tuple[Grid, Column]]:
        return [
            (grid, column) for grid in grids(items, limit) for column in grid.columns
            if not column.numeric and not column.free and column.words and 2 <= len(column.distinct) <= 200 and _names_things(column)
            and sum(len(key) <= 16 for key in column.distinct) >= 0.9 * len(column.distinct)
        ]

    def written(column: Column, keys: frozenset[str]) -> str:
        names = sorted({str(cell).strip() for cell, key in zip(column.cells, column.keys) if key in keys})
        return ", ".join(names[:12]) + (" ..." if len(names) > 12 else "")

    own = columns(documents, 80)
    official = columns([source for source in sources if not is_outdated(source.name)], 250)
    found: dict[int, list[str]] = defaultdict(list)
    for index, (grid, column) in enumerate(own):
        for other_grid, other in own:
            if other_grid is grid or not _related(column, other):
                continue  # From and To in one table are different columns, not two spellings
            shared = column.distinct & other.distinct
            odd, absent = column.distinct - other.distinct, other.distinct - column.distinct
            # Report the column with the odd names once, against the fuller list.
            if len(shared) >= max(1, 0.5 * len(column.distinct)) and odd and absent and len(column.distinct) <= len(other.distinct):
                found[index].append(
                    f"{grid.name}, column {column.name}, uses {written(column, odd)}, which {other_grid.name} does not have, and leaves "
                    f"out {written(other, absent)}"
                )
                break
        related = [(other_grid, other) for other_grid, other in official if _related(column, other)]
        # Official names can be spread over several files, such as one list for each package.
        known = frozenset().union(*(other.distinct for _, other in related))
        odd = column.distinct - known
        if odd and len(column.distinct & known) >= max(2, 0.5 * len(column.distinct)):
            other_grid, other = max(related, key=lambda item: len(item[1].distinct & column.distinct))
            absent = other.distinct - column.distinct
            found[index].append(
                f"{grid.name}, column {column.name}, uses {written(column, odd)}, not in {other.name} of {other_grid.name}"
                + (f", which also has {written(other, absent)}" if absent else "")
            )
    return [issue for issues in found.values() for issue in issues][:10]
