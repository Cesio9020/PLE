"""General FHWA GEC-11 / AASHTO LRFD Mechanically Stabilized Earth (MSE) & retaining wall stability checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _mononobe_okabe_kae(phi_deg: float, delta_deg: float, kh: float, kv: float, beta_deg: float = 0.0) -> tuple[float, float]:
    """Exact Mononobe-Okabe active seismic earth pressure coefficient K_ae for a vertical wall back (theta=0)."""
    phi = math.radians(phi_deg)
    delta = math.radians(delta_deg)
    beta = math.radians(beta_deg)
    psi = math.atan2(kh, max(1.0 - kv, 1e-6))
    if phi - beta - psi <= 1e-6:
        raise InputError(
            f"Mononobe-Okabe unstable slope/seismic state: phi ({phi_deg} deg) <= beta ({beta_deg} deg) + psi ({math.degrees(psi):.2f} deg)"
        )
    num = (math.cos(phi - psi) ** 2)
    denom_sqrt = math.sqrt(
        (math.sin(phi + delta) * math.sin(phi - psi - beta))
        / max(math.cos(delta + psi) * math.cos(beta), 1e-9)
    )
    den = math.cos(psi) * math.cos(delta + psi) * ((1.0 + denom_sqrt) ** 2)
    return num / den, math.degrees(psi)


def _rankine_ka(phi_deg: float, beta_deg: float = 0.0) -> float:
    phi = math.radians(phi_deg)
    beta = math.radians(beta_deg)
    if beta <= 1e-9:
        return math.tan(math.radians(45.0 - 0.5 * phi_deg)) ** 2
    if beta >= phi:
        raise InputError("backfill slope angle beta_deg must be < retained soil phi_deg")
    cb = math.cos(beta)
    cp = math.cos(phi)
    rad = math.sqrt(max(0.0, cb * cb - cp * cp))
    return cb * (cb - rad) / (cb + rad)


def check_mse_wall(data: object) -> dict[str, Any]:
    """Verify MSE retaining wall external stability (static + Mononobe-Okabe seismic) and internal geogrid/strip layers."""
    data = mapping(data, "input")
    req = {
        "evidence", "wall_height_ft", "reinforcement_length_ft",
        "reinforced_gamma_pcf", "reinforced_phi_deg",
        "retained_gamma_pcf", "retained_phi_deg",
    }
    opt = {
        "wall_id", "backfill_slope_deg", "surcharge_psf",
        "foundation_phi_deg", "foundation_cohesion_psf", "q_allow_ksf", "q_allow_seismic_factor",
        "interface_friction_deg", "min_sliding_fs", "min_overturning_fs", "max_eccentricity_ratio",
        "pga_g", "kh", "kv", "min_sliding_fs_seismic", "min_overturning_fs_seismic",
        "reinforcement_type", "layers",
    }
    check_keys(data, req, req | opt, "input")
    evidence = text(data["evidence"], "evidence")
    wid = text(data.get("wall_id", "mse_wall"), "wall_id")
    H = number(data["wall_height_ft"], "wall_height_ft")
    L = number(data["reinforcement_length_ft"], "reinforcement_length_ft")
    g_r = number(data["reinforced_gamma_pcf"], "reinforced_gamma_pcf")
    phi_r = number(data["reinforced_phi_deg"], "reinforced_phi_deg")
    g_b = number(data["retained_gamma_pcf"], "retained_gamma_pcf")
    phi_b = number(data["retained_phi_deg"], "retained_phi_deg")
    beta = number(data.get("backfill_slope_deg", 0.0), "backfill_slope_deg", allow_zero=True)
    q_sur = number(data.get("surcharge_psf", 0.0), "surcharge_psf", allow_zero=True)

    phi_f = number(data.get("foundation_phi_deg", min(phi_r, phi_b)), "foundation_phi_deg")
    c_f = number(data.get("foundation_cohesion_psf", 0.0), "foundation_cohesion_psf", allow_zero=True)
    delta_base = number(data.get("interface_friction_deg", min(phi_r, phi_f)), "interface_friction_deg")
    q_allow_ksf = number(data["q_allow_ksf"], "q_allow_ksf") if "q_allow_ksf" in data else None
    q_seis_fac = number(data.get("q_allow_seismic_factor", 1.33), "q_allow_seismic_factor")

    min_fs_sl = number(data.get("min_sliding_fs", 1.5), "min_sliding_fs")
    min_fs_ot = number(data.get("min_overturning_fs", 2.0), "min_overturning_fs")
    max_e_ratio = number(data.get("max_eccentricity_ratio", 1.0 / 6.0), "max_eccentricity_ratio")

    Ka_b = _rankine_ka(phi_b, beta)
    Ka_r = _rankine_ka(phi_r, 0.0)

    # Reinforced block weight (per ft of wall) + sloped wedge above block if beta > 0
    W1 = g_r * H * L
    h_slope = L * math.tan(math.radians(beta))
    W2 = 0.5 * g_b * L * h_slope
    W_sur = q_sur * L
    V_total = W1 + W2 + W_sur  # lb/ft (for bearing)
    V_res = W1 + W2  # exclude live surcharge from stabilizing resistance per FHWA GEC-11

    H_eff = H + h_slope
    Pa_soil = 0.5 * Ka_b * g_b * (H_eff ** 2)
    Pa_sur = Ka_b * q_sur * H_eff
    # Horizontal & vertical components on back of reinforced zone (inclined at beta)
    cos_b = math.cos(math.radians(beta))
    sin_b = math.sin(math.radians(beta))
    Fh_static = (Pa_soil + Pa_sur) * cos_b
    Fv_static = (Pa_soil + Pa_sur) * sin_b

    # Sliding (static)
    V_slide = V_res + Fv_static
    R_slide = V_slide * math.tan(math.radians(delta_base)) + c_f * L
    fs_sl_static = R_slide / Fh_static if Fh_static > 0 else math.inf

    # Overturning about toe (static)
    M_res_static = W1 * (0.5 * L) + W2 * ((2.0 / 3.0) * L) + Fv_static * L
    M_ot_static = (Pa_soil * cos_b) * (H_eff / 3.0) + (Pa_sur * cos_b) * (0.5 * H_eff)
    fs_ot_static = M_res_static / M_ot_static if M_ot_static > 0 else math.inf

    # Eccentricity & Meyerhof equivalent uniform bearing (static)
    V_brg = V_total + Fv_static
    M_net = (M_res_static + W_sur * 0.5 * L) - M_ot_static
    x_bar = M_net / V_brg
    e_static = 0.5 * L - x_bar
    q_meyerhof_ksf = (V_brg / max(L - 2.0 * max(0.0, e_static), 1e-6)) / 1000.0 if e_static < 0.5 * L else math.inf
    brg_ok_static = (q_allow_ksf is None) or (q_meyerhof_ksf <= q_allow_ksf)

    ext_static: dict[str, Any] = {
        "L_over_H": round(L / H, 3),
        "Ka_retained": round(Ka_b, 4),
        "Fh_driving_lb_per_ft": round(Fh_static, 1),
        "sliding_fs": round(fs_sl_static, 3),
        "sliding_status": "pass" if fs_sl_static >= min_fs_sl else "fail",
        "overturning_fs": round(fs_ot_static, 3),
        "overturning_status": "pass" if fs_ot_static >= min_fs_ot else "fail",
        "eccentricity_ft": round(e_static, 3),
        "e_over_L": round(e_static / L, 4),
        "eccentricity_status": "pass" if abs(e_static) <= max_e_ratio * L else "fail",
        "q_meyerhof_ksf": round(q_meyerhof_ksf, 3) if math.isfinite(q_meyerhof_ksf) else None,
        "bearing_status": "pass" if brg_ok_static else "fail",
    }

    # --- OPTIONAL SEISMIC EXTERNAL STABILITY (FHWA GEC-11 / Mononobe-Okabe) ---
    ext_seismic = None
    if "kh" in data or "pga_g" in data:
        if "kh" in data:
            kh = number(data["kh"], "kh", allow_zero=True)
        else:
            pga = number(data["pga_g"], "pga_g", allow_zero=True)
            # FHWA GEC-11 / AASHTO: kh = 0.5 * A_m (conservative site-adjusted kh = 0.5 * pga)
            kh = 0.5 * pga
        kv = number(data.get("kv", 0.0), "kv", allow_zero=True)
        Kae, psi_deg = _mononobe_okabe_kae(phi_b, beta, kh, kv, beta)
        dKae = max(0.0, Kae - Ka_b)
        Pae_inc = 0.5 * dKae * g_b * (H_eff ** 2)  # dynamic earth thrust increment at 0.6 H
        Pir = kh * W1  # inertial force of reinforced mass at 0.5 H (FHWA GEC-11 uses 0.5*Pir + Pae or full Pir)
        Fh_seis = Fh_static + Pae_inc * cos_b + Pir
        V_seis = max(0.0, V_res * (1.0 - kv) + (Pa_soil + Pa_sur + Pae_inc) * sin_b)
        R_sl_seis = V_seis * math.tan(math.radians(delta_base)) + c_f * L
        fs_sl_s = R_sl_seis / Fh_seis if Fh_seis > 0 else math.inf

        M_ot_s = M_ot_static + (Pae_inc * cos_b) * (0.6 * H_eff) + Pir * (0.5 * H)
        M_res_s = (W1 * (0.5 * L) + W2 * ((2.0 / 3.0) * L)) * (1.0 - kv) + (Pa_soil + Pa_sur + Pae_inc) * sin_b * L
        fs_ot_s = M_res_s / M_ot_s if M_ot_s > 0 else math.inf

        V_brg_s = V_seis + W_sur
        e_s = 0.5 * L - ((M_res_s + W_sur * 0.5 * L - M_ot_s) / max(V_brg_s, 1e-6))
        q_seis_ksf = (V_brg_s / max(L - 2.0 * max(0.0, e_s), 1e-6)) / 1000.0 if e_s < 0.5 * L else math.inf
        min_sl_s = number(data.get("min_sliding_fs_seismic", 1.1), "min_sliding_fs_seismic")
        min_ot_s = number(data.get("min_overturning_fs_seismic", 1.5), "min_overturning_fs_seismic")
        q_lim_s = (q_allow_ksf * q_seis_fac) if q_allow_ksf is not None else None
        ext_seismic = {
            "kh": round(kh, 4), "kv": round(kv, 4), "psi_deg": round(psi_deg, 2),
            "Kae": round(Kae, 4), "delta_Kae": round(dKae, 4),
            "Pae_increment_lb_per_ft": round(Pae_inc, 1),
            "Pir_inertial_lb_per_ft": round(Pir, 1),
            "Fh_seismic_lb_per_ft": round(Fh_seis, 1),
            "sliding_fs": round(fs_sl_s, 3),
            "sliding_status": "pass" if fs_sl_s >= min_sl_s else "fail",
            "overturning_fs": round(fs_ot_s, 3),
            "overturning_status": "pass" if fs_ot_s >= min_ot_s else "fail",
            "eccentricity_ft": round(e_s, 3),
            "eccentricity_status": "pass" if abs(e_s) <= (L / 3.0) else "fail",
            "q_meyerhof_ksf": round(q_seis_ksf, 3) if math.isfinite(q_seis_ksf) else None,
            "bearing_status": "pass" if (q_lim_s is None or q_seis_ksf <= q_lim_s) else "fail",
        }

    # --- OPTIONAL INTERNAL STABILITY (Geogrid / Strip Rupture & Pullout per FHWA GEC-11) ---
    internal_out = None
    if "layers" in data:
        rtype = text(data.get("reinforcement_type", "geogrid"), "reinforcement_type").lower()
        if rtype not in ("geogrid", "steel_strip"):
            raise InputError("reinforcement_type must be geogrid or steel_strip")
        tan_phi_r = math.tan(math.radians(phi_r))
        tan_45_phi2 = math.tan(math.radians(45.0 + 0.5 * phi_r))
        layer_rows: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(data["layers"], "layers")):
            lbl = f"layers[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"depth_z_ft", "spacing_sv_ft", "T_al_lb_per_ft"},
                {"id", "depth_z_ft", "spacing_sv_ft", "T_al_lb_per_ft", "length_ft",
                 "F_star", "alpha_scale", "Rc_coverage", "min_pullout_fs", "min_rupture_fs"},
                lbl,
            )
            z = number(item["depth_z_ft"], f"{lbl}.depth_z_ft")
            if z > H + 1e-6:
                raise InputError(f"{lbl}.depth_z_ft ({z}) exceeds wall_height_ft ({H})")
            sv = number(item["spacing_sv_ft"], f"{lbl}.spacing_sv_ft")
            Tal = number(item["T_al_lb_per_ft"], f"{lbl}.T_al_lb_per_ft")
            Li = number(item.get("length_ft", L), f"{lbl}.length_ft")
            Rc = number(item.get("Rc_coverage", 1.0), f"{lbl}.Rc_coverage")
            min_po_fs = number(item.get("min_pullout_fs", 1.5), f"{lbl}.min_pullout_fs")
            min_rup_fs = number(item.get("min_rupture_fs", 1.0), f"{lbl}.min_rupture_fs")

            # Kr / Ka ratio per FHWA GEC-11 Fig. 4-10
            if rtype == "geogrid":
                kr_ratio = 1.0
                # Rankine active wedge width from facing at depth z: La = (H - z) / tan(45 + phi/2)
                La = (H - z) / tan_45_phi2
                f_star_def = 0.8 * tan_phi_r
                alpha_def = 0.8
            else:
                kr_ratio = max(1.2, 1.7 - 0.5 * (z / 20.0)) if z < 20.0 else 1.2
                # Coherent gravity bilinear failure surface: 0.3 H down to H/2, tapering to 0 at H
                La = 0.3 * H if z <= 0.5 * H else 0.6 * (H - z)
                f_star_def = max(tan_phi_r, 1.2 - (1.2 - tan_phi_r) * min(1.0, z / 20.0))
                alpha_def = 1.0

            F_star = number(item.get("F_star", f_star_def), f"{lbl}.F_star")
            alpha_s = number(item.get("alpha_scale", alpha_def), f"{lbl}.alpha_scale")
            Kr = kr_ratio * Ka_r
            sigma_v = g_r * z + q_sur
            sigma_v_po = g_r * z  # exclude live surcharge from pullout normal stress
            T_max = Kr * sigma_v * sv
            Le = max(0.0, Li - La)
            Pr_pullout = 2.0 * F_star * alpha_s * sigma_v_po * Le * Rc
            fs_po = Pr_pullout / T_max if T_max > 0 else math.inf
            fs_rup = (Tal * Rc) / T_max if T_max > 0 else math.inf
            layer_rows.append({
                "id": text(item.get("id", f"L{idx + 1}"), f"{lbl}.id"),
                "depth_z_ft": z,
                "Kr": round(Kr, 4),
                "T_max_lb_per_ft": round(T_max, 1),
                "T_allowable_lb_per_ft": round(Tal * Rc, 1),
                "rupture_fs": round(fs_rup, 3),
                "rupture_status": "pass" if fs_rup >= min_rup_fs else "fail",
                "active_zone_La_ft": round(La, 3),
                "effective_embedment_Le_ft": round(Le, 3),
                "pullout_capacity_lb_per_ft": round(Pr_pullout, 1),
                "pullout_fs": round(fs_po, 3),
                "pullout_status": "pass" if (Le >= 3.0 and fs_po >= min_po_fs) else "fail",
            })
        internal_out = {
            "reinforcement_type": rtype,
            "Ka_reinforced": round(Ka_r, 4),
            "all_rupture_pass": all(r["rupture_status"] == "pass" for r in layer_rows),
            "all_pullout_pass": all(r["pullout_status"] == "pass" for r in layer_rows),
            "layers": layer_rows,
        }

    return {
        "status": "partial",
        "wall_id": wid,
        "evidence": evidence,
        "external_static": ext_static,
        "external_seismic": ext_seismic,
        "internal_layers": internal_out,
        "limitations": (
            "Applies FHWA GEC-11 / AASHTO MSE external stability (Rankine + Mononobe-Okabe seismic) and internal "
            "rupture/pullout checks on a uniform soil block. Global/compound circular slope stability (Bishop/Spencer), "
            "facing connection strength, internal seismic dynamic tension increments, chimney-drain filtration, "
            "and compressible foundation settlement require separate verification."
        ),
    }
