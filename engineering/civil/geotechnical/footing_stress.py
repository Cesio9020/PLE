"""Partial Boussinesq stress superposition for supplied footing rectangles."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import (
    InputError, check_keys, mapping, number, sequence, signed_number, text,
)


def _corner(x: float, y: float) -> float:
    radius = math.hypot(x, y, 1.0)
    return (
        math.atan2(x * y, radius)
        + x * y / radius * (1 / (1 + x * x) + 1 / (1 + y * y))
    ) / (2 * math.pi)


def _rectangle_stress(
    footing: dict[str, Any], point: dict[str, Any]
) -> float:
    pressure = footing["net_pressure_psf"]
    if pressure == 0:
        return 0.0
    z = point["depth_below_base_ft"]
    dx = footing["center_x_ft"] - point["x_ft"]
    dy = footing["center_y_ft"] - point["y_ft"]
    x1, x2 = (dx - footing["width_ft"] / 2) / z, (dx + footing["width_ft"] / 2) / z
    y1, y2 = (dy - footing["length_ft"] / 2) / z, (dy + footing["length_ft"] / 2) / z
    if not all(math.isfinite(v) and abs(v) <= 100000 for v in (x1, x2, y1, y2)):
        raise InputError("footing/point geometry exceeds the supported numerical range")
    terms = (_corner(x2, y2), -_corner(x1, y2), -_corner(x2, y1), _corner(x1, y1))
    influence = math.fsum(terms)
    scale = math.fsum(abs(term) for term in terms)
    if influence <= 0 or influence <= 1e-10 * scale or influence > 1 + 1e-10:
        raise InputError(
            "footing/point geometry cannot be evaluated reliably at this scale"
        )
    stress = pressure * influence
    if not math.isfinite(stress) or stress == 0:
        raise InputError("calculated footing stress is outside the supported numerical range")
    return stress


def review_footing_stress(data: object) -> dict[str, Any]:
    """Superpose uniform net pressures at supplied points below a common base."""
    data = mapping(data, "input")
    keys = {
        "basis_evidence", "footing_schedule_evidence", "load_basis",
        "load_basis_evidence", "required_footing_ids", "footings", "points",
    }
    check_keys(data, keys, keys, "input")
    basis = text(data["basis_evidence"], "basis_evidence")
    schedule_evidence = text(data["footing_schedule_evidence"], "footing_schedule_evidence")
    load_basis = text(data["load_basis"], "load_basis")
    load_evidence = text(data["load_basis_evidence"], "load_basis_evidence")
    ids = [
        text(v, f"required_footing_ids[{i}]")
        for i, v in enumerate(sequence(data["required_footing_ids"], "required_footing_ids"))
    ]
    if not 1 <= len(ids) <= 100 or len(ids) != len(set(ids)):
        raise InputError("required_footing_ids must contain 1 to 100 unique IDs")

    footings: dict[str, dict[str, Any]] = {}
    missing_geometry_fields: dict[str, list[str]] = {}
    geometry_fields = ("center_x_ft", "center_y_ft", "width_ft", "length_ft")
    for i, raw in enumerate(sequence(data["footings"], "footings")):
        label = f"footings[{i}]"
        item = mapping(raw, label)
        fields = {
            "id", "center_x_ft", "center_y_ft", "width_ft", "length_ft",
            "net_pressure_psf", "evidence",
        }
        check_keys(item, {"id", "evidence"}, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident not in ids or ident in footings:
            raise InputError(f"{label}.id must be a unique required footing ID")
        missing_geometry = [field for field in geometry_fields if item.get(field) is None]
        if missing_geometry:
            missing_geometry_fields[ident] = missing_geometry
        footings[ident] = {
            "id": ident,
            "center_x_ft": (signed_number(item["center_x_ft"], f"{label}.center_x_ft")
                            if item.get("center_x_ft") is not None else None),
            "center_y_ft": (signed_number(item["center_y_ft"], f"{label}.center_y_ft")
                            if item.get("center_y_ft") is not None else None),
            "width_ft": (number(item["width_ft"], f"{label}.width_ft")
                         if item.get("width_ft") is not None else None),
            "length_ft": (number(item["length_ft"], f"{label}.length_ft")
                          if item.get("length_ft") is not None else None),
            "net_pressure_psf": (number(item["net_pressure_psf"], f"{label}.net_pressure_psf", allow_zero=True)
                                 if item.get("net_pressure_psf") is not None else None),
            "evidence": text(item["evidence"], f"{label}.evidence"),
        }
    known = list(footings.values())
    known_geometry = [footing for footing in known if footing["id"] not in missing_geometry_fields]
    for i, a in enumerate(known_geometry):
        for b in known_geometry[i + 1:]:
            if (
                abs(a["center_x_ft"] - b["center_x_ft"]) < (a["width_ft"] + b["width_ft"]) / 2
                and abs(a["center_y_ft"] - b["center_y_ft"]) < (a["length_ft"] + b["length_ft"]) / 2
            ):
                raise InputError(f"footing rectangles {a['id']!r} and {b['id']!r} overlap")

    raw_points = sequence(data["points"], "points")
    if not 1 <= len(raw_points) <= 100:
        raise InputError("points must contain 1 to 100 entries")
    missing = [ident for ident in ids if ident not in footings]
    missing_pressures = [ident for ident in ids if ident in footings and footings[ident]["net_pressure_psf"] is None]
    missing_geometry_ids = [ident for ident in ids if ident in missing_geometry_fields]
    missing_reasons = (
        (["footings"] if missing else []) +
        (["pressures"] if missing_pressures else []) +
        (["geometry"] if missing_geometry_ids else [])
    )
    points: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, raw in enumerate(raw_points):
        label = f"points[{i}]"
        item = mapping(raw, label)
        fields = {"id", "x_ft", "y_ft", "depth_below_base_ft", "evidence"}
        check_keys(item, fields, fields, label)
        ident = text(item["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates an evaluation point")
        seen.add(ident)
        point = {
            "id": ident,
            "x_ft": signed_number(item["x_ft"], f"{label}.x_ft"),
            "y_ft": signed_number(item["y_ft"], f"{label}.y_ft"),
            "depth_below_base_ft": number(item["depth_below_base_ft"], f"{label}.depth_below_base_ft"),
            "evidence": text(item["evidence"], f"{label}.evidence"),
        }
        contributions = [
            {"footing_id": ident, "stress_psf": _rectangle_stress(footings[ident], point)}
            for ident in ids if ident in footings and ident not in missing_geometry_fields
            and footings[ident]["net_pressure_psf"] is not None
        ]
        try:
            total = math.fsum(c["stress_psf"] for c in contributions)
        except OverflowError as exc:
            raise InputError(f"{label}: total stress is not finite") from exc
        if not math.isfinite(total):
            raise InputError(f"{label}: total stress is not finite")
        points.append({
            **point,
            "contributions": contributions,
            "known_contribution_subtotal_psf": total if contributions else None,
            "total_stress_psf": None if missing_reasons else total,
            "status": f"incomplete_missing_{'_and_'.join(missing_reasons)}" if missing_reasons else "calculated",
        })
    return {
        "status": "incomplete" if missing_reasons else "partial",
        "method": "Boussinesq superposition of uniformly loaded rectangles",
        "basis_evidence": basis,
        "footing_schedule_evidence": schedule_evidence,
        "load_basis": load_basis,
        "load_basis_evidence": load_evidence,
        "footings": known,
        "missing_footing_ids": missing,
        "missing_pressure_footing_ids": missing_pressures,
        "missing_geometry_footing_ids": missing_geometry_ids,
        "missing_geometry_fields": missing_geometry_fields,
        "points": points,
        "limitations": (
            "Homogeneous isotropic linear elastic half-space; uniformly loaded, "
            "axis-aligned rectangles on a common base. Totals include only declared "
            "footings, not other loads. Geometry, load basis, source records and "
            "model applicability are not verified; overlap is checked only between "
            "footings with complete geometry. No foundation approval is given."
        ),
    }
