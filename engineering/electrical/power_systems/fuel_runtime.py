"""General backup diesel fuel-tank usable volume (cylindrical/rectangular heel/ullage) & generator runtime checker."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

_GAL_PER_FT3 = 7.48051948


def _horiz_cyl_volume_ft3(diam_ft: float, length_ft: float, depth_ft: float, head_type: str) -> float:
    """Exact partially filled horizontal cylinder volume with flat, hemispherical, or 2:1 ellipsoidal heads."""
    R = 0.5 * diam_ft
    h = max(0.0, min(diam_ft, depth_ft))
    if h <= 0.0:
        return 0.0
    if h >= diam_ft:
        area_seg = math.pi * (R ** 2)
    else:
        cos_arg = max(-1.0, min(1.0, (R - h) / R))
        area_seg = (R ** 2) * math.acos(cos_arg) - (R - h) * math.sqrt(max(0.0, 2.0 * R * h - h * h))
    v_shell = area_seg * length_ft
    # Two ends combined form a full sphere (hemispherical) or 0.5x sphere (2:1 ellipsoidal)
    v_sphere_cap = (math.pi * (h ** 2) / 3.0) * (3.0 * R - h)
    if head_type == "hemispherical":
        v_heads = v_sphere_cap
    elif head_type == "ellipsoidal_2to1":
        v_heads = 0.5 * v_sphere_cap
    else:
        v_heads = 0.0
    return v_shell + v_heads


def check_backup_fuel_runtime(data: object) -> dict[str, Any]:
    """Verify on-site bulk/day fuel-tank usable volume (heel, ullage, cutout) & generator autonomous runtime hours."""
    data = mapping(data, "input")
    req = {"evidence", "tanks", "generators"}
    opt = {"plant_id", "required_runtime_hr", "fuel_margin_factor"}
    check_keys(data, req, req | opt, "input")

    tanks_raw = sequence(data["tanks"], "tanks")
    if not tanks_raw:
        raise InputError("tanks must not be empty")

    tank_rows: list[dict[str, Any]] = []
    tot_gross_gal = 0.0
    tot_usable_gal = 0.0
    for idx, raw in enumerate(tanks_raw):
        lbl = f"tanks[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "shape"},
            {"id", "shape", "count", "diameter_ft", "length_ft", "width_ft", "height_ft",
             "head_type", "nominal_capacity_gal", "max_fill_pct", "max_fill_height_in",
             "heel_pct", "heel_height_in", "pump_cutout_height_in"},
            lbl,
        )
        tid = text(item["id"], f"{lbl}.id")
        shape = text(item["shape"], f"{lbl}.shape").lower()
        if shape not in ("horizontal_cylinder", "vertical_cylinder", "rectangular", "nominal"):
            raise InputError(f"{lbl}.shape must be horizontal_cylinder, vertical_cylinder, rectangular or nominal")
        cnt = number(item.get("count", 1.0), f"{lbl}.count")

        if shape == "horizontal_cylinder":
            D = number(item["diameter_ft"], f"{lbl}.diameter_ft")
            L = number(item["length_ft"], f"{lbl}.length_ft")
            head = text(item.get("head_type", "flat"), f"{lbl}.head_type").lower()
            if head not in ("flat", "hemispherical", "ellipsoidal_2to1"):
                raise InputError(f"{lbl}.head_type must be flat, hemispherical or ellipsoidal_2to1")
            gross_gal = _horiz_cyl_volume_ft3(D, L, D, head) * _GAL_PER_FT3
            H_full = D
            vol_at_h = lambda h_ft: _horiz_cyl_volume_ft3(D, L, h_ft, head) * _GAL_PER_FT3
        elif shape == "vertical_cylinder":
            D = number(item["diameter_ft"], f"{lbl}.diameter_ft")
            H_full = number(item["height_ft"], f"{lbl}.height_ft")
            area = 0.25 * math.pi * (D ** 2)
            gross_gal = area * H_full * _GAL_PER_FT3
            vol_at_h = lambda h_ft: area * max(0.0, min(H_full, h_ft)) * _GAL_PER_FT3
        elif shape == "rectangular":
            L = number(item["length_ft"], f"{lbl}.length_ft")
            W = number(item["width_ft"], f"{lbl}.width_ft")
            H_full = number(item["height_ft"], f"{lbl}.height_ft")
            gross_gal = L * W * H_full * _GAL_PER_FT3
            vol_at_h = lambda h_ft: L * W * max(0.0, min(H_full, h_ft)) * _GAL_PER_FT3
        else:
            gross_gal = number(item["nominal_capacity_gal"], f"{lbl}.nominal_capacity_gal")
            H_full = 1.0
            vol_at_h = lambda frac: gross_gal * max(0.0, min(1.0, frac))

        # Top fill cap (ullage / high-level overfill alarm)
        if "max_fill_height_in" in item and shape != "nominal":
            v_top = vol_at_h(number(item["max_fill_height_in"], f"{lbl}.max_fill_height_in") / 12.0)
        else:
            max_pct = number(item.get("max_fill_pct", 95.0), f"{lbl}.max_fill_pct") / 100.0
            v_top = gross_gal * min(1.0, max_pct)

        # Unusable bottom heel (max of heel height, pump cutout height, or heel %)
        unusable_gal = 0.0
        if "heel_pct" in item:
            unusable_gal = max(unusable_gal, gross_gal * (number(item["heel_pct"], f"{lbl}.heel_pct", allow_zero=True) / 100.0))
        if shape != "nominal":
            h_bot_in = max(
                number(item.get("heel_height_in", 0.0), f"{lbl}.heel_height_in", allow_zero=True),
                number(item.get("pump_cutout_height_in", 0.0), f"{lbl}.pump_cutout_height_in", allow_zero=True),
            )
            if h_bot_in > 0.0:
                unusable_gal = max(unusable_gal, vol_at_h(h_bot_in / 12.0))

        usable_each = max(0.0, v_top - unusable_gal)
        tot_gross_gal += cnt * gross_gal
        tot_usable_gal += cnt * usable_each
        tank_rows.append({
            "id": tid, "shape": shape, "count": cnt,
            "gross_each_gal": round(gross_gal, 1),
            "max_fill_each_gal": round(v_top, 1),
            "unusable_heel_each_gal": round(unusable_gal, 1),
            "usable_each_gal": round(usable_each, 1),
            "usable_total_gal": round(cnt * usable_each, 1),
            "usable_fraction_pct": round(100.0 * usable_each / gross_gal, 2) if gross_gal > 0 else 0.0,
        })

    # Generator fuel burn rate
    gen = mapping(data["generators"], "generators")
    check_keys(
        gen, set(),
        {"running_count", "total_burn_gph", "gph_per_unit", "load_pct", "consumption_curve", "aux_burn_gph"},
        "generators",
    )
    if "total_burn_gph" in gen:
        burn_gph = number(gen["total_burn_gph"], "generators.total_burn_gph")
    else:
        n_run = number(gen.get("running_count", 1.0), "generators.running_count")
        if "consumption_curve" in gen:
            pts = sorted(
                (number(mapping(p, "consumption_curve")["load_pct"], "load_pct"),
                 number(mapping(p, "consumption_curve")["gph"], "gph"))
                for p in sequence(gen["consumption_curve"], "generators.consumption_curve")
            )
            lp = number(gen.get("load_pct", 100.0), "generators.load_pct")
            gph_unit = float(np.interp(lp, [p[0] for p in pts], [p[1] for p in pts]))
        elif "gph_per_unit" in gen:
            gph_unit = number(gen["gph_per_unit"], "generators.gph_per_unit")
        else:
            raise InputError("generators requires total_burn_gph, gph_per_unit or consumption_curve")
        burn_gph = n_run * gph_unit + number(gen.get("aux_burn_gph", 0.0), "generators.aux_burn_gph", allow_zero=True)

    margin = number(data.get("fuel_margin_factor", 1.0), "fuel_margin_factor")
    eff_burn_gph = burn_gph * margin
    runtime_hr = tot_usable_gal / eff_burn_gph
    runtime_nom_hr = tot_usable_gal / burn_gph

    out: dict[str, Any] = {
        "status": "partial",
        "plant_id": text(data.get("plant_id", "generator_fuel_plant"), "plant_id"),
        "evidence": text(data["evidence"], "evidence"),
        "total_gross_gal": round(tot_gross_gal, 1),
        "total_usable_gal": round(tot_usable_gal, 1),
        "nominal_burn_gph": round(burn_gph, 2),
        "effective_burn_with_margin_gph": round(eff_burn_gph, 2),
        "nominal_runtime_hr": round(runtime_nom_hr, 2),
        "effective_runtime_hr": round(runtime_hr, 2),
        "tanks": tank_rows,
        "limitations": (
            "Computes geometric tank volume with heel/pump-cutout and ullage deductions against steady-state "
            "fuel consumption curves. Fuel thermal expansion, polishing/recirculation return heat, NFPA 110 / "
            "NFPA 30 fire-code day-tank limits, and fuel-delivery lead times require independent verification."
        ),
    }
    if "required_runtime_hr" in data:
        req_hr = number(data["required_runtime_hr"], "required_runtime_hr")
        req_gal = req_hr * eff_burn_gph
        out["required_runtime_hr"] = req_hr
        out["required_usable_gal"] = round(req_gal, 1)
        out["surplus_or_deficit_gal"] = round(tot_usable_gal - req_gal, 1)
        out["status_check"] = "pass" if runtime_hr >= req_hr else "fail"
    return out
