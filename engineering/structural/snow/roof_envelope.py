"""Screen rectangular roof cells against caller-supplied rectangular drift sources."""

from __future__ import annotations

from typing import Any

from shapely.geometry import Polygon, box

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.structural.diaphragms.diaphragm import _signed_number
from engineering.structural.diaphragms.roof_cells import review_roof_cells
from engineering.structural.snow.roof_drift import calculate_roof_snow_drift


def _bounds(value: object, label: str) -> list[float]:
    values = sequence(value, label)
    if len(values) != 4:
        raise InputError(f"{label} must contain x0, y0, x1, y1")
    result = [_signed_number(v, label) for v in values]
    if result[0] >= result[2] or result[1] >= result[3]:
        raise InputError(f"{label} must have positive width and depth")
    return result


def screen_roof_snow(data: object, source: bytes) -> dict[str, Any]:
    """Screen a rectangular IFC roof against supplied obstruction and parapet faces."""
    data = mapping(data, "input")
    keys = {"roof_cells", "method", "criteria", "ground_snow_psf", "flat_roof_snow_psf",
            "snow_density_pcf", "obstructions", "parapets"}
    optional = {"ground_snow_psf", "flat_roof_snow_psf", "snow_density_pcf"}
    check_keys(data, keys - optional, keys, "input")
    missing_inputs = sorted(name for name in optional if data.get(name) is None)
    review = review_roof_cells(data["roof_cells"], source)
    outline = Polygon(review["roof_outline_ft"])
    xmin, ymin, xmax, ymax = outline.bounds
    tol = review["grid"]["contact_tolerance_ft"]
    if outline.symmetric_difference(box(xmin, ymin, xmax, ymax)).area > max(
        1e-9, tol * outline.length
    ):
        raise InputError("roof outline must be rectangular within the supplied tolerance")
    method = text(data["method"], "method")
    ground = (number(data["ground_snow_psf"], "ground_snow_psf", allow_zero=True)
              if data.get("ground_snow_psf") is not None else None)
    balanced = (number(data["flat_roof_snow_psf"], "flat_roof_snow_psf", allow_zero=True)
                if data.get("flat_roof_snow_psf") is not None else None)
    density = number(data["snow_density_pcf"], "snow_density_pcf") if data.get("snow_density_pcf") is not None else None
    obstructions = sequence(data["obstructions"], "obstructions")
    parapets = sequence(data["parapets"], "parapets")
    if not obstructions and not parapets:
        raise InputError("supply at least one obstruction or parapet")
    bands: list[dict[str, Any]] = []
    unevaluated: list[dict[str, Any]] = []
    ids: set[str] = set()

    def add_band(ident: str, evidence: str, group: str, face: str, face_type: str,
                 wind: str, fetch: float, height: float | None, span: list[float],
                 coordinate: float) -> dict[str, Any]:
        calculation = calculate_roof_snow_drift({
            "obstruction_id": ident, "evidence": evidence, "method": method,
            "criteria": data["criteria"],
            "face_type": face_type, "fetch_ft": fetch, "obstruction_height_ft": height,
            "ground_snow_psf": ground, "flat_roof_snow_psf": balanced,
            "snow_density_pcf": density,
        })
        for missing in calculation["missing_inputs"]:
            if missing.startswith("criteria.") and missing not in missing_inputs:
                missing_inputs.append(missing)
        record = {"id": ident, "group": group, "face": face, "wind_from": wind,
                  "face_type": face_type, "face_coordinate_ft": coordinate,
                  "face_span_ft": span, "calculation": calculation}
        if calculation["calculation"] != "calculated":
            unevaluated.append(record)
            return record
        width = calculation["drift_width_ft"]
        if face == "W":
            rect = [max(xmin, coordinate - width), max(ymin, span[0]),
                    min(xmax, coordinate), min(ymax, span[1])]
        elif face == "E":
            rect = [max(xmin, coordinate), max(ymin, span[0]),
                    min(xmax, coordinate + width), min(ymax, span[1])]
        elif face == "S":
            rect = [max(xmin, span[0]), max(ymin, coordinate - width),
                    min(xmax, span[1]), min(ymax, coordinate)]
        else:
            rect = [max(xmin, span[0]), max(ymin, coordinate),
                    min(xmax, span[1]), min(ymax, coordinate + width)]
        record["clipped_band_bounds_ft"] = rect
        bands.append(record)
        return record

    def common(item: object, label: str, fields: set[str]) -> tuple[Any, str, str, str, float | None]:
        entry = mapping(item, label)
        check_keys(entry, fields - {"height_ft"}, fields, label)
        ident = text(entry["id"], f"{label}.id")
        if ident in ids:
            raise InputError(f"duplicate source id {ident!r}")
        ids.add(ident)
        if entry.get("height_ft") is None:
            missing_inputs.append(f"{label}.height_ft")
        return (entry, ident, text(entry["evidence"], f"{label}.evidence"),
                text(entry["group"], f"{label}.group"),
                number(entry["height_ft"], f"{label}.height_ft") if entry.get("height_ft") is not None else None)

    for i, item in enumerate(obstructions):
        entry, ident, evidence, group, height = common(
            item, f"obstructions[{i}]", {"id", "evidence", "group", "height_ft", "bounds_ft"})
        x0, y0, x1, y1 = _bounds(entry["bounds_ft"], f"obstructions[{i}].bounds_ft")
        if x0 < xmin - tol or y0 < ymin - tol or x1 > xmax + tol or y1 > ymax + tol:
            raise InputError(f"obstructions[{i}] extends beyond roof bounds")
        for face, opposite, coordinate, span, fetch, length in (
            ("W", "E", x0, [y0, y1], max(0.0, x0 - xmin), x1 - x0),
            ("E", "W", x1, [y0, y1], max(0.0, xmax - x1), x1 - x0),
            ("S", "N", y0, [x0, x1], max(0.0, y0 - ymin), y1 - y0),
            ("N", "S", y1, [x0, x1], max(0.0, ymax - y1), y1 - y0),
        ):
            add_band(ident, evidence, group, face, "windward", face, fetch, height, span, coordinate)
            add_band(ident, evidence, group, face, "sheltered", opposite, length, height, span, coordinate)

    for i, item in enumerate(parapets):
        entry, ident, evidence, group, height = common(
            item, f"parapets[{i}]", {"id", "evidence", "group", "height_ft", "side", "inside_face_ft"})
        side = text(entry["side"], f"parapets[{i}].side")
        coordinate = _signed_number(entry["inside_face_ft"], f"parapets[{i}].inside_face_ft")
        if side not in {"W", "E", "S", "N"}:
            raise InputError(f"parapets[{i}].side must be W, E, S or N")
        axis_min, axis_max = (xmin, xmax) if side in {"W", "E"} else (ymin, ymax)
        if not axis_min <= coordinate <= axis_max:
            raise InputError(f"parapets[{i}].inside_face_ft must lie within the roof")
        inward = {"W": "E", "E": "W", "S": "N", "N": "S"}[side]
        span = [ymin, ymax] if side in {"W", "E"} else [xmin, xmax]
        record = add_band(ident, evidence, group, inward, "parapet", inward,
                          axis_max - axis_min, height, span, coordinate)
        record["parapet_side"] = side

    cells = []
    for cell in review["cells"]:
        result = {key: cell[key] for key in ("grid", "bounds_ft", "classification")}
        if cell["classification"] != "opening_excluded":
            x0, y0, x1, y1 = cell["bounds_ft"]
            maxima: dict[str, dict[str, Any]] = {}
            for band in bands:
                bx0, by0, bx1, by1 = band["clipped_band_bounds_ft"]
                calc = band["calculation"]
                width = calc["drift_width_ft"]
                if width <= 0 or bx0 > bx1 or by0 > by1 or x1 < bx0 or x0 > bx1 or y1 < by0 or y0 > by1:
                    continue
                coord, face = band["face_coordinate_ft"], band["face"]
                distance = (max(0.0, coord - x1) if face == "W" else
                            max(0.0, x0 - coord) if face == "E" else
                            max(0.0, coord - y1) if face == "S" else max(0.0, y0 - coord))
                surcharge = max(0.0, calc["peak_surcharge_psf"] * (1 - distance / width))
                group = band["group"]
                if surcharge > maxima.get(group, {}).get("peak_surcharge_psf", 0):
                    maxima[group] = {"peak_surcharge_psf": surcharge, "id": band["id"],
                                     "face": band.get("parapet_side", face),
                                     "face_type": band["face_type"], "wind_from": band["wind_from"]}
            governing = max(maxima.values(), key=lambda item: item["peak_surcharge_psf"], default=None)
            evaluated_surcharge = governing["peak_surcharge_psf"] if governing else 0.0
            result.update({
                "envelope_status": "incomplete_unevaluated_faces" if unevaluated else "evaluated_supplied_faces",
                "evaluated_group_maxima": maxima,
                "evaluated_surcharge_lower_bound_psf": evaluated_surcharge,
                "evaluated_balanced_plus_surcharge_lower_bound_psf": (
                    balanced + evaluated_surcharge if balanced is not None else None),
                "group_maxima": None if unevaluated else maxima,
                "governing_surcharge_psf": None if unevaluated else evaluated_surcharge,
                "balanced_plus_surcharge_psf": (balanced + evaluated_surcharge
                                                 if not unevaluated and balanced is not None else None),
            })
        cells.append(result)
    return {
        "status": "partial", "missing_inputs": sorted(missing_inputs),
        "envelope_status": "incomplete_unevaluated_faces" if unevaluated else "evaluated_supplied_faces",
        "source": review["source"], "roof_outline_ft": review["roof_outline_ft"],
        "grid": review["grid"], "cell_counts": review["counts"], "method": method,
        "criteria": data["criteria"],
        "ground_snow_psf": ground, "flat_roof_snow_psf": balanced, "snow_density_pcf": density,
        "bands": bands, "unevaluated_faces": unevaluated, "cells": cells,
        "limitations": (
            "Caller supplies all rectangular obstruction bounds, heights, parapet inside faces, "
            "groups and evidence; IFC obstruction geometry and completeness are not verified. "
            "Only a rectangular roof and straight full-span parapets are supported. Windward "
            "fetch uses the roof edge, sheltered fetch uses obstruction length; intervening "
            "objects and openings do not modify fetch. Bands stop at face ends, are clipped to "
            "the roof bounding rectangle, and can overlap other obstructions. Each cell takes "
            "the maximum triangular surcharge from supplied bands, not their sum; closed-boundary "
            "contact may conservatively assign a peak to an adjacent cell. Opening contacts are "
            "conservatively excluded; perimeter cells and unevaluated faces require review. "
            "Any unevaluated face makes the envelope incomplete for every cell because its "
            "extent is unknown; evaluated-band values are lower bounds within the supplied model. "
            "Does not establish all sources, validate IFC schema, design zones, check deck "
            "or connections, load combinations, or establish compliance."
        ),
    }
