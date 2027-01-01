"""Screen a three-single-conductor pull using supplied vendor equations."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.thermal_installations import _integer


def _vertical_bend_rk4(
    t_in: float,
    w_tot: float,
    r_ft: float,
    angle_deg: float,
    mu_eff: float,
    transition: str,
) -> tuple[float, float, float]:
    """Exact Rifenburg/Southwire vertical circular-arc integration returning (t_out, t_peak_on_arc, max_normal_lb_per_ft)."""
    theta = math.radians(angle_deg)
    n_steps = 200
    dphi = theta / n_steps

    def _deriv_and_normal(phi: float, t_val: float) -> tuple[float, float]:
        # phi in [0, theta] tracks distance s = R * phi along arc from entry (0) to exit (theta)
        if transition == "horiz_to_up":
            # Bottom elbow (concave up) pulled horizontal -> upward
            normal = (t_val / r_ft) + w_tot * math.cos(phi)
            dtdphi = r_ft * (w_tot * math.sin(phi) + mu_eff * normal)
        elif transition == "down_to_horiz":
            # Bottom elbow (concave up) pulled downward -> horizontal (phi=0 at vertical entry, gamma=theta-phi)
            gamma = theta - phi
            normal = (t_val / r_ft) + w_tot * math.cos(gamma)
            dtdphi = r_ft * (-w_tot * math.sin(gamma) + mu_eff * normal)
        elif transition == "up_to_horiz":
            # Top elbow (concave down) pulled upward -> horizontal (gamma=theta-phi)
            gamma = theta - phi
            normal = abs((t_val / r_ft) - w_tot * math.cos(gamma))
            dtdphi = r_ft * (w_tot * math.sin(gamma) + mu_eff * normal)
        else:  # "horiz_to_down"
            # Top elbow (concave down) pulled horizontal -> downward (gamma=phi)
            normal = abs((t_val / r_ft) - w_tot * math.cos(phi))
            dtdphi = r_ft * (-w_tot * math.sin(phi) + mu_eff * normal)
        return dtdphi, normal

    t_cur = t_in
    t_pk = t_in
    _, n0 = _deriv_and_normal(0.0, t_cur)
    max_n = n0
    for idx in range(n_steps):
        p0 = idx * dphi
        k1, n_a = _deriv_and_normal(p0, t_cur)
        k2, _ = _deriv_and_normal(p0 + 0.5 * dphi, t_cur + 0.5 * dphi * k1)
        k3, _ = _deriv_and_normal(p0 + 0.5 * dphi, t_cur + 0.5 * dphi * k2)
        k4, _ = _deriv_and_normal(p0 + dphi, t_cur + dphi * k3)
        max_n = max(max_n, n_a)
        t_cur = t_cur + (dphi / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
        if t_cur < 0.0:
            raise InputError("vertical_bend_exact has negative calculated tension; the taut-cable model is inapplicable")
        t_pk = max(t_pk, t_cur)
    _, n_end = _deriv_and_normal(theta, t_cur)
    max_n = max(max_n, n_end)
    return t_cur, t_pk, max_n


_REVERSE_TRANSITION = {
    "horiz_to_up": "down_to_horiz",
    "down_to_horiz": "horiz_to_up",
    "up_to_horiz": "horiz_to_down",
    "horiz_to_down": "up_to_horiz",
}


def check_cable_pull(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {
        "evidence", "cable_count", "cable_diameter_in", "conduit_inside_diameter_in",
        "weight_per_cable_lb_per_ft", "conductor_area_cmil", "load_bearing_conductors",
        "tension_coefficient_lb_per_cmil", "tension_cap_lb", "initial_tension_lb",
        "max_sidewall_lb_per_ft", "minimum_bend_radius_in", "fill_limit_pct",
        "jam_ratio_min", "jam_ratio_max", "sections",
    }
    optional = {
        "conductor_area_cmil", "load_bearing_conductors", "tension_coefficient_lb_per_cmil",
        "tension_cap_lb", "max_sidewall_lb_per_ft", "minimum_bend_radius_in",
        "fill_limit_pct", "jam_ratio_min", "jam_ratio_max",
    }
    check_keys(data, fields - optional - {"cable_count"}, fields, "input")
    missing_inputs = sorted(key for key in optional if data.get(key) is None)

    def optional_number(key: str) -> float | None:
        return number(data[key], key) if data.get(key) is not None else None

    evidence = text(data["evidence"], "evidence")
    n_cables = _integer(data["cable_count"], "cable_count", 1, 4) if data.get("cable_count") is not None else 3
    diameter = number(data["cable_diameter_in"], "cable_diameter_in")
    conduit = number(data["conduit_inside_diameter_in"], "conduit_inside_diameter_in")
    if n_cables == 1:
        if conduit <= diameter:
            raise InputError("conduit diameter must exceed the cable diameter")
    elif n_cables in (2, 3):
        if conduit <= 2 * diameter:
            raise InputError("conduit diameter must exceed twice the cable diameter for the supplied configuration model")
    else:
        if conduit <= 2.41421356 * diameter:
            raise InputError("conduit diameter must exceed 2.414 times the cable diameter for 4-cable configuration")
    weight = number(data["weight_per_cable_lb_per_ft"], "weight_per_cable_lb_per_ft")
    area = optional_number("conductor_area_cmil")
    bearing = (_integer(data["load_bearing_conductors"], "load_bearing_conductors", 1, n_cables)
               if data.get("load_bearing_conductors") is not None else None)
    coefficient = optional_number("tension_coefficient_lb_per_cmil")
    cap = optional_number("tension_cap_lb")
    initial = number(data["initial_tension_lb"], "initial_tension_lb", allow_zero=True)
    max_sidewall = optional_number("max_sidewall_lb_per_ft")
    minimum_radius = optional_number("minimum_bend_radius_in")
    fill_limit = optional_number("fill_limit_pct")
    if fill_limit is not None and fill_limit > 100:
        raise InputError("fill_limit_pct must not exceed 100")
    jam_min = optional_number("jam_ratio_min")
    jam_max = optional_number("jam_ratio_max")
    if jam_max is not None and jam_min is not None and jam_max < jam_min:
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
        elif kind == "vertical_bend_exact":
            fields = common | {"angle_deg", "radius_in", "friction", "forward_transition"}
        elif kind == "vertical_straight":
            fields = common | {"length_ft", "forward_direction"}
        elif kind == "external":
            fields = common | {"forward", "reverse"}
        else:
            raise InputError(
                f"{label}.kind must be straight or bend, vertical_straight, vertical_bend_approx, vertical_bend_exact or external"
            )
        check_keys(section, fields, fields, label)
        ident = text(section["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another section")
        seen.add(ident)
        item: dict[str, Any] = {
            "id": ident, "kind": kind,
            "evidence": text(section["evidence"], f"{label}.evidence"),
        }
        if kind in {"straight", "bend", "vertical_bend_approx", "vertical_bend_exact"}:
            item["friction"] = number(section["friction"], f"{label}.friction", allow_zero=True)
        if kind in {"straight", "vertical_straight"}:
            item["length_ft"] = number(section["length_ft"], f"{label}.length_ft", allow_zero=True)
            if kind == "vertical_straight":
                orientation = text(section["forward_direction"], f"{label}.forward_direction")
                if orientation not in {"up", "down"}:
                    raise InputError(f"{label}.forward_direction must be up or down")
                item["forward_direction"] = orientation
        elif kind in {"bend", "vertical_bend_approx", "vertical_bend_exact"}:
            angle = number(section["angle_deg"], f"{label}.angle_deg")
            if angle > 180:
                raise InputError(f"{label}.angle_deg must not exceed 180")
            item["angle_deg"] = angle
            item["radius_in"] = number(section["radius_in"], f"{label}.radius_in")
            if kind == "vertical_bend_exact":
                tr = text(section["forward_transition"], f"{label}.forward_transition").lower()
                if tr not in _REVERSE_TRANSITION:
                    raise InputError(f"{label}.forward_transition must be one of {sorted(_REVERSE_TRANSITION)}")
                item["forward_transition"] = tr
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
    if n_cables >= 2 and ratio_term >= 1:
        raise InputError("conduit diameter is too close to twice the cable diameter for this numeric model")
    if n_cables == 1:
        configuration = "single"
        weight_correction = 1.0
    elif n_cables == 2:
        configuration = "two_cradled"
        weight_correction = 1.0 / math.sqrt(1.0 - ratio_term ** 2)
    elif n_cables == 3:
        configuration = "triangular" if ratio < 2.8 else "cradled"
        weight_correction = (1 / math.sqrt(1 - ratio_term ** 2) if configuration == "triangular"
                             else 1 + (4 / 3) * ratio_term ** 2)
    else:
        configuration = "four_diamond"
        weight_correction = 1.0 + 2.0 * (ratio_term ** 2)
    fill_pct = (100 * n_cables) * (diameter / conduit) ** 2
    conductor_limit = (coefficient * area * bearing
                       if coefficient is not None and area is not None and bearing is not None else None)
    tension_limits = [value for value in (conductor_limit, cap) if value is not None]
    allowable_tension = min(tension_limits) if len(tension_limits) == 2 else None
    if not all(math.isfinite(v) for v in (ratio, weight_correction, fill_pct, *tension_limits)):
        raise InputError("pulling calculation exceeds the supported numeric range")

    def _sidewall_from_normal(normal_per_ft: float) -> float:
        if configuration in ("single", "two_cradled"):
            return weight_correction * normal_per_ft
        if configuration in ("triangular", "four_diamond"):
            return 0.5 * weight_correction * normal_per_ft
        return (3 * weight_correction - 2) * normal_per_ft / 3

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
                    tension += weight_correction * section["friction"] * (n_cables * weight) * section["length_ft"]
                elif section["kind"] == "vertical_straight":
                    up = (section["forward_direction"] == "up") == (name == "forward")
                    tension += (1 if up else -1) * (n_cables * weight) * section["length_ft"]
                    if tension < 0:
                        raise InputError(f"section {section['id']!r} {name} has negative calculated tension; "
                                         "the taut-cable model is inapplicable")
                elif section["kind"] in {"bend", "vertical_bend_approx"}:
                    tension *= math.exp(weight_correction * section["friction"] * math.radians(section["angle_deg"]))
                    radius_ft = section["radius_in"] / 12
                    if radius_ft == 0:
                        raise InputError(f"section {section['id']!r} radius is below the supported numeric range")
                    sw = _sidewall_from_normal(tension / radius_ft)
                    max_sw = max(max_sw, sw)
                elif section["kind"] == "vertical_bend_exact":
                    radius_ft = section["radius_in"] / 12
                    if radius_ft == 0:
                        raise InputError(f"section {section['id']!r} radius is below the supported numeric range")
                    tr = section["forward_transition"] if name == "forward" else _REVERSE_TRANSITION[section["forward_transition"]]
                    tension, arc_pk, max_norm = _vertical_bend_rk4(
                        tension, n_cables * weight, radius_ft, section["angle_deg"],
                        weight_correction * section["friction"], tr,
                    )
                    peak = max(peak, arc_pk)
                    sw = _sidewall_from_normal(max_norm)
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
                "radius_comparison": (
                    "not_evaluated_missing_inputs" if minimum_radius is None else
                    "pass" if section["radius_in"] >= minimum_radius else "fail"
                ) if section["kind"] in {"bend", "vertical_bend_approx", "vertical_bend_exact"} else None,
            })
        approximate = any(section["kind"] == "vertical_bend_approx" for section in ordered)
        tension_comparison = (
            "fail" if any(peak > limit for limit in tension_limits) else
            "pass" if allowable_tension is not None else "not_evaluated_missing_inputs"
        )
        sidewall_comparison = (
            "not_evaluated_missing_inputs" if max_sidewall is None else
            "pass" if max_sw <= max_sidewall else "fail"
        )
        if approximate:
            if tension_comparison in {"pass", "fail"}:
                tension_comparison = ("inconclusive_approximate_model" if tension_comparison == "pass"
                                      else "fail_approximate_model")
            if sidewall_comparison in {"pass", "fail"}:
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
        "status": "partial", "evidence": evidence, "inputs": dict(data), "missing_inputs": missing_inputs,
        "configuration": configuration, "weight_correction": weight_correction,
        "jam_ratio": ratio, "jam_comparison": (
            "not_evaluated_missing_inputs" if jam_min is None or jam_max is None else
            "fail" if jam_min <= ratio <= jam_max else "pass"),
        "fill_pct": fill_pct, "fill_comparison": (
            "not_evaluated_missing_inputs" if fill_limit is None else
            "pass" if fill_pct <= fill_limit else "fail"),
        "allowable_tension_lb": allowable_tension,
        "known_tension_limits_lb": {"conductor": conductor_limit, "cap": cap},
        "lower_tension_direction": lower,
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
