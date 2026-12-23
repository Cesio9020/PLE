"""Check supplied cable standardization and explicit voltage-drop paths."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.thermal_installations import _integer


def check_cable_project(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {
        "evidence", "inventory_complete", "count_above_cmil", "maximum_distinct_sizes",
        "maximum_sets", "circuits", "paths",
    }
    optional = {"inventory_complete", "count_above_cmil", "maximum_distinct_sizes", "maximum_sets", "paths"}
    check_keys(data, keys - optional, keys, "input")
    missing_inputs = [key for key in sorted(optional) if data.get(key) is None]
    evidence = text(data["evidence"], "evidence")
    complete = data.get("inventory_complete")
    if complete is not None and not isinstance(complete, bool):
        raise InputError("inventory_complete must be a boolean or null")
    threshold = number(data["count_above_cmil"], "count_above_cmil") if data.get("count_above_cmil") is not None else None
    maximum_sizes = (_integer(data["maximum_distinct_sizes"], "maximum_distinct_sizes", 1, 1000)
                     if data.get("maximum_distinct_sizes") is not None else None)
    maximum_sets = (_integer(data["maximum_sets"], "maximum_sets", 1, 1000)
                    if data.get("maximum_sets") is not None else None)
    circuits = sequence(data["circuits"], "circuits")
    if not circuits or len(circuits) > 10000:
        raise InputError("circuits must contain between 1 and 10000 entries")
    ids = set()
    sizes: dict[str, float] = {}
    circuit_results = []
    for index, raw in enumerate(circuits):
        label = f"circuits[{index}]"
        circuit = mapping(raw, label)
        fields = {"id", "phase_size", "phase_area_cmil", "sets", "evidence"}
        check_keys(circuit, fields - {"sets"}, fields, label)
        ident = text(circuit["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"{label}.id duplicates another circuit")
        ids.add(ident)
        size = text(circuit["phase_size"], f"{label}.phase_size")
        area = number(circuit["phase_area_cmil"], f"{label}.phase_area_cmil")
        sets = _integer(circuit["sets"], f"{label}.sets", 1, 1000) if circuit.get("sets") is not None else None
        if sets is None:
            missing_inputs.append(f"{label}.sets")
        source = text(circuit["evidence"], f"{label}.evidence")
        if size in sizes and sizes[size] != area:
            raise InputError(f"{label} gives a different area for the same phase size")
        sizes[size] = area
        circuit_results.append({
            "id": ident, "sets": sets, "evidence": source,
            "sets_comparison": ("not_evaluated_missing_inputs" if sets is None or maximum_sets is None else
                                "pass" if sets <= maximum_sets else "fail"),
        })
    # Different labels for the same area would overcount a size, so require a
    # single canonical label for each area.
    if len(set(sizes.values())) != len(sizes):
        raise InputError("phase sizes with the same area must use one canonical label")
    counted = sorted(size for size, area in sizes.items() if area > threshold) if threshold is not None else None
    size_status = ("not_evaluated_missing_inputs" if counted is None or maximum_sizes is None else
                   "fail" if len(counted) > maximum_sizes else "pass" if complete else "inconclusive")
    paths = sequence(data["paths"], "paths") if data.get("paths") is not None else None
    if paths is not None and (not paths or len(paths) > 10000):
        raise InputError("paths must contain between 1 and 10000 entries")
    path_results = []
    path_ids = set()
    for index, raw in enumerate(paths or []):
        label = f"paths[{index}]"
        path = mapping(raw, label)
        fields = {"id", "evidence", "initial_voltage_v", "initial_upstream_pct", "segments"}
        check_keys(path, fields - {"initial_upstream_pct"}, fields, label)
        ident = text(path["id"], f"{label}.id")
        if ident in path_ids:
            raise InputError(f"{label}.id duplicates another path")
        path_ids.add(ident)
        path_evidence = text(path["evidence"], f"{label}.evidence")
        voltage = number(path["initial_voltage_v"], f"{label}.initial_voltage_v")
        initial = (number(path["initial_upstream_pct"], f"{label}.initial_upstream_pct", allow_zero=True)
                   if path.get("initial_upstream_pct") is not None else None)
        if initial is None:
            missing_inputs.append(f"{label}.initial_upstream_pct")
        cumulative_complete = initial is not None
        cumulative_lower_bound = initial if initial is not None else 0.0
        segments = sequence(path["segments"], f"{label}.segments")
        if not segments or len(segments) > 10000:
            raise InputError(f"{label}.segments must contain between 1 and 10000 entries")
        used = set()
        segment_results = []
        for segment_index, segment_raw in enumerate(segments):
            segment_label = f"{label}.segments[{segment_index}]"
            segment = mapping(segment_raw, segment_label)
            segment_fields = {
                "circuit", "voltage_v", "drop_pct", "circuit_limit_pct",
                "cumulative_limit_pct", "reset_before", "evidence",
            }
            optional_segment = {"drop_pct", "circuit_limit_pct", "cumulative_limit_pct"}
            check_keys(segment, segment_fields - optional_segment, segment_fields, segment_label)
            circuit_id = text(segment["circuit"], f"{segment_label}.circuit")
            if circuit_id not in ids or circuit_id in used:
                raise InputError(f"{segment_label}.circuit must identify a listed circuit not already in this path")
            used.add(circuit_id)
            segment_voltage = number(segment["voltage_v"], f"{segment_label}.voltage_v")
            for key in sorted(optional_segment):
                if segment.get(key) is None:
                    missing_inputs.append(f"{segment_label}.{key}")
            drop = (number(segment["drop_pct"], f"{segment_label}.drop_pct", allow_zero=True)
                    if segment.get("drop_pct") is not None else None)
            limit = (number(segment["circuit_limit_pct"], f"{segment_label}.circuit_limit_pct")
                     if segment.get("circuit_limit_pct") is not None else None)
            cumulative_limit = (number(segment["cumulative_limit_pct"], f"{segment_label}.cumulative_limit_pct")
                                if segment.get("cumulative_limit_pct") is not None else None)
            reset = segment["reset_before"]
            if not isinstance(reset, bool):
                raise InputError(f"{segment_label}.reset_before must be a boolean")
            source = text(segment["evidence"], f"{segment_label}.evidence")
            if segment_voltage != voltage and not reset:
                raise InputError(f"{segment_label} changes voltage base without a documented reset")
            if reset:
                cumulative_lower_bound = 0.0
                cumulative_complete = True
            voltage = segment_voltage
            if drop is None:
                cumulative_complete = False
            else:
                cumulative_lower_bound += drop
            if not math.isfinite(cumulative_lower_bound):
                raise InputError(f"{segment_label} cumulative voltage drop is not finite")
            segment_results.append({
                "circuit": circuit_id, "reset_before": reset, "evidence": source,
                "drop_pct": drop, "cumulative_drop_pct": cumulative_lower_bound if cumulative_complete else None,
                "cumulative_drop_lower_bound_pct": cumulative_lower_bound,
                "circuit_comparison": ("not_evaluated_missing_inputs" if drop is None or limit is None else
                                       "pass" if drop <= limit else "fail"),
                "cumulative_comparison": (
                    "not_evaluated_missing_inputs" if cumulative_limit is None else
                    "fail" if cumulative_lower_bound > cumulative_limit else
                    "inconclusive_missing_inputs" if not cumulative_complete else "pass"),
            })
        path_results.append({"id": ident, "evidence": path_evidence, "segments": segment_results})
    return {
        "status": "partial", "evidence": evidence, "inputs": dict(data), "missing_inputs": missing_inputs,
        "counted_phase_sizes": counted, "size_count": len(counted) if counted is not None else None,
        "size_standardization_comparison": size_status,
        "circuits": circuit_results, "paths": path_results if paths is not None else None,
        "limitations": (
            "Checks only supplied circuit inventory and explicitly listed voltage-drop "
            "paths and resets. It cannot verify complete paths, size labels, load cases, "
            "source evidence, calculated drops or reset applicability. Different voltage "
            "bases require a caller-documented reset; conversions without reset are unsupported. "
            "A passing comparison is not project compliance or a safety approval."
        ),
    }
