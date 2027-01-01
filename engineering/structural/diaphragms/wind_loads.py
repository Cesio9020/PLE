"""Transfer sourced wind-patch pressures to a diaphragm's perimeter nodes."""

from __future__ import annotations

import csv
import hashlib
import math
from io import StringIO
from typing import Any

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _integer, _mapping, _nonempty_text, _positive_number, _sequence,
)
from engineering.structural.diaphragms.diaphragm import _signed_number
from engineering.structural.diaphragms.semirigid_diaphragm import _grid_point
from engineering.structural.wind.velocity_pressure import _velocity_pressure


def _csv_number(value: str, label: str) -> float:
    try:
        number = float(value)
    except (ValueError, OverflowError) as exc:
        raise InputError(f"{label} must be a finite number") from exc
    return _signed_number(number, label)


def _coefficient_table(content: bytes) -> dict[tuple[str, int], float]:
    try:
        source = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("coefficient CSV must be UTF-8") from exc
    reader = csv.DictReader(StringIO(source, newline=""), strict=True)
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise InputError("coefficient CSV requires unique headers")
    if not {"patch_id", "azimuth_deg", "cp"} <= set(reader.fieldnames):
        raise InputError("coefficient CSV must contain patch_id, azimuth_deg and cp")
    result = {}
    try:
        for index, row in enumerate(reader, 2):
            if None in row or any(value is None for value in row.values()):
                raise InputError(f"coefficient CSV record {index} has an incorrect number of fields")
            ident = _nonempty_text(row["patch_id"], f"coefficient CSV row {index}.patch_id")
            az = _csv_number(row["azimuth_deg"], f"coefficient CSV row {index}.azimuth_deg")
            if not az.is_integer() or not 0 <= az < 360:
                raise InputError(f"coefficient CSV row {index} has an invalid azimuth")
            key = (ident, int(az))
            if key in result:
                raise InputError(f"duplicate coefficient for {ident!r} at {int(az)} degrees")
            result[key] = _csv_number(row["cp"], f"coefficient CSV row {index}.cp")
    except csv.Error as exc:
        raise InputError(f"coefficient CSV could not be parsed: {exc}") from exc
    return result


def calculate_wind_nodal_loads(data: object, coefficient_bytes: bytes) -> dict[str, Any]:
    """Calculate signed patch roof reactions and consistent boundary nodal forces."""
    data = _mapping(data, "input")
    keys = {"evidence", "coefficient_path", "velocity", "deck_height_ft", "bands",
            "walls", "panels", "cases", "mesh"}
    _check_keys(data, keys, keys, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    path = _nonempty_text(data["coefficient_path"], "coefficient_path")
    if not isinstance(coefficient_bytes, bytes):
        raise InputError("coefficient CSV bytes were not supplied")
    coefficients = _coefficient_table(coefficient_bytes)
    velocity = _mapping(data["velocity"], "velocity")
    velocity_keys = {"wind_speed_mph", "kzt", "kd", "ground_elevation_ft", "mean_roof_height_ft",
                     "pressure_constant", "kz_coefficient", "kz_reference_height_ft",
                     "kz_exponent", "minimum_height_ft", "elevation_coefficient", "evidence"}
    _check_keys(velocity, velocity_keys, velocity_keys, "velocity")
    velocity_evidence = _nonempty_text(velocity["evidence"], "velocity.evidence")
    values = {key: _positive_number(velocity[key], f"velocity.{key}", allow_zero=key in {"ground_elevation_ft", "elevation_coefficient"})
              for key in velocity_keys - {"evidence"}}
    deck = _positive_number(data["deck_height_ft"], "deck_height_ft")
    mesh = _mapping(data["mesh"], "mesh")
    _check_keys(mesh, {"mesh_size_ft", "cells"}, {"mesh_size_ft", "cells"}, "mesh")
    h = _positive_number(mesh["mesh_size_ft"], "mesh.mesh_size_ft")
    raw_cells = _sequence(mesh["cells"], "mesh.cells")
    if not 0 < len(raw_cells) <= 20000:
        raise InputError("mesh.cells must contain 1 to 20000 cells")
    edges: dict[tuple[tuple[int, int], tuple[int, int]], int] = {}
    seen_cells = set()
    for k, item in enumerate(raw_cells):
        if isinstance(item, dict):
            item = _mapping(item, f"mesh.cells[{k}]")
            _check_keys(item, {"grid", "g_prime_kip_per_in"}, {"grid", "g_prime_kip_per_in"}, f"mesh.cells[{k}]")
            _positive_number(item["g_prime_kip_per_in"], f"mesh.cells[{k}].g_prime_kip_per_in")
            item = item["grid"]
        i, j = point = _grid_point(item, f"mesh.cells[{k}]")
        if i > 10000000 or j > 10000000:
            raise InputError("mesh grid indices exceed the supported range")
        if point in seen_cells:
            raise InputError(f"duplicate mesh cell {point}")
        seen_cells.add(point)
        corners = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            edge = tuple(sorted((a, b)))
            edges[edge] = edges.get(edge, 0) + 1
    boundary_edges = {edge for edge, count in edges.items() if count == 1}

    bands = []
    band_ids = set()
    for k, raw in enumerate(_sequence(data["bands"], "bands")):
        label = f"bands[{k}]"
        row = _mapping(raw, label)
        _check_keys(row, {"id", "bottom_ft", "top_ft"}, {"id", "bottom_ft", "top_ft"}, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        if ident in band_ids or ident == "P":
            raise InputError(f"{label} has a duplicate or reserved band id")
        band_ids.add(ident)
        lo = _positive_number(row["bottom_ft"], f"{label}.bottom_ft", allow_zero=True)
        hi = _positive_number(row["top_ft"], f"{label}.top_ft")
        if lo >= hi:
            raise InputError(f"{label} must have increasing elevations")
        bands.append({"id": ident, "bottom": lo, "top": hi})
    bands.sort(key=lambda band: band["bottom"])
    if not bands or bands[0]["bottom"] != 0 or bands[-1]["top"] != deck or any(
        a["top"] != b["bottom"] for a, b in zip(bands, bands[1:])
    ):
        raise InputError("wall bands must exactly and continuously cover zero to deck height")

    walls = {}
    for k, raw in enumerate(_sequence(data["walls"], "walls")):
        label = f"walls[{k}]"
        row = _mapping(raw, label)
        _check_keys(row, {"id", "axis", "fixed_ft", "start_ft", "end_ft", "inward_sign", "evidence"},
                    {"id", "axis", "fixed_ft", "start_ft", "end_ft", "inward_sign", "evidence"}, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        if ident in walls:
            raise InputError(f"duplicate wall id {ident!r}")
        axis = _nonempty_text(row["axis"], f"{label}.axis")
        if axis not in ("x", "y"):
            raise InputError(f"{label}.axis must be x or y")
        fixed = _positive_number(row["fixed_ft"], f"{label}.fixed_ft", allow_zero=True)
        start = _positive_number(row["start_ft"], f"{label}.start_ft", allow_zero=True)
        end = _positive_number(row["end_ft"], f"{label}.end_ft")
        sign = _integer(row["inward_sign"], f"{label}.inward_sign")
        if start >= end or sign not in (-1, 1):
            raise InputError(f"{label} requires increasing extents and inward_sign of -1 or 1")
        walls[ident] = {"axis": axis, "fixed": fixed, "start": start, "end": end, "sign": sign,
                        "evidence": _nonempty_text(row["evidence"], f"{label}.evidence")}
    if not walls:
        raise InputError("walls must not be empty")

    panels = []
    panel_ids = set()
    for k, raw in enumerate(_sequence(data["panels"], "panels")):
        label = f"panels[{k}]"
        row = _mapping(raw, label)
        _check_keys(row, {"id", "wall_id", "start_ft", "end_ft", "top_ft", "evidence"},
                    {"id", "wall_id", "start_ft", "end_ft", "top_ft", "evidence"}, label)
        ident = _nonempty_text(row["id"], f"{label}.id")
        wall_id = _nonempty_text(row["wall_id"], f"{label}.wall_id")
        if ident in panel_ids or wall_id not in walls:
            raise InputError(f"{label} has a duplicate panel id or unknown wall")
        panel_ids.add(ident)
        wall = walls[wall_id]
        start = _positive_number(row["start_ft"], f"{label}.start_ft", allow_zero=True)
        end = _positive_number(row["end_ft"], f"{label}.end_ft")
        top = _positive_number(row["top_ft"], f"{label}.top_ft")
        if not wall["start"] <= start < end <= wall["end"] or top < deck:
            raise InputError(f"{label} must lie within the wall and extend at least to the deck")
        panels.append({"id": ident, "wall_id": wall_id, "start": start, "end": end, "top": top,
                       "evidence": _nonempty_text(row["evidence"], f"{label}.evidence")})
    if not panels:
        raise InputError("panels must not be empty")
    for wall_id in walls:
        spans = sorted((p["start"], p["end"]) for p in panels if p["wall_id"] == wall_id)
        if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
            raise InputError(f"panels overlap on wall {wall_id!r}")

    def pressure(height: float) -> float:
        return _velocity_pressure(values, height)

    roof_pressure = pressure(values["mean_roof_height_ft"])
    reports = []
    case_ids = set()
    for k, raw in enumerate(_sequence(data["cases"], "cases")):
        label = f"cases[{k}]"
        row = _mapping(raw, label)
        case_keys = {"name", "azimuth_deg", "wind_factor", "case_factor", "evidence"}
        _check_keys(row, case_keys, case_keys | {"torsion"}, label)
        name = _nonempty_text(row["name"], f"{label}.name")
        azimuth = _integer(row["azimuth_deg"], f"{label}.azimuth_deg")
        if name in case_ids or not 0 <= azimuth < 360:
            raise InputError(f"{label} has duplicate name or invalid azimuth")
        case_ids.add(name)
        wind_factor = _positive_number(row["wind_factor"], f"{label}.wind_factor")
        case_factor = _positive_number(row["case_factor"], f"{label}.case_factor")
        case_evidence = _nonempty_text(row["evidence"], f"{label}.evidence")
        nodal: dict[tuple[int, int], list[float]] = {}
        patch_results = []
        panel_results = []
        for panel in panels:
            width = panel["end"] - panel["start"]
            parts = [(b["id"], b["bottom"], b["top"], roof_pressure) for b in bands]
            if panel["top"] > deck:
                parts.append(("P", deck, panel["top"], pressure(panel["top"])))
            roof_per_ft = 0.0
            for band, lower, upper, q in parts:
                patch_id = f"{panel['id']}-{band}"
                key = (patch_id, azimuth)
                if key not in coefficients:
                    raise InputError(f"missing coefficient for {patch_id!r} at {azimuth} degrees")
                cp = coefficients[key]
                p = q * cp
                centroid = (lower + upper) / 2
                intensity = p * (upper - lower)
                roof_line = intensity * centroid / deck
                base_line = intensity - roof_line
                factor = wind_factor * case_factor
                roof_force = roof_line * width * factor
                base_force = base_line * width * factor
                if not all(math.isfinite(v) for v in (p, intensity, roof_line, base_line, factor, roof_force, base_force)):
                    raise InputError(f"{patch_id} result exceeds the supported numeric range")
                roof_per_ft += roof_line * factor
                patch_results.append({"patch_id": patch_id, "panel_id": panel["id"], "wall_id": panel["wall_id"],
                                      "coefficient": cp, "velocity_pressure_psf": q, "pressure_psf": p,
                                      "roof_force_lb": roof_force, "base_force_lb": base_force})
            wall = walls[panel["wall_id"]]
            grid_position = wall["fixed"] / h
            if not math.isfinite(grid_position) or grid_position > 10000000:
                raise InputError(f"wall {panel['wall_id']!r} is outside the supported grid range")
            fixed_index = round(grid_position)
            if not math.isclose(fixed_index * h, wall["fixed"], rel_tol=0, abs_tol=1e-7):
                raise InputError(f"wall {panel['wall_id']!r} is not aligned with the mesh")
            covered = 0.0
            for a, b in boundary_edges:
                if wall["axis"] == "x" and a[1] == b[1] == fixed_index:
                    t0, t1 = a[0] * h, b[0] * h
                elif wall["axis"] == "y" and a[0] == b[0] == fixed_index:
                    t0, t1 = a[1] * h, b[1] * h
                else:
                    continue
                left, right = max(t0, panel["start"]), min(t1, panel["end"])
                if right <= left:
                    continue
                covered += right - left
                right_weight = ((right - t0) ** 2 - (left - t0) ** 2) / (2 * h)
                left_weight = right - left - right_weight
                axis = 1 if wall["axis"] == "x" else 0
                for point, weight in ((a, left_weight), (b, right_weight)):
                    nodal.setdefault(point, [0.0, 0.0])[axis] += roof_per_ft * weight * wall["sign"] / 1000
            if not math.isclose(covered, width, rel_tol=0, abs_tol=1e-6):
                raise InputError(f"mesh boundary does not fully cover panel {panel['id']!r}")
            panel_results.append({"panel_id": panel["id"], "wall_id": panel["wall_id"],
                                  "roof_line_load_plf": roof_per_ft,
                                  "evidence": panel["evidence"]})
        if not all(math.isfinite(v) for values_at_node in nodal.values() for v in values_at_node):
            raise InputError(f"{label} nodal forces exceed the supported numeric range")
        torsion_report = None
        if "torsion" in row:
            torsion = _mapping(row["torsion"], f"{label}.torsion")
            tkeys = {"wind_axis", "eccentricity_fraction", "perpendicular_width_ft", "evidence"}
            _check_keys(torsion, tkeys, tkeys, f"{label}.torsion")
            axis = _nonempty_text(torsion["wind_axis"], f"{label}.torsion.wind_axis")
            if axis not in ("x", "y"):
                raise InputError(f"{label}.torsion.wind_axis must be x or y")
            fraction = _signed_number(torsion["eccentricity_fraction"], f"{label}.torsion.eccentricity_fraction")
            width = _positive_number(torsion["perpendicular_width_ft"], f"{label}.torsion.perpendicular_width_ft")
            torsion_evidence = _nonempty_text(torsion["evidence"], f"{label}.torsion.evidence")
            resultant = math.fsum(value[0 if axis == "x" else 1] for value in nodal.values())
            moment = fraction * width * abs(resultant)
            node_weights: dict[tuple[int, int], float] = {}
            for i, j in seen_cells:
                for point in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)):
                    node_weights[point] = node_weights.get(point, 0) + 1
            weight = math.fsum(node_weights.values())
            cx = math.fsum(point[0] * h * w for point, w in node_weights.items()) / weight
            cy = math.fsum(point[1] * h * w for point, w in node_weights.items()) / weight
            try:
                polar = math.fsum(w * ((point[0] * h - cx) ** 2 + (point[1] * h - cy) ** 2)
                                  for point, w in node_weights.items())
            except OverflowError as exc:
                raise InputError(f"{label}.torsion is outside the supported numeric range") from exc
            if not all(math.isfinite(v) for v in (moment, cx, cy, polar)) or polar <= 0:
                raise InputError(f"{label}.torsion is outside the supported numeric range")
            for point, w in node_weights.items():
                x, y = point[0] * h - cx, point[1] * h - cy
                nodal.setdefault(point, [0.0, 0.0])[0] -= moment * w * y / polar
                nodal[point][1] += moment * w * x / polar
            torsion_report = {"evidence": torsion_evidence, "wind_axis": axis,
                              "factored_resultant_kips": resultant, "moment_kip_ft": moment,
                              "mesh_area_centroid_ft": [cx, cy]}
        if not all(math.isfinite(v) for values_at_node in nodal.values() for v in values_at_node):
            raise InputError(f"{label} nodal forces exceed the supported numeric range")
        reports.append({"name": name, "azimuth_deg": azimuth, "evidence": case_evidence,
                        "wind_factor": wind_factor, "case_factor": case_factor,
                        "torsion": torsion_report,
                        "patches": patch_results, "panels": panel_results,
                        "nodal_loads": [{"node": point, "x_kips": values[0], "y_kips": values[1]}
                                        for point, values in sorted(nodal.items())]})
    if not reports:
        raise InputError("cases must not be empty")

    # Aerodynamic co-oriented wall drag-sign consistency check:
    # Under external windward pressure (+Cp) and leeward suction (-Cp), all exterior walls sharing a normal
    # axis contribute force in the same downwind direction. If one wall's signed force strongly opposes the
    # combined force of the other co-oriented walls across cases, its inward_sign likely contradicts the CSV/model normal.
    wall_opposing_cases: dict[str, list[str]] = {}
    wall_supporting_cases: dict[str, int] = {wid: 0 for wid in walls}
    for rep in reports:
        by_wall_force: dict[str, float] = {wid: 0.0 for wid in walls}
        by_wall_abs_cp: dict[str, list[float]] = {wid: [] for wid in walls}
        for p_item in rep["patches"]:
            wid = p_item["wall_id"]
            by_wall_force[wid] += (p_item["roof_force_lb"] / 1000.0) * walls[wid]["sign"]
            by_wall_abs_cp[wid].append(abs(p_item["coefficient"]))
        for wall_axis in ("x", "y"):
            axis_wids = [wid for wid, winfo in walls.items() if winfo["axis"] == wall_axis]
            if len(axis_wids) < 2:
                continue
            total_axis_force = sum(by_wall_force[wid] for wid in axis_wids)
            for wid in axis_wids:
                fw = by_wall_force[wid]
                others = total_axis_force - fw
                mean_abs_cp = (sum(by_wall_abs_cp[wid]) / len(by_wall_abs_cp[wid])) if by_wall_abs_cp[wid] else 0.0
                if mean_abs_cp < 0.20 or abs(fw) < 0.25 or abs(others) < 1.0:
                    continue
                if fw * others < 0 and abs(fw) >= 0.05 * abs(others):
                    force_dir = "Y" if wall_axis == "x" else "X"
                    wall_opposing_cases.setdefault(wid, []).append(
                        f"{rep['name']} (az={rep['azimuth_deg']} deg: {wid} F_{force_dir}={fw:+.2f} kips vs other walls={others:+.2f} kips)"
                    )
                elif fw * others > 0:
                    wall_supporting_cases[wid] += 1

    sign_warnings: list[str] = []
    for wid, bad_cases in sorted(wall_opposing_cases.items()):
        if len(bad_cases) >= max(1, wall_supporting_cases.get(wid, 0)):
            sign_warnings.append(
                f"Wall {wid!r} (inward_sign={walls[wid]['sign']:+d}) produces roof wind force opposing the net "
                f"downwind force of the other {walls[wid]['axis']}-aligned walls in {len(bad_cases)} case(s): "
                f"{'; '.join(bad_cases[:4])}. Verify that inward_sign for {wid!r} matches the Cp sign/normal "
                "convention in the wind study CSV and structural criteria (especially on re-entrant or courtyard walls)."
            )

    out: dict[str, Any] = {
            "status": "partial", "evidence": evidence, "velocity_evidence": velocity_evidence,
            "coefficient_source": {"path": path, "sha256": hashlib.sha256(coefficient_bytes).hexdigest()},
            "roof_velocity_pressure_psf": roof_pressure,
            **({"sign_warnings": sign_warnings} if sign_warnings else {}),
            "load_cases": reports,
            "limitations": "Applies supplied wind coefficients, pressure parameters, wall bands, panel geometry, "
                           "normals and factors; their authenticity, applicability and completeness are not verified. "
                           "Torsion is generated only when explicitly supplied. No internal pressure, "
                           "out-of-plane design, capacity checks or "
                           "overall code compliance. Only supplied panels are included; not an approval."}
    return out
