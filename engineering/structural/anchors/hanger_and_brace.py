"""General suspended trapeze hanger, threaded rod, and ASCE 7 Ch. 13 / NFPA 13 seismic sway-brace checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

# Standard ASME B1.1 UNC threaded rod tensile stress area At (in^2) and minor/root diameter dr (in)
_UNC_RODS: dict[float, tuple[float, float]] = {
    0.250: (0.0318, 0.185),
    0.375: (0.0775, 0.294),
    0.500: (0.1419, 0.400),
    0.625: (0.2260, 0.507),
    0.750: (0.3340, 0.620),
    0.875: (0.4620, 0.731),
    1.000: (0.6060, 0.838),
    1.125: (0.7630, 0.939),
    1.250: (0.9690, 1.064),
    1.500: (1.4100, 1.283),
}


def _rod_properties(d_in: float) -> tuple[float, float, float]:
    Ag = 0.25 * math.pi * (d_in ** 2)
    for k, (at, dr) in _UNC_RODS.items():
        if abs(d_in - k) < 1e-4:
            return Ag, at, dr
    # Fallback approximation if non-standard rod size (At ≈ 0.75 Ag, dr ≈ 0.80 d)
    return Ag, 0.75 * Ag, 0.80 * d_in


def _sway_brace(spec: dict[str, Any]) -> dict[str, Any]:
    """ASCE 7 Ch. 13 / NFPA 13 diagonal seismic sway brace force, uplift, and deck-fastener reactions."""
    allowed = {
        "Fp_lateral_lb", "Fp_plf", "brace_spacing_ft",
        "brace_angle_from_vertical_deg", "brace_angle_from_horizontal_deg",
        "dead_load_at_brace_lb", "dead_load_factor", "brace_capacity_lb",
        "vertical_seismic_ev_lb", "brace_count_sharing_load", "evidence",
    }
    check_keys(spec, set(), allowed, "sway_brace")
    if "Fp_lateral_lb" in spec:
        Fp = number(spec["Fp_lateral_lb"], "sway_brace.Fp_lateral_lb", allow_zero=True)
    elif "Fp_plf" in spec and "brace_spacing_ft" in spec:
        Fp = number(spec["Fp_plf"], "sway_brace.Fp_plf", allow_zero=True) * number(
            spec["brace_spacing_ft"], "sway_brace.brace_spacing_ft"
        )
    else:
        raise InputError("sway_brace requires Fp_lateral_lb or both Fp_plf and brace_spacing_ft")

    if "brace_angle_from_vertical_deg" in spec and "brace_angle_from_horizontal_deg" in spec:
        raise InputError("specify only one of brace_angle_from_vertical_deg or brace_angle_from_horizontal_deg")
    if "brace_angle_from_horizontal_deg" in spec:
        alpha = number(spec["brace_angle_from_horizontal_deg"], "sway_brace.brace_angle_from_horizontal_deg")
        if alpha <= 0.0 or alpha >= 90.0:
            raise InputError("brace_angle_from_horizontal_deg must be between 0 and 90")
        theta_v = 90.0 - alpha
    else:
        theta_v = number(spec.get("brace_angle_from_vertical_deg", 45.0), "sway_brace.brace_angle_from_vertical_deg")
        if theta_v <= 0.0 or theta_v >= 90.0:
            raise InputError("brace_angle_from_vertical_deg must be between 0 and 90")

    n_share = number(spec.get("brace_count_sharing_load", 1.0), "sway_brace.brace_count_sharing_load")
    Fp_each = Fp / n_share
    sin_t = math.sin(math.radians(theta_v))
    cos_t = math.cos(math.radians(theta_v))
    F_brace = Fp_each / sin_t
    F_vert = F_brace * cos_t  # = Fp_each / tan(theta_v)

    out: dict[str, Any] = {
        "Fp_total_lb": round(Fp, 2),
        "Fp_per_brace_lb": round(Fp_each, 2),
        "angle_from_vertical_deg": round(theta_v, 2),
        "angle_outside_nfpa_30_to_60_deg": not (30.0 <= theta_v <= 60.0),
        "brace_axial_force_lb": round(F_brace, 2),
        "vertical_component_lb": round(F_vert, 2),
        "horizontal_component_lb": round(Fp_each, 2),
    }

    if "dead_load_at_brace_lb" in spec:
        D = number(spec["dead_load_at_brace_lb"], "sway_brace.dead_load_at_brace_lb", allow_zero=True)
        dl_fac = number(spec.get("dead_load_factor", 0.9), "sway_brace.dead_load_factor", allow_zero=True)
        Ev = number(spec.get("vertical_seismic_ev_lb", 0.0), "sway_brace.vertical_seismic_ev_lb", allow_zero=True)
        net_compression_on_rod = max(0.0, F_vert - (dl_fac * D - Ev))
        max_downward_tension = 1.2 * D + Ev + F_vert
        out["net_rod_uplift_compression_lb"] = round(net_compression_on_rod, 2)
        out["rod_uplift_occurs"] = net_compression_on_rod > 0.0
        out["max_combined_downward_tension_lb"] = round(max_downward_tension, 2)

    if "brace_capacity_lb" in spec:
        cap = number(spec["brace_capacity_lb"], "sway_brace.brace_capacity_lb")
        dcr = F_brace / cap
        out["brace_capacity_lb"] = cap
        out["brace_dcr"] = round(dcr, 4)
        out["status"] = "pass" if dcr <= 1.0 else "fail"
    return out


def _trapeze_strut(spec: dict[str, Any]) -> dict[str, Any]:
    """Simply-supported trapeze channel/strut bending, reactions, and midspan/max deflection."""
    req = {"span_in", "Sx_in3", "Ix_in4", "Fy_ksi"}
    opt = {
        "point_loads", "uniform_load_lb_per_in", "E_ksi", "phi_b",
        "load_factor_live_or_gravity", "deflection_limit_ratio",
        "axial_compression_lb", "Pa_capacity_lb", "evidence",
    }
    check_keys(spec, req, req | opt, "trapeze_strut")
    L = number(spec["span_in"], "trapeze_strut.span_in")
    Sx = number(spec["Sx_in3"], "trapeze_strut.Sx_in3")
    Ix = number(spec["Ix_in4"], "trapeze_strut.Ix_in4")
    Fy = number(spec["Fy_ksi"], "trapeze_strut.Fy_ksi")
    E = number(spec.get("E_ksi", 29500.0), "trapeze_strut.E_ksi")
    phi_b = number(spec.get("phi_b", 0.90), "trapeze_strut.phi_b")
    lf = number(spec.get("load_factor_live_or_gravity", 1.2), "trapeze_strut.load_factor_live_or_gravity")
    defl_ratio = number(spec.get("deflection_limit_ratio", 240.0), "trapeze_strut.deflection_limit_ratio")
    w = number(spec.get("uniform_load_lb_per_in", 0.0), "trapeze_strut.uniform_load_lb_per_in", allow_zero=True)

    pts: list[tuple[float, float]] = []
    if "point_loads" in spec:
        for idx, raw in enumerate(sequence(spec["point_loads"], "trapeze_strut.point_loads")):
            item = mapping(raw, f"trapeze_strut.point_loads[{idx}]")
            check_keys(item, {"load_lb", "position_in"}, {"load_lb", "position_in", "label"}, f"point_loads[{idx}]")
            P = number(item["load_lb"], f"point_loads[{idx}].load_lb", allow_zero=True)
            a = number(item["position_in"], f"point_loads[{idx}].position_in", allow_zero=True)
            if a > L:
                raise InputError(f"point_loads[{idx}].position_in ({a}) exceeds span_in ({L})")
            pts.append((P, a))
    if not pts and w <= 0:
        raise InputError("trapeze_strut requires point_loads or uniform_load_lb_per_in > 0")

    # Exact simply-supported reactions (service)
    R_left = 0.5 * w * L + sum(P * (L - a) / L for P, a in pts)
    R_right = 0.5 * w * L + sum(P * a / L for P, a in pts)

    # Evaluate moment and exact elastic deflection on a fine grid + exact load positions
    xs = sorted(set([i * L / 200.0 for i in range(201)] + [a for _, a in pts]))
    M_max_svc = 0.0
    delta_max_in = 0.0
    EI_lb_in2 = (E * 1000.0) * Ix
    for x in xs:
        M_x = R_left * x - 0.5 * w * (x ** 2) - sum(P * (x - a) for P, a in pts if x > a)
        if M_x > M_max_svc:
            M_max_svc = M_x
        # Exact beam deflection superposition
        d_x = (w * x * (L ** 3 - 2.0 * L * (x ** 2) + x ** 3)) / (24.0 * EI_lb_in2)
        for P, a in pts:
            b = L - a
            if x <= a:
                d_x += (P * b * x * (L ** 2 - b ** 2 - x ** 2)) / (6.0 * L * EI_lb_in2)
            else:
                xm = L - x
                d_x += (P * a * xm * (L ** 2 - a ** 2 - xm ** 2)) / (6.0 * L * EI_lb_in2)
        if d_x > delta_max_in:
            delta_max_in = d_x

    Mu_lb_in = lf * M_max_svc
    phi_Mn_lb_in = phi_b * (Fy * 1000.0) * Sx
    dcr_flex = Mu_lb_in / phi_Mn_lb_in

    interaction_dcr = dcr_flex
    if "axial_compression_lb" in spec and "Pa_capacity_lb" in spec:
        Pu_ax = abs(signed_number(spec["axial_compression_lb"], "trapeze_strut.axial_compression_lb"))
        Pa_cap = number(spec["Pa_capacity_lb"], "trapeze_strut.Pa_capacity_lb")
        interaction_dcr = (Pu_ax / Pa_cap) + dcr_flex

    defl_lim = L / defl_ratio
    return {
        "R_left_service_lb": round(R_left, 2),
        "R_right_service_lb": round(R_right, 2),
        "M_max_service_lb_in": round(M_max_svc, 2),
        "Mu_factored_lb_in": round(Mu_lb_in, 2),
        "phi_Mn_lb_in": round(phi_Mn_lb_in, 2),
        "flexure_dcr": round(dcr_flex, 4),
        "combined_dcr": round(interaction_dcr, 4),
        "flexure_status": "pass" if interaction_dcr <= 1.0 else "fail",
        "deflection_service_in": round(delta_max_in, 4),
        "deflection_limit_in": round(defl_lim, 4),
        "deflection_dcr": round(delta_max_in / defl_lim, 4),
        "deflection_status": "pass" if delta_max_in <= defl_lim else "fail",
    }


def _threaded_rod(spec: dict[str, Any], default_gravity_lb: float | None = None, default_uplift_lb: float | None = None) -> dict[str, Any]:
    """AISC 360 Table J3.2 threaded rod tension and Ch. E3 compression buckling (stiffener trigger)."""
    req = {"rod_diameter_in"}
    opt = {
        "Fu_ksi", "Fy_ksi", "E_ksi", "basis",
        "tension_demand_lb", "compression_demand_lb",
        "unbraced_length_in", "K_factor", "tensile_stress_area_in2", "root_diameter_in", "evidence",
    }
    check_keys(spec, req, req | opt, "threaded_rod")
    d = number(spec["rod_diameter_in"], "threaded_rod.rod_diameter_in")
    Ag, At_std, dr_std = _rod_properties(d)
    At = number(spec.get("tensile_stress_area_in2", At_std), "threaded_rod.tensile_stress_area_in2")
    dr = number(spec.get("root_diameter_in", dr_std), "threaded_rod.root_diameter_in")
    Fu = number(spec.get("Fu_ksi", 58.0), "threaded_rod.Fu_ksi")
    Fy = number(spec.get("Fy_ksi", 36.0), "threaded_rod.Fy_ksi")
    E = number(spec.get("E_ksi", 29000.0), "threaded_rod.E_ksi")
    basis = text(spec.get("basis", "LRFD"), "threaded_rod.basis").upper()
    if basis not in ("LRFD", "ASD"):
        raise InputError("threaded_rod.basis must be LRFD or ASD")

    # AISC 360 Table J3.2: Rn = 0.75 * Fu * Ag (phi = 0.75, Omega = 2.00)
    Rn_t_lb = 0.75 * (Fu * 1000.0) * Ag
    avail_t_lb = (0.75 * Rn_t_lb) if basis == "LRFD" else (Rn_t_lb / 2.00)
    Tu = number(spec["tension_demand_lb"], "threaded_rod.tension_demand_lb", allow_zero=True) if "tension_demand_lb" in spec else (default_gravity_lb or 0.0)

    out: dict[str, Any] = {
        "rod_diameter_in": d,
        "basis": basis,
        "Ag_in2": round(Ag, 4),
        "At_tensile_area_in2": round(At, 4),
        "root_diameter_in": round(dr, 4),
        "available_tension_lb": round(avail_t_lb, 1),
        "tension_demand_lb": round(Tu, 1),
        "tension_dcr": round(Tu / avail_t_lb, 4) if avail_t_lb > 0 else None,
        "tension_status": "pass" if Tu <= avail_t_lb else "fail",
    }

    Cu = (
        number(spec["compression_demand_lb"], "threaded_rod.compression_demand_lb", allow_zero=True)
        if "compression_demand_lb" in spec else (default_uplift_lb or 0.0)
    )
    if "unbraced_length_in" in spec:
        L = number(spec["unbraced_length_in"], "threaded_rod.unbraced_length_in")
        K = number(spec.get("K_factor", 1.0), "threaded_rod.K_factor")
        Ar = 0.25 * math.pi * (dr ** 2)
        r_root = 0.25 * dr
        klr = K * L / r_root
        Fe = (math.pi ** 2) * E / (klr ** 2)
        Fcr = (0.658 ** (Fy / Fe)) * Fy if (Fy / Fe) <= 2.25 else 0.877 * Fe
        Pn_c_lb = Fcr * 1000.0 * Ar
        avail_c_lb = (0.90 * Pn_c_lb) if basis == "LRFD" else (Pn_c_lb / 1.67)
        stiff_req = Cu > 0.0 and (Cu > avail_c_lb or klr > 200.0)
        out["compression_buckling"] = {
            "unbraced_length_in": L,
            "KL_r": round(klr, 2),
            "slenderness_exceeds_200": klr > 200.0,
            "available_compression_lb": round(avail_c_lb, 1),
            "compression_demand_lb": round(Cu, 1),
            "dcr": round(Cu / avail_c_lb, 4) if (Cu > 0 and avail_c_lb > 0) else 0.0,
            "rod_stiffener_required": stiff_req,
            "status": "pass" if (Cu <= avail_c_lb and (Cu == 0.0 or klr <= 200.0)) else "fail",
        }
    return out


def _rooftop_curb_anchorage(spec: dict[str, Any]) -> dict[str, Any]:
    """ASCE 7 §29.4 / Ch. 30 & §13.3 rooftop cooler/louver wind-zone uplift, seismic Fp & 2-tier curb load-path audit."""
    req = {"unit_weight_lb", "unit_length_ft", "unit_width_ft", "unit_height_ft", "curb_height_ft", "qh_psf"}
    opt = {
        "curb_weight_lb", "roof_zone", "GCr_horizontal", "GCr_vertical", "wind_load_factor",
        "sds", "ap", "rp", "ip", "z_over_h", "omega0", "seismic_load_factor", "dead_load_factor",
        "unit_to_curb_fasteners_total", "unit_to_curb_fasteners_per_long_side",
        "unit_to_curb_shear_cap_lb", "unit_to_curb_tension_cap_lb",
        "curb_to_deck_anchors_total", "curb_to_deck_anchors_per_long_side",
        "curb_to_deck_shear_cap_lb", "curb_to_deck_tension_cap_lb",
        "evidence",
    }
    check_keys(spec, req, req | opt, "rooftop_curb_anchorage")
    w_unit = number(spec["unit_weight_lb"], "rooftop_curb_anchorage.unit_weight_lb")
    w_curb = number(spec.get("curb_weight_lb", 0.0), "rooftop_curb_anchorage.curb_weight_lb", allow_zero=True)
    L_ft = number(spec["unit_length_ft"], "rooftop_curb_anchorage.unit_length_ft")
    B_ft = number(spec["unit_width_ft"], "rooftop_curb_anchorage.unit_width_ft")
    H_u = number(spec["unit_height_ft"], "rooftop_curb_anchorage.unit_height_ft")
    H_c = number(spec["curb_height_ft"], "rooftop_curb_anchorage.curb_height_ft", allow_zero=True)
    qh = number(spec["qh_psf"], "rooftop_curb_anchorage.qh_psf")

    zone = text(spec.get("roof_zone", "zone_1_interior"), "rooftop_curb_anchorage.roof_zone").lower()
    if zone not in ("zone_1_interior", "zone_2_edge", "zone_3_corner"):
        raise InputError("roof_zone must be zone_1_interior, zone_2_edge or zone_3_corner")
    zone_up_mult = 1.0 if zone == "zone_1_interior" else (1.33 if zone == "zone_2_edge" else 1.67)
    gcr_h = number(spec.get("GCr_horizontal", 1.9), "rooftop_curb_anchorage.GCr_horizontal")
    gcr_v = number(spec.get("GCr_vertical", 1.5 * zone_up_mult), "rooftop_curb_anchorage.GCr_vertical")
    wl_fac = number(spec.get("wind_load_factor", 1.0), "rooftop_curb_anchorage.wind_load_factor")
    dl_fac = number(spec.get("dead_load_factor", 0.9), "rooftop_curb_anchorage.dead_load_factor", allow_zero=True)

    # Governing broadside projected area (L_ft * H_u) acting across narrow width B_ft
    af_broad = L_ft * H_u
    ar_top = L_ft * B_ft
    fw_lat = wl_fac * qh * gcr_h * af_broad
    fw_up = wl_fac * qh * gcr_v * ar_top

    fp_seis = 0.0
    ev_seis = 0.0
    if "sds" in spec:
        sds = number(spec["sds"], "rooftop_curb_anchorage.sds")
        ap = number(spec.get("ap", 2.5), "rooftop_curb_anchorage.ap")
        rp = number(spec.get("rp", 2.5), "rooftop_curb_anchorage.rp")
        ip = number(spec.get("ip", 1.0), "rooftop_curb_anchorage.ip")
        zh = number(spec.get("z_over_h", 1.0), "rooftop_curb_anchorage.z_over_h", allow_zero=True)
        om0 = number(spec.get("omega0", 1.0), "rooftop_curb_anchorage.omega0")
        sl_fac = number(spec.get("seismic_load_factor", 1.0), "rooftop_curb_anchorage.seismic_load_factor")
        fp_raw = (0.4 * ap * sds * w_unit / (rp / ip)) * (1.0 + 2.0 * zh)
        fp_clamped = max(0.3 * sds * ip * w_unit, min(1.6 * sds * ip * w_unit, fp_raw))
        fp_seis = sl_fac * om0 * fp_clamped
        ev_seis = sl_fac * 0.2 * sds * w_unit

    def _interface_demands(lat_w: float, up_w: float, lat_s: float, ev_s: float, arm_ft: float, w_res_raw: float) -> tuple[float, float, str]:
        # Wind overturning + roof-zone uplift across narrow base B_ft
        m_ot_w = lat_w * arm_ft
        m_res_w = max(0.0, dl_fac * w_res_raw - up_w) * (0.5 * B_ft)
        t_row_w = max(0.0, (m_ot_w - m_res_w) / B_ft) + (0.5 * max(0.0, up_w - dl_fac * w_res_raw))
        # Seismic overturning across narrow base B_ft
        m_ot_s = lat_s * arm_ft
        m_res_s = max(0.0, dl_fac * w_res_raw - ev_s) * (0.5 * B_ft)
        t_row_s = max(0.0, (m_ot_s - m_res_s) / B_ft)
        gov = "wind" if (t_row_w >= t_row_s and lat_w >= lat_s) else ("seismic" if t_row_s > t_row_w else "wind_uplift_and_seismic_shear")
        return max(t_row_w, t_row_s), max(lat_w, lat_s), gov

    t_u2c_row, v_u2c_tot, gov_u2c = _interface_demands(fw_lat, fw_up, fp_seis, ev_seis, 0.5 * H_u, w_unit)
    t_c2d_row, v_c2d_tot, gov_c2d = _interface_demands(fw_lat, fw_up, fp_seis, ev_seis, H_c + 0.5 * H_u, w_unit + w_curb)

    out: dict[str, Any] = {
        "roof_zone": zone,
        "GCr_horizontal_used": round(gcr_h, 3),
        "GCr_vertical_used": round(gcr_v, 3),
        "wind_lateral_lb": round(fw_lat, 1),
        "wind_uplift_lb": round(fw_up, 1),
        "seismic_lateral_Fp_lb": round(fp_seis, 1),
        "unit_to_curb_interface": {
            "lever_arm_ft": round(0.5 * H_u, 3),
            "tension_line_demand_lb": round(t_u2c_row, 1),
            "total_shear_demand_lb": round(v_u2c_tot, 1),
            "governing_load": gov_u2c,
        },
        "curb_to_structure_interface": {
            "lever_arm_ft": round(H_c + 0.5 * H_u, 3),
            "tension_line_demand_lb": round(t_c2d_row, 1),
            "total_shear_demand_lb": round(v_c2d_tot, 1),
            "governing_load": gov_c2d,
            "curb_load_path_verified": "curb_to_deck_anchors_total" in spec,
        },
    }
    if "unit_to_curb_fasteners_total" in spec:
        n_tot = number(spec["unit_to_curb_fasteners_total"], "unit_to_curb_fasteners_total")
        n_side = number(spec.get("unit_to_curb_fasteners_per_long_side", 0.5 * n_tot), "unit_to_curb_fasteners_per_long_side")
        t_each = t_u2c_row / n_side
        v_each = v_u2c_tot / n_tot
        out["unit_to_curb_interface"]["tension_per_fastener_lb"] = round(t_each, 1)
        out["unit_to_curb_interface"]["shear_per_fastener_lb"] = round(v_each, 1)
        if "unit_to_curb_tension_cap_lb" in spec and "unit_to_curb_shear_cap_lb" in spec:
            tc = number(spec["unit_to_curb_tension_cap_lb"], "unit_to_curb_tension_cap_lb")
            vc = number(spec["unit_to_curb_shear_cap_lb"], "unit_to_curb_shear_cap_lb")
            dcr = max(t_each / tc, v_each / vc, (t_each / tc) + (v_each / vc) - 0.2)
            out["unit_to_curb_interface"]["status"] = "pass" if (t_each <= tc and v_each <= vc and ((t_each / tc) + (v_each / vc) <= 1.2)) else "fail"
            out["unit_to_curb_interface"]["interaction_dcr"] = round(dcr, 4)

    if "curb_to_deck_anchors_total" in spec:
        n_tot = number(spec["curb_to_deck_anchors_total"], "curb_to_deck_anchors_total")
        n_side = number(spec.get("curb_to_deck_anchors_per_long_side", 0.5 * n_tot), "curb_to_deck_anchors_per_long_side")
        t_each = t_c2d_row / n_side
        v_each = v_c2d_tot / n_tot
        out["curb_to_structure_interface"]["tension_per_anchor_lb"] = round(t_each, 1)
        out["curb_to_structure_interface"]["shear_per_anchor_lb"] = round(v_each, 1)
        if "curb_to_deck_tension_cap_lb" in spec and "curb_to_deck_shear_cap_lb" in spec:
            tc = number(spec["curb_to_deck_tension_cap_lb"], "curb_to_deck_tension_cap_lb")
            vc = number(spec["curb_to_deck_shear_cap_lb"], "curb_to_deck_shear_cap_lb")
            out["curb_to_structure_interface"]["status"] = "pass" if (t_each <= tc and v_each <= vc and ((t_each / tc) + (v_each / vc) <= 1.2)) else "fail"
    return out


def check_suspended_hanger_and_brace(data: object) -> dict[str, Any]:
    """Screen suspended trapeze struts, threaded hanger rods, seismic sway braces & rooftop equipment curb anchorage."""
    data = mapping(data, "input")
    allowed = {"assembly_id", "evidence", "trapeze_strut", "sway_brace", "threaded_rod", "rooftop_curb_anchorage"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("trapeze_strut", "sway_brace", "threaded_rod", "rooftop_curb_anchorage")):
        raise InputError("provide at least one of trapeze_strut, sway_brace, threaded_rod or rooftop_curb_anchorage")

    strut_res = _trapeze_strut(mapping(data["trapeze_strut"], "trapeze_strut")) if "trapeze_strut" in data else None
    brace_res = _sway_brace(mapping(data["sway_brace"], "sway_brace")) if "sway_brace" in data else None

    default_t = max(strut_res["R_left_service_lb"], strut_res["R_right_service_lb"]) * 1.2 if strut_res else None
    default_c = brace_res.get("net_rod_uplift_compression_lb") if brace_res else None
    rod_res = (
        _threaded_rod(mapping(data["threaded_rod"], "threaded_rod"), default_t, default_c)
        if "threaded_rod" in data else None
    )

    out: dict[str, Any] = {
        "status": "partial",
        "assembly_id": text(data.get("assembly_id", "suspended_hanger"), "assembly_id"),
        "evidence": text(data["evidence"], "evidence"),
        "trapeze_strut": strut_res,
        "sway_brace": brace_res,
        "threaded_rod": rod_res,
        "limitations": (
            "Applies elastic beam bending/deflection for simply supported trapeze struts, AISC 360 Table J3.2 / Ch. E3 "
            "for threaded hanger rods, trigonometric brace force decomposition per ASCE 7 Ch. 13 / NFPA 13, and "
            "ASCE 7 §29.4 two-tier rooftop curb overturning equilibrium. Verify overhead deck/concrete fasteners "
            "(use check_concrete_anchors_aci318), curb sheet-metal buckling, and roof framing adequacy independently."
        ),
    }
    if "rooftop_curb_anchorage" in data:
        out["rooftop_curb_anchorage"] = _rooftop_curb_anchorage(
            mapping(data["rooftop_curb_anchorage"], "rooftop_curb_anchorage")
        )
    return out
