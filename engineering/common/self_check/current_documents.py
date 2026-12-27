"""List project documents that may be out of date or not govern."""

from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath
import re

from engineering.common.self_check.documents import Document

MAX_CHARS = 4000
STATUS = re.compile(
    r"\b(superseded|cancel+ed|withdrawn|void(?:ed)?|obsolete|rescinded|archived?|prelim(?:inary)?|draft|not for construction"
    r"|for information only|for reference only|replaced by|no longer (?:valid|current|applicable|in effect)|expired)\b", re.I,
)
# Words that show one document replacing another, wherever they appear.
REPLACES = re.compile(
    r"\b(?:supersed\w*|cancels|withdrawn|rescind\w*|replaced by|no longer (?:valid|current|applicable|in effect))\b", re.I,
)
# Contract boilerplate and empty fields say nothing about project documents.
ROUTINE = re.compile(r"\w+\s*:?\s*(?:none|n/a|all prior (?:negotiations|agreements|understandings))\b", re.I)
VERSION = re.compile(
    r"(?:\b|_)(?:rev(?:ision)?|ver(?:sion)?|v|issue|r)[ ._-]?(\d+(?:\.\d+)?|[a-h])(?=$|[^a-z0-9])", re.I,
)
DATE = re.compile(r"(?<!\d)(?:20\d\d[-_.]?(?:0[1-9]|1[0-2])(?:[-_.]?(?:0[1-9]|[12]\d|3[01]))?|\d{1,2}[-_.]\d{1,2}[-_.]20\d\d)(?!\d)")
LABELS = re.compile(
    r"\b(?:superseded|cancelled|canceled|withdrawn|void|obsolete|draft|prelim(?:inary)?|final|approved|current|original|old|new"
    r"|updated?|revised|copy|ifc|ifb|issued)\b", re.I,
)


def _family(name: str) -> str:
    """Return a file name without its version, date and status words."""
    stem = re.sub(r"[_]+", " ", PurePosixPath(name).stem)
    for pattern in (VERSION, DATE, LABELS):
        stem = pattern.sub(" ", stem)
    return " ".join(re.findall(r"[a-z0-9]+", stem.lower()))


def _versioned(name: str) -> bool:
    stem = re.sub(r"[_]+", " ", PurePosixPath(name).stem)
    return any(pattern.search(stem) for pattern in (VERSION, DATE, LABELS))


def current_document_notes(documents: list[Document]) -> str:
    """Return short notes on versions, status words and stated replacements.

    The notes point to documents to open. They do not decide which one governs.
    """
    families: dict[str, list[str]] = defaultdict(list)
    for document in documents:
        family = _family(document.name)
        if len(family) >= 4:
            families[family].append(document.name)
    versions = [
        sorted(names) for names in families.values()
        if len(names) > 1 and len({PurePosixPath(name).name for name in names}) > 1 and any(map(_versioned, names))
    ]
    marked, stated = [], []
    for document in documents:
        path = " ".join(re.sub(r"[_]+", " ", part) for part in PurePosixPath(document.name).parts)
        heading = " ".join(document.text[:600].split())
        found = STATUS.search(path) or STATUS.search(heading)
        if found:
            marked.append(f"{document.name} ({found.group(1).lower()})")
        for match in REPLACES.finditer(document.text):
            if ROUTINE.match(document.text, match.start()):
                continue
            start = max(document.text.rfind("\n", 0, match.start()), document.text.rfind(". ", 0, match.start())) + 1
            sentence = " ".join(document.text[max(start, match.start() - 160):match.end() + 140].split())
            stated.append((document.name, sentence))
    parts = []
    if versions:
        parts.append("Files that look like versions of one document:\n" + "\n".join(
            "- " + " | ".join(names[:6]) for names in versions[:12]
        ))
    if marked:
        parts.append("Files whose name or first lines carry a status word:\n" + "\n".join(f"- {item}" for item in marked[:15]))
    if stated:
        # One statement for each document first, so that a long one does not crowd out the others.
        order, seen = [], defaultdict(int)
        for name, sentence in stated:
            order.append((seen[name], name, sentence))
            seen[name] += 1
        order.sort(key=lambda item: item[0])
        parts.append("Statements about replaced or withdrawn documents:\n" + "\n".join(
            f"- {name}: \"{sentence}\"" for turn, name, sentence in order[:12] if turn < 2
        ))
    if not parts:
        return ""
    text = "\n".join(parts)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit("\n", 1)[0] + "\n- (more not shown)"
    return (
        "Automatic scan of the project files for documents that may not govern. It reads words and file names only, so it can "
        "miss some and flag current ones. Open the documents to decide which is current, and take values only from those.\n" + text
    )
