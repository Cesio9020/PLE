"""Shared supplied-parameter wind velocity-pressure calculation."""

import math

from engineering.structural.steel_beams.beam_checks import InputError


def _velocity_pressure(values: dict[str, float], height: float) -> float:
    try:
        kz = values["kz_coefficient"] * (max(height, values["minimum_height_ft"]) / values["kz_reference_height_ft"]) ** values["kz_exponent"]
    except OverflowError as exc:
        raise InputError("velocity pressure is outside the supported numeric range") from exc
    ke = math.exp(-values["elevation_coefficient"] * values["ground_elevation_ft"])
    q = (values["pressure_constant"] * kz * values["kzt"] * values["kd"] * ke
         * values["wind_speed_mph"] * values["wind_speed_mph"])
    if not math.isfinite(q) or q <= 0:
        raise InputError("velocity pressure is outside the supported numeric range")
    return q
