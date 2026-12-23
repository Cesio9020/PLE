"""Screen panel connections using explicitly mapped diaphragm spring reactions."""

from __future__ import annotations

import hashlib
import json
import math
from io import BytesIO
from typing import Any

from openpyxl import Workbook

from engineering.structural.diaphragms.diaphragm import _finite, _signed_number
from engineering.structural.diaphragms.diaphragm_schedule import _named_results
from engineering.structural.diaphragms.panel_connections import check_panel_connections
from engineering.structural.diaphragms.semirigid_diaphragm import _grid_point
from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)


def _json_mapping(contents: bytes, label: str):
    if not isinstance(contents, bytes):
        raise InputError(f"{label} bytes were not supplied")
    try:
        return _mapping(json.loads(contents.decode("utf-8-sig")), label)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{label} is not valid UTF-8 JSON: {exc}") from exc


def _review_weld_detail(data: object) -> dict[str, Any]:
    data = _mapping(data, "weld_review")
    _check_keys(data, {"requirements", "proposed"}, {"requirements", "proposed"}, "weld_review")
    fields = {"weld_type", "size_in", "electrode", "visual_inspection_scope",
              "magnetic_particle_scope", "magnetic_particle_fraction"}
    values = {}
    for label in ("requirements", "proposed"):
        row = _mapping(data[label], f"weld_review.{label}")
        _check_keys(row, fields | {"evidence"}, fields | {"evidence"}, f"weld_review.{label}")
        parsed: dict[str, Any] = {"evidence": _nonempty_text(row["evidence"], f"{label}.evidence")}
        for field in fields:
            value = row[field]
            if value is None and label == "proposed":
                parsed[field] = None
            elif field in {"size_in", "magnetic_particle_fraction"}:
                number = _positive_number(value, f"{label}.{field}", allow_zero=field == "magnetic_particle_fraction")
                if field == "magnetic_particle_fraction" and number > 1:
                    raise InputError(f"{label}.{field} must be between 0 and 1")
                parsed[field] = number
            else:
                parsed[field] = _nonempty_text(value, f"{label}.{field}")
        values[label] = parsed
    comparisons = []
    for field in ("weld_type", "size_in", "electrode", "visual_inspection_scope",
                  "magnetic_particle_scope", "magnetic_particle_fraction"):
        required, proposed = values["requirements"][field], values["proposed"][field]
        if proposed is None:
            comparison = "not_provided"
        elif isinstance(required, str):
            comparison = "matches_notation" if required.casefold() == proposed.casefold() else "different_notation"
        else:
            comparison = "matches_value" if math.isclose(required, proposed, rel_tol=0, abs_tol=1e-12) else "different_value"
        comparisons.append({"field": field, "required": required, "proposed": proposed, "comparison": comparison})
    return {
        "requirements_evidence": values["requirements"]["evidence"],
        "proposed_evidence": values["proposed"]["evidence"],
        "comparisons": comparisons,
        "limitations": (
            "Compares supplied notation and values only; different electrode or inspection notation may be "
            "equivalent and requires review. It does not interpret classifications, authenticate sources, "
            "determine code compliance, calculate weld strength or establish installation or inspection."
        ),
    }


def screen_panel_connection_batch(data: object, analysis_bytes: bytes, pier_bytes: bytes) -> dict[str, Any]:
    """Screen every explicitly supplied panel for every explicitly expected case."""
    data = _mapping(data, "input")
    fields = {"evidence", "analysis_path", "pier_report_path", "case_basis",
              "case_basis_evidence", "expected_cases", "expected_cases_evidence", "criteria", "panels"}
    _check_keys(data, fields, fields | {"weld_review"}, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    analysis_path = _nonempty_text(data["analysis_path"], "analysis_path")
    pier_path = _nonempty_text(data["pier_report_path"], "pier_report_path")
    basis = _nonempty_text(data["case_basis"], "case_basis")
    basis_evidence = _nonempty_text(data["case_basis_evidence"], "case_basis_evidence")
    cases_evidence = _nonempty_text(data["expected_cases_evidence"], "expected_cases_evidence")
    if basis != "ASD":
        raise InputError("case_basis must be ASD")
    expected_cases = [_nonempty_text(value, "expected case")
                      for value in _sequence(data["expected_cases"], "expected_cases")]
    if not expected_cases or len(expected_cases) != len(set(expected_cases)):
        raise InputError("expected_cases must contain distinct case names")

    analysis = _json_mapping(analysis_bytes, "analysis report")
    pier = _json_mapping(pier_bytes, "pier report")
    if analysis.get("status") != "partial" or pier.get("status") != "partial":
        raise InputError("analysis and pier reports must be partial tool results")
    analysis_mesh = _positive_number(analysis.get("mesh_size_ft"), "analysis report.mesh_size_ft")
    pier_mesh = _positive_number(pier.get("mesh_size_ft"), "pier report.mesh_size_ft")
    if not math.isclose(analysis_mesh, pier_mesh, rel_tol=0, abs_tol=1e-9):
        raise InputError("analysis and pier reports have different mesh sizes")
    pier_deck = _positive_number(pier.get("deck_height_ft"), "pier report.deck_height_ft")
    if pier.get("mapping_status") != "mapped" or _sequence(pier.get("unresolved_leg_ids"), "unresolved_leg_ids"):
        raise InputError("pier report must have fully mapped active legs")
    springs = _named_results(pier.get("springs"), "id", "pier springs")
    legs = _named_results(pier.get("legs"), "id", "pier legs")
    panel_legs: dict[str, list[str]] = {}
    panel_walls: dict[str, str] = {}
    active = set()
    for ident, leg in legs.items():
        panel = _nonempty_text(leg.get("panel"), f"leg {ident}.panel")
        wall = _nonempty_text(leg.get("wall"), f"leg {ident}.wall")
        if panel in panel_walls and panel_walls[panel] != wall:
            raise InputError(f"panel {panel!r} has legs on multiple wall lines")
        panel_walls[panel] = wall
        panel_legs.setdefault(panel, [])
        status = _nonempty_text(leg.get("status"), f"leg {ident}.status")
        if status == "neglected_below_minimum_width":
            if ident in springs:
                raise InputError(f"neglected leg {ident!r} has a spring")
            continue
        if status != "mapped" or ident not in springs:
            raise InputError(f"leg {ident!r} has no mapped spring")
        spring = springs[ident]
        if _grid_point(leg.get("node"), f"leg {ident}.node") != _grid_point(spring.get("node"), f"spring {ident}.node"):
            raise InputError(f"leg {ident!r} and its spring have different nodes")
        if spring.get("axis") not in ("x", "y"):
            raise InputError(f"spring {ident!r} has an invalid axis")
        leg_k = _positive_number(leg.get("k_kip_per_in"), f"leg {ident}.k_kip_per_in")
        spring_k = _positive_number(spring.get("k_kip_per_in"), f"spring {ident}.k_kip_per_in")
        if not math.isclose(leg_k, spring_k, rel_tol=1e-9, abs_tol=1e-9):
            raise InputError(f"leg {ident!r} and its spring have different stiffnesses")
        active.add(ident)
        panel_legs[panel].append(ident)
    if not active or set(springs) != active:
        raise InputError("pier springs must correspond exactly to mapped legs")

    panel_inputs = _named_results(data["panels"], "panel_id", "panels")
    if set(panel_inputs) != set(panel_legs):
        raise InputError("supplied panels must match the panel IDs in the pier report")
    for ident, panel in panel_inputs.items():
        panel_fields = {"panel_id", "wall_id", "geometry", "embeds", "tie_down"}
        _check_keys(panel, panel_fields, panel_fields, f"panel {ident}")
        if _nonempty_text(panel["wall_id"], f"panel {ident}.wall_id") != panel_walls[ident]:
            raise InputError(f"panel {ident!r} wall does not match the pier report")
        if not panel_legs[ident]:
            raise InputError(f"panel {ident!r} has no mapped spring; demand cannot be inferred")
        geometry = _mapping(panel["geometry"], f"panel {ident}.geometry")
        length = _positive_number(geometry.get("length_ft"), f"panel {ident}.geometry.length_ft")
        thickness = _positive_number(geometry.get("thickness_in"), f"panel {ident}.geometry.thickness_in")
        deck = _positive_number(geometry.get("deck_ft"), f"panel {ident}.geometry.deck_ft")
        if not math.isclose(deck, pier_deck, rel_tol=0, abs_tol=1e-7):
            raise InputError(f"panel {ident!r} deck height differs from the pier report")
        if any(not math.isclose(
            _positive_number(leg.get("thickness_in"), f"leg {leg_id}.thickness_in"),
            thickness, rel_tol=0, abs_tol=1e-7
        ) for leg_id, leg in legs.items() if leg.get("panel") == ident):
            raise InputError(f"panel {ident!r} thickness differs from the pier report")
        if len({springs[spring]["axis"] for spring in panel_legs[ident]}) != 1:
            raise InputError(f"panel {ident!r} has springs on different axes")
        intervals = []
        for leg_id, leg in legs.items():
            if leg.get("panel") == ident:
                start = _positive_number(leg.get("s0_ft"), f"leg {leg_id}.s0_ft", allow_zero=True)
                end = _positive_number(leg.get("s1_ft"), f"leg {leg_id}.s1_ft")
                if end <= start:
                    raise InputError(f"leg {leg_id!r} has invalid extents")
                intervals.append((start, end))
        intervals.sort()
        if (intervals[-1][1] - intervals[0][0] > length + 1e-7
                or any(first[1] > second[0] + 1e-7 for first, second in zip(intervals, intervals[1:]))):
            raise InputError(f"panel {ident!r} leg extents overlap or exceed its length")

    analysis_cases = _named_results(analysis.get("load_cases"), "name", "analysis load cases")
    if set(analysis_cases) != set(expected_cases):
        raise InputError("analysis load cases must match expected_cases")
    panel_cases: dict[str, list[dict[str, Any]]] = {ident: [] for ident in panel_inputs}
    components: dict[str, list[dict[str, Any]]] = {ident: [] for ident in panel_inputs}
    for case_name in expected_cases:
        case = analysis_cases[case_name]
        case_evidence = _nonempty_text(case.get("evidence"), f"{case_name}.evidence")
        reactions = _named_results(case.get("spring_reactions"), "id", f"{case_name}.spring_reactions")
        if set(reactions) != active:
            raise InputError(f"{case_name} reactions must match the mapped pier springs exactly")
        for ident, spring in springs.items():
            reaction = reactions[ident]
            if reaction.get("axis") != spring.get("axis"):
                raise InputError(f"{case_name} spring {ident!r} axis does not match the pier report")
            if _grid_point(reaction.get("node"), f"{case_name} reaction node") != _grid_point(
                spring.get("node"), f"spring {ident}.node"
            ):
                raise InputError(f"{case_name} spring {ident!r} node does not match the pier report")
        for ident, ids in panel_legs.items():
            values = [_signed_number(reactions[spring].get("reaction_kips"), f"{case_name} reaction") for spring in ids]
            try:
                shear = _finite(math.fsum(values), f"{case_name} panel {ident} shear")
            except OverflowError as exc:
                raise InputError(f"{case_name} panel {ident} shear exceeds the supported range") from exc
            panel_cases[ident].append({"id": case_name, "basis": basis, "panel_shear_kip": shear,
                                       "evidence": case_evidence + "; " + basis_evidence})
            components[ident].append({"case": case_name,
                                      "reactions": [{"spring_id": spring, "reaction_kips": value}
                                                    for spring, value in zip(ids, values)]})

    reports = []
    for ident, panel in panel_inputs.items():
        report = check_panel_connections({
            "panel_id": ident, "geometry": panel["geometry"], "criteria": data["criteria"],
            "embeds": panel["embeds"], "tie_down": panel["tie_down"], "load_cases": panel_cases[ident],
        })
        report["wall_id"] = panel_walls[ident]
        report["spring_reactions"] = components[ident]
        reports.append(report)
    result = {
        "status": "partial", "evidence": evidence, "case_basis": basis,
        "case_basis_evidence": basis_evidence, "expected_cases": expected_cases,
        "expected_cases_evidence": cases_evidence,
        "sources": {"analysis": {"path": analysis_path, "sha256": hashlib.sha256(analysis_bytes).hexdigest()},
                    "piers": {"path": pier_path, "sha256": hashlib.sha256(pier_bytes).hexdigest()}},
        "panels": reports,
        "limitations": (
            "Panel shear is the signed sum of mapped spring reactions in each case. "
            "Matching IDs, nodes and axes do not prove the reports derive from the same model or use the stated ASD basis. "
            "The supplied case list, pier report, panel inventory, geometry, criteria and evidence must be verified. "
            "Results do not verify individual embeds, welds, concrete, foundations or the complete load path. "
            "Station ties, drawings, calculations and the full design package are not resolved. Not an approved design."
        ),
    }
    if "weld_review" in data:
        result["weld_review"] = _review_weld_detail(data["weld_review"])
    return result


def create_panel_connection_review_workbook(data: object, analysis_bytes: bytes, pier_bytes: bytes) -> bytes:
    """Export a partial panel-connection review without inferring missing details."""
    report = screen_panel_connection_batch(data, analysis_bytes, pier_bytes)
    workbook = Workbook()
    meta = workbook.active
    meta.title = "Review"

    def append(sheet, values):
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"

    append(meta, ["Status", "PARTIAL - NOT A COMPLETE DESIGN OR SUBMISSION"])
    append(meta, ["Evidence", report["evidence"]])
    append(meta, ["Analysis report", report["sources"]["analysis"]["path"]])
    append(meta, ["Analysis SHA-256", report["sources"]["analysis"]["sha256"]])
    append(meta, ["Pier report", report["sources"]["piers"]["path"]])
    append(meta, ["Pier SHA-256", report["sources"]["piers"]["sha256"]])
    append(meta, ["ASD basis evidence", report["case_basis_evidence"]])
    append(meta, ["Expected case evidence", report["expected_cases_evidence"]])
    append(meta, ["Limitations", report["limitations"]])
    if "weld_review" in report:
        weld_review = report["weld_review"]
        welds = workbook.create_sheet("Weld detail review")
        append(welds, ["Field", "Supplied requirement", "Proposed value", "Comparison"])
        for row in weld_review["comparisons"]:
            append(welds, [row["field"], row["required"], row["proposed"], row["comparison"]])
        append(welds, ["Requirements evidence", weld_review["requirements_evidence"]])
        append(welds, ["Proposed evidence", weld_review["proposed_evidence"]])
        append(welds, ["Limitations", weld_review["limitations"]])
    panels = workbook.create_sheet("Panels")
    cases = workbook.create_sheet("Panel cases")
    reactions = workbook.create_sheet("Spring reactions")
    append(panels, ["Panel", "Wall", "Length (ft)", "Thickness (in)", "Top (ft)", "Deck (ft)",
                    "Geometry evidence", "Embed count", "Count status", "Maximum spacing (ft)",
                    "Consecutive spacing status", "Embed evidence", "Tie pair provided",
                    "Tie evidence", "Criteria evidence", "Missing inputs"])
    append(cases, ["Panel", "Case", "Signed shear (kip)", "Embed capacity (kip)", "Embed status",
                   "Base capacity (kip)", "Base status", "Overturning (kip-ft)", "Self-weight resistance (kip-ft)",
                   "No-tie status", "Required uplift (kip)", "Hypothetical pair capacity (kip)",
                   "Hypothetical pair status", "As-supplied stability status", "Case evidence"])
    append(reactions, ["Panel", "Case", "Spring", "Signed reaction (kip)"])
    for panel in report["panels"]:
        geometry = panel["geometry"]
        append(panels, [panel["panel_id"], panel["wall_id"], geometry["length_ft"], geometry["thickness_in"],
                        geometry["top_ft"], geometry["deck_ft"], panel["geometry_evidence"], panel["embed_count"],
                        panel["minimum_count_status"], panel["max_consecutive_embed_spacing_ft"],
                        panel["consecutive_spacing_status"], panel["embed_evidence"],
                        panel["tie_down_pair_provided"], panel["tie_down_evidence"], panel["criteria_evidence"],
                        ", ".join(panel["missing_inputs"])])
        for case in panel["load_cases"]:
            embed, base, stability = case["embed_group"], case["base_shear"], case["stability"]
            append(cases, [panel["panel_id"], case["id"], case["panel_shear_kip"], embed["capacity_kip"],
                           embed["status"], base["capacity_kip"], base["status"], stability["overturning_kip_ft"],
                           stability["restoring_kip_ft"], stability["without_tie_down_status"],
                           stability["required_tie_down_uplift_kip"], stability["hypothetical_pair_uplift_capacity_kip"],
                           stability["hypothetical_pair_status"], stability["status"], case["evidence"]])
        for case in panel["spring_reactions"]:
            for reaction in case["reactions"]:
                append(reactions, [panel["panel_id"], case["case"], reaction["spring_id"], reaction["reaction_kips"]])
    for sheet in workbook:
        sheet.freeze_panes = "A2"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
