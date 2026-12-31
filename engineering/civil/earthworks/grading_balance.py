"""General site mass-grading earthwork cut/fill balance, FFE optimization, ramp slopes & berm stability."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _eval_zones(zones: list[dict[str, Any]], dz_shift: float, shrink: float, swell: float) -> tuple[float, float, float, float, list[dict[str, Any]]]:
    tot_cut_bcy = 0.0
    tot_fill_ccy = 0.0
    tot_strip_bcy = 0.0
    rows: list[dict[str, Any]] = []
    for z in zones:
        dz = dz_shift if z["adjustable_ffe"] else 0.0
        prop_sub = z["proposed_elev_ft"] + dz - z["subgrade_offset_ft"]
        exist_post_strip = z["existing_elev_ft"] - z["stripping_depth_ft"]
        strip_bcy = (z["area_ft2"] * z["stripping_depth_ft"]) / 27.0
        diff = prop_sub - exist_post_strip  # >0 = fill, <0 = cut
        if diff >= 0.0:
            cut_bcy = 0.0
            fill_ccy = (z["area_ft2"] * diff) / 27.0
        else:
            cut_bcy = (z["area_ft2"] * (-diff)) / 27.0
            fill_ccy = 0.0
        tot_cut_bcy += cut_bcy
        tot_fill_ccy += fill_ccy
        tot_strip_bcy += strip_bcy
        rows.append({
            "id": z["id"],
            "area_ft2": z["area_ft2"],
            "existing_elev_ft": z["existing_elev_ft"],
            "proposed_ffe_ft": round(z["proposed_elev_ft"] + dz, 3),
            "proposed_subgrade_ft": round(prop_sub, 3),
            "stripping_bcy": round(strip_bcy, 1),
            "cut_bcy": round(cut_bcy, 1),
            "fill_ccy": round(fill_ccy, 1),
            "required_bank_for_fill_bcy": round(fill_ccy / shrink, 1),
        })
    # Net bank CY: positive = surplus export (haul-off), negative = deficit import
    net_bcy = tot_cut_bcy - (tot_fill_ccy / shrink)
    return tot_cut_bcy, tot_fill_ccy, tot_strip_bcy, net_bcy, rows


def _eval_grid(spec: dict[str, Any], shrink: float, swell: float) -> dict[str, Any]:
    check_keys(
        spec, {"cell_dx_ft", "cell_dy_ft", "existing_elev_ft", "proposed_elev_ft"},
        {"cell_dx_ft", "cell_dy_ft", "existing_elev_ft", "proposed_elev_ft", "subgrade_offset_ft"},
        "grid",
    )
    dx = number(spec["cell_dx_ft"], "grid.cell_dx_ft")
    dy = number(spec["cell_dy_ft"], "grid.cell_dy_ft")
    sub_off = number(spec.get("subgrade_offset_ft", 0.0), "grid.subgrade_offset_ft", allow_zero=True)
    ex_rows = sequence(spec["existing_elev_ft"], "grid.existing_elev_ft")
    pr_rows = sequence(spec["proposed_elev_ft"], "grid.proposed_elev_ft")
    if len(ex_rows) != len(pr_rows) or not ex_rows:
        raise InputError("grid existing_elev_ft and proposed_elev_ft must be matching non-empty 2-D arrays")
    cell_area = dx * dy
    cut_ft3 = 0.0
    fill_ft3 = 0.0
    cells = 0
    for r_i, (er, pr) in enumerate(zip(ex_rows, pr_rows)):
        er_s = sequence(er, f"grid.existing_elev_ft[{r_i}]")
        pr_s = sequence(pr, f"grid.proposed_elev_ft[{r_i}]")
        if len(er_s) != len(pr_s):
            raise InputError(f"grid row {r_i} length mismatch")
        for c_i, (e_val, p_val) in enumerate(zip(er_s, pr_s)):
            ev = signed_number(e_val, f"grid.existing[{r_i}][{c_i}]")
            pv = signed_number(p_val, f"grid.proposed[{r_i}][{c_i}]") - sub_off
            diff = pv - ev
            if diff >= 0.0:
                fill_ft3 += diff * cell_area
            else:
                cut_ft3 += (-diff) * cell_area
            cells += 1
    cut_bcy = cut_ft3 / 27.0
    fill_ccy = fill_ft3 / 27.0
    net_bcy = cut_bcy - (fill_ccy / shrink)
    return {
        "cells": cells,
        "total_area_ft2": round(cells * cell_area, 1),
        "cut_bcy": round(cut_bcy, 1),
        "fill_ccy": round(fill_ccy, 1),
        "required_bank_for_fill_bcy": round(fill_ccy / shrink, 1),
        "net_export_bcy": round(net_bcy, 1),
        "net_export_lcy": round(net_bcy * swell, 1) if net_bcy > 0 else 0.0,
    }


def _eval_cross_sections(sections_raw: list[Any], shrink: float, swell: float) -> dict[str, Any]:
    if len(sections_raw) < 2:
        raise InputError("cross_sections must have at least 2 stations")
    parsed: list[tuple[float, float, float]] = []
    for idx, raw in enumerate(sections_raw):
        lbl = f"cross_sections[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"station_ft", "cut_area_ft2", "fill_area_ft2"}, {"station_ft", "cut_area_ft2", "fill_area_ft2"}, lbl)
        parsed.append((
            signed_number(item["station_ft"], f"{lbl}.station_ft"),
            number(item["cut_area_ft2"], f"{lbl}.cut_area_ft2", allow_zero=True),
            number(item["fill_area_ft2"], f"{lbl}.fill_area_ft2", allow_zero=True),
        ))
    parsed.sort(key=lambda t: t[0])
    cut_bcy = 0.0
    fill_ccy = 0.0
    for i in range(len(parsed) - 1):
        ds = parsed[i + 1][0] - parsed[i][0]
        if ds <= 0:
            raise InputError("cross_sections stations must be strictly increasing")
        cut_bcy += 0.5 * (parsed[i][1] + parsed[i + 1][1]) * ds / 27.0
        fill_ccy += 0.5 * (parsed[i][2] + parsed[i + 1][2]) * ds / 27.0
    net_bcy = cut_bcy - (fill_ccy / shrink)
    return {
        "station_count": len(parsed),
        "total_length_ft": round(parsed[-1][0] - parsed[0][0], 2),
        "cut_bcy": round(cut_bcy, 1),
        "fill_ccy": round(fill_ccy, 1),
        "net_export_bcy": round(net_bcy, 1),
        "net_export_lcy": round(net_bcy * swell, 1) if net_bcy > 0 else 0.0,
    }


def _berm_slope_stability(spec: dict[str, Any]) -> dict[str, Any]:
    """Infinite-slope planar factor of safety for dry or partially saturated earth berm side slopes."""
    req = {"slope_ratio_h_to_v", "phi_deg"}
    opt = {"cohesion_psf", "unit_weight_pcf", "depth_z_ft", "pore_pressure_ratio_ru", "min_fs", "evidence"}
    check_keys(spec, req, req | opt, "berm_slope_stability")
    h_v = number(spec["slope_ratio_h_to_v"], "berm_slope_stability.slope_ratio_h_to_v")
    phi = number(spec["phi_deg"], "berm_slope_stability.phi_deg")
    c = number(spec.get("cohesion_psf", 0.0), "berm_slope_stability.cohesion_psf", allow_zero=True)
    gamma = number(spec.get("unit_weight_pcf", 120.0), "berm_slope_stability.unit_weight_pcf")
    z = number(spec.get("depth_z_ft", 5.0), "berm_slope_stability.depth_z_ft")
    ru = number(spec.get("pore_pressure_ratio_ru", 0.0), "berm_slope_stability.pore_pressure_ratio_ru", allow_zero=True)
    if ru >= 1.0:
        raise InputError("pore_pressure_ratio_ru must be < 1.0")
    min_fs = number(spec.get("min_fs", 1.5), "berm_slope_stability.min_fs")

    beta_rad = math.atan(1.0 / h_v)
    sin_b = math.sin(beta_rad)
    cos_b = math.cos(beta_rad)
    tan_p = math.tan(math.radians(phi))
    u = ru * gamma * z
    fs = (c + max(0.0, gamma * z * (cos_b ** 2) - u) * tan_p) / (gamma * z * sin_b * cos_b)
    return {
        "slope_ratio_h_to_v": h_v,
        "slope_angle_deg": round(math.degrees(beta_rad), 2),
        "factor_of_safety": round(fs, 3),
        "min_fs": min_fs,
        "status": "pass" if fs >= min_fs else "fail",
    }


def calculate_earthwork_grading(data: object) -> dict[str, Any]:
    """Compute mass-grading cut/fill earthwork balance, shrinkage/swell haul-off, FFE balance shift, slopes & berm FS."""
    data = mapping(data, "input")
    allowed = {
        "project_id", "evidence", "shrinkage_factor", "swell_factor",
        "max_haul_off_bcy", "max_haul_off_lcy", "max_import_bcy",
        "zones", "solve_balanced_ffe_shift", "target_net_export_bcy",
        "grid", "cross_sections", "slope_checks", "berm_slope_stability",
    }
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("zones", "grid", "cross_sections", "slope_checks", "berm_slope_stability")):
        raise InputError("provide at least one of zones, grid, cross_sections, slope_checks or berm_slope_stability")

    shrink = number(data.get("shrinkage_factor", 0.85), "shrinkage_factor")
    swell = number(data.get("swell_factor", 1.25), "swell_factor")
    if shrink > 1.2:
        raise InputError("shrinkage_factor (CCY/BCY) should typically be <= 1.2")

    zones_out = None
    if "zones" in data:
        parsed_zones: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(data["zones"], "zones")):
            lbl = f"zones[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "area_ft2", "existing_elev_ft", "proposed_elev_ft"},
                {"id", "area_ft2", "existing_elev_ft", "proposed_elev_ft",
                 "subgrade_offset_ft", "stripping_depth_ft", "adjustable_ffe"},
                lbl,
            )
            adj = item.get("adjustable_ffe", True)
            if not isinstance(adj, bool):
                raise InputError(f"{lbl}.adjustable_ffe must be a boolean")
            parsed_zones.append({
                "id": text(item["id"], f"{lbl}.id"),
                "area_ft2": number(item["area_ft2"], f"{lbl}.area_ft2"),
                "existing_elev_ft": signed_number(item["existing_elev_ft"], f"{lbl}.existing_elev_ft"),
                "proposed_elev_ft": signed_number(item["proposed_elev_ft"], f"{lbl}.proposed_elev_ft"),
                "subgrade_offset_ft": number(item.get("subgrade_offset_ft", 0.0), f"{lbl}.subgrade_offset_ft", allow_zero=True),
                "stripping_depth_ft": number(item.get("stripping_depth_ft", 0.0), f"{lbl}.stripping_depth_ft", allow_zero=True),
                "adjustable_ffe": adj,
            })
        if not parsed_zones:
            raise InputError("zones must not be empty")
        cut_bcy, fill_ccy, strip_bcy, net_bcy, rows = _eval_zones(parsed_zones, 0.0, shrink, swell)
        export_bcy = max(0.0, net_bcy)
        import_bcy = max(0.0, -net_bcy)
        export_lcy = export_bcy * swell
        haul_status = "pass"
        if "max_haul_off_bcy" in data and export_bcy > number(data["max_haul_off_bcy"], "max_haul_off_bcy", allow_zero=True):
            haul_status = "fail"
        if "max_haul_off_lcy" in data and export_lcy > number(data["max_haul_off_lcy"], "max_haul_off_lcy", allow_zero=True):
            haul_status = "fail"
        if "max_import_bcy" in data and import_bcy > number(data["max_import_bcy"], "max_import_bcy", allow_zero=True):
            haul_status = "fail"

        zones_out = {
            "total_cut_bcy": round(cut_bcy, 1),
            "total_fill_ccy": round(fill_ccy, 1),
            "required_bank_for_fill_bcy": round(fill_ccy / shrink, 1),
            "total_stripping_bcy": round(strip_bcy, 1),
            "net_export_bcy": round(net_bcy, 1),
            "haul_off_bcy": round(export_bcy, 1),
            "haul_off_lcy": round(export_lcy, 1),
            "import_bcy": round(import_bcy, 1),
            "haul_cap_status": haul_status,
            "zones": rows,
        }

        if data.get("solve_balanced_ffe_shift", False):
            if any(z["adjustable_ffe"] for z in parsed_zones):
                target = signed_number(data.get("target_net_export_bcy", 0.0), "target_net_export_bcy")
                # net_bcy is strictly decreasing in dz_shift (raising FFE creates more fill, less cut)
                lo, hi = -50.0, 50.0
                for _ in range(80):
                    mid = 0.5 * (lo + hi)
                    _, _, _, nb, _ = _eval_zones(parsed_zones, mid, shrink, swell)
                    if nb > target:
                        lo = mid
                    else:
                        hi = mid
                opt_dz = 0.5 * (lo + hi)
                oc, of, _, onet, orows = _eval_zones(parsed_zones, opt_dz, shrink, swell)
                zones_out["balanced_ffe_solution"] = {
                    "target_net_export_bcy": target,
                    "recommended_ffe_shift_ft": round(opt_dz, 3),
                    "balanced_cut_bcy": round(oc, 1),
                    "balanced_fill_ccy": round(of, 1),
                    "residual_net_export_bcy": round(onet, 2),
                    "adjusted_zones": [
                        {"id": r["id"], "proposed_ffe_ft": r["proposed_ffe_ft"]} for r in orows
                    ],
                }

    slopes_out = None
    if "slope_checks" in data:
        slopes_out = []
        for idx, raw in enumerate(sequence(data["slope_checks"], "slope_checks")):
            lbl = f"slope_checks[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "start_elev_ft", "end_elev_ft", "horizontal_length_ft"},
                {"id", "start_elev_ft", "end_elev_ft", "horizontal_length_ft", "max_slope_pct", "min_slope_pct"},
                lbl,
            )
            e1 = signed_number(item["start_elev_ft"], f"{lbl}.start_elev_ft")
            e2 = signed_number(item["end_elev_ft"], f"{lbl}.end_elev_ft")
            L = number(item["horizontal_length_ft"], f"{lbl}.horizontal_length_ft")
            pct = 100.0 * abs(e2 - e1) / L
            ok = True
            if "max_slope_pct" in item and pct > number(item["max_slope_pct"], f"{lbl}.max_slope_pct", allow_zero=True):
                ok = False
            if "min_slope_pct" in item and pct < number(item["min_slope_pct"], f"{lbl}.min_slope_pct", allow_zero=True):
                ok = False
            slopes_out.append({
                "id": text(item["id"], f"{lbl}.id"),
                "delta_elev_ft": round(e2 - e1, 3),
                "slope_pct": round(pct, 3),
                "ratio_h_to_v": round(L / abs(e2 - e1), 2) if abs(e2 - e1) > 1e-9 else None,
                "status": "pass" if ok else "fail",
            })

    return {
        "status": "partial",
        "project_id": text(data.get("project_id", "grading_site"), "project_id"),
        "evidence": text(data["evidence"], "evidence"),
        "shrinkage_factor_ccy_per_bcy": shrink,
        "swell_factor_lcy_per_bcy": swell,
        "zone_balance": zones_out,
        "grid_balance": _eval_grid(mapping(data["grid"], "grid"), shrink, swell) if "grid" in data else None,
        "cross_section_balance": (
            _eval_cross_sections(sequence(data["cross_sections"], "cross_sections"), shrink, swell)
            if "cross_sections" in data else None
        ),
        "slope_checks": slopes_out,
        "berm_slope_stability": (
            _berm_slope_stability(mapping(data["berm_slope_stability"], "berm_slope_stability"))
            if "berm_slope_stability" in data else None
        ),
        "limitations": (
            "Uses flat-zone prismoidal volumes, cell-grid differencing, or average-end-area cross-sections with "
            "uniform shrinkage/swell factors, plus infinite-slope planar berm stability. TIN surface breaklines, "
            "rock vs. soil strata separation, utility-trench spoils, circular slip-surface slope stability (Bishop/"
            "Spencer), and local ADA/fire-lane vertical curve criteria require independent verification."
        ),
    }
