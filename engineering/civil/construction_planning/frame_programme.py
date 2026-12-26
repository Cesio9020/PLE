"""Partial review of a proposed frame-extension construction programme."""

from __future__ import annotations

from collections.abc import Mapping
import csv
import hashlib
import json
import math
from io import StringIO
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, text


SOURCE_KEYS = {
    "activity_list_path", "zone_work_schedule_path", "zone_schedule_path",
    "mix_schedule_path", "parameter_path", "programme_path", "temporary_works_path",
}


# Construction steps the checks depend on, and the short role used for each.
ACTIVITY_ROLES = {
    "columns": "COL", "scaffold": "SCAF", "shoring": "SHOR", "reinforcement": "RBAR",
    "pour": "POUR", "strike": "STRK", "scaffold_strike": "SCST",
}


def activity_codes(config: Mapping[str, object]) -> dict[str, str]:
    """Map each role to the project's activity_type code, by default the role itself."""
    if config.get("activity_codes") is None:
        return {role: role for role in ACTIVITY_ROLES.values()}
    supplied = mapping(config["activity_codes"], "activity_codes")
    check_keys(supplied, set(ACTIVITY_ROLES), set(ACTIVITY_ROLES), "activity_codes")
    codes = {role: text(supplied[step], f"activity_codes.{step}") for step, role in ACTIVITY_ROLES.items()}
    if len(set(codes.values())) != len(codes):
        raise InputError("activity_codes must be distinct")
    return codes


def _csv(source: bytes, required: set[str], label: str) -> list[dict[str, str]]:
    try:
        content = source.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{label} must be UTF-8") from exc
    reader = csv.DictReader(StringIO(content, newline=""), strict=True)
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise InputError(f"{label} requires unique column headers")
    if required - set(reader.fieldnames):
        raise InputError(f"{label} is missing columns: {', '.join(sorted(required - set(reader.fieldnames)))}")
    rows = []
    try:
        for index, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                raise InputError(f"{label} record {index} has an incorrect number of fields")
            rows.append({key: value.strip() for key, value in row.items()})
    except csv.Error as exc:
        raise InputError(f"{label} CSV parsing failed: {exc}") from exc
    return rows


def _num(value: object, label: str, *, integer: bool = False, positive: bool = False) -> float | int:
    if isinstance(value, bool):
        raise InputError(f"{label} must be a finite {'integer' if integer else 'number'}")
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InputError(f"{label} must be a finite {'integer' if integer else 'number'}") from exc
    if not math.isfinite(parsed) or parsed < 0 or (positive and parsed <= 0):
        raise InputError(f"{label} must be finite and {'positive' if positive else 'non-negative'}")
    if integer:
        if not parsed.is_integer():
            raise InputError(f"{label} must be a whole number")
        return int(parsed)
    return parsed


def _unique(rows: list[dict[str, str]], key: str, label: str) -> dict[str, dict[str, str]]:
    result = {}
    for row in rows:
        ident = text(row[key], f"{label}.{key}")
        if ident in result:
            raise InputError(f"{label} has duplicate {key} {ident!r}")
        result[ident] = row
    return result


def _predecessors(raw: str, label: str) -> list[str]:
    if not raw:
        return []
    ids = [text(value, label) for value in raw.split(";")]
    if len(set(ids)) != len(ids):
        raise InputError(f"{label} contains duplicate predecessors")
    return ids


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"temporary works JSON contains duplicate key {key!r}")
        result[key] = value
    return result


def check_frame_programme(config: object, sources: dict[str, bytes]) -> dict[str, Any]:
    """Compare issued activity logic and selected resources, without approving works."""
    config = mapping(config, "input")
    check_keys(config, SOURCE_KEYS | {"evidence"}, SOURCE_KEYS | {"evidence", "activity_codes"}, "input")
    codes = activity_codes(config)
    role_of = {code: role for role, code in codes.items()}
    evidence = text(config["evidence"], "evidence")
    for key in SOURCE_KEYS:
        text(config[key], key)
        if key not in sources or not isinstance(sources[key], bytes):
            raise InputError(f"{key} source bytes were not supplied")

    activity_fields = {"activity_id", "zone_lift", "zone", "level", "activity_type",
                       "duration_days", "crane_hours", "predecessors"}
    activities = _unique(_csv(sources["activity_list_path"], activity_fields, "activity list"), "activity_id", "activity list")
    zone_fields = {"zone_lift", "zone", "level", "area_sf", "face_length_ft", "mix_id", "laydown_units"}
    zones = _unique(_csv(sources["zone_work_schedule_path"], zone_fields, "zone work schedule"), "zone_lift", "zone work schedule")
    core_rows = _unique(_csv(sources["zone_schedule_path"], {"zone_id", "stair_core"}, "zone schedule"), "zone_id", "zone schedule")
    mixes = _unique(_csv(sources["mix_schedule_path"], {"mix_id", "strike_days", "full_strength_days"}, "mix schedule"), "mix_id", "mix schedule")
    params = _unique(_csv(sources["parameter_path"], {"parameter", "value", "unit", "clause"}, "parameter schedule"), "parameter", "parameter schedule")
    programme_fields = {"activity_id", "zone", "level", "activity_type", "predecessors",
                        "duration_days", "start_day", "finish_day", "crew", "crane_hours", "workspace_volume_cf"}
    programme = _unique(_csv(sources["programme_path"], programme_fields, "programme"), "activity_id", "programme")
    required_parameters = {
        "programme_deadline_days", "crane_shift_hours", "crew_cap", "shoring_stock_sf",
        "scaffold_stock_ft", "reshore_stock_fraction", "laydown_capacity_units", "egress_cores_shored_max",
    }
    if not required_parameters <= params.keys():
        raise InputError(f"parameter schedule is missing: {', '.join(sorted(required_parameters - params.keys()))}")
    limits = {key: _num(params[key]["value"], f"parameter.{key}") for key in required_parameters}
    if limits["reshore_stock_fraction"] > 1:
        raise InputError("reshore_stock_fraction must not exceed 1")
    try:
        temp = json.loads(sources["temporary_works_path"].decode("utf-8-sig"), object_pairs_hook=_unique_json_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"temporary works JSON could not be read: {exc}") from exc
    temp = mapping(temp, "temporary works")
    temp_zones = mapping(temp.get("zone_lifts"), "temporary works.zone_lifts")
    if not activities or not zones:
        raise InputError("issued activity list and zone work schedule must not be empty")

    zone_data = {}
    missing_inputs = []
    for ident, row in zones.items():
        zone = text(row["zone"], f"{ident}.zone")
        level = text(row["level"], f"{ident}.level")
        if zone not in core_rows:
            raise InputError(f"{ident} references an unknown zone")
        core = core_rows[zone]["stair_core"].casefold()
        if core not in ("yes", "no"):
            raise InputError(f"{zone}.stair_core must be yes or no")
        mix = mixes.get(row["mix_id"])
        zone_missing = []
        if mix is None:
            early = full = None
            zone_missing.append(
                f"mix schedule (mix_schedule_path) has no row for mix {row['mix_id']!r}"
            )
            missing_inputs.extend(f"{ident}: {item}" for item in zone_missing)
        else:
            early = _num(mix["strike_days"], f"{ident}.strike_days", integer=True, positive=True)
            full = _num(mix["full_strength_days"], f"{ident}.full_strength_days", integer=True, positive=True)
        if early is not None and full is not None and early > full:
            raise InputError(f"{ident} early-strike age exceeds full-strength age")
        zone_data[ident] = {
            "zone": zone, "level": level, "area": _num(row["area_sf"], f"{ident}.area_sf", positive=True),
            "face": _num(row["face_length_ft"], f"{ident}.face_length_ft", positive=True),
            "laydown": _num(row["laydown_units"], f"{ident}.laydown_units", integer=True),
            "stair_core": core == "yes", "early": early, "full": full, "activities": {},
            "missing_inputs": zone_missing,
        }

    issued: dict[str, dict[str, Any]] = {}
    for ident, row in activities.items():
        zone_id = text(row["zone_lift"], f"{ident}.zone_lift")
        code = text(row["activity_type"], f"{ident}.activity_type")
        kind = role_of.get(code)
        if kind is None:
            raise InputError(f"{ident} has activity type {code!r}, which is not in activity_codes")
        if zone_id not in zone_data or kind in zone_data[zone_id]["activities"]:
            raise InputError(f"{ident} must uniquely identify an issued activity type within a known zone-lift")
        zone = zone_data[zone_id]
        if row["zone"] != zone["zone"] or row["level"] != zone["level"]:
            raise InputError(f"{ident} zone and level do not match the zone work schedule")
        issued[ident] = {
            "zone_lift": zone_id, "zone": zone["zone"], "level": zone["level"], "type": code,
            "duration": _num(row["duration_days"], f"{ident}.duration_days", integer=True, positive=True),
            "crane": _num(row["crane_hours"], f"{ident}.crane_hours"),
            "predecessors": _predecessors(row["predecessors"], f"{ident}.predecessors"),
        }
        zone["activities"][kind] = ident
    for ident, item in issued.items():
        if not set(item["predecessors"]) <= issued.keys() or ident in item["predecessors"]:
            raise InputError(f"{ident} has an unknown or self-referencing issued predecessor")
    if any(set(zone["activities"]) != set(codes) for zone in zone_data.values()):
        raise InputError(f"every zone-lift must have one each of {', '.join(codes.values())}")
    remaining = set(issued)
    completed: set[str] = set()
    while remaining:
        ready = {ident for ident in remaining if set(issued[ident]["predecessors"]) <= completed}
        if not ready:
            raise InputError("issued activity list contains a precedence cycle")
        remaining -= ready
        completed |= ready

    missing = sorted(issued.keys() - programme.keys())
    unexpected = sorted(programme.keys() - issued.keys())
    mismatches = []
    scheduled: dict[str, dict[str, Any]] = {}
    for ident in sorted(issued.keys() & programme.keys()):
        row, expected = programme[ident], issued[ident]
        start = _num(row["start_day"], f"{ident}.start_day", integer=True)
        finish = _num(row["finish_day"], f"{ident}.finish_day", integer=True)
        duration = _num(row["duration_days"], f"{ident}.duration_days", integer=True, positive=True)
        crane = _num(row["crane_hours"], f"{ident}.crane_hours")
        text(row["crew"], f"{ident}.crew")
        _num(row["workspace_volume_cf"], f"{ident}.workspace_volume_cf", positive=True)
        if start >= finish or finish > 10000:
            raise InputError(f"{ident} must have start < finish <= 10000")
        for field in ("zone", "level", "activity_type"):
            target = expected["type"] if field == "activity_type" else expected[field]
            if row[field] != target:
                mismatches.append({"activity_id": ident, "field": field, "expected": target, "actual": row[field]})
        if duration != expected["duration"] or finish - start != expected["duration"]:
            mismatches.append({"activity_id": ident, "field": "duration_days", "expected": expected["duration"],
                               "actual": duration, "elapsed": finish - start})
        if not math.isclose(crane, expected["crane"], rel_tol=0, abs_tol=0.000001):
            mismatches.append({"activity_id": ident, "field": "crane_hours", "expected": expected["crane"], "actual": crane})
        declared = _predecessors(row["predecessors"], f"{ident}.predecessors")
        omitted = sorted(set(expected["predecessors"]) - set(declared))
        if omitted:
            mismatches.append({"activity_id": ident, "field": "predecessors", "omitted": omitted})
        unknown = set(declared) - issued.keys()
        if unknown or ident in declared:
            raise InputError(f"{ident} declares unknown or self-referencing predecessors")
        scheduled[ident] = {"start": start, "finish": finish,
                            "predecessors": sorted(set(declared) | set(expected["predecessors"]))}

    dependency_violations, unresolved_dependencies = [], []
    for ident, item in scheduled.items():
        for pred in item["predecessors"]:
            if pred not in scheduled:
                unresolved_dependencies.append({"activity_id": ident, "predecessor": pred})
            elif scheduled[pred]["finish"] > item["start"]:
                dependency_violations.append({"activity_id": ident, "predecessor": pred,
                                              "predecessor_finish_day": scheduled[pred]["finish"],
                                              "start_day": item["start"]})

    unexpected_temp = sorted(set(temp_zones) - set(zone_data))
    coverage_complete = not missing and not unexpected and not mismatches and not unexpected_temp
    zone_reports = []
    intervals: dict[str, dict[str, Any]] = {}
    intervals_valid = True
    for ident, zone in zone_data.items():
        ids = zone["activities"]
        missing_roles = [codes[role] for role, activity_id in ids.items() if activity_id not in scheduled]
        raw_temp = temp_zones.get(ident)
        if missing_roles or raw_temp is None:
            zone_reports.append({"zone_lift": ident, "comparison": "inconclusive",
                                 "missing_activity_types": sorted(missing_roles),
                                 "temporary_works_missing": raw_temp is None})
            continue
        temp_item = mapping(raw_temp, f"temporary works.{ident}")
        reshore = mapping(temp_item.get("reshore"), f"{ident}.reshore")
        required = text(reshore.get("required"), f"{ident}.reshore.required").casefold()
        if required not in ("yes", "no"):
            raise InputError(f"{ident}.reshore.required must be yes or no")
        active = {role: scheduled[activity_id] for role, activity_id in ids.items()}
        pour_finish = active["POUR"]["finish"]
        strike_start = active["STRK"]["start"]
        age = strike_start - pour_finish
        required_age = (
            zone["early"] if required == "yes" else zone["full"]
        )
        reshore_start = reshore_end = None
        reshore_comparison = "not_applicable"
        if required == "yes":
            reshore_start = _num(reshore.get("install_day"), f"{ident}.reshore.install_day", integer=True)
            reshore_end = _num(reshore.get("remove_day"), f"{ident}.reshore.remove_day", integer=True)
            if reshore_end <= reshore_start or reshore_end > 10000:
                raise InputError(f"{ident} reshoring must have install_day < remove_day <= 10000")
            reshore_comparison = (
                "inconclusive" if zone["full"] is None else
                "pass" if reshore_start <= strike_start and reshore_end >= pour_finish + zone["full"] else
                "fail"
            )
        strike_comparison = (
            "inconclusive" if required_age is None else
            "pass" if age >= required_age else "fail"
        )
        intervals[ident] = {
            "start": min(item["start"] for item in active.values()), "finish": max(item["finish"] for item in active.values()),
            "shor_start": active["SHOR"]["start"], "shor_finish": active["STRK"]["finish"],
            "scaf_start": active["SCAF"]["start"], "scaf_finish": active["SCST"]["finish"],
            "laydown_start": active["SHOR"]["start"], "laydown_finish": pour_finish,
            "reshore_start": reshore_start, "reshore_finish": reshore_end,
        }
        period = intervals[ident]
        valid = all(period[start] < period[end] for start, end in (
            ("shor_start", "shor_finish"), ("scaf_start", "scaf_finish"),
            ("laydown_start", "laydown_finish"),
        ))
        intervals_valid = intervals_valid and valid
        issues = strike_comparison == "fail" or reshore_comparison == "fail" or not valid
        comparison = (
            "fail" if issues else
            "inconclusive" if strike_comparison == "inconclusive" or reshore_comparison == "inconclusive" else
            "partial"
        )
        zone_report = {
            "zone_lift": ident, "comparison": comparison,
            "pour_finish_day": pour_finish, "strike_start_day": strike_start,
            "concrete_age_days": age, "required_age_days": required_age,
            "strike_comparison": strike_comparison, "reshore_comparison": reshore_comparison,
            "intervals_comparison": "pass" if valid else "fail", "reshore_required": required,
        }
        if zone["missing_inputs"]:
            zone_report["missing_inputs"] = zone["missing_inputs"]
        zone_reports.append(zone_report)
    complete_intervals = len(intervals) == len(zone_data)
    zone_overlaps = []
    for i, (ident, period) in enumerate(intervals.items()):
        for other_id, other in list(intervals.items())[i + 1:]:
            if zone_data[ident]["zone"] == zone_data[other_id]["zone"] and max(period["start"], other["start"]) < min(period["finish"], other["finish"]):
                zone_overlaps.append({"zone_lifts": [ident, other_id]})

    horizon = max([item["finish"] for item in scheduled.values()] +
                  [item["reshore_finish"] for item in intervals.values() if item["reshore_finish"] is not None] + [0])
    daily = []
    resource_complete = (
        coverage_complete and complete_intervals and intervals_valid
        and not unresolved_dependencies and not dependency_violations
    )
    for day in range(horizon):
        running = [ident for ident, item in scheduled.items() if item["start"] <= day < item["finish"]]
        crane = sum(issued[ident]["crane"] / issued[ident]["duration"] for ident in running)
        shoring = scaffold = laydown = 0.0
        shored_cores = set()
        for ident, period in intervals.items():
            zone = zone_data[ident]
            if period["shor_start"] <= day < period["shor_finish"]:
                shoring += zone["area"]
                if zone["stair_core"]:
                    shored_cores.add(zone["zone"])
            if period["reshore_start"] is not None and period["reshore_start"] <= day < period["reshore_finish"]:
                shoring += zone["area"] * limits["reshore_stock_fraction"]
                if zone["stair_core"]:
                    shored_cores.add(zone["zone"])
            if period["scaf_start"] <= day < period["scaf_finish"]:
                scaffold += zone["face"]
            if period["laydown_start"] <= day < period["laydown_finish"]:
                laydown += zone["laydown"]
        quantities = {"crane_hours": crane, "active_gangs": len(running), "shoring_sf": shoring,
                      "scaffold_face_ft": scaffold, "laydown_units": laydown, "shored_stair_cores": len(shored_cores)}
        comparisons = {
            "crane": crane <= limits["crane_shift_hours"], "gangs": len(running) <= limits["crew_cap"],
            "shoring": shoring <= limits["shoring_stock_sf"], "scaffold": scaffold <= limits["scaffold_stock_ft"],
            "laydown": laydown <= limits["laydown_capacity_units"], "egress": len(shored_cores) <= limits["egress_cores_shored_max"],
        }
        daily.append({"day": day, **quantities, "comparisons": {
            key: ("pass" if passed else "fail") if resource_complete else "inconclusive"
            for key, passed in comparisons.items()
        }})
    last_finish = max((item["finish"] for item in scheduled.values()), default=None)
    completion = max([last_finish or 0] +
                     [item["reshore_finish"] for item in intervals.values() if item["reshore_finish"] is not None])
    deadline_exceeded = completion > limits["programme_deadline_days"]
    completion_comparison = (
        "inconclusive" if not resource_complete or last_finish is None else
        "fail" if deadline_exceeded else
        "inconclusive" if missing_inputs else
        "pass"
    )
    return {
        "status": "partial", "evidence": evidence,
        "sources": {key: {"path": config[key], "sha256": hashlib.sha256(sources[key]).hexdigest()} for key in sorted(SOURCE_KEYS)},
        "limits": {key: {"value": limits[key], "unit": params[key]["unit"], "clause": params[key]["clause"]}
                   for key in sorted(required_parameters)},
        "missing_activity_ids": missing, "unexpected_activity_ids": unexpected, "activity_mismatches": mismatches,
        "unexpected_temporary_works_zone_lifts": unexpected_temp,
        "dependency_violations": dependency_violations, "unresolved_dependencies": unresolved_dependencies,
        "zone_lifts": zone_reports, "overlapping_zone_lifts": zone_overlaps,
        "missing_inputs": missing_inputs,
        "resource_inventory_complete": resource_complete, "daily_resources": daily,
        "last_activity_finish_day": last_finish,
        "last_included_work_finish_day": completion if last_finish is not None else None,
        "completion_comparison": completion_comparison,
        "limitations": (
            "Reviews supplied issued CSVs and proposed programme only. Incomplete or inconsistent inputs make "
            "daily resource and completion comparisons inconclusive; missing work is not simulated. "
            "A missing concrete mix row makes that zone's age checks and an otherwise-on-time completion comparison "
            "inconclusive, while independent resource calculations remain available. "
            "Uses conservative intervals: original shoring through strike finish, scaffold through scaffold-strike "
            "finish, laydown through pour finish, and reshoring from declared installation through removal, "
            "including overlap with original shoring. Concrete age is measured from pour finish to strike start. "
            "Shored stair-core zones include original shoring and reshoring, counted once per zone. "
            "The completion comparison conservatively includes declared reshoring removal. "
            "Does not verify load paths, support capacities, scaffold design, crane clearance, declared workspace "
            "volumes, occupancy report, crew qualifications, actual site conditions, citations or overall safety. "
            "A partial comparison is not approval to construct."
        ),
    }
