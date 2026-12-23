"""PCB-01 rectangular-room photometric calculations using Type C LM-63 data."""

from __future__ import annotations

from bisect import bisect_right
from hashlib import sha256
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise InputError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise InputError(f"{label} must be a finite number")
    return result


def _ies(source: bytes) -> dict[str, Any]:
    try:
        raw = source.decode("ascii")
    except UnicodeDecodeError as exc:
        raise InputError("photometric file must be ASCII LM-63") from exc
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "IESNA:LM-63-2002":
        raise InputError("photometric file must use LM-63-2002")
    tilts = [i for i, line in enumerate(lines) if line.strip().upper().startswith("TILT=")]
    if len(tilts) != 1 or lines[tilts[0]].strip().upper() != "TILT=NONE":
        raise InputError("only one TILT=NONE photometric file is supported")
    try:
        values = [float(value) for value in " ".join(lines[tilts[0] + 1:]).split()]
    except ValueError as exc:
        raise InputError("photometric data contain a nonnumeric value") from exc
    if len(values) < 13 or not all(math.isfinite(value) for value in values):
        raise InputError("photometric header is incomplete or nonfinite")
    count_v, count_h = values[3:5]
    if count_v != 19 or count_h != int(count_h) or not 1 <= count_h <= 100:
        raise InputError("photometric file must have 19 vertical angles and at least one horizontal plane")
    if values[5] != 1 or values[2] <= 0:
        raise InputError("only Type C data with a positive candela multiplier are supported")
    if values[10] != 1 or values[11] != 1:
        raise InputError("non-unit ballast factors require independent photometric review")
    nh = int(count_h)
    expected = 13 + 19 + nh + nh * 19
    if len(values) != expected:
        raise InputError(f"photometric numeric data have {len(values)} values; expected {expected}")
    vertical = values[13:32]
    if any(not math.isclose(value, index * 5, abs_tol=1e-8) for index, value in enumerate(vertical)):
        raise InputError("vertical angles must run from 0 to 90 degrees in 5-degree steps")
    horizontal = values[32:32 + nh]
    if horizontal[0] != 0 or (nh > 1 and horizontal[-1] != 90) or any(
            a >= b for a, b in zip(horizontal, horizontal[1:])):
        raise InputError("horizontal planes must be one plane at 0 or span 0 to 90 degrees")
    candelas = values[32 + nh:]
    if any(value < 0 for value in candelas):
        raise InputError("candela values must be non-negative")
    multiplier = values[2]
    table = [[candelas[h * 19 + v] * multiplier for v in range(19)] for h in range(nh)]
    if nh == 1:
        means = table[0]
    else:
        means = [sum((table[h][v] + table[h + 1][v]) / 2 * (horizontal[h + 1] - horizontal[h])
                     for h in range(nh - 1)) / (horizontal[-1] - horizontal[0]) for v in range(19)]
    flux = sum(2 * math.pi * (math.cos(math.radians(vertical[v])) - math.cos(math.radians(vertical[v + 1])))
               * (means[v] + means[v + 1]) / 2 for v in range(18))
    return {"horizontal": horizontal, "table": table, "flux_lumens": flux,
            "input_watts_in_ies": values[12]}


def _intensity(photometry: dict[str, Any], theta: float, phi: float) -> float:
    if theta >= 90:
        return 0.0
    horizontal = photometry["horizontal"]
    table = photometry["table"]
    phi = abs(phi) % 180
    if phi > 90:
        phi = 180 - phi
    vertical_index = min(int(theta // 5), 17)
    vf = (theta - 5 * vertical_index) / 5

    def at_plane(index: int) -> float:
        row = table[index]
        return row[vertical_index] * (1 - vf) + row[vertical_index + 1] * vf

    if len(horizontal) == 1:
        return at_plane(0)
    index = min(bisect_right(horizontal, phi) - 1, len(horizontal) - 2)
    fraction = (phi - horizontal[index]) / (horizontal[index + 1] - horizontal[index])
    return at_plane(index) * (1 - fraction) + at_plane(index + 1) * fraction


def calculate_photometric_room(data: object, source: bytes) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"photometric_path", "photometric_evidence", "basis_evidence", "room_id", "room_evidence",
            "origin_ft", "width_ft", "depth_ft", "ceiling_height_ft", "mounting_height_ft",
            "reflectances", "light_loss_factor", "input_watts", "watts_evidence", "layout"}
    check_keys(data, keys - {"input_watts", "watts_evidence"}, keys, "input")
    path = text(data["photometric_path"], "photometric_path")
    evidence = text(data["photometric_evidence"], "photometric_evidence")
    basis = text(data["basis_evidence"], "basis_evidence")
    room_id = text(data["room_id"], "room_id")
    room_evidence = text(data["room_evidence"], "room_evidence")
    origin = sequence(data["origin_ft"], "origin_ft")
    if len(origin) != 2:
        raise InputError("origin_ft must contain X and Y")
    ox, oy = (_finite(origin[0], "origin_ft[0]"), _finite(origin[1], "origin_ft[1]"))
    width = number(data["width_ft"], "width_ft")
    depth = number(data["depth_ft"], "depth_ft")
    ceiling = number(data["ceiling_height_ft"], "ceiling_height_ft")
    mounting = number(data["mounting_height_ft"], "mounting_height_ft")
    if mounting <= 2.5 or mounting > ceiling + 1e-8:
        raise InputError("mounting height must exceed the work plane and not exceed the ceiling height")
    loss = number(data["light_loss_factor"], "light_loss_factor")
    if loss > 1:
        raise InputError("light_loss_factor cannot exceed 1")
    watts = number(data["input_watts"], "input_watts", allow_zero=True) if data.get("input_watts") is not None else None
    watts_evidence = text(data["watts_evidence"], "watts_evidence") if data.get("watts_evidence") is not None else None
    missing_inputs = (["input_watts"] if watts is None else
                      ["watts_evidence"] if watts_evidence is None else [])
    reflectance = mapping(data["reflectances"], "reflectances")
    reflectance_keys = {"ceiling", "wall", "floor", "evidence"}
    check_keys(reflectance, reflectance_keys, reflectance_keys, "reflectances")
    rho = {key: number(reflectance[key], f"reflectances.{key}", allow_zero=True)
           for key in ("ceiling", "wall", "floor")}
    if any(value >= 1 for value in rho.values()):
        raise InputError("reflectances must be less than 1")
    reflectance_evidence = text(reflectance["evidence"], "reflectances.evidence")
    layout = mapping(data["layout"], "layout")
    mode = text(layout.get("mode"), "layout.mode")
    if mode == "model":
        check_keys(layout, {"mode", "positions_ft", "evidence"}, {"mode", "positions_ft", "evidence"}, "layout")
        positions = []
        for index, raw in enumerate(sequence(layout["positions_ft"], "layout.positions_ft")):
            point = sequence(raw, f"layout.positions_ft[{index}]")
            if len(point) != 2:
                raise InputError("each fixture position must contain X and Y")
            x, y = _finite(point[0], "fixture X"), _finite(point[1], "fixture Y")
            if not (ox <= x <= ox + width and oy <= y <= oy + depth):
                raise InputError("fixture position is outside the rectangular room")
            positions.append((x, y))
        if not positions:
            raise InputError("layout.positions_ft must not be empty")
    elif mode == "revised":
        check_keys(layout, {"mode", "quantity", "evidence"}, {"mode", "quantity", "evidence"}, "layout")
        quantity = layout["quantity"]
        if type(quantity) is not int or not 1 <= quantity <= 10000:
            raise InputError("layout.quantity must be an integer from 1 to 10000")
        columns = min(quantity, max(1, math.floor(math.sqrt(quantity * width / depth) + 0.5)))
        rows = math.ceil(quantity / columns)
        positions = [(ox + width * (index % columns + 0.5) / columns,
                      oy + depth * (index // columns + 0.5) / rows) for index in range(quantity)]
    else:
        raise InputError("layout.mode must be model or revised")
    layout_evidence = text(layout["evidence"], "layout.evidence")
    nx = max(1, math.floor(width - 1 + 1e-9) + 1)
    ny = max(1, math.floor(depth - 1 + 1e-9) + 1)
    if nx * ny * len(positions) > 5_000_000:
        raise InputError("grid and fixture count exceed the local calculation limit")
    photometry = _ies(source)
    height = mounting - 2.5
    direct = []
    for iy in range(ny):
        y = oy + 0.5 + iy
        for ix in range(nx):
            x = ox + 0.5 + ix
            value = 0.0
            for lx, ly in positions:
                dx, dy = x - lx, y - ly
                distance = math.sqrt(dx * dx + dy * dy + height * height)
                theta = math.degrees(math.atan2(math.hypot(dx, dy), height))
                phi = math.degrees(math.atan2(abs(dy), abs(dx)))
                value += _intensity(photometry, theta, phi) * height / distance ** 3
            direct.append(value * loss)
    average_direct = math.fsum(direct) / len(direct)
    floor_area = width * depth
    wall_area = 2 * ceiling * (width + depth)
    surface_area = 2 * floor_area + wall_area
    weighted_rho = (rho["ceiling"] * floor_area + rho["floor"] * floor_area + rho["wall"] * wall_area) / surface_area
    flux = photometry["flux_lumens"] * len(positions)
    indirect = weighted_rho / (1 - weighted_rho) * max(0.0, flux * loss - average_direct * floor_area) / surface_area
    average = average_direct + indirect
    minimum = min(direct) + indirect
    uniformity = average / minimum if minimum > 0 else None
    ies_watts = photometry["input_watts_in_ies"]
    watts_comparison = ("not_evaluated_missing_input" if watts is None else
                        "not_evaluated_missing_evidence" if watts_evidence is None else
                        "not_reported" if ies_watts <= 0 else
                        "matches" if math.isclose(watts, ies_watts, rel_tol=1e-6, abs_tol=1e-6)
                        else "differs")
    issues = ["minimum illuminance is zero; uniformity is undefined"] if uniformity is None else []
    if watts_comparison != "matches":
        issues.append("declared input watts and LM-63 input watts do not establish a match; "
                      "verify that the photometry represents the specified luminaire")
    return {"status": "partial", "room_id": room_id, "room_evidence": room_evidence, "basis_evidence": basis,
            "photometric_path": path, "photometric_evidence": evidence, "sha256": sha256(source).hexdigest(),
            "watts_evidence": watts_evidence, "reflectance_evidence": reflectance_evidence,
            "layout_evidence": layout_evidence, "quantity": len(positions), "positions_ft": positions,
            "geometry": {"origin_ft": [ox, oy], "width_ft": width, "depth_ft": depth,
                         "ceiling_height_ft": ceiling, "mounting_height_ft": mounting},
            "reflectances": rho, "light_loss_factor": loss,
            "grid_points": len(direct), "floor_area_ft2": floor_area, "flux_per_luminaire_lm": photometry["flux_lumens"],
            "direct_average_fc": average_direct, "interreflected_fc": indirect,
            "avg_maintained_fc": average, "min_fc": minimum, "uniformity": uniformity,
            "input_watts_per_luminaire": watts, "input_watts_in_ies": photometry["input_watts_in_ies"],
            "photometry_watts_comparison": watts_comparison,
            "lpd_w_ft2": len(positions) * watts / floor_area if watts is not None else None,
            "missing_inputs": missing_inputs,
            "issues": issues,
            "limitations": "Implements PCB-01 for a supplied rectangular room with one luminaire type, "
            "a uniform mounting height and the model +X luminaire axis. Source selection, geometry, "
            "reflectances, fixture assignment, targets, revised quantity, layout applicability and "
            "whole-building LPD require independent verification."}


def calculate_photometric_project(data: object, sources: dict[str, bytes]) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"rooms", "inventory_evidence", "inventory_complete", "building_lpd_limit_w_ft2",
            "building_limit_evidence"}
    check_keys(data, keys - {"inventory_complete", "building_lpd_limit_w_ft2", "building_limit_evidence"},
               keys | {"additional_loads"}, "input")
    inventory_evidence = text(data["inventory_evidence"], "inventory_evidence")
    inventory = data.get("inventory_complete")
    if inventory is not None and type(inventory) is not bool:
        raise InputError("inventory_complete must be boolean or null")
    limit = (number(data["building_lpd_limit_w_ft2"], "building_lpd_limit_w_ft2")
             if data.get("building_lpd_limit_w_ft2") is not None else None)
    limit_evidence = (text(data["building_limit_evidence"], "building_limit_evidence")
                      if data.get("building_limit_evidence") is not None else None)
    missing_inputs = [key for key, value in (("inventory_complete", inventory),
                                             ("building_lpd_limit_w_ft2", limit)) if value is None]
    if limit is not None and limit_evidence is None:
        missing_inputs.append("building_limit_evidence")
    rooms = []
    seen = set()
    issues = []
    for index, raw in enumerate(sequence(data["rooms"], "rooms")):
        label = f"rooms[{index}]"
        row = mapping(raw, label)
        fields = {"calculation", "minimum_average_fc", "max_uniformity", "criteria_evidence"}
        check_keys(row, {"calculation"}, fields, label)
        calculation = mapping(row["calculation"], f"{label}.calculation")
        path = text(calculation.get("photometric_path"), f"{label}.calculation.photometric_path")
        if path not in sources:
            raise InputError(f"{label}: photometric source {path!r} was not supplied")
        room = calculate_photometric_room(calculation, sources[path])
        if room["room_id"] in seen:
            raise InputError(f"duplicate room_id {room['room_id']}")
        seen.add(room["room_id"])
        target = (number(row["minimum_average_fc"], f"{label}.minimum_average_fc")
                  if row.get("minimum_average_fc") is not None else None)
        uniformity_limit = (number(row["max_uniformity"], f"{label}.max_uniformity")
                            if row.get("max_uniformity") is not None else None)
        missing_inputs.extend(f"rooms[{room['room_id']}].{field}"
                              for field, value in (("minimum_average_fc", target),
                                                   ("max_uniformity", uniformity_limit)) if value is None)
        missing_inputs.extend(f"rooms[{room['room_id']}].calculation.{field}" for field in room["missing_inputs"])
        criteria_evidence = (text(row["criteria_evidence"], f"{label}.criteria_evidence")
                             if row.get("criteria_evidence") is not None else None)
        if criteria_evidence is None:
            missing_inputs.append(f"rooms[{room['room_id']}].criteria_evidence")
        average_ok = (room["avg_maintained_fc"] >= 0.9 * target
                      if target is not None and criteria_evidence is not None else None)
        uniformity_ok = (room["uniformity"] is not None and room["uniformity"] <= 1.1 * uniformity_limit
                         if uniformity_limit is not None and criteria_evidence is not None else None)
        room.update({"minimum_average_fc": target, "max_uniformity": uniformity_limit,
                     "criteria_evidence": criteria_evidence, "average_within_margin": average_ok,
                     "uniformity_within_margin": uniformity_ok})
        if average_ok is False or uniformity_ok is False:
            issues.append(f"{room['room_id']}: average illuminance or uniformity fails the supplied target with margin")
        issues.extend(f"{room['room_id']}: {issue}" for issue in room["issues"])
        rooms.append(room)
    if not rooms:
        raise InputError("rooms must not be empty")
    additional = []
    additional_ids = set()
    if data.get("additional_loads") is not None:
        for index, raw in enumerate(sequence(data["additional_loads"], "additional_loads")):
            label = f"additional_loads[{index}]"
            row = mapping(raw, label)
            fields = {"id", "quantity", "input_watts", "evidence"}
            check_keys(row, fields - {"input_watts"}, fields, label)
            ident = text(row["id"], f"{label}.id")
            if ident in additional_ids:
                raise InputError(f"duplicate additional load id {ident}")
            additional_ids.add(ident)
            quantity = row["quantity"]
            if type(quantity) is not int or quantity <= 0:
                raise InputError(f"{label}.quantity must be a positive integer")
            power = (number(row["input_watts"], f"{label}.input_watts", allow_zero=True)
                     if row.get("input_watts") is not None else None)
            if power is None:
                missing_inputs.append(f"additional_loads[{ident}].input_watts")
            total = quantity * power if power is not None else None
            if total is not None and not math.isfinite(total):
                raise InputError(f"{label} total wattage exceeds the supported numeric range")
            additional.append({"id": ident, "quantity": quantity, "input_watts": power,
                               "total_watts": total, "evidence": text(row["evidence"], f"{label}.evidence")})
    known_room_watts = math.fsum(room["quantity"] * room["input_watts_per_luminaire"]
                                 for room in rooms if room["input_watts_per_luminaire"] is not None)
    room_watts = known_room_watts if all(room["input_watts_per_luminaire"] is not None for room in rooms) else None
    known_additional_watts = math.fsum(row["total_watts"] for row in additional if row["total_watts"] is not None)
    additional_watts = (known_additional_watts
                        if data.get("additional_loads") is not None
                        and all(row["total_watts"] is not None for row in additional) else None)
    watts = math.fsum((room_watts, additional_watts)) if room_watts is not None and additional_watts is not None else None
    area = math.fsum(room["floor_area_ft2"] for room in rooms)
    lpd = watts / area if watts is not None else None
    if not inventory:
        issues.append("lighting inventory is not confirmed complete; whole-building comparison is inconclusive")
    if data.get("additional_loads") is None:
        issues.append("additional lighting loads have not been explicitly accounted for; whole-building comparison is inconclusive")
        missing_inputs.append("additional_loads")
    elif additional_watts is None:
        issues.append("additional lighting load wattage is missing; whole-building comparison is inconclusive")
    power_matched = all(room["photometry_watts_comparison"] == "matches" for room in rooms)
    if not power_matched:
        issues.append("luminaire power and photometry require reconciliation; whole-building comparison is inconclusive")
    complete = (inventory is True and additional_watts is not None and power_matched and
                limit is not None and limit_evidence is not None)
    if complete and lpd is not None and limit is not None and lpd > limit:
        issues.append("whole-building LPD exceeds the supplied limit")
    return {"status": "partial", "inventory_evidence": inventory_evidence,
            "inventory_complete": inventory, "building_limit_evidence": limit_evidence,
            "missing_inputs": sorted(missing_inputs),
            "room_watts": room_watts, "known_room_watts": known_room_watts, "additional_loads": additional,
            "additional_loads_accounted_for": data.get("additional_loads") is not None,
            "additional_watts": additional_watts, "known_additional_watts": known_additional_watts, "total_watts": watts,
            "total_floor_area_ft2": area, "building_lpd_w_ft2": lpd,
            "building_lpd_limit_w_ft2": limit,
            "building_lpd_comparison": ("inconclusive" if not complete or lpd is None or limit is None
                                        else "within_limit" if lpd <= limit else "exceeds_limit"),
            "rooms": rooms, "issues": issues,
            "limitations": "PCB-01 arithmetic on caller-supplied rectangular rooms, single-type fixture layouts "
            "and limits. Inventory confirmation and all inputs require independent review. This does not select "
            "minimum quantities, establish source correctness, prevent double counting of additional loads, "
            "check obstructions or approve the design."}
