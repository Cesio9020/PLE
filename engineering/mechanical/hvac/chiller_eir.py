"""Water-cooled Electric:EIR point model based on the adopted EnergyPlus sources.

EnergyPlus is copyright The Board of Trustees of the University of Illinois and
other contributors; see engineering/mechanical/EnergyPlus_LICENSE.txt.
The caller supplies the IDF bytes and, when needed, HVAC::SmallLoad in watts.
The latter is referenced, but not defined, in the supplied chiller source.

``calculate_chiller_eir(idf_bytes, name, leaving_chilled_water_c,
entering_condenser_water_c, load_w, *, small_load_w=None)`` returns a dict.
The load is nonnegative cooling demand per machine. Curve inputs and optional
outputs are clamped as in CurveManager; clamp details are returned. This is a
steady point, not a plant simulation: sufficient flow and the given leaving
temperature are assumed; heat recovery, thermosiphon, faults, auxiliaries,
plant staging and equipment warranty/flow limits are not modelled. Capacity is
the temperature-modified reference capacity, not multiplied by maximum PLR.
Demand exceeding the maximum PLR is rejected because the reference then
changes the actual leaving temperature, which requires plant flow information.
"""

from __future__ import annotations

import math

from engineering.common.validation import InputError, number, text


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite number")
    try:
        value = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be finite") from exc
    if not math.isfinite(value):
        raise InputError(f"{label} must be finite")
    return value


def _objects(data: bytes) -> list[list[str]]:
    if not isinstance(data, bytes):
        raise InputError("idf_bytes must be bytes")
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("IDF must be UTF-8 encoded") from exc
    objects, fields, token = [], [], []
    quote = None
    comment = False
    for ch in source:
        if comment:
            if ch in "\r\n":
                comment = False
                token.append(" ")
            continue
        if quote:
            if ch == quote:
                quote = None
            else:
                token.append(ch)
        elif ch == "!":
            comment = True
        elif ch in "'\"":
            quote = ch
        elif ch in ",;":
            fields.append("".join(token).strip())
            token = []
            if ch == ";":
                objects.append(fields)
                fields = []
        else:
            token.append(ch)
    if quote or fields or "".join(token).strip():
        raise InputError("IDF contains an unterminated object or quote")
    return objects


def _find(objects: list[list[str]], kind: str, name: str) -> list[str]:
    matches = [o for o in objects if len(o) > 1 and o[0].casefold() == kind.casefold()
               and o[1].casefold() == name.casefold()]
    if len(matches) != 1:
        raise InputError(f"expected exactly one {kind} named {name!r}, found {len(matches)}")
    if kind.casefold().startswith("curve:") and sum(
        1 for o in objects if len(o) > 1 and o[0].casefold().startswith("curve:")
        and o[1].casefold() == name.casefold()
    ) != 1:
        raise InputError(f"curve name {name!r} is duplicated across curve types")
    return matches[0]


def _num(fields: list[str], index: int, label: str) -> float:
    try:
        result = float(fields[index])
    except (IndexError, ValueError) as exc:
        raise InputError(f"{label} must be an explicit numeric IDF field") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be finite")
    return result


def _curve(objects: list[list[str]], kind: str, name: str, inputs: tuple[float, ...]) -> dict:
    curve = _find(objects, kind, name)
    n = 6 if len(inputs) == 2 else 3
    coefficients = [_num(curve, i, f"{name} coefficient {i}") for i in range(2, 2 + n)]
    start = 2 + n
    bounds = [(_num(curve, start + 2 * i, f"{name} input minimum"),
               _num(curve, start + 2 * i + 1, f"{name} input maximum"))
              for i in range(len(inputs))]
    if any(lo > hi for lo, hi in bounds):
        raise InputError(f"{name} has reversed input limits")
    used = [max(lo, min(x, hi)) for x, (lo, hi) in zip(inputs, bounds)]
    out_index = start + 2 * len(inputs)
    lower = _num(curve, out_index, f"{name} output minimum") if len(curve) > out_index and curve[out_index] else None
    upper = _num(curve, out_index + 1, f"{name} output maximum") if len(curve) > out_index + 1 and curve[out_index + 1] else None
    if lower is not None and upper is not None and lower > upper:
        raise InputError(f"{name} has reversed output limits")
    x = used[0]
    c = coefficients
    value = c[0] + x * (c[1] + x * c[2])
    if len(used) == 2:
        y = used[1]
        value += y * (c[3] + y * c[4]) + x * y * c[5]
    if not math.isfinite(value):
        raise InputError(f"{name} curve calculation overflowed")
    raw = value
    if lower is not None:
        value = max(value, lower)
    if upper is not None:
        value = min(value, upper)
    return {"name": curve[1], "inputs": inputs, "used_inputs": tuple(used),
            "input_limits": tuple(bounds), "raw_output": raw, "output": value,
            "output_limited": value != raw}


def calculate_chiller_eir(
    idf_bytes: bytes, name: str, leaving_chilled_water_c: float,
    entering_condenser_water_c: float, load_w: float, *, small_load_w: float | None = None,
) -> dict:
    """Evaluate one water-cooled chiller; all capacities and powers are in W."""
    return _calculate_chiller_eir(
        _objects(idf_bytes), name, leaving_chilled_water_c,
        entering_condenser_water_c, load_w, small_load_w=small_load_w,
    )


def _calculate_chiller_eir(
    objects: list[list[str]], name: str, leaving_chilled_water_c: float,
    entering_condenser_water_c: float, load_w: float, *, small_load_w: float | None = None,
) -> dict:
    name = text(name, "name")
    x = _finite(leaving_chilled_water_c, "leaving_chilled_water_c")
    y = _finite(entering_condenser_water_c, "entering_condenser_water_c")
    load = number(load_w, "load_w", allow_zero=True)
    threshold = None if small_load_w is None else number(small_load_w, "small_load_w", allow_zero=True)
    ch = _find(objects, "Chiller:Electric:EIR", name)
    if len(ch) < 25:
        raise InputError("chiller must explicitly supply fields through design heat recovery flow")
    if any(ch[25:]):
        raise InputError("extended chiller fields are unsupported; heat recovery or thermosiphon may be active")
    if ch[19].casefold() != "watercooled":
        raise InputError("only WaterCooled chillers are supported")
    ref_cap = _num(ch, 2, "reference capacity")
    cop = _num(ch, 3, "reference COP")
    min_plr, max_plr, opt_plr, unload = (_num(ch, i, "part-load ratio") for i in range(11, 15))
    fraction = _num(ch, 21, "compressor heat rejection fraction")
    low_temp = _num(ch, 22, "leaving chilled water lower temperature limit")
    recovery = _num(ch, 24, "design heat recovery flow")
    if ref_cap <= 0 or cop <= 0:
        raise InputError("reference capacity and COP must be positive")
    if not 0 <= min_plr <= unload <= max_plr or max_plr <= 0 or not min_plr <= opt_plr <= max_plr:
        raise InputError("invalid minimum, maximum, optimum, or unloading part-load ratios")
    if not 0 <= fraction <= 1 or recovery != 0:
        raise InputError("compressor heat fraction must be in [0,1] and heat recovery must be zero")
    if x < low_temp:
        raise InputError("leaving chilled water temperature is below the chiller lower limit")
    cap = _curve(objects, "Curve:Biquadratic", ch[8], (x, y))
    eir_t = _curve(objects, "Curve:Biquadratic", ch[9], (x, y))
    # Resolve and validate the PLR curve even when the machine is off.
    eir_plr = _curve(objects, "Curve:Quadratic", ch[10], (0.0,))
    cap_modifier = max(0.0, cap["output"])
    available = ref_cap * cap_modifier
    max_load = available * max_plr
    if not math.isfinite(max_load):
        raise InputError("available capacity calculation overflowed")
    if load > max_load:
        raise InputError("load exceeds maximum PLR capacity; actual leaving temperature requires plant flow")
    cycling = 0.0
    load_plr = 0.0
    operating_plr = 0.0
    raw_false = 0.0
    false_load: float | None = 0.0
    power = 0.0
    if load > 0:
        load_plr = load / available
        cycling = min(1.0, load_plr / min_plr) if load_plr < min_plr else 1.0
        operating_plr = max(load_plr, unload)
        raw_false = available * operating_plr * cycling - load
        if raw_false > 0:
            false_load = None if threshold is None else raw_false if raw_false >= threshold else 0.0
        eir_plr = _curve(objects, "Curve:Quadratic", ch[10], (operating_plr,))
        power = available / cop * max(0.0, eir_t["output"]) * max(0.0, eir_plr["output"]) * cycling
    condenser = load + false_load + fraction * power if false_load is not None else None
    if not math.isfinite(raw_false) or not math.isfinite(power) or (
            condenser is not None and not math.isfinite(condenser)):
        raise InputError("point calculation overflowed")
    warnings = []
    if cap["output"] < 0:
        warnings.append("Negative capacity modifier reset to zero by the reference model.")
    if eir_t["output"] < 0:
        warnings.append("Negative temperature EIR modifier reset to zero by the reference model.")
    if load and eir_plr["output"] < 0:
        warnings.append("Negative part-load EIR modifier reset to zero by the reference model.")
    for curve in (cap, eir_t, eir_plr if load else None):
        if curve is not None and curve["inputs"] != curve["used_inputs"]:
            warnings.append(f"Curve {curve['name']} input was clamped to its bounds.")
        if curve is not None and curve["output_limited"]:
            warnings.append(f"Curve {curve['name']} output was clamped to its bounds.")
    return {
        "chiller_name": ch[1], "reference_capacity_w": ref_cap,
        "available_capacity_w": available, "maximum_load_w": max_load,
        "requested_load_w": load, "evaporator_load_w": load,
        "load_part_load_ratio": load_plr, "operating_part_load_ratio": operating_plr,
        "cycling_ratio": cycling, "false_load_w": false_load, "compressor_power_w": power,
        "potential_false_load_w": max(0.0, raw_false),
        "missing_inputs": ["small_load_w"] if false_load is None else [],
        "condenser_heat_rejection_w": condenser, "compressor_heat_fraction": fraction,
        "capacity_modifier": cap_modifier,
        "eir_temperature_modifier": max(0.0, eir_t["output"]),
        "eir_part_load_modifier": max(0.0, eir_plr["output"]) if load else None,
        "curves": {"capacity": cap, "eir_temperature": eir_t, "eir_part_load": eir_plr if load else None},
        "warnings": warnings,
        "assumptions": (
            "Sufficient flow; actual leaving temperature equals the supplied setpoint.",
            "No heat recovery, thermosiphon, faults, plant staging, or auxiliary power.",
            "Curve clamping does not establish equipment warranty or flow-limit compliance.",
            "Negative performance modifiers are reset to zero as in EnergyPlus.",
        ),
    }
