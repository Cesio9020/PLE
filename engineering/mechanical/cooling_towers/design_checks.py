"""Partial cooling sizing and roof-support pressure checks."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.mechanical.cooling_towers.york_tower import (
    _calculate_point, _finite, _object_from_idf, _validate_model,
)
from engineering.mechanical.cooling_towers.york_tower_annual import _count
from engineering.mechanical.hvac.chiller_eir import _calculate_chiller_eir, _objects


def check_cooling_design(data: object, coefficient_file: bytes, chiller_file: bytes) -> dict[str, Any]:
    """Evaluate supplied design-load sizing conditions and average support pressures."""
    data = mapping(data, "input")
    keys = {
        "coefficient_path", "object_name", "chiller_path", "chiller_name", "evidence",
        "chillers_installed", "cells_installed", "design_flow_gpm", "nominal_cell_flow_gpm",
        "minimum_cell_flow_gpm", "maximum_cell_flow_gpm", "minimum_chiller_flow_gpm",
        "maximum_chiller_flow_gpm", "design_load_tons", "leaving_chilled_water_f",
        "scheduled_supply_f", "minimum_entering_f", "maximum_entering_f",
        "design_wet_bulb_f", "failure_wet_bulb_f", "small_load_w", "supports",
    }
    check_keys(data, keys - {"supports"}, keys, "input")
    missing_inputs = ["supports"] if data.get("supports") is None else []
    path = text(data["coefficient_path"], "coefficient_path")
    tower_name = text(data["object_name"], "object_name")
    chiller_path = text(data["chiller_path"], "chiller_path")
    chiller_name = text(data["chiller_name"], "chiller_name")
    evidence = text(data["evidence"], "evidence")
    chillers = _count(data["chillers_installed"], "chillers_installed", 1)
    cells = _count(data["cells_installed"], "cells_installed", 2)
    flow = number(data["design_flow_gpm"], "design_flow_gpm")
    nominal = number(data["nominal_cell_flow_gpm"], "nominal_cell_flow_gpm")
    cell_min = number(data["minimum_cell_flow_gpm"], "minimum_cell_flow_gpm")
    cell_max = number(data["maximum_cell_flow_gpm"], "maximum_cell_flow_gpm")
    chiller_min = number(data["minimum_chiller_flow_gpm"], "minimum_chiller_flow_gpm")
    chiller_max = number(data["maximum_chiller_flow_gpm"], "maximum_chiller_flow_gpm")
    if cell_min > cell_max or chiller_min > chiller_max:
        raise InputError("minimum equipment flow must not exceed maximum")
    load_tons = number(data["design_load_tons"], "design_load_tons")
    chilled_f = _finite(data["leaving_chilled_water_f"], "leaving_chilled_water_f")
    scheduled_f = _finite(data["scheduled_supply_f"], "scheduled_supply_f")
    entering_min = _finite(data["minimum_entering_f"], "minimum_entering_f")
    entering_max = _finite(data["maximum_entering_f"], "maximum_entering_f")
    if entering_min > entering_max:
        raise InputError("minimum_entering_f exceeds maximum_entering_f")
    design_wb = _finite(data["design_wet_bulb_f"], "design_wet_bulb_f")
    failure_wb = _finite(data["failure_wet_bulb_f"], "failure_wet_bulb_f")
    small_load = number(data["small_load_w"], "small_load_w", allow_zero=True)
    model = _object_from_idf(coefficient_file, tower_name)
    _validate_model(model)
    objects = _objects(chiller_file)
    load_w = load_tons * 12000 / 3.412141633
    if not math.isfinite(load_w):
        raise InputError("design load conversion overflowed")

    def chiller_at(temp_f: float, per_machine_load: float) -> dict:
        return _calculate_chiller_eir(
            objects, chiller_name, (chilled_f - 32) * 5 / 9,
            (temp_f - 32) * 5 / 9, per_machine_load, small_load_w=small_load,
        )

    scheduled = chiller_at(scheduled_f, 0)
    checks = [
        {"id": "cell_count_multiple", "value": cells, "divisor": chillers,
         "status": "pass" if cells % chillers == 0 else "fail"},
        {"id": "chiller_flow", "value_gpm": flow / chillers, "minimum_gpm": chiller_min,
         "maximum_gpm": chiller_max,
         "status": "pass" if chiller_min <= flow / chillers <= chiller_max else "fail"},
        {"id": "scheduled_entering_temperature", "value_f": scheduled_f,
         "minimum_f": entering_min, "maximum_f": entering_max,
         "status": "pass" if entering_min <= scheduled_f <= entering_max else "fail"},
        {"id": "scheduled_available_capacity", "value_tons": chillers * scheduled["available_capacity_w"] * 3.412141633 / 12000,
         "required_tons": load_tons, "status": "pass" if load_w <= chillers * scheduled["available_capacity_w"] else "fail"},
        {"id": "scheduled_maximum_plr_load", "value_tons": chillers * scheduled["maximum_load_w"] * 3.412141633 / 12000,
         "required_tons": load_tons, "status": "pass" if load_w <= chillers * scheduled["maximum_load_w"] else "fail"},
    ]

    supports = sequence(data["supports"], "supports") if data.get("supports") is not None else []
    if data.get("supports") is not None and len(supports) != cells:
        raise InputError("supports must contain exactly one entry per installed cell")
    support_results = []
    seen = set()
    for i, raw in enumerate(supports):
        label = f"supports[{i}]"
        item = mapping(raw, label)
        support_keys = {"id", "operating_weight_lb", "support_area_sqft", "allowable_psf", "evidence"}
        input_fields = {"operating_weight_lb", "support_area_sqft", "allowable_psf"}
        check_keys(item, support_keys - input_fields, support_keys, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError("support ids must be unique")
        seen.add(ident)
        values = {field: number(item[field], f"{label}.{field}") if item.get(field) is not None else None
                  for field in sorted(input_fields)}
        missing_inputs.extend(f"supports[{ident}].{field}" for field, value in values.items() if value is None)
        weight, area, allowable = values["operating_weight_lb"], values["support_area_sqft"], values["allowable_psf"]
        pressure = weight / area if weight is not None and area is not None else None
        margin = (allowable - pressure) / allowable if pressure is not None and allowable is not None else None
        if any(value is not None and not math.isfinite(value) for value in (pressure, margin)):
            raise InputError(f"{label} pressure or margin is not finite")
        status = ("pass" if pressure <= allowable else "fail") if pressure is not None and allowable is not None else "not_evaluated"
        support_results.append({
            "id": ident, "operating_weight_lb": weight, "support_area_sqft": area,
            "pressure_psf": pressure, "allowable_psf": allowable,
            "relative_margin": margin, "status": status,
            "evidence": text(item["evidence"], f"{label}.evidence"),
        })

    effective_min = max(cell_min, model[6] * nominal)
    design_cells = cells
    while design_cells > 1 and flow / design_cells < effective_min:
        design_cells -= 1

    def condition(label: str, wb: float, active: int, limit_f: float) -> dict[str, Any]:
        cell_flow = flow / active
        ratio = cell_flow / nominal
        equipment_ok = cell_min <= cell_flow <= cell_max
        model_ok = model[6] <= ratio <= model[7] and ratio <= model[8]
        result: dict[str, Any] = {
            "wet_bulb_f": wb, "cells_in_service": active, "water_flow_gpm": flow,
            "per_cell_flow_gpm": cell_flow, "water_flow_ratio": ratio,
            "equipment_flow_status": "pass" if equipment_ok else "fail",
            "model_flow_status": "pass" if model_ok else "fail",
        }
        if not equipment_ok or not model_ok:
            result.update(status="not_evaluated", reason="Cell flow is outside equipment or model limits.")
            return result
        guess = scheduled_f
        try:
            for iteration in range(1, 101):
                chiller = chiller_at(guess, load_w / chillers)
                point = _calculate_point({
                    "coefficient_path": path, "object_name": tower_name, "evidence": evidence,
                    "wet_bulb_f": wb, "heat_rejection_btuh": chillers * chiller["condenser_heat_rejection_w"] * 3.412141633,
                    "water_flow_gpm": flow, "nominal_cell_flow_gpm": nominal,
                    "cells_in_service": active, "air_flow_ratio": 1.0,
                }, model)
                achieved = point["supply_f"]
                if abs(achieved - guess) <= 1e-5:
                    break
                guess = (guess + achieved) / 2
            else:
                raise InputError("coupled chiller/tower solution did not converge within 100 iterations")
            actual_chiller = chiller_at(achieved, load_w / chillers)
        except InputError as exc:
            result.update(status="not_evaluated", reason=f"{label}: {exc}")
            return result
        available = chillers * actual_chiller["available_capacity_w"]
        maximum_load = chillers * actual_chiller["maximum_load_w"]
        result.update(
            status="evaluated", iterations=iteration, residual_f=achieved - guess,
            tower=point, chiller=actual_chiller,
            available_capacity_tons=available * 3.412141633 / 12000,
            maximum_plr_load_tons=maximum_load * 3.412141633 / 12000,
            temperature_status="pass" if entering_min <= achieved <= min(limit_f, entering_max) else "fail",
            available_capacity_status="pass" if load_w <= available else "fail",
            maximum_plr_status="pass" if load_w <= maximum_load else "fail",
        )
        return result

    design = condition("design", design_wb, design_cells, scheduled_f)
    redundancy = condition("one-cell-out", failure_wb, cells - 1, entering_max)
    margins = [support["relative_margin"] for support in support_results if support["relative_margin"] is not None]
    structural_complete = len(margins) == cells
    return {
        "status": "partial", "source": {"coefficient_path": path, "object_name": tower_name,
        "chiller_path": chiller_path, "chiller_name": chiller_name, "evidence": evidence},
        "checks": checks, "scheduled_chiller": scheduled, "design": design, "one_cell_out": redundancy,
        "supports": support_results, "missing_inputs": sorted(missing_inputs),
        "structural_status": "evaluated" if structural_complete else "not_evaluated",
        "structural_relative_margin": min(margins) if structural_complete else None,
        "limitations": (
            "Identical cells and chillers, equal flows and loads, full fans and steady design block load are assumed. "
            "One-cell-out available capacity is evaluated at the coupled design-load temperature, not a maximum-load search. "
            "A not_evaluated condition is not a pass or a demonstrated failure of capacity. "
            "Verify weather, inputs, equipment, curve clamps and source applicability. Support pressure is an average "
            "only; roof geometry, load distribution, framing, connections, clearances and all other structural and "
            "project requirements require separate review. This is not design approval."
        ),
    }
