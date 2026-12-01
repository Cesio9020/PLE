"""Saturated-exit tower evaporation using the project's psychrometric basis."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError


def _saturation_pressure_water(temperature_c: float) -> float:
    if not -100 <= temperature_c <= 200:
        raise InputError("psychrometric temperature is outside -100 to 200 deg C")
    kelvin = temperature_c + 273.15
    return math.exp(
        -5800.2206 / kelvin + 1.3914993 - 0.048640239 * kelvin
        + 0.000041764768 * kelvin**2 - 0.000000014452093 * kelvin**3
        + 6.5459673 * math.log(kelvin)
    )


def _saturated_humidity(temperature_c: float, pressure_pa: float) -> float:
    vapor = _saturation_pressure_water(temperature_c)
    if vapor >= pressure_pa - 1000:
        raise InputError("saturation pressure is too close to barometric pressure")
    return max(1e-5, 0.62198 * vapor / (pressure_pa - vapor))


def _enthalpy(temperature_c: float, humidity: float) -> float:
    return 1004.84 * temperature_c + max(humidity, 1e-5) * (2500940 + 1858.95 * temperature_c)


def saturated_exit_evaporation(
    *, wet_bulb_f: float, dry_bulb_f: float, pressure_pa: float,
    heat_rejection_btuh: float, design_air_cfm_per_cell: float,
    cells_on: int, air_flow_ratio: float,
) -> dict[str, Any]:
    """Calculate evaporation and trace properties for one operating bin."""
    values = (wet_bulb_f, dry_bulb_f, pressure_pa, heat_rejection_btuh, design_air_cfm_per_cell, air_flow_ratio)
    if not all(math.isfinite(value) for value in values):
        raise InputError("saturated-exit inputs must be finite")
    dry_c = (dry_bulb_f - 32) * 5 / 9
    wet_c = (wet_bulb_f - 32) * 5 / 9
    if not -100 <= dry_c <= 200 or not -100 <= wet_c <= dry_c:
        raise InputError("air temperatures must be within -100 to 200 deg C and wet bulb at most dry bulb")
    if pressure_pa <= 1000:
        raise InputError("barometric pressure must exceed 1000 Pa")
    if cells_on < 1 or not 0 < air_flow_ratio <= 1 or design_air_cfm_per_cell <= 0 or heat_rejection_btuh <= 0:
        raise InputError("operating saturated-exit calculation requires positive heat and airflow ratio in (0, 1]")
    vapor = _saturation_pressure_water(wet_c)
    if vapor >= pressure_pa - 1000:
        raise InputError("wet-bulb saturation pressure is too close to barometric pressure")
    wet_humidity = 0.62198 * vapor / (pressure_pa - vapor)
    inlet_humidity = (
        (2501 - 2.381 * wet_c) * wet_humidity - (dry_c - wet_c)
    ) / (2501 + 1.805 * dry_c - 4.186 * wet_c)
    humidity_fallback = inlet_humidity < 0
    if humidity_fallback:
        dry_vapor = 0.0001 * _saturation_pressure_water(dry_c)
        inlet_humidity = max(1e-5, 0.62198 * dry_vapor / max(pressure_pa - dry_vapor, 1000))
    density_air = pressure_pa / (287 * (dry_c + 273.15) * (1 + 1.6077687 * max(inlet_humidity, 1e-5)))
    air_mass = design_air_cfm_per_cell * cells_on * air_flow_ratio * 0.0004719474432 * density_air
    if not math.isfinite(air_mass) or air_mass <= 0:
        raise InputError("air mass flow must be finite and positive")
    inlet_enthalpy = _enthalpy(wet_c, _saturated_humidity(wet_c, pressure_pa))
    outlet_enthalpy = inlet_enthalpy + heat_rejection_btuh / 3.412141633 / air_mass
    if not math.isfinite(outlet_enthalpy):
        raise InputError("outlet enthalpy is not finite")

    low, high = wet_c, 200.0
    for _ in range(80):
        mid = (low + high) / 2
        if _saturation_pressure_water(mid) < pressure_pa - 1000:
            low = mid
        else:
            high = mid
    upper = low - 1e-7
    if upper <= wet_c or _enthalpy(upper, _saturated_humidity(upper, pressure_pa)) < outlet_enthalpy:
        raise InputError("outlet saturated state is outside the supported pressure and temperature range")
    low, high = wet_c, upper
    for _ in range(80):
        mid = (low + high) / 2
        if _enthalpy(mid, _saturated_humidity(mid, pressure_pa)) < outlet_enthalpy:
            low = mid
        else:
            high = mid
    outlet_c = (low + high) / 2
    outlet_humidity = (outlet_enthalpy - 1004.84 * outlet_c) / (2500940 + 1858.95 * outlet_c)
    average_c = max((dry_c + outlet_c) / 2, 4)
    if average_c > 100:
        raise InputError("water-density correlation is outside its supported 4 to 100 deg C range")
    water_density = 1000 * (
        1 - (average_c + 288.9414) / (508929.2 * (average_c + 68.12963)) * (average_c - 3.9863)**2
    )
    specific_in = inlet_humidity / (1 + inlet_humidity)
    specific_out = outlet_humidity / (1 + outlet_humidity)
    evaporation_clamped = specific_out < specific_in
    evaporation_gpm = max(0.0, air_mass * (specific_out - specific_in) / water_density) * 60000 / 3.785411784
    if not math.isfinite(evaporation_gpm):
        raise InputError("saturated-exit evaporation is not finite")
    return {
        "evaporation_gpm": evaporation_gpm,
        "inlet_humidity_ratio": inlet_humidity,
        "inlet_humidity_fallback": humidity_fallback,
        "evaporation_clamped": evaporation_clamped,
        "below_freezing_saturation": wet_c < 0 or outlet_c < 0,
        "air_mass_flow_kg_s": air_mass,
        "inlet_enthalpy_j_kg": inlet_enthalpy,
        "outlet_enthalpy_j_kg": outlet_enthalpy,
        "outlet_saturation_c": outlet_c,
        "outlet_humidity_ratio": outlet_humidity,
        "water_density_kg_m3": water_density,
    }
