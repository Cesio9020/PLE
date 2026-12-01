"""A bounded steady-state YorkCalc tower point from caller-supplied IDF data."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite number")
    return result


def _object_from_idf(content: bytes, name: str) -> list[float]:
    try:
        source = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("coefficient file must be UTF-8") from exc
    source = "\n".join(line.split("!", 1)[0] for line in source.splitlines())
    matches = []
    for obj in source.split(";"):
        fields = [part.strip() for part in obj.split(",")]
        if len(fields) >= 2 and fields[0].casefold() == "coolingtowerperformance:yorkcalc":
            if fields[1].casefold() == name.casefold():
                matches.append(fields)
    if len(matches) != 1:
        raise InputError(f"expected exactly one YorkCalc object named {name!r}, found {len(matches)}")
    fields = matches[0]
    if len(fields) != 38:
        raise InputError("YorkCalc object must contain nine limits and 27 coefficients")
    try:
        values = [float(value) for value in fields[2:]]
    except ValueError as exc:
        raise InputError("YorkCalc limits and coefficients must be numbers") from exc
    if not all(math.isfinite(value) for value in values):
        raise InputError("YorkCalc limits and coefficients must be finite")
    return values


def _validate_model(values: list[float]) -> None:
    wb_min, wb_max, range_min, range_max, approach_min, approach_max, water_min, water_max, lg_max = values[:9]
    if not (wb_min < wb_max and 0 < range_min < range_max and 0 < approach_min < approach_max
            and 0 < water_min < water_max and lg_max > 0):
        raise InputError("YorkCalc object has invalid limits")


def _approach_c(model: list[float], wet_bulb_c: float, range_c: float, water_ratio: float, air_ratio: float) -> float:
    lg_ratio = water_ratio / air_ratio
    coefficients = model[9:]
    try:
        approach = sum(
            coefficients[9 * g + 3 * r + w] * lg_ratio**g * range_c**r * wet_bulb_c**w
            for g in range(3) for r in range(3) for w in range(3)
        )
    except OverflowError as exc:
        raise InputError("YorkCalc approach calculation overflowed") from exc
    if not math.isfinite(approach):
        raise InputError("YorkCalc approach calculation is not finite")
    return approach


def calculate_york_tower_point(data: object, coefficient_file: bytes) -> dict[str, Any]:
    """Evaluate one fixed-load, fixed-airflow point, without controls or chiller simulation."""
    data = mapping(data, "input")
    name = text(data.get("object_name"), "object_name")
    coefficients = _object_from_idf(coefficient_file, name)
    return _calculate_point(data, coefficients)


def _calculate_point(data: object, limits_and_coefficients: list[float]) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {
        "coefficient_path", "object_name", "evidence", "wet_bulb_f", "heat_rejection_btuh",
        "water_flow_gpm", "nominal_cell_flow_gpm", "cells_in_service", "air_flow_ratio",
    }
    check_keys(data, keys, keys, "input")
    path = text(data["coefficient_path"], "coefficient_path")
    name = text(data["object_name"], "object_name")
    evidence = text(data["evidence"], "evidence")
    wet_bulb_f = _finite(data["wet_bulb_f"], "wet_bulb_f")
    heat = number(data["heat_rejection_btuh"], "heat_rejection_btuh")
    flow = number(data["water_flow_gpm"], "water_flow_gpm")
    nominal = number(data["nominal_cell_flow_gpm"], "nominal_cell_flow_gpm")
    cells = data["cells_in_service"]
    if isinstance(cells, bool) or not isinstance(cells, int) or cells < 1:
        raise InputError("cells_in_service must be a positive integer")
    air_ratio = number(data["air_flow_ratio"], "air_flow_ratio")
    if air_ratio > 1:
        raise InputError("air_flow_ratio must not exceed 1")
    wb_min, wb_max, range_min, range_max, approach_min, approach_max, water_min, water_max, lg_max = (
        limits_and_coefficients[:9]
    )
    _validate_model(limits_and_coefficients)
    wet_bulb_c = (wet_bulb_f - 32) * 5 / 9
    capped_wb_c = min(max(wet_bulb_c, wb_min), wb_max)
    range_f = heat / (500 * flow)
    range_c = range_f * 5 / 9
    try:
        water_ratio = flow / (cells * nominal)
    except OverflowError as exc:
        raise InputError("cell count and nominal flow produce an invalid water ratio") from exc
    lg_ratio = water_ratio / air_ratio
    if not water_min <= water_ratio <= water_max:
        raise InputError("water flow ratio is outside the YorkCalc object limits")
    if not range_min <= range_c <= range_max:
        raise InputError("temperature range is outside the YorkCalc object limits")
    if lg_ratio > lg_max:
        raise InputError("liquid-to-gas ratio exceeds the YorkCalc object limit")
    approach_c = _approach_c(limits_and_coefficients, capped_wb_c, range_c, water_ratio, air_ratio)
    if not approach_min <= approach_c <= approach_max:
        raise InputError("model approach is outside the YorkCalc object limits")
    supply_f = capped_wb_c * 9 / 5 + 32 + approach_c * 9 / 5
    actual_approach_c = (supply_f - wet_bulb_f) * 5 / 9
    if not approach_min <= actual_approach_c <= approach_max:
        raise InputError("actual approach is outside the YorkCalc object limits")
    return {
        "status": "partial",
        "source": {"coefficient_path": path, "object_name": name, "evidence": evidence},
        "wet_bulb_f": wet_bulb_f,
        "model_wet_bulb_f": capped_wb_c * 9 / 5 + 32,
        "wet_bulb_clamped": capped_wb_c != wet_bulb_c,
        "heat_rejection_btuh": heat,
        "water_flow_gpm": flow,
        "water_flow_gpm_per_cell": flow / cells,
        "water_flow_ratio": water_ratio,
        "air_flow_ratio": air_ratio,
        "liquid_to_gas_ratio": lg_ratio,
        "range_f": range_f,
        "model_approach_f": approach_c * 9 / 5,
        "approach_f": supply_f - wet_bulb_f,
        "supply_f": supply_f,
        "return_f": supply_f + range_f,
        "limitations": (
            "Fixed heat-rejection load and fan airflow only. No controls, free convection, "
            "cycling, fan power, chiller heat rejection, water use, staging, annual "
            "simulation, equipment limits, sizing, or project compliance is established. "
            "The equilibrium uses the model's clamped wet bulb; verify its applicability."
        ),
    }
