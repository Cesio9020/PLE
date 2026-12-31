"""General AASHTO 1993 pavement/CBR subgrade checker and crawler/outrigger crane-pad bearing & clearance checker."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

# PCA / ACI 360 standard CBR (%) to modulus of subgrade reaction k (pci) lookup
_CBR_TABLE = np.array([1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 15.0, 20.0, 30.0, 50.0, 80.0, 100.0])
_K_PCI_TABLE = np.array([40.0, 65.0, 100.0, 135.0, 165.0, 200.0, 225.0, 250.0, 300.0, 450.0, 550.0, 600.0])

# Standard normal deviate Z_R for common reliability percentages (AASHTO 1993 Table 4.1)
_ZR_TABLE = {
    50.0: 0.000, 75.0: -0.674, 80.0: -0.841, 85.0: -1.037,
    90.0: -1.282, 95.0: -1.645, 98.0: -2.054, 99.0: -2.327,
}


def _zr_from_reliability(rel_pct: float) -> float:
    if rel_pct in _ZR_TABLE:
        return _ZR_TABLE[rel_pct]
    from scipy.stats import norm
    if not (50.0 <= rel_pct < 100.0):
        raise InputError("reliability_pct must be in [50, 100)")
    return float(norm.ppf(1.0 - rel_pct / 100.0))


def _aashto_rigid_log_w18(
    D: float, zr: float, s0: float, dpsi: float, pt: float, sc: float, cd: float, j: float, ec: float, k: float
) -> float:
    d75 = D ** 0.75
    num = sc * cd * (d75 - 1.132)
    den = 215.63 * j * (d75 - 18.42 / ((ec / k) ** 0.25))
    if num <= 0.0 or den <= 0.0:
        return -1e9
    term_psi = math.log10(dpsi / 3.0) / (1.0 + (1.624e7 / ((D + 1.0) ** 8.46)))
    return zr * s0 + 7.35 * math.log10(D + 1.0) - 0.06 + term_psi + (4.22 - 0.32 * pt) * math.log10(num / den)


def _aashto_flex_log_w18(sn: float, zr: float, s0: float, dpsi: float, mr: float) -> float:
    term_psi = math.log10(dpsi / 2.7) / (0.40 + 1094.0 / ((sn + 1.0) ** 5.19))
    return zr * s0 + 9.36 * math.log10(sn + 1.0) - 0.20 + term_psi + 2.32 * math.log10(mr) - 8.07


def _pavement_subgrade(spec: dict[str, Any]) -> dict[str, Any]:
    """CBR-to-MR/k subgrade screening, undercut flags, and AASHTO 1993 rigid/flexible pavement sizing."""
    allowed = {
        "pavement_type", "cbr_tests", "min_cbr_required", "design_cbr", "subgrade_k_pci", "subgrade_MR_psi",
        "esals_W18", "traffic_index", "reliability_pct", "S0", "p0", "pt",
        "Sc_modulus_of_rupture_psi", "Cd_drainage", "J_load_transfer", "Ec_psi", "provided_slab_thickness_in",
        "provided_SN", "layers", "evidence",
    }
    check_keys(spec, set(), allowed, "pavement_subgrade")
    if not any(k in spec for k in ("cbr_tests", "design_cbr", "subgrade_k_pci", "subgrade_MR_psi")):
        raise InputError("pavement_subgrade requires cbr_tests, design_cbr, subgrade_k_pci or subgrade_MR_psi")

    out: dict[str, Any] = {}
    cbr_design = None
    if "cbr_tests" in spec:
        min_cbr = number(spec["min_cbr_required"], "pavement_subgrade.min_cbr_required") if "min_cbr_required" in spec else None
        vals: list[float] = []
        failing: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["cbr_tests"], "pavement_subgrade.cbr_tests")):
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                v = number(raw, f"cbr_tests[{idx}]")
                tid = f"CBR-{idx + 1}"
            else:
                item = mapping(raw, f"cbr_tests[{idx}]")
                check_keys(item, {"id", "cbr"}, {"id", "cbr", "location", "lime_pct"}, f"cbr_tests[{idx}]")
                tid = text(item["id"], f"cbr_tests[{idx}].id")
                v = number(item["cbr"], f"cbr_tests[{idx}].cbr")
            vals.append(v)
            if min_cbr is not None and v < min_cbr:
                failing.append({"id": tid, "cbr": v, "undercut_or_stabilize_required": True})
        if not vals:
            raise InputError("cbr_tests must not be empty")
        cbr_arr = np.array(vals, dtype=float)
        cbr_p15 = float(np.percentile(cbr_arr, 15))
        cbr_design = float(np.min(cbr_arr))
        out["cbr_summary"] = {
            "test_count": len(vals),
            "min_cbr": round(float(np.min(cbr_arr)), 2),
            "p15_cbr": round(cbr_p15, 2),
            "mean_cbr": round(float(np.mean(cbr_arr)), 2),
            "min_cbr_required": min_cbr,
            "failing_locations": failing,
            "status": "pass" if not failing else "fail_undercut_required",
        }
    if "design_cbr" in spec:
        cbr_design = number(spec["design_cbr"], "pavement_subgrade.design_cbr")

    mr_psi = None
    k_pci = None
    if cbr_design is not None:
        mr_mepdg = 2555.0 * (cbr_design ** 0.64)
        mr_1500 = 1500.0 * cbr_design
        k_pca = float(np.interp(cbr_design, _CBR_TABLE, _K_PCI_TABLE))
        mr_psi = mr_mepdg
        k_pci = k_pca
        out["subgrade_correlations"] = {
            "design_cbr": round(cbr_design, 2),
            "MR_mepdg_psi": round(mr_mepdg, 1),
            "MR_1500_cbr_psi": round(mr_1500, 1),
            "k_pca_pci": round(k_pca, 1),
        }
    if "subgrade_MR_psi" in spec:
        mr_psi = number(spec["subgrade_MR_psi"], "pavement_subgrade.subgrade_MR_psi")
    if "subgrade_k_pci" in spec:
        k_pci = number(spec["subgrade_k_pci"], "pavement_subgrade.subgrade_k_pci")

    # Traffic ESALs or Caltrans Traffic Index
    w18 = None
    if "esals_W18" in spec:
        w18 = number(spec["esals_W18"], "pavement_subgrade.esals_W18")
        ti = 9.0 * ((w18 / 1e6) ** 0.119)
        out["traffic"] = {"esals_W18": round(w18, 1), "equivalent_traffic_index": round(ti, 2)}
    elif "traffic_index" in spec:
        ti = number(spec["traffic_index"], "pavement_subgrade.traffic_index")
        w18 = 1e6 * ((ti / 9.0) ** (1.0 / 0.119))
        out["traffic"] = {"traffic_index": ti, "equivalent_esals_W18": round(w18, 1)}

    if w18 is not None:
        ptype = text(spec.get("pavement_type", "rigid"), "pavement_subgrade.pavement_type").lower()
        if ptype not in ("rigid", "flexible"):
            raise InputError("pavement_subgrade.pavement_type must be rigid or flexible")
        rel = number(spec.get("reliability_pct", 90.0), "pavement_subgrade.reliability_pct")
        zr = _zr_from_reliability(rel)
        target_log = math.log10(w18)

        if ptype == "rigid":
            if k_pci is None:
                raise InputError("rigid pavement design requires subgrade_k_pci or CBR input")
            s0 = number(spec.get("S0", 0.35), "pavement_subgrade.S0")
            p0 = number(spec.get("p0", 4.5), "pavement_subgrade.p0")
            pt = number(spec.get("pt", 2.5), "pavement_subgrade.pt")
            dpsi = p0 - pt
            if dpsi <= 0:
                raise InputError("p0 must exceed pt")
            sc = number(spec.get("Sc_modulus_of_rupture_psi", 650.0), "pavement_subgrade.Sc_modulus_of_rupture_psi")
            cd = number(spec.get("Cd_drainage", 1.0), "pavement_subgrade.Cd_drainage")
            j_fac = number(spec.get("J_load_transfer", 3.2), "pavement_subgrade.J_load_transfer")
            ec = number(spec.get("Ec_psi", 4.0e6), "pavement_subgrade.Ec_psi")

            # Solve required D (in) via bisection
            lo, hi = 4.0, 28.0
            for _ in range(80):
                mid = 0.5 * (lo + hi)
                if _aashto_rigid_log_w18(mid, zr, s0, dpsi, pt, sc, cd, j_fac, ec, k_pci) < target_log:
                    lo = mid
                else:
                    hi = mid
            d_req = 0.5 * (lo + hi)
            rig_out: dict[str, Any] = {
                "method": "AASHTO_1993_rigid",
                "k_used_pci": round(k_pci, 1),
                "Z_R": round(zr, 4),
                "required_slab_thickness_in": round(d_req, 2),
            }
            if "provided_slab_thickness_in" in spec:
                d_prov = number(spec["provided_slab_thickness_in"], "pavement_subgrade.provided_slab_thickness_in")
                cap_log = _aashto_rigid_log_w18(d_prov, zr, s0, dpsi, pt, sc, cd, j_fac, ec, k_pci)
                rig_out["provided_slab_thickness_in"] = d_prov
                rig_out["allowable_esals_W18"] = round(10.0 ** cap_log, 1)
                rig_out["status"] = "pass" if d_prov >= d_req else "fail"
            out["aashto_design"] = rig_out
        else:
            if mr_psi is None:
                raise InputError("flexible pavement design requires subgrade_MR_psi or CBR input")
            s0 = number(spec.get("S0", 0.45), "pavement_subgrade.S0")
            p0 = number(spec.get("p0", 4.2), "pavement_subgrade.p0")
            pt = number(spec.get("pt", 2.5), "pavement_subgrade.pt")
            dpsi = p0 - pt
            if dpsi <= 0:
                raise InputError("p0 must exceed pt")
            lo, hi = 0.5, 14.0
            for _ in range(80):
                mid = 0.5 * (lo + hi)
                if _aashto_flex_log_w18(mid, zr, s0, dpsi, mr_psi) < target_log:
                    lo = mid
                else:
                    hi = mid
            sn_req = 0.5 * (lo + hi)
            sn_prov = number(spec["provided_SN"], "pavement_subgrade.provided_SN") if "provided_SN" in spec else None
            if sn_prov is None and "layers" in spec:
                sn_prov = 0.0
                for idx, raw in enumerate(sequence(spec["layers"], "pavement_subgrade.layers")):
                    li = mapping(raw, f"layers[{idx}]")
                    check_keys(li, {"thickness_in", "a_coeff"}, {"id", "thickness_in", "a_coeff", "m_drainage"}, f"layers[{idx}]")
                    sn_prov += (
                        number(li["thickness_in"], f"layers[{idx}].thickness_in")
                        * number(li["a_coeff"], f"layers[{idx}].a_coeff")
                        * number(li.get("m_drainage", 1.0), f"layers[{idx}].m_drainage")
                    )
            flex_out: dict[str, Any] = {
                "method": "AASHTO_1993_flexible",
                "MR_used_psi": round(mr_psi, 1),
                "Z_R": round(zr, 4),
                "required_SN": round(sn_req, 3),
            }
            if sn_prov is not None:
                flex_out["provided_SN"] = round(sn_prov, 3)
                flex_out["status"] = "pass" if sn_prov >= sn_req else "fail"
            out["aashto_design"] = flex_out
    return out


def _crane_pad(spec: dict[str, Any]) -> dict[str, Any]:
    """Crawler-track / outrigger-mat ground-bearing pressure, 2:1 subsurface spread, exclusion & boom clearance."""
    allowed = {
        "crane_type", "q_allow_psf",
        "outrigger_load_kip", "mat_length_ft", "mat_width_ft", "mat_thickness_ft",
        "total_vertical_load_kip", "overturning_moment_kip_ft", "track_count",
        "track_length_ft", "track_width_ft", "mat_spread_ratio",
        "buried_utility_depth_ft", "max_utility_surcharge_psf",
        "excavation_depth_ft", "edge_distance_ft", "exclusion_slope_h_to_v",
        "boom_clearance", "evidence",
    }
    check_keys(spec, {"q_allow_psf"}, allowed, "crane_pad")
    ctype = text(spec.get("crane_type", "outrigger"), "crane_pad.crane_type").lower()
    if ctype not in ("outrigger", "crawler_track"):
        raise InputError("crane_pad.crane_type must be outrigger or crawler_track")
    q_allow = number(spec["q_allow_psf"], "crane_pad.q_allow_psf")
    mat_t = number(spec.get("mat_thickness_ft", 0.0), "crane_pad.mat_thickness_ft", allow_zero=True)
    spread = number(spec.get("mat_spread_ratio", 1.0), "crane_pad.mat_spread_ratio", allow_zero=True)

    out: dict[str, Any] = {"crane_type": ctype, "q_allow_psf": q_allow}
    if ctype == "outrigger":
        for k in ("outrigger_load_kip", "mat_length_ft", "mat_width_ft"):
            if k not in spec:
                raise InputError(f"outrigger crane_pad requires {k}")
        P_lb = number(spec["outrigger_load_kip"], "crane_pad.outrigger_load_kip") * 1000.0
        Lm = number(spec["mat_length_ft"], "crane_pad.mat_length_ft")
        Wm = number(spec["mat_width_ft"], "crane_pad.mat_width_ft")
        # Effective contact footprint at subgrade (mat distributes through thickness if provided)
        L_eff = Lm + 2.0 * spread * mat_t
        W_eff = Wm + 2.0 * spread * mat_t
        q_max = P_lb / (L_eff * W_eff)
        req_area_ft2 = P_lb / q_allow
        out.update({
            "effective_bearing_L_ft": round(L_eff, 3),
            "effective_bearing_W_ft": round(W_eff, 3),
            "bearing_area_ft2": round(L_eff * W_eff, 2),
            "required_area_ft2": round(req_area_ft2, 2),
            "q_max_psf": round(q_max, 1),
            "bearing_dcr": round(q_max / q_allow, 4),
            "bearing_status": "pass" if q_max <= q_allow else "fail",
        })
        P_util = P_lb
        B_util, L_util = W_eff, L_eff
    else:
        for k in ("total_vertical_load_kip", "track_length_ft", "track_width_ft"):
            if k not in spec:
                raise InputError(f"crawler_track crane_pad requires {k}")
        P_tot = number(spec["total_vertical_load_kip"], "crane_pad.total_vertical_load_kip") * 1000.0
        M_ot = abs(signed_number(spec.get("overturning_moment_kip_ft", 0.0), "crane_pad.overturning_moment_kip_ft")) * 1000.0
        n_tr = number(spec.get("track_count", 2.0), "crane_pad.track_count")
        Lt = number(spec["track_length_ft"], "crane_pad.track_length_ft") + 2.0 * spread * mat_t
        Wt = number(spec["track_width_ft"], "crane_pad.track_width_ft") + 2.0 * spread * mat_t
        A_tot = n_tr * Lt * Wt
        e = M_ot / P_tot if P_tot > 0 else math.inf
        if e >= 0.5 * Lt:
            out.update({"contact_mode": "tipping_unstable", "eccentricity_ft": round(e, 3), "bearing_status": "fail"})
            return out
        if e <= Lt / 6.0:
            mode = "trapezoidal_full_track"
            q_max = (P_tot / A_tot) * (1.0 + 6.0 * e / Lt)
            q_min = (P_tot / A_tot) * (1.0 - 6.0 * e / Lt)
        else:
            mode = "triangular_partial_track"
            L_c = 3.0 * (0.5 * Lt - e)
            q_max = (2.0 * P_tot) / (n_tr * Wt * L_c)
            q_min = 0.0
        out.update({
            "contact_mode": mode,
            "eccentricity_ft": round(e, 3),
            "q_max_psf": round(q_max, 1),
            "q_min_psf": round(max(0.0, q_min), 1),
            "bearing_dcr": round(q_max / q_allow, 4),
            "bearing_status": "pass" if q_max <= q_allow else "fail",
        })
        P_util = P_tot / n_tr
        B_util, L_util = Wt, Lt

    # Optional 2:1 stress spread at buried utility depth
    if "buried_utility_depth_ft" in spec:
        z_u = number(spec["buried_utility_depth_ft"], "crane_pad.buried_utility_depth_ft")
        dq_u = P_util / ((B_util + z_u) * (L_util + z_u))
        u_rec: dict[str, Any] = {"depth_ft": z_u, "surcharge_2to1_psf": round(dq_u, 1)}
        if "max_utility_surcharge_psf" in spec:
            u_lim = number(spec["max_utility_surcharge_psf"], "crane_pad.max_utility_surcharge_psf")
            u_rec["limit_psf"] = u_lim
            u_rec["status"] = "pass" if dq_u <= u_lim else "fail"
        out["buried_utility_surcharge"] = u_rec

    # Optional excavation / slope exclusion zone check (edge distance >= slope * depth)
    if "excavation_depth_ft" in spec and "edge_distance_ft" in spec:
        d_ex = number(spec["excavation_depth_ft"], "crane_pad.excavation_depth_ft")
        d_edge = number(spec["edge_distance_ft"], "crane_pad.edge_distance_ft", allow_zero=True)
        ex_slope = number(spec.get("exclusion_slope_h_to_v", 1.0), "crane_pad.exclusion_slope_h_to_v")
        req_dist = ex_slope * d_ex
        out["exclusion_zone"] = {
            "required_setback_ft": round(req_dist, 2),
            "provided_edge_distance_ft": d_edge,
            "status": "pass" if d_edge >= req_dist else "fail",
        }

    # Optional boom-to-obstacle clearance check (2-D elevation plane along lift azimuth)
    if "boom_clearance" in spec:
        bc = mapping(spec["boom_clearance"], "crane_pad.boom_clearance")
        check_keys(
            bc,
            {"boom_length_ft", "pick_radius_ft", "obstacle_distance_ft", "obstacle_height_ft", "min_clearance_ft"},
            {"boom_length_ft", "pick_radius_ft", "pivot_height_ft", "pivot_offset_ft",
             "obstacle_distance_ft", "obstacle_height_ft", "min_clearance_ft"},
            "crane_pad.boom_clearance",
        )
        Lb = number(bc["boom_length_ft"], "boom_clearance.boom_length_ft")
        R_pick = number(bc["pick_radius_ft"], "boom_clearance.pick_radius_ft")
        z0 = number(bc.get("pivot_height_ft", 7.0), "boom_clearance.pivot_height_ft", allow_zero=True)
        x0 = number(bc.get("pivot_offset_ft", 4.0), "boom_clearance.pivot_offset_ft", allow_zero=True)
        x_obs = number(bc["obstacle_distance_ft"], "boom_clearance.obstacle_distance_ft")
        z_obs = number(bc["obstacle_height_ft"], "boom_clearance.obstacle_height_ft")
        min_clr = number(bc["min_clearance_ft"], "boom_clearance.min_clearance_ft", allow_zero=True)
        if R_pick <= x0 or (R_pick - x0) > Lb:
            raise InputError("boom_clearance requires pivot_offset_ft < pick_radius_ft <= pivot_offset_ft + boom_length_ft")
        cos_t = (R_pick - x0) / Lb
        sin_t = math.sqrt(max(0.0, 1.0 - cos_t * cos_t))
        theta_deg = math.degrees(math.acos(cos_t))
        # Closest point on boom segment [0, Lb] to obstacle top corner (x_obs, z_obs)
        dx = x_obs - x0
        dz = z_obs - z0
        t_proj = max(0.0, min(Lb, dx * cos_t + dz * sin_t))
        cx_b = x0 + t_proj * cos_t
        cz_b = z0 + t_proj * sin_t
        dist_perp = math.hypot(x_obs - cx_b, z_obs - cz_b)
        # Signed clearance (positive if boom passes ABOVE obstacle corner)
        z_boom_at_obs = z0 + dx * (sin_t / cos_t) if cos_t > 1e-6 else math.inf
        above_obs = z_boom_at_obs > z_obs
        signed_clr = dist_perp if above_obs else -dist_perp
        out["boom_clearance"] = {
            "boom_angle_deg": round(theta_deg, 2),
            "boom_height_at_obstacle_ft": round(z_boom_at_obs, 2),
            "vertical_margin_ft": round(z_boom_at_obs - z_obs, 2),
            "perpendicular_clearance_ft": round(signed_clr, 2),
            "min_clearance_ft": min_clr,
            "status": "pass" if signed_clr >= min_clr else "fail",
        }
    return out


def check_pavement_and_crane_bearing(data: object) -> dict[str, Any]:
    """Screen AASHTO 1993 pavement/CBR subgrade design and/or crane outrigger/track bearing and boom clearance."""
    data = mapping(data, "input")
    allowed = {"site_id", "evidence", "pavement_subgrade", "crane_pad"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "pavement_subgrade" not in data and "crane_pad" not in data:
        raise InputError("provide at least one of pavement_subgrade or crane_pad")
    return {
        "status": "partial",
        "site_id": text(data.get("site_id", "civil_surface"), "site_id"),
        "evidence": text(data["evidence"], "evidence"),
        "pavement_subgrade": (
            _pavement_subgrade(mapping(data["pavement_subgrade"], "pavement_subgrade"))
            if "pavement_subgrade" in data else None
        ),
        "crane_pad": _crane_pad(mapping(data["crane_pad"], "crane_pad")) if "crane_pad" in data else None,
        "limitations": (
            "Applies AASHTO 1993 empirical rigid/flexible pavement equations, PCA/MEPDG CBR correlations, rigid "
            "outrigger/crawler ground-bearing distribution, 2:1 stress spread, and centerline boom geometry. "
            "Crane mat bending/shear, boom physical half-depth/rigging swing, OSHA 1926.1408 high-voltage MAD "
            "rules, pavement joint/dowel detailing, and lime-soil swell/pH reactivity require separate verification."
        ),
    }
