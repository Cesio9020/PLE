"""Screen a caller-reconstructed flushing circuit and parallel skid duty."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

G_FT_S2 = 32.174
GALLON_FT3 = 231 / 1728


def _integer(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1000:
        raise InputError(f"{label} must be an integer from 1 to 1000")
    return value


def _evidence(source: dict[str, Any], key: str, label: str,
              missing_inputs: list[str]) -> str | None:
    if key not in source or source[key] is None:
        missing_inputs.append(f"{label}.{key}")
        return None
    return text(source[key], f"{label}.{key}")


def _pipe(flow_gpm: float, diameter_in: float, length_ft: float, equivalent_ld: float,
          roughness_ft: float, viscosity_ft2_s: float) -> dict[str, float]:
    diameter = diameter_in / 12
    if roughness_ft >= diameter:
        raise InputError("pipe roughness must be smaller than its inside diameter")
    area = math.pi * diameter ** 2 / 4
    velocity = flow_gpm * GALLON_FT3 / 60 / area
    reynolds = velocity * diameter / viscosity_ft2_s
    if not math.isfinite(reynolds) or reynolds <= 0:
        raise InputError("calculated Reynolds number is outside the supported range")
    if reynolds < 2000:
        friction = 64 / reynolds
    else:
        low, high = 1e-8, 100.0
        for _ in range(80):
            x = (low + high) / 2
            residual = x + 2 * math.log10(roughness_ft / diameter / 3.7 + 2.51 * x / reynolds)
            if residual > 0:
                high = x
            else:
                low = x
        friction = 1 / ((low + high) / 2) ** 2
    head = friction * (length_ft / diameter + equivalent_ld) * velocity ** 2 / (2 * G_FT_S2)
    if not math.isfinite(head):
        raise InputError("calculated pipe head is outside the supported range")
    return {"velocity_fps": velocity, "reynolds": reynolds,
            "darcy_friction_factor": friction, "head_ft": head}


def _curve(raw: object, label: str) -> list[tuple[float, float]]:
    entries = sequence(raw, label)
    if not 2 <= len(entries) <= 1000:
        raise InputError(f"{label} must have 2 to 1000 points")
    points = []
    for i, raw_point in enumerate(entries):
        point = mapping(raw_point, f"{label}[{i}]")
        fields = {"flow_gpm", "head_ft"}
        check_keys(point, fields, fields, f"{label}[{i}]")
        flow = number(point["flow_gpm"], f"{label}[{i}].flow_gpm", allow_zero=True)
        head = number(point["head_ft"], f"{label}[{i}].head_ft", allow_zero=True)
        if points and flow <= points[-1][0]:
            raise InputError(f"{label} flows must be strictly increasing")
        points.append((flow, head))
    return points


def _curve_head(points: list[tuple[float, float]], flow: float) -> float | None:
    if flow < points[0][0] or flow > points[-1][0]:
        return None
    for (q0, h0), (q1, h1) in zip(points, points[1:]):
        if q0 <= flow <= q1:
            return h0 + (h1 - h0) * (flow - q0) / (q1 - q0)
    return None


def check_pcw_flush_hydraulics(data: object) -> dict[str, Any]:
    """Compare explicit flow, line velocities, component losses and skid heads."""
    data = mapping(data, "input")
    fields = {
        "circuit_id", "flow_gpm", "minimum_velocity_fps",
        "viscosity_ft2_s", "static_lift_ft",
        "lines", "components", "skids",
    }
    check_keys(data, fields, fields | {"circuit_evidence", "criteria_evidence", "static_lift_evidence"}, "input")
    missing_inputs: list[str] = []
    circuit = text(data["circuit_id"], "circuit_id")
    circuit_evidence = _evidence(data, "circuit_evidence", "input", missing_inputs)
    flow = number(data["flow_gpm"], "flow_gpm")
    minimum = number(data["minimum_velocity_fps"], "minimum_velocity_fps")
    criteria = _evidence(data, "criteria_evidence", "input", missing_inputs)
    viscosity = number(data["viscosity_ft2_s"], "viscosity_ft2_s")
    static = number(data["static_lift_ft"], "static_lift_ft", allow_zero=True)
    static_evidence = _evidence(data, "static_lift_evidence", "input", missing_inputs)

    raw_lines = sequence(data["lines"], "lines")
    if not 1 <= len(raw_lines) <= 1000:
        raise InputError("lines must contain 1 to 1000 entries")
    lines: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, raw in enumerate(raw_lines):
        label = f"lines[{i}]"
        line = mapping(raw, label)
        keys = {"id", "inside_diameter_in", "length_per_leg_ft", "parallel_legs",
                "equivalent_ld", "roughness_ft"}
        check_keys(line, keys, keys | {"evidence"}, label)
        identifier = text(line["id"], f"{label}.id")
        if identifier.casefold() in seen:
            raise InputError(f"{label}.id duplicates another line")
        seen.add(identifier.casefold())
        diameter = number(line["inside_diameter_in"], f"{label}.inside_diameter_in")
        length = number(line["length_per_leg_ft"], f"{label}.length_per_leg_ft")
        count = _integer(line["parallel_legs"], f"{label}.parallel_legs")
        equivalent = number(line["equivalent_ld"], f"{label}.equivalent_ld", allow_zero=True)
        roughness = number(line["roughness_ft"], f"{label}.roughness_ft", allow_zero=True)
        pipe = _pipe(flow / count, diameter, length, equivalent, roughness, viscosity)
        volume = math.pi * (diameter / 12) ** 2 / 4 * length * count / GALLON_FT3
        if not math.isfinite(volume):
            raise InputError(f"{label} volume is outside the supported range")
        lines.append({
            "id": identifier, "evidence": _evidence(line, "evidence", label, missing_inputs),
            "inside_diameter_in": diameter, "length_per_leg_ft": length,
            "parallel_legs": count, "equivalent_ld": equivalent, "roughness_ft": roughness,
            "flow_per_leg_gpm": flow / count, "pipe_volume_gal": volume,
            "main_path": count == 1, **pipe,
        })
    if not any(line["main_path"] for line in lines):
        raise InputError("at least one single-leg main-path line is required")

    raw_components = sequence(data["components"], "components")
    if len(raw_components) > 1000:
        raise InputError("components must contain at most 1000 entries")
    components: list[dict[str, Any]] = []
    seen.clear()
    for i, raw in enumerate(raw_components):
        label = f"components[{i}]"
        component = mapping(raw, label)
        base = {"id", "volume_gal", "bypassed"}
        bypassed = component.get("bypassed")
        if not isinstance(bypassed, bool):
            raise InputError(f"{label}.bypassed must be a boolean")
        keys = base if bypassed else base | {"rated_flow_gpm", "rated_head_ft", "max_head_ft"}
        check_keys(component, keys, keys | {"evidence"}, label)
        identifier = text(component["id"], f"{label}.id")
        if identifier.casefold() in seen:
            raise InputError(f"{label}.id duplicates another component")
        seen.add(identifier.casefold())
        result: dict[str, Any] = {
            "id": identifier, "volume_gal": number(component["volume_gal"], f"{label}.volume_gal", allow_zero=True),
            "bypassed": bypassed,
            "evidence": _evidence(component, "evidence", label, missing_inputs),
            "head_ft": 0.0, "max_head_ft": None, "head_check": "not_applicable",
        }
        if not bypassed:
            rated_flow = number(component["rated_flow_gpm"], f"{label}.rated_flow_gpm")
            rated_head = number(component["rated_head_ft"], f"{label}.rated_head_ft", allow_zero=True)
            maximum = number(component["max_head_ft"], f"{label}.max_head_ft", allow_zero=True)
            head = rated_head * (flow / rated_flow) ** 2
            if not math.isfinite(head):
                raise InputError(f"{label} head is outside the supported range")
            result.update(rated_flow_gpm=rated_flow, rated_head_ft=rated_head,
                          head_ft=head, max_head_ft=maximum,
                          head_check="pass" if head <= maximum else "fail")
        components.append(result)

    raw_skids = sequence(data["skids"], "skids")
    if not 1 <= len(raw_skids) <= 100:
        raise InputError("skids must contain 1 to 100 entries")
    common_head = static + math.fsum(line["head_ft"] for line in lines if line["main_path"])
    common_head += math.fsum(item["head_ft"] for item in components)
    skids: list[dict[str, Any]] = []
    seen.clear()
    skid_flow = flow / len(raw_skids)
    for i, raw in enumerate(raw_skids):
        label = f"skids[{i}]"
        skid = mapping(raw, label)
        keys = {"id", "curve", "hose", "strainer"}
        check_keys(skid, keys, keys | {"evidence"}, label)
        identifier = text(skid["id"], f"{label}.id")
        if identifier.casefold() in seen:
            raise InputError(f"{label}.id duplicates another skid")
        seen.add(identifier.casefold())
        hose = mapping(skid["hose"], f"{label}.hose")
        hose_keys = {"inside_diameter_in", "length_ft", "equivalent_ld", "roughness_ft"}
        check_keys(hose, hose_keys, hose_keys | {"evidence"}, f"{label}.hose")
        hose_diameter = number(hose["inside_diameter_in"], f"{label}.hose.inside_diameter_in")
        hose_length = number(hose["length_ft"], f"{label}.hose.length_ft", allow_zero=True)
        hose_equivalent = number(hose["equivalent_ld"], f"{label}.hose.equivalent_ld", allow_zero=True)
        hose_roughness = number(hose["roughness_ft"], f"{label}.hose.roughness_ft", allow_zero=True)
        hose_result = _pipe(skid_flow, hose_diameter, hose_length, hose_equivalent, hose_roughness, viscosity)
        strainer = mapping(skid["strainer"], f"{label}.strainer")
        strainer_keys = {"rated_flow_gpm", "rated_head_ft"}
        check_keys(strainer, strainer_keys, strainer_keys | {"evidence"}, f"{label}.strainer")
        rated_flow = number(strainer["rated_flow_gpm"], f"{label}.strainer.rated_flow_gpm")
        rated_head = number(strainer["rated_head_ft"], f"{label}.strainer.rated_head_ft", allow_zero=True)
        strainer_head = rated_head * (skid_flow / rated_flow) ** 2
        required = common_head + hose_result["head_ft"] + strainer_head
        if not math.isfinite(required):
            raise InputError(f"{label} required head is outside the supported range")
        curve = _curve(skid["curve"], f"{label}.curve")
        available = _curve_head(curve, skid_flow)
        outcome = "inconclusive" if available is None else "pass" if available >= required else "fail"
        skids.append({
            "id": identifier, "evidence": _evidence(skid, "evidence", label, missing_inputs),
            "flow_gpm": skid_flow, "curve": [{"flow_gpm": q, "head_ft": h} for q, h in curve],
            "hose": {"inside_diameter_in": hose_diameter, "length_ft": hose_length,
                     "equivalent_ld": hose_equivalent, "roughness_ft": hose_roughness, **hose_result},
            "hose_evidence": _evidence(hose, "evidence", f"{label}.hose", missing_inputs),
            "strainer_rated_flow_gpm": rated_flow, "strainer_rated_head_ft": rated_head,
            "strainer_head_ft": strainer_head,
            "strainer_evidence": _evidence(strainer, "evidence", f"{label}.strainer", missing_inputs),
            "required_head_ft": required, "available_head_ft": available, "head_check": outcome,
        })

    governing = min(lines, key=lambda line: line["velocity_fps"])
    minimum_flow = max(
        minimum * math.pi * (line["inside_diameter_in"] / 12) ** 2 / 4
        * line["parallel_legs"] * 60 / GALLON_FT3 for line in lines
    )
    velocity_check = "pass" if governing["velocity_fps"] >= minimum else "fail"
    checks = [velocity_check, *(item["head_check"] for item in components if not item["bypassed"]),
              *(item["head_check"] for item in skids)]
    calculation_outcome = (
        "fail" if "fail" in checks else "inconclusive" if "inconclusive" in checks else "pass"
    )
    outcome = (
        "fail" if calculation_outcome == "fail"
        else "inconclusive" if calculation_outcome == "inconclusive" or missing_inputs
        else "pass"
    )
    pipe_volume = math.fsum(line["pipe_volume_gal"] for line in lines)
    flush_volume = pipe_volume + math.fsum(item["volume_gal"] for item in components if not item["bypassed"])
    system_volume = pipe_volume + math.fsum(item["volume_gal"] for item in components)
    return {
        "status": "partial", "hydraulic_screen": outcome, "circuit_id": circuit,
        "calculation_screen": calculation_outcome, "missing_inputs": missing_inputs,
        "circuit_evidence": circuit_evidence, "flow_gpm": flow,
        "minimum_velocity_fps": minimum, "criteria_evidence": criteria,
        "viscosity_ft2_s": viscosity, "static_lift_ft": static,
        "static_lift_evidence": static_evidence, "lines": lines, "components": components,
        "governing_line": governing["id"], "minimum_achieved_velocity_fps": governing["velocity_fps"],
        "minimum_flow_for_velocity_gpm": minimum_flow, "velocity_check": velocity_check,
        "common_head_ft": common_head, "skids": skids,
        "pipe_volume_gal": pipe_volume, "flush_volume_gal": flush_volume,
        "system_volume_gal": system_volume,
        "limitations": (
            "Caller must verify drawing connectivity, scope, inputs, equivalent lengths, "
            "component bypasses and the applicable criteria. Single-leg lines only form the "
            "main path; parallel legs have equal flow and do not add to common head. "
            "Skids share flow equally and curves are linearly interpolated without extrapolation. "
            "Not a pump selection, complete flush design, pressure, power, filtration, chemistry, "
            "discharge or safety review, and not an engineering approval."
        ),
    }
