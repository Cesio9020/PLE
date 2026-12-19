"""Conditional NORDECK B-36 gravity and attachment candidate screen."""

from __future__ import annotations

import hashlib
from io import BytesIO
import re
from typing import Any
import zipfile
import zlib
from xml.etree import ElementTree

from openpyxl import load_workbook

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text
from engineering.structural.steel_beams.beam_checks import InputError as BeamInputError, _integer


_METHOD = "EOR-DC-RD-01 Rev 2 and NORDECK B-36 2026"
_PROPERTIES = {
    # gage: thickness, weight, inertia, negative modulus, end reaction, pull-over, buckling
    22: (0.0295, 1.6, 0.169, 0.192, 1180, 298, 1350),
    20: (0.0358, 1.9, 0.208, 0.235, 1520, 362, 1750),
    18: (0.0474, 2.5, 0.285, 0.319, 2310, 479, 2600),
    16: (0.0598, 3.1, 0.361, 0.400, 3080, 604, 3400),
}


def _comparison(demand: float, capacity: float) -> dict[str, Any]:
    return {"demand": demand, "capacity": capacity,
            "status": "passes_screen" if demand <= capacity else "fails_screen"}


def _attachment_issues(gage: int, n: int, typ: str, ns: int, edge: bool) -> list[str]:
    issues = []
    if typ == "BP" and gage < 20:
        issues.append("BP is not permitted on gage 18 or 16")
    if edge and (n < 7 or ns < 3):
        issues.append("Boundary/opening requires at least 36/7 and 3 sidelaps per span")
    return issues


def screen_roof_deck(data: object) -> dict[str, Any]:
    """Compare specified configurations at one uniformly loaded roof location."""
    data = mapping(data, "input")
    keys = {"method", "evidence", "snow_psf", "roof_live_psf", "collateral_dead_psf",
            "roofing_dead_psf", "net_uplift_psf", "bearing_in", "support_thickness_in",
            "edge_or_opening", "candidates"}
    check_keys(data, keys, keys, "input")
    method = text(data["method"], "method")
    if method != _METHOD:
        raise InputError(f"method must explicitly select {_METHOD}")
    evidence = text(data["evidence"], "evidence")
    snow = number(data["snow_psf"], "snow_psf", allow_zero=True)
    live = number(data["roof_live_psf"], "roof_live_psf", allow_zero=True)
    dead = number(data["collateral_dead_psf"], "collateral_dead_psf", allow_zero=True)
    roofing = number(data["roofing_dead_psf"], "roofing_dead_psf", allow_zero=True)
    wind = number(data["net_uplift_psf"], "net_uplift_psf", allow_zero=True)
    bearing = number(data["bearing_in"], "bearing_in")
    support = number(data["support_thickness_in"], "support_thickness_in")
    if roofing > dead:
        raise InputError("roofing_dead_psf must not exceed collateral_dead_psf")
    if bearing < 1.5 or support < 0.125:
        raise InputError("catalogue requires at least 1.5 in bearing and 0.125 in steel supports")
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
        required = {"id", "gage", "support_fasteners", "sidelap_type", "sidelaps_per_span"}
        check_keys(row, required, required | {"shear_demand_plf", "shear_evidence"}, label)
        ident = text(row["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"duplicate candidate id {ident!r}")
        seen.add(ident)
        gage = _integer(row["gage"], f"{label}.gage")
        if gage not in _PROPERTIES:
            raise InputError(f"{label}.gage must be 22, 20, 18 or 16")
        n = _integer(row["support_fasteners"], f"{label}.support_fasteners")
        if n not in (4, 5, 7, 9):
            raise InputError(f"{label}.support_fasteners must be 4, 5, 7 or 9")
        typ = text(row["sidelap_type"], f"{label}.sidelap_type")
        if typ not in ("SCREW-10", "BP"):
            raise InputError(f"{label}.sidelap_type must be SCREW-10 or BP")
        ns = _integer(row["sidelaps_per_span"], f"{label}.sidelaps_per_span")
        if ns not in (2, 3, 4, 5):
            raise InputError(f"{label}.sidelaps_per_span must be 2, 3, 4 or 5")
        issues = _attachment_issues(gage, n, typ, ns, False)
        if issues:
            raise InputError(f"{label}: {issues[0]}")
        if ("shear_demand_plf" in row) != ("shear_evidence" in row):
            raise InputError(f"{label} must provide both shear_demand_plf and shear_evidence")
        thickness, weight, inertia, modulus, end_capacity, pull_over, buckling = _PROPERTIES[gage]
        total = number(dead + weight + max(snow, live), f"{label} total gravity", allow_zero=True)
        capacity = 1000 * (40 / 1.67) * modulus / (6 ** 2 * 12 / 10)
        deflection = number(0.0069 * (max(snow, live) / 12) * 72 ** 4
                            / (29_500_000 * inertia), f"{label} deflection", allow_zero=True)
        end_reaction = number(0.4 * 6 * total, f"{label} end reaction", allow_zero=True)
        uplift_demand = max(0.0, wind - 0.9 * (roofing + weight))
        uplift_capacity = 0.5 * pull_over * n / (3 * 6)
        connector_ratio = 1.0 if typ == "SCREW-10" else 95 / 310
        nominal = round(min(
            buckling, 480 * (thickness / 0.0358) ** 0.85 * (n / 4) ** 0.55
            * (1 + 0.28 * (ns - 2) * connector_ratio)))
        stiffness = round(12 * (thickness / 0.0358) ** 0.90 * (n / 4) ** 0.45
                          * (1 + 0.35 * (ns - 2) * connector_ratio), 1)
        shear: dict[str, Any] = {"status": "not_evaluated", "reason":
                                 "No candidate-specific diaphragm shear demand supplied."}
        if "shear_demand_plf" in row:
            demand = number(row["shear_demand_plf"], f"{label}.shear_demand_plf", allow_zero=True)
            shear = _comparison(demand, 0.70 * nominal)
            shear["evidence"] = text(row["shear_evidence"], f"{label}.shear_evidence")
        reports.append({
            "id": ident, "gage": gage, "support_pattern": f"36/{n}",
            "sidelap_type": typ, "sidelaps_per_span": ns,
            "deck_weight_psf": weight, "nominal_shear_plf": nominal,
            "design_shear_plf": 0.70 * nominal, "g_prime_kip_per_in": stiffness,
            "uniform_total_gravity_psf": _comparison(total, capacity),
            "variable_load_deflection_in": _comparison(deflection, 72 / 240),
            "uniform_end_reaction_plf": _comparison(end_reaction, float(end_capacity)),
            "net_fastener_uplift_psf": _comparison(uplift_demand, uplift_capacity),
            "attachment_minimum": {
                "status": "fails_screen" if _attachment_issues(gage, n, typ, ns, edge) else "passes_screen",
                "basis": "36/7 and 3 sidelaps at roof boundaries and opening edges" if edge
                         else "Boundary/opening minimum not selected; 2 sidelaps minimum at 6 ft span.",
            },
            "diaphragm_shear": shear,
        })
    return {
        "status": "partial", "method": method, "evidence": evidence,
        "inputs": {"snow_psf": snow, "roof_live_psf": live, "collateral_dead_psf": dead,
                   "roofing_dead_psf": roofing, "net_uplift_psf": wind,
                   "bearing_in": bearing, "support_thickness_in": support,
                   "edge_or_opening": edge, "span_ft": 6, "spans": 3},
        "candidates": reports,
        "limitations": (
            "Single location, 6 ft three-span continuous NORDECK B-36 panels under uniform "
            "gravity and uplift. Uniform end reaction assumes equal uniform load on all three "
            "spans. Variable and partial-span patterns, interior bearing, erection, concentrated "
            "loads, pull-out, support and sidelap connection details, load paths, and zoning are "
            "not checked. Caller supplies and verifies loads, geometry, conditions and any "
            "candidate-specific diaphragm demand. Shear comparison does not generate a lateral "
            "model or check deflection, classification, chords or collectors. This is not a "
            "complete design or approval."
        ),
    }


def review_roof_deck_zones(data: object, source: bytes) -> dict[str, Any]:
    """Review literal final zone rows for the selected project-specific attachment rules."""
    data = mapping(data, "input")
    fields = {"source_path", "method", "evidence", "roof_bounds", "opening_edge_zone_ids"}
    check_keys(data, fields, fields | {"archive_member"}, "input")
    path = text(data["source_path"], "source_path")
    if text(data["method"], "method") != _METHOD:
        raise InputError(f"method must explicitly select {_METHOD}")
    evidence = text(data["evidence"], "evidence")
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
            if "Zones" not in workbook.sheetnames:
                raise ValueError("missing Zones sheet")
            sheet = workbook["Zones"]
            if sheet.max_row is None or sheet.max_row > 5001:
                raise ValueError("Zones sheet exceeds 5000 rows or has unknown dimensions")
            headers = ("zone_id", "x0_ft", "y0_ft", "x1_ft", "y1_ft", "gage",
                       "support_pattern", "sidelap_type", "sidelap_per_span")
            if tuple(next(sheet.iter_rows(min_row=1, max_row=1, max_col=9, values_only=True), ())) != headers:
                raise ValueError("Zones headers do not match the required columns")
            sheet.reset_dimensions()
            rows, seen, configurations = [], set(), {}
            for row_number, cells in enumerate(sheet.iter_rows(min_row=2, max_row=5002, max_col=9), 2):
                if row_number > 5001:
                    raise ValueError("Zones sheet exceeds 5000 rows")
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
                    zone = text(values[0], f"Zones row {row_number} zone_id")
                    entry["zone_id"] = zone
                    seen.add(zone)
                    coords = [signed_number(value, f"Zones row {row_number} coordinate") for value in values[1:5]]
                    a, b, c, d = coords
                    if a >= c or b >= d or a < x0 or b < y0 or c > x1 or d > y1:
                        raise InputError("rectangle is invalid or outside the supplied roof bounds")
                    gage = _integer(values[5], "gage")
                    if gage not in _PROPERTIES:
                        raise InputError("unsupported gage")
                    pattern = text(values[6], "support_pattern")
                    match = re.fullmatch(r"36/(4|5|7|9)", pattern)
                    if not match:
                        raise InputError("unsupported support pattern")
                    n = int(match.group(1))
                    typ = text(values[7], "sidelap_type")
                    if typ not in ("SCREW-10", "BP"):
                        raise InputError("unsupported sidelap type")
                    ns = _integer(values[8], "sidelap_per_span")
                    if ns not in (2, 3, 4, 5):
                        raise InputError("unsupported sidelap count")
                    config = (gage, n, typ, ns)
                    if zone in configurations and configurations[zone] != config:
                        issues.append("Different attachment configurations share this zone_id")
                    else:
                        configurations[zone] = config
                    perimeter = a == x0 or b == y0 or c == x1 or d == y1
                    edge = perimeter or zone in opening_ids
                    entry.update(perimeter=perimeter, opening_edge_selected=zone in opening_ids,
                                 gage=gage, support_pattern=pattern, sidelap_type=typ, sidelap_per_span=ns)
                    issues.extend(_attachment_issues(gage, n, typ, ns, edge))
                except (InputError, BeamInputError) as exc:
                    issues.append(f"Cannot evaluate row: {exc}")
                rows.append(entry)
            if not rows:
                raise ValueError("Zones sheet has no zone rows")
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
        "method": _METHOD, "evidence": evidence, "rows": rows, "unknown_opening_edge_zone_ids": unknown_ids,
        "limitations": (
            "Checks only literal zone rows and the selected NORDECK/DC-2 attachment rules. Roof bounds and "
            "opening-edge zone IDs are caller-supplied and unverified; opening edges are not inferred. "
            "Does not check coverage, overlaps, grid alignment, loads, capacities, model physics or design adequacy."
        ),
    }
