"""Read Tesseract output for a drawing view that has no stored text."""

from __future__ import annotations

import csv
from typing import NamedTuple

SURE = 80
MAX_CHARS = 6000


class ScanText(NamedTuple):
    notes: str
    doubtful: bool


def read_scan(tsv: str, box: list[int], factor: float) -> ScanText:
    """Group recognized words into lines at source pixels and flag weak ones."""
    lines: dict[tuple[str, ...], list[tuple[int, int, str, float]]] = {}
    for row in csv.DictReader(tsv.splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE):
        try:
            word, confidence = (row["text"] or "").strip(), float(row["conf"])
            left, top = int(row["left"]), int(row["top"])
        except (KeyError, TypeError, ValueError):
            continue
        if word and confidence >= 0:
            key = tuple(row[name] for name in ("block_num", "par_num", "line_num"))
            lines.setdefault(key, []).append((left, top, word, confidence))
    if not lines:
        return ScanText(
            "The text-recognition program found no text in this view. Read it from the image, and ask for a "
            "second_reading of any value that matters.", True,
        )
    entries = []
    for words in lines.values():
        x = round(box[0] + min(word[0] for word in words) / factor)
        y = round(box[1] + min(word[1] for word in words) / factor)
        weak = min(word[3] for word in words) < SURE
        entries.append((y, x, " ".join(word[2] for word in words), weak))
    entries.sort()
    shown, used = [], 0
    for y, x, content, weak in entries:
        entry = f"[{x},{y}] {content}" + (" (uncertain)" if weak else "")
        if used + len(entry) > MAX_CHARS:
            shown.append(f"({len(entries) - len(shown)} more lines; use a smaller crop)")
            break
        shown.append(entry)
        used += len(entry) + 1
    return ScanText(
        "This view has no stored text. A separate text-recognition program read the lines below, with [left,top] source "
        "pixels. It can misread or miss characters, especially small, rotated or handwritten ones, even where it is not "
        "marked uncertain. Compare each value you use with the image; where they differ, zoom in.\n" + "\n".join(shown),
        any(weak and any(character.isdigit() for character in content) for _, _, content, weak in entries),
    )
