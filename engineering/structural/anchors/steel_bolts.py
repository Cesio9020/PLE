"""Screen an explicitly concentric, equally loaded steel bolt group."""

from __future__ import annotations

import math
from typing import Any

from engineering.structural.diaphragms.diaphragm import _finite, _signed_number
from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _integer, _mapping, _nonempty_text, _positive_number, _sequence,
)


def screen_steel_bolt_group(data: object) -> dict[str, Any]:
    data = _mapping(data, "input")
    keys = {"connection_id", "evidence", "distribution_evidence", "capacity_basis",
            "bolt_count", "bolt_shear_capacity_lb", "capacity_evidence", "combinations"}
    _check_keys(data, keys, keys, "input")
    ident = _nonempty_text(data["connection_id"], "connection_id")
    evidence = _nonempty_text(data["evidence"], "evidence")
    distribution = _nonempty_text(data["distribution_evidence"], "distribution_evidence")
    basis = _nonempty_text(data["capacity_basis"], "capacity_basis")
    count = _integer(data["bolt_count"], "bolt_count")
    if not 1 <= count <= 10000:
        raise InputError("bolt_count must be between 1 and 10000")
    capacity = _positive_number(data["bolt_shear_capacity_lb"], "bolt_shear_capacity_lb")
    capacity_evidence = _nonempty_text(data["capacity_evidence"], "capacity_evidence")
    reports = []
    seen = set()
    for index, raw in enumerate(_sequence(data["combinations"], "combinations")):
        label = f"combinations[{index}]"
        case = _mapping(raw, label)
        fields = {"id", "basis", "shear_x_lb", "shear_y_lb", "evidence"}
        _check_keys(case, fields, fields, label)
        case_id = _nonempty_text(case["id"], f"{label}.id")
        if case_id in seen:
            raise InputError(f"duplicate combination {case_id!r}")
        seen.add(case_id)
        if _nonempty_text(case["basis"], f"{label}.basis") != basis:
            raise InputError(f"{label}.basis must match capacity_basis")
        x = _signed_number(case["shear_x_lb"], f"{label}.shear_x_lb")
        y = _signed_number(case["shear_y_lb"], f"{label}.shear_y_lb")
        demand = _finite(math.hypot(x, y) / count, f"{label} per-bolt shear")
        ratio = _finite(demand / capacity, f"{label} utilization")
        reports.append({
            "id": case_id, "basis": basis,
            "evidence": _nonempty_text(case["evidence"], f"{label}.evidence"),
            "shear_x_lb": x, "shear_y_lb": y, "per_bolt_shear_lb": demand,
            "utilization": ratio, "status": "pass" if demand <= capacity else "fail",
        })
    if not reports:
        raise InputError("combinations must not be empty")
    return {
        "status": "partial", "connection_id": ident, "evidence": evidence,
        "distribution_evidence": distribution, "capacity_basis": basis, "bolt_count": count,
        "bolt_shear_capacity_lb": capacity, "capacity_evidence": capacity_evidence,
        "combinations": reports,
        "limitations": (
            "Assumes concentric in-plane shear shared equally by identical bolts; the assumption is not verified. "
            "Supplied capacity must already reflect the applicable code, design basis, bolt, shear planes and "
            "installation. Eccentricity, moments, bolt tension and interaction, slip, bearing, tearout, block shear, "
            "plates, welds and supporting members are not checked. This is not a connection design or approval."
        ),
    }


def screen_eccentric_steel_bolt_group(data: object) -> dict[str, Any]:
    """Screen a planar elastic bolt group under shear and centroidal moment."""
    data = _mapping(data, "input")
    keys = {"connection_id", "evidence", "distribution_evidence", "capacity_basis",
            "bolts", "combinations"}
    _check_keys(data, keys, keys, "input")
    ident = _nonempty_text(data["connection_id"], "connection_id")
    evidence = _nonempty_text(data["evidence"], "evidence")
    distribution = _nonempty_text(data["distribution_evidence"], "distribution_evidence")
    basis = _nonempty_text(data["capacity_basis"], "capacity_basis")
    bolts = []
    ids = set()
    coordinates = set()
    for index, raw in enumerate(_sequence(data["bolts"], "bolts")):
        label = f"bolts[{index}]"
        bolt = _mapping(raw, label)
        fields = {"id", "x_in", "y_in", "shear_capacity_lb", "evidence"}
        _check_keys(bolt, fields, fields, label)
        bolt_id = _nonempty_text(bolt["id"], f"{label}.id")
        x = _signed_number(bolt["x_in"], f"{label}.x_in")
        y = _signed_number(bolt["y_in"], f"{label}.y_in")
        if bolt_id in ids or (x, y) in coordinates:
            raise InputError(f"{label} duplicates a bolt ID or coordinate")
        ids.add(bolt_id)
        coordinates.add((x, y))
        bolts.append({
            "id": bolt_id, "x_in": x, "y_in": y,
            "shear_capacity_lb": _positive_number(bolt["shear_capacity_lb"], f"{label}.shear_capacity_lb"),
            "evidence": _nonempty_text(bolt["evidence"], f"{label}.evidence"),
        })
    if not 1 <= len(bolts) <= 10000:
        raise InputError("bolts must contain between 1 and 10000 entries")
    try:
        cx = _finite(math.fsum(b["x_in"] / len(bolts) for b in bolts), "bolt centroid")
        cy = _finite(math.fsum(b["y_in"] / len(bolts) for b in bolts), "bolt centroid")
        offsets = [
            (_finite(b["x_in"] - cx, "bolt offset"), _finite(b["y_in"] - cy, "bolt offset"))
            for b in bolts
        ]
        polar = _finite(math.fsum(_finite(x*x + y*y, "bolt polar term")
                                  for x, y in offsets), "bolt polar sum")
    except OverflowError as exc:
        raise InputError("bolt geometry exceeds the supported numeric range") from exc

    reports = []
    seen = set()
    for index, raw in enumerate(_sequence(data["combinations"], "combinations")):
        label = f"combinations[{index}]"
        case = _mapping(raw, label)
        fields = {"id", "basis", "shear_x_lb", "shear_y_lb", "moment_lb_in", "evidence"}
        _check_keys(case, fields, fields, label)
        case_id = _nonempty_text(case["id"], f"{label}.id")
        if case_id in seen:
            raise InputError(f"duplicate combination {case_id!r}")
        seen.add(case_id)
        if _nonempty_text(case["basis"], f"{label}.basis") != basis:
            raise InputError(f"{label}.basis must match capacity_basis")
        fx = _signed_number(case["shear_x_lb"], f"{label}.shear_x_lb")
        fy = _signed_number(case["shear_y_lb"], f"{label}.shear_y_lb")
        moment = _signed_number(case["moment_lb_in"], f"{label}.moment_lb_in")
        if polar == 0 and moment != 0:
            raise InputError(f"{label} has moment but the bolt group has no rotational resistance")
        rows = []
        for bolt, (dx, dy) in zip(bolts, offsets):
            torsion_x = _finite(-moment * dy / polar, f"{label} bolt shear") if polar else 0.0
            torsion_y = _finite(moment * dx / polar, f"{label} bolt shear") if polar else 0.0
            x = _finite(fx / len(bolts) + torsion_x, f"{label} bolt shear")
            y = _finite(fy / len(bolts) + torsion_y, f"{label} bolt shear")
            resultant = _finite(math.hypot(x, y), f"{label} bolt resultant")
            ratio = _finite(resultant / bolt["shear_capacity_lb"], f"{label} utilization")
            rows.append({"id": bolt["id"], "shear_x_lb": x, "shear_y_lb": y,
                         "resultant_lb": resultant, "utilization": ratio,
                         "status": "pass" if resultant <= bolt["shear_capacity_lb"] else "fail",
                         "capacity_evidence": bolt["evidence"]})
        reports.append({
            "id": case_id, "basis": basis, "evidence": _nonempty_text(case["evidence"], f"{label}.evidence"),
            "shear_x_lb": fx, "shear_y_lb": fy, "moment_lb_in": moment, "bolts": rows,
        })
    if not reports:
        raise InputError("combinations must not be empty")
    return {
        "status": "partial", "connection_id": ident, "evidence": evidence,
        "distribution_evidence": distribution, "capacity_basis": basis,
        "centroid_in": [cx, cy], "polar_sum_in2": polar, "bolts": bolts, "combinations": reports,
        "limitations": (
            "First-order in-plane elastic bolt-group analysis assumes identical bolt shear stiffness, "
            "a rigid connected plate and a supplied moment about the bolt centroid. Assumptions and supplied "
            "capacities are not verified. Slip, bolt tension and interaction, bearing, tearout, block shear, "
            "plates, welds and supporting members are not checked. This is not a connection design or approval."
        ),
    }
