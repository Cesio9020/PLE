"""Compare a selected spring-group reaction across two diaphragm meshes."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)
from engineering.structural.diaphragms.diaphragm import _signed_number


def _read_result(content: bytes, label: str, case: str, ids: set[str]) -> tuple[float, float, str]:
    try:
        data = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{label} is not valid UTF-8 JSON: {exc}") from exc
    data = _mapping(data, label)
    if data.get("status") != "partial":
        raise InputError(f"{label} must be a partial membrane analysis report")
    mesh_size = _positive_number(data.get("mesh_size_ft"), f"{label}.mesh_size_ft")
    cases = _sequence(data.get("load_cases"), f"{label}.load_cases")
    matches = [_mapping(item, f"{label}.load_cases") for item in cases
               if _mapping(item, f"{label}.load_cases").get("name") == case]
    if len(matches) != 1:
        raise InputError(f"{label} must contain exactly one {case!r} case")
    springs = _sequence(matches[0].get("spring_reactions"), f"{label}.spring_reactions")
    reactions = {}
    for item in springs:
        item = _mapping(item, f"{label}.spring_reactions")
        ident = _nonempty_text(item.get("id"), f"{label}.spring.id")
        if ident in reactions:
            raise InputError(f"{label} has duplicate spring {ident!r}")
        axis = _nonempty_text(item.get("axis"), f"{label}.{ident}.axis")
        if axis not in ("x", "y"):
            raise InputError(f"{label}.{ident}.axis must be x or y")
        reactions[ident] = (_signed_number(item.get("reaction_kips"), f"{label}.{ident}.reaction_kips"), axis)
    if not ids <= reactions.keys():
        raise InputError(f"{label} is missing requested spring IDs: {', '.join(sorted(ids - reactions.keys()))}")
    try:
        total = math.fsum(reactions[ident][0] for ident in sorted(ids))
    except OverflowError as exc:
        raise InputError(f"{label} reaction total is outside the supported numeric range") from exc
    if not math.isfinite(total):
        raise InputError(f"{label} reaction total is outside the supported numeric range")
    axes = {reactions[ident][1] for ident in ids}
    if len(axes) != 1:
        raise InputError(f"{label} requested springs must all act on the same axis")
    return mesh_size, total, axes.pop()


def compare_mesh_reactions(data: object, coarse_bytes: bytes, fine_bytes: bytes) -> dict[str, Any]:
    data = _mapping(data, "input")
    keys = {"evidence", "coarse_path", "fine_path", "case_name", "spring_ids",
            "relative_limit", "reference_mesh"}
    _check_keys(data, keys, keys, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    coarse_path = _nonempty_text(data["coarse_path"], "coarse_path")
    fine_path = _nonempty_text(data["fine_path"], "fine_path")
    case = _nonempty_text(data["case_name"], "case_name")
    reference = _nonempty_text(data["reference_mesh"], "reference_mesh")
    if reference not in ("coarse", "fine"):
        raise InputError("reference_mesh must be coarse or fine")
    raw_ids = _sequence(data["spring_ids"], "spring_ids")
    ids = [_nonempty_text(item, "spring_ids entry") for item in raw_ids]
    if not ids or len(ids) != len(set(ids)):
        raise InputError("spring_ids must contain distinct IDs")
    limit = _positive_number(data["relative_limit"], "relative_limit", allow_zero=True)
    if not isinstance(coarse_bytes, bytes) or not isinstance(fine_bytes, bytes):
        raise InputError("both analysis report bytes must be supplied")
    coarse_size, coarse, coarse_axis = _read_result(coarse_bytes, "coarse report", case, set(ids))
    fine_size, fine, fine_axis = _read_result(fine_bytes, "fine report", case, set(ids))
    if coarse_axis != fine_axis:
        raise InputError("selected spring axis differs between reports")
    if coarse_size <= fine_size:
        raise InputError("coarse mesh_size_ft must be greater than fine mesh_size_ft")
    denominator = abs(coarse if reference == "coarse" else fine)
    change = abs(fine - coarse) / denominator if denominator else None
    if change is not None and not math.isfinite(change):
        raise InputError("relative change is outside the supported numeric range")
    return {
        "status": "partial", "evidence": evidence, "case_name": case, "spring_ids": ids, "axis": coarse_axis,
        "coarse": {"path": coarse_path, "sha256": hashlib.sha256(coarse_bytes).hexdigest(),
                   "mesh_size_ft": coarse_size, "signed_reaction_kips": coarse},
        "fine": {"path": fine_path, "sha256": hashlib.sha256(fine_bytes).hexdigest(),
                 "mesh_size_ft": fine_size, "signed_reaction_kips": fine},
        "reference_mesh": reference, "relative_change": change, "relative_limit": limit,
        "comparison": "inconclusive" if change is None else "pass" if change <= limit else "fail",
        "limitations": "Compares only the selected spring-group reaction. The caller must verify identical "
                       "physical models, load basis, spring identities, sign convention, support discretization "
                       "and applicability of the denominator and limit. Other quantities, mesh validity, "
                       "stability and design compliance are not assessed.",
    }
