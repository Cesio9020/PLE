"""Conditional uniform-load deck and source-backed attachment screens."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from io import BytesIO
from typing import Any
import zipfile
import zlib
from xml.etree import ElementTree

from openpyxl import load_workbook

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


_ZONE_FIELDS = ("zone_id", "x0_ft", "y0_ft", "x1_ft", "y1_ft", "gage",
                "support_pattern", "sidelap_type", "sidelap_per_span")
_CONFIG_FIELDS = {"gage", "support_pattern", "support_fasteners", "sidelap_type", "sidelaps_per_span"}


def _integer(value: object, label: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise InputError(f"{label} must be an integer of at least {minimum}")
    return value


@dataclass(frozen=True)
class _AttachmentCriteria:
    evidence: str
    configurations: frozenset[tuple[int, str, int, str, int]]
    pattern_counts: dict[str, int]
    edge_fasteners: int
    edge_sidelaps: int


def _configuration(value: object, label: str) -> tuple[int, str, int, str, int]:
    row = mapping(value, label)
    check_keys(row, _CONFIG_FIELDS, _CONFIG_FIELDS, label)
    return (_integer(row["gage"], f"{label}.gage", minimum=1),
            text(row["support_pattern"], f"{label}.support_pattern"),
            _integer(row["support_fasteners"], f"{label}.support_fasteners", minimum=1),
            text(row["sidelap_type"], f"{label}.sidelap_type"),
            _integer(row["sidelaps_per_span"], f"{label}.sidelaps_per_span"))


def _attachment_criteria(value: object) -> _AttachmentCriteria:
    data = mapping(value, "attachment_criteria")
    keys = {"evidence", "allowed_configurations", "edge_min_support_fasteners",
            "edge_min_sidelaps_per_span"}
    check_keys(data, keys, keys, "attachment_criteria")
    evidence = text(data["evidence"], "attachment_criteria.evidence")
    entries = sequence(data["allowed_configurations"], "attachment_criteria.allowed_configurations")
    if not entries or len(entries) > 1000:
        raise InputError("attachment_criteria.allowed_configurations must contain 1 to 1000 configurations")
    configurations: set[tuple[int, str, int, str, int]] = set()
    pattern_counts: dict[str, int] = {}
    for index, entry in enumerate(entries):
        config = _configuration(entry, f"attachment_criteria.allowed_configurations[{index}]")
        if config in configurations:
            raise InputError("attachment_criteria contains a duplicate configuration")
        if config[1] in pattern_counts and pattern_counts[config[1]] != config[2]:
            raise InputError("a support pattern must have the same fastener count in every configuration")
        configurations.add(config)
        pattern_counts[config[1]] = config[2]
    return _AttachmentCriteria(
        evidence, frozenset(configurations), pattern_counts,
        _integer(data["edge_min_support_fasteners"], "attachment_criteria.edge_min_support_fasteners"),
        _integer(data["edge_min_sidelaps_per_span"], "attachment_criteria.edge_min_sidelaps_per_span"),
    )


def _comparison(demand: float, capacity: float) -> dict[str, Any]:
    return {"demand": demand, "capacity": capacity,
            "status": "passes_screen" if demand <= capacity else "fails_screen"}


def _attachment_issues(config: tuple[int, str, int, str, int], edge: bool,
                       criteria: _AttachmentCriteria) -> list[str]:
    issues = []
    if config not in criteria.configurations:
        issues.append("Configuration is not allowed by supplied attachment criteria")
    if edge and (config[2] < criteria.edge_fasteners or config[4] < criteria.edge_sidelaps):
        issues.append("Boundary/opening attachment minima are not met")
    return issues


def screen_roof_deck(data: object) -> dict[str, Any]:
    """Compare specified configurations at one uniformly loaded roof location."""
    data = mapping(data, "input")
    keys = {"method", "evidence", "snow_psf", "roof_live_psf", "collateral_dead_psf",
            "roofing_dead_psf", "net_uplift_psf", "bearing_in", "support_thickness_in",
            "edge_or_opening", "candidates", "attachment_criteria", "calculation_criteria"}
    check_keys(data, keys, keys, "input")
    method = text(data["method"], "method")
    evidence = text(data["evidence"], "evidence")
    attachment = _attachment_criteria(data["attachment_criteria"])
    criteria = mapping(data["calculation_criteria"], "calculation_criteria")
    criteria_fields = {"evidence", "span_ft", "spans", "panel_width_ft", "minimum_bearing_in",
                       "minimum_support_thickness_in", "yield_strength_ksi", "bending_safety_factor",
                       "moment_divisor", "deflection_coefficient", "elastic_modulus_psi",
                       "deflection_limit_divisor", "end_reaction_coefficient", "dead_load_factor",
                       "uplift_resistance_factor", "shear_resistance_factor"}
    check_keys(criteria, criteria_fields, criteria_fields, "calculation_criteria")
    criteria_evidence = text(criteria["evidence"], "calculation_criteria.evidence")
    spans = _integer(criteria["spans"], "calculation_criteria.spans", minimum=1)
    factors = {key: number(criteria[key], f"calculation_criteria.{key}",
                           allow_zero=key in {"minimum_bearing_in", "minimum_support_thickness_in",
                                              "dead_load_factor"})
               for key in criteria_fields - {"evidence", "spans"}}
    span = factors["span_ft"]
    if span > 1000:
        raise InputError("calculation_criteria.span_ft exceeds the supported numeric range")
    snow = number(data["snow_psf"], "snow_psf", allow_zero=True)
    live = number(data["roof_live_psf"], "roof_live_psf", allow_zero=True)
    dead = number(data["collateral_dead_psf"], "collateral_dead_psf", allow_zero=True)
    roofing = number(data["roofing_dead_psf"], "roofing_dead_psf", allow_zero=True)
    wind = number(data["net_uplift_psf"], "net_uplift_psf", allow_zero=True)
    bearing = number(data["bearing_in"], "bearing_in")
    support = number(data["support_thickness_in"], "support_thickness_in")
    if roofing > dead:
        raise InputError("roofing_dead_psf must not exceed collateral_dead_psf")
    if bearing < factors["minimum_bearing_in"] or support < factors["minimum_support_thickness_in"]:
        raise InputError("minimum bearing or support thickness from calculation criteria is not met")
    edge = data["edge_or_opening"]
    if not isinstance(edge, bool):
        raise InputError("edge_or_opening must be a boolean")
    entries = sequence(data["candidates"], "candidates")
    if not entries or len(entries) > 100:
        raise InputError("candidates must contain 1 to 100 configurations")
    reports = []
    seen = set()
    for i, item in enumerate(entries):
        label = f"candidates[{i}]"
        row = mapping(item, label)
        required = {"id", "properties"} | _CONFIG_FIELDS
        check_keys(row, required, required | {"shear_demand_plf", "shear_evidence"}, label)
        ident = text(row["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"duplicate candidate id {ident!r}")
        seen.add(ident)
        config = _configuration({key: row[key] for key in _CONFIG_FIELDS}, label)
        gage, pattern, n, typ, ns = config
        issues = _attachment_issues(config, False, attachment)
        if issues:
            raise InputError(f"{label}: {issues[0]}")
        if ("shear_demand_plf" in row) != ("shear_evidence" in row):
            raise InputError(f"{label} must provide both shear_demand_plf and shear_evidence")
        props = mapping(row["properties"], f"{label}.properties")
        prop_fields = {"evidence", "weight_psf", "inertia_in4_per_ft", "section_modulus_in3_per_ft",
                       "end_reaction_capacity_plf", "pull_over_lb", "nominal_shear_plf", "stiffness_kip_per_in"}
        check_keys(props, prop_fields, prop_fields, f"{label}.properties")
        prop_evidence = text(props["evidence"], f"{label}.properties.evidence")
        values = {key: number(props[key], f"{label}.properties.{key}")
                  for key in prop_fields - {"evidence"}}
        weight = values["weight_psf"]
        inertia = values["inertia_in4_per_ft"]
        modulus = values["section_modulus_in3_per_ft"]
        end_capacity = values["end_reaction_capacity_plf"]
        pull_over = values["pull_over_lb"]
        nominal = values["nominal_shear_plf"]
        stiffness = values["stiffness_kip_per_in"]
        total = number(dead + weight + max(snow, live), f"{label} total gravity", allow_zero=True)
        try:
            capacity = number(
                1000 * factors["yield_strength_ksi"] / factors["bending_safety_factor"] * modulus
                / (span ** 2 * 12 / factors["moment_divisor"]), f"{label} gravity capacity")
            deflection = number(
                factors["deflection_coefficient"] * (max(snow, live) / 12) * (span * 12) ** 4
                / (factors["elastic_modulus_psi"] * inertia), f"{label} deflection", allow_zero=True)
            deflection_limit = number(span * 12 / factors["deflection_limit_divisor"], f"{label} deflection limit")
            end_reaction = number(factors["end_reaction_coefficient"] * span * total,
                                  f"{label} end reaction", allow_zero=True)
            dead_resistance = number(factors["dead_load_factor"] * (roofing + weight),
                                     f"{label} dead-load resistance", allow_zero=True)
            uplift_demand = max(0.0, wind - dead_resistance)
            uplift_capacity = number(
                factors["uplift_resistance_factor"] * pull_over * n / (factors["panel_width_ft"] * span),
                f"{label} uplift capacity")
            design_shear = number(factors["shear_resistance_factor"] * nominal, f"{label} design shear")
        except (OverflowError, ZeroDivisionError) as exc:
            raise InputError(f"{label} calculation exceeds the supported numeric range") from exc
        shear: dict[str, Any] = {"status": "not_evaluated", "reason":
                                 "No candidate-specific diaphragm shear demand supplied."}
        if "shear_demand_plf" in row:
            demand = number(row["shear_demand_plf"], f"{label}.shear_demand_plf", allow_zero=True)
            shear = _comparison(demand, design_shear)
            shear["evidence"] = text(row["shear_evidence"], f"{label}.shear_evidence")
        reports.append({
            "id": ident, "gage": gage, "support_pattern": pattern, "support_fasteners": n,
            "sidelap_type": typ, "sidelaps_per_span": ns,
            "properties_evidence": prop_evidence, "properties": dict(props),
            "deck_weight_psf": weight, "nominal_shear_plf": nominal,
            "design_shear_plf": design_shear, "g_prime_kip_per_in": stiffness,
            "uniform_total_gravity_psf": _comparison(total, capacity),
            "variable_load_deflection_in": _comparison(deflection, deflection_limit),
            "uniform_end_reaction_plf": _comparison(end_reaction, float(end_capacity)),
            "net_fastener_uplift_psf": _comparison(uplift_demand, uplift_capacity),
            "attachment_minimum": {
                "status": "fails_screen" if _attachment_issues(config, edge, attachment) else "passes_screen",
                "basis": attachment.evidence,
            },
            "diaphragm_shear": shear,
        })
    return {
        "status": "partial", "method": method, "evidence": evidence,
        "calculation_criteria_evidence": criteria_evidence, "attachment_criteria_evidence": attachment.evidence,
        "calculation_criteria": dict(criteria),
        "attachment_criteria": dict(mapping(data["attachment_criteria"], "attachment_criteria")),
        "inputs": {"snow_psf": snow, "roof_live_psf": live, "collateral_dead_psf": dead,
                   "roofing_dead_psf": roofing, "net_uplift_psf": wind,
                   "bearing_in": bearing, "support_thickness_in": support,
                   "edge_or_opening": edge, "span_ft": span, "spans": spans},
        "candidates": reports,
        "limitations": (
            "Single location and equal uniform load on all spans. Coefficients, material properties, "
            "candidate shear and stiffness must apply to the supplied geometry and configuration; "
            "their applicability and provenance are not verified. Variable and partial-span patterns, "
            "interior bearing, erection, concentrated "
            "loads, pull-out, support and sidelap connection details, load paths, and zoning are "
            "not checked. Caller supplies and verifies loads, geometry, conditions and any "
            "candidate-specific diaphragm demand. Shear comparison does not generate a lateral "
            "model or check deflection, classification, chords or collectors. This is not a "
            "complete design or approval."
        ),
    }


def review_roof_deck_zones(data: object, source: bytes) -> dict[str, Any]:
    """Review literal zone rows using caller-supplied attachment rules."""
    data = mapping(data, "input")
    fields = {"source_path", "method", "evidence", "roof_bounds", "opening_edge_zone_ids",
              "attachment_criteria", "workbook_contract"}
    check_keys(data, fields, fields | {"archive_member"}, "input")
    path = text(data["source_path"], "source_path")
    method = text(data["method"], "method")
    evidence = text(data["evidence"], "evidence")
    attachment = _attachment_criteria(data["attachment_criteria"])
    contract = mapping(data["workbook_contract"], "workbook_contract")
    check_keys(contract, {"sheet_name", "columns"}, {"sheet_name", "columns"}, "workbook_contract")
    sheet_name = text(contract["sheet_name"], "workbook_contract.sheet_name")
    columns = mapping(contract["columns"], "workbook_contract.columns")
    check_keys(columns, set(_ZONE_FIELDS), set(_ZONE_FIELDS), "workbook_contract.columns")
    header_names = [text(columns[key], f"workbook_contract.columns.{key}") for key in _ZONE_FIELDS]
    if len(set(header_names)) != len(header_names):
        raise InputError("workbook_contract column names must be unique")
    bounds = mapping(data["roof_bounds"], "roof_bounds")
    check_keys(bounds, {"x0", "y0", "x1", "y1"}, {"x0", "y0", "x1", "y1"}, "roof_bounds")
    x0, y0, x1, y1 = [signed_number(bounds[key], f"roof_bounds.{key}") for key in ("x0", "y0", "x1", "y1")]
    if x0 >= x1 or y0 >= y1:
        raise InputError("roof_bounds must define a positive rectangle")
    opening_ids = [text(value, "opening_edge_zone_ids item")
                   for value in sequence(data["opening_edge_zone_ids"], "opening_edge_zone_ids")]
    if len(set(opening_ids)) != len(opening_ids):
        raise InputError("opening_edge_zone_ids must be distinct")
    if not isinstance(source, bytes) or len(source) > 10_000_000:
        raise InputError("source must be bytes no larger than 10 MB")

    def bounded_archive(payload: bytes) -> zipfile.ZipFile:
        archive = zipfile.ZipFile(BytesIO(payload))
        members = archive.infolist()
        if (len(members) > 10000 or sum(item.file_size for item in members) > 512 * 1024 * 1024
                or len({item.filename for item in members}) != len(members)):
            archive.close()
            raise ValueError("archive exceeds limits or contains duplicate members")
        return archive

    try:
        member = data.get("archive_member")
        workbook_bytes = source
        if member is not None:
            member = text(member, "archive_member")
            if "/" in member or "\\" in member or not member.endswith(".xlsx"):
                raise InputError("archive_member must be a root-level XLSX filename")
            with bounded_archive(source) as archive:
                info = archive.getinfo(member)
                if info.file_size > 10_000_000:
                    raise ValueError("workbook exceeds 10 MB")
                workbook_bytes = archive.read(info)
        with bounded_archive(workbook_bytes):
            pass
        workbook = load_workbook(BytesIO(workbook_bytes), read_only=True, data_only=False)
        try:
            if sheet_name not in workbook.sheetnames:
                raise ValueError(f"missing sheet {sheet_name!r}")
            sheet = workbook[sheet_name]
            if sheet.max_row is None or sheet.max_row > 5001:
                raise ValueError("zone sheet exceeds 5000 rows or has unknown dimensions")
            if sheet.max_column is None or sheet.max_column > 256:
                raise ValueError("zone sheet exceeds 256 columns or has unknown dimensions")
            width = sheet.max_column
            headers = tuple(next(sheet.iter_rows(min_row=1, max_row=1, max_col=width, values_only=True), ()))
            if any(headers.count(name) != 1 for name in header_names):
                raise ValueError("required zone headers are missing or duplicated")
            indices = [headers.index(name) for name in header_names]
            sheet.reset_dimensions()
            rows, seen, configurations = [], set(), {}
            for row_number, all_cells in enumerate(sheet.iter_rows(min_row=2, max_row=5002, max_col=width), 2):
                if row_number > 5001:
                    raise ValueError("zone sheet exceeds 5000 rows")
                cells = [all_cells[index] for index in indices]
                values = tuple(cell.value for cell in cells)
                if all(value is None for value in values):
                    continue
                issues = []
                entry: dict[str, Any] = {"row": row_number, "zone_id": None, "issues": issues}
                if any(cell.data_type == "f" for cell in cells):
                    issues.append("Cannot evaluate row: formulas are not evaluated")
                    rows.append(entry)
                    continue
                try:
                    zone = text(values[0], f"zone row {row_number} zone_id")
                    entry["zone_id"] = zone
                    seen.add(zone)
                    coords = [signed_number(value, f"zone row {row_number} coordinate") for value in values[1:5]]
                    a, b, c, d = coords
                    if a >= c or b >= d or a < x0 or b < y0 or c > x1 or d > y1:
                        raise InputError("rectangle is invalid or outside the supplied roof bounds")
                    gage = _integer(values[5], "gage", minimum=1)
                    pattern = text(values[6], "support_pattern")
                    if pattern not in attachment.pattern_counts:
                        raise InputError("unsupported support pattern")
                    n = attachment.pattern_counts[pattern]
                    typ = text(values[7], "sidelap_type")
                    ns = _integer(values[8], "sidelap_per_span")
                    config = (gage, pattern, n, typ, ns)
                    if zone in configurations and configurations[zone] != config:
                        issues.append("Different attachment configurations share this zone_id")
                    else:
                        configurations[zone] = config
                    perimeter = a == x0 or b == y0 or c == x1 or d == y1
                    edge = perimeter or zone in opening_ids
                    entry.update(perimeter=perimeter, opening_edge_selected=zone in opening_ids,
                                 gage=gage, support_pattern=pattern, sidelap_type=typ, sidelap_per_span=ns)
                    issues.extend(_attachment_issues(config, edge, attachment))
                except InputError as exc:
                    issues.append(f"Cannot evaluate row: {exc}")
                rows.append(entry)
            if not rows:
                raise ValueError("zone sheet has no zone rows")
        finally:
            workbook.close()
    except InputError:
        raise
    except (ValueError, KeyError, OSError, EOFError, RuntimeError, NotImplementedError,
            zipfile.BadZipFile, ElementTree.ParseError, zlib.error) as exc:
        raise InputError(f"{path}: invalid zone workbook or archive: {exc}") from exc
    unknown_ids = sorted(set(opening_ids) - seen)
    return {
        "status": "partial",
        "comparison": "issues_found" if unknown_ids or any(row["issues"] for row in rows) else "screen_clear_unverified",
        "source": {"path": path, "sha256": hashlib.sha256(source).hexdigest(),
                   "archive_member": member, "workbook_sha256": hashlib.sha256(workbook_bytes).hexdigest()},
        "method": method, "evidence": evidence, "attachment_criteria_evidence": attachment.evidence,
        "attachment_criteria": dict(mapping(data["attachment_criteria"], "attachment_criteria")),
        "workbook_contract": dict(contract), "rows": rows, "unknown_opening_edge_zone_ids": unknown_ids,
        "limitations": (
            "Checks only literal zone rows and supplied attachment rules. Roof bounds and "
            "opening-edge zone IDs are caller-supplied and unverified; opening edges are not inferred. "
            "The supplied allowed configurations and attachment criteria are not independently verified. "
            "Does not check coverage, overlaps, grid alignment, loads, capacities, model physics or design adequacy."
        ),
    }
