"""General IBC §1807.3.2 drilled-pier embedment and Broms (1964) lateral pile capacity checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _ibc_embedment(spec: dict[str, Any]) -> dict[str, Any]:
    """IBC §1807.3.2.1 (nonconstrained Eq. 18-1) & §1807.3.2.2 (constrained Eq. 18-2/18-3) embedment depth."""
    req = {"diameter_ft", "lateral_load_lb"}
    opt = {
        "load_height_ft", "ground_moment_lb_ft",
        "S_rate_psf_per_ft", "S1_psf", "S3_psf", "S_max_psf",
        "isolated_pole_factor", "constrained", "provided_depth_ft", "evidence",
    }
    check_keys(spec, req, req | opt, "ibc_embedment")
    b = number(spec["diameter_ft"], "ibc_embedment.diameter_ft")
    P = number(spec["lateral_load_lb"], "ibc_embedment.lateral_load_lb")
    if "load_height_ft" in spec:
        h = number(spec["load_height_ft"], "ibc_embedment.load_height_ft", allow_zero=True)
        Mg = P * h
    elif "ground_moment_lb_ft" in spec:
        Mg = number(spec["ground_moment_lb_ft"], "ibc_embedment.ground_moment_lb_ft", allow_zero=True)
        h = Mg / P
    else:
        raise InputError("ibc_embedment requires load_height_ft or ground_moment_lb_ft")

    constrained = spec.get("constrained", False)
    if not isinstance(constrained, bool):
        raise InputError("ibc_embedment.constrained must be a boolean")
    iso_fac = number(spec.get("isolated_pole_factor", 1.0), "ibc_embedment.isolated_pole_factor")
    S_max = number(spec["S_max_psf"], "ibc_embedment.S_max_psf") if "S_max_psf" in spec else math.inf

    if not constrained:
        if "S1_psf" in spec:
            S1 = min(number(spec["S1_psf"], "ibc_embedment.S1_psf") * iso_fac, S_max)
            A = (2.34 * P) / (S1 * b)
            d_req = 0.5 * A * (1.0 + math.sqrt(1.0 + (4.36 * h) / A))
        elif "S_rate_psf_per_ft" in spec:
            rate = number(spec["S_rate_psf_per_ft"], "ibc_embedment.S_rate_psf_per_ft") * iso_fac
            # Fixed-point solve: S1 evaluated at d/3 (capped at S_max)
            d_cur = 6.0
            for _ in range(100):
                S1 = min(rate * (d_cur / 3.0), S_max)
                A = (2.34 * P) / (S1 * b)
                d_new = 0.5 * A * (1.0 + math.sqrt(1.0 + (4.36 * h) / A))
                if abs(d_new - d_cur) < 1e-6:
                    d_cur = d_new
                    break
                d_cur = 0.5 * d_cur + 0.5 * d_new
            d_req = d_cur
            S1 = min(rate * (d_req / 3.0), S_max)
            A = (2.34 * P) / (S1 * b)
        else:
            raise InputError("nonconstrained ibc_embedment requires S_rate_psf_per_ft or S1_psf")
        out: dict[str, Any] = {
            "constraint": "nonconstrained_IBC_1807_3_2_1",
            "ground_moment_lb_ft": round(Mg, 2),
            "effective_load_height_ft": round(h, 4),
            "S1_used_psf": round(S1, 2),
            "A_ft": round(A, 4),
            "required_depth_ft": round(d_req, 3),
        }
    else:
        if "S3_psf" in spec:
            S3 = min(number(spec["S3_psf"], "ibc_embedment.S3_psf") * iso_fac, S_max)
            d_req = math.sqrt((4.25 * Mg) / (S3 * b)) if Mg > 0 else 0.0
        elif "S_rate_psf_per_ft" in spec:
            rate = number(spec["S_rate_psf_per_ft"], "ibc_embedment.S_rate_psf_per_ft") * iso_fac
            # S3 evaluated at full embedment depth d (capped at S_max)
            d_cur = 6.0
            for _ in range(100):
                S3 = min(rate * d_cur, S_max)
                d_new = math.sqrt((4.25 * Mg) / (S3 * b)) if Mg > 0 else 0.0
                if abs(d_new - d_cur) < 1e-6:
                    d_cur = d_new
                    break
                d_cur = 0.5 * d_cur + 0.5 * d_new
            d_req = d_cur
            S3 = min(rate * d_req, S_max)
        else:
            raise InputError("constrained ibc_embedment requires S_rate_psf_per_ft or S3_psf")
        out = {
            "constraint": "constrained_IBC_1807_3_2_2",
            "ground_moment_lb_ft": round(Mg, 2),
            "effective_load_height_ft": round(h, 4),
            "S3_used_psf": round(S3, 2),
            "required_depth_ft": round(d_req, 3),
        }

    if "provided_depth_ft" in spec:
        d_prov = number(spec["provided_depth_ft"], "ibc_embedment.provided_depth_ft")
        out["provided_depth_ft"] = d_prov
        out["dcr"] = round(d_req / d_prov, 4) if d_prov > 0 else None
        out["status"] = "pass" if d_prov >= d_req else "fail"
    return out


def _broms_lateral(spec: dict[str, Any]) -> dict[str, Any]:
    """Broms (1964) ultimate lateral capacity & max moment for short/long cohesive or cohesionless piers."""
    req = {"soil_type", "diameter_ft", "embedment_ft", "load_height_ft"}
    opt = {
        "head_condition", "cu_ksf", "gamma_eff_kcf", "phi_deg",
        "My_pier_kip_ft", "P_demand_kip", "safety_factor", "evidence",
    }
    check_keys(spec, req, req | opt, "broms_lateral")
    soil = text(spec["soil_type"], "broms_lateral.soil_type").lower()
    if soil not in ("cohesive", "cohesionless"):
        raise InputError("broms_lateral.soil_type must be cohesive or cohesionless")
    head = text(spec.get("head_condition", "free"), "broms_lateral.head_condition").lower()
    if head not in ("free", "fixed"):
        raise InputError("broms_lateral.head_condition must be free or fixed")
    B = number(spec["diameter_ft"], "broms_lateral.diameter_ft")
    L = number(spec["embedment_ft"], "broms_lateral.embedment_ft")
    e = number(spec["load_height_ft"], "broms_lateral.load_height_ft", allow_zero=True)
    sf = number(spec.get("safety_factor", 2.0), "broms_lateral.safety_factor")
    My = number(spec["My_pier_kip_ft"], "broms_lateral.My_pier_kip_ft") if "My_pier_kip_ft" in spec else None

    if soil == "cohesive":
        if "cu_ksf" not in spec:
            raise InputError("cohesive broms_lateral requires cu_ksf")
        cu = number(spec["cu_ksf"], "broms_lateral.cu_ksf")
        if L <= 1.5 * B:
            raise InputError("cohesive pier embedment_ft must exceed 1.5 * diameter_ft")
        p = 9.0 * cu * B  # kip/ft
        if head == "free":
            # Exact short cohesive free-head quadratic: (1/(4p)) H^2 + (e + 0.75B + 0.5L) H - (p/4)(L - 1.5B)^2 = 0
            qa = 1.0 / (4.0 * p)
            qb = e + 0.75 * B + 0.5 * L
            qc = -0.25 * p * ((L - 1.5 * B) ** 2)
            Hu_short = (-qb + math.sqrt(qb * qb - 4.0 * qa * qc)) / (2.0 * qa)
            f_s = Hu_short / p
            M_max_short = Hu_short * (e + 1.5 * B + 0.5 * f_s)
            Hu_long = None
            if My is not None:
                # (1/(2p)) H^2 + (e + 1.5B) H - My = 0
                la = 1.0 / (2.0 * p)
                lb = e + 1.5 * B
                Hu_long = (-lb + math.sqrt(lb * lb + 4.0 * la * My)) / (2.0 * la)
        else:
            Hu_short = p * (L - 1.5 * B)
            M_max_short = Hu_short * (0.5 * L + 0.75 * B)
            Hu_long = None
            if My is not None:
                la = 1.0 / (2.0 * p)
                lb = 1.5 * B
                Hu_long = (-lb + math.sqrt(lb * lb + 4.0 * la * (2.0 * My))) / (2.0 * la)
        extra = {"cu_ksf": cu, "pu_kip_per_ft": round(p, 3)}
    else:
        if "gamma_eff_kcf" not in spec or "phi_deg" not in spec:
            raise InputError("cohesionless broms_lateral requires gamma_eff_kcf and phi_deg")
        gamma = number(spec["gamma_eff_kcf"], "broms_lateral.gamma_eff_kcf")
        phi_deg = number(spec["phi_deg"], "broms_lateral.phi_deg")
        if phi_deg >= 60.0:
            raise InputError("broms_lateral.phi_deg must be < 60 deg")
        Kp = math.tan(math.radians(45.0 + 0.5 * phi_deg)) ** 2
        c_sand = 3.0 * gamma * Kp * B  # slope of p(z) = c_sand * z (kip/ft^2)
        if head == "free":
            Hu_short = (0.5 * gamma * Kp * B * (L ** 3)) / (e + L)
            f_s = math.sqrt((2.0 * Hu_short) / c_sand)
            M_max_short = Hu_short * (e + (2.0 / 3.0) * f_s)
            Hu_long = None
            if My is not None:
                # Solve H * (e + (2/3)*sqrt(2H/c_sand)) = My via bisection
                lo, hi = 0.0, max(1.0, My / max(e, 0.1))
                while hi * (e + (2.0 / 3.0) * math.sqrt(2.0 * hi / c_sand)) < My:
                    hi *= 2.0
                for _ in range(80):
                    mid = 0.5 * (lo + hi)
                    val = mid * (e + (2.0 / 3.0) * math.sqrt(2.0 * mid / c_sand))
                    if val < My:
                        lo = mid
                    else:
                        hi = mid
                Hu_long = 0.5 * (lo + hi)
        else:
            Hu_short = 1.5 * gamma * Kp * B * (L ** 2)
            M_max_short = gamma * Kp * B * (L ** 3)
            Hu_long = None
            if My is not None:
                k_fac = (2.0 / 3.0) * math.sqrt(2.0 / c_sand)
                Hu_long = (2.0 * My / k_fac) ** (2.0 / 3.0)
        extra = {"gamma_eff_kcf": gamma, "phi_deg": phi_deg, "Kp": round(Kp, 4)}

    if Hu_long is not None and Hu_long < Hu_short:
        mode = "long_flexible_pile_flexural_hinge"
        Hu_gov = Hu_long
        M_gov = My
    else:
        mode = "short_rigid_pile_soil_failure"
        Hu_gov = Hu_short
        M_gov = M_max_short

    H_allow = Hu_gov / sf
    out: dict[str, Any] = {
        "soil_type": soil,
        "head_condition": head,
        **extra,
        "Hu_short_kip": round(Hu_short, 3),
        "Hu_long_kip": round(Hu_long, 3) if Hu_long is not None else None,
        "governing_mode": mode,
        "Hu_governing_kip": round(Hu_gov, 3),
        "M_max_at_ultimate_kip_ft": round(M_gov, 3),
        "safety_factor": sf,
        "H_allowable_kip": round(H_allow, 3),
    }
    if "P_demand_kip" in spec:
        P_dem = number(spec["P_demand_kip"], "broms_lateral.P_demand_kip", allow_zero=True)
        out["P_demand_kip"] = P_dem
        out["actual_fs"] = round(Hu_gov / P_dem, 3) if P_dem > 0 else None
        out["dcr"] = round(P_dem / H_allow, 4) if H_allow > 0 else None
        out["status"] = "pass" if P_dem <= H_allow else "fail"
    return out


def _axial_capacity(spec: dict[str, Any]) -> dict[str, Any]:
    """FHWA GEC-10 / AASHTO drilled-shaft axial compression (alpha/beta skin + tip) and uplift resistance."""
    req = {"diameter_ft", "layers"}
    opt = {
        "basis", "groundwater_depth_ft", "top_cohesive_exclusion_ft", "concrete_unit_weight_pcf",
        "tip_soil_type", "tip_cu_ksf", "tip_N60",
        "phi_side_comp", "phi_tip", "phi_uplift", "uplift_side_factor",
        "safety_factor_comp", "safety_factor_uplift",
        "Pr_compression_kip", "Pr_uplift_kip", "evidence",
    }
    check_keys(spec, req, req | opt, "axial_capacity")
    B = number(spec["diameter_ft"], "axial_capacity.diameter_ft")
    basis = text(spec.get("basis", "LRFD"), "axial_capacity.basis").upper()
    if basis not in ("LRFD", "ASD"):
        raise InputError("axial_capacity.basis must be LRFD or ASD")
    gw_ft = number(spec["groundwater_depth_ft"], "axial_capacity.groundwater_depth_ft", allow_zero=True) if "groundwater_depth_ft" in spec else math.inf
    top_excl = number(spec.get("top_cohesive_exclusion_ft", 5.0), "axial_capacity.top_cohesive_exclusion_ft", allow_zero=True)
    gamma_c = number(spec.get("concrete_unit_weight_pcf", 150.0), "axial_capacity.concrete_unit_weight_pcf")
    gamma_w = 62.4

    raw_layers = sequence(spec["layers"], "axial_capacity.layers")
    if not raw_layers:
        raise InputError("axial_capacity.layers must not be empty")
    parsed: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_layers):
        lbl = f"layers[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item,
            {"top_ft", "bottom_ft", "soil_type", "gamma_pcf"},
            {"id", "top_ft", "bottom_ft", "soil_type", "gamma_pcf", "cu_ksf", "alpha_override", "beta_override"},
            lbl,
        )
        t_ft = number(item["top_ft"], f"{lbl}.top_ft", allow_zero=True)
        b_ft = number(item["bottom_ft"], f"{lbl}.bottom_ft")
        if b_ft <= t_ft:
            raise InputError(f"{lbl}.bottom_ft must exceed top_ft")
        st = text(item["soil_type"], f"{lbl}.soil_type").lower()
        if st not in ("cohesive", "cohesionless"):
            raise InputError(f"{lbl}.soil_type must be cohesive or cohesionless")
        parsed.append({
            "id": text(item.get("id", f"L{idx + 1}"), f"{lbl}.id"),
            "top_ft": t_ft,
            "bottom_ft": b_ft,
            "soil_type": st,
            "gamma_pcf": number(item["gamma_pcf"], f"{lbl}.gamma_pcf"),
            "cu_ksf": number(item["cu_ksf"], f"{lbl}.cu_ksf") if "cu_ksf" in item else None,
            "alpha_override": number(item["alpha_override"], f"{lbl}.alpha_override") if "alpha_override" in item else None,
            "beta_override": number(item["beta_override"], f"{lbl}.beta_override") if "beta_override" in item else None,
        })
    parsed.sort(key=lambda r: r["top_ft"])
    L_tot = parsed[-1]["bottom_ft"]
    perim_ft = math.pi * B
    area_tip_ft2 = 0.25 * math.pi * (B ** 2)

    def _eff_stress_ksf_at(depth_ft: float) -> float:
        sig_psf = 0.0
        for ly in parsed:
            if depth_ft <= ly["top_ft"]:
                break
            z0 = ly["top_ft"]
            z1 = min(depth_ft, ly["bottom_ft"])
            if z1 <= gw_ft:
                sig_psf += ly["gamma_pcf"] * (z1 - z0)
            elif z0 >= gw_ft:
                sig_psf += max(0.0, ly["gamma_pcf"] - gamma_w) * (z1 - z0)
            else:
                sig_psf += ly["gamma_pcf"] * (gw_ft - z0) + max(0.0, ly["gamma_pcf"] - gamma_w) * (z1 - gw_ft)
        return sig_psf / 1000.0

    # End bearing Qp (determine whether tip contributes so we know if bottom 1*B cohesive zone is excluded)
    tip_type = text(spec.get("tip_soil_type", parsed[-1]["soil_type"]), "axial_capacity.tip_soil_type").lower()
    qp_ksf = 0.0
    if tip_type == "cohesive":
        cu_tip = number(spec["tip_cu_ksf"], "axial_capacity.tip_cu_ksf") if "tip_cu_ksf" in spec else (parsed[-1]["cu_ksf"] or 0.0)
        nc_star = 9.0 if (L_tot / B) >= 3.0 else (6.0 + (L_tot / B))
        qp_ksf = min(80.0, nc_star * cu_tip)
    elif tip_type == "cohesionless" and "tip_N60" in spec:
        n60 = number(spec["tip_N60"], "axial_capacity.tip_N60", allow_zero=True)
        qp_ksf = min(90.0, 1.2 * n60)
    Qp_nom = qp_ksf * area_tip_ft2

    Qs_comp = 0.0
    Qs_up_raw = 0.0
    layer_out: list[dict[str, Any]] = []
    pa_ksf = 2.116  # 1 atm in ksf
    for ly in parsed:
        z0, z1 = ly["top_ft"], ly["bottom_ft"]
        z_mid = 0.5 * (z0 + z1)
        if ly["soil_type"] == "cohesive":
            if ly["cu_ksf"] is None:
                raise InputError(f"cohesive layer {ly['id']} requires cu_ksf")
            cu = ly["cu_ksf"]
            su_pa = cu / pa_ksf
            alpha_def = 0.55 if su_pa <= 1.5 else max(0.35, 0.55 - 0.10 * (su_pa - 1.5))
            alpha = ly["alpha_override"] if ly["alpha_override"] is not None else alpha_def
            fs_ksf = alpha * cu
            # FHWA GEC-10 exclusion of top 5 ft and bottom 1*B (when tip resistance is included)
            bot_lim = (L_tot - B) if Qp_nom > 0.0 else L_tot
            eff_len_comp = max(0.0, min(z1, bot_lim) - max(z0, top_excl))
            eff_len_up = max(0.0, z1 - max(z0, top_excl))
        else:
            sig_mid = _eff_stress_ksf_at(z_mid)
            beta_def = min(1.2, max(0.25, 1.5 - 0.135 * math.sqrt(max(z_mid, 0.0))))
            beta = ly["beta_override"] if ly["beta_override"] is not None else beta_def
            fs_ksf = min(4.0, beta * sig_mid)
            eff_len_comp = z1 - z0
            eff_len_up = z1 - z0
        qs_c = fs_ksf * perim_ft * eff_len_comp
        qs_u = fs_ksf * perim_ft * eff_len_up
        Qs_comp += qs_c
        Qs_up_raw += qs_u
        layer_out.append({
            "id": ly["id"], "soil_type": ly["soil_type"],
            "unit_side_shear_ksf": round(fs_ksf, 3),
            "Qs_compression_kip": round(qs_c, 2),
            "Qs_uplift_nominal_kip": round(qs_u, 2),
        })

    # Buoyant shaft self-weight for uplift resistance
    dry_len = min(L_tot, gw_ft)
    sub_len = max(0.0, L_tot - dry_len)
    w_shaft_buoy_kip = area_tip_ft2 * (dry_len * gamma_c + sub_len * max(0.0, gamma_c - gamma_w)) / 1000.0
    up_side_fac = number(spec.get("uplift_side_factor", 0.80), "axial_capacity.uplift_side_factor")

    if basis == "LRFD":
        phi_sc = number(spec.get("phi_side_comp", 0.50), "axial_capacity.phi_side_comp")
        phi_tp = number(spec.get("phi_tip", 0.45), "axial_capacity.phi_tip")
        phi_up = number(spec.get("phi_uplift", 0.40), "axial_capacity.phi_uplift")
        R_comp_avail = phi_sc * Qs_comp + phi_tp * Qp_nom
        R_up_avail = phi_up * (up_side_fac * Qs_up_raw) + 0.90 * w_shaft_buoy_kip
    else:
        sf_c = number(spec.get("safety_factor_comp", 2.5), "axial_capacity.safety_factor_comp")
        sf_u = number(spec.get("safety_factor_uplift", 3.0), "axial_capacity.safety_factor_uplift")
        R_comp_avail = (Qs_comp + Qp_nom) / sf_c
        R_up_avail = ((up_side_fac * Qs_up_raw) / sf_u) + 0.90 * w_shaft_buoy_kip

    out: dict[str, Any] = {
        "basis": basis,
        "shaft_depth_ft": round(L_tot, 2),
        "Qs_nominal_compression_kip": round(Qs_comp, 2),
        "Qp_nominal_tip_kip": round(Qp_nom, 2),
        "Qn_total_compression_kip": round(Qs_comp + Qp_nom, 2),
        "available_compression_kip": round(R_comp_avail, 2),
        "shaft_buoyant_weight_kip": round(w_shaft_buoy_kip, 2),
        "available_uplift_kip": round(R_up_avail, 2),
        "layers": layer_out,
    }
    if "Pr_compression_kip" in spec:
        prc = number(spec["Pr_compression_kip"], "axial_capacity.Pr_compression_kip", allow_zero=True)
        out["Pr_compression_kip"] = prc
        out["compression_dcr"] = round(prc / R_comp_avail, 4) if R_comp_avail > 0 else None
        out["compression_status"] = "pass" if prc <= R_comp_avail else "fail"
    if "Pr_uplift_kip" in spec:
        pru = number(spec["Pr_uplift_kip"], "axial_capacity.Pr_uplift_kip", allow_zero=True)
        out["Pr_uplift_kip"] = pru
        out["uplift_dcr"] = round(pru / R_up_avail, 4) if R_up_avail > 0 else None
        out["uplift_status"] = "pass" if pru <= R_up_avail else "fail"
    return out


def check_drilled_pier_lateral(data: object) -> dict[str, Any]:
    """Screen drilled shaft / pier lateral embedment (IBC §1807.3.2 / Broms 1964) and/or FHWA GEC-10 axial capacity."""
    data = mapping(data, "input")
    allowed = {"pier_id", "evidence", "ibc_embedment", "broms_lateral", "axial_capacity"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("ibc_embedment", "broms_lateral", "axial_capacity")):
        raise InputError("provide at least one of ibc_embedment, broms_lateral or axial_capacity")
    out: dict[str, Any] = {
        "status": "partial",
        "pier_id": text(data.get("pier_id", "drilled_pier"), "pier_id"),
        "evidence": text(data["evidence"], "evidence"),
        "ibc_embedment": _ibc_embedment(mapping(data["ibc_embedment"], "ibc_embedment")) if "ibc_embedment" in data else None,
        "broms_lateral": _broms_lateral(mapping(data["broms_lateral"], "broms_lateral")) if "broms_lateral" in data else None,
        "limitations": (
            "Applies IBC §1807.3.2 empirical pole/pier embedment, Broms (1964) ultimate lateral pile capacity, "
            "and FHWA GEC-10 alpha/beta axial drilled-shaft resistance. Group shadowing, p-y lateral deflection, "
            "settlement, and RC shaft rebar/shear require independent verification."
        ),
    }
    if "axial_capacity" in data:
        out["axial_capacity"] = _axial_capacity(mapping(data["axial_capacity"], "axial_capacity"))
    return out
