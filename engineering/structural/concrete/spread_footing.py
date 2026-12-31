"""General ACI 318-19 isolated reinforced-concrete spread footing structural checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, signed_number, text


def _required_As_per_ft(Mu_kip_ft_per_ft: float, d_in: float, fc_psi: float, fy_psi: float, phi_b: float = 0.90) -> float:
    """Solve rectangular beam flexure As (in^2/ft) for 12 in strip using exact Whitney stress block."""
    if Mu_kip_ft_per_ft <= 0.0:
        return 0.0
    Mu_lb_in = Mu_kip_ft_per_ft * 12000.0
    Rn = Mu_lb_in / (phi_b * 12.0 * (d_in ** 2))
    rad = 1.0 - (2.0 * Rn) / (0.85 * fc_psi)
    if rad <= 0.0:
        return math.inf
    rho = (0.85 * fc_psi / fy_psi) * (1.0 - math.sqrt(rad))
    return rho * 12.0 * d_in


def check_spread_footing_aci318(data: object) -> dict[str, Any]:
    """Verify ACI 318-19 isolated spread footing punching shear, one-way shear, flexure (bottom & top uplift) and bearing."""
    data = mapping(data, "input")
    req = {"evidence", "B_ft", "L_ft", "h_in", "fc_psi", "fy_psi", "col_cx_in", "col_cy_in"}
    opt = {
        "footing_id", "cover_in", "bar_diam_in", "col_location",
        "Pu_kip", "Mux_kip_ft", "Muy_kip_ft", "Pu_uplift_kip",
        "q_net_u_ksf", "W_footing_and_soil_factored_kip", "overburden_u_ksf",
        "lambda_concrete", "apply_size_effect", "phi_v", "phi_b", "phi_bearing",
        "As_bottom_x_in2_per_ft", "As_bottom_y_in2_per_ft",
        "As_top_x_in2_per_ft", "As_top_y_in2_per_ft",
    }
    check_keys(data, req, req | opt, "input")
    evidence = text(data["evidence"], "evidence")
    fid = text(data.get("footing_id", "spread_footing"), "footing_id")
    B_ft = number(data["B_ft"], "B_ft")
    L_ft = number(data["L_ft"], "L_ft")
    B_in = B_ft * 12.0
    L_in = L_ft * 12.0
    h = number(data["h_in"], "h_in")
    cover = number(data.get("cover_in", 3.0), "cover_in")
    db = number(data.get("bar_diam_in", 0.75), "bar_diam_in")
    d = h - cover - db
    if d <= 0:
        raise InputError("effective depth d = h_in - cover_in - bar_diam_in must be > 0")
    fc = number(data["fc_psi"], "fc_psi")
    fy = number(data["fy_psi"], "fy_psi")
    cx = number(data["col_cx_in"], "col_cx_in")
    cy = number(data["col_cy_in"], "col_cy_in")
    if cx >= B_in or cy >= L_in:
        raise InputError("column dimensions must be smaller than footing plan dimensions")
    loc = text(data.get("col_location", "interior"), "col_location").lower()
    if loc not in ("interior", "edge", "corner"):
        raise InputError("col_location must be interior, edge or corner")

    lam = number(data.get("lambda_concrete", 1.0), "lambda_concrete")
    use_lams = data.get("apply_size_effect", True)
    if not isinstance(use_lams, bool):
        raise InputError("apply_size_effect must be a boolean")
    lambda_s = min(1.0, math.sqrt(2.0 / (1.0 + d / 10.0))) if use_lams else 1.0
    phi_v = number(data.get("phi_v", 0.75), "phi_v")
    phi_b = number(data.get("phi_b", 0.90), "phi_b")
    phi_brg = number(data.get("phi_bearing", 0.65), "phi_bearing")

    Pu = number(data.get("Pu_kip", 0.0), "Pu_kip", allow_zero=True)
    Mux = abs(signed_number(data.get("Mux_kip_ft", 0.0), "Mux_kip_ft"))  # moment about X (acts along Y)
    Muy = abs(signed_number(data.get("Muy_kip_ft", 0.0), "Muy_kip_ft"))  # moment about Y (acts along X)
    Pu_up = number(data.get("Pu_uplift_kip", 0.0), "Pu_uplift_kip", allow_zero=True)
    if Pu <= 0 and Pu_up <= 0 and "q_net_u_ksf" not in data:
        raise InputError("provide Pu_kip, Pu_uplift_kip, or q_net_u_ksf")

    area_ft2 = B_ft * L_ft
    # Net factored bearing pressure distribution (linear rigid assumption)
    if "q_net_u_ksf" in data:
        q_avg = number(data["q_net_u_ksf"], "q_net_u_ksf", allow_zero=True)
        q_x_edge_max = q_avg
        q_x_edge_min = q_avg
        q_y_edge_max = q_avg
        q_y_edge_min = q_avg
        partial_contact = False
    else:
        q_avg = Pu / area_ft2
        dq_x = 6.0 * Muy / ((B_ft ** 2) * L_ft)
        dq_y = 6.0 * Mux / (B_ft * (L_ft ** 2))
        q_x_edge_max = q_avg + dq_x
        q_x_edge_min = q_avg - dq_x
        q_y_edge_max = q_avg + dq_y
        q_y_edge_min = q_avg - dq_y
        partial_contact = (q_avg - dq_x - dq_y) < -1e-6

    # --- TWO-WAY PUNCHING SHEAR (ACI 318 §22.6) ---
    if loc == "interior":
        b1, b2 = cx + d, cy + d
        b0 = 2.0 * (b1 + b2)
        alpha_s = 40.0
    elif loc == "edge":
        b1, b2 = cx + 0.5 * d, cy + d
        b0 = 2.0 * b1 + b2
        alpha_s = 30.0
    else:
        b1, b2 = cx + 0.5 * d, cy + 0.5 * d
        b0 = b1 + b2
        alpha_s = 20.0

    beta_c = max(cx, cy) / min(cx, cy)
    vc_factor = min(4.0, 2.0 + 4.0 / beta_c, (alpha_s * d / b0) + 2.0)
    vc_psi = vc_factor * lambda_s * lam * math.sqrt(fc)
    phi_vc_psi = phi_v * vc_psi

    A_punch_ft2 = (b1 * b2) / 144.0
    Vu_punch_down = max(0.0, Pu - q_avg * A_punch_ft2)
    vu_direct_psi = (Vu_punch_down * 1000.0) / (b0 * d)
    vu_moment_psi = 0.0
    if loc == "interior" and (Mux > 0 or Muy > 0):
        gamma_vy = 1.0 - 1.0 / (1.0 + (2.0 / 3.0) * math.sqrt(b1 / b2))
        gamma_vx = 1.0 - 1.0 / (1.0 + (2.0 / 3.0) * math.sqrt(b2 / b1))
        Jcy = (d * (b1 ** 3)) / 6.0 + (b1 * (d ** 3)) / 6.0 + (d * b2 * (b1 ** 2)) / 2.0
        Jcx = (d * (b2 ** 3)) / 6.0 + (b2 * (d ** 3)) / 6.0 + (d * b1 * (b2 ** 2)) / 2.0
        vu_moment_psi = (
            (gamma_vy * (Muy * 12000.0) * (0.5 * b1) / Jcy)
            + (gamma_vx * (Mux * 12000.0) * (0.5 * b2) / Jcx)
        )
    vu_total_down_psi = vu_direct_psi + vu_moment_psi
    punch_down_dcr = vu_total_down_psi / phi_vc_psi

    punching: dict[str, Any] = {
        "col_location": loc,
        "b1_in": round(b1, 3), "b2_in": round(b2, 3), "b0_in": round(b0, 3),
        "beta_c": round(beta_c, 3), "alpha_s": alpha_s, "lambda_s": round(lambda_s, 4),
        "phi_vc_psi": round(phi_vc_psi, 2),
        "Vu_down_kip": round(Vu_punch_down, 3),
        "vu_direct_psi": round(vu_direct_psi, 2),
        "vu_eccentric_moment_psi": round(vu_moment_psi, 2),
        "vu_total_psi": round(vu_total_down_psi, 2),
        "dcr": round(punch_down_dcr, 4),
        "status": "pass" if punch_down_dcr <= 1.0 else "fail",
    }

    # --- ONE-WAY BEAM SHEAR (ACI 318 §22.5.5) ---
    # Critical section at d from column face in X (bending along B) and Y (bending along L)
    def _one_way(span_ft: float, perp_ft: float, col_in: float, q_max_edge: float, q_min_edge: float) -> dict[str, Any]:
        cant_ft = 0.5 * (span_ft - col_in / 12.0)
        lv_ft = cant_ft - d / 12.0
        if lv_ft <= 0.0:
            return {"lv_ft": 0.0, "Vu_kip": 0.0, "phi_Vc_kip": round(phi_v * 2.0 * lambda_s * lam * math.sqrt(fc) * (perp_ft * 12.0) * d / 1000.0, 3), "dcr": 0.0, "status": "pass"}
        # Pressure at critical section (distance lv_ft inward from max edge)
        q_crit = q_max_edge - (q_max_edge - q_min_edge) * (lv_ft / span_ft)
        q_crit_pos = max(0.0, q_crit)
        q_edge_pos = max(0.0, q_max_edge)
        Vu = 0.5 * (q_edge_pos + q_crit_pos) * lv_ft * perp_ft
        phi_Vc = phi_v * 2.0 * lambda_s * lam * math.sqrt(fc) * (perp_ft * 12.0) * d / 1000.0
        return {
            "lv_ft": round(lv_ft, 4),
            "Vu_kip": round(Vu, 3),
            "phi_Vc_kip": round(phi_Vc, 3),
            "dcr": round(Vu / phi_Vc, 4) if phi_Vc > 0 else None,
            "status": "pass" if Vu <= phi_Vc else "fail",
        }

    one_way_x = _one_way(B_ft, L_ft, cx, q_x_edge_max, q_x_edge_min)
    one_way_y = _one_way(L_ft, B_ft, cy, q_y_edge_max, q_y_edge_min)

    # --- CRITICAL-SECTION FLEXURE AT COLUMN FACE (ACI 318 §13.2.7) ---
    As_min_ft = max(0.0014, 0.0018 * min(1.0, 60000.0 / fy)) * 12.0 * h

    def _flexure_strip(span_ft: float, col_in: float, q_max_edge: float, q_min_edge: float, provided_key: str) -> dict[str, Any]:
        lf_ft = 0.5 * (span_ft - col_in / 12.0)
        q_face = max(0.0, q_max_edge - (q_max_edge - q_min_edge) * (lf_ft / span_ft))
        q_edge = max(0.0, q_max_edge)
        # Moment per unit width of trapezoidal pressure from column face (q_face) to edge (q_edge) over lf_ft:
        # Uniform q_face*(lf^2/2) + triangular (q_edge - q_face)*lf/2 * (2/3)*lf = (lf^2/6)*(q_face + 2*q_edge)
        Mu_ft = (lf_ft ** 2) * (q_face + 2.0 * q_edge) / 6.0
        As_calc = _required_As_per_ft(Mu_ft, d, fc, fy, phi_b)
        As_gov = max(As_calc, As_min_ft)
        res_f: dict[str, Any] = {
            "cantilever_ft": round(lf_ft, 4),
            "Mu_kip_ft_per_ft": round(Mu_ft, 3),
            "As_strength_in2_per_ft": round(As_calc, 4) if math.isfinite(As_calc) else None,
            "As_min_shrinkage_in2_per_ft": round(As_min_ft, 4),
            "As_required_in2_per_ft": round(As_gov, 4) if math.isfinite(As_gov) else None,
        }
        if provided_key in data:
            prov = number(data[provided_key], provided_key, allow_zero=True)
            res_f["As_provided_in2_per_ft"] = prov
            res_f["status"] = "pass" if (math.isfinite(As_gov) and prov >= As_gov) else "fail"
        return res_f

    flex_bot_x = _flexure_strip(B_ft, cx, q_x_edge_max, q_x_edge_min, "As_bottom_x_in2_per_ft")
    flex_bot_y = _flexure_strip(L_ft, cy, q_y_edge_max, q_y_edge_min, "As_bottom_y_in2_per_ft")

    # --- OPTIONAL UPLIFT CHECK (Top Mat Flexure & Uplift Punching) ---
    uplift_info = None
    if Pu_up > 0.0:
        w_ftg_self_ksf = 0.150 * (h / 12.0)  # unfactored concrete self-weight ksf
        if "W_footing_and_soil_factored_kip" in data:
            W_res = number(data["W_footing_and_soil_factored_kip"], "W_footing_and_soil_factored_kip", allow_zero=True)
            q_down_u = W_res / area_ft2
        elif "overburden_u_ksf" in data:
            q_down_u = number(data["overburden_u_ksf"], "overburden_u_ksf", allow_zero=True) + 1.2 * w_ftg_self_ksf
            W_res = q_down_u * area_ft2
        else:
            q_down_u = 1.2 * w_ftg_self_ksf
            W_res = q_down_u * area_ft2
        # For top-mat bending under uplift, downward weight acts over cantilevers (capped by Pu_up/area)
        q_top_eff = min(q_down_u, Pu_up / area_ft2) if q_down_u > 0 else (Pu_up / area_ft2)
        Vu_up_punch = max(0.0, Pu_up - q_top_eff * A_punch_ft2)
        vu_up_psi = (Vu_up_punch * 1000.0) / (b0 * d)
        top_x = _flexure_strip(B_ft, cx, q_top_eff, q_top_eff, "As_top_x_in2_per_ft")
        top_y = _flexure_strip(L_ft, cy, q_top_eff, q_top_eff, "As_top_y_in2_per_ft")
        uplift_info = {
            "Pu_uplift_kip": Pu_up,
            "W_resisting_factored_kip": round(W_res, 3),
            "net_uplift_equilibrium_pass": W_res >= Pu_up,
            "Vu_uplift_punch_kip": round(Vu_up_punch, 3),
            "vu_uplift_psi": round(vu_up_psi, 2),
            "punching_uplift_dcr": round(vu_up_psi / phi_vc_psi, 4),
            "punching_uplift_status": "pass" if vu_up_psi <= phi_vc_psi else "fail",
            "top_flexure_x": top_x,
            "top_flexure_y": top_y,
        }

    # --- COLUMN-TO-FOOTING CONCRETE BEARING (ACI 318 §22.8.3) ---
    A1 = cx * cy
    # Frustum projection at 2H:1V bounded by footing plan
    max_x = min(B_in, cx + 4.0 * h)
    max_y = min(L_in, cy + 4.0 * h)
    A2 = max_x * max_y if loc == "interior" else A1
    conf = min(math.sqrt(A2 / A1), 2.0)
    phi_Pnb = phi_brg * 0.85 * (fc / 1000.0) * A1 * conf  # kip
    bearing_info = {
        "A1_in2": round(A1, 2),
        "confinement_factor": round(conf, 4),
        "phi_Pnb_kip": round(phi_Pnb, 2),
        "dcr": round(Pu / phi_Pnb, 4) if Pu > 0 else 0.0,
        "status": "pass" if Pu <= phi_Pnb else "fail",
    }

    return {
        "status": "partial",
        "footing_id": fid,
        "evidence": evidence,
        "B_ft": B_ft, "L_ft": L_ft, "h_in": h, "d_eff_in": round(d, 3),
        "q_net_avg_u_ksf": round(q_avg, 4),
        "partial_contact_warning": partial_contact,
        "punching_shear": punching,
        "one_way_shear_x": one_way_x,
        "one_way_shear_y": one_way_y,
        "bottom_flexure_x": flex_bot_x,
        "bottom_flexure_y": flex_bot_y,
        "uplift": uplift_info,
        "column_bearing": bearing_info,
        "limitations": (
            "Applies ACI 318-19 §22.6 two-way punching shear (interior eccentric moment transfer), §22.5 one-way shear, "
            "§13.2.7 critical-section flexure, and §22.8.3 concrete bearing using a rigid linear factored pressure "
            "distribution. Verify service-level soil bearing/overturning/sliding with check_mat_foundation, bar "
            "development length ld into footing projection, dowel anchorage for uplift, and eccentric edge/corner shear."
        ),
    }
