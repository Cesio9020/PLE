"""General rigid mat / equipment pad foundation bearing, stability, mass-ratio and vibration checker."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import least_squares

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _biaxial_bearing(P: float, Mx: float, My: float, Lx: float, Ly: float) -> dict[str, Any]:
    """Compute rigid rectangular footing bearing pressure (exact inside kern; 2D contact solver if partial uplift)."""
    A = Lx * Ly
    if P <= 0:
        return {"contact_mode": "net_uplift", "q_max_ksf": None, "q_min_ksf": None, "contact_area_pct": 0.0}
    ex = abs(My) / P  # eccentricity along X (from moment about Y)
    ey = abs(Mx) / P  # eccentricity along Y (from moment about X)
    if ex >= 0.5 * Lx or ey >= 0.5 * Ly:
        return {
            "contact_mode": "unstable_resultant_outside_base",
            "ex_ft": round(ex, 4), "ey_ft": round(ey, 4),
            "q_max_ksf": None, "q_min_ksf": None, "contact_area_pct": 0.0,
        }
    kern_ratio = (ex / Lx) + (ey / Ly)
    if kern_ratio <= (1.0 / 6.0) + 1e-9:
        q_max = (P / A) * (1.0 + 6.0 * ex / Lx + 6.0 * ey / Ly)
        q_min = (P / A) * (1.0 - 6.0 * ex / Lx - 6.0 * ey / Ly)
        return {
            "contact_mode": "full_contact",
            "ex_ft": round(ex, 4), "ey_ft": round(ey, 4),
            "q_max_ksf": round(q_max, 4), "q_min_ksf": round(max(0.0, q_min), 4),
            "contact_area_pct": 100.0,
        }
    # Exact uniaxial cracked-base formula when eccentricity is along one axis only
    if ey <= 1e-9:
        L_eff = 3.0 * (0.5 * Lx - ex)
        q_max = 2.0 * P / (Ly * L_eff)
        return {
            "contact_mode": "partial_contact_uniaxial",
            "ex_ft": round(ex, 4), "ey_ft": 0.0,
            "q_max_ksf": round(q_max, 4), "q_min_ksf": 0.0,
            "contact_area_pct": round(100.0 * min(1.0, L_eff / Lx), 2),
        }
    if ex <= 1e-9:
        L_eff = 3.0 * (0.5 * Ly - ey)
        q_max = 2.0 * P / (Lx * L_eff)
        return {
            "contact_mode": "partial_contact_uniaxial",
            "ex_ft": 0.0, "ey_ft": round(ey, 4),
            "q_max_ksf": round(q_max, 4), "q_min_ksf": 0.0,
            "contact_area_pct": round(100.0 * min(1.0, L_eff / Ly), 2),
        }

    # General biaxial cracked-base contact via 40x40 Gauss-midpoint integration & least-squares equilibrium
    nx, ny = 40, 40
    xs = np.linspace(-0.5 * Lx + 0.5 * Lx / nx, 0.5 * Lx - 0.5 * Lx / nx, nx)
    ys = np.linspace(-0.5 * Ly + 0.5 * Ly / ny, 0.5 * Ly - 0.5 * Ly / ny, ny)
    XX, YY = np.meshgrid(xs, ys)
    dA = (Lx / nx) * (Ly / ny)
    target_Mx = P * ey
    target_My = P * ex
    q0 = P / A

    def residuals(params: np.ndarray) -> np.ndarray:
        c0, cx, cy = params
        q = np.maximum(0.0, c0 + cx * XX + cy * YY)
        p_calc = float(q.sum() * dA)
        mx_calc = float((q * YY).sum() * dA)
        my_calc = float((q * XX).sum() * dA)
        return np.array([
            (p_calc - P) / max(P, 1e-6),
            (mx_calc - target_Mx) / max(P * Ly, 1e-6),
            (my_calc - target_My) / max(P * Lx, 1e-6),
        ])

    sol = least_squares(residuals, np.array([q0, 6.0 * q0 * ex / (Lx ** 2), 6.0 * q0 * ey / (Ly ** 2)]), ftol=1e-10, xtol=1e-10)
    c0, cx, cy = sol.x
    q_grid = np.maximum(0.0, c0 + cx * XX + cy * YY)
    # Peak occurs at the (+Lx/2, +Ly/2) corner
    q_corner = max(0.0, float(c0 + cx * (0.5 * Lx) + cy * (0.5 * Ly)))
    contact_pct = 100.0 * float((q_grid > 1e-9).mean())
    return {
        "contact_mode": "partial_contact_biaxial",
        "ex_ft": round(ex, 4), "ey_ft": round(ey, 4),
        "q_max_ksf": round(q_corner, 4), "q_min_ksf": 0.0,
        "contact_area_pct": round(contact_pct, 2),
        "equilibrium_residual": round(float(np.linalg.norm(sol.fun)), 6),
    }


def check_mat_foundation(data: object) -> dict[str, Any]:
    """Screen rigid rectangular mat/equipment pad foundation for bearing, overturning, sliding, mass ratio & vibration."""
    data = mapping(data, "input")
    req = {"evidence", "length_x_ft", "width_y_ft", "thickness_ft", "q_allow_ksf"}
    opt = {
        "foundation_id", "concrete_unit_weight_pcf", "equip_operating_weight_kip",
        "equip_dry_weight_kip", "min_mass_ratio", "friction_mu", "passive_resistance_kip",
        "submerged_depth_ft", "min_buoyancy_fs",
        "min_overturning_fs", "min_sliding_fs", "min_contact_pct",
        "dynamic_kz_pci", "operating_rpm", "operating_hz", "resonance_avoidance_band",
        "load_cases",
    }
    check_keys(data, req, req | opt, "input")
    evidence = text(data["evidence"], "evidence")
    fid = text(data.get("foundation_id", "mat_foundation"), "foundation_id")
    Lx = number(data["length_x_ft"], "length_x_ft")
    Ly = number(data["width_y_ft"], "width_y_ft")
    t = number(data["thickness_ft"], "thickness_ft")
    q_allow = number(data["q_allow_ksf"], "q_allow_ksf")
    gamma_c = number(data.get("concrete_unit_weight_pcf", 150.0), "concrete_unit_weight_pcf")
    mu = number(data.get("friction_mu", 0.45), "friction_mu", allow_zero=True)
    passive = number(data.get("passive_resistance_kip", 0.0), "passive_resistance_kip", allow_zero=True)
    h_sub = number(data.get("submerged_depth_ft", 0.0), "submerged_depth_ft", allow_zero=True)
    min_buoy_fs = number(data.get("min_buoyancy_fs", 1.25), "min_buoyancy_fs")
    min_ot_fs = number(data.get("min_overturning_fs", 1.5), "min_overturning_fs")
    min_sl_fs = number(data.get("min_sliding_fs", 1.5), "min_sliding_fs")
    min_contact_pct = number(data.get("min_contact_pct", 75.0), "min_contact_pct", allow_zero=True)

    area_ft2 = Lx * Ly
    vol_ft3 = area_ft2 * t
    W_mat_kip = vol_ft3 * gamma_c / 1000.0
    U_buoy_kip = 0.0624 * area_ft2 * h_sub if h_sub > 0.0 else 0.0
    W_equip_op = number(data["equip_operating_weight_kip"], "equip_operating_weight_kip", allow_zero=True) if "equip_operating_weight_kip" in data else None
    W_equip_dry = number(data["equip_dry_weight_kip"], "equip_dry_weight_kip", allow_zero=True) if "equip_dry_weight_kip" in data else W_equip_op

    # Mass ratio check (common rule: W_mat / W_equip >= 2.0-3.0 for generators/rotating machines)
    mass_ratio_info = None
    if W_equip_op is not None and W_equip_op > 0:
        ratio = W_mat_kip / W_equip_op
        mass_ratio_info = {"W_mat_kip": round(W_mat_kip, 3), "W_equip_operating_kip": W_equip_op, "mass_ratio": round(ratio, 3)}
        if "min_mass_ratio" in data:
            min_mr = number(data["min_mass_ratio"], "min_mass_ratio")
            mass_ratio_info["min_mass_ratio"] = min_mr
            mass_ratio_info["status"] = "pass" if ratio >= min_mr else "fail"

    # Vibration natural-frequency check (single-DOF rigid body on elastic soil springs)
    vibration_info = None
    if "dynamic_kz_pci" in data:
        kz_pci = number(data["dynamic_kz_pci"], "dynamic_kz_pci")
        kz_kcf = kz_pci * 1728.0 / 1000.0  # kips/ft^3
        W_vib_kip = W_mat_kip + (W_equip_op or 0.0)
        g_ft_s2 = 32.174
        mass_k_s2_ft = W_vib_kip / g_ft_s2
        Kz = kz_kcf * area_ft2  # kip/ft
        fn_z = (1.0 / (2.0 * math.pi)) * math.sqrt(Kz / mass_k_s2_ft)
        # Rocking moments of inertia about X and Y axes
        Ix_base = Lx * (Ly ** 3) / 12.0
        Iy_base = Ly * (Lx ** 3) / 12.0
        J_x = mass_k_s2_ft * ((Ly ** 2 + t ** 2) / 12.0 + (0.5 * t) ** 2)
        J_y = mass_k_s2_ft * ((Lx ** 2 + t ** 2) / 12.0 + (0.5 * t) ** 2)
        fn_rx = (1.0 / (2.0 * math.pi)) * math.sqrt((kz_kcf * Ix_base) / J_x)
        fn_ry = (1.0 / (2.0 * math.pi)) * math.sqrt((kz_kcf * Iy_base) / J_y)
        vibration_info = {
            "total_vibrating_weight_kip": round(W_vib_kip, 3),
            "dynamic_kz_pci": kz_pci,
            "fn_vertical_hz": round(fn_z, 3),
            "fn_rocking_x_hz": round(fn_rx, 3),
            "fn_rocking_y_hz": round(fn_ry, 3),
        }
        f_op = None
        if "operating_hz" in data:
            f_op = number(data["operating_hz"], "operating_hz")
        elif "operating_rpm" in data:
            f_op = number(data["operating_rpm"], "operating_rpm") / 60.0
        if f_op is not None:
            band = data.get("resonance_avoidance_band", [0.7, 1.3])
            if not isinstance(band, list) or len(band) != 2:
                raise InputError("resonance_avoidance_band must be [low_ratio, high_ratio]")
            lo_r = number(band[0], "resonance_avoidance_band[0]")
            hi_r = number(band[1], "resonance_avoidance_band[1]")
            ratios = {"vertical": fn_z / f_op, "rocking_x": fn_rx / f_op, "rocking_y": fn_ry / f_op}
            in_band = [k for k, r in ratios.items() if lo_r <= r <= hi_r]
            vibration_info.update({
                "operating_hz": round(f_op, 3),
                "frequency_ratios_fn_over_fop": {k: round(v, 3) for k, v in ratios.items()},
                "modes_in_resonance_band": in_band,
                "status": "pass" if not in_band else "fail_resonance_risk",
            })

    # Load cases (bearing, overturning, sliding)
    default_cases = [{"id": "gravity_only", "P_total_kip": W_mat_kip + (W_equip_op or 0.0), "Mx_kip_ft": 0.0, "My_kip_ft": 0.0}]
    raw_cases = sequence(data["load_cases"], "load_cases") if "load_cases" in data else default_cases
    case_results: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_cases):
        lbl = f"load_cases[{idx}]"
        item = mapping(raw, lbl)
        allowed_c = {
            "id", "P_total_kip", "include_mat_weight", "P_additional_kip",
            "Mx_kip_ft", "My_kip_ft", "Vx_kip", "Vy_kip", "load_height_above_base_ft",
            "q_allow_factor", "evidence",
        }
        check_keys(item, {"id"}, allowed_c, lbl)
        cid = text(item["id"], f"{lbl}.id")
        if "P_total_kip" in item:
            P_gross = signed_number(item["P_total_kip"], f"{lbl}.P_total_kip")
        else:
            inc_mat = item.get("include_mat_weight", True)
            if not isinstance(inc_mat, bool):
                raise InputError(f"{lbl}.include_mat_weight must be a boolean")
            P_add = signed_number(item.get("P_additional_kip", W_equip_dry or 0.0), f"{lbl}.P_additional_kip")
            P_gross = (W_mat_kip if inc_mat else 0.0) + P_add
        P = P_gross - U_buoy_kip
        Vx = abs(signed_number(item.get("Vx_kip", 0.0), f"{lbl}.Vx_kip"))
        Vy = abs(signed_number(item.get("Vy_kip", 0.0), f"{lbl}.Vy_kip"))
        h_arm = number(item.get("load_height_above_base_ft", 0.0), f"{lbl}.load_height_above_base_ft", allow_zero=True)
        Mx = abs(signed_number(item.get("Mx_kip_ft", 0.0), f"{lbl}.Mx_kip_ft")) + Vy * h_arm
        My = abs(signed_number(item.get("My_kip_ft", 0.0), f"{lbl}.My_kip_ft")) + Vx * h_arm
        q_fac = number(item.get("q_allow_factor", 1.0), f"{lbl}.q_allow_factor")
        q_lim = q_allow * q_fac

        bearing = _biaxial_bearing(P, Mx, My, Lx, Ly)
        q_max = bearing["q_max_ksf"]
        bearing_dcr = (q_max / q_lim) if q_max is not None else None
        bearing_ok = (q_max is not None and q_max <= q_lim and bearing["contact_area_pct"] >= min_contact_pct)

        ot_fs_x = (P * 0.5 * Ly / Mx) if (Mx > 0 and P > 0) else None
        ot_fs_y = (P * 0.5 * Lx / My) if (My > 0 and P > 0) else None
        ot_ok = (ot_fs_x is None or ot_fs_x >= min_ot_fs) and (ot_fs_y is None or ot_fs_y >= min_ot_fs)

        V_res = math.hypot(Vx, Vy)
        sl_fs = ((mu * max(0.0, P) + passive) / V_res) if V_res > 0 else None
        sl_ok = sl_fs is None or sl_fs >= min_sl_fs

        rec_case: dict[str, Any] = {
            "id": cid,
            "P_total_kip": round(P, 3), "Mx_kip_ft": round(Mx, 3), "My_kip_ft": round(My, 3),
            "V_resultant_kip": round(V_res, 3),
            "q_allow_effective_ksf": round(q_lim, 4),
            "bearing": bearing,
            "bearing_dcr": round(bearing_dcr, 4) if bearing_dcr is not None else None,
            "bearing_status": "pass" if bearing_ok else "fail",
            "overturning_fs_x": round(ot_fs_x, 3) if ot_fs_x is not None else None,
            "overturning_fs_y": round(ot_fs_y, 3) if ot_fs_y is not None else None,
            "overturning_status": "pass" if ot_ok else "fail",
            "sliding_fs": round(sl_fs, 3) if sl_fs is not None else None,
            "sliding_status": "pass" if sl_ok else "fail",
        }
        if U_buoy_kip > 0.0:
            buoy_fs = P_gross / U_buoy_kip if P_gross > 0 else 0.0
            rec_case["buoyancy_uplift_kip"] = round(U_buoy_kip, 3)
            rec_case["buoyancy_fs"] = round(buoy_fs, 3)
            rec_case["buoyancy_status"] = "pass" if buoy_fs >= min_buoy_fs else "fail"
        case_results.append(rec_case)

    return {
        "status": "partial",
        "foundation_id": fid,
        "evidence": evidence,
        "length_x_ft": Lx, "width_y_ft": Ly, "thickness_ft": t,
        "area_ft2": round(area_ft2, 2),
        "concrete_volume_cy": round(vol_ft3 / 27.0, 2),
        "W_mat_kip": round(W_mat_kip, 3),
        "mass_ratio": mass_ratio_info,
        "vibration": vibration_info,
        "cases": case_results,
        "limitations": (
            "Assumes a rigid rectangular mat on an elastic Winkler soil bed for bearing, stability, mass ratio "
            "and uncoupled rigid-body natural frequencies. Flexible mat bending/punching shear, differential "
            "settlement, soil damping/coupled rocking-sliding dynamics, frost depth, and concrete reinforcement "
            "must be verified separately."
        ),
    }
