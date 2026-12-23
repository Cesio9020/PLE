"""Annual YorkCalc scenario evaluation with explicit chiller and fan inputs."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.mechanical.hvac.chiller_eir import _calculate_chiller_eir, _objects
from engineering.mechanical.cooling_towers.tower_water import saturated_exit_evaporation
from engineering.mechanical.cooling_towers.york_tower import _calculate_point, _finite, _object_from_idf, _validate_model
from engineering.mechanical.cooling_towers.york_tower_control import control_york_tower


def _count(value: object, label: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise InputError(f"{label} must be an integer of at least {minimum}")
    return value


def _efficiency(value: object, label: str) -> float:
    result = number(value, label)
    if result > 1:
        raise InputError(f"{label} must be a fraction no greater than 1")
    return result


def calculate_york_tower_annual(
    data: object, coefficient_file: bytes, chiller_file: bytes | None = None,
) -> dict[str, Any]:
    """Evaluate annual bins, optionally coupling chiller and tower controls."""
    data = mapping(data, "input")
    keys = {
        "coefficient_path", "object_name", "evidence", "expected_hours",
        "chillers_installed", "cells_installed", "design_water_flow_gpm",
        "nominal_cell_flow_gpm", "minimum_cell_flow_gpm", "maximum_cell_flow_gpm",
        "fan_shaft_hp_per_cell", "minimum_fan_air_flow_ratio",
        "fan_motor_efficiency", "fan_drive_efficiency",
        "pump", "scenarios",
    }
    check_keys(data, keys, keys | {"reset_control", "chiller_model", "water_balance", "heat_balance_review"}, "input")
    path = text(data["coefficient_path"], "coefficient_path")
    name = text(data["object_name"], "object_name")
    evidence = text(data["evidence"], "evidence")
    expected_hours = number(data["expected_hours"], "expected_hours")
    chillers = _count(data["chillers_installed"], "chillers_installed", 1)
    cells = _count(data["cells_installed"], "cells_installed", 1)
    design_flow = number(data["design_water_flow_gpm"], "design_water_flow_gpm")
    nominal_flow = number(data["nominal_cell_flow_gpm"], "nominal_cell_flow_gpm")
    min_flow = number(data["minimum_cell_flow_gpm"], "minimum_cell_flow_gpm")
    max_flow = number(data["maximum_cell_flow_gpm"], "maximum_cell_flow_gpm")
    if min_flow > max_flow:
        raise InputError("minimum_cell_flow_gpm exceeds maximum_cell_flow_gpm")
    fan_hp = number(data["fan_shaft_hp_per_cell"], "fan_shaft_hp_per_cell")
    min_air = number(data["minimum_fan_air_flow_ratio"], "minimum_fan_air_flow_ratio")
    if min_air > 1:
        raise InputError("minimum_fan_air_flow_ratio must not exceed 1")
    reset = None
    if "reset_control" in data:
        reset = mapping(data["reset_control"], "reset_control")
        reset_keys = {"floor_f", "wet_bulb_offset_f", "chiller_minimum_f", "free_convection_fraction"}
        check_keys(reset, reset_keys, reset_keys, "reset_control")
        floor = _finite(reset["floor_f"], "reset_control.floor_f")
        offset = _finite(reset["wet_bulb_offset_f"], "reset_control.wet_bulb_offset_f")
        chiller_min = _finite(reset["chiller_minimum_f"], "reset_control.chiller_minimum_f")
        free_fraction = number(
            reset["free_convection_fraction"], "reset_control.free_convection_fraction", allow_zero=True
        )
        if free_fraction >= min_air:
            raise InputError("free-convection fraction must be below minimum fan airflow")
    chiller_data = None
    if "chiller_model" in data:
        if reset is None:
            raise InputError("chiller_model requires reset_control")
        if chiller_file is None:
            raise InputError("chiller_model requires the chiller IDF file")
        chiller_data = mapping(data["chiller_model"], "chiller_model")
        chiller_keys = {"idf_path", "object_name", "leaving_chilled_water_f", "maximum_entering_f", "small_load_w"}
        check_keys(chiller_data, chiller_keys, chiller_keys, "chiller_model")
        chiller_path = text(chiller_data["idf_path"], "chiller_model.idf_path")
        chiller_name = text(chiller_data["object_name"], "chiller_model.object_name")
        chilled_water = _finite(chiller_data["leaving_chilled_water_f"], "chiller_model.leaving_chilled_water_f")
        max_entering = _finite(chiller_data["maximum_entering_f"], "chiller_model.maximum_entering_f")
        small_load = number(chiller_data["small_load_w"], "chiller_model.small_load_w", allow_zero=True)
        if max_entering < chiller_min:
            raise InputError("chiller_model.maximum_entering_f is below the chiller minimum")
        chiller_objects = _objects(chiller_file)
    elif chiller_file is not None:
        raise InputError("chiller IDF supplied without chiller_model")
    fan_motor_eff = _efficiency(data["fan_motor_efficiency"], "fan_motor_efficiency")
    fan_drive_eff = _efficiency(data["fan_drive_efficiency"], "fan_drive_efficiency")
    water = None
    if "water_balance" in data:
        water = mapping(data["water_balance"], "water_balance")
        water_keys = {"method", "cycles_of_concentration", "drift_percent_of_design_flow", "evidence"}
        check_keys(
            water, water_keys,
            water_keys | {"barometric_pressure_pa", "design_air_cfm_per_cell"}, "water_balance"
        )
        water_method = text(water["method"], "water_balance.method")
        if water_method not in {"LOSS-FACTOR", "SATURATED-EXIT"}:
            raise InputError("water_balance.method must be LOSS-FACTOR or SATURATED-EXIT")
        if water_method == "SATURATED-EXIT":
            check_keys(
                water, water_keys | {"barometric_pressure_pa", "design_air_cfm_per_cell"},
                water_keys | {"barometric_pressure_pa", "design_air_cfm_per_cell"}, "water_balance"
            )
            pressure_pa = number(water["barometric_pressure_pa"], "water_balance.barometric_pressure_pa")
            if pressure_pa <= 1000:
                raise InputError("water_balance.barometric_pressure_pa must exceed 1000")
            design_air = number(water["design_air_cfm_per_cell"], "water_balance.design_air_cfm_per_cell")
        elif "barometric_pressure_pa" in water or "design_air_cfm_per_cell" in water:
            raise InputError("airflow and pressure inputs require SATURATED-EXIT")
        cycles = number(water["cycles_of_concentration"], "water_balance.cycles_of_concentration")
        if cycles <= 1:
            raise InputError("water_balance.cycles_of_concentration must be greater than 1")
        drift_percent = number(
            water["drift_percent_of_design_flow"], "water_balance.drift_percent_of_design_flow", allow_zero=True
        )
        if drift_percent > 100:
            raise InputError("water_balance.drift_percent_of_design_flow must not exceed 100")
        water_evidence = text(water["evidence"], "water_balance.evidence")
    pump = mapping(data["pump"], "pump")
    pump_keys = {
        "reference_flow_gpm", "static_head_ft", "pipe_head_ft", "condenser_head_ft",
        "pump_efficiency", "motor_efficiency",
    }
    check_keys(pump, pump_keys, pump_keys, "pump")
    reference_flow = number(pump["reference_flow_gpm"], "pump.reference_flow_gpm")
    static_head = number(pump["static_head_ft"], "pump.static_head_ft", allow_zero=True)
    pipe_head = number(pump["pipe_head_ft"], "pump.pipe_head_ft", allow_zero=True)
    condenser_head = number(pump["condenser_head_ft"], "pump.condenser_head_ft", allow_zero=True)
    pump_eff = _efficiency(pump["pump_efficiency"], "pump.pump_efficiency")
    pump_motor_eff = _efficiency(pump["motor_efficiency"], "pump.motor_efficiency")
    scenarios = sequence(data["scenarios"], "scenarios")
    if not scenarios or len(scenarios) > 10000:
        raise InputError("scenarios must contain between 1 and 10000 entries")
    heat_review = None
    if "heat_balance_review" in data:
        heat_review = mapping(data["heat_balance_review"], "heat_balance_review")
        fields = {"evidence", "tolerance_btuh"}
        check_keys(heat_review, fields, fields | {"loads"}, "heat_balance_review")
        heat_evidence = text(heat_review["evidence"], "heat_balance_review.evidence")
        heat_tolerance = number(heat_review["tolerance_btuh"], "heat_balance_review.tolerance_btuh", allow_zero=True)
        loads = {}
        raw_loads = sequence(heat_review["loads"] if heat_review.get("loads") is not None else [],
                             "heat_balance_review.loads")
        if len(raw_loads) > len(scenarios):
            raise InputError("heat_balance_review.loads cannot exceed the number of scenarios")
        for raw_load in raw_loads:
            load = mapping(raw_load, "heat_balance_review load")
            fields = {"scenario_id", "evidence"}
            check_keys(load, fields, fields | {"cooling_load_tons"}, "heat_balance_review load")
            ident = text(load["scenario_id"], "heat_balance_review.scenario_id")
            if ident in loads:
                raise InputError("heat_balance_review has a duplicate scenario_id")
            loads[ident] = {
                "cooling_load_tons": (number(load["cooling_load_tons"], "cooling_load_tons", allow_zero=True)
                                      if load.get("cooling_load_tons") is not None else None),
                "evidence": text(load["evidence"], "heat_balance_review load evidence"),
            }
    model = _object_from_idf(coefficient_file, name)
    _validate_model(model)
    effective_min = max(min_flow, model[6] * nominal_flow)
    if effective_min > max_flow:
        raise InputError("effective minimum cell flow exceeds the equipment maximum")
    per_pump_flow = design_flow / chillers
    try:
        head = static_head + (pipe_head + condenser_head) * (per_pump_flow / reference_flow) ** 2
        pump_kw_per_chiller = per_pump_flow * head / (3960 * pump_eff) * 0.7457 / pump_motor_eff
    except OverflowError as exc:
        raise InputError("pump power calculation overflowed") from exc
    if not math.isfinite(pump_kw_per_chiller):
        raise InputError("pump power calculation is not finite")
    results = []
    seen = set()
    scenario_keys = {"id", "evidence", "hours", "wet_bulb_f", "dry_bulb_f"}
    if chiller_data is None:
        scenario_keys.update({"chillers_on", "heat_rejection_btuh", "chiller_kw"})
    else:
        scenario_keys.add("block_load_tons")
    if reset is None and chiller_data is None:
        scenario_keys.add("fan_air_flow_ratio")
    for index, raw in enumerate(scenarios):
        label = f"scenarios[{index}]"
        item = mapping(raw, label)
        check_keys(item, scenario_keys, scenario_keys, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another scenario")
        seen.add(ident)
        source = text(item["evidence"], f"{label}.evidence")
        hours = number(item["hours"], f"{label}.hours")
        wet_bulb = _finite(item["wet_bulb_f"], f"{label}.wet_bulb_f")
        dry_bulb = _finite(item["dry_bulb_f"], f"{label}.dry_bulb_f")
        if dry_bulb < wet_bulb:
            raise InputError(f"{label}.dry_bulb_f must not be below wet_bulb_f")
        if chiller_data is None:
            running = _count(item["chillers_on"], f"{label}.chillers_on", 0)
            if running > chillers:
                raise InputError(f"{label}.chillers_on exceeds chillers_installed")
            heat = number(item["heat_rejection_btuh"], f"{label}.heat_rejection_btuh", allow_zero=True)
            chiller_kw = number(item["chiller_kw"], f"{label}.chiller_kw", allow_zero=True)
        else:
            load_tons = number(item["block_load_tons"], f"{label}.block_load_tons", allow_zero=True)
            running = 0 if load_tons == 0 else 1
            heat = 0.0
            chiller_kw = 0.0
        air = (
            number(item["fan_air_flow_ratio"], f"{label}.fan_air_flow_ratio", allow_zero=True)
            if reset is None else 0.0
        )
        if running == 0:
            if heat != 0 or chiller_kw != 0 or air != 0:
                raise InputError(f"{label} must have zero heat, chiller power and airflow when off")
            off_row = {
                "id": ident, "evidence": source, "hours": hours, "wet_bulb_f": wet_bulb, "dry_bulb_f": dry_bulb,
                "chillers_on": 0, "cells_on": 0, "water_flow_gpm": 0,
                "heat_rejection_btuh": 0, "fan_air_flow_ratio": 0, "fan_plr": 0,
                "supply_f": None, "return_f": None, "range_f": None, "approach_f": None,
                "chiller_kw": 0, "fan_kw": 0, "pump_kw": 0, "total_kw": 0,
            }
            if chiller_data is not None:
                off_row["block_load_tons"] = load_tons
            results.append(off_row)
            continue
        if chiller_data is not None:
            setpoint = max(floor, wet_bulb + offset, chiller_min)
            if setpoint > max_entering:
                raise InputError(f"{label} reset setpoint exceeds the chiller maximum entering temperature")
            load_w = load_tons * 12000 / 3.412141633
            guess = setpoint
            try:
                for iteration in range(1, 101):
                    available = _calculate_chiller_eir(
                        chiller_objects, chiller_name, (chilled_water - 32) * 5 / 9,
                        (guess - 32) * 5 / 9, 0,
                    )["available_capacity_w"]
                    if available <= 0 or load_w > chillers * available:
                        raise InputError("block load exceeds available capacity of installed chillers")
                    running = min(chillers, max(1, math.ceil(load_w / available)))
                    chiller = _calculate_chiller_eir(
                        chiller_objects, chiller_name, (chilled_water - 32) * 5 / 9,
                        (guess - 32) * 5 / 9, load_w / running, small_load_w=small_load,
                    )
                    heat = running * chiller["condenser_heat_rejection_w"] * 3.412141633
                    chiller_kw = running * chiller["compressor_power_w"] / 1000
                    if heat <= 0 or chiller_kw <= 0:
                        raise InputError("chiller calculation yielded non-positive heat or power")
                    flow = per_pump_flow * running
                    active = cells
                    while active > 1 and flow / active < effective_min:
                        active -= 1
                    if not effective_min <= flow / active <= max_flow:
                        raise InputError("cannot meet the per-cell equipment and model flow limits")
                    point = control_york_tower(
                        model, wet_bulb_f=wet_bulb, heat_rejection_btuh=heat,
                        water_flow_gpm=flow, nominal_cell_flow_gpm=nominal_flow,
                        cells_in_service=active, setpoint_f=setpoint,
                        minimum_air_ratio=min_air, free_convection_fraction=free_fraction,
                    )
                    achieved = point["supply_f"]
                    if not chiller_min <= achieved <= max_entering:
                        raise InputError("tower supply is outside the chiller entering-temperature limits")
                    if abs(achieved - guess) <= 1e-5:
                        break
                    guess = (guess + achieved) / 2
                else:
                    raise InputError("coupled chiller/tower solution did not converge")
            except InputError as exc:
                raise InputError(f"{label} ({ident}): {exc}") from exc
            air = point["air_flow_ratio"]
            fan_plr = point["fan_plr"]
            power_ratio = point["fan_power_ratio"]
            regime = point["regime"]
            setpoint_met = point["setpoint_met"]
        elif heat == 0 or chiller_kw == 0 or (reset is None and not min_air <= air <= 1):
            raise InputError(f"{label} requires positive heat and chiller power and airflow within fan limits")
        if chiller_data is None:
            flow = per_pump_flow * running
            active = cells
            while active > 1 and flow / active < effective_min:
                active -= 1
            if not effective_min <= flow / active <= max_flow:
                raise InputError(f"{label} cannot meet the per-cell equipment and model flow limits")
        try:
            if reset is None:
                point = _calculate_point({
                    "coefficient_path": path, "object_name": name, "evidence": source,
                    "wet_bulb_f": wet_bulb, "heat_rejection_btuh": heat,
                    "water_flow_gpm": flow, "nominal_cell_flow_gpm": nominal_flow,
                    "cells_in_service": active, "air_flow_ratio": air,
                }, model)
                fan_plr = 1.0
                power_ratio = air**3
                regime = "supplied"
                setpoint = None
                setpoint_met = None
            elif chiller_data is None:
                setpoint = max(floor, wet_bulb + offset, chiller_min)
                point = control_york_tower(
                    model, wet_bulb_f=wet_bulb, heat_rejection_btuh=heat,
                    water_flow_gpm=flow, nominal_cell_flow_gpm=nominal_flow,
                    cells_in_service=active, setpoint_f=setpoint,
                    minimum_air_ratio=min_air, free_convection_fraction=free_fraction,
                )
                air = point["air_flow_ratio"]
                fan_plr = point["fan_plr"]
                power_ratio = point["fan_power_ratio"]
                regime = point["regime"]
                setpoint_met = point["setpoint_met"]
        except InputError as exc:
            raise InputError(f"{label} ({ident}): {exc}") from exc
        fan_kw = active * fan_hp * 0.7457 * power_ratio / (fan_motor_eff * fan_drive_eff)
        pump_kw = running * pump_kw_per_chiller
        total_kw = chiller_kw + fan_kw + pump_kw
        if not math.isfinite(total_kw):
            raise InputError(f"{label} total electrical power is not finite")
        row = {
            "id": ident, "evidence": source, "hours": hours, "wet_bulb_f": wet_bulb, "dry_bulb_f": dry_bulb,
            "chillers_on": running, "cells_on": active, "water_flow_gpm": flow,
            "heat_rejection_btuh": heat, "fan_air_flow_ratio": air, "fan_plr": fan_plr,
            "fan_regime": regime, "setpoint_f": setpoint, "setpoint_met": setpoint_met,
            "supply_f": point["supply_f"], "return_f": point["return_f"],
            "range_f": point["range_f"], "approach_f": point["approach_f"],
            "water_flow_ratio": point["water_flow_ratio"], "liquid_to_gas_ratio": point["liquid_to_gas_ratio"],
            "model_wet_bulb_f": point["model_wet_bulb_f"], "wet_bulb_clamped": point["wet_bulb_clamped"],
            "chiller_kw": chiller_kw, "fan_kw": fan_kw, "pump_kw": pump_kw, "total_kw": total_kw,
        }
        if chiller_data is not None:
            row.update({
                "block_load_tons": load_tons, "chiller_available_capacity_w": available,
                "chiller_operating_plr": chiller["operating_part_load_ratio"],
                "chiller_cycling_ratio": chiller["cycling_ratio"],
                "chiller_warnings": chiller["warnings"], "coupling_iterations": iteration,
                "coupling_residual_f": achieved - guess,
            })
        results.append(row)
    actual_hours = math.fsum(item["hours"] for item in results)
    if not math.isclose(actual_hours, expected_hours, rel_tol=0, abs_tol=1e-6):
        raise InputError(f"scenario hours total {actual_hours}, not expected_hours {expected_hours}")
    energies = {
        key: math.fsum(item["hours"] * item[key] for item in results)
        for key in ("chiller_kw", "fan_kw", "pump_kw")
    }
    if not all(math.isfinite(value) for value in energies.values()):
        raise InputError("annual energy calculation is not finite")
    report = {
        "status": "partial",
        "source": {
            "coefficient_path": path, "object_name": name, "evidence": evidence,
            **({"chiller_idf_path": chiller_path, "chiller_object_name": chiller_name} if chiller_data is not None else {}),
        },
        "hours": actual_hours,
        "annual_chiller_kwh": energies["chiller_kw"],
        "annual_fan_kwh": energies["fan_kw"],
        "annual_pump_kwh": energies["pump_kw"],
        "annual_plant_kwh": math.fsum(energies.values()),
        "peak_coincident_kw": max(item["total_kw"] for item in results),
        "scenarios": results,
        "limitations": (
            ("Wet bulb and block load are supplied; coupled chiller/tower operation assumes "
             "identical chillers and sufficient flow. " if chiller_data is not None else
             "Heat rejection, chiller power, wet bulb and chiller staging are supplied, not simulated. ") + (
                "Fan airflow is supplied, not controlled. " if reset is None else
                "Reset control assumes a bypass and a supplied free-convection fraction; "
                "unbracketed numerical solutions are rejected. "
            ) + "Fan motor and drive efficiencies are constant. No weather binning, water "
            "balance, redundancy, equipment selection or "
            "project compliance is established. Off scenarios assume zero plant demand, "
            "including standby."
        ),
    }
    if heat_review is not None:
        unknown = set(loads) - seen
        if unknown:
            raise InputError(f"heat_balance_review names unknown scenarios: {', '.join(sorted(unknown))}")
        checks = []
        for row in results:
            load = loads.get(row["id"])
            if load is None or load["cooling_load_tons"] is None:
                checks.append({"scenario_id": row["id"], "comparison": "unverified_missing_load",
                               "evidence": load["evidence"] if load is not None else None})
                continue
            expected = load["cooling_load_tons"] * 12000 + row["chiller_kw"] * 3412.141633
            difference = row["heat_rejection_btuh"] - expected
            if not math.isfinite(expected) or not math.isfinite(difference):
                raise InputError(f"heat_balance_review scenario {row['id']} exceeds the supported numeric range")
            checks.append({
                "scenario_id": row["id"], **load, "compressor_kw": row["chiller_kw"],
                "modeled_heat_rejection_btuh": row["heat_rejection_btuh"], "expected_btuh": expected,
                "difference_btuh": difference,
                "comparison": "within_supplied_tolerance" if abs(difference) <= heat_tolerance
                              else "outside_supplied_tolerance",
            })
        report["heat_balance_review"] = {
            "evidence": heat_evidence, "tolerance_btuh": heat_tolerance, "scenarios": checks,
            "missing_inputs": [{"scenario_id": row["scenario_id"], "field": "cooling_load_tons"}
                               for row in checks if row["comparison"] == "unverified_missing_load"],
            "comparison": ("outside_supplied_tolerance" if any(
                row["comparison"] == "outside_supplied_tolerance" for row in checks) else
                "incomplete" if any(row["comparison"] == "unverified_missing_load" for row in checks)
                else "within_supplied_tolerance"),
            "limitations": "Checks only the explicitly assumed balance: tower heat equals cooling load plus "
            "all supplied compressor electric power. It excludes pump heat, heat recovery and other loads. "
            "Input loads, applicability and plant energy flows must be independently verified; this does not "
            "change the computed scenarios or establish capacity, operation or compliance.",
        }
    if water is not None:
        for row in results:
            properties = None
            if row["cells_on"] and water_method == "SATURATED-EXIT":
                try:
                    properties = saturated_exit_evaporation(
                        wet_bulb_f=row["wet_bulb_f"], dry_bulb_f=row["dry_bulb_f"],
                        pressure_pa=pressure_pa, heat_rejection_btuh=row["heat_rejection_btuh"],
                        design_air_cfm_per_cell=design_air, cells_on=row["cells_on"],
                        air_flow_ratio=row["fan_air_flow_ratio"],
                    )
                except InputError as exc:
                    raise InputError(f"scenario {row['id']} water balance: {exc}") from exc
                evaporation = properties["evaporation_gpm"]
            else:
                evaporation = 0.001 * row["water_flow_gpm"] * row["range_f"] if row["cells_on"] else 0.0
            drift = design_flow * (row["cells_on"] / cells) * (drift_percent / 100) * row["fan_air_flow_ratio"]
            total_liquid_loss = evaporation / (cycles - 1)
            blowdown = max(0.0, total_liquid_loss - drift)
            makeup = evaporation + drift + blowdown
            liquid_loss = drift + blowdown
            achieved_cycles = 1 + evaporation / liquid_loss if liquid_loss else None
            if not all(math.isfinite(value) for value in (evaporation, drift, blowdown, makeup)) or (
                achieved_cycles is not None and not math.isfinite(achieved_cycles)
            ):
                raise InputError(f"scenario {row['id']} water balance is not finite")
            row["water_balance"] = {
                "evaporation_gpm": evaporation,
                "drift_gpm": drift,
                "blowdown_gpm": blowdown,
                "makeup_gpm": makeup,
                "achieved_cycles": achieved_cycles,
                "target_cycles_attainable": drift <= total_liquid_loss,
                **({"psychrometrics": properties} if properties is not None else {}),
            }
        try:
            annual_water = {
                key: math.fsum(row["hours"] * 60 * row["water_balance"][key] for row in results)
                for key in ("evaporation_gpm", "drift_gpm", "blowdown_gpm", "makeup_gpm")
            }
        except OverflowError as exc:
            raise InputError("annual water balance is not finite") from exc
        if not all(math.isfinite(value) for value in annual_water.values()):
            raise InputError("annual water balance is not finite")
        report["water_balance"] = {
            "method": water_method,
            "evidence": water_evidence,
            "cycles_of_concentration": cycles,
            "drift_percent_of_design_flow": drift_percent,
            "annual_evaporation_gal": annual_water["evaporation_gpm"],
            "annual_drift_gal": annual_water["drift_gpm"],
            "annual_blowdown_gal": annual_water["blowdown_gpm"],
            "annual_makeup_gal": annual_water["makeup_gpm"],
            "annual_blowdown_m3": annual_water["blowdown_gpm"] * 0.003785411784,
            "annual_makeup_m3": annual_water["makeup_gpm"] * 0.003785411784,
            "unattainable_target_scenarios": [
                row["id"] for row in results if not row["water_balance"]["target_cycles_attainable"]
            ],
            **({
                "barometric_pressure_pa": pressure_pa,
                "design_air_cfm_per_cell": design_air,
                "humidity_fallback_scenarios": [
                    row["id"] for row in results
                    if row["cells_on"] and row["water_balance"]["psychrometrics"]["inlet_humidity_fallback"]
                ],
                "evaporation_clamped_scenarios": [
                    row["id"] for row in results
                    if row["cells_on"] and row["water_balance"]["psychrometrics"]["evaporation_clamped"]
                ],
                "below_freezing_saturation_scenarios": [
                    row["id"] for row in results
                    if row["cells_on"] and row["water_balance"]["psychrometrics"]["below_freezing_saturation"]
                ],
            } if water_method == "SATURATED-EXIT" else {}),
            "limitations": (
                ("LOSS-FACTOR is an approximate water balance; verify its suitability for "
                 "the intended use. " if water_method == "LOSS-FACTOR" else
                 "SATURATED-EXIT uses supplied station pressure and equipment air flow; "
                 "verify both against the governing sources. ") +
                "Drift uses the EnergyPlus design-flow and airflow "
                "basis without a fluid-bypass correction. No leaks, peak-day calculation, "
                "water chemistry, allocation or discharge compliance is checked."
            ),
        }
        report["limitations"] = report["limitations"].replace(
            "water balance, redundancy",
            "peak-day water balance, redundancy"
        )
    return report
