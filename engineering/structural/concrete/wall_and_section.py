"""General ACI 318 slender/tilt-up wall P-delta (§11.8), RC flexure/shear, and wall opening jamb checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, signed_number, text


def _beta1(fc_psi: float) -> float:
    if fc_psi <= 4000.0:
        return 0.85
    return max(0.65, 0.85 - 0.05 * ((fc_psi - 4000.0) / 1000.0))


def _flexure_phi(et: float, ey: float = 0.00207) -> tuple[float, str]:
    if et >= ey + 0.003:
        return 0.90, "tension_controlled"
    if et <= ey:
        return 0.65, "compression_controlled"
    phi = 0.65 + 0.25 * (et - ey) / 0.003
    return phi, "transition"


def _slender_wall(spec: dict[str, Any]) -> dict[str, Any]:
    """ACI 318 §11.8 slender concrete / tilt-up wall out-of-plane P-delta check (per unit strip)."""
    req = {"height_ft", "thickness_in", "d_in", "fc_psi", "fy_psi", "As_in2_per_ft", "wu_psf"}
    opt = {
        "strip_width_in", "Ec_psi", "Es_psi", "lambda_concrete", "unit_weight_pcf",
        "dead_load_factor", "Pu_roof_klf", "ledger_eccentricity_in", "Pw_mid_klf",
        "wa_service_psf", "Pa_roof_klf", "service_deflection_limit_ratio", "evidence",
    }
    check_keys(spec, req, req | opt, "slender_wall")
    lc_ft = number(spec["height_ft"], "slender_wall.height_ft")
    lc_in = lc_ft * 12.0
    h = number(spec["thickness_in"], "slender_wall.thickness_in")
    d = number(spec["d_in"], "slender_wall.d_in")
    if d >= h:
        raise InputError("slender_wall.d_in must be < thickness_in")
    b = number(spec.get("strip_width_in", 12.0), "slender_wall.strip_width_in")
    fc = number(spec["fc_psi"], "slender_wall.fc_psi")
    fy = number(spec["fy_psi"], "slender_wall.fy_psi")
    As_per_ft = number(spec["As_in2_per_ft"], "slender_wall.As_in2_per_ft")
    As = As_per_ft * (b / 12.0)
    wu_psf = number(spec["wu_psf"], "slender_wall.wu_psf", allow_zero=True)
    Ec = number(spec["Ec_psi"], "slender_wall.Ec_psi") if "Ec_psi" in spec else 57000.0 * math.sqrt(fc)
    Es = number(spec.get("Es_psi", 29000000.0), "slender_wall.Es_psi")
    lam = number(spec.get("lambda_concrete", 1.0), "slender_wall.lambda_concrete")
    gamma_c = number(spec.get("unit_weight_pcf", 150.0), "slender_wall.unit_weight_pcf")
    dl_fac = number(spec.get("dead_load_factor", 1.2), "slender_wall.dead_load_factor", allow_zero=True)

    Pu_roof_klf = number(spec.get("Pu_roof_klf", 0.0), "slender_wall.Pu_roof_klf", allow_zero=True)
    ecc = number(spec.get("ledger_eccentricity_in", 0.0), "slender_wall.ledger_eccentricity_in", allow_zero=True)
    Pw_mid_klf = (
        number(spec["Pw_mid_klf"], "slender_wall.Pw_mid_klf", allow_zero=True)
        if "Pw_mid_klf" in spec
        else dl_fac * 0.5 * (h / 12.0) * lc_ft * gamma_c / 1000.0
    )
    Pu_roof_lb = Pu_roof_klf * 1000.0 * (b / 12.0)
    Pw_mid_lb = Pw_mid_klf * 1000.0 * (b / 12.0)
    Pu_lb = Pu_roof_lb + Pw_mid_lb
    wu_lb_in = (wu_psf * (b / 12.0)) / 12.0

    # Gross section & cracking moment
    Ag = b * h
    Ig = b * (h ** 3) / 12.0
    fr = 7.5 * lam * math.sqrt(fc)
    Mcr_lb_in = fr * Ig / (0.5 * h)
    axial_ratio = Pu_lb / (fc * Ag)

    # Unmagnified midheight moment (pinned-pinned)
    Mua_lb_in = (wu_lb_in * (lc_in ** 2)) / 8.0 + 0.5 * Pu_roof_lb * ecc

    # Cracked inertia Icr per ACI 318 §11.8.3.1
    n_mod = Es / Ec
    Ase = As + (Pu_lb / fy) * (h / (2.0 * d))
    rho_g = As / Ag
    rho_e = Ase / (b * d)
    k_na = math.sqrt(2.0 * rho_e * n_mod + (rho_e * n_mod) ** 2) - rho_e * n_mod
    c_cr = k_na * d
    Icr = n_mod * Ase * ((d - c_cr) ** 2) + (b * (c_cr ** 3)) / 3.0

    # Direct P-delta magnification (ACI 318 Eq. 11.8.3.1a / 11.8.3.1b)
    Kb = (48.0 * Ec * Icr) / (5.0 * (lc_in ** 2))
    denom = 1.0 - Pu_lb / (0.75 * Kb)
    if denom <= 0.0:
        return {
            "status": "fail_p_delta_instability",
            "axial_stress_ratio_Pu_over_fcAg": round(axial_ratio, 5),
            "exceeds_0p06_fcAg_limit": axial_ratio > 0.06,
            "Icr_in4": round(Icr, 3),
            "Kb_lb_per_in": round(Kb, 2),
            "note": "Pu >= 0.75 * Kb: slender wall fails P-delta stability.",
        }
    Mu_lb_in = Mua_lb_in / denom
    delta_u_in = (5.0 * Mu_lb_in * (lc_in ** 2)) / (0.75 * 48.0 * Ec * Icr)
    magnifier = Mu_lb_in / Mua_lb_in if Mua_lb_in > 0 else 1.0

    # Nominal flexural strength (ACI 318 §11.8.3.1 / Ch. 22)
    a = (Ase * fy) / (0.85 * fc * b)
    beta1 = _beta1(fc)
    c_u = a / beta1
    et = 0.003 * (d - c_u) / c_u if c_u > 0 else 0.05
    phi, control_mode = _flexure_phi(et, fy / Es)
    Mn_lb_in = Ase * fy * (d - 0.5 * a)
    phi_Mn_lb_in = phi * Mn_lb_in
    dcr = Mu_lb_in / phi_Mn_lb_in
    cracking_check_pass = phi_Mn_lb_in >= Mcr_lb_in

    out: dict[str, Any] = {
        "strip_width_in": b,
        "slenderness_lc_over_h": round(lc_in / h, 2),
        "Pu_midheight_kip": round(Pu_lb / 1000.0, 4),
        "axial_stress_ratio_Pu_over_fcAg": round(axial_ratio, 5),
        "exceeds_0p06_fcAg_limit": axial_ratio > 0.06,
        "rho_gross": round(rho_g, 5),
        "Ase_in2": round(Ase, 4),
        "Icr_in4": round(Icr, 3),
        "Mcr_kip_ft": round(Mcr_lb_in / 12000.0, 4),
        "Mua_kip_ft": round(Mua_lb_in / 12000.0, 4),
        "p_delta_magnifier": round(magnifier, 4),
        "Mu_kip_ft": round(Mu_lb_in / 12000.0, 4),
        "delta_u_in": round(delta_u_in, 4),
        "stress_block_a_in": round(a, 4),
        "net_tensile_strain_et": round(et, 5),
        "phi": round(phi, 4),
        "section_control": control_mode,
        "phi_Mn_kip_ft": round(phi_Mn_lb_in / 12000.0, 4),
        "phi_Mn_ge_Mcr": cracking_check_pass,
        "flexural_dcr": round(dcr, 4),
        "status": "pass" if (dcr <= 1.0 and cracking_check_pass and axial_ratio <= 0.06) else "fail",
    }

    # Optional service-level deflection check (ACI 318 §11.8.4)
    if "wa_service_psf" in spec and spec["wa_service_psf"] is not None:
        wa_psf = number(spec["wa_service_psf"], "slender_wall.wa_service_psf", allow_zero=True)
        Pa_roof_lb = number(spec.get("Pa_roof_klf", Pu_roof_klf / 1.4), "slender_wall.Pa_roof_klf", allow_zero=True) * 1000.0 * (b / 12.0)
        Pa_mid_lb = Pa_roof_lb + 0.5 * (h / 12.0) * lc_ft * gamma_c * (b / 12.0)
        wa_lb_in = (wa_psf * (b / 12.0)) / 12.0
        Ma_unmag = (wa_lb_in * (lc_in ** 2)) / 8.0 + 0.5 * Pa_roof_lb * ecc
        delta_cr = (5.0 * Mcr_lb_in * (lc_in ** 2)) / (48.0 * Ec * Ig)
        delta_n = (5.0 * Mn_lb_in * (lc_in ** 2)) / (48.0 * Ec * Icr)
        # Iterate service P-delta Ma = Ma_unmag + Pa_mid * delta_s
        ds = 0.0
        for _ in range(30):
            Ma = Ma_unmag + Pa_mid_lb * ds
            if Ma <= Mcr_lb_in:
                ds_new = (Ma / Mcr_lb_in) * delta_cr if Mcr_lb_in > 0 else 0.0
            else:
                ds_new = delta_cr + ((Ma - Mcr_lb_in) / max(Mn_lb_in - Mcr_lb_in, 1e-6)) * (delta_n - delta_cr)
            if abs(ds_new - ds) < 1e-6:
                ds = ds_new
                break
            ds = ds_new
        lim_ratio = number(spec.get("service_deflection_limit_ratio", 150.0), "slender_wall.service_deflection_limit_ratio")
        lim_in = lc_in / lim_ratio
        out["service_deflection"] = {
            "Ma_service_kip_ft": round((Ma_unmag + Pa_mid_lb * ds) / 12000.0, 4),
            "delta_s_in": round(ds, 4),
            "limit_in": round(lim_in, 4),
            "dcr": round(ds / lim_in, 4),
            "status": "pass" if ds <= lim_in else "fail",
        }
    return out


def _rc_section(spec: dict[str, Any]) -> dict[str, Any]:
    """General ACI 318 rectangular RC section flexure and one-way shear check."""
    req = {"b_in", "h_in", "d_in", "fc_psi", "fy_psi", "As_in2"}
    opt = {
        "lambda_concrete", "Mu_kip_ft", "Vu_kip", "Nu_kip",
        "Av_in2", "s_stirrup_in", "fyt_psi", "phi_v", "evidence",
    }
    check_keys(spec, req, req | opt, "rc_section")
    b = number(spec["b_in"], "rc_section.b_in")
    h = number(spec["h_in"], "rc_section.h_in")
    d = number(spec["d_in"], "rc_section.d_in")
    if d >= h:
        raise InputError("rc_section.d_in must be < h_in")
    fc = number(spec["fc_psi"], "rc_section.fc_psi")
    fy = number(spec["fy_psi"], "rc_section.fy_psi")
    As = number(spec["As_in2"], "rc_section.As_in2")
    lam = number(spec.get("lambda_concrete", 1.0), "rc_section.lambda_concrete")
    phi_v = number(spec.get("phi_v", 0.75), "rc_section.phi_v")

    a = (As * fy) / (0.85 * fc * b)
    beta1 = _beta1(fc)
    c = a / beta1
    et = 0.003 * (d - c) / c if c > 0 else 0.05
    phi_b, ctrl = _flexure_phi(et, fy / 29000000.0)
    Mn_kip_ft = As * fy * (d - 0.5 * a) / 12000.0
    phi_Mn_kip_ft = phi_b * Mn_kip_ft
    rho = As / (b * d)
    rho_min = max(3.0 * math.sqrt(fc) / fy, 200.0 / fy)

    # One-way shear (ACI 318 §22.5.5)
    Nu_lb = signed_number(spec.get("Nu_kip", 0.0), "rc_section.Nu_kip") * 1000.0
    Ag = b * h
    axial_term = min(Nu_lb / (6.0 * Ag), 0.05 * fc) if Nu_lb >= 0 else (Nu_lb / (3.0 * Ag))
    Vc_lb = max(0.0, (2.0 * lam * math.sqrt(fc) + axial_term) * b * d)
    Vs_lb = 0.0
    if "Av_in2" in spec and "s_stirrup_in" in spec:
        Av = number(spec["Av_in2"], "rc_section.Av_in2")
        s = number(spec["s_stirrup_in"], "rc_section.s_stirrup_in")
        fyt = number(spec.get("fyt_psi", fy), "rc_section.fyt_psi")
        Vs_max = 8.0 * math.sqrt(fc) * b * d
        Vs_lb = min(Av * fyt * d / s, Vs_max)
    phi_Vn_kip = phi_v * (Vc_lb + Vs_lb) / 1000.0

    out: dict[str, Any] = {
        "rho": round(rho, 5),
        "rho_min_beam": round(rho_min, 5),
        "stress_block_a_in": round(a, 4),
        "net_tensile_strain_et": round(et, 5),
        "phi_b": round(phi_b, 4),
        "section_control": ctrl,
        "Mn_kip_ft": round(Mn_kip_ft, 3),
        "phi_Mn_kip_ft": round(phi_Mn_kip_ft, 3),
        "Vc_kip": round(Vc_lb / 1000.0, 3),
        "Vs_kip": round(Vs_lb / 1000.0, 3),
        "phi_Vn_kip": round(phi_Vn_kip, 3),
    }
    if "Mu_kip_ft" in spec:
        Mu = abs(signed_number(spec["Mu_kip_ft"], "rc_section.Mu_kip_ft"))
        out["Mu_kip_ft"] = Mu
        out["flexure_dcr"] = round(Mu / phi_Mn_kip_ft, 4)
        out["flexure_status"] = "pass" if Mu <= phi_Mn_kip_ft else "fail"
    if "Vu_kip" in spec:
        Vu = abs(signed_number(spec["Vu_kip"], "rc_section.Vu_kip"))
        out["Vu_kip"] = Vu
        out["shear_dcr"] = round(Vu / phi_Vn_kip, 4) if phi_Vn_kip > 0 else None
        out["shear_status"] = "pass" if Vu <= phi_Vn_kip else "fail"
    return out


def _wall_opening(spec: dict[str, Any]) -> dict[str, Any]:
    """ACI 318 §11.7.5 shear wall opening interrupted-bar replacement & jamb/chord force check."""
    req = {"wall_thickness_in", "fc_psi", "fy_psi", "As_vert_in2_per_ft", "As_horiz_in2_per_ft"}
    opt = {
        "opening_width_in", "opening_height_in", "opening_diameter_in",
        "Vu_across_opening_kip", "Pu_per_ft_klf", "jamb_bar_diameter_in",
        "provided_jamb_As_each_side_in2", "provided_header_As_each_face_in2", "evidence",
    }
    check_keys(spec, req, req | opt, "wall_opening")
    t = number(spec["wall_thickness_in"], "wall_opening.wall_thickness_in")
    fc = number(spec["fc_psi"], "wall_opening.fc_psi")
    fy = number(spec["fy_psi"], "wall_opening.fy_psi")
    As_v_ft = number(spec["As_vert_in2_per_ft"], "wall_opening.As_vert_in2_per_ft")
    As_h_ft = number(spec["As_horiz_in2_per_ft"], "wall_opening.As_horiz_in2_per_ft")

    if "opening_diameter_in" in spec:
        diam = number(spec["opening_diameter_in"], "wall_opening.opening_diameter_in")
        w_open = h_open = diam
    elif "opening_width_in" in spec and "opening_height_in" in spec:
        w_open = number(spec["opening_width_in"], "wall_opening.opening_width_in")
        h_open = number(spec["opening_height_in"], "wall_opening.opening_height_in")
    else:
        raise InputError("wall_opening requires opening_diameter_in or both opening_width_in and opening_height_in")

    As_v_interrupted = As_v_ft * (w_open / 12.0)
    As_h_interrupted = As_h_ft * (h_open / 12.0)
    # Replace at least half of interrupted steel on each side + ACI 318 §11.7.5 min 2-#5 (0.62 in^2) for t >= 10 in
    min_trim_code = 0.62 if t >= 10.0 else 0.31
    req_jamb_replace = max(0.5 * As_v_interrupted, min_trim_code)
    req_header_replace = max(0.5 * As_h_interrupted, min_trim_code)

    out: dict[str, Any] = {
        "opening_width_in": w_open,
        "opening_height_in": h_open,
        "As_vert_interrupted_in2": round(As_v_interrupted, 4),
        "As_horiz_interrupted_in2": round(As_h_interrupted, 4),
        "min_jamb_As_replacement_each_side_in2": round(req_jamb_replace, 4),
        "min_header_As_replacement_top_bottom_in2": round(req_header_replace, 4),
    }

    req_jamb_total = req_jamb_replace
    if "Vu_across_opening_kip" in spec:
        Vu = abs(signed_number(spec["Vu_across_opening_kip"], "wall_opening.Vu_across_opening_kip"))
        # Local strut-and-tie / chord couple around opening: T_chord = Vu * (h_open / w_open) or Vu * 0.5
        T_jamb_kip = Vu * (h_open / max(w_open, 1.0))
        As_jamb_chord = (T_jamb_kip * 1000.0) / (0.90 * fy)
        As_header_chord = (Vu * 1000.0) / (0.90 * fy)
        req_jamb_total = max(req_jamb_replace, As_jamb_chord)
        out["chord_demands"] = {
            "Vu_across_opening_kip": Vu,
            "jamb_chord_tension_kip": round(T_jamb_kip, 3),
            "As_jamb_chord_in2": round(As_jamb_chord, 4),
            "As_header_drag_in2": round(As_header_chord, 4),
            "governing_jamb_As_each_side_in2": round(req_jamb_total, 4),
            "governing_header_As_each_side_in2": round(max(req_header_replace, As_header_chord), 4),
        }

    # Simplified tension development length ld (ACI 318 §25.4.2.3, #6 and smaller vs #7 and larger)
    db = number(spec.get("jamb_bar_diameter_in", 0.625), "wall_opening.jamb_bar_diameter_in")
    denom_ld = 25.0 if db <= 0.75 else 20.0
    ld_in = max(12.0, (fy / (denom_ld * math.sqrt(fc))) * db)
    out["estimated_bar_extension_ld_in"] = round(ld_in, 2)

    if "provided_jamb_As_each_side_in2" in spec:
        prov = number(spec["provided_jamb_As_each_side_in2"], "wall_opening.provided_jamb_As_each_side_in2")
        out["jamb_status"] = "pass" if prov >= req_jamb_total else "fail"
    if "provided_header_As_each_face_in2" in spec:
        prov_h = number(spec["provided_header_As_each_face_in2"], "wall_opening.provided_header_As_each_face_in2")
        gov_h = out.get("chord_demands", {}).get("governing_header_As_each_side_in2", req_header_replace)
        out["header_status"] = "pass" if prov_h >= gov_h else "fail"
    return out


def _shear_wall_inplane(spec: dict[str, Any]) -> dict[str, Any]:
    """ACI 318-19 §18.10 in-plane shear capacity, special/ordinary boundary-element triggers & confinement."""
    req = {"lw_in", "hw_in", "tw_in", "fc_psi", "fy_psi", "rho_t"}
    opt = {
        "rho_l", "lambda_concrete", "Vu_kip", "Pu_kip", "Mu_kip_ft",
        "c_na_in", "delta_u_in", "hu_story_in", "phi_v", "special_wall",
        "fyt_psi", "cover_in", "b_boundary_in", "rho_boundary_long", "evidence",
    }
    check_keys(spec, req, req | opt, "shear_wall_inplane")
    lw = number(spec["lw_in"], "shear_wall_inplane.lw_in")
    hw = number(spec["hw_in"], "shear_wall_inplane.hw_in")
    tw = number(spec["tw_in"], "shear_wall_inplane.tw_in")
    fc = number(spec["fc_psi"], "shear_wall_inplane.fc_psi")
    fy = number(spec["fy_psi"], "shear_wall_inplane.fy_psi")
    rho_t = number(spec["rho_t"], "shear_wall_inplane.rho_t", allow_zero=True)
    rho_l = number(spec["rho_l"], "shear_wall_inplane.rho_l", allow_zero=True) if "rho_l" in spec else None
    lam = number(spec.get("lambda_concrete", 1.0), "shear_wall_inplane.lambda_concrete")
    special = spec.get("special_wall", True)
    if not isinstance(special, bool):
        raise InputError("shear_wall_inplane.special_wall must be a boolean")
    phi_v = number(spec.get("phi_v", 0.75), "shear_wall_inplane.phi_v")
    fyt = number(spec.get("fyt_psi", fy), "shear_wall_inplane.fyt_psi")
    cover = number(spec.get("cover_in", 1.5), "shear_wall_inplane.cover_in")
    b_be = number(spec.get("b_boundary_in", tw), "shear_wall_inplane.b_boundary_in")

    # In-plane shear strength (ACI 318 §18.10.4.1)
    Acv = lw * tw
    aspect = hw / lw
    if aspect <= 1.5:
        alpha_c = 3.0
    elif aspect >= 2.0:
        alpha_c = 2.0
    else:
        alpha_c = 3.0 - 2.0 * (aspect - 1.5)

    Vn_raw_lb = Acv * (alpha_c * lam * math.sqrt(fc) + rho_t * fy)
    Vn_max_group_lb = 8.0 * Acv * math.sqrt(fc)
    Vn_max_single_lb = 10.0 * Acv * math.sqrt(fc)
    Vn_lb = min(Vn_raw_lb, Vn_max_group_lb)
    phi_Vn_kip = phi_v * Vn_lb / 1000.0

    min_web_ok = rho_t >= 0.0025 and (rho_l is None or rho_l >= 0.0025)
    squat_rho_l_ok = True if (aspect > 2.0 or rho_l is None) else (rho_l >= rho_t)

    out: dict[str, Any] = {
        "Acv_in2": round(Acv, 2),
        "aspect_hw_over_lw": round(aspect, 3),
        "alpha_c": round(alpha_c, 3),
        "Vn_unbounded_kip": round(Vn_raw_lb / 1000.0, 2),
        "Vn_max_8sqrt_kip": round(Vn_max_group_lb / 1000.0, 2),
        "Vn_max_10sqrt_kip": round(Vn_max_single_lb / 1000.0, 2),
        "phi_Vn_kip": round(phi_Vn_kip, 2),
        "rho_t_min_0p0025_pass": rho_t >= 0.0025,
        "min_web_steel_pass": min_web_ok and squat_rho_l_ok,
    }

    Vu = abs(signed_number(spec["Vu_kip"], "shear_wall_inplane.Vu_kip")) if "Vu_kip" in spec else None
    if Vu is not None:
        two_curtains_req = (Vu * 1000.0) > (2.0 * Acv * lam * math.sqrt(fc)) or (hw / lw >= 2.0 and (Vu * 1000.0) > Acv * lam * math.sqrt(fc))
        out["Vu_kip"] = Vu
        out["shear_dcr"] = round(Vu / phi_Vn_kip, 4) if phi_Vn_kip > 0 else None
        out["shear_status"] = "pass" if Vu <= phi_Vn_kip else "fail"
        out["two_curtains_required"] = two_curtains_req

    # Boundary element triggers (ACI 318 §18.10.6.2 displacement & §18.10.6.3 stress)
    be: dict[str, Any] = {}
    sbe_required_disp = None
    sbe_required_stress = None
    c_na = number(spec["c_na_in"], "shear_wall_inplane.c_na_in") if "c_na_in" in spec else None

    if c_na is not None and "delta_u_in" in spec:
        du = number(spec["delta_u_in"], "shear_wall_inplane.delta_u_in", allow_zero=True)
        drift_eff = max(du / hw, 0.005)
        c_limit = lw / (600.0 * 1.5 * drift_eff)
        sbe_required_disp = c_na >= c_limit
        be["displacement_method_18_10_6_2"] = {
            "c_na_in": round(c_na, 3),
            "drift_ratio_effective": round(drift_eff, 5),
            "c_limit_in": round(c_limit, 3),
            "special_boundary_element_required": sbe_required_disp,
        }

    Mu_kip_ft = abs(signed_number(spec["Mu_kip_ft"], "shear_wall_inplane.Mu_kip_ft")) if "Mu_kip_ft" in spec else None
    Pu_kip = signed_number(spec.get("Pu_kip", 0.0), "shear_wall_inplane.Pu_kip")
    if Mu_kip_ft is not None:
        Ig = tw * (lw ** 3) / 12.0
        sigma_c_psi = (Pu_kip * 1000.0) / Acv + (Mu_kip_ft * 12000.0) * (0.5 * lw) / Ig
        sbe_required_stress = sigma_c_psi >= 0.20 * fc
        be["stress_method_18_10_6_3"] = {
            "sigma_c_psi": round(sigma_c_psi, 2),
            "trigger_0p20_fc_psi": round(0.20 * fc, 2),
            "discontinue_0p15_fc_psi": round(0.15 * fc, 2),
            "special_boundary_element_required": sbe_required_stress,
        }

    # SBE dimensions & confinement steel (ACI 318 §18.10.6.4 & Table 18.10.6.4(f))
    ash_over_sbc_min = 0.09 * fc / fyt
    if c_na is not None:
        l_be = max(c_na - 0.10 * lw, 0.5 * c_na)
        be["sbe_horizontal_length_in"] = round(l_be, 3)
        if Mu_kip_ft is not None and Vu is not None and Vu > 0:
            be["sbe_vertical_height_in"] = round(max(lw, (Mu_kip_ft * 12.0) / (4.0 * Vu)), 3)
        if "hu_story_in" in spec:
            hu = number(spec["hu_story_in"], "shear_wall_inplane.hu_story_in")
            min_b = hu / 16.0
            be["min_boundary_thickness_hu_over_16_in"] = round(min_b, 3)
            be["boundary_thickness_pass"] = b_be >= min_b
        Ag_be = b_be * l_be
        bc_b = b_be - 2.0 * cover
        bc_l = l_be - 2.0 * cover
        if bc_b > 0 and bc_l > 0:
            Ach_be = bc_b * bc_l
            ash_eq_a = 0.30 * (Ag_be / Ach_be - 1.0) * (fc / fyt)
            ash_gov = max(ash_over_sbc_min, ash_eq_a)
            be["confinement_Ash_over_sbc_min"] = round(ash_gov, 5)
            be["confinement_governing_term"] = "0.3*(Ag/Ach-1)*fc/fyt" if ash_eq_a > ash_over_sbc_min else "0.09*fc/fyt"
        else:
            be["confinement_Ash_over_sbc_min"] = round(ash_over_sbc_min, 5)
    else:
        be["confinement_Ash_over_sbc_floor_0p09"] = round(ash_over_sbc_min, 5)

    if "rho_boundary_long" in spec:
        rho_be = number(spec["rho_boundary_long"], "shear_wall_inplane.rho_boundary_long", allow_zero=True)
        limit_obe = 400.0 / fy
        be["ordinary_boundary_ties_required_18_10_6_5"] = rho_be > limit_obe
        be["ordinary_boundary_rho_limit"] = round(limit_obe, 5)

    out["boundary_element"] = be
    return out


def check_concrete_wall_and_section(data: object) -> dict[str, Any]:
    """Screen ACI 318 slender wall P-delta (§11.8), RC flexure/shear, wall opening jambs, and/or in-plane shear wall (§18.10)."""
    data = mapping(data, "input")
    allowed = {"element_id", "evidence", "slender_wall", "rc_section", "wall_opening", "shear_wall_inplane"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("slender_wall", "rc_section", "wall_opening", "shear_wall_inplane")):
        raise InputError("provide at least one of slender_wall, rc_section, wall_opening or shear_wall_inplane")
    return {
        "status": "partial",
        "element_id": text(data.get("element_id", "concrete_element"), "element_id"),
        "evidence": text(data["evidence"], "evidence"),
        "slender_wall": _slender_wall(mapping(data["slender_wall"], "slender_wall")) if "slender_wall" in data else None,
        "rc_section": _rc_section(mapping(data["rc_section"], "rc_section")) if "rc_section" in data else None,
        "wall_opening": _wall_opening(mapping(data["wall_opening"], "wall_opening")) if "wall_opening" in data else None,
        "shear_wall_inplane": (
            _shear_wall_inplane(mapping(data["shear_wall_inplane"], "shear_wall_inplane"))
            if "shear_wall_inplane" in data else None
        ),
        "limitations": (
            "Applies ACI 318 §11.8 out-of-plane slender wall P-delta, Ch. 22 rectangular section flexure/shear, "
            "§11.7.5 opening interrupted-bar/chord checks, and §18.10 in-plane shear wall capacity & boundary-element "
            "triggers/confinement. Verify shear-friction sliding at construction joints, flexural P-M interaction for "
            "neutral axis c, crosstie spacing hx, diagonal corner bars, and top-bar/epoxy ld factors independently."
        ),
    }
