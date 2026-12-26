"""Partial numerical comparisons for explicitly proposed frame temporary works."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from engineering.civil.construction_planning.frame_programme import _csv, _num, _unique, _unique_json_object
from engineering.common.validation import InputError, check_keys, mapping, text


SOURCE_KEYS = {
    "zone_work_schedule_path", "zone_schedule_path", "slab_schedule_path", "storey_schedule_path",
    "occupation_path", "shoring_catalogue_path", "shoring_grid_path", "scaffold_catalogue_path",
    "scaffold_components_path", "scaffold_duty_path", "parameter_path", "crane_chart_path",
    "crane_positions_path", "temporary_works_path",
}


CONFIG_KEYS = SOURCE_KEYS | {
    "evidence", "occupation_inventory_complete", "component_selection", "duty_selection",
}


def _named_csv(sources: dict[str, bytes], key: str, fields: set[str], ident: str) -> dict[str, dict[str, str]]:
    return _unique(_csv(sources[key], fields, key), ident, key)


def _compare(actual: bool) -> str:
    return "pass" if actual else "fail"


def _yes_no(value: object, label: str) -> bool:
    value = text(value, label).casefold()
    if value not in ("yes", "no"):
        raise InputError(f"{label} must be yes or no")
    return value == "yes"


def check_frame_temporary(config: object, sources: dict[str, bytes]) -> dict[str, Any]:
    """Compare listed candidates to supplied project values; never approve construction."""
    config = mapping(config, "input")
    check_keys(config, CONFIG_KEYS, CONFIG_KEYS, "input")

    def selection(name: str, fields: set[str]) -> dict[str, str]:
        chosen = mapping(config[name], name)
        check_keys(chosen, fields | {"evidence"}, fields | {"evidence"}, name)
        return {key: text(chosen[key], f"{name}.{key}") for key in sorted(fields | {"evidence"})}

    component = selection("component_selection", {"plank", "brace"})
    duty_class = selection("duty_selection", {"crane_bucket", "occupied_below", "other"})
    evidence = text(config["evidence"], "evidence")
    complete = config["occupation_inventory_complete"]
    if not isinstance(complete, bool):
        raise InputError("occupation_inventory_complete must be a boolean")
    for key in SOURCE_KEYS:
        text(config[key], key)
        if key not in sources or not isinstance(sources[key], bytes):
            raise InputError(f"{key} source bytes were not supplied")

    zones = _named_csv(sources, "zone_work_schedule_path",
                       {"zone_lift", "zone", "level", "area_sf", "face_length_ft", "scaffold_height_ft", "wind_exposed_sf", "heaviest_pick_lb"}, "zone_lift")
    geometry = _named_csv(sources, "zone_schedule_path", {"zone_id", "x0_ft", "x1_ft", "y0_ft", "y1_ft"}, "zone_id")
    slabs = _csv(sources["slab_schedule_path"], {"level", "zone", "self_weight_psf", "placement_method"}, "slab schedule")
    slab_index = {}
    for row in slabs:
        key = (text(row["level"], "slab.level"), text(row["zone"], "slab.zone"))
        if key in slab_index:
            raise InputError(f"duplicate slab schedule entry for {key}")
        slab_index[key] = row
    storeys = _named_csv(sources, "storey_schedule_path", {"level_id", "lift_base_ft", "soffit_ft"}, "level_id")
    occupations = _named_csv(sources, "occupation_path", {"zone_lift", "space_below_in_use"}, "zone_lift")
    shores = _named_csv(sources, "shoring_catalogue_path", {"post_type", "max_extension_ft", "rated_capacity_lb"}, "post_type")
    grids = _csv(sources["shoring_grid_path"], {"spacing_ft"}, "shoring grid")
    spacings = [_num(row["spacing_ft"], "grid.spacing_ft", positive=True) for row in grids]
    systems = _named_csv(sources, "scaffold_catalogue_path", {"system", "base_width_ft", "bay_length_ft", "frame_height_ft"}, "system")
    components = _named_csv(sources, "scaffold_components_path", {"component", "width_in", "ultimate_capacity_lb"}, "component")
    duties = _named_csv(sources, "scaffold_duty_path", {"duty_class", "maximum_intended_load_lb_per_bay"}, "duty_class")
    params = _named_csv(sources, "parameter_path", {"parameter", "value", "unit", "clause"}, "parameter")
    positions = _named_csv(sources, "crane_positions_path", {"position_id", "x_ft", "y_ft", "max_radius_ft", "distance_to_power_line_ft"}, "position_id")
    chart = _csv(sources["crane_chart_path"], {"radius_ft", "rated_capacity_lb"}, "crane chart")
    points = sorted((_num(row["radius_ft"], "chart.radius_ft", positive=True),
                     _num(row["rated_capacity_lb"], "chart.rated_capacity_lb", positive=True)) for row in chart)
    if len(points) < 2 or len({point[0] for point in points}) != len(points):
        raise InputError("crane chart must contain at least two unique radii")
    required_params = {
        "formwork_psf", "live_load_pump_psf", "live_load_bucket_psf", "protective_deck_psf",
        "form_assembly_depth_ft", "construction_wind_psf", "notional_lateral_fraction",
        "scaffold_capacity_factor", "platform_min_width_in", "platform_front_edge_max_in",
        "height_to_base_ratio_limit", "tie_interval_narrow_ft", "tie_interval_wide_ft",
        "tie_horizontal_interval_max_ft", "allowable_bearing_psf", "fall_protection_height_ft",
        "guardrail_min_height_in", "guardrail_max_height_in", "table_a_min_approach_ft",
    }
    if not required_params <= params.keys():
        raise InputError(f"parameter schedule is missing: {', '.join(sorted(required_params - params.keys()))}")
    plank, brace_type = component["plank"], component["brace"]
    if not {plank, brace_type} <= components.keys():
        raise InputError("component_selection must name components in the scaffold component catalogue")
    p = {key: _num(params[key]["value"], f"parameter.{key}", positive=True) for key in required_params}
    if p["notional_lateral_fraction"] > 1:
        raise InputError("notional_lateral_fraction must not exceed 1")
    if p["guardrail_min_height_in"] > p["guardrail_max_height_in"]:
        raise InputError("guardrail minimum height exceeds maximum height")
    if not {duty_class[key] for key in ("crane_bucket", "occupied_below", "other")} <= duties.keys():
        raise InputError("duty_selection must name classes in the scaffold duty schedule")
    if not spacings or not zones:
        raise InputError("zone and shore-grid schedules must not be empty")
    try:
        temp = json.loads(sources["temporary_works_path"].decode("utf-8-sig"), object_pairs_hook=_unique_json_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"temporary works JSON could not be read: {exc}") from exc
    proposed = mapping(mapping(temp, "temporary works").get("zone_lifts"), "temporary works.zone_lifts")
    unexpected = sorted(set(proposed) - set(zones))
    reports = []
    missing_inputs = []
    for ident, row in zones.items():
        if ident not in proposed:
            reports.append({"zone_lift": ident, "comparison": "inconclusive", "reason": "temporary works not supplied"})
            continue
        zone, level = row["zone"], row["level"]
        zone_missing = []
        if zone not in geometry:
            zone_missing.append(f"zone_schedule_path has no geometry row for zone {zone!r}")
        if level not in storeys:
            zone_missing.append(f"storey_schedule_path has no row for level {level!r}")
        if (level, zone) not in slab_index:
            zone_missing.append(
                f"slab_schedule_path has no row for level {level!r}, zone {zone!r}"
            )
        if zone_missing:
            reports.append({
                "zone_lift": ident, "comparison": "inconclusive",
                "missing_inputs": zone_missing,
            })
            missing_inputs.extend(f"{ident}: {item}" for item in zone_missing)
            continue
        slab, storey, geom = slab_index[(level, zone)], storeys[level], geometry[zone]
        placement = text(slab["placement_method"], f"{ident}.placement_method")
        if placement not in ("pump", "crane_bucket"):
            raise InputError(f"{ident} placement_method must be pump or crane_bucket")
        occupied = _yes_no(occupations[ident]["space_below_in_use"], f"{ident}.space_below_in_use") if ident in occupations else False
        occupied_known = ident in occupations or complete
        candidate = mapping(proposed[ident], f"temporary works.{ident}")
        shore = mapping(candidate.get("shoring"), f"{ident}.shoring")
        scaffold = mapping(candidate.get("scaffold"), f"{ident}.scaffold")
        brace = mapping(candidate.get("bracing"), f"{ident}.bracing")
        crane = mapping(candidate.get("crane"), f"{ident}.crane")
        post = text(shore.get("post_type"), f"{ident}.post_type")
        if post not in shores:
            raise InputError(f"{ident} uses an unknown shore post")
        spacing = _num(shore.get("spacing_ft"), f"{ident}.spacing_ft", positive=True)
        posts = _num(shore.get("posts"), f"{ident}.posts", integer=True, positive=True)
        declared_load = _num(shore.get("design_load_per_post_lb"), f"{ident}.design_load_per_post_lb", positive=True)
        load_psf = (_num(slab["self_weight_psf"], f"{ident}.self_weight_psf", positive=True) + p["formwork_psf"]
                    + p["live_load_bucket_psf" if placement == "crane_bucket" else "live_load_pump_psf"]
                    + (p["protective_deck_psf"] if occupied else 0))
        demand = load_psf * spacing ** 2
        area = _num(row["area_sf"], f"{ident}.area_sf", positive=True)
        extension = (_num(storey["soffit_ft"], f"{ident}.soffit_ft") -
                     _num(storey["lift_base_ft"], f"{ident}.lift_base_ft") - p["form_assembly_depth_ft"])
        if extension <= 0:
            raise InputError(f"{ident} required shore extension is not positive")
        shore_report = {
            "load_psf": load_psf if occupied_known else None,
            "load_per_post_lb": demand if occupied_known else None,
            "required_extension_ft": extension, "area_only_post_lower_bound": math.ceil(area / spacing ** 2),
            "grid_comparison": _compare(any(math.isclose(spacing, x, rel_tol=0, abs_tol=1e-9) for x in spacings)),
            "declared_load_comparison": _compare(abs(declared_load - demand) <= 0.02 * demand),
            "capacity_comparison": _compare(demand <= _num(shores[post]["rated_capacity_lb"], "post.capacity", positive=True)),
            "extension_comparison": _compare(extension <= _num(shores[post]["max_extension_ft"], "post.extension", positive=True)),
            "post_lower_bound_comparison": _compare(posts >= math.ceil(area / spacing ** 2)),
            "occupation_basis": "known" if occupied_known else "inconclusive",
        }
        if not occupied_known:
            for name in ("declared_load_comparison", "capacity_comparison"):
                shore_report[name] = "inconclusive"
        wind = _num(row["wind_exposed_sf"], f"{ident}.wind_exposed_sf", positive=True)
        lateral = max(wind * p["construction_wind_psf"], p["notional_lateral_fraction"] * load_psf * area)
        lateral_system = text(brace.get("lateral_system"), f"{ident}.lateral_system")
        bays = _num(brace.get("braced_bays"), f"{ident}.braced_bays", integer=True)
        declared_capacity = _num(brace.get("capacity_lb"), f"{ident}.bracing.capacity_lb")
        if lateral_system == "temporary_bracing":
            capacity = bays * _num(components[brace_type]["ultimate_capacity_lb"], f"{brace_type}.capacity", positive=True)
            brace_report = {"demand_lb": lateral if occupied_known else None, "capacity_lb": capacity,
                            "declared_capacity_comparison": _compare(math.isclose(capacity, declared_capacity, rel_tol=0, abs_tol=1e-6)),
                            "capacity_comparison": _compare(capacity >= lateral) if occupied_known else "inconclusive"}
        elif lateral_system == "adjacent_diaphragm":
            if bays != 0:
                raise InputError(f"{ident} adjacent_diaphragm must have zero braced bays")
            brace_report = {"demand_lb": lateral if occupied_known else None, "capacity_comparison": "inconclusive",
                            "reason": "adjacent diaphragm maturity, load path and capacity are not evaluated"}
        else:
            raise InputError(f"{ident}.lateral_system must be temporary_bracing or adjacent_diaphragm")

        system = text(scaffold.get("system"), f"{ident}.scaffold.system")
        if system not in systems:
            raise InputError(f"{ident} uses an unknown scaffold system")
        system_data = systems[system]
        width = _num(system_data["base_width_ft"], f"{ident}.base_width_ft", positive=True)
        bay_length = _num(system_data["bay_length_ft"], f"{ident}.bay_length_ft", positive=True)
        frame_height = _num(system_data["frame_height_ft"], f"{ident}.frame_height_ft", positive=True)
        face = _num(row["face_length_ft"], f"{ident}.face_length_ft", positive=True)
        height = _num(row["scaffold_height_ft"], f"{ident}.scaffold_height_ft", positive=True)
        bay_count = _num(scaffold.get("bays"), f"{ident}.scaffold.bays", integer=True, positive=True)
        plank_count = _num(scaffold.get("planks_per_bay"), f"{ident}.planks_per_bay", integer=True, positive=True)
        plank_width = _num(components[plank]["width_in"], f"{plank}.width_in", positive=True)
        plank_capacity = _num(components[plank]["ultimate_capacity_lb"], f"{plank}.capacity", positive=True)
        platform_width = plank_count * plank_width
        platform_capacity = plank_count * plank_capacity
        duty = duty_class["crane_bucket" if placement == "crane_bucket" else "occupied_below" if occupied else "other"]
        intended = _num(duties[duty]["maximum_intended_load_lb_per_bay"], f"{duty}.maximum_intended_load_lb_per_bay", positive=True)
        declared_width = _num(scaffold.get("platform_width_in"), f"{ident}.platform_width_in", positive=True)
        declared_platform_capacity = _num(scaffold.get("platform_capacity_lb"), f"{ident}.platform_capacity_lb", positive=True)
        declared_intended = _num(scaffold.get("maximum_intended_load_lb"), f"{ident}.maximum_intended_load_lb", positive=True)
        declared_base = _num(scaffold.get("base_width_ft"), f"{ident}.base_width_ft", positive=True)
        declared_height = _num(scaffold.get("height_ft"), f"{ident}.height_ft", positive=True)
        declared_ratio = _num(scaffold.get("height_to_base_ratio"), f"{ident}.height_to_base_ratio", positive=True)
        frame_lifts = _num(scaffold.get("frame_lifts"), f"{ident}.frame_lifts", integer=True, positive=True)
        frames = _num(scaffold.get("frames"), f"{ident}.frames", integer=True, positive=True)
        platform_levels = _num(scaffold.get("platform_levels"), f"{ident}.platform_levels", integer=True, positive=True)
        planks = _num(scaffold.get("planks"), f"{ident}.planks", integer=True, positive=True)
        guardrails = _num(scaffold.get("guardrails"), f"{ident}.guardrails", integer=True)
        rail_height = _num(scaffold.get("guardrail_height_in"), f"{ident}.guardrail_height_in", positive=True)
        bearing = _num(scaffold.get("bearing_pressure_psf"), f"{ident}.bearing_pressure_psf")
        gap = _num(scaffold.get("front_edge_gap_in"), f"{ident}.front_edge_gap_in")
        front_guardrail = _yes_no(scaffold.get("front_edge_guardrail"), f"{ident}.front_edge_guardrail")
        mudsill = _yes_no(scaffold.get("mudsill"), f"{ident}.mudsill")
        scaffold_report = {
            "duty_class": duty if occupied_known else "inconclusive",
            "required_bays": math.ceil(face / bay_length), "calculated_platform_width_in": platform_width,
            "calculated_platform_capacity_lb": platform_capacity,
            "maximum_intended_load_lb": intended if occupied_known else None,
            "bay_comparison": _compare(bay_count >= math.ceil(face / bay_length)),
            "base_comparison": _compare(math.isclose(declared_base, width, rel_tol=0, abs_tol=1e-6)),
            "height_comparison": _compare(abs(declared_height - height) <= 0.51),
            "ratio_comparison": _compare(abs(declared_ratio - height / width) <= 0.05),
            "frame_count_comparison": _compare(
                frame_lifts >= math.ceil(height / frame_height) and frames >= (bay_count + 1) * frame_lifts),
            "plank_count_comparison": _compare(planks >= bay_count * plank_count * platform_levels),
            "guardrail_count_comparison": _compare(
                guardrails >= (bay_count + 2 + (bay_count if front_guardrail else 0)) * platform_levels),
            "width_comparison": _compare(math.isclose(declared_width, platform_width, rel_tol=0, abs_tol=1e-6) and platform_width >= p["platform_min_width_in"]),
            "declared_capacity_comparison": _compare(math.isclose(declared_platform_capacity, platform_capacity, rel_tol=0, abs_tol=1e-6)),
            "load_comparison": _compare(declared_intended == intended and platform_capacity >= p["scaffold_capacity_factor"] * intended) if occupied_known else "inconclusive",
            "front_edge_comparison": _compare(gap <= p["platform_front_edge_max_in"] or front_guardrail),
            "guardrail_height_comparison": _compare(p["guardrail_min_height_in"] <= rail_height <= p["guardrail_max_height_in"]),
            "bearing_comparison": _compare(mudsill and bearing <= p["allowable_bearing_psf"]),
        }
        if height / width > p["height_to_base_ratio_limit"]:
            raw_levels = scaffold.get("tie_levels_ft")
            if not isinstance(raw_levels, list):
                raise InputError(f"{ident}.tie_levels_ft must be a list")
            ties = [_num(item, f"{ident}.tie_levels_ft", positive=True) for item in raw_levels]
            columns = _num(scaffold.get("tie_columns"), f"{ident}.tie_columns", integer=True)
            count = _num(scaffold.get("ties"), f"{ident}.ties", integer=True)
            interval = p["tie_interval_narrow_ft"] if width <= 3 else p["tie_interval_wide_ft"]
            max_horizontal = p["tie_horizontal_interval_max_ft"]
            if max_horizontal <= 0:
                raise InputError("tie_horizontal_interval_max_ft must be positive")
            closest = math.floor((p["height_to_base_ratio_limit"] * width) / frame_height + 0.5) * frame_height
            valid_ties = (
                bool(ties) and ties == sorted(set(ties)) and
                abs(ties[0] - closest) <= frame_height / 2 and
                all(b - a <= interval for a, b in zip(ties, ties[1:])) and
                ties[-1] <= height and height - ties[-1] <= p["height_to_base_ratio_limit"] * width and
                columns >= math.ceil(face / max_horizontal) + 1 and count >= columns * len(ties)
            )
            scaffold_report["tie_layout_comparison"] = _compare(valid_ties)
        else:
            scaffold_report["tie_layout_comparison"] = "not_required_by_ratio"

        pos = text(crane.get("position"), f"{ident}.crane.position")
        if pos not in positions:
            raise InputError(f"{ident} uses an unknown crane position")
        pos_data = positions[pos]
        x0, x1, y0, y1 = (_num(geom[field], f"{ident}.{field}") for field in ("x0_ft", "x1_ft", "y0_ft", "y1_ft"))
        if x1 <= x0 or y1 <= y0:
            raise InputError(f"{ident} zone extents must increase")
        x = _num(pos_data["x_ft"], f"{pos}.x_ft")
        y = _num(pos_data["y_ft"], f"{pos}.y_ft")
        radius = math.hypot((x0 + x1) / 2 - x, (y0 + y1) / 2 - y)
        declared_radius = _num(crane.get("radius_ft"), f"{ident}.crane.radius_ft")
        declared_rating = _num(crane.get("rated_capacity_lb"), f"{ident}.crane.rated_capacity_lb")
        rating = next((a[1] + (radius - a[0]) * (b[1] - a[1]) / (b[0] - a[0])
                       for a, b in zip(points, points[1:]) if a[0] <= radius <= b[0]), None)
        option = text(crane.get("encroachment_option"), f"{ident}.encroachment_option")
        if option not in ("option1", "option2", "option3"):
            raise InputError(f"{ident} must use a recognized crane encroachment option")
        approach = _num(crane.get("min_approach_ft"), f"{ident}.min_approach_ft")
        demarcated = _num(crane.get("demarcated_radius_ft"), f"{ident}.demarcated_radius_ft")
        crane_report = {
            "calculated_radius_ft": radius, "interpolated_capacity_lb": rating,
            "radius_comparison": _compare(abs(declared_radius - radius) <= 2 and radius <= _num(pos_data["max_radius_ft"], f"{pos}.max_radius_ft", positive=True)),
            "capacity_comparison": "inconclusive" if rating is None else _compare(
                abs(declared_rating - rating) <= 0.02 * rating and rating >= _num(row["heaviest_pick_lb"], f"{ident}.heaviest_pick_lb", positive=True)),
            "option3_distance_comparison": "inconclusive" if option != "option3" else _compare(
                approach >= p["table_a_min_approach_ft"] and radius <= demarcated <=
                _num(pos_data["distance_to_power_line_ft"], f"{pos}.distance_to_power_line_ft") - approach),
        }
        reports.append({"zone_lift": ident, "comparison": "partial", "shoring": shore_report,
                        "bracing": brace_report, "scaffold": scaffold_report, "crane": crane_report})
    return {
        "status": "partial", "evidence": evidence, "occupation_inventory_complete": complete,
        "sources": {key: {"path": config[key], "sha256": hashlib.sha256(sources[key]).hexdigest()} for key in sorted(SOURCE_KEYS)},
        "component_selection": component, "duty_selection": duty_class,
        "zone_lifts": reports, "unexpected_temporary_works_zone_lifts": unexpected,
        "missing_inputs": missing_inputs,
        "limitations": (
            "Compares selected inputs and catalog values only. Source data, adoption, occupancy completeness, "
            "shore distribution, existing supports, lateral bracing connections and anchorage, diaphragm maturity, "
            "scaffold leg and tie capacities, real tie positions, plank span and end bearing, guardrail coverage, "
            "actual bearing pressure, "
            "access, fall protection, equipment self-weight and all other structural and safety requirements "
            "are not verified. Crane interpolation assumes the supplied chart applies and does not check load "
            "envelope, operating conditions, electrical procedure or actual clearance. Missing occupancy "
            "information makes affected comparisons inconclusive. This is not a temporary-works design, "
            "verification of regulations, site clearance or approval to construct."
        ),
    }
