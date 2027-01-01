"""Read a drawing view that has no stored text with Tesseract, in every direction."""

from __future__ import annotations

import csv
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageOps

SURE = 80
MAX_CHARS = 6000
ENLARGE_TO = 3600  # small lettering is recognized better when enlarged
TURNS = (0, 90, 180, 270)  # degrees anticlockwise that make the lettering upright


class ScanText(NamedTuple):
    notes: str
    doubtful: bool
    has_numbers: bool
    text: str


class _Line(NamedTuple):
    box: tuple[float, float, float, float]  # view pixels
    text: str
    confidence: float
    turn: int


def recognition_image(contents: bytes) -> tuple[bytes, float]:
    """Return an enlarged, contrast-normalized gray PNG of a view and its enlargement."""
    with Image.open(BytesIO(contents)) as image:
        gray = image.convert("L")
    # Invert light-on-dark CAD screenshots / contour plots so Tesseract sees dark text on light paper.
    if float(np.median(np.asarray(gray))) < 110.0:
        gray = ImageOps.invert(gray)
    lo_px, hi_px = gray.getextrema()
    if 15 < (hi_px - lo_px) < 205:
        gray = ImageOps.autocontrast(gray, cutoff=0.3)
    factor = max(1.0, min(3.0, ENLARGE_TO / max(gray.size)))
    if factor > 1:
        gray = gray.resize([round(side * factor) for side in gray.size], Image.Resampling.LANCZOS)
    output = BytesIO()
    gray.save(output, "PNG")
    if output.tell() > 9_000_000:
        output = BytesIO()
        gray.save(output, "JPEG", quality=90)
    return output.getvalue(), factor


def recognize_scan_local(enlarged_contents: bytes) -> str | None:
    """Run 4-orientation Tesseract locally on the serve side when available (no task-container dependency)."""
    tesseract_bin = shutil.which("tesseract")
    if not tesseract_bin:
        return None
    chunks: list[str] = []
    try:
        with tempfile.TemporaryDirectory() as folder, Image.open(BytesIO(enlarged_contents)) as base_img:
            for turn in TURNS:
                img_t = base_img if turn == 0 else base_img.rotate(turn, expand=True)
                p = Path(folder, f"scan_{turn}.png")
                img_t.save(p, "PNG")
                proc = subprocess.run(
                    [tesseract_bin, str(p), "stdout", "--psm", "11", "tsv"],
                    capture_output=True,
                    text=True,
                    timeout=45,
                    check=False,
                )
                if proc.returncode != 0 and turn == 0:
                    return None
                if proc.returncode == 0 and proc.stdout:
                    chunks.append(f"#turn {turn}\n{proc.stdout}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return "\n".join(chunks) if chunks else None


def recognition_script(path: str) -> str:
    """Return a shell command that prints one TSV table per direction, or exits 127 without Tesseract."""
    turned = (
        "import sys\nfrom PIL import Image\nimage = Image.open(sys.argv[1])\n"
        "for turn in (90, 180, 270):\n    image.rotate(turn, expand=True).save(f'{sys.argv[1]}.{turn}.png')\n"
    )
    read = "timeout 60 tesseract {0} stdout --psm {1} tsv 2>/dev/null"
    return (
        f"trap 'rm -f {path} {path}.*' EXIT; command -v tesseract >/dev/null || exit 127; "
        f"echo '#turn 0'; {read.format(path, 11)} || exit 1; "
        f"python3 -c \"{turned}\" {path} 2>/dev/null || {{ echo '#no-rotations'; exit 0; }}; "
        + "".join(f"echo '#turn {turn}'; {read.format(f'{path}.{turn}.png', 11)}; " for turn in TURNS[1:])
        + "exit 0"
    )


def _lines(tsv: str, turn: int, size: tuple[float, float]) -> list[_Line]:
    """Return recognized lines with boxes turned back to the enlarged view."""
    groups: dict[tuple[str, ...], list[tuple[float, float, float, float, str, float]]] = {}
    for row in csv.DictReader(tsv.splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE):
        try:
            word, confidence = (row["text"] or "").strip(), float(row["conf"])
            left, top, width, height = (float(row[name]) for name in ("left", "top", "width", "height"))
        except (KeyError, TypeError, ValueError):
            continue
        if word and confidence >= 0:
            key = tuple(row[name] for name in ("block_num", "par_num", "line_num"))
            groups.setdefault(key, []).append((left, top, left + width, top + height, word, confidence))
    lines = []
    for words in groups.values():
        left, top = min(word[0] for word in words), min(word[1] for word in words)
        right, bottom = max(word[2] for word in words), max(word[3] for word in words)
        box = {
            0: (left, top, right, bottom),
            90: (size[0] - bottom, left, size[0] - top, right),
            180: (size[0] - right, size[1] - bottom, size[0] - left, size[1] - top),
            270: (top, size[1] - right, bottom, size[1] - left),
        }[turn]
        lines.append(_Line(box, " ".join(word[4] for word in words), min(word[5] for word in words), turn))
    return lines


def read_scan(output: str, box: list[int], factor: float, size: tuple[float, float] = (0, 0)) -> ScanText:
    """Merge the directions and place lines at source pixels.

    Args:
      output: What `recognition_script` printed, or one bare TSV table.
      box: The view's crop in source pixels.
      factor: Enlarged view pixels per source pixel.
      size: The enlarged view's width and height.
    """
    tables = re.split(r"(?m)^#turn (\d+)\n", output)
    found = _lines(tables[0], 0, size)
    for turn, table in zip(tables[1::2], tables[2::2]):
        found += [
            line for line in _lines(table, int(turn), size)
            # Upright lettering read sideways gives noise, so other directions must be convincing.
            if turn == "0" or (line.confidence >= 60 and len(re.sub(r"\W", "", line.text)) >= 2)
        ]
    kept: list[_Line] = []
    for line in sorted(found, key=lambda item: (-(item.confidence + (5 if item.turn == 0 else 0)), -len(item.text))):
        left, top, right, bottom = line.box
        area = max(1.0, (right - left) * (bottom - top))
        if all(
            max(0.0, min(right, other.box[2]) - max(left, other.box[0]))
            * max(0.0, min(bottom, other.box[3]) - max(top, other.box[1])) < 0.3 * area for other in kept
        ):
            kept.append(line)
    if not kept:
        return ScanText(
            "The text-recognition program found no text in this view. Read it from the image, and check any value that "
            "matters in a closer crop.", True, False, "",
        )
    kept.sort(key=lambda item: (round(item.box[1] / 12), item.box[0]))
    shown, used = [], 0
    for line in kept:
        entry = (
            f"[{round(box[0] + line.box[0] / factor)},{round(box[1] + line.box[1] / factor)}] {line.text}"
            + (" (sideways)" if line.turn in (90, 270) else " (upside down)" if line.turn else "")
            + (" (uncertain)" if line.confidence < SURE else "")
        )
        if used + len(entry) > MAX_CHARS:
            shown.append(f"({len(kept) - len(shown)} more lines; use a smaller crop)")
            break
        shown.append(entry)
        used += len(entry) + 1
    numbers = [line for line in kept if any(character.isdigit() for character in line.text)]
    return ScanText(
        "This view has no stored text. A separate text-recognition program read the lines below, with [left,top] source "
        "pixels. It can misread or miss characters, especially small or handwritten ones, even where it is not "
        "marked uncertain. Compare each value you use with the image; where they differ, zoom in.\n" + "\n".join(shown),
        any(line.confidence < SURE for line in numbers), bool(numbers), "\n".join(line.text for line in kept),
    )


def number_differences(recognized: str, reading: str) -> str:
    """List numbers that only one of two independent readings contains."""
    def numbers(text: str) -> list[str]:
        # Positions such as [120,45] are not drawing values.
        text = re.sub(r"\[\s*-?\d+\s*,\s*-?\d+\s*\]", " ", text)
        return list(dict.fromkeys(re.findall(r"\d+(?:[.,/:+-]\d+)*", text)))

    first, second = numbers(recognized), numbers(reading)
    only_first = [value for value in first if value not in second]
    only_second = [value for value in second if value not in first]
    if not first and not second:
        return ""
    if not only_first and not only_second:
        return "Both readings contain the same numbers. Check still which item each belongs to."
    return (
        "The two readings differ, so settle these numbers in a closer crop before using them. "
        f"Only text recognition: {', '.join(only_first[:40]) or 'none'}. "
        f"Only the second reading: {', '.join(only_second[:40]) or 'none'}."
    )
