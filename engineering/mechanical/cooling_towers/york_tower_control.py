"""Variable-speed YorkCalc control for a fixed condenser heat load."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from engineering.common.validation import InputError
from engineering.mechanical.cooling_towers.york_tower import _approach_c, _calculate_point


def _solve_bracketed(function: Callable[[float], float], low: float, high: float, label: str) -> float:
    left = function(low)
    right = function(high)
    if not math.isfinite(left) or not math.isfinite(right):
        raise InputError(f"{label} residual is not finite")
    if abs(left) <= 1e-10:
        return low
    if abs(right) <= 1e-10:
        return high
    if (left < 0) == (right < 0):
        raise InputError(f"{label} solution is not bracketed")
    for _ in range(100):
        middle = (low + high) / 2
        residual = function(middle)
        if not math.isfinite(residual):
            raise InputError(f"{label} residual is not finite")
        if abs(residual) <= 1e-10 or high - low <= 1e-10:
            return middle
        if (residual < 0) == (left < 0):
            low, left = middle, residual
        else:
            high = middle
    raise InputError(f"{label} did not converge")


def control_york_tower(
    model: list[float],
    *,
    wet_bulb_f: float,
    heat_rejection_btuh: float,
    water_flow_gpm: float,
    nominal_cell_flow_gpm: float,
    cells_in_service: int,
    setpoint_f: float,
    minimum_air_ratio: float,
    free_convection_fraction: float,
) -> dict[str, Any]:
    """Solve fixed-load tower fan control; caller supplies and validates equipment inputs."""
    water_ratio = water_flow_gpm / (cells_in_service * nominal_cell_flow_gpm)
    range_f = heat_rejection_btuh / (500 * water_flow_gpm)
    range_c = range_f * 5 / 9
    wet_bulb_c = (wet_bulb_f - 32) * 5 / 9
    model_wb_c = min(max(wet_bulb_c, model[0]), model[1])
    setpoint_c = (setpoint_f - 32) * 5 / 9
    inlet_c = setpoint_c + range_c
    if not model[6] <= water_ratio <= model[7]:
        raise InputError("water flow ratio is outside the YorkCalc object limits")
    if not model[2] <= range_c <= model[3]:
        raise InputError("temperature range is outside the YorkCalc object limits")
    if not 0 <= free_convection_fraction < minimum_air_ratio <= 1:
        raise InputError("free-convection fraction must be non-negative and below minimum fan airflow")

    def outlet_c(air: float) -> float:
        def residual(candidate_range: float) -> float:
            return (
                model_wb_c + _approach_c(model, model_wb_c, candidate_range, water_ratio, air)
                + candidate_range - inlet_c
            )

        full_range = _solve_bracketed(residual, 0.001, max(model[3], 22.2222), "tower range")
        return inlet_c - min(full_range, model[3])

    full_outlet = outlet_c(1.0)
    if full_outlet >= setpoint_c:
        point = _calculate_point({
            "coefficient_path": "validated model", "object_name": "validated model", "evidence": "scenario",
            "wet_bulb_f": wet_bulb_f, "heat_rejection_btuh": heat_rejection_btuh,
            "water_flow_gpm": water_flow_gpm, "nominal_cell_flow_gpm": nominal_cell_flow_gpm,
            "cells_in_service": cells_in_service, "air_flow_ratio": 1.0,
        }, model)
        return {
            **point, "regime": "full", "setpoint_f": setpoint_f,
            "setpoint_met": point["supply_f"] <= setpoint_f + 1e-8,
            "fan_plr": 1.0, "fan_power_ratio": 1.0,
        }

    free_outlet = inlet_c - free_convection_fraction * (inlet_c - full_outlet)
    if free_outlet <= setpoint_c:
        regime = "free_convection"
        air = free_convection_fraction
        fan_plr = 0.0
        power_ratio = 0.0
    else:
        min_outlet = outlet_c(minimum_air_ratio)
        if not full_outlet <= min_outlet <= free_outlet:
            raise InputError("tower outputs are not ordered by fan capacity")
        if min_outlet < setpoint_c:
            regime = "cycling"
            fan_plr = (free_outlet - setpoint_c) / (free_outlet - min_outlet)
            air = fan_plr * minimum_air_ratio + (1 - fan_plr) * free_convection_fraction
            power_ratio = fan_plr * minimum_air_ratio**3
            if water_ratio / minimum_air_ratio > model[8]:
                raise InputError("liquid-to-gas ratio exceeds the YorkCalc limit during fan-on cycling")
        else:
            regime = "modulating"
            target_approach = setpoint_c - wet_bulb_c
            air = _solve_bracketed(
                lambda speed: target_approach - _approach_c(model, model_wb_c, range_c, water_ratio, speed),
                minimum_air_ratio, 1.0, "fan airflow",
            )
            fan_plr = 1.0
            power_ratio = air**3
    actual_approach_c = setpoint_c - wet_bulb_c
    if not model[4] <= actual_approach_c <= model[5]:
        raise InputError("actual approach is outside the YorkCalc object limits")
    if air <= 0 or water_ratio / air > model[8]:
        raise InputError("liquid-to-gas ratio exceeds the YorkCalc object limit")
    return {
        "regime": regime,
        "setpoint_f": setpoint_f,
        "setpoint_met": True,
        "supply_f": setpoint_f,
        "return_f": setpoint_f + range_f,
        "range_f": range_f,
        "approach_f": setpoint_f - wet_bulb_f,
        "water_flow_ratio": water_ratio,
        "liquid_to_gas_ratio": water_ratio / air,
        "model_wet_bulb_f": model_wb_c * 9 / 5 + 32,
        "wet_bulb_clamped": model_wb_c != wet_bulb_c,
        "air_flow_ratio": air,
        "fan_plr": fan_plr,
        "fan_power_ratio": power_ratio,
    }
