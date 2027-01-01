"""General AISC 360 steel column/beam-column (Ch. E/H) and composite beam (Ch. I) checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _column_compression(spec: dict[str, Any]) -> dict[str, Any]:
    """AISC 360 Ch. E3/E4/E7 flexural, torsional, and slender-element buckling capacity."""
    req = {"Ag_in2", "Fy_ksi", "rx_in", "ry_in", "Lx_ft", "Ly_ft"}
    opt = {"E_ksi", "Kx", "Ky", "Q_slender", "Fe_torsional_ksi", "basis", "phi_c", "omega_c", "evidence"}
    check_keys(spec, req, req | opt, "compression")
    Ag = number(spec["Ag_in2"], "compression.Ag_in2")
    Fy = number(spec["Fy_ksi"], "compression.Fy_ksi")
    E = number(spec.get("E_ksi", 29000.0), "compression.E_ksi")
    rx = number(spec["rx_in"], "compression.rx_in")
    ry = number(spec["ry_in"], "compression.ry_in")
    Lx_in = number(spec["Lx_ft"], "compression.Lx_ft") * 12.0
    Ly_in = number(spec["Ly_ft"], "compression.Ly_ft") * 12.0
    Kx = number(spec.get("Kx", 1.0), "compression.Kx")
    Ky = number(spec.get("Ky", 1.0), "compression.Ky")
    Q_sl = number(spec.get("Q_slender", 1.0), "compression.Q_slender")
    if Q_sl > 1.0:
        raise InputError("compression.Q_slender must be <= 1.0")
    Fe_tor = number(spec["Fe_torsional_ksi"], "compression.Fe_torsional_ksi") if "Fe_torsional_ksi" in spec else None
    basis = text(spec.get("basis", "LRFD"), "compression.basis").upper()
    if basis not in ("LRFD", "ASD"):
        raise InputError("compression.basis must be LRFD or ASD")
    phi_c = number(spec.get("phi_c", 0.90), "compression.phi_c")
    omega_c = number(spec.get("omega_c", 1.67), "compression.omega_c")

    klr_x = Kx * Lx_in / rx
    klr_y = Ky * Ly_in / ry
    klr = max(klr_x, klr_y)
    governing_axis = "x" if klr_x >= klr_y else "y"
    Fe_flex = (math.pi ** 2) * E / (klr ** 2)
    if Fe_tor is not None and Fe_tor < Fe_flex:
        Fe = Fe_tor
        governing_axis = "torsional_E4"
    else:
        Fe = Fe_flex
    ratio = (Q_sl * Fy) / Fe
    if ratio <= 2.25:
        Fcr = Q_sl * (0.658 ** ratio) * Fy
        buckling_mode = "inelastic_flexural_buckling" if Fe == Fe_flex else "inelastic_torsional_buckling"
    else:
        Fcr = 0.877 * Fe
        buckling_mode = "elastic_flexural_buckling" if Fe == Fe_flex else "elastic_torsional_buckling"
    Pn = Fcr * Ag
    Pc = phi_c * Pn if basis == "LRFD" else Pn / omega_c
    out: dict[str, Any] = {
        "basis": basis,
        "kl_r_x": round(klr_x, 3),
        "kl_r_y": round(klr_y, 3),
        "governing_kl_r": round(klr, 3),
        "governing_axis": governing_axis,
        "slenderness_exceeds_200": klr > 200.0,
        "Fe_ksi": round(Fe, 3),
        "Fcr_ksi": round(Fcr, 3),
        "buckling_mode": buckling_mode,
        "Pn_kip": round(Pn, 3),
        "Pc_kip": round(Pc, 3),
    }
    if Q_sl < 1.0:
        out["Q_slender"] = round(Q_sl, 4)
    return out


def _beam_flexure_ltb(spec: dict[str, Any]) -> dict[str, Any]:
    """AISC 360 Ch. F2 doubly-symmetric compact I-beam flexural & Lateral-Torsional Buckling capacity."""
    req = {"Fy_ksi", "Zx_in3", "Sx_in3", "ry_in", "rts_in", "J_in4", "ho_in", "Lb_ft"}
    opt = {"E_ksi", "Cb", "c_factor", "basis", "phi_b", "omega_b", "Mu_kip_ft", "evidence"}
    check_keys(spec, req, req | opt, "beam_flexure_ltb")
    Fy = number(spec["Fy_ksi"], "beam_flexure_ltb.Fy_ksi")
    E = number(spec.get("E_ksi", 29000.0), "beam_flexure_ltb.E_ksi")
    Zx = number(spec["Zx_in3"], "beam_flexure_ltb.Zx_in3")
    Sx = number(spec["Sx_in3"], "beam_flexure_ltb.Sx_in3")
    ry = number(spec["ry_in"], "beam_flexure_ltb.ry_in")
    rts = number(spec["rts_in"], "beam_flexure_ltb.rts_in")
    J = number(spec["J_in4"], "beam_flexure_ltb.J_in4")
    ho = number(spec["ho_in"], "beam_flexure_ltb.ho_in")
    Lb_ft = number(spec["Lb_ft"], "beam_flexure_ltb.Lb_ft", allow_zero=True)
    Lb_in = Lb_ft * 12.0
    Cb = number(spec.get("Cb", 1.0), "beam_flexure_ltb.Cb")
    c_fac = number(spec.get("c_factor", 1.0), "beam_flexure_ltb.c_factor")
    basis = text(spec.get("basis", "LRFD"), "beam_flexure_ltb.basis").upper()
    if basis not in ("LRFD", "ASD"):
        raise InputError("beam_flexure_ltb.basis must be LRFD or ASD")
    phi_b = number(spec.get("phi_b", 0.90), "beam_flexure_ltb.phi_b")
    omega_b = number(spec.get("omega_b", 1.67), "beam_flexure_ltb.omega_b")

    Mp_in = Fy * Zx
    Lp_in = 1.76 * ry * math.sqrt(E / Fy)
    jc_sxho = (J * c_fac) / (Sx * ho)
    fy_ratio = (0.7 * Fy) / E
    Lr_in = 1.95 * rts * (E / (0.7 * Fy)) * math.sqrt(jc_sxho + math.sqrt((jc_sxho ** 2) + 6.76 * (fy_ratio ** 2)))

    if Lb_in <= Lp_in:
        Mn_in = Mp_in
        zone = "plastic_no_ltb"
        Fcr_ltb = None
    elif Lb_in <= Lr_in:
        mr_in = 0.7 * Fy * Sx
        Mn_in = min(Mp_in, Cb * (Mp_in - (Mp_in - mr_in) * ((Lb_in - Lp_in) / (Lr_in - Lp_in))))
        zone = "inelastic_ltb"
        Fcr_ltb = None
    else:
        sl_rts = Lb_in / rts
        Fcr_ltb = ((Cb * (math.pi ** 2) * E) / (sl_rts ** 2)) * math.sqrt(1.0 + 0.078 * jc_sxho * (sl_rts ** 2))
        Mn_in = min(Mp_in, Fcr_ltb * Sx)
        zone = "elastic_ltb"

    Mp_ft = Mp_in / 12.0
    Mn_ft = Mn_in / 12.0
    Mc_ft = (phi_b * Mn_ft) if basis == "LRFD" else (Mn_ft / omega_b)
    out: dict[str, Any] = {
        "basis": basis,
        "Lb_ft": Lb_ft,
        "Lp_ft": round(Lp_in / 12.0, 3),
        "Lr_ft": round(Lr_in / 12.0, 3),
        "Cb": Cb,
        "ltb_zone": zone,
        "Mp_kip_ft": round(Mp_ft, 3),
        "Mn_kip_ft": round(Mn_ft, 3),
        "Mc_kip_ft": round(Mc_ft, 3),
    }
    if Fcr_ltb is not None:
        out["Fcr_ltb_ksi"] = round(Fcr_ltb, 3)
    if "Mu_kip_ft" in spec and spec["Mu_kip_ft"] is not None:
        Mu = abs(signed_number(spec["Mu_kip_ft"], "beam_flexure_ltb.Mu_kip_ft"))
        dcr = Mu / Mc_ft
        out["Mu_kip_ft"] = Mu
        out["flexure_dcr"] = round(dcr, 4)
        out["status"] = "pass" if dcr <= 1.0 else "fail"
    return out


def _multi_story_seismic(spec: dict[str, Any]) -> dict[str, Any]:
    """ASCE 7 §12.8 ELF multi-story vertical distribution Fx, story shear Vx, overturning Mx & P-Delta theta_x."""
    req = {"SDS", "R", "Ie", "stories"}
    opt = {"SD1", "T_s", "Cs_override", "Cd", "drift_limit_ratio", "beta_shear_ratio", "evidence"}
    check_keys(spec, req, req | opt, "multi_story_seismic")
    sds = number(spec["SDS"], "multi_story_seismic.SDS")
    r_fac = number(spec["R"], "multi_story_seismic.R")
    ie = number(spec["Ie"], "multi_story_seismic.Ie")
    t_per = number(spec.get("T_s", 0.5), "multi_story_seismic.T_s")
    cd = number(spec.get("Cd", r_fac), "multi_story_seismic.Cd")
    drift_lim_ratio = number(spec.get("drift_limit_ratio", 0.020), "multi_story_seismic.drift_limit_ratio")
    beta_sh = number(spec.get("beta_shear_ratio", 1.0), "multi_story_seismic.beta_shear_ratio")

    if "Cs_override" in spec and spec["Cs_override"] is not None:
        cs = number(spec["Cs_override"], "multi_story_seismic.Cs_override")
    else:
        cs = sds / (r_fac / ie)
        if "SD1" in spec and spec["SD1"] is not None:
            sd1 = number(spec["SD1"], "multi_story_seismic.SD1")
            cs = min(cs, sd1 / (t_per * (r_fac / ie)))
        cs_min = max(0.044 * sds * ie, 0.01)
        cs = max(cs, cs_min)

    if t_per <= 0.5:
        k_exp = 1.0
    elif t_per >= 2.5:
        k_exp = 2.0
    else:
        k_exp = 1.0 + 0.5 * (t_per - 0.5)

    raw_stories = sequence(spec["stories"], "multi_story_seismic.stories")
    if not raw_stories:
        raise InputError("multi_story_seismic.stories must not be empty")
    parsed: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_stories):
        lbl = f"stories[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item,
            {"id", "height_hx_ft", "weight_wx_kip"},
            {"id", "height_hx_ft", "weight_wx_kip", "story_stiffness_k_kip_per_in", "total_gravity_Px_kip"},
            lbl,
        )
        parsed.append({
            "id": text(item["id"], f"{lbl}.id"),
            "hx_ft": number(item["height_hx_ft"], f"{lbl}.height_hx_ft"),
            "wx_kip": number(item["weight_wx_kip"], f"{lbl}.weight_wx_kip"),
            "k_kip_in": number(item["story_stiffness_k_kip_per_in"], f"{lbl}.story_stiffness_k_kip_per_in")
            if item.get("story_stiffness_k_kip_per_in") is not None else None,
            "px_kip": number(item["total_gravity_Px_kip"], f"{lbl}.total_gravity_Px_kip")
            if item.get("total_gravity_Px_kip") is not None else None,
        })
    parsed.sort(key=lambda s: s["hx_ft"])
    for i in range(1, len(parsed)):
        if parsed[i]["hx_ft"] <= parsed[i - 1]["hx_ft"]:
            raise InputError("multi_story_seismic.stories must have strictly increasing height_hx_ft")

    w_tot = sum(s["wx_kip"] for s in parsed)
    v_base = cs * w_tot
    whk_list = [s["wx_kip"] * (s["hx_ft"] ** k_exp) for s in parsed]
    sum_whk = sum(whk_list)
    fx_list = [v_base * (whk / sum_whk) for whk in whk_list]
    theta_max = min(0.5 / max(beta_sh * cd, 1e-6), 0.25)

    story_rows: list[dict[str, Any]] = []
    for i, s in enumerate(parsed):
        hsx_ft = s["hx_ft"] - (parsed[i - 1]["hx_ft"] if i > 0 else 0.0)
        hsx_in = hsx_ft * 12.0
        vx = sum(fx_list[j] for j in range(i, len(parsed)))
        h_below = parsed[i - 1]["hx_ft"] if i > 0 else 0.0
        mot_below = sum(fx_list[j] * (parsed[j]["hx_ft"] - h_below) for j in range(i, len(parsed)))
        px_grav = s["px_kip"] if s["px_kip"] is not None else sum(parsed[j]["wx_kip"] for j in range(i, len(parsed)))
        rec: dict[str, Any] = {
            "id": s["id"],
            "height_hx_ft": s["hx_ft"],
            "story_height_hsx_ft": round(hsx_ft, 3),
            "Cvx": round(whk_list[i] / sum_whk, 5),
            "Fx_kip": round(fx_list[i], 3),
            "story_shear_Vx_kip": round(vx, 3),
            "overturning_moment_below_kip_ft": round(mot_below, 2),
        }
        if s["k_kip_in"] is not None and vx > 0.0:
            delta_xe_in = vx / s["k_kip_in"]
            delta_x_in = cd * delta_xe_in / ie
            allow_in = drift_lim_ratio * hsx_in
            theta_x = (px_grav * delta_x_in * ie) / (vx * hsx_in * cd)
            rec["design_story_drift_in"] = round(delta_x_in, 4)
            rec["allowable_drift_in"] = round(allow_in, 4)
            rec["drift_status"] = "pass" if delta_x_in <= allow_in else "fail"
            rec["p_delta_theta"] = round(theta_x, 4)
            rec["p_delta_amplification_ad"] = round(1.0 / max(1.0 - theta_x, 1e-6), 4) if theta_x > 0.10 else 1.0
            rec["p_delta_status"] = (
                "pass_neglect" if theta_x <= 0.10
                else ("amplify_forces_and_drifts" if theta_x <= theta_max else "fail_unstable_exceeds_theta_max")
            )
        story_rows.append(rec)

    base_mot = sum(fx_list[j] * parsed[j]["hx_ft"] for j in range(len(parsed)))
    return {
        "Cs": round(cs, 5),
        "k_exponent": round(k_exp, 3),
        "total_seismic_weight_kip": round(w_tot, 2),
        "base_shear_V_kip": round(v_base, 3),
        "base_overturning_moment_kip_ft": round(base_mot, 2),
        "theta_max": round(theta_max, 4),
        "stories": story_rows,
    }


def _interaction_checks(
    cases: list[Any],
    Pc_kip: float | None,
    Pt_kip: float | None,
    Mcx_kip_ft: float | None,
    Mcy_kip_ft: float | None,
    Vc_kip: float | None,
) -> list[dict[str, Any]]:
    """AISC 360 Ch. H1-1a / H1-1b combined axial + biaxial flexure interaction."""
    results: list[dict[str, Any]] = []
    for idx, raw in enumerate(cases):
        lbl = f"load_cases[{idx}]"
        item = mapping(raw, lbl)
        allowed = {"id", "Pr_kip", "axial_sense", "Mrx_kip_ft", "Mry_kip_ft", "Vr_kip", "evidence"}
        check_keys(item, {"id"}, allowed, lbl)
        cid = text(item["id"], f"{lbl}.id")
        Pr = abs(signed_number(item.get("Pr_kip", 0.0), f"{lbl}.Pr_kip"))
        sense = text(item.get("axial_sense", "compression"), f"{lbl}.axial_sense").lower()
        if sense not in ("compression", "tension"):
            raise InputError(f"{lbl}.axial_sense must be compression or tension")
        Mrx = abs(signed_number(item.get("Mrx_kip_ft", 0.0), f"{lbl}.Mrx_kip_ft"))
        Mry = abs(signed_number(item.get("Mry_kip_ft", 0.0), f"{lbl}.Mry_kip_ft"))
        Vr = abs(signed_number(item.get("Vr_kip", 0.0), f"{lbl}.Vr_kip"))

        axial_cap = Pc_kip if sense == "compression" else Pt_kip
        r_p = (Pr / axial_cap) if (Pr > 0 and axial_cap is not None) else (0.0 if Pr == 0 else None)
        r_mx = (Mrx / Mcx_kip_ft) if (Mrx > 0 and Mcx_kip_ft is not None) else (0.0 if Mrx == 0 else None)
        r_my = (Mry / Mcy_kip_ft) if (Mry > 0 and Mcy_kip_ft is not None) else (0.0 if Mry == 0 else None)
        r_v = (Vr / Vc_kip) if (Vr > 0 and Vc_kip is not None) else (0.0 if Vr == 0 else None)

        dcr = None
        equation = None
        if r_p is not None and r_mx is not None and r_my is not None:
            if r_p >= 0.2:
                dcr = r_p + (8.0 / 9.0) * (r_mx + r_my)
                equation = "AISC_H1-1a"
            else:
                dcr = (r_p / 2.0) + (r_mx + r_my)
                equation = "AISC_H1-1b"

        status = "not_evaluated"
        if dcr is not None and (r_v is not None or Vr == 0):
            status = "pass" if (dcr <= 1.0 and (r_v or 0.0) <= 1.0) else "fail"
        results.append({
            "id": cid,
            "axial_sense": sense,
            "Pr_kip": Pr, "Mrx_kip_ft": Mrx, "Mry_kip_ft": Mry, "Vr_kip": Vr,
            "axial_ratio": round(r_p, 4) if r_p is not None else None,
            "mx_ratio": round(r_mx, 4) if r_mx is not None else None,
            "my_ratio": round(r_my, 4) if r_my is not None else None,
            "shear_ratio": round(r_v, 4) if r_v is not None else None,
            "equation": equation,
            "interaction_dcr": round(dcr, 4) if dcr is not None else None,
            "status": status,
        })
    return results


def _composite_beam(spec: dict[str, Any]) -> dict[str, Any]:
    """AISC 360 Ch. I3.2 positive flexural capacity and lower-bound deflection of a composite beam."""
    req = {
        "span_ft", "beam_spacing_ft", "d_in", "bf_in", "tf_in", "tw_in",
        "As_in2", "Ix_in4", "Fy_ksi", "fc_ksi", "slab_thickness_above_deck_in", "deck_rib_height_in",
    }
    opt = {
        "effective_slab_width_in", "Es_ksi", "stud_count_half_span", "stud_qn_kip",
        "full_composite", "phi_b", "Mu_kip_ft", "w_live_klf", "deflection_limit_ratio",
        "evidence",
    }
    check_keys(spec, req, req | opt, "composite_beam")
    L_ft = number(spec["span_ft"], "composite_beam.span_ft")
    L_in = L_ft * 12.0
    s_in = number(spec["beam_spacing_ft"], "composite_beam.beam_spacing_ft") * 12.0
    d = number(spec["d_in"], "composite_beam.d_in")
    bf = number(spec["bf_in"], "composite_beam.bf_in")
    tf = number(spec["tf_in"], "composite_beam.tf_in")
    tw = number(spec["tw_in"], "composite_beam.tw_in")
    As = number(spec["As_in2"], "composite_beam.As_in2")
    Ix = number(spec["Ix_in4"], "composite_beam.Ix_in4")
    Fy = number(spec["Fy_ksi"], "composite_beam.Fy_ksi")
    fc = number(spec["fc_ksi"], "composite_beam.fc_ksi")
    tc = number(spec["slab_thickness_above_deck_in"], "composite_beam.slab_thickness_above_deck_in")
    hr = number(spec["deck_rib_height_in"], "composite_beam.deck_rib_height_in", allow_zero=True)
    Es = number(spec.get("Es_ksi", 29000.0), "composite_beam.Es_ksi")
    phi_b = number(spec.get("phi_b", 0.90), "composite_beam.phi_b")
    if 2.0 * tf >= d:
        raise InputError("composite_beam requires 2 * tf_in < d_in")

    b_eff = (
        number(spec["effective_slab_width_in"], "composite_beam.effective_slab_width_in")
        if "effective_slab_width_in" in spec
        else min(L_in / 4.0, s_in)
    )
    Y_con = hr + tc
    C_conc = 0.85 * fc * b_eff * tc
    T_steel = As * Fy

    full_comp = spec.get("full_composite", False)
    if not isinstance(full_comp, bool):
        raise InputError("composite_beam.full_composite must be a boolean")
    if full_comp:
        sum_Qn = min(C_conc, T_steel)
    elif "stud_count_half_span" in spec and "stud_qn_kip" in spec:
        n_half = number(spec["stud_count_half_span"], "composite_beam.stud_count_half_span")
        qn = number(spec["stud_qn_kip"], "composite_beam.stud_qn_kip")
        sum_Qn = n_half * qn
    else:
        raise InputError("composite_beam requires full_composite: true or both stud_count_half_span and stud_qn_kip")

    C = min(C_conc, T_steel, sum_Qn)
    a = C / (0.85 * fc * b_eff)
    Y2 = Y_con - 0.5 * a  # distance from top of steel to centroid of concrete compression
    pct_composite = 100.0 * C / min(C_conc, T_steel)

    # Idealized doubly symmetric steel profile dimensions for PNA when PNA lies inside steel
    A_flange = bf * tf
    hw = d - 2.0 * tf
    A_web = tw * hw
    A_profile = 2.0 * A_flange + A_web
    # Scale steel sub-areas slightly if catalog As differs slightly from 2*bf*tf + tw*hw due to fillets
    area_scale = As / A_profile if A_profile > 0 else 1.0
    P_yf = A_flange * area_scale * Fy

    if C >= T_steel - 1e-9:
        pna_location = "concrete_slab"
        y_pna_from_top_steel = -a
        Mn_kip_in = T_steel * (0.5 * d + Y2)
    else:
        Cs = 0.5 * (T_steel - C)
        if Cs <= P_yf:
            pna_location = "steel_top_flange"
            yp = Cs / (bf * area_scale * Fy)
            y_cs = 0.5 * yp  # from top of steel
            # Tension part = full steel minus compressed top slice
            # Moment of full steel about top of steel = As * (d/2); subtract compressed slice
            A_c_steel = Cs / Fy
            A_t_steel = As - A_c_steel
            y_ts = (As * 0.5 * d - A_c_steel * y_cs) / A_t_steel
            y_pna_from_top_steel = yp
        else:
            pna_location = "steel_web"
            C_web = Cs - P_yf
            yw = min(hw, C_web / (tw * area_scale * Fy))
            yp = tf + yw
            A_f_eff = A_flange * area_scale
            A_wc = yw * tw * area_scale
            A_c_steel = A_f_eff + A_wc
            y_cs = (A_f_eff * (0.5 * tf) + A_wc * (tf + 0.5 * yw)) / A_c_steel
            A_t_steel = As - A_c_steel
            y_ts = (As * 0.5 * d - A_c_steel * y_cs) / A_t_steel
            y_pna_from_top_steel = yp
        Mn_kip_in = C * (y_ts + Y2) + Cs * (y_ts - y_cs)

    Mn_kip_ft = Mn_kip_in / 12.0
    phi_Mn_kip_ft = phi_b * Mn_kip_ft

    # Lower-bound moment of inertia I_LB (AISC Commentary I3.2)
    A_eff_conc = C / Fy
    y_bot_steel = 0.5 * d
    y_bot_conc = d + Y2
    Y_ena = (As * y_bot_steel + A_eff_conc * y_bot_conc) / (As + A_eff_conc)
    I_LB = Ix + As * ((Y_ena - y_bot_steel) ** 2) + A_eff_conc * ((y_bot_conc - Y_ena) ** 2)

    out: dict[str, Any] = {
        "effective_slab_width_in": round(b_eff, 3),
        "C_concrete_kip": round(C_conc, 3),
        "T_steel_kip": round(T_steel, 3),
        "sum_Qn_kip": round(sum_Qn, 3),
        "controlling_C_kip": round(C, 3),
        "composite_action_pct": round(pct_composite, 2),
        "stress_block_a_in": round(a, 4),
        "pna_location": pna_location,
        "pna_depth_from_top_steel_in": round(y_pna_from_top_steel, 4),
        "Mn_kip_ft": round(Mn_kip_ft, 3),
        "phi_Mn_kip_ft": round(phi_Mn_kip_ft, 3),
        "I_LB_in4": round(I_LB, 2),
    }
    if "Mu_kip_ft" in spec and spec["Mu_kip_ft"] is not None:
        Mu = abs(signed_number(spec["Mu_kip_ft"], "composite_beam.Mu_kip_ft"))
        dcr = Mu / phi_Mn_kip_ft
        out["Mu_kip_ft"] = Mu
        out["flexure_dcr"] = round(dcr, 4)
        out["flexure_status"] = "pass" if dcr <= 1.0 else "fail"
    if "w_live_klf" in spec and spec["w_live_klf"] is not None:
        w_ll = number(spec["w_live_klf"], "composite_beam.w_live_klf", allow_zero=True) / 12.0  # kip/in
        delta_in = (5.0 * w_ll * (L_in ** 4)) / (384.0 * Es * I_LB)
        out["live_load_deflection_in"] = round(delta_in, 4)
        if "deflection_limit_ratio" in spec and spec["deflection_limit_ratio"] is not None:
            lim_ratio = number(spec["deflection_limit_ratio"], "composite_beam.deflection_limit_ratio")
            lim_in = L_in / lim_ratio
            out["deflection_limit_in"] = round(lim_in, 4)
            out["deflection_dcr"] = round(delta_in / lim_in, 4)
            out["deflection_status"] = "pass" if delta_in <= lim_in else "fail"
    return out


_FATIGUE_TABLE_A31: dict[str, tuple[float, float]] = {
    # (Cf in ksi^3, F_TH threshold in ksi) per AISC 360 Table A-3.1
    "A": (250e8, 24.0),
    "B": (120e8, 16.0),
    "B'": (61e8, 12.0),
    "C": (44e8, 10.0),
    "D": (22e8, 7.0),
    "E": (11e8, 4.5),
    "E'": (3.9e8, 2.6),
}

# Jaramillo (1950) infinite cantilever plate max clamped-edge bending factor 6*M_y/P vs c/b
_JARAMILLO_CB = (0.0, 0.25, 0.50, 0.75, 1.00)
_JARAMILLO_CF = (1.910, 1.944, 2.214, 2.562, 3.054)


def _interp_jaramillo_cf(cb_ratio: float) -> float:
    r = max(0.0, min(1.0, cb_ratio))
    for i in range(len(_JARAMILLO_CB) - 1):
        x0, x1 = _JARAMILLO_CB[i], _JARAMILLO_CB[i + 1]
        if x0 <= r <= x1:
            t = (r - x0) / (x1 - x0)
            return _JARAMILLO_CF[i] + t * (_JARAMILLO_CF[i + 1] - _JARAMILLO_CF[i])
    return _JARAMILLO_CF[-1]


def _web_concentrated_load(spec: dict[str, Any]) -> dict[str, Any]:
    """AISC 360 Ch. J10 web local yielding (J10.2), web crippling (J10.3), and optional flange local bending (J10.1)."""
    req = {"Fy_ksi", "d_in", "tw_in", "tf_in", "k_in", "lb_in", "distance_from_end_in"}
    opt = {"E_ksi", "Ru_kip", "basis", "tension_load", "evidence"}
    check_keys(spec, req, req | opt, "web_concentrated_load")
    Fy = number(spec["Fy_ksi"], "web_concentrated_load.Fy_ksi")
    E = number(spec.get("E_ksi", 29000.0), "web_concentrated_load.E_ksi")
    d = number(spec["d_in"], "web_concentrated_load.d_in")
    tw = number(spec["tw_in"], "web_concentrated_load.tw_in")
    tf = number(spec["tf_in"], "web_concentrated_load.tf_in")
    k = number(spec["k_in"], "web_concentrated_load.k_in")
    lb = number(spec["lb_in"], "web_concentrated_load.lb_in")
    x_end = number(spec["distance_from_end_in"], "web_concentrated_load.distance_from_end_in", allow_zero=True)
    basis = text(spec.get("basis", "LRFD"), "web_concentrated_load.basis").upper()
    if basis not in ("LRFD", "ASD"):
        raise InputError("web_concentrated_load.basis must be LRFD or ASD")
    tension_load = spec.get("tension_load", False)
    if not isinstance(tension_load, bool):
        raise InputError("web_concentrated_load.tension_load must be a boolean")

    # Web local yielding (J10.2): phi = 1.00, Omega = 1.50
    wly_interior = x_end > d
    Rn_wly = Fy * tw * ((5.0 * k + lb) if wly_interior else (2.5 * k + lb))
    avail_wly = (1.00 * Rn_wly) if basis == "LRFD" else (Rn_wly / 1.50)

    # Web local crippling (J10.3): phi = 0.75, Omega = 2.00
    q_ef = math.sqrt(E * Fy * tf / tw)
    lb_d = lb / d
    tw_tf_15 = (tw / tf) ** 1.5
    if x_end >= 0.5 * d:
        wlc_case = "interior_J10-4"
        Rn_wlc = 0.80 * (tw ** 2) * (1.0 + 3.0 * lb_d * tw_tf_15) * q_ef
    elif lb_d <= 0.2:
        wlc_case = "end_J10-5a"
        Rn_wlc = 0.40 * (tw ** 2) * (1.0 + 3.0 * lb_d * tw_tf_15) * q_ef
    else:
        wlc_case = "end_J10-5b"
        Rn_wlc = 0.40 * (tw ** 2) * (1.0 + (4.0 * lb_d - 0.2) * tw_tf_15) * q_ef
    avail_wlc = (0.75 * Rn_wlc) if basis == "LRFD" else (Rn_wlc / 2.00)

    modes: dict[str, float] = {"web_local_yielding": avail_wly}
    if not tension_load:
        modes["web_local_crippling"] = avail_wlc

    out: dict[str, Any] = {
        "basis": basis,
        "web_local_yielding": {
            "location": "interior_J10-2" if wly_interior else "end_J10-3",
            "Rn_kip": round(Rn_wly, 3),
            "available_kip": round(avail_wly, 3),
        },
        "web_local_crippling": {
            "location": wlc_case,
            "Rn_kip": round(Rn_wlc, 3),
            "available_kip": round(avail_wlc, 3),
            "applicable": not tension_load,
        },
    }
    if tension_load:
        Rn_flb = 6.25 * Fy * (tf ** 2)
        if x_end < 10.0 * tf:
            Rn_flb *= 0.5
        avail_flb = (0.90 * Rn_flb) if basis == "LRFD" else (Rn_flb / 1.67)
        modes["flange_local_bending"] = avail_flb
        out["flange_local_bending"] = {
            "near_end_reduced": x_end < 10.0 * tf,
            "Rn_kip": round(Rn_flb, 3),
            "available_kip": round(avail_flb, 3),
        }

    gov_mode = min(modes, key=modes.get)  # type: ignore[arg-type]
    gov_cap = modes[gov_mode]
    out["governing_limit_state"] = gov_mode
    out["governing_available_kip"] = round(gov_cap, 3)

    if "Ru_kip" in spec and spec["Ru_kip"] is not None:
        Ru = abs(signed_number(spec["Ru_kip"], "web_concentrated_load.Ru_kip"))
        dcr = Ru / gov_cap
        out["Ru_kip"] = Ru
        out["dcr"] = round(dcr, 4)
        out["bearing_stiffeners_required"] = dcr > 1.0
        out["status"] = "pass" if dcr <= 1.0 else "fail"
    return out


def _monorail_hoist(spec: dict[str, Any]) -> dict[str, Any]:
    """ASCE 7 §4.9 / AISC DG 7 moving monorail/hoist beam, bottom-flange local bending, and Appendix 3 fatigue."""
    req = {"span_ft", "lifted_load_kip", "Sx_in3", "Ix_in4", "Fy_ksi"}
    opt = {
        "hoist_trolley_weight_kip", "vertical_impact_factor", "apply_impact_to_trolley",
        "lateral_force_factor", "longitudinal_force_factor", "wheel_spacing_ft",
        "beam_self_weight_klf", "Sy_in3", "E_ksi", "load_factor_live", "load_factor_dead",
        "phi_b", "deflection_limit_ratio",
        "bf_in", "tf_in", "tw_in", "wheel_edge_dist_in", "wheels_per_flange_side",
        "fatigue_cycles", "fatigue_category", "evidence",
    }
    check_keys(spec, req, req | opt, "monorail_hoist")
    L_ft = number(spec["span_ft"], "monorail_hoist.span_ft")
    L_in = L_ft * 12.0
    W_lift = number(spec["lifted_load_kip"], "monorail_hoist.lifted_load_kip")
    W_trol = number(spec.get("hoist_trolley_weight_kip", 0.0), "monorail_hoist.hoist_trolley_weight_kip", allow_zero=True)
    imp = number(spec.get("vertical_impact_factor", 0.25), "monorail_hoist.vertical_impact_factor", allow_zero=True)
    imp_trol = spec.get("apply_impact_to_trolley", False)
    if not isinstance(imp_trol, bool):
        raise InputError("monorail_hoist.apply_impact_to_trolley must be a boolean")
    lat_fac = number(spec.get("lateral_force_factor", 0.20), "monorail_hoist.lateral_force_factor", allow_zero=True)
    lon_fac = number(spec.get("longitudinal_force_factor", 0.10), "monorail_hoist.longitudinal_force_factor", allow_zero=True)
    s_ft = number(spec.get("wheel_spacing_ft", 0.0), "monorail_hoist.wheel_spacing_ft", allow_zero=True)
    w_dl = number(spec.get("beam_self_weight_klf", 0.0), "monorail_hoist.beam_self_weight_klf", allow_zero=True)
    Sx = number(spec["Sx_in3"], "monorail_hoist.Sx_in3")
    Sy = number(spec["Sy_in3"], "monorail_hoist.Sy_in3") if "Sy_in3" in spec else None
    Ix = number(spec["Ix_in4"], "monorail_hoist.Ix_in4")
    Fy = number(spec["Fy_ksi"], "monorail_hoist.Fy_ksi")
    E = number(spec.get("E_ksi", 29000.0), "monorail_hoist.E_ksi")
    lf_L = number(spec.get("load_factor_live", 1.6), "monorail_hoist.load_factor_live")
    lf_D = number(spec.get("load_factor_dead", 1.2), "monorail_hoist.load_factor_dead")
    phi_b = number(spec.get("phi_b", 0.90), "monorail_hoist.phi_b")
    defl_lim_ratio = number(spec.get("deflection_limit_ratio", 450.0), "monorail_hoist.deflection_limit_ratio")

    P_static = W_lift + W_trol
    P_impact = (1.0 + imp) * (W_lift + W_trol) if imp_trol else ((1.0 + imp) * W_lift + W_trol)
    H_lat = lat_fac * P_static
    H_lon = lon_fac * P_static

    # Exact moving dual-wheel absolute max moment & shear
    if s_ft <= 1e-9:
        M_live_svc = P_impact * L_ft / 4.0
        V_live_svc = P_impact
        M_static_svc = P_static * L_ft / 4.0
        delta_ll_in = (P_static * (L_in ** 3)) / (48.0 * E * Ix)
    else:
        if s_ft < (2.0 - math.sqrt(2.0)) * L_ft:
            M_live_svc = (P_impact / (4.0 * L_ft)) * ((L_ft - 0.5 * s_ft) ** 2)
            M_static_svc = (P_static / (4.0 * L_ft)) * ((L_ft - 0.5 * s_ft) ** 2)
        else:
            M_live_svc = 0.5 * P_impact * L_ft / 4.0
            M_static_svc = 0.5 * P_static * L_ft / 4.0
        V_live_svc = 0.5 * P_impact * (1.0 + max(0.0, 1.0 - s_ft / L_ft))
        # Symmetric straddle deflection for un-impacted static load
        if s_ft < L_ft:
            a_in = 0.5 * (L_in - s_ft * 12.0)
            delta_ll_in = ((0.5 * P_static) * a_in * (3.0 * (L_in ** 2) - 4.0 * (a_in ** 2))) / (24.0 * E * Ix)
        else:
            delta_ll_in = ((0.5 * P_static) * (L_in ** 3)) / (48.0 * E * Ix)

    M_dl_svc = w_dl * (L_ft ** 2) / 8.0
    V_dl_svc = w_dl * L_ft / 2.0
    Mu_x = lf_D * M_dl_svc + lf_L * M_live_svc
    Vu_max = lf_D * V_dl_svc + lf_L * V_live_svc
    Mu_y = lf_L * (H_lat * L_ft / 4.0 if s_ft <= 1e-9 else (
        (H_lat / (4.0 * L_ft)) * ((L_ft - 0.5 * s_ft) ** 2) if s_ft < (2.0 - math.sqrt(2.0)) * L_ft else 0.5 * H_lat * L_ft / 4.0
    ))

    # Elastic yield bending capacity (conservative lower bound without Zx; caller should also check LTB)
    phi_Mnx = phi_b * Fy * Sx / 12.0
    fb_x_u = Mu_x * 12.0 / Sx
    dcr_flex = Mu_x / phi_Mnx
    if Sy is not None:
        phi_Mny = phi_b * Fy * Sy / 12.0
        dcr_flex = (Mu_x / phi_Mnx) + (Mu_y / phi_Mny)

    defl_lim_in = L_in / defl_lim_ratio
    out: dict[str, Any] = {
        "P_static_kip": round(P_static, 3),
        "P_with_impact_kip": round(P_impact, 3),
        "H_lateral_kip": round(H_lat, 3),
        "H_longitudinal_kip": round(H_lon, 3),
        "M_live_with_impact_service_kip_ft": round(M_live_svc, 3),
        "V_live_with_impact_service_kip": round(V_live_svc, 3),
        "Mu_x_kip_ft": round(Mu_x, 3),
        "Mu_y_kip_ft": round(Mu_y, 3),
        "Vu_max_kip": round(Vu_max, 3),
        "phi_My_elastic_x_kip_ft": round(phi_Mnx, 3),
        "flexure_elastic_dcr": round(dcr_flex, 4),
        "flexure_status": "pass" if dcr_flex <= 1.0 else "fail",
        "live_load_deflection_in": round(delta_ll_in, 4),
        "deflection_limit_in": round(defl_lim_in, 4),
        "deflection_dcr": round(delta_ll_in / defl_lim_in, 4),
        "deflection_status": "pass" if delta_ll_in <= defl_lim_in else "fail",
    }

    # Underhung bottom-flange local bending (Jaramillo cantilever plate + von Mises interaction)
    if all(k in spec for k in ("bf_in", "tf_in", "tw_in")):
        bf = number(spec["bf_in"], "monorail_hoist.bf_in")
        tf = number(spec["tf_in"], "monorail_hoist.tf_in")
        tw = number(spec["tw_in"], "monorail_hoist.tw_in")
        half_flange = 0.5 * (bf - tw)
        if half_flange <= 0:
            raise InputError("monorail_hoist requires bf_in > tw_in")
        edge_dist = number(spec.get("wheel_edge_dist_in", 0.5), "monorail_hoist.wheel_edge_dist_in", allow_zero=True)
        c_lever = max(0.0, half_flange - edge_dist)
        cb_ratio = c_lever / half_flange
        Cf_loc = _interp_jaramillo_cf(cb_ratio)
        n_side = number(spec.get("wheels_per_flange_side", 2.0 if s_ft > 0 else 1.0), "monorail_hoist.wheels_per_flange_side")
        Pf_u = lf_L * P_impact / (2.0 * n_side)
        sigma_by_u = Cf_loc * Pf_u / (tf ** 2)
        sigma_vm_u = math.sqrt(fb_x_u ** 2 - fb_x_u * sigma_by_u + sigma_by_u ** 2)
        allow_vm = phi_b * Fy
        out["bottom_flange_local_bending"] = {
            "wheel_load_factored_kip": round(Pf_u, 3),
            "c_over_b": round(cb_ratio, 4),
            "jaramillo_Cf": round(Cf_loc, 4),
            "sigma_local_transverse_ksi": round(sigma_by_u, 3),
            "sigma_global_longitudinal_ksi": round(fb_x_u, 3),
            "von_mises_combined_ksi": round(sigma_vm_u, 3),
            "phi_Fy_ksi": round(allow_vm, 3),
            "dcr": round(sigma_vm_u / allow_vm, 4),
            "status": "pass" if sigma_vm_u <= allow_vm else "fail",
        }

    # AISC 360 Appendix 3 Fatigue check (service live-load stress range without impact per AISC DG 7)
    if "fatigue_cycles" in spec and spec["fatigue_cycles"] is not None:
        N_cyc = number(spec["fatigue_cycles"], "monorail_hoist.fatigue_cycles")
        cat = text(spec.get("fatigue_category", "A"), "monorail_hoist.fatigue_category").upper()
        if cat not in _FATIGUE_TABLE_A31:
            raise InputError(f"monorail_hoist.fatigue_category must be one of {sorted(_FATIGUE_TABLE_A31)}")
        Cf_fat, F_th = _FATIGUE_TABLE_A31[cat]
        F_sr = max((Cf_fat / N_cyc) ** (1.0 / 3.0), F_th)
        f_sr_actual = M_static_svc * 12.0 / Sx
        out["fatigue"] = {
            "category": cat,
            "cycles": N_cyc,
            "stress_range_actual_ksi": round(f_sr_actual, 3),
            "F_SR_allowable_ksi": round(F_sr, 3),
            "F_TH_threshold_ksi": F_th,
            "dcr": round(f_sr_actual / F_sr, 4),
            "status": "pass" if f_sr_actual <= F_sr else "fail",
        }
    return out


def check_steel_member_and_composite(data: object) -> dict[str, Any]:
    """Screen steel column/beam-column (AISC 360 Ch. E/F2/H), composite beam (Ch. I), J10 web, monorail, or multi-story ELF."""
    data = mapping(data, "input")
    allowed = {
        "member_id", "evidence", "compression", "beam_flexure_ltb", "Pt_kip", "Mcx_kip_ft", "Mcy_kip_ft",
        "Vc_kip", "load_cases", "composite_beam", "web_concentrated_load", "monorail_hoist",
        "multi_story_seismic",
    }
    check_keys(data, {"evidence"}, allowed, "input")
    active_blocks = (
        "compression", "beam_flexure_ltb", "load_cases", "composite_beam",
        "web_concentrated_load", "monorail_hoist", "multi_story_seismic",
    )
    if not any(k in data for k in active_blocks):
        raise InputError(
            "provide at least one of compression, beam_flexure_ltb, load_cases, composite_beam, "
            "web_concentrated_load, monorail_hoist or multi_story_seismic"
        )
    evidence = text(data["evidence"], "evidence")
    member_id = text(data.get("member_id", "member"), "member_id")

    comp_res = _column_compression(mapping(data["compression"], "compression")) if "compression" in data else None
    ltb_res = _beam_flexure_ltb(mapping(data["beam_flexure_ltb"], "beam_flexure_ltb")) if "beam_flexure_ltb" in data else None
    Pc = comp_res["Pc_kip"] if comp_res is not None else None
    Pt = number(data["Pt_kip"], "Pt_kip") if "Pt_kip" in data else None
    Mcx = number(data["Mcx_kip_ft"], "Mcx_kip_ft") if "Mcx_kip_ft" in data else None
    Mcy = number(data["Mcy_kip_ft"], "Mcy_kip_ft") if "Mcy_kip_ft" in data else None
    Vc = number(data["Vc_kip"], "Vc_kip") if "Vc_kip" in data else None

    comp_beam_res = _composite_beam(mapping(data["composite_beam"], "composite_beam")) if "composite_beam" in data else None
    if Mcx is None and ltb_res is not None:
        Mcx = ltb_res["Mc_kip_ft"]
    if Mcx is None and comp_beam_res is not None:
        Mcx = comp_beam_res["phi_Mn_kip_ft"]

    interaction_res = (
        _interaction_checks(sequence(data["load_cases"], "load_cases"), Pc, Pt, Mcx, Mcy, Vc)
        if "load_cases" in data else None
    )
    web_res = (
        _web_concentrated_load(mapping(data["web_concentrated_load"], "web_concentrated_load"))
        if "web_concentrated_load" in data else None
    )
    mono_res = (
        _monorail_hoist(mapping(data["monorail_hoist"], "monorail_hoist"))
        if "monorail_hoist" in data else None
    )
    elf_res = (
        _multi_story_seismic(mapping(data["multi_story_seismic"], "multi_story_seismic"))
        if "multi_story_seismic" in data else None
    )

    out: dict[str, Any] = {
        "status": "partial",
        "member_id": member_id,
        "evidence": evidence,
        "compression": comp_res,
        "interaction_cases": interaction_res,
        "composite_beam": comp_beam_res,
        "web_concentrated_load": web_res,
        "monorail_hoist": mono_res,
        "limitations": (
            "Applies AISC 360 Ch. E3/E4/E7 flexural/torsional buckling, Ch. F2 doubly-symmetric I-beam LTB, "
            "Ch. H1-1a/H1-1b axial-flexure interaction, Ch. I3.2 positive-moment composite beam strength and I_LB "
            "deflection, Ch. J10 web local yielding/crippling/flange local bending, ASCE 7 §4.9 / AISC DG 7 / "
            "Appendix 3 monorail hoist checks, and ASCE 7 §12.8 multi-story ELF & P-Delta screening. "
            "Verify compactness, web sidesway/compression buckling, deck rib factors and connections."
        ),
    }
    if ltb_res is not None:
        out["beam_flexure_ltb"] = ltb_res
    if elf_res is not None:
        out["multi_story_seismic"] = elf_res
    return out
