"""Compare an explicit circuit schedule with plan layers and riser text."""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import math
import re
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.route_lengths import measure_dxf_routes, read_feet_dxf
from engineering.electrical.source_rows import extract_source_rows


_RISE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_-]*)\s+RISE\s+(\d+(?:\.\d+)?)'\s*$", re.IGNORECASE)


def route_coverage_source_paths(data: object) -> list[str]:
    data = mapping(data, "input")
    fields = {"schedule", "riser", "plans", "route_layer_prefix", "termination_allowance_each_ft", "allowance_evidence"}
    check_keys(data, {"schedule", "riser", "plans", "route_layer_prefix"}, fields, "input")
    schedule = mapping(data["schedule"], "schedule")
    sf = {"source_path", "source_evidence", "sheet_name", "header_row", "first_data_row",
          "last_data_row", "circuit_column", "sheet_column"}
    check_keys(schedule, sf, sf, "schedule")
    riser = mapping(data["riser"], "riser")
    rf = {"source_path", "source_evidence", "text_layer"}
    check_keys(riser, rf, rf, "riser")
    text(data["route_layer_prefix"], "route_layer_prefix")
    if data.get("termination_allowance_each_ft") is not None:
        allowance = number(data["termination_allowance_each_ft"], "termination_allowance_each_ft", allow_zero=True)
        if not math.isfinite(2 * allowance):
            raise InputError("termination allowance total exceeds the supported numeric range")
    if data.get("allowance_evidence") is not None:
        text(data["allowance_evidence"], "allowance_evidence")
    text(schedule["source_evidence"], "schedule.source_evidence")
    text(riser["source_evidence"], "riser.source_evidence")
    text(riser["text_layer"], "riser.text_layer")
    plans = sequence(data["plans"], "plans")
    if not plans or len(plans) > 100:
        raise InputError("plans must contain between 1 and 100 entries")
    paths = [text(schedule["source_path"], "schedule.source_path"), text(riser["source_path"], "riser.source_path")]
    sheets: set[str] = set()
    for index, raw in enumerate(plans):
        label = f"plans[{index}]"
        plan = mapping(raw, label)
        pf = {"sheet", "source_path", "source_evidence"}
        check_keys(plan, pf, pf, label)
        sheet = text(plan["sheet"], f"{label}.sheet")
        if sheet.casefold() in sheets:
            raise InputError(f"{label}.sheet duplicates another plan")
        sheets.add(sheet.casefold())
        text(plan["source_evidence"], f"{label}.source_evidence")
        paths.append(text(plan["source_path"], f"{label}.source_path"))
    if len(set(paths)) != len(paths):
        raise InputError("schedule, riser and plan source paths must be distinct")
    return paths


def check_route_coverage(data: object, sources: dict[str, bytes]) -> dict[str, Any]:
    paths = route_coverage_source_paths(data)
    data = mapping(data, "input")
    schedule = mapping(data["schedule"], "schedule")
    riser = mapping(data["riser"], "riser")
    plans = sequence(data["plans"], "plans")
    prefix = text(data["route_layer_prefix"], "route_layer_prefix")
    allowance = (number(data["termination_allowance_each_ft"], "termination_allowance_each_ft", allow_zero=True)
                 if data.get("termination_allowance_each_ft") is not None else None)
    allowance_evidence = (text(data["allowance_evidence"], "allowance_evidence")
                          if data.get("allowance_evidence") is not None else None)
    missing_inputs = [key for key in ("termination_allowance_each_ft", "allowance_evidence")
                      if data.get(key) is None]
    for path in paths:
        if path not in sources:
            raise InputError(f"source bytes missing for {path!r}")

    extracted = extract_source_rows({
        "source_path": schedule["source_path"], "source_format": "xlsx",
        "source_evidence": schedule["source_evidence"], "sheet_name": schedule["sheet_name"],
        "header_row": schedule["header_row"], "first_data_row": schedule["first_data_row"],
        "last_data_row": schedule["last_data_row"],
        "columns": [
            {"name": "circuit", "column": schedule["circuit_column"], "expected_header": "circuit",
             "unit": "identifier", "allow_blank": False},
            {"name": "sheet", "column": schedule["sheet_column"], "expected_header": "routed on sheet",
             "unit": "sheet identifier", "allow_blank": False},
        ],
    }, sources[paths[0]])
    scheduled: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in extracted["rows"]:
        values = row["values"]
        circuit = text(values["circuit"]["value"], values["circuit"]["source_cell"])
        sheet = text(values["sheet"]["value"], values["sheet"]["source_cell"])
        scheduled[circuit.casefold()].append({
            "circuit": circuit, "sheet": sheet,
            "circuit_cell": values["circuit"]["source_cell"], "sheet_cell": values["sheet"]["source_cell"],
        })

    rises: dict[str, list[dict[str, Any]]] = defaultdict(list)
    issues: list[str] = []
    riser_doc = read_feet_dxf(sources[paths[1]])
    for entity in riser_doc.modelspace():
        if entity.dxf.layer.casefold() != text(riser["text_layer"], "riser.text_layer").casefold():
            continue
        if entity.dxftype() not in ("TEXT", "MTEXT"):
            if entity.dxftype() in ("INSERT", "ATTRIB", "ATTDEF"):
                issues.append(f"Unsupported riser-layer entity {entity.dxftype()} at handle {entity.dxf.handle}")
            continue
        value = entity.dxf.text if entity.dxftype() == "TEXT" else entity.text
        match = _RISE.fullmatch(value)
        if match and entity.dxftype() == "TEXT":
            rises[match.group(1).casefold()].append({
                "vertical_ft": number(float(match.group(2)), f"riser handle {entity.dxf.handle}", allow_zero=True),
                "text": value, "entity_handle": entity.dxf.handle,
            })
        elif "RISE" in value.upper():
            issues.append(f"Unrecognized riser callout at handle {entity.dxf.handle}: {value!r}")

    route_layers: dict[str, list[dict[str, str]]] = defaultdict(list)
    plan_by_sheet: dict[str, dict[str, str]] = {}
    for raw in plans:
        plan = mapping(raw, "plan")
        sheet = text(plan["sheet"], "plan.sheet")
        path = text(plan["source_path"], "plan.source_path")
        plan_by_sheet[sheet.casefold()] = {
            "sheet": sheet, "source_path": path,
            "source_evidence": text(plan["source_evidence"], "plan.source_evidence"),
        }
        doc = read_feet_dxf(sources[path])
        seen_layers: set[str] = set()
        for entity in doc.modelspace():
            layer = entity.dxf.layer
            if layer.casefold().startswith(prefix.casefold()) and layer.casefold() not in seen_layers:
                seen_layers.add(layer.casefold())
                circuit = layer[len(prefix):]
                if not circuit:
                    issues.append(f"Empty circuit suffix on layer {layer!r} in {sheet}")
                else:
                    route_layers[circuit.casefold()].append({"sheet": sheet, "layer": layer, "source_path": path})

    for circuit in sorted(set(route_layers) - set(scheduled)):
        issues.append(f"Route layer without a selected schedule circuit: {route_layers[circuit]}")
    for circuit in sorted(set(rises) - set(scheduled)):
        issues.append(f"Riser callout without a selected schedule circuit: {rises[circuit]}")

    results = []
    for key, entries in scheduled.items():
        entry = entries[0]
        circuit_issues: list[str] = []
        if len(entries) != 1:
            circuit_issues.append(f"Duplicate schedule circuit in cells {[e['circuit_cell'] for e in entries]}")
        matching_rises = rises.get(key, [])
        if len(matching_rises) != 1:
            circuit_issues.append(f"Expected one riser callout, found {len(matching_rises)}")
        matching_layers = route_layers.get(key, [])
        if len(matching_layers) != 1:
            circuit_issues.append(f"Expected one route layer across supplied plans, found {len(matching_layers)}")
        plan = plan_by_sheet.get(entry["sheet"].casefold())
        if plan is None:
            circuit_issues.append(f"Scheduled plan {entry['sheet']!r} was not supplied")
        if len(matching_layers) == 1 and matching_layers[0]["sheet"].casefold() != entry["sheet"].casefold():
            circuit_issues.append(f"Route layer is on {matching_layers[0]['sheet']}, not scheduled {entry['sheet']}")
        measurement = None
        if (len(entries) == 1 and len(matching_layers) == 1 and plan is not None
                and matching_layers[0]["sheet"].casefold() == entry["sheet"].casefold()):
            rise = matching_rises[0] if len(matching_rises) == 1 else None
            try:
                measured = measure_dxf_routes({
                    "source_path": plan["source_path"], "source_evidence": plan["source_evidence"],
                    "termination_allowance_each_ft": allowance, "allowance_evidence": allowance_evidence,
                    "routes": [{
                        "circuit": entry["circuit"], "layer": matching_layers[0]["layer"],
                        "vertical_ft": rise["vertical_ft"] if rise is not None else None,
                        "vertical_evidence": (
                            f"{paths[1]} handle {rise['entity_handle']}: {rise['text']}"
                            if rise is not None else None),
                    }],
                }, sources[plan["source_path"]])
                measurement = measured["routes"][0]
            except InputError as exc:
                circuit_issues.append(str(exc))
        results.append({
            **entry, "schedule_entries": entries, "riser_callouts": matching_rises,
            "plan_layers": matching_layers, "issues": circuit_issues, "measurement": measurement,
        })
    return {
        "status": "partial",
        "coverage": "complete_within_selected_sources" if not issues and all(not row["issues"] for row in results) else "incomplete",
        "source_sha256": {path: sha256(sources[path]).hexdigest() for path in paths},
        "source_selection": {"schedule": dict(schedule), "riser": dict(riser), "plans": [dict(mapping(plan, "plan")) for plan in plans],
                             "route_layer_prefix": prefix},
        "allowance_evidence": allowance_evidence, "missing_inputs": missing_inputs,
        "global_issues": issues, "circuits": results,
        "limitations": (
            "Checks only the explicitly selected schedule rows, supplied plans and the chosen riser text layer. "
            "Completeness of those selections, applicability of sources, drawing scale, route geometry, "
            "riser interpretation, termination allowance and engineering compliance require independent review. "
            "Only single straight-segment modelspace route polylines and TEXT callouts of the form "
            "CIRCUIT RISE NUMBER' are supported; unrecognized RISE text is reported."
        ),
    }
