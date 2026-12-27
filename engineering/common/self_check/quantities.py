"""Numbers, units and names as they appear in project documents."""

from __future__ import annotations

import re
from typing import Any

# Factor from each unit to one base unit of its kind.
_FACTORS = {
    "length": {"mm": 0.001, "cm": 0.01, "m": 1, "km": 1000, "in": 0.0254, "inch": 0.0254, "inches": 0.0254, "ft": 0.3048,
               "feet": 0.3048, "lf": 0.3048, "yd": 0.9144, "mi": 1609.344},
    "area": {"mm2": 1e-6, "cm2": 1e-4, "m2": 1, "sqm": 1, "ha": 1e4, "in2": 6.4516e-4, "ft2": 0.09290304, "sf": 0.09290304,
             "sqft": 0.09290304, "ac": 4046.8564, "acre": 4046.8564, "acres": 4046.8564},
    "volume": {"l": 0.001, "m3": 1, "cf": 0.028316847, "ft3": 0.028316847, "cy": 0.76455486, "gal": 0.0037854118},
    "force": {"n": 1, "kn": 1e3, "mn": 1e6, "lb": 4.4482216, "lbs": 4.4482216, "lbf": 4.4482216, "kip": 4448.2216,
              "kips": 4448.2216},
    "stress": {"pa": 1, "kpa": 1e3, "mpa": 1e6, "gpa": 1e9, "psi": 6894.7573, "ksi": 6.8947573e6, "psf": 47.880259,
               "ksf": 47880.259, "bar": 1e5},
    "line load": {"n/m": 1, "kn/m": 1e3, "plf": 14.593903, "klf": 14593.903, "lb/ft": 14.593903},
    "moment": {"nm": 1, "knm": 1e3, "kn-m": 1e3, "kn.m": 1e3, "kip-ft": 1355.8179, "k-ft": 1355.8179, "lb-ft": 1.3558179},
    "flow": {"l/s": 0.001, "m3/h": 1 / 3600, "m3/s": 1, "gpm": 6.3090196e-5, "cfs": 0.028316847, "cfm": 4.7194745e-4},
    "power": {"w": 1, "kw": 1e3, "mw": 1e6, "hp": 745.69987, "btu/h": 0.29307107, "mbh": 293.07107},
    "cooling": {"tons": 1, "ton": 1},  # not converted: tons are also a weight
    "voltage": {"v": 1, "kv": 1e3}, "current": {"a": 1, "ka": 1e3},
    "time": {"s": 1, "sec": 1, "min": 60, "h": 3600, "hr": 3600, "hrs": 3600},
}
UNITS = {unit: (kind, factor) for kind, units in _FACTORS.items() for unit, factor in units.items()}
SHORT = {
    "qty": "quantity", "no": "number", "num": "number", "nr": "number", "dia": "diameter", "elev": "elevation", "el": "elevation",
    "temp": "temperature", "len": "length", "lgth": "length", "wt": "weight", "amt": "amount", "desc": "description",
    "max": "maximum", "min": "minimum", "avg": "average", "ave": "average", "req": "required", "reqd": "required",
    "cap": "capacity", "thk": "thickness", "ht": "height", "wd": "width", "vol": "volume", "pres": "pressure",
    "press": "pressure", "vel": "velocity", "coeff": "coefficient", "id": "mark", "tag": "mark", "ref": "reference",
}
SMALL_WORDS = {"the", "of", "for", "and", "at", "in", "per", "a", "an", "to", "each", "value"}
MEASURE = re.compile(r"^\s*[$€£]?\s*([-+]?(?:\d[\d,]*\.?\d*|\.\d+))\s*(%|[a-z°\"'][\w°/.\"'²³-]*)?\s*$", re.I)


def unit_of(text: str) -> str:
    """Return a known unit written as `text`, or an empty string."""
    unit = text.strip(" .()[]").lower().replace("²", "2").replace("³", "3").replace("^", "").replace("·", ".")
    return unit if unit in UNITS else ""


def label(value: Any) -> str:
    """Return lower-case words and numbers without punctuation."""
    return " ".join(re.sub(r"[^a-z0-9%]+", " ", str(value).lower()).split())


def heading(value: str) -> tuple[frozenset[str], str]:
    """Return a column heading's words, with common short forms written out, and its unit."""
    unit = ""
    for part in re.findall(r"[(\[]([^)\]]*)[)\]]", value):
        unit = unit or unit_of(part)
    words = re.sub(r"[(\[][^)\]]*[)\]]", " ", value)
    if not unit:
        last = re.search(r"(?:,|\s-|_|\s)\s*([^\W_][^\W_]*(?:[/.²³^-][\w²³]*)*)\s*$", words)
        # A bare final letter or "in" is more often a name or a word than a unit.
        if last and unit_of(last.group(1)) and (len(last.group(1)) > 1 and last.group(1).lower() not in ("in", "min")):
            unit, words = unit_of(last.group(1)), words[:last.start()]
    words = re.sub(r"(?<=[a-z]{2})(?=[A-Z][a-z])", " ", words)  # DesignLoad
    names = [SHORT.get(word, word) for word in label(words).split()]
    return frozenset(name for name in names if name not in SMALL_WORDS), unit


def measure(value: Any) -> tuple[float, str] | None:
    """Return a number and its unit, or None for anything else."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value), ""
    match = MEASURE.match(str(value))
    if not match:
        return None
    return float(match.group(1).replace(",", "")), unit_of(match.group(2) or "")


def decimals(value: Any) -> int:
    match = re.search(r"\.(\d+)", str(value))
    return len(match.group(1)) if match else 0


def same_quantity(first: Any, second: Any, first_unit: str = "", second_unit: str = "") -> bool:
    """Compare two cells to the precision shown, converting known units of one kind."""
    one, two = measure(first), measure(second)
    if one is None or two is None:
        return item_key(first) == item_key(second)
    a, b = one[0], two[0]
    unit_a, unit_b = one[1] or first_unit, two[1] or second_unit
    room_a, room_b = 0.501 * 10 ** -decimals(first), 0.501 * 10 ** -decimals(second)
    if unit_a and unit_b and unit_a != unit_b and UNITS[unit_a][0] == UNITS[unit_b][0]:
        scale_a, scale_b = UNITS[unit_a][1], UNITS[unit_b][1]
        return abs(a * scale_a - b * scale_b) <= max(room_a * scale_a, room_b * scale_b) + 0.001 * abs(a * scale_a)
    return abs(a - b) <= max(room_a, room_b) + 1e-9 * abs(a)


def item_key(value: Any) -> str:
    """Return a name without case, separators or leading zeros, so CT-01, ct 1 and CT1 agree."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:g}"
    text = str(value).strip().casefold()
    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", text):
        return f"{float(text):g}"
    return re.sub(r"(?<!\d)0+(?=\d)", "", re.sub(r"[\s_\-./#]+", "", text))
