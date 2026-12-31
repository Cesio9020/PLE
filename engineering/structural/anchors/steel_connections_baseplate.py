"""General AISC 360 steel plate/weld/gusset/prying and Design Guide 1 base-plate checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, signed_number, text


def _plate_and_gusset(spec: dict[str, Any]) -> dict[str, Any]:
    """Tension yielding/rupture, Whitmore width & Thornton buckling, block shear, fillet weld."""
    allowed = {
        "Fy_ksi", "Fu_ksi", "E_ksi", "thickness_in", "gross_area_in2", "net_area_in2", "shear_lag_U",
        "demand_tension_kip", "demand_compression_kip", "whitmore", "block_shear", "fillet_weld",
        "evidence",
    }
    check_keys(spec, {"Fy_ksi", "Fu_ksi"}, allowed, "plate_gusset")
    Fy = number(spec["Fy_ksi"], "plate_gusset.Fy_ksi")
    Fu = number(spec["Fu_ksi"], "plate_gusset.Fu_ksi")
    E = number(spec.get("E_ksi", 29000.0), "plate_gusset.E_ksi")
    t = number(spec["thickness_in"], "plate_gusset.thickness_in") if "thickness_in" in spec else None
    Tu = abs(signed_number(spec.get("demand_tension_kip", 0.0), "plate_gusset.demand_tension_kip"))
    Pu = abs(signed_number(spec.get("demand_compression_kip", 0.0), "plate_gusset.demand_compression_kip"))
    out: dict[str, Any] = {}

    if "gross_area_in2" in spec:
        Ag = number(spec["gross_area_in2"], "plate_gusset.gross_area_in2")
        phi_ty = 0.90 * Fy * Ag
        out["tension_yielding"] = {
            "Ag_in2": Ag, "phi_Pn_kip": round(phi_ty, 3),
            **({"dcr": round(Tu / phi_ty, 4), "status": "pass" if Tu <= phi_ty else "fail"} if Tu > 0 else {}),
        }
    if "net_area_in2" in spec:
        An = number(spec["net_area_in2"], "plate_gusset.net_area_in2")
        U = number(spec.get("shear_lag_U", 1.0), "plate_gusset.shear_lag_U")
        Ae = U * An
        phi_tr = 0.75 * Fu * Ae
        out["tension_rupture"] = {
            "An_in2": An, "U": U, "Ae_in2": round(Ae, 4), "phi_Pn_kip": round(phi_tr, 3),
            **({"dcr": round(Tu / phi_tr, 4), "status": "pass" if Tu <= phi_tr else "fail"} if Tu > 0 else {}),
        }

    if "whitmore" in spec:
        w = mapping(spec["whitmore"], "plate_gusset.whitmore")
        check_keys(
            w,
            {"connection_length_in"},
            {"connection_length_in", "outer_gage_in", "max_effective_width_in", "unbraced_lengths_in", "K_factor"},
            "plate_gusset.whitmore",
        )
        if t is None:
            raise InputError("plate_gusset.thickness_in is required for whitmore check")
        L_conn = number(w["connection_length_in"], "whitmore.connection_length_in")
        gage = number(w.get("outer_gage_in", 0.0), "whitmore.outer_gage_in", allow_zero=True)
        bw_raw = gage + 2.0 * L_conn * math.tan(math.radians(30.0))
        bw = min(bw_raw, number(w["max_effective_width_in"], "whitmore.max_effective_width_in")) if "max_effective_width_in" in w else bw_raw
        Aw = bw * t
        phi_wy = 0.90 * Fy * Aw
        w_out: dict[str, Any] = {
            "whitmore_width_unbounded_in": round(bw_raw, 4),
            "whitmore_width_in": round(bw, 4),
            "whitmore_area_in2": round(Aw, 4),
            "phi_Pn_yielding_kip": round(phi_wy, 3),
        }
        if "unbraced_lengths_in" in w:
            lengths = [number(v, "whitmore.unbraced_lengths_in item", allow_zero=True) for v in w["unbraced_lengths_in"]]
            if not lengths:
                raise InputError("whitmore.unbraced_lengths_in must not be empty")
            L_avg = sum(lengths) / len(lengths)
            K = number(w.get("K_factor", 0.5), "whitmore.K_factor")
            r = t / math.sqrt(12.0)
            klr = K * L_avg / r
            Fe = (math.pi ** 2) * E / (klr ** 2) if klr > 0 else math.inf
            Fcr = (0.658 ** (Fy / Fe)) * Fy if (Fy / Fe) <= 2.25 else 0.877 * Fe
            phi_wb = 0.90 * Fcr * Aw
            w_out.update({
                "L_avg_in": round(L_avg, 4), "K": K, "r_in": round(r, 4),
                "KL_r": round(klr, 3), "Fcr_ksi": round(Fcr, 3),
                "phi_Pn_buckling_kip": round(phi_wb, 3),
            })
            if Pu > 0:
                w_out["compression_dcr"] = round(Pu / phi_wb, 4)
                w_out["compression_status"] = "pass" if Pu <= phi_wb else "fail"
        if Tu > 0:
            w_out["tension_dcr"] = round(Tu / phi_wy, 4)
            w_out["tension_status"] = "pass" if Tu <= phi_wy else "fail"
        out["whitmore"] = w_out

    if "block_shear" in spec:
        bs = mapping(spec["block_shear"], "plate_gusset.block_shear")
        check_keys(bs, {"Agv_in2", "Anv_in2", "Ant_in2"}, {"Agv_in2", "Anv_in2", "Ant_in2", "Ubs", "demand_kip"}, "block_shear")
        Agv = number(bs["Agv_in2"], "block_shear.Agv_in2")
        Anv = number(bs["Anv_in2"], "block_shear.Anv_in2")
        Ant = number(bs["Ant_in2"], "block_shear.Ant_in2")
        Ubs = number(bs.get("Ubs", 1.0), "block_shear.Ubs")
        Rn_rup = 0.6 * Fu * Anv + Ubs * Fu * Ant
        Rn_cap = 0.6 * Fy * Agv + Ubs * Fu * Ant
        Rn = min(Rn_rup, Rn_cap)
        phi_Rn = 0.75 * Rn
        dem = abs(signed_number(bs.get("demand_kip", Tu), "block_shear.demand_kip"))
        out["block_shear"] = {
            "Rn_shear_rupture_kip": round(Rn_rup, 3),
            "Rn_shear_yield_cap_kip": round(Rn_cap, 3),
            "Rn_kip": round(Rn, 3),
            "phi_Rn_kip": round(phi_Rn, 3),
            **({"demand_kip": dem, "dcr": round(dem / phi_Rn, 4), "status": "pass" if dem <= phi_Rn else "fail"} if dem > 0 else {}),
        }

    if "fillet_weld" in spec:
        fw = mapping(spec["fillet_weld"], "plate_gusset.fillet_weld")
        check_keys(
            fw,
            {"weld_size_in", "total_length_in"},
            {"weld_size_in", "total_length_in", "FEXX_ksi", "load_angle_deg", "demand_kip",
             "base_metal_thickness_in", "weld_lines_per_plate"},
            "fillet_weld",
        )
        w_sz = number(fw["weld_size_in"], "fillet_weld.weld_size_in")
        L_w = number(fw["total_length_in"], "fillet_weld.total_length_in")
        FEXX = number(fw.get("FEXX_ksi", 70.0), "fillet_weld.FEXX_ksi")
        theta_deg = number(fw.get("load_angle_deg", 0.0), "fillet_weld.load_angle_deg", allow_zero=True)
        if theta_deg > 90.0:
            raise InputError("fillet_weld.load_angle_deg must be between 0 and 90")
        dir_factor = 1.0 + 0.5 * (math.sin(math.radians(theta_deg)) ** 1.5)
        Fnw = 0.60 * FEXX * dir_factor
        throat = 0.70710678 * w_sz
        phi_Rw_per_in = 0.75 * Fnw * throat
        phi_Rn_weld = phi_Rw_per_in * L_w
        fw_out: dict[str, Any] = {
            "effective_throat_in": round(throat, 4),
            "directional_factor": round(dir_factor, 4),
            "phi_Rn_weld_per_in_kip": round(phi_Rw_per_in, 4),
            "phi_Rn_weld_kip": round(phi_Rn_weld, 3),
        }
        gov = phi_Rn_weld
        bm_t = number(fw["base_metal_thickness_in"], "fillet_weld.base_metal_thickness_in") if "base_metal_thickness_in" in fw else t
        if bm_t is not None:
            lines = number(fw.get("weld_lines_per_plate", 1.0), "fillet_weld.weld_lines_per_plate")
            bm_yield_per_in = 1.00 * 0.60 * Fy * bm_t / lines
            bm_rup_per_in = 0.75 * 0.60 * Fu * bm_t / lines
            bm_per_in = min(bm_yield_per_in, bm_rup_per_in)
            phi_Rn_bm = bm_per_in * L_w
            fw_out["phi_Rn_base_metal_per_in_kip"] = round(bm_per_in, 4)
            fw_out["phi_Rn_base_metal_kip"] = round(phi_Rn_bm, 3)
            gov = min(gov, phi_Rn_bm)
        fw_out["governing_phi_Rn_kip"] = round(gov, 3)
        dem = abs(signed_number(fw.get("demand_kip", max(Tu, Pu)), "fillet_weld.demand_kip"))
        if dem > 0:
            fw_out["demand_kip"] = dem
            fw_out["required_length_in"] = round(dem / (gov / L_w), 3)
            fw_out["dcr"] = round(dem / gov, 4)
            fw_out["status"] = "pass" if dem <= gov else "fail"
        out["fillet_weld"] = fw_out

    return out


def _base_plate(spec: dict[str, Any]) -> dict[str, Any]:
    """AISC Design Guide 1 rectangular column base plate (concentric or uniaxial moment)."""
    req = {"N_in", "B_in", "d_in", "bf_in", "Fy_ksi", "fc_ksi", "Pu_kip"}
    opt = {"Mu_kip_ft", "A2_over_A1", "plate_thickness_in", "anchor_edge_dist_in", "phi_c", "phi_b", "evidence"}
    check_keys(spec, req, req | opt, "base_plate")
    N = number(spec["N_in"], "base_plate.N_in")
    B = number(spec["B_in"], "base_plate.B_in")
    d = number(spec["d_in"], "base_plate.d_in")
    bf = number(spec["bf_in"], "base_plate.bf_in")
    Fy = number(spec["Fy_ksi"], "base_plate.Fy_ksi")
    fc = number(spec["fc_ksi"], "base_plate.fc_ksi")
    Pu = number(spec["Pu_kip"], "base_plate.Pu_kip", allow_zero=True)
    Mu_kip_in = abs(signed_number(spec.get("Mu_kip_ft", 0.0), "base_plate.Mu_kip_ft")) * 12.0
    a2_a1 = number(spec.get("A2_over_A1", 1.0), "base_plate.A2_over_A1")
    if a2_a1 < 1.0:
        raise InputError("base_plate.A2_over_A1 must be >= 1.0")
    phi_c = number(spec.get("phi_c", 0.65), "base_plate.phi_c")
    phi_b = number(spec.get("phi_b", 0.90), "base_plate.phi_b")

    A1 = B * N
    conf_factor = min(math.sqrt(a2_a1), 2.0)
    fp_max = phi_c * 0.85 * fc * conf_factor  # ksi
    phi_Pp = fp_max * A1
    m = max(0.0, (N - 0.95 * d) / 2.0)
    n = max(0.0, (B - 0.80 * bf) / 2.0)
    n_prime = 0.25 * math.sqrt(d * bf)

    out: dict[str, Any] = {
        "A1_in2": round(A1, 3),
        "confinement_factor": round(conf_factor, 4),
        "fp_max_ksi": round(fp_max, 4),
        "phi_Pp_kip": round(phi_Pp, 3),
        "m_in": round(m, 4), "n_in": round(n, 4), "n_prime_in": round(n_prime, 4),
    }

    if Mu_kip_in <= 1e-9:
        fp_u = Pu / A1
        X = min(1.0, (4.0 * d * bf / ((d + bf) ** 2)) * (Pu / phi_Pp)) if phi_Pp > 0 else 1.0
        lam = min(1.0, (2.0 * math.sqrt(X)) / (1.0 + math.sqrt(max(0.0, 1.0 - X)))) if X > 0 else 0.0
        ell = max(m, n, lam * n_prime)
        t_req = ell * math.sqrt(2.0 * fp_u / (phi_b * Fy)) if fp_u > 0 else 0.0
        out.update({
            "case": "concentric",
            "fp_u_ksi": round(fp_u, 4),
            "bearing_dcr": round(Pu / phi_Pp, 4),
            "bearing_status": "pass" if Pu <= phi_Pp else "fail",
            "lambda": round(lam, 4),
            "governing_cantilever_in": round(ell, 4),
            "t_req_in": round(t_req, 4),
            "anchor_tension_Tu_kip": 0.0,
        })
    else:
        q_max = fp_max * B  # kip/in
        e = Mu_kip_in / Pu if Pu > 1e-9 else math.inf
        e_crit = (N / 2.0) - (Pu / (2.0 * q_max)) if q_max > 0 else 0.0
        out["eccentricity_in"] = round(e, 4) if math.isfinite(e) else None
        out["e_crit_in"] = round(e_crit, 4)

        if e <= e_crit and Pu > 0:
            Y = N - 2.0 * e
            fp_u = Pu / (B * Y)
            if Y >= m:
                t_req_b = math.sqrt((2.0 * fp_u * (m ** 2)) / (phi_b * Fy))
            else:
                t_req_b = math.sqrt((2.0 * fp_u * Y * (m - 0.5 * Y)) / (phi_b * Fy))
            t_req_n = n * math.sqrt(2.0 * fp_u / (phi_b * Fy))
            t_req = max(t_req_b, t_req_n)
            out.update({
                "case": "small_moment",
                "bearing_length_Y_in": round(Y, 4),
                "fp_u_ksi": round(fp_u, 4),
                "bearing_dcr": round(fp_u / fp_max, 4),
                "bearing_status": "pass" if fp_u <= fp_max else "fail",
                "anchor_tension_Tu_kip": 0.0,
                "t_req_in": round(t_req, 4),
            })
        else:
            # Large moment: AISC DG1 Eq. 3.3.14
            edge = number(spec.get("anchor_edge_dist_in", 2.0), "base_plate.anchor_edge_dist_in")
            f_dist = (N / 2.0) - edge  # distance from centerline to tension anchor row
            if f_dist <= 0:
                raise InputError("anchor_edge_dist_in must be less than N_in / 2")
            f_plus_n2 = f_dist + N / 2.0
            disc = (f_plus_n2 ** 2) - (2.0 * (Pu * (e + f_dist) if Pu > 0 else Mu_kip_in) / q_max)
            if disc < 0:
                out.update({
                    "case": "large_moment",
                    "bearing_status": "fail_insufficient_plate_size",
                    "note": "No real bearing length Y exists; increase N_in, B_in, or fc_ksi.",
                })
                return out
            Y = f_plus_n2 - math.sqrt(disc)
            Tu = max(0.0, q_max * Y - Pu)
            # Bearing interface thickness
            if Y >= m:
                t_bearing = 1.49 * m * math.sqrt(fp_max / Fy) if abs(phi_b - 0.90) < 1e-6 else m * math.sqrt(2.0 * fp_max / (phi_b * Fy))
            else:
                t_bearing = math.sqrt((2.0 * fp_max * Y * (m - 0.5 * Y)) / (phi_b * Fy))
            # Tension interface thickness (lever arm x from tension flange centerline to anchor rod)
            x_lever = max(0.0, f_dist - 0.5 * d)
            t_tension = math.sqrt((4.0 * Tu * x_lever) / (phi_b * B * Fy)) if (Tu > 0 and x_lever > 0) else 0.0
            t_req = max(t_bearing, t_tension)
            out.update({
                "case": "large_moment",
                "f_anchor_dist_in": round(f_dist, 4),
                "bearing_length_Y_in": round(Y, 4),
                "fp_u_ksi": round(fp_max, 4),
                "bearing_dcr": 1.0,
                "bearing_status": "pass",
                "anchor_tension_Tu_kip": round(Tu, 3),
                "t_req_bearing_in": round(t_bearing, 4),
                "t_req_tension_in": round(t_tension, 4),
                "t_req_in": round(t_req, 4),
            })

    if "plate_thickness_in" in spec and "t_req_in" in out:
        tp = number(spec["plate_thickness_in"], "base_plate.plate_thickness_in")
        out["provided_thickness_in"] = tp
        out["thickness_status"] = "pass" if tp >= out["t_req_in"] else "fail"
    return out


def _prying_action(spec: dict[str, Any]) -> dict[str, Any]:
    """AISC Manual Part 9 prying action on a tension fitting/flange."""
    req = {"T_kip", "B_bolt_available_kip", "b_in", "a_in", "p_tributary_in", "d_hole_in", "d_bolt_in", "t_plate_in", "Fu_ksi"}
    opt = {"phi", "evidence"}
    check_keys(spec, req, req | opt, "prying")
    T = number(spec["T_kip"], "prying.T_kip")
    B_cap = number(spec["B_bolt_available_kip"], "prying.B_bolt_available_kip")
    b = number(spec["b_in"], "prying.b_in")
    a = min(number(spec["a_in"], "prying.a_in"), 1.25 * b)
    p = number(spec["p_tributary_in"], "prying.p_tributary_in")
    dh = number(spec["d_hole_in"], "prying.d_hole_in")
    db = number(spec["d_bolt_in"], "prying.d_bolt_in")
    t = number(spec["t_plate_in"], "prying.t_plate_in")
    Fu = number(spec["Fu_ksi"], "prying.Fu_ksi")
    phi = number(spec.get("phi", 0.90), "prying.phi")

    b_p = b - 0.5 * db
    a_p = a + 0.5 * db
    if b_p <= 0:
        raise InputError("prying requires b_in > d_bolt_in / 2")
    delta = 1.0 - dh / p
    if delta <= 0:
        raise InputError("prying requires p_tributary_in > d_hole_in")
    rho = b_p / a_p
    t_c = math.sqrt((4.0 * B_cap * b_p) / (phi * p * Fu))
    alpha_p = (1.0 / (delta * (1.0 + rho))) * (((t_c / t) ** 2) - 1.0)
    if alpha_p <= 0.0:
        Q_factor = 1.0
        prying_mode = "no_prying_plate_rigid"
    elif alpha_p >= 1.0:
        Q_factor = ((t / t_c) ** 2) * (1.0 + delta)
        prying_mode = "plate_bending_governs"
    else:
        Q_factor = ((t / t_c) ** 2) * (1.0 + delta * alpha_p)
        prying_mode = "bolt_and_plate_combined"
    T_avail = B_cap * min(1.0, Q_factor)
    alpha_demand = min(1.0, max(0.0, (1.0 / delta) * ((T / B_cap) * ((t_c / t) ** 2) - 1.0)))
    q_prying = B_cap * delta * alpha_demand * rho * ((t / t_c) ** 2) if alpha_demand > 0 else 0.0
    t_min_for_T = math.sqrt((4.0 * T * b_p) / (phi * p * Fu * (1.0 + delta * alpha_demand)))
    return {
        "b_prime_in": round(b_p, 4),
        "a_prime_in": round(a_p, 4),
        "delta": round(delta, 4),
        "rho": round(rho, 4),
        "t_c_in": round(t_c, 4),
        "alpha_prime": round(alpha_p, 4),
        "prying_mode": prying_mode,
        "T_available_kip": round(T_avail, 3),
        "estimated_prying_force_Q_kip": round(q_prying, 3),
        "t_min_required_in": round(t_min_for_T, 4),
        "dcr": round(T / T_avail, 4) if T_avail > 0 else None,
        "status": "pass" if T <= T_avail else "fail",
    }


def check_steel_connection_and_baseplate(data: object) -> dict[str, Any]:
    """Screen steel gusset/plate/weld (AISC 360 Ch. D/J), column base plate (DG 1), and prying action."""
    data = mapping(data, "input")
    allowed = {"connection_id", "evidence", "plate_gusset", "base_plate", "prying"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("plate_gusset", "base_plate", "prying")):
        raise InputError("provide at least one of plate_gusset, base_plate or prying")
    return {
        "status": "partial",
        "connection_id": text(data.get("connection_id", "connection"), "connection_id"),
        "evidence": text(data["evidence"], "evidence"),
        "plate_gusset": _plate_and_gusset(mapping(data["plate_gusset"], "plate_gusset")) if "plate_gusset" in data else None,
        "base_plate": _base_plate(mapping(data["base_plate"], "base_plate")) if "base_plate" in data else None,
        "prying": _prying_action(mapping(data["prying"], "prying")) if "prying" in data else None,
        "limitations": (
            "Applies AISC 360 Ch. D/J tension yielding, rupture, Whitmore width/Thornton buckling, block shear, "
            "fillet weld directional strength, AISC Design Guide 1 base plate bearing/flexure/anchor tension, and "
            "AISC Manual Part 9 prying action. Verify weld minimum/maximum sizes, bolt bearing/slip, gusset interface "
            "forces (UFM), concrete anchor breakout (use check_concrete_anchors_aci318) and seismic detailing."
        ),
    }
