"""General IEEE 80-2013 AC substation grounding-grid GPR, Sverak Rg, mesh/step voltages & conductor sizing checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


def calculate_substation_ground_grid_ieee80(data: object) -> dict[str, Any]:
    """Evaluate IEEE 80-2013 AC substation ground grid Rg, GPR, mesh Em, step Es, tolerable limits & conductor fusion."""
    data = mapping(data, "input")
    req = {
        "evidence", "soil_resistivity_ohm_m", "surface_resistivity_ohm_m", "surface_thickness_m",
        "grid_Lx_m", "grid_Ly_m", "conductor_spacing_D_m", "burial_depth_h_m",
        "conductor_diameter_m", "fault_current_amps", "fault_duration_s",
    }
    opt = {
        "substation_id", "split_factor_Sf", "decrement_factor_Df",
        "conductor_length_Lc_m", "rod_count", "rod_length_Lr_m", "rods_on_perimeter",
        "body_weight_kg", "conductor_area_mm2", "ambient_temp_C", "max_temp_C",
        "k_f_onderdonk",
    }
    check_keys(data, req, req | opt, "input")
    sid = text(data.get("substation_id", "substation_grid"), "substation_id")
    evidence = text(data["evidence"], "evidence")

    rho = number(data["soil_resistivity_ohm_m"], "soil_resistivity_ohm_m")
    rho_s = number(data["surface_resistivity_ohm_m"], "surface_resistivity_ohm_m")
    hs = number(data["surface_thickness_m"], "surface_thickness_m", allow_zero=True)
    Lx = number(data["grid_Lx_m"], "grid_Lx_m")
    Ly = number(data["grid_Ly_m"], "grid_Ly_m")
    D = number(data["conductor_spacing_D_m"], "conductor_spacing_D_m")
    h = number(data["burial_depth_h_m"], "burial_depth_h_m")
    d = number(data["conductor_diameter_m"], "conductor_diameter_m")
    If = number(data["fault_current_amps"], "fault_current_amps")
    ts = number(data["fault_duration_s"], "fault_duration_s")

    Sf = number(data.get("split_factor_Sf", 1.0), "split_factor_Sf")
    Df = number(data.get("decrement_factor_Df", 1.0), "decrement_factor_Df")
    body_kg = number(data.get("body_weight_kg", 70.0), "body_weight_kg")
    if body_kg not in (50.0, 70.0):
        raise InputError("body_weight_kg must be 50 or 70 per IEEE 80")

    A = Lx * Ly
    Lp = 2.0 * (Lx + Ly)
    if "conductor_length_Lc_m" in data:
        Lc = number(data["conductor_length_Lc_m"], "conductor_length_Lc_m")
    else:
        nx = max(2, int(round(Lx / D)) + 1)
        ny = max(2, int(round(Ly / D)) + 1)
        Lc = nx * Ly + ny * Lx

    n_rods = data.get("rod_count", 0)
    if isinstance(n_rods, bool) or not isinstance(n_rods, int) or n_rods < 0:
        raise InputError("rod_count must be a non-negative integer")
    Lr_each = number(data.get("rod_length_Lr_m", 0.0), "rod_length_Lr_m", allow_zero=True)
    Lr_total = n_rods * Lr_each
    rods_perim = data.get("rods_on_perimeter", n_rods > 0)
    if not isinstance(rods_perim, bool):
        raise InputError("rods_on_perimeter must be a boolean")

    LT = Lc + Lr_total

    # Surface layer derating factor Cs (IEEE 80-2013 Eq. 27)
    Cs = 1.0 - (0.09 * (1.0 - rho / rho_s)) / (2.0 * hs + 0.09) if hs > 0.0 else 1.0
    k_body = 0.116 if body_kg == 50.0 else 0.157
    E_touch_tol = (1000.0 + 1.5 * Cs * rho_s) * k_body / math.sqrt(ts)
    E_step_tol = (1000.0 + 6.0 * Cs * rho_s) * k_body / math.sqrt(ts)

    # Sverak grid resistance Rg (IEEE 80-2013 Eq. 57)
    s20_A = math.sqrt(20.0 / A)
    Rg = rho * ((1.0 / LT) + (1.0 / math.sqrt(20.0 * A)) * (1.0 + 1.0 / (1.0 + h * s20_A)))

    IG = If * Sf * Df
    GPR = IG * Rg

    # Geometric factors (IEEE 80-2013 Eqs. 85-97)
    na = (2.0 * Lc) / Lp
    nb = math.sqrt(Lp / (4.0 * math.sqrt(A)))
    nc = 1.0  # rectangular/square grid
    nd = 1.0  # rectangular/square grid
    n = na * nb * nc * nd
    Ki = 0.644 + 0.148 * n
    Kii = 1.0 if (n_rods > 0 and rods_perim) else (1.0 / ((2.0 * n) ** (2.0 / n)))
    Kh = math.sqrt(1.0 + h)  # h0 = 1.0 m

    term1 = (D ** 2) / (16.0 * h * d) + ((D + 2.0 * h) ** 2) / (8.0 * D * d) - (h / (4.0 * d))
    if term1 <= 0:
        raise InputError("invalid grid geometry produces non-positive log argument in Km")
    Km = (1.0 / (2.0 * math.pi)) * (math.log(term1) + (Kii / Kh) * math.log(8.0 / (math.pi * max(2.0 * n - 1.0, 1e-6))))

    # Effective buried length LM (Eqs. 91-92)
    if n_rods > 0 and rods_perim:
        LM = Lc + (1.55 + 1.22 * (Lr_each / math.sqrt(Lx ** 2 + Ly ** 2))) * Lr_total
    else:
        LM = Lc + Lr_total
    Em = (rho * Km * Ki * IG) / LM

    # Step voltage Es (Eqs. 94-96)
    Ks = (1.0 / math.pi) * ((1.0 / (2.0 * h)) + (1.0 / (D + h)) + (1.0 / D) * (1.0 - (0.5 ** max(n - 2.0, 0.0))))
    LS = 0.75 * Lc + 0.85 * Lr_total
    Es = (rho * Ks * Ki * IG) / LS

    # Thermal conductor fusion sizing (IEEE 80-2013 Eq. 37 / simplified Kf for annealed soft-drawn copper = 7.06)
    kf = number(data.get("k_f_onderdonk", 7.06), "k_f_onderdonk")
    A_min_mm2 = (If * Df / 1000.0) * kf * math.sqrt(ts)
    cond_info: dict[str, Any] = {"min_conductor_area_mm2": round(A_min_mm2, 2), "k_f_used": kf}
    if "conductor_area_mm2" in data:
        a_prov = number(data["conductor_area_mm2"], "conductor_area_mm2")
        cond_info["provided_area_mm2"] = a_prov
        cond_info["status"] = "pass" if a_prov >= A_min_mm2 else "fail"

    touch_ok = Em <= E_touch_tol
    step_ok = Es <= E_step_tol
    return {
        "status": "partial",
        "substation_id": sid,
        "evidence": evidence,
        "grid_area_m2": round(A, 2),
        "total_buried_length_LT_m": round(LT, 2),
        "surface_derating_Cs": round(Cs, 4),
        "grid_resistance_Rg_ohm": round(Rg, 4),
        "max_grid_current_IG_amps": round(IG, 1),
        "GPR_volts": round(GPR, 1),
        "GPR_exceeds_touch_limit": GPR > E_touch_tol,
        "factors": {"n": round(n, 3), "Ki": round(Ki, 4), "Kii": round(Kii, 4), "Kh": round(Kh, 4), "Km": round(Km, 4), "Ks": round(Ks, 4)},
        "mesh_voltage_Em_volts": round(Em, 1),
        "tolerable_touch_volts": round(E_touch_tol, 1),
        "touch_status": "pass" if touch_ok else "fail",
        "step_voltage_Es_volts": round(Es, 1),
        "tolerable_step_volts": round(E_step_tol, 1),
        "step_status": "pass" if step_ok else "fail",
        "conductor_sizing": cond_info,
        "overall_status": "pass" if (touch_ok and step_ok and cond_info.get("status", "pass") == "pass") else "fail",
        "limitations": (
            "Applies IEEE 80-2013 uniform-soil Sverak Rg and rectangular-grid mesh/step equations (0.25<=h<=2.5 m). "
            "Two-layer soil models (CDEGS/WinIGS), irregular L/T-shaped grids, transferred potentials on metallic "
            "fences/pipes/fiber shields, and upcoming IEEE P80 revisions require independent verification."
        ),
    }
