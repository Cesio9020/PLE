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
    check_keys(data, {"coefficient_path", "object_name"}, keys, "input")
    path = text(data["coefficient_path"], "coefficient_path")
    name = text(data["object_name"], "object_name")
    optional = ("evidence", "wet_bulb_f", "heat_rejection_btuh", "water_flow_gpm",
                "nominal_cell_flow_gpm", "cells_in_service", "air_flow_ratio")
    missing_inputs = [key for key in optional if data.get(key) is None]
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    wet_bulb_f = _finite(data["wet_bulb_f"], "wet_bulb_f") if data.get("wet_bulb_f") is not None else None
    heat = number(data["heat_rejection_btuh"], "heat_rejection_btuh") if data.get("heat_rejection_btuh") is not None else None
    flow = number(data["water_flow_gpm"], "water_flow_gpm") if data.get("water_flow_gpm") is not None else None
    nominal = (number(data["nominal_cell_flow_gpm"], "nominal_cell_flow_gpm")
               if data.get("nominal_cell_flow_gpm") is not None else None)
    cells = data.get("cells_in_service")
    if cells is not None and (isinstance(cells, bool) or not isinstance(cells, int) or cells < 1):
        raise InputError("cells_in_service must be a positive integer")
    air_ratio = number(data["air_flow_ratio"], "air_flow_ratio") if data.get("air_flow_ratio") is not None else None
    if air_ratio is not None and air_ratio > 1:
        raise InputError("air_flow_ratio must not exceed 1")
    wb_min, wb_max, range_min, range_max, approach_min, approach_max, water_min, water_max, lg_max = (
        limits_and_coefficients[:9]
    )
    _validate_model(limits_and_coefficients)
    wet_bulb_c = (wet_bulb_f - 32) * (5 / 9) if wet_bulb_f is not None else None
    if wet_bulb_c is not None and not math.isfinite(wet_bulb_c):
        raise InputError("wet bulb conversion is not finite")
    capped_wb_c = min(max(wet_bulb_c, wb_min), wb_max) if wet_bulb_c is not None else None
    range_f = heat / (500 * flow) if heat is not None and flow is not None else None
    range_c = range_f * (5 / 9) if range_f is not None else None
    try:
        per_cell = flow / cells if flow is not None and cells is not None else None
        water_ratio = (flow / (cells * nominal)
                       if flow is not None and cells is not None and nominal is not None else None)
    except OverflowError as exc:
        raise InputError("cell count and nominal flow produce an invalid water ratio") from exc
    lg_ratio = water_ratio / air_ratio if water_ratio is not None and air_ratio is not None else None
    if water_ratio is not None and not water_min <= water_ratio <= water_max:
        raise InputError("water flow ratio is outside the YorkCalc object limits")
    if range_c is not None and not range_min <= range_c <= range_max:
        raise InputError("temperature range is outside the YorkCalc object limits")
    if lg_ratio is not None and lg_ratio > lg_max:
        raise InputError("liquid-to-gas ratio exceeds the YorkCalc object limit")
    approach_c = (_approach_c(limits_and_coefficients, capped_wb_c, range_c, water_ratio, air_ratio)
                  if capped_wb_c is not None and range_c is not None
                  and water_ratio is not None and air_ratio is not None else None)
    if approach_c is not None and not approach_min <= approach_c <= approach_max:
        raise InputError("model approach is outside the YorkCalc object limits")
    supply_f = (capped_wb_c * 9 / 5 + 32 + approach_c * 9 / 5
                if capped_wb_c is not None and approach_c is not None else None)
    actual_approach_c = ((supply_f - wet_bulb_f) * 5 / 9
                         if supply_f is not None and wet_bulb_f is not None else None)
    if actual_approach_c is not None and not approach_min <= actual_approach_c <= approach_max:
        raise InputError("actual approach is outside the YorkCalc object limits")
    return {
        "status": "partial",
        "source": {"coefficient_path": path, "object_name": name, "evidence": evidence},
        "wet_bulb_f": wet_bulb_f,
        "model_wet_bulb_f": capped_wb_c * 9 / 5 + 32 if capped_wb_c is not None else None,
        "wet_bulb_clamped": capped_wb_c != wet_bulb_c if wet_bulb_c is not None else None,
        "heat_rejection_btuh": heat,
        "water_flow_gpm": flow,
        "water_flow_gpm_per_cell": per_cell,
        "water_flow_ratio": water_ratio,
        "air_flow_ratio": air_ratio,
        "liquid_to_gas_ratio": lg_ratio,
        "range_f": range_f,
        "model_approach_f": approach_c * 9 / 5 if approach_c is not None else None,
        "approach_f": supply_f - wet_bulb_f if supply_f is not None and wet_bulb_f is not None else None,
        "supply_f": supply_f,
        "return_f": supply_f + range_f if supply_f is not None and range_f is not None else None,
        "missing_inputs": missing_inputs,
        "limitations": (
            "Fixed heat-rejection load and fan airflow only. No controls, free convection, "
            "cycling, fan power, chiller heat rejection, water use, staging, annual "
            "simulation, equipment limits, sizing, or project compliance is established. "
            "The equilibrium uses the model's clamped wet bulb; verify its applicability."
        ),
    }
