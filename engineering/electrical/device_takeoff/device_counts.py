"""Aggregate explicitly reviewed device observations into takeoff tables."""

from __future__ import annotations

from collections import defaultdict
import csv
import hashlib
import io
import re
from typing import Any
import zipfile
import zlib

from engineering.common.validation import InputError, check_keys, mapping, sequence, text
from engineering.electrical.device_takeoff.device_bom import _integer

TAKEOFF_HEADERS = ["type_mark", "description", "quantity"]
LOCATION_HEADERS = ["sheet", "type_mark", "grid_bay", "condition", "count"]


def _comparison(mode: str, observed: int, actual: int, unresolved: int | None,
                observed_complete: bool) -> str:
    return (
        "below_reviewed_minimum" if mode == "minimum" and actual < observed else
        "differs_from_reviewed_count" if actual < observed else
        "inconclusive_missing_inputs" if not observed_complete else
        "at_least_reviewed_count" if mode == "minimum" else
        "inconclusive_missing_inputs" if unresolved is None else
        "inconclusive_unresolved_symbols" if unresolved else
        "matches_reviewed_count" if actual == observed else "differs_from_reviewed_count"
    )


def aggregate_device_observations(data: object, archive_bytes: bytes | None = None) -> dict[str, Any]:
    data = mapping(data, "input")
    fields = {"evidence", "legend", "observations"}
    check_keys(data, fields, fields | {"takeoff_reconciliation"}, "input")
    if ("takeoff_reconciliation" in data) != (archive_bytes is not None):
        raise InputError("takeoff_reconciliation and archive bytes must be supplied together")
    evidence = text(data["evidence"], "evidence")
    legend = sequence(data["legend"], "legend")
    if not legend or len(legend) > 10000:
        raise InputError("legend must contain between 1 and 10000 entries")
    marks: dict[str, dict[str, str]] = {}
    for index, raw in enumerate(legend):
        label = f"legend[{index}]"
        item = mapping(raw, label)
        item_fields = {"type_mark", "description", "evidence"}
        check_keys(item, item_fields, item_fields, label)
        mark = text(item["type_mark"], f"{label}.type_mark")
        if mark in marks:
            raise InputError(f"{label}.type_mark duplicates another legend entry")
        marks[mark] = {
            "description": text(item["description"], f"{label}.description"),
            "evidence": text(item["evidence"], f"{label}.evidence"),
        }

    observations = sequence(data["observations"], "observations")
    if len(observations) > 100000:
        raise InputError("observations must contain at most 100000 entries")
    seen: set[str] = set()
    totals: dict[str, int] = defaultdict(int)
    locations: dict[tuple[str, str, str, str], int] = defaultdict(int)
    conditions: dict[tuple[str, str], int] = defaultdict(int)
    missing_inputs: list[str] = []
    incomplete_marks: set[str] = set()
    incomplete_locations: set[tuple[str, str, str, str]] = set()
    incomplete_conditions: set[tuple[str, str]] = set()
    excluded = []
    unresolved = []
    for index, raw in enumerate(observations):
        label = f"observations[{index}]"
        obs = mapping(raw, label)
        required = {"id", "sheet", "grid_bay", "type_mark", "condition", "disposition", "evidence"}
        check_keys(obs, required, required | {"count", "symbol_description"}, label)
        ident = text(obs["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another observation")
        seen.add(ident)
        sheet = text(obs["sheet"], f"{label}.sheet")
        bay = text(obs["grid_bay"], f"{label}.grid_bay")
        count = _integer(obs["count"], f"{label}.count") if obs.get("count") is not None else None
        if count is None:
            missing_inputs.append(f"{label}.count")
        disposition = text(obs["disposition"], f"{label}.disposition")
        source = text(obs["evidence"], f"{label}.evidence")
        if disposition not in ("counted", "reference", "deleted", "unresolved"):
            raise InputError(f"{label}.disposition must be counted, reference, deleted or unresolved")
        if disposition == "unresolved":
            if obs["type_mark"] is not None or obs["condition"] is not None:
                raise InputError(f"{label} unresolved symbols must not have a type mark or condition")
            symbol = text(obs.get("symbol_description"), f"{label}.symbol_description")
            unresolved.append({"id": ident, "sheet": sheet, "grid_bay": bay, "count": count,
                               "symbol_description": symbol, "evidence": source})
            continue
        if "symbol_description" in obs:
            raise InputError(f"{label}.symbol_description is only permitted for unresolved symbols")
        mark = text(obs["type_mark"], f"{label}.type_mark")
        if mark not in marks:
            raise InputError(f"{label}.type_mark is not in the supplied legend")
        if disposition != "counted":
            if obs["condition"] is not None:
                text(obs["condition"], f"{label}.condition")
            excluded.append(dict(obs))
            continue
        condition = text(obs["condition"], f"{label}.condition")
        location_key = (sheet, mark, bay, condition)
        condition_key = (mark, condition)
        if count is None:
            incomplete_marks.add(mark)
            incomplete_locations.add(location_key)
            incomplete_conditions.add(condition_key)
        totals[mark] += count if count is not None else 0
        if totals[mark] > 1_000_000_000:
            raise InputError(f"total for {mark!r} exceeds the supported range")
        locations[location_key] += count if count is not None else 0
        conditions[condition_key] += count if count is not None else 0

    reconciliation = None
    if "takeoff_reconciliation" in data:
        config = mapping(data["takeoff_reconciliation"], "takeoff_reconciliation")
        check_keys(config, {"archive_path", "checks"}, {"archive_path", "checks", "location_checks"},
                   "takeoff_reconciliation")
        archive_path = text(config["archive_path"], "takeoff_reconciliation.archive_path")
        checks = sequence(config["checks"], "takeoff_reconciliation.checks")
        location_checks = sequence(config.get("location_checks", []), "takeoff_reconciliation.location_checks")
        if (not checks and not location_checks) or len(checks) > 10000 or len(location_checks) > 10000:
            raise InputError("reconciliation requires checks or location_checks, each with at most 10000 entries")
        if not isinstance(archive_bytes, bytes) or len(archive_bytes) > 10_000_000:
            raise InputError("takeoff archive must be bytes and at most 10 MB")
        try:
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                members = archive.infolist()
                names = [entry.filename for entry in members]
                if len(names) > 10000 or len(names) != len(set(names)):
                    raise ValueError("archive has too many or duplicate members")
                info = archive.getinfo("takeoff.csv")
                if info.is_dir() or info.file_size > 2_000_000:
                    raise ValueError("takeoff.csv must be a file of at most 2 MB")
                payload = archive.read(info)
                location_payload = None
                if location_checks:
                    info = archive.getinfo("locations.csv")
                    if info.is_dir() or info.file_size > 2_000_000:
                        raise ValueError("locations.csv must be a file of at most 2 MB")
                    location_payload = archive.read(info)
            reader = csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
            if next(reader, []) != TAKEOFF_HEADERS:
                raise ValueError("takeoff.csv headers differ from the expected contract")
            reported: dict[str, int] = {}
            for index, row in enumerate(reader, start=2):
                if index > 10001 or len(row) != 3:
                    raise ValueError(f"takeoff.csv row {index} has unsupported dimensions")
                mark = text(row[0], f"takeoff.csv row {index} type_mark")
                text(row[1], f"takeoff.csv row {index} description")
                if mark in reported:
                    raise ValueError(f"takeoff.csv duplicates type mark {mark!r}")
                if not re.fullmatch(r"[0-9]{1,10}", row[2].strip()):
                    raise ValueError(f"takeoff.csv row {index} quantity must be a nonnegative integer")
                reported[mark] = _integer(int(row[2]), f"takeoff.csv row {index} quantity", minimum=0)
            reported_locations: dict[tuple[str, str, str, str], int] = {}
            if location_payload is not None:
                reader = csv.reader(io.StringIO(location_payload.decode("utf-8-sig"), newline=""), strict=True)
                if next(reader, []) != LOCATION_HEADERS:
                    raise ValueError("locations.csv headers differ from the expected contract")
                for index, row in enumerate(reader, start=2):
                    if index > 10001 or len(row) != 5:
                        raise ValueError(f"locations.csv row {index} has unsupported dimensions")
                    sheet, mark, bay, condition = (
                        text(value, f"locations.csv row {index} {name}")
                        for value, name in zip(row[:4], LOCATION_HEADERS[:4])
                    )
                    key = (sheet, mark, bay, condition)
                    if key in reported_locations:
                        raise ValueError(f"locations.csv duplicates location key {key!r}")
                    if not re.fullmatch(r"[0-9]{1,10}", row[4].strip()):
                        raise ValueError(f"locations.csv row {index} count must be a nonnegative integer")
                    reported_locations[key] = _integer(int(row[4]), f"locations.csv row {index} count", minimum=0)
        except (zipfile.BadZipFile, KeyError, OSError, RuntimeError, UnicodeError, csv.Error,
                ValueError, zlib.error) as exc:
            raise InputError(f"takeoff reconciliation failed: {exc}") from exc
        unresolved_total = (None if any(item["count"] is None for item in unresolved)
                            else sum(item["count"] for item in unresolved))
        unresolved_by_sheet: dict[str, int] = defaultdict(int)
        incomplete_unresolved_sheets: set[str] = set()
        for item in unresolved:
            if item["count"] is None:
                incomplete_unresolved_sheets.add(item["sheet"])
            else:
                unresolved_by_sheet[item["sheet"]] += item["count"]
        results = []
        seen_checks = set()
        for index, raw_check in enumerate(checks):
            label = f"takeoff_reconciliation.checks[{index}]"
            check = mapping(raw_check, label)
            check_keys(check, {"type_mark", "mode"}, {"type_mark", "mode"}, label)
            mark = text(check["type_mark"], f"{label}.type_mark")
            mode = text(check["mode"], f"{label}.mode")
            if mark not in marks:
                raise InputError(f"{label}.type_mark is not in the supplied legend")
            if mark in seen_checks:
                raise InputError(f"{label}.type_mark duplicates another check")
            if mode not in {"minimum", "exact"}:
                raise InputError(f"{label}.mode must be minimum or exact")
            seen_checks.add(mark)
            observed, actual = totals[mark], reported.get(mark, 0)
            complete = mark not in incomplete_marks
            results.append({"type_mark": mark, "mode": mode, "reviewed_count": observed if complete else None,
                            **({"known_reviewed_count": observed} if not complete else {}),
                            "reported_count": actual, "row_present": mark in reported,
                            "unresolved_count_in_scope": unresolved_total,
                            "comparison": _comparison(mode, observed, actual, unresolved_total, complete)})
        reconciliation = {
            "archive_path": archive_path, "archive_sha256": hashlib.sha256(archive_bytes).hexdigest(),
            "takeoff_sha256": hashlib.sha256(payload).hexdigest(), "checks": results,
            "issue_count": sum(row["comparison"] in {"below_reviewed_minimum", "differs_from_reviewed_count"}
                               for row in results),
            "inconclusive_count": sum(row["comparison"] in {"inconclusive_unresolved_symbols", "inconclusive_missing_inputs"}
                                      for row in results),
        }
        if location_checks:
            location_results = []
            seen_location_checks: set[tuple[str, str, str]] = set()
            reviewed_groups: dict[tuple[str, str, str], int] = defaultdict(int)
            reported_groups: dict[tuple[str, str, str], int] = defaultdict(int)
            incomplete_groups: set[tuple[str, str, str]] = set()
            for sheet, mark, _bay, condition in incomplete_locations:
                incomplete_groups.add((mark, "sheet", sheet))
                incomplete_groups.add((mark, "condition", condition))
            for source, groups in ((locations, reviewed_groups), (reported_locations, reported_groups)):
                for (sheet, mark, _bay, condition), count in source.items():
                    groups[(mark, "sheet", sheet)] += count
                    groups[(mark, "condition", condition)] += count
            for index, raw_check in enumerate(location_checks):
                label = f"takeoff_reconciliation.location_checks[{index}]"
                check = mapping(raw_check, label)
                check_keys(check, {"type_mark", "mode"}, {"type_mark", "mode", "sheet", "condition"}, label)
                if ("sheet" in check) == ("condition" in check):
                    raise InputError(f"{label} must specify exactly one of sheet or condition")
                dimension = "sheet" if "sheet" in check else "condition"
                value = text(check[dimension], f"{label}.{dimension}")
                mark = text(check["type_mark"], f"{label}.type_mark")
                mode = text(check["mode"], f"{label}.mode")
                if mark not in marks:
                    raise InputError(f"{label}.type_mark is not in the supplied legend")
                if mode not in {"minimum", "exact"}:
                    raise InputError(f"{label}.mode must be minimum or exact")
                check_key = (mark, dimension, value)
                if check_key in seen_location_checks:
                    raise InputError(f"{label} duplicates another location check")
                seen_location_checks.add(check_key)
                observed = reviewed_groups.get(check_key, 0)
                actual = reported_groups.get(check_key, 0)
                unresolved_count = (None if value in incomplete_unresolved_sheets else unresolved_by_sheet[value]
                                    ) if dimension == "sheet" else unresolved_total
                complete = check_key not in incomplete_groups
                location_results.append({
                    "type_mark": mark, dimension: value, "mode": mode,
                    "reviewed_count": observed if complete else None,
                    **({"known_reviewed_count": observed} if not complete else {}),
                    "reported_count": actual, "row_present": check_key in reported_groups,
                    "unresolved_count_in_scope": unresolved_count,
                    "comparison": _comparison(mode, observed, actual, unresolved_count, complete),
                })
            assert location_payload is not None
            reconciliation["locations_sha256"] = hashlib.sha256(location_payload).hexdigest()
            reconciliation["location_checks"] = location_results
            reconciliation["issue_count"] += sum(
                row["comparison"] in {"below_reviewed_minimum", "differs_from_reviewed_count"}
                for row in location_results
            )
            reconciliation["inconclusive_count"] += sum(
                row["comparison"] in {"inconclusive_unresolved_symbols", "inconclusive_missing_inputs"}
                for row in location_results
            )

    result = {
        "status": "partial", "evidence": evidence, "legend": dict(marks),
        "takeoff_rows": [
            {"type_mark": mark, "description": item["description"],
             "quantity": None if mark in incomplete_marks else totals[mark],
             **({"known_quantity": totals[mark]} if mark in incomplete_marks else {})}
            for mark, item in marks.items()
        ],
        "location_rows": [
            {"sheet": sheet, "type_mark": mark, "grid_bay": bay, "condition": condition,
             "count": None if (sheet, mark, bay, condition) in incomplete_locations else count,
             **({"known_count": count} if (sheet, mark, bay, condition) in incomplete_locations else {})}
            for (sheet, mark, bay, condition), count in sorted(locations.items())
        ],
        "condition_totals": [
            {"type_mark": mark, "condition": condition,
             "count": None if (mark, condition) in incomplete_conditions else count,
             **({"known_count": count} if (mark, condition) in incomplete_conditions else {})}
            for (mark, condition), count in sorted(conditions.items())
        ],
        "excluded_observations": excluded, "unresolved_symbols": unresolved, "missing_inputs": missing_inputs,
        "observations": [dict(mapping(obs, "observation")) for obs in observations],
        "limitations": (
            "Aggregates caller-reviewed observations only. It does not recognize symbols, verify "
            "the legend, drawings, addenda, keyed-note quantities, match-line duplication, grid bays, "
            "conditions or the completeness of supplied observations. Unresolved symbols are not "
            "counted. Missing counts leave affected totals unknown; known subtotals are not complete "
            "counts. No engineering compliance or correct takeoff is established."
        ),
    }
    if reconciliation is not None:
        reconciliation["limitations"] = (
            "Only selected caller-reviewed counts are compared: minimum assumes counted observations "
            "are distinct; exact assumes the caller's review is complete for the selected scope. "
            "Missing counted quantities make comparisons inconclusive unless a reported count is "
            "below the known reviewed subtotal. Unresolved symbols in scope make exact comparisons "
            "inconclusive unless a reported count is already below that subtotal. "
            "Omitted rows are compared as zero. Neither mode validates the drawings or final package."
        )
        result["takeoff_reconciliation"] = reconciliation
    return result
