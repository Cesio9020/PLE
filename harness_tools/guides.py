"""Serve the harness's own tool guides, which the task container does not have."""

from functools import cache
from pathlib import Path
import re

from harness_tools import DISPATCH, SPECIALIST_TOOLS, common

GUIDE_LIMIT = 20_000
GROUPS = {"common": common.TOOLS, **SPECIALIST_TOOLS}
GUIDE_PATH = re.compile(rf"(?:^|/)(engineering/({'|'.join(GROUPS)})/README\.md)(?:#(.+))?$")


@cache
def sections(group: str) -> tuple[tuple[int, str, str], ...]:
    """Split a guide into (heading level, heading, text) outside code blocks."""
    text = (Path(__file__).parents[1] / "engineering" / group / "README.md").read_text(encoding="utf-8")
    found: list[tuple[int, str, list[str]]] = []
    fenced = False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        heading = None if fenced else re.match(r"(#{1,6}) +(.+)", line)
        if heading:
            found.append((len(heading[1]), heading[2].strip(), []))
        if found:
            found[-1][2].append(line)
    return tuple((level, heading, "\n".join(lines)) for level, heading, lines in found)


def tools_in(text: str) -> set[str]:
    return set(re.findall(r"\b[a-z]\w+\b", text)) & set(DISPATCH)


def with_subsections(group: str, index: int) -> str:
    """Return a section followed by the sections nested under it."""
    parts = sections(group)
    end = index + 1
    while end < len(parts) and parts[end][0] > parts[index][0]:
        end += 1
    # A guide's title would otherwise bring in the whole file.
    if index == 0 and sum(part[0] == 1 for part in parts) == 1:
        end = 1
    text = "\n\n".join(part[2] for part in parts[index:end])
    return text if len(text) <= GUIDE_LIMIT else text[:GUIDE_LIMIT] + "\n[guide shortened; request a heading]"


def tool_guide(name: str) -> str:
    """Return the guide section most specific to a tool, or an empty string."""
    for group in GROUPS:
        matches = [
            (len(tools_in(text)), index)
            for index, (_, _, text) in enumerate(sections(group)) if name in tools_in(text)
        ]
        if matches:
            best = min(matches)[1]
            text = with_subsections(group, best)
            others = [sections(group)[index][1] for _, index in matches if index != best]
            if others:
                text += (
                    f"\n\nAlso covered in engineering/{group}/README.md#<heading>: " + "; ".join(others)
                )
            return text
    return ""


def guide_reference(name: str) -> str:
    """Return the path that reads a tool's guide, or an empty string."""
    for group in GROUPS:
        if any(name in tools_in(text) for _, _, text in sections(group)):
            return f"engineering/{group}/README.md#{name}"
    return ""


def read_guide(path: str) -> str | None:
    """Return a requested guide section or index, or None for any other path."""
    match = GUIDE_PATH.search(path)
    if not match:
        return None
    base, group, topic = match.groups()
    topic = (topic or "").strip().lower()
    if topic in DISPATCH and tool_guide(topic):
        return tool_guide(topic)
    headings = [heading.lower() for _, heading, _ in sections(group)]
    if topic:
        for index, heading in enumerate(headings):
            if topic in (heading, heading.replace(" ", "-")):
                return with_subsections(group, index)
    lines = [
        f"- {heading}" + (f" ({', '.join(sorted(tools_in(text)))})" if tools_in(text) else "")
        for _, heading, text in sections(group)
    ]
    return (
        (f"No section matches {topic!r}. " if topic else "")
        + f"This guide is long. Read one section with read_file {base}#<tool name or heading>:\n" + "\n".join(lines)
    )
