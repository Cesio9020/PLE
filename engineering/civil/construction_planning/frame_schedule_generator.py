"""Generate a conservative candidate frame programme from issued records."""

from __future__ import annotations

import csv
import hashlib
import json
from io import StringIO
from typing import Any

from engineering.civil.construction_planning.frame_programme import (
    SOURCE_KEYS as CHECK_SOURCE_KEYS,
    _csv, _num, _predecessors, _unique, _unique_json_object, activity_codes, check_frame_programme,
)
from engineering.common.validation import InputError, check_keys, mapping, sequence, text


SOURCE_KEYS = CHECK_SOURCE_KEYS - {"programme_path"}
FIELDS = ("activity_id", "zone", "level", "activity_type", "predecessors",
          "duration_days", "start_day", "finish_day", "crew", "crane_hours",
          "workspace_volume_cf")
OCCUPANCY_FIELDS = ("zone_lift", "zone", "level", "occupied_from_day", "occupied_to_day",
                    "shored_from_day", "shored_to_day", "crane_hours_total", "laydown_units")
ROLES = ("COL", "SCAF", "SHOR", "RBAR", "POUR", "STRK", "SCST")


def _csv_bytes(fields: tuple[str, ...], rows: list[dict[str, Any]]) -> bytes:
    out = StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


class _ScheduleNotFound(InputError):
    """A bounded heuristic did not place all work."""


def generate_frame_schedule(config: object, sources: dict[str, bytes]) -> dict[str, Any]:
    """Propose dates and reshore windows, without designing temporary works."""
    for attempt in range(32):
        try:
            return _generate(config, sources, attempt)
        except _ScheduleNotFound as exc:
            last_error = exc
    raise InputError(f"heuristic could not find a schedule after 32 orderings: {last_error}; "
                     "this does not prove infeasibility") from last_error


def _generate(config: object, sources: dict[str, bytes], attempt: int) -> dict[str, Any]:
    config = mapping(config, "input")
    keys = SOURCE_KEYS | {"evidence", "additional_role_dependencies", "role_dependencies_evidence"}
    check_keys(config, keys, keys | {"activity_codes"}, "input")
    codes = activity_codes(config)
    role_of = {code: role for role, code in codes.items()}
    evidence = text(config["evidence"], "evidence")
    dependency_evidence = text(config["role_dependencies_evidence"], "role_dependencies_evidence")
    raw_dependencies = mapping(config["additional_role_dependencies"], "additional_role_dependencies")
    check_keys(raw_dependencies, set(role_of), set(role_of), "additional_role_dependencies")
    role_dependencies: dict[str, list[str]] = {}
    for role in ROLES:
        code = codes[role]
        dependencies = [role_of.get(text(value, f"dependencies for {code}"), "")
                        for value in sequence(raw_dependencies[code], f"dependencies for {code}")]
        if (len(dependencies) != len(set(dependencies))
                or any(dependency not in ROLES[:ROLES.index(role)] for dependency in dependencies)):
            raise InputError(f"dependencies for {code} must be unique and earlier in the supported role order")
        role_dependencies[role] = dependencies
    for key in SOURCE_KEYS:
        text(config[key], key)
        if key not in sources or not isinstance(sources[key], bytes):
            raise InputError(f"{key} source bytes were not supplied")

    check_config = {**{key: config[key] for key in SOURCE_KEYS}, "evidence": evidence,
                    "programme_path": "<generated candidate>", "activity_codes": config.get("activity_codes")}
    check_sources = {**sources, "programme_path": _csv_bytes(FIELDS, [])}
    check_frame_programme(check_config, check_sources)
    activities = _unique(_csv(sources["activity_list_path"],
                               {"activity_id", "zone_lift", "zone", "level", "activity_type",
                                "duration_days", "crane_hours", "predecessors", "crew_type"},
                               "activity list"), "activity_id", "activity list")
    zones = _unique(_csv(sources["zone_work_schedule_path"],
                          {"zone_lift", "zone", "level", "area_sf", "face_length_ft",
                           "scaffold_height_ft", "clear_height_ft", "mix_id", "laydown_units"},
                          "zone work schedule"), "zone_lift", "zone work schedule")
    cores = _unique(_csv(sources["zone_schedule_path"], {"zone_id", "stair_core"},
                          "zone schedule"), "zone_id", "zone schedule")
    mixes = _unique(_csv(sources["mix_schedule_path"], {"mix_id", "strike_days", "full_strength_days"},
                          "mix schedule"), "mix_id", "mix schedule")
    params = _unique(_csv(sources["parameter_path"], {"parameter", "value", "unit", "clause"},
                           "parameter schedule"), "parameter", "parameter schedule")
    try:
        temp = json.loads(sources["temporary_works_path"].decode("utf-8-sig"), object_pairs_hook=_unique_json_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"temporary works JSON could not be read: {exc}") from exc
    temp = mapping(temp, "temporary works")
    proposed = mapping(temp.get("zone_lifts"), "temporary works.zone_lifts")
    if set(proposed) != set(zones):
        raise InputError("temporary works must contain exactly the issued zone-lifts")

    limits = {name: _num(params[name]["value"], f"parameter.{name}")
              for name in ("programme_deadline_days", "crane_shift_hours", "crew_cap",
                           "shoring_stock_sf", "scaffold_stock_ft", "reshore_stock_fraction",
                           "laydown_capacity_units", "egress_cores_shored_max")}
    deadline = _num(params["programme_deadline_days"]["value"], "programme_deadline_days", integer=True, positive=True)
    if deadline > 10000:
        raise InputError("programme deadline exceeds supported 10000-day horizon")
    grouped: dict[str, dict[str, dict[str, str]]] = {ident: {} for ident in zones}
    for row in activities.values():
        grouped[row["zone_lift"]][role_of[row["activity_type"].strip()]] = row
    designs: dict[str, dict[str, Any]] = {}
    for ident, zone in zones.items():
        item = mapping(proposed[ident], f"temporary works.{ident}")
        scaffold = mapping(item.get("scaffold"), f"{ident}.scaffold")
        reshore = mapping(item.get("reshore"), f"{ident}.reshore")
        choice = text(reshore.get("required"), f"{ident}.reshore.required").casefold()
        if choice not in ("yes", "no"):
            raise InputError(f"{ident}.reshore.required must be yes or no")
        # Strength ages set the strike dates, so a schedule cannot be proposed without them.
        if zone["mix_id"] not in mixes:
            raise InputError(f"{ident}: mix schedule has no row for mix {zone['mix_id']!r}")
        mix = mixes[zone["mix_id"]]
        designs[ident] = {
            "zone": zone["zone"],
            "area": _num(zone["area_sf"], f"{ident}.area_sf", positive=True),
            "face": _num(zone["face_length_ft"], f"{ident}.face_length_ft", positive=True),
            "height": _num(zone["scaffold_height_ft"], f"{ident}.scaffold_height_ft", positive=True),
            "clear": _num(zone["clear_height_ft"], f"{ident}.clear_height_ft", positive=True),
            "width": _num(scaffold.get("base_width_ft"), f"{ident}.scaffold.base_width_ft", positive=True),
            "laydown": _num(zone["laydown_units"], f"{ident}.laydown_units", integer=True),
            "core": cores[zone["zone"]]["stair_core"].casefold() == "yes",
            "reshore": choice == "yes",
            "early": _num(mix["strike_days"], f"{ident}.strike_days", integer=True, positive=True),
            "full": _num(mix["full_strength_days"], f"{ident}.full_strength_days", integer=True, positive=True),
        }

    # Reserve full zone-lift intervals, including reshoring, before placing another.
    placed: dict[str, dict[str, dict[str, Any]]] = {}
    periods: dict[str, dict[str, int | None]] = {}
    remaining = set(zones)
    while remaining:
        ready = []
        for ident in remaining:
            deps = {pred for row in grouped[ident].values()
                    for pred in _predecessors(row["predecessors"], row["activity_id"])
                    if activities[pred]["zone_lift"] != ident}
            if all(activities[pred]["zone_lift"] in placed for pred in deps):
                ready.append(ident)
        if not ready:
            raise InputError("zone-lift dependencies cannot be scheduled as whole zone-lifts")
        def priority(ident: str) -> tuple[bool, str, str, str]:
            zone = zones[ident]["zone"]
            order = zone if attempt == 0 else hashlib.sha256(f"{attempt}:{zone}".encode()).hexdigest()
            return (not designs[ident]["core"], order, zones[ident]["level"], ident)
        ready.sort(key=priority)
        ident = ready[0]
        z = designs[ident]
        selected = None
        for first in range(deadline):
            current: dict[str, dict[str, Any]] = {}
            for role in ROLES:
                row = grouped[ident][role]
                earliest = first
                for dep_role in role_dependencies[role]:
                    earliest = max(earliest, current[dep_role]["finish_day"])
                for pred in _predecessors(row["predecessors"], row["activity_id"]):
                    pred_zone, pred_role = activities[pred]["zone_lift"], role_of[activities[pred]["activity_type"].strip()]
                    if pred_zone == ident:
                        if pred_role not in current:
                            raise InputError(f"{row['activity_id']} has a predecessor outside the supported role order")
                        previous = current[pred_role]
                    else:
                        previous = placed[pred_zone][pred_role]
                    earliest = max(earliest, previous["finish_day"])
                if role == "STRK":
                    earliest = max(earliest, current["POUR"]["finish_day"] + (z["early"] if z["reshore"] else z["full"]))
                duration = int(_num(row["duration_days"], f"{row['activity_id']}.duration_days", integer=True, positive=True))
                volume = z["face"] * z["width"] * z["height"] if role in ("SCAF", "SCST") else z["area"] * z["clear"]
                current[role] = {
                    "activity_id": row["activity_id"], "zone": row["zone"], "level": row["level"],
                    "activity_type": codes[role], "predecessors": row["predecessors"], "duration_days": duration,
                    "start_day": earliest, "finish_day": earliest + duration,
                    "crew": text(row["crew_type"], f"{row['activity_id']}.crew_type"),
                    "crane_hours": _num(row["crane_hours"], f"{row['activity_id']}.crane_hours"),
                    "workspace_volume_cf": volume,
                }
            start = min(row["start_day"] for row in current.values())
            finish = max(row["finish_day"] for row in current.values())
            rs = current["STRK"]["start_day"] if z["reshore"] else None
            re = max(current["POUR"]["finish_day"] + z["full"], rs + 1) if rs is not None else None
            period = {"start": start, "finish": finish, "shor_start": current["SHOR"]["start_day"],
                      "shor_finish": current["STRK"]["finish_day"], "scaf_start": current["SCAF"]["start_day"],
                      "scaf_finish": current["SCST"]["finish_day"], "laydown_start": current["SHOR"]["start_day"],
                      "laydown_finish": current["POUR"]["finish_day"], "reshore_start": rs, "reshore_finish": re}
            if max(finish, re or 0) > deadline:
                continue
            if any(designs[other]["zone"] == z["zone"] and max(start, old["start"]) < min(finish, old["finish"])
                   for other, old in periods.items()):
                continue
            all_periods = {**periods, ident: period}
            all_activities = [activity for entry in placed.values() for activity in entry.values()] + list(current.values())
            valid = True
            for day in range(start, max(finish, re or 0)):
                running = [a for a in all_activities if a["start_day"] <= day < a["finish_day"]]
                crane = sum(a["crane_hours"] / a["duration_days"] for a in running)
                shoring = scaffold = laydown = 0.0
                active_cores = set()
                for key, p in all_periods.items():
                    d = designs[key]
                    if p["shor_start"] <= day < p["shor_finish"]:
                        shoring += d["area"]
                        if d["core"]:
                            active_cores.add(d["zone"])
                    if p["reshore_start"] is not None and p["reshore_start"] <= day < p["reshore_finish"]:
                        shoring += d["area"] * limits["reshore_stock_fraction"]
                        if d["core"]:
                            active_cores.add(d["zone"])
                    if p["scaf_start"] <= day < p["scaf_finish"]:
                        scaffold += d["face"]
                    if p["laydown_start"] <= day < p["laydown_finish"]:
                        laydown += d["laydown"]
                if (crane > limits["crane_shift_hours"] + 1e-9 or len(running) > limits["crew_cap"]
                        or shoring > limits["shoring_stock_sf"] + 1e-9 or scaffold > limits["scaffold_stock_ft"] + 1e-9
                        or laydown > limits["laydown_capacity_units"] or len(active_cores) > limits["egress_cores_shored_max"]):
                    valid = False
                    break
            if valid:
                selected = (current, period)
                break
        if selected is None:
            raise _ScheduleNotFound(f"could not place {ident} within the deadline")
        placed[ident], periods[ident] = selected
        remaining.remove(ident)

    rows = [placed[ident][role] for ident in zones for role in ROLES]
    output_temp = dict(temp)
    output_temp["zone_lifts"] = {}
    for ident, item in proposed.items():
        item_copy = dict(mapping(item, f"temporary works.{ident}"))
        reshore = dict(mapping(item_copy["reshore"], f"{ident}.reshore"))
        if designs[ident]["reshore"]:
            reshore.update({"install_day": periods[ident]["reshore_start"], "remove_day": periods[ident]["reshore_finish"]})
        item_copy["reshore"] = reshore
        output_temp["zone_lifts"][ident] = item_copy
    check_sources["programme_path"] = _csv_bytes(FIELDS, rows)
    check_sources["temporary_works_path"] = json.dumps(output_temp, allow_nan=False).encode()
    report = check_frame_programme(check_config, check_sources)
    if (not report["resource_inventory_complete"] or report["completion_comparison"] != "pass"
            or report["overlapping_zone_lifts"] or any(z["comparison"] != "partial" for z in report["zone_lifts"])
            or any(v != "pass" for day in report["daily_resources"] for v in day["comparisons"].values())):
        raise InputError("generated candidate did not pass the partial programme review")
    occupancy = [
        {"zone_lift": ident, "zone": zones[ident]["zone"], "level": zones[ident]["level"],
         "occupied_from_day": periods[ident]["start"], "occupied_to_day": periods[ident]["finish"],
         "shored_from_day": periods[ident]["shor_start"], "shored_to_day": periods[ident]["shor_finish"],
         "crane_hours_total": sum(item["crane_hours"] for item in placed[ident].values()),
         "laydown_units": designs[ident]["laydown"]}
        for ident in zones
    ]
    return {
        "status": "candidate_not_approved", "evidence": evidence,
        "additional_role_dependencies": role_dependencies, "role_dependencies_evidence": dependency_evidence,
        "input_sources": {key: {"path": config[key], "sha256": hashlib.sha256(sources[key]).hexdigest()}
                          for key in sorted(SOURCE_KEYS)},
        "programme_csv": check_sources["programme_path"].decode(),
        "occupancy_report_csv": _csv_bytes(OCCUPANCY_FIELDS, occupancy).decode(),
        "temporary_works_with_reshore_dates": output_temp, "programme_review": report,
        "limitations": "Bounded greedy whole-zone scheduling is not optimal and may fail even when a solution exists. "
                       "Crew labels are types, not assignments. Occupancy uses the first through last activity; "
                       "original shoring ends at strike finish and excludes reshoring from the report. "
                       "Working days do not establish elapsed curing time. "
                       "The candidate is not a verified design, construction method, or approval.",
    }
