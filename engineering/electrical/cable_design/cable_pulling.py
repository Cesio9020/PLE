"""Screen a three-single-conductor pull using supplied vendor equations."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.thermal_installations import _integer


def check_cable_pull(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {
        "evidence", "cable_diameter_in", "conduit_inside_diameter_in",
        "weight_per_cable_lb_per_ft", "conductor_area_cmil", "load_bearing_conductors",
        "tension_coefficient_lb_per_cmil", "tension_cap_lb", "initial_tension_lb",
        "max_sidewall_lb_per_ft", "minimum_bend_radius_in", "fill_limit_pct",
        "jam_ratio_min", "jam_ratio_max", "sections",
    }
    check_keys(data, fields, fields, "input")
    evidence = text(data["evidence"], "evidence")
    diameter = number(data["cable_diameter_in"], "cable_diameter_in")
    conduit = number(data["conduit_inside_diameter_in"], "conduit_inside_diameter_in")
    if conduit <= 2 * diameter:
        raise InputError("conduit diameter must exceed twice the cable diameter for the supplied configuration model")
    weight = number(data["weight_per_cable_lb_per_ft"], "weight_per_cable_lb_per_ft")
    area = number(data["conductor_area_cmil"], "conductor_area_cmil")
    bearing = _integer(data["load_bearing_conductors"], "load_bearing_conductors", 1, 3)
    coefficient = number(data["tension_coefficient_lb_per_cmil"], "tension_coefficient_lb_per_cmil")
    cap = number(data["tension_cap_lb"], "tension_cap_lb")
    initial = number(data["initial_tension_lb"], "initial_tension_lb", allow_zero=True)
    max_sidewall = number(data["max_sidewall_lb_per_ft"], "max_sidewall_lb_per_ft")
    minimum_radius = number(data["minimum_bend_radius_in"], "minimum_bend_radius_in")
    fill_limit = number(data["fill_limit_pct"], "fill_limit_pct")
    if fill_limit > 100:
        raise InputError("fill_limit_pct must not exceed 100")
    jam_min = number(data["jam_ratio_min"], "jam_ratio_min")
    jam_max = number(data["jam_ratio_max"], "jam_ratio_max")
    if jam_max < jam_min:
        raise InputError("jam_ratio_max must not be less than jam_ratio_min")
    raw_sections = sequence(data["sections"], "sections")
    if not raw_sections or len(raw_sections) > 1000:
        raise InputError("sections must contain between 1 and 1000 entries")
    sections = []
    seen = set()
    for index, raw in enumerate(raw_sections):
        label = f"sections[{index}]"
        section = mapping(raw, label)
        common = {"id", "kind", "evidence"}
        kind = text(section.get("kind"), f"{label}.kind")
        if kind == "straight":
            fields = common | {"length_ft", "friction"}
        elif kind == "bend":
            fields = common | {"angle_deg", "radius_in", "friction"}
        elif kind == "vertical_bend_approx":
            fields = common | {"angle_deg", "radius_in", "friction"}
        elif kind == "vertical_straight":
            fields = common | {"length_ft", "forward_direction"}
        elif kind == "external":
            fields = common | {"forward", "reverse"}
        else:
            raise InputError(f"{label}.kind must be straight or bend, vertical_straight, vertical_bend_approx or external")
        check_keys(section, fields, fields, label)
        ident = text(section["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another section")
        seen.add(ident)
        item: dict[str, Any] = {
            "id": ident, "kind": kind,
            "evidence": text(section["evidence"], f"{label}.evidence"),
        }
        if kind in {"straight", "bend", "vertical_bend_approx"}:
            item["friction"] = number(section["friction"], f"{label}.friction", allow_zero=True)
        if kind in {"straight", "vertical_straight"}:
            item["length_ft"] = number(section["length_ft"], f"{label}.length_ft", allow_zero=True)
            if kind == "vertical_straight":
                orientation = text(section["forward_direction"], f"{label}.forward_direction")
                if orientation not in {"up", "down"}:
                    raise InputError(f"{label}.forward_direction must be up or down")
                item["forward_direction"] = orientation
        elif kind in {"bend", "vertical_bend_approx"}:
            angle = number(section["angle_deg"], f"{label}.angle_deg")
            if angle > 180:
                raise InputError(f"{label}.angle_deg must not exceed 180")
            item["angle_deg"] = angle
            item["radius_in"] = number(section["radius_in"], f"{label}.radius_in")
        else:
            for name in ("forward", "reverse"):
                result = mapping(section[name], f"{label}.{name}")
                keys = {"entering_tension_lb", "leaving_tension_lb", "max_tension_lb",
                        "max_sidewall_lb_per_ft"}
                check_keys(result, keys, keys, f"{label}.{name}")
                values = {key: number(result[key], f"{label}.{name}.{key}", allow_zero=True)
                          for key in keys}
                if values["max_tension_lb"] < max(values["entering_tension_lb"], values["leaving_tension_lb"]):
                    raise InputError(f"{label}.{name}.max_tension_lb must include both endpoint tensions")
                item[name] = values
        sections.append(item)

    ratio = conduit / diameter
    ratio_term = diameter / (conduit - diameter)
    if ratio_term >= 1:
        raise InputError("conduit diameter is too close to twice the cable diameter for this numeric model")
    configuration = "triangular" if ratio < 2.8 else "cradled"
    weight_correction = (1 / math.sqrt(1 - ratio_term ** 2) if configuration == "triangular"
                         else 1 + (4 / 3) * ratio_term ** 2)
    fill_pct = 300 * (diameter / conduit) ** 2
    allowable_tension = min(coefficient * area * bearing, cap)
    if not all(math.isfinite(v) for v in (ratio, weight_correction, fill_pct, allowable_tension)):
        raise InputError("pulling calculation exceeds the supported numeric range")

    def direction(name: str, ordered: list[dict[str, Any]]) -> dict[str, Any]:
        tension = initial
        peak = initial
        max_sw = 0.0
        details = []
        for section in ordered:
            before = tension
            sw = None
            try:
                if section["kind"] == "straight":
                    tension += weight_correction * section["friction"] * (3 * weight) * section["length_ft"]
                elif section["kind"] == "vertical_straight":
                    up = (section["forward_direction"] == "up") == (name == "forward")
                    tension += (1 if up else -1) * (3 * weight) * section["length_ft"]
                    if tension < 0:
                        raise InputError(f"section {section['id']!r} {name} has negative calculated tension; "
                                         "the taut-cable model is inapplicable")
                elif section["kind"] in {"bend", "vertical_bend_approx"}:
                    tension *= math.exp(weight_correction * section["friction"] * math.radians(section["angle_deg"]))
                    radius_ft = section["radius_in"] / 12
                    if radius_ft == 0:
                        raise InputError(f"section {section['id']!r} radius is below the supported numeric range")
                    if configuration == "triangular":
                        sw = weight_correction * tension / (2 * radius_ft)
                    else:
                        sw = (3 * weight_correction - 2) * tension / (3 * radius_ft)
                    max_sw = max(max_sw, sw)
                else:
                    supplied = section[name]
                    if not math.isclose(before, supplied["entering_tension_lb"], rel_tol=1e-9, abs_tol=1e-6):
                        raise InputError(f"section {section['id']!r} {name} entering tension does not match the calculated tension")
                    tension = supplied["leaving_tension_lb"]
                    sw = supplied["max_sidewall_lb_per_ft"]
                    max_sw = max(max_sw, sw)
                    peak = max(peak, supplied["max_tension_lb"])
            except OverflowError as exc:
                raise InputError(f"section {section['id']!r} exceeds the supported numeric range") from exc
            if not math.isfinite(tension) or (sw is not None and not math.isfinite(sw)):
                raise InputError(f"section {section['id']!r} exceeds the supported numeric range")
            peak = max(peak, tension)
            details.append({
                **section, "entering_tension_lb": before, "leaving_tension_lb": tension,
                "sidewall_lb_per_ft": sw,
                "radius_comparison": ("pass" if section["radius_in"] >= minimum_radius else "fail")
                if section["kind"] in {"bend", "vertical_bend_approx"} else None,
            })
        approximate = any(section["kind"] == "vertical_bend_approx" for section in ordered)
        tension_comparison = "pass" if peak <= allowable_tension else "fail"
        sidewall_comparison = "pass" if max_sw <= max_sidewall else "fail"
        if approximate:
            tension_comparison = ("inconclusive_approximate_model" if tension_comparison == "pass"
                                  else "fail_approximate_model")
            sidewall_comparison = ("inconclusive_approximate_model" if sidewall_comparison == "pass"
                                   else "fail_approximate_model")
        return {
            "direction": name, "sections": details, "max_tension_lb": peak, "exit_tension_lb": tension,
            "max_sidewall_lb_per_ft": max_sw,
            "tension_comparison": tension_comparison,
            "sidewall_comparison": sidewall_comparison,
        }

    forward = direction("forward", sections)
    reverse = direction("reverse", list(reversed(sections)))
    lower = ("equal" if math.isclose(forward["max_tension_lb"], reverse["max_tension_lb"], rel_tol=1e-12)
             else "forward" if forward["max_tension_lb"] < reverse["max_tension_lb"] else "reverse")
    return {
        "status": "partial", "evidence": evidence, "inputs": dict(data),
        "configuration": configuration, "weight_correction": weight_correction,
        "jam_ratio": ratio, "jam_comparison": "fail" if jam_min <= ratio <= jam_max else "pass",
        "fill_pct": fill_pct, "fill_comparison": "pass" if fill_pct <= fill_limit else "fail",
        "allowable_tension_lb": allowable_tension, "lower_tension_direction": lower,
        "directions": [forward, reverse],
        "limitations": (
            "Implements the supplied vendor model for three identical single cables in one "
            "constant-diameter conduit. Vertical straights use Southwire Power Cable Installation "
            "Guide (2005) E-8/E-9 at 90 degrees; vertical_bend_approx uses its E-15 approximation "
            "and bend sidewall model, not the exact vertical-bend equations. This external source's "
            "applicability to the project and any approximation require independent review. Reverse "
            "order assumes the same friction in both directions. Slopes are not calculated; external "
            "sections are supplied results, not verified by this tool. Changing conduit diameters, "
            "bend tangency, geometry, lubrication, "
            "splices, reel limits and source applicability are not checked. Straight lengths "
            "must be tangent-to-tangent; limits and material data require independent review. "
            "This is not a pulling-plan or safety approval."
        ),
    }
