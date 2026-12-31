"""General vehicle swept-path / heavy-haul route clearance and AREMA/AASHTO buried casing crossing checker."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

# Exact AREMA Ch. 1 §5 / Boussinesq Cooper E80 live-load rail pressure (psf, WITH impact) vs. cover depth (ft)
_AREMA_DEPTH_FT = np.array([2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 15.0, 20.0, 25.0, 30.0])
_AREMA_E80_PSF = np.array([3400.0, 2700.0, 2200.0, 1850.0, 1560.0, 1200.0, 960.0, 780.0, 590.0, 390.0, 270.0, 200.0])


def _vehicle_route(spec: dict[str, Any]) -> dict[str, Any]:
    """Swept-path turning radii, parabolic vertical-curve breakover, overhead sag, hose reach & culvert axle rating."""
    allowed = {
        "turning_envelope", "vertical_curves", "overhead_crossings",
        "grade_segments", "hose_reach_checks", "culvert_axle_check", "evidence",
    }
    check_keys(spec, set(), allowed, "vehicle_route")
    if not any(k in spec for k in (
        "turning_envelope", "vertical_curves", "overhead_crossings",
        "grade_segments", "hose_reach_checks", "culvert_axle_check",
    )):
        raise InputError("vehicle_route requires at least one check block")

    out: dict[str, Any] = {}

    # 1. Ackermann steady-state swept-path turning envelope
    if "turning_envelope" in spec:
        te = mapping(spec["turning_envelope"], "vehicle_route.turning_envelope")
        check_keys(
            te, {"vehicle_width_ft", "wheelbase_ft"},
            {"vehicle_width_ft", "wheelbase_ft", "front_overhang_ft", "trailer_wheelbase_ft",
             "outer_turning_radius_ft", "centerline_radius_ft", "available_lane_width_ft", "min_inner_radius_ft"},
            "turning_envelope",
        )
        W = number(te["vehicle_width_ft"], "turning_envelope.vehicle_width_ft")
        L1 = number(te["wheelbase_ft"], "turning_envelope.wheelbase_ft")
        Lfo = number(te.get("front_overhang_ft", 0.0), "turning_envelope.front_overhang_ft", allow_zero=True)
        L2 = number(te.get("trailer_wheelbase_ft", 0.0), "turning_envelope.trailer_wheelbase_ft", allow_zero=True)
        if "outer_turning_radius_ft" in te:
            R_out = number(te["outer_turning_radius_ft"], "turning_envelope.outer_turning_radius_ft")
            front_arm = L1 + Lfo
            if R_out <= front_arm + 0.5 * W:
                raise InputError("outer_turning_radius_ft is geometrically smaller than vehicle wheelbase + overhang")
            R_rear = math.sqrt(R_out ** 2 - front_arm ** 2) - 0.5 * W
        elif "centerline_radius_ft" in te:
            R_rear = number(te["centerline_radius_ft"], "turning_envelope.centerline_radius_ft")
            R_out = math.sqrt((R_rear + 0.5 * W) ** 2 + (L1 + Lfo) ** 2)
        else:
            raise InputError("turning_envelope requires outer_turning_radius_ft or centerline_radius_ft")

        if L2 > 0.0:
            if R_rear <= L2:
                raise InputError("turning radius too tight for trailer_wheelbase_ft (jackknife)")
            R_in_center = math.sqrt(R_rear ** 2 - L2 ** 2)
        else:
            R_in_center = R_rear
        R_in = R_in_center - 0.5 * W
        swept_w = R_out - R_in
        te_out: dict[str, Any] = {
            "outer_swept_radius_ft": round(R_out, 2),
            "rear_axle_center_radius_ft": round(R_rear, 2),
            "inner_swept_radius_ft": round(R_in, 2),
            "swept_path_width_ft": round(swept_w, 2),
            "offtracking_ft": round(swept_w - W, 2),
        }
        ok = R_in > 0.0
        if "available_lane_width_ft" in te:
            avail_w = number(te["available_lane_width_ft"], "turning_envelope.available_lane_width_ft")
            te_out["available_lane_width_ft"] = avail_w
            ok = ok and (swept_w <= avail_w)
        if "min_inner_radius_ft" in te:
            min_r = number(te["min_inner_radius_ft"], "turning_envelope.min_inner_radius_ft", allow_zero=True)
            te_out["min_inner_radius_ft"] = min_r
            ok = ok and (R_in >= min_r)
        te_out["status"] = "pass" if ok else "fail"
        out["turning_envelope"] = te_out

    # 2. Vertical-curve crest/sag breakover ground clearance
    if "vertical_curves" in spec:
        vc_rows: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["vertical_curves"], "vehicle_route.vertical_curves")):
            lbl = f"vertical_curves[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "g1_pct", "g2_pct", "wheelbase_ft", "ground_clearance_in"},
                {"id", "g1_pct", "g2_pct", "curve_length_ft", "wheelbase_ft", "ground_clearance_in", "overhang_ft"},
                lbl,
            )
            g1 = signed_number(item["g1_pct"], f"{lbl}.g1_pct") / 100.0
            g2 = signed_number(item["g2_pct"], f"{lbl}.g2_pct") / 100.0
            Lv = number(item.get("curve_length_ft", 0.0), f"{lbl}.curve_length_ft", allow_zero=True)
            Lwb = number(item["wheelbase_ft"], f"{lbl}.wheelbase_ft")
            h_clr = number(item["ground_clearance_in"], f"{lbl}.ground_clearance_in")
            A = abs(g2 - g1)
            curve_kind = "crest" if g1 > g2 else "sag"
            if Lv > 0.0 and Lwb <= Lv:
                dy_ft = (A * (Lwb ** 2)) / (8.0 * Lv)
            else:
                dy_ft = (A / 4.0) * (Lwb - 0.5 * Lv)
            dy_in = dy_ft * 12.0
            oh_in = 0.0
            if "overhang_ft" in item and curve_kind == "sag":
                Loh = number(item["overhang_ft"], f"{lbl}.overhang_ft", allow_zero=True)
                # End overhang rise relative to front/rear axle tangent on a sag curve
                oh_ft = (A * (Loh ** 2)) / (2.0 * Lv) if (Lv > 0.0 and Loh <= Lv) else (A * max(0.0, Loh - 0.5 * Lv))
                oh_in = oh_ft * 12.0
            gov_drop_in = max(dy_in, oh_in)
            vc_rows.append({
                "id": text(item["id"], f"{lbl}.id"),
                "curve_type": curve_kind,
                "grade_change_pct": round(A * 100.0, 2),
                "mid_chord_rise_in": round(dy_in, 2),
                "overhang_intrusion_in": round(oh_in, 2),
                "ground_clearance_in": h_clr,
                "remaining_clearance_in": round(h_clr - gov_drop_in, 2),
                "status": "pass" if gov_drop_in <= h_clr else "fail",
            })
        out["vertical_curves"] = vc_rows

    # 3. Overhead-line parabolic sag & vertical clearance
    if "overhead_crossings" in spec:
        oh_rows: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["overhead_crossings"], "vehicle_route.overhead_crossings")):
            lbl = f"overhead_crossings[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "vehicle_height_ft", "min_clearance_ft"},
                {"id", "attach_height_ft", "span_ft", "unit_weight_lb_per_ft", "tension_lb",
                 "sag_ft", "lowest_wire_height_ft", "vehicle_height_ft", "min_clearance_ft"},
                lbl,
            )
            vh = number(item["vehicle_height_ft"], f"{lbl}.vehicle_height_ft")
            min_c = number(item["min_clearance_ft"], f"{lbl}.min_clearance_ft", allow_zero=True)
            if "lowest_wire_height_ft" in item:
                wire_h = number(item["lowest_wire_height_ft"], f"{lbl}.lowest_wire_height_ft")
                sag_ft = 0.0
            elif "attach_height_ft" in item:
                ah = number(item["attach_height_ft"], f"{lbl}.attach_height_ft")
                if "sag_ft" in item:
                    sag_ft = number(item["sag_ft"], f"{lbl}.sag_ft", allow_zero=True)
                elif all(k in item for k in ("span_ft", "unit_weight_lb_per_ft", "tension_lb")):
                    sp = number(item["span_ft"], f"{lbl}.span_ft")
                    w = number(item["unit_weight_lb_per_ft"], f"{lbl}.unit_weight_lb_per_ft")
                    H_t = number(item["tension_lb"], f"{lbl}.tension_lb")
                    sag_ft = (w * (sp ** 2)) / (8.0 * H_t)
                else:
                    raise InputError(f"{lbl} requires sag_ft or (span_ft + unit_weight_lb_per_ft + tension_lb)")
                wire_h = ah - sag_ft
            else:
                raise InputError(f"{lbl} requires lowest_wire_height_ft or attach_height_ft")
            clr = wire_h - vh
            oh_rows.append({
                "id": text(item["id"], f"{lbl}.id"),
                "sag_ft": round(sag_ft, 3),
                "lowest_wire_height_ft": round(wire_h, 3),
                "clearance_ft": round(clr, 3),
                "min_clearance_ft": min_c,
                "status": "pass" if clr >= min_c else "fail",
            })
        out["overhead_crossings"] = oh_rows

    # 4. Longitudinal grade segments & hose-reach checks
    if "grade_segments" in spec:
        g_rows: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["grade_segments"], "vehicle_route.grade_segments")):
            lbl = f"grade_segments[{idx}]"
            item = mapping(raw, lbl)
            check_keys(item, {"id", "grade_pct", "max_grade_pct"}, {"id", "grade_pct", "max_grade_pct"}, lbl)
            gp = abs(signed_number(item["grade_pct"], f"{lbl}.grade_pct"))
            mg = number(item["max_grade_pct"], f"{lbl}.max_grade_pct")
            g_rows.append({"id": text(item["id"], f"{lbl}.id"), "grade_pct": gp, "max_grade_pct": mg, "status": "pass" if gp <= mg else "fail"})
        out["grade_segments"] = g_rows

    if "hose_reach_checks" in spec:
        h_rows: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["hose_reach_checks"], "vehicle_route.hose_reach_checks")):
            lbl = f"hose_reach_checks[{idx}]"
            item = mapping(raw, lbl)
            check_keys(item, {"id", "path_distance_ft", "max_hose_reach_ft"}, {"id", "path_distance_ft", "vertical_rise_ft", "max_hose_reach_ft"}, lbl)
            d_path = number(item["path_distance_ft"], f"{lbl}.path_distance_ft", allow_zero=True)
            v_rise = number(item.get("vertical_rise_ft", 0.0), f"{lbl}.vertical_rise_ft", allow_zero=True)
            lim = number(item["max_hose_reach_ft"], f"{lbl}.max_hose_reach_ft")
            tot_reach = d_path + v_rise
            h_rows.append({"id": text(item["id"], f"{lbl}.id"), "effective_reach_ft": round(tot_reach, 2), "max_hose_reach_ft": lim, "status": "pass" if tot_reach <= lim else "fail"})
        out["hose_reach_checks"] = h_rows

    # 5. Moving multi-axle live-load moment & shear on a box culvert / short span
    if "culvert_axle_check" in spec:
        ca = mapping(spec["culvert_axle_check"], "vehicle_route.culvert_axle_check")
        check_keys(
            ca, {"clear_span_ft", "axles"},
            {"clear_span_ft", "earth_cover_ft", "axle_width_ft", "axles",
             "impact_factor", "moment_capacity_kip_ft_per_ft", "shear_capacity_kip_per_ft"},
            "culvert_axle_check",
        )
        L = number(ca["clear_span_ft"], "culvert_axle_check.clear_span_ft")
        Hc = number(ca.get("earth_cover_ft", 0.0), "culvert_axle_check.earth_cover_ft", allow_zero=True)
        w_ax = number(ca.get("axle_width_ft", 10.0), "culvert_axle_check.axle_width_ft")
        im_def = 1.0 + max(0.0, 0.33 * (1.0 - 0.125 * Hc))
        im = number(ca.get("impact_factor", im_def), "culvert_axle_check.impact_factor")
        w_eff = w_ax + 1.15 * Hc  # transverse distribution width per AASHTO LRFD
        axles: list[tuple[float, float]] = []
        for a_i, a_raw in enumerate(sequence(ca["axles"], "culvert_axle_check.axles")):
            ai = mapping(a_raw, f"axles[{a_i}]")
            check_keys(ai, {"offset_ft", "load_kip"}, {"offset_ft", "load_kip"}, f"axles[{a_i}]")
            axles.append((
                number(ai["offset_ft"], f"axles[{a_i}].offset_ft", allow_zero=True),
                number(ai["load_kip"], f"axles[{a_i}].load_kip", allow_zero=True) * im / w_eff,
            ))
        if not axles:
            raise InputError("culvert_axle_check.axles must not be empty")
        train_len = max(o for o, _ in axles)
        # Sweep front axle from 0 to L + train_len
        max_M = 0.0
        max_V = 0.0
        xs_eval = np.linspace(0.0, L, 41)
        for shift in np.linspace(0.0, L + train_len, 161):
            active = [(shift - off, p) for off, p in axles if 0.0 <= (shift - off) <= L]
            if not active:
                continue
            R_left = sum(p * (L - pos) / L for pos, p in active)
            R_right = sum(p * pos / L for pos, p in active)
            max_V = max(max_V, R_left, R_right)
            for x in xs_eval:
                M_x = R_left * x - sum(p * (x - pos) for pos, p in active if pos < x)
                if M_x > max_M:
                    max_M = M_x
        ca_out: dict[str, Any] = {
            "impact_factor_used": round(im, 3),
            "transverse_width_ft": round(w_eff, 2),
            "M_live_max_kip_ft_per_ft": round(max_M, 3),
            "V_live_max_kip_per_ft": round(max_V, 3),
        }
        if "moment_capacity_kip_ft_per_ft" in ca:
            mc = number(ca["moment_capacity_kip_ft_per_ft"], "culvert_axle_check.moment_capacity_kip_ft_per_ft")
            ca_out["moment_dcr"] = round(max_M / mc, 4)
            ca_out["moment_status"] = "pass" if max_M <= mc else "fail"
        if "shear_capacity_kip_per_ft" in ca:
            vc = number(ca["shear_capacity_kip_per_ft"], "culvert_axle_check.shear_capacity_kip_per_ft")
            ca_out["shear_dcr"] = round(max_V / vc, 4)
            ca_out["shear_status"] = "pass" if max_V <= vc else "fail"
        out["culvert_axle_check"] = ca_out
    return out


def _buried_casing_crossing(spec: dict[str, Any]) -> dict[str, Any]:
    """AREMA Cooper E80 / AASHTO HL-93 buried steel casing or pipe Spangler deflection, buckling & Barlow hoop check."""
    req = {"outer_diameter_in", "wall_thickness_in", "cover_depth_ft", "soil_unit_weight_pcf"}
    opt = {
        "live_load_type", "live_load_psf", "soil_modulus_Ep_psi",
        "E_pipe_psi", "Fy_psi", "internal_pressure_psi",
        "deflection_lag_DL", "bedding_K", "max_deflection_pct",
        "allowable_stress_factor", "min_buckling_fs", "evidence",
    }
    check_keys(spec, req, req | opt, "buried_casing_crossing")
    D_in = number(spec["outer_diameter_in"], "buried_casing_crossing.outer_diameter_in")
    t_in = number(spec["wall_thickness_in"], "buried_casing_crossing.wall_thickness_in")
    if 2.0 * t_in >= D_in:
        raise InputError("wall_thickness_in must be < outer_diameter_in / 2")
    Hc = number(spec["cover_depth_ft"], "buried_casing_crossing.cover_depth_ft")
    gamma = number(spec["soil_unit_weight_pcf"], "buried_casing_crossing.soil_unit_weight_pcf")
    ll_type = text(spec.get("live_load_type", "arema_e80"), "buried_casing_crossing.live_load_type").lower()
    if ll_type not in ("arema_e80", "aashto_hs20", "custom", "none"):
        raise InputError("live_load_type must be arema_e80, aashto_hs20, custom or none")

    E_pipe = number(spec.get("E_pipe_psi", 29000000.0), "buried_casing_crossing.E_pipe_psi")
    Fy = number(spec.get("Fy_psi", 35000.0), "buried_casing_crossing.Fy_psi")
    Ep = number(spec.get("soil_modulus_Ep_psi", 1000.0), "buried_casing_crossing.soil_modulus_Ep_psi", allow_zero=True)
    DL = number(spec.get("deflection_lag_DL", 1.0), "buried_casing_crossing.deflection_lag_DL")
    K_bed = number(spec.get("bedding_K", 0.10), "buried_casing_crossing.bedding_K")
    max_defl_pct = number(spec.get("max_deflection_pct", 3.0), "buried_casing_crossing.max_deflection_pct")
    allow_fac = number(spec.get("allowable_stress_factor", 0.50), "buried_casing_crossing.allowable_stress_factor")
    min_buck_fs = number(spec.get("min_buckling_fs", 2.0), "buried_casing_crossing.min_buckling_fs")

    # Prism dead earth load (psf & psi)
    pe_psf = gamma * Hc
    if ll_type == "arema_e80":
        pl_psf = float(np.interp(Hc, _AREMA_DEPTH_FT, _AREMA_E80_PSF))
    elif ll_type == "aashto_hs20":
        im = 1.0 + max(0.0, 0.33 * (1.0 - 0.125 * Hc))
        # Dual-tire 16 kip wheel distributed through 1.15*Hc
        pl_psf = (16000.0 * im) / ((1.67 + 1.15 * Hc) * (0.83 + 1.15 * Hc))
    elif ll_type == "custom":
        if "live_load_psf" not in spec:
            raise InputError("custom live_load_type requires live_load_psf")
        pl_psf = number(spec["live_load_psf"], "buried_casing_crossing.live_load_psf", allow_zero=True)
    else:
        pl_psf = 0.0

    p_tot_psi = (pe_psf + pl_psf) / 144.0
    R_in = 0.5 * (D_in - t_in)
    I_wall = (t_in ** 3) / 12.0  # in^4 / in
    pipe_stiff = E_pipe * I_wall / (R_in ** 3)  # psi

    # Spangler Iowa formula: delta_x / D = (DL * K * W_line / D) / (EI/R^3 + 0.061 * E')
    # Since W_line = p_tot_psi * D, W_line / D = p_tot_psi (with DL applied to earth load, 1.0 to live load)
    p_eff_defl_psi = (DL * pe_psf + pl_psf) / 144.0
    defl_pct = 100.0 * (K_bed * p_eff_defl_psi) / (pipe_stiff + 0.061 * Ep)

    # Ring compression wall stress & AWWA M11 elastic buckling pressure
    sigma_ring_psi = (p_tot_psi * D_in) / (2.0 * t_in)
    B_prime = 1.0 / (1.0 + 4.0 * math.exp(-0.065 * Hc))
    qa_buck_psi = math.sqrt(32.0 * B_prime * Ep * pipe_stiff) if Ep > 0 else (3.0 * pipe_stiff)
    fs_buck = qa_buck_psi / p_tot_psi if p_tot_psi > 0 else math.inf

    out: dict[str, Any] = {
        "live_load_type": ll_type,
        "earth_pressure_psf": round(pe_psf, 1),
        "live_load_pressure_psf": round(pl_psf, 1),
        "total_external_pressure_psi": round(p_tot_psi, 3),
        "ring_stiffness_EI_over_R3_psi": round(pipe_stiff, 3),
        "spangler_deflection_pct": round(defl_pct, 3),
        "max_deflection_pct": max_defl_pct,
        "deflection_status": "pass" if defl_pct <= max_defl_pct else "fail",
        "ring_wall_stress_psi": round(sigma_ring_psi, 1),
        "allowable_wall_stress_psi": round(allow_fac * Fy, 1),
        "wall_crushing_status": "pass" if sigma_ring_psi <= allow_fac * Fy else "fail",
        "critical_buckling_pressure_psi": round(qa_buck_psi, 2),
        "buckling_fs": round(fs_buck, 2),
        "buckling_status": "pass" if fs_buck >= min_buck_fs else "fail",
    }

    if "internal_pressure_psi" in spec:
        p_int = number(spec["internal_pressure_psi"], "buried_casing_crossing.internal_pressure_psi", allow_zero=True)
        sigma_hoop = (p_int * D_in) / (2.0 * t_in)
        out["barlow_hoop_stress_psi"] = round(sigma_hoop, 1)
        out["hoop_stress_ratio_to_Fy"] = round(sigma_hoop / Fy, 4)
        out["hoop_status"] = "pass" if sigma_hoop <= allow_fac * Fy else "fail"
    return out


def check_route_clearance_and_crossing(data: object) -> dict[str, Any]:
    """Screen heavy-haul / fire-apparatus route clearances and/or AREMA/AASHTO buried casing crossings."""
    data = mapping(data, "input")
    allowed = {"route_id", "evidence", "vehicle_route", "buried_casing_crossing"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "vehicle_route" not in data and "buried_casing_crossing" not in data:
        raise InputError("provide at least one of vehicle_route or buried_casing_crossing")
    return {
        "status": "partial",
        "route_id": text(data.get("route_id", "site_route"), "route_id"),
        "evidence": text(data["evidence"], "evidence"),
        "vehicle_route": _vehicle_route(mapping(data["vehicle_route"], "vehicle_route")) if "vehicle_route" in data else None,
        "buried_casing_crossing": (
            _buried_casing_crossing(mapping(data["buried_casing_crossing"], "buried_casing_crossing"))
            if "buried_casing_crossing" in data else None
        ),
        "limitations": (
            "Applies Ackermann steady-state swept-path geometry, parabolic vertical-curve breakover, parabolic "
            "overhead sag, simple-span AASHTO axle sweep, and AREMA Cooper E80 / Spangler / AWWA M11 / Barlow "
            "buried casing checks. Multi-axle steered-trailer kinematics, OSHA/NESC dynamic wind blowout sag, "
            "continuous multi-cell culvert frame moments, and AREMA minimum wall-thickness/cathodic tables "
            "require independent verification."
        ),
    }
