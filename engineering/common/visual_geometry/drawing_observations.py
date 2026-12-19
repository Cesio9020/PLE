"""Reconcile model-transcribed drawing observations without verifying them."""

from __future__ import annotations

from collections import defaultdict
import re
from typing import Any

from engineering.common.visual_geometry.drawing_images import image_box, inspect_image
from engineering.common.validation import InputError, check_keys, mapping, sequence, text


def drawing_source_paths(data: object) -> list[str]:
    data = mapping(data, "input")
    check_keys(data, {"sources", "observations"}, {"sources", "observations"}, "input")
    sources = sequence(data["sources"], "sources")
    if not 1 <= len(sources) <= 100:
        raise InputError("sources must contain 1 to 100 images")
    paths = []
    for i, raw in enumerate(sources):
        label = f"sources[{i}]"
        item = mapping(raw, label)
        check_keys(item, {"path", "sha256"}, {"path", "sha256"}, label)
        path = text(item["path"], f"{label}.path")
        digest = text(item["sha256"], f"{label}.sha256")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise InputError(f"{label}.sha256 must be a lowercase SHA-256 digest")
        if path in paths:
            raise InputError(f"{label}.path duplicates another source")
        paths.append(path)
    return paths


def review_drawing_observations(data: object, sources: dict[str, bytes]) -> dict[str, Any]:
    paths = drawing_source_paths(data)
    data = mapping(data, "input")
    source_info = {}
    for raw in sequence(data["sources"], "sources"):
        item = mapping(raw, "source")
        path = text(item["path"], "source.path")
        if path not in sources:
            raise InputError(f"source bytes missing for {path!r}")
        info = inspect_image(sources[path])
        if info["sha256"] != item["sha256"]:
            raise InputError(f"source SHA-256 mismatch for {path!r}")
        source_info[path] = info

    raw_observations = sequence(data["observations"], "observations")
    if not 1 <= len(raw_observations) <= 1000:
        raise InputError("observations must contain 1 to 1000 entries")
    records = []
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    seen: set[str] = set()
    fields = {"id", "source_path", "box_px", "entity", "property", "location",
              "state", "value", "unit", "unit_basis", "unit_note_box_px", "unit_expected"}
    for i, raw in enumerate(raw_observations):
        label = f"observations[{i}]"
        item = mapping(raw, label)
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another observation")
        seen.add(ident)
        path = text(item["source_path"], f"{label}.source_path")
        if path not in source_info:
            raise InputError(f"{label}.source_path must reference a supplied source")
        size = source_info[path]["source_size_px"]
        box = image_box(item["box_px"], size, f"{label}.box_px")
        keys = [None if item[key] is None else text(item[key], f"{label}.{key}")
                for key in ("entity", "property", "location")]
        state = text(item["state"], f"{label}.state")
        if state not in {"observed", "unreadable", "missing"}:
            raise InputError(f"{label}.state must be observed, unreadable or missing")
        value = None if item["value"] is None else text(item["value"], f"{label}.value")
        if (state == "observed") != (value is not None):
            raise InputError(f"{label}.value must be present only when state is observed")
        if value is not None and value.casefold() in {"missing", "unreadable"}:
            raise InputError(f"{label}.value must not use a status marker; set state and use null")
        unit = None if item["unit"] is None else text(item["unit"], f"{label}.unit")
        basis = text(item["unit_basis"], f"{label}.unit_basis")
        if basis not in {"callout", "sheet_note", "not_stated", "not_applicable"}:
            raise InputError(f"{label}.unit_basis is not recognized")
        if (basis in {"callout", "sheet_note"}) != (unit is not None):
            raise InputError(f"{label}.unit must be present exactly for callout or sheet_note")
        note_box = item["unit_note_box_px"]
        if (basis == "sheet_note") != (note_box is not None):
            raise InputError(f"{label}.unit_note_box_px is required only for sheet_note")
        if note_box is not None:
            note_box = image_box(note_box, size, f"{label}.unit_note_box_px")
        if not isinstance(item["unit_expected"], bool):
            raise InputError(f"{label}.unit_expected must be a boolean")
        issues = []
        if state != "observed":
            issues.append(state)
        if item["unit_expected"] and unit is None:
            issues.append("unit_missing")
        if any(key is None for key in keys):
            issues.append("comparison_identity_incomplete")
        record = {
            "id": ident, "source_path": path, "source_sha256": source_info[path]["sha256"],
            "source_size_px": size, "box_px": box,
            "entity": keys[0], "property": keys[1], "location": keys[2],
            "state": state, "value": value, "unit": unit, "unit_basis": basis,
            "unit_note_box_px": note_box, "unit_expected": item["unit_expected"],
            "evidence_status": "model_interpreted_unverified", "issues": issues,
        }
        records.append(record)
        if all(key is not None for key in keys):
            groups[(keys[0], keys[1], keys[2])].append(record)

    comparisons = []
    for (entity, prop, location), entries in groups.items():
        present = [entry for entry in entries if entry["state"] == "observed"]
        issues = []
        if len(present) != len(entries):
            issues.append("missing_or_unreadable_observation")
        if any(entry["unit_expected"] and entry["unit"] is None for entry in present):
            issues.append("unit_missing")
        by_unit: dict[str | None, set[str]] = defaultdict(set)
        for entry in present:
            by_unit[entry["unit"]].add(entry["value"])
        if len(by_unit) > 1:
            issues.append("units_differ_or_missing")
        if any(len(values) > 1 for values in by_unit.values()):
            issues.append("different_transcribed_values")
        comparisons.append({
            "entity": entity, "property": prop, "location": location,
            "observation_ids": [entry["id"] for entry in entries], "issues": issues,
            "distinct_observed_image_count": len({entry["source_sha256"] for entry in present}),
            "comparison": "review_required" if issues else
                          "single_observation_unverified" if len(present) == 1 else "matching_text_unverified",
        })
    return {
        "status": "partial", "sources": [{"path": path, **source_info[path]} for path in paths],
        "observations": records, "comparisons": comparisons,
        "limitations": "Model-interpreted observations and source associations are unverified. "
        "Image hashes and bounds do not prove the text or location is correct. Comparisons use exact "
        "transcribed text and units only; differences may be formatting, revisions, distinct contexts, "
        "or genuine conflicts. Different image hashes do not establish independent sources. "
        "No unit conversions, authority, completeness or engineering approval "
        "are determined. Unlisted or incorrectly identified observations cannot be detected.",
    }
