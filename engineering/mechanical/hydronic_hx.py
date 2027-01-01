"""General plate heat exchanger (LMTD/e-NTU), expansion & buffer tanks, valve Cv balancing, pump TAB & NPSHa checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

# Approximate fluid properties (sg, cp_btu_lb_F) at ~70-95 F
_FLUID_PROPS: dict[str, tuple[float, float]] = {
    "water": (1.000, 1.000),
    "pg25": (1.023, 0.945),
    "pg30": (1.029, 0.925),
    "pg35": (1.034, 0.905),
    "pg40": (1.038, 0.885),
    "pg50": (1.044, 0.850),
    "eg30": (1.045, 0.870),
    "eg40": (1.058, 0.835),
    "eg50": (1.072, 0.795),
    "pao_dielectric": (0.800, 0.520),
    "synthetic_ester": (0.920, 0.470),
    "mineral_oil_dielectric": (0.850, 0.460),
    "fluorocarbon": (1.620, 0.270),
    "diesel": (0.850, 0.450),
}


def _plate_hx(spec: dict[str, Any]) -> dict[str, Any]:
    """Counterflow/parallel-flow plate HX LMTD, UA, required area, glycol flows & optional heat-pump booster."""
    req = {"duty_kw", "hot_in_F", "hot_out_F", "cold_in_F", "cold_out_F"}
    opt = {
        "hot_fluid", "cold_fluid", "hot_sg", "hot_cp", "cold_sg", "cold_cp",
        "U_btu_hr_ft2_F", "fouling_factor_hr_ft2_F_btu", "flow_arrangement",
        "heat_pump_cop", "evidence",
    }
    check_keys(spec, req, req | opt, "plate_hx")
    q_kw = number(spec["duty_kw"], "plate_hx.duty_kw")
    q_btuh = q_kw * 3412.142
    thi = signed_number(spec["hot_in_F"], "plate_hx.hot_in_F")
    tho = signed_number(spec["hot_out_F"], "plate_hx.hot_out_F")
    tci = signed_number(spec["cold_in_F"], "plate_hx.cold_in_F")
    tco = signed_number(spec["cold_out_F"], "plate_hx.cold_out_F")
    if thi <= tho or tco <= tci:
        raise InputError("plate_hx requires hot_in_F > hot_out_F and cold_out_F > cold_in_F")

    arr = text(spec.get("flow_arrangement", "counterflow"), "plate_hx.flow_arrangement").lower()
    if arr == "counterflow":
        dt1 = thi - tco
        dt2 = tho - tci
    elif arr == "parallel":
        dt1 = thi - tci
        dt2 = tho - tco
    else:
        raise InputError("plate_hx.flow_arrangement must be counterflow or parallel")
    if dt1 <= 0.0 or dt2 <= 0.0:
        raise InputError(f"temperature cross detected in {arr} HX (dt1={dt1:.2f} F, dt2={dt2:.2f} F)")
    lmtd = dt1 if abs(dt1 - dt2) < 1e-6 else ((dt1 - dt2) / math.log(dt1 / dt2))

    hf = text(spec.get("hot_fluid", "pg25"), "plate_hx.hot_fluid").lower()
    cf = text(spec.get("cold_fluid", "water"), "plate_hx.cold_fluid").lower()
    h_sg_d, h_cp_d = _FLUID_PROPS.get(hf, (1.0, 1.0))
    c_sg_d, c_cp_d = _FLUID_PROPS.get(cf, (1.0, 1.0))
    h_sg = number(spec.get("hot_sg", h_sg_d), "plate_hx.hot_sg")
    h_cp = number(spec.get("hot_cp", h_cp_d), "plate_hx.hot_cp")
    c_sg = number(spec.get("cold_sg", c_sg_d), "plate_hx.cold_sg")
    c_cp = number(spec.get("cold_cp", c_cp_d), "plate_hx.cold_cp")

    gpm_hot = q_btuh / (500.4 * h_sg * h_cp * (thi - tho))
    gpm_cold = q_btuh / (500.4 * c_sg * c_cp * (tco - tci))
    ua = q_btuh / lmtd
    # Effectiveness epsilon = Q / (C_min * (Thi - Tci))
    c_hot = q_btuh / (thi - tho)
    c_cold = q_btuh / (tco - tci)
    c_min = min(c_hot, c_cold)
    eps = q_btuh / (c_min * (thi - tci))
    ntu = ua / c_min

    out: dict[str, Any] = {
        "duty_kw": q_kw, "duty_btuh": round(q_btuh, 0),
        "hot_flow_gpm": round(gpm_hot, 2), "cold_flow_gpm": round(gpm_cold, 2),
        "approach_min_F": round(min(dt1, dt2), 2),
        "LMTD_F": round(lmtd, 3), "UA_btu_hr_F": round(ua, 1),
        "effectiveness": round(eps, 4), "NTU": round(ntu, 3),
    }
    if "U_btu_hr_ft2_F" in spec:
        u_clean = number(spec["U_btu_hr_ft2_F"], "plate_hx.U_btu_hr_ft2_F")
        rf = number(spec.get("fouling_factor_hr_ft2_F_btu", 0.0), "plate_hx.fouling_factor_hr_ft2_F_btu", allow_zero=True)
        u_design = 1.0 / (1.0 / u_clean + rf)
        out["U_design_btu_hr_ft2_F"] = round(u_design, 2)
        out["required_area_ft2"] = round(ua / u_design, 2)
    if "heat_pump_cop" in spec:
        cop = number(spec["heat_pump_cop"], "plate_hx.heat_pump_cop")
        if cop <= 1.0:
            raise InputError("heat_pump_cop must be > 1.0")
        q_cond_kw = q_kw * (cop / (cop - 1.0))
        w_comp_kw = q_cond_kw - q_kw
        out["booster_heat_pump"] = {
            "COP_heating": cop,
            "compressor_input_kw": round(w_comp_kw, 2),
            "district_heat_delivered_kw": round(q_cond_kw, 2),
        }
    return out


def _expansion_and_buffer_tank(spec: dict[str, Any]) -> dict[str, Any]:
    """ASHRAE closed-loop bladder expansion tank sizing and/or chilled-water ride-through thermal buffer tank."""
    allowed = {"expansion_tank", "buffer_tank", "evidence"}
    check_keys(spec, set(), allowed, "expansion_and_buffer_tank")
    if "expansion_tank" not in spec and "buffer_tank" not in spec:
        raise InputError("expansion_and_buffer_tank requires expansion_tank and/or buffer_tank")

    out: dict[str, Any] = {}
    if "expansion_tank" in spec:
        et = mapping(spec["expansion_tank"], "expansion_tank")
        check_keys(
            et, {"system_volume_gal", "t_min_F", "t_max_F", "p_min_psig", "p_max_psig"},
            {"system_volume_gal", "t_min_F", "t_max_F", "p_min_psig", "p_max_psig",
             "thermal_expansion_coeff_per_F", "pipe_alpha_per_F", "p_atm_psia"},
            "expansion_tank",
        )
        vs = number(et["system_volume_gal"], "expansion_tank.system_volume_gal")
        t1 = signed_number(et["t_min_F"], "expansion_tank.t_min_F")
        t2 = signed_number(et["t_max_F"], "expansion_tank.t_max_F")
        if t2 <= t1:
            raise InputError("expansion_tank.t_max_F must exceed t_min_F")
        patm = number(et.get("p_atm_psia", 14.7), "expansion_tank.p_atm_psia")
        p1 = number(et["p_min_psig"], "expansion_tank.p_min_psig", allow_zero=True) + patm
        p2 = number(et["p_max_psig"], "expansion_tank.p_max_psig") + patm
        if p2 <= p1:
            raise InputError("expansion_tank.p_max_psig must exceed p_min_psig")
        # Default water volumetric expansion (~0.00018/F avg over 45-120 F; PG25 is ~0.00028/F)
        beta_f = number(et.get("thermal_expansion_coeff_per_F", 0.00020), "expansion_tank.thermal_expansion_coeff_per_F")
        alpha_p = number(et.get("pipe_alpha_per_F", 6.5e-6), "expansion_tank.pipe_alpha_per_F", allow_zero=True)
        dt = t2 - t1
        net_exp_frac = max(0.0, beta_f * dt - 3.0 * alpha_p * dt)
        v_acc = vs * net_exp_frac
        acc_factor = 1.0 - (p1 / p2)
        v_tank = v_acc / acc_factor
        out["expansion_tank"] = {
            "acceptance_volume_gal": round(v_acc, 2),
            "acceptance_factor": round(acc_factor, 4),
            "min_precharge_psig": round(p1 - patm, 2),
            "required_total_tank_volume_gal": round(v_tank, 1),
        }

    if "buffer_tank" in spec:
        bt = mapping(spec["buffer_tank"], "buffer_tank")
        check_keys(
            bt, {"it_load_kw", "ride_through_min", "allowable_delta_T_F"},
            {"it_load_kw", "ride_through_min", "allowable_delta_T_F", "fluid", "sg", "cp",
             "stratification_efficiency", "provided_volume_gal", "tank_count"},
            "buffer_tank",
        )
        q_kw = number(bt["it_load_kw"], "buffer_tank.it_load_kw")
        rt_min = number(bt["ride_through_min"], "buffer_tank.ride_through_min")
        dt_f = number(bt["allowable_delta_T_F"], "buffer_tank.allowable_delta_T_F")
        fl = text(bt.get("fluid", "water"), "buffer_tank.fluid").lower()
        sg_d, cp_d = _FLUID_PROPS.get(fl, (1.0, 1.0))
        sg = number(bt.get("sg", sg_d), "buffer_tank.sg")
        cp = number(bt.get("cp", cp_d), "buffer_tank.cp")
        eta_st = number(bt.get("stratification_efficiency", 0.85), "buffer_tank.stratification_efficiency")
        if eta_st > 1.0:
            raise InputError("buffer_tank.stratification_efficiency must be <= 1.0")
        q_btu = q_kw * 3412.142 * (rt_min / 60.0)
        # 1 gal water = 8.337 lb -> required usable volume = Q_btu / (8.337 * sg * cp * dT * eta_strat)
        v_req_gal = q_btu / (8.337 * sg * cp * dt_f * eta_st)
        b_out: dict[str, Any] = {
            "energy_absorbed_btu": round(q_btu, 0),
            "required_total_volume_gal": round(v_req_gal, 1),
        }
        if "provided_volume_gal" in bt:
            cnt = number(bt.get("tank_count", 1.0), "buffer_tank.tank_count")
            v_prov = cnt * number(bt["provided_volume_gal"], "buffer_tank.provided_volume_gal")
            act_min = rt_min * (v_prov / v_req_gal)
            b_out["provided_total_volume_gal"] = round(v_prov, 1)
            b_out["achievable_ride_through_min"] = round(act_min, 2)
            b_out["status"] = "pass" if v_prov >= v_req_gal else "fail"
        out["buffer_tank"] = b_out
    return out


def _valve_balancing_and_pump_tab(spec: dict[str, Any]) -> dict[str, Any]:
    """Valve Cv/authority balancing schedule and pump affinity-law TAB / NPSHa reconciliation."""
    allowed = {"valves", "pump_tab", "npsha", "evidence"}
    check_keys(spec, set(), allowed, "valve_balancing_and_pump_tab")
    if not any(k in spec for k in ("valves", "pump_tab", "npsha")):
        raise InputError("valve_balancing_and_pump_tab requires valves, pump_tab and/or npsha")

    out: dict[str, Any] = {}
    if "valves" in spec:
        v_rows: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["valves"], "valves")):
            lbl = f"valves[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "flow_gpm", "valve_dp_psi"},
                {"id", "flow_gpm", "valve_dp_psi", "coil_dp_psi", "sg", "selected_Cv", "min_authority"},
                lbl,
            )
            q = number(item["flow_gpm"], f"{lbl}.flow_gpm")
            dp_v = number(item["valve_dp_psi"], f"{lbl}.valve_dp_psi")
            sg = number(item.get("sg", 1.0), f"{lbl}.sg")
            cv_req = q * math.sqrt(sg / dp_v)
            rec: dict[str, Any] = {"id": text(item["id"], f"{lbl}.id"), "required_Cv": round(cv_req, 3)}
            if "coil_dp_psi" in item:
                dp_c = number(item["coil_dp_psi"], f"{lbl}.coil_dp_psi", allow_zero=True)
                auth = dp_v / (dp_v + dp_c)
                rec["valve_authority"] = round(auth, 3)
                if "min_authority" in item:
                    rec["authority_status"] = "pass" if auth >= number(item["min_authority"], f"{lbl}.min_authority") else "fail"
            if "selected_Cv" in item:
                cv_sel = number(item["selected_Cv"], f"{lbl}.selected_Cv")
                dp_actual = sg * ((q / cv_sel) ** 2)
                rec["selected_Cv"] = cv_sel
                rec["actual_full_open_dp_psi"] = round(dp_actual, 3)
                rec["sizing_status"] = "pass" if cv_sel >= cv_req else "fail_undersized"
            v_rows.append(rec)
        out["valves"] = v_rows

    if "pump_tab" in spec:
        pt = mapping(spec["pump_tab"], "pump_tab")
        check_keys(
            pt, {"rated_flow_gpm", "rated_head_ft", "rated_rpm", "measured_flow_gpm", "measured_head_ft", "measured_rpm"},
            {"rated_flow_gpm", "rated_head_ft", "rated_rpm", "rated_bhp", "rated_impeller_in",
             "measured_flow_gpm", "measured_head_ft", "measured_rpm", "measured_bhp", "measured_impeller_in",
             "sg", "tolerance_pct"},
            "pump_tab",
        )
        q1 = number(pt["rated_flow_gpm"], "pump_tab.rated_flow_gpm")
        h1 = number(pt["rated_head_ft"], "pump_tab.rated_head_ft")
        n1 = number(pt["rated_rpm"], "pump_tab.rated_rpm")
        q2 = number(pt["measured_flow_gpm"], "pump_tab.measured_flow_gpm")
        h2 = number(pt["measured_head_ft"], "pump_tab.measured_head_ft")
        n2 = number(pt["measured_rpm"], "pump_tab.measured_rpm")
        sg = number(pt.get("sg", 1.0), "pump_tab.sg")
        tol = number(pt.get("tolerance_pct", 5.0), "pump_tab.tolerance_pct")
        d_ratio = (
            number(pt["measured_impeller_in"], "measured_impeller_in") / number(pt["rated_impeller_in"], "rated_impeller_in")
            if ("measured_impeller_in" in pt and "rated_impeller_in" in pt) else 1.0
        )
        n_ratio = n2 / n1
        q_pred = q1 * n_ratio * d_ratio
        h_pred = h1 * (n_ratio ** 2) * (d_ratio ** 2)
        q_err = 100.0 * (q2 - q_pred) / q_pred
        h_err = 100.0 * (h2 - h_pred) / h_pred
        p_out: dict[str, Any] = {
            "predicted_flow_gpm": round(q_pred, 2), "flow_deviation_pct": round(q_err, 2),
            "predicted_head_ft": round(h_pred, 2), "head_deviation_pct": round(h_err, 2),
            "curve_match_status": "pass" if (abs(q_err) <= tol and abs(h_err) <= tol) else "fail_anomaly",
        }
        if "measured_bhp" in pt:
            bhp2 = number(pt["measured_bhp"], "pump_tab.measured_bhp")
            whp = (q2 * h2 * sg) / 3960.0
            p_out["hydraulic_efficiency_pct"] = round(100.0 * whp / bhp2, 2)
            if "rated_bhp" in pt:
                bhp_pred = number(pt["rated_bhp"], "pump_tab.rated_bhp") * (n_ratio ** 3) * (d_ratio ** 3)
                p_out["predicted_bhp"] = round(bhp_pred, 2)
                p_out["bhp_deviation_pct"] = round(100.0 * (bhp2 - bhp_pred) / bhp_pred, 2)
        out["pump_tab"] = p_out

    if "npsha" in spec:
        np_s = mapping(spec["npsha"], "npsha")
        check_keys(
            np_s, {"static_suction_head_ft", "suction_friction_loss_ft", "vapor_pressure_psia", "npshr_ft"},
            {"p_atm_psia", "tank_gauge_psig", "sg", "static_suction_head_ft",
             "suction_friction_loss_ft", "vapor_pressure_psia", "npshr_ft", "min_margin_ft"},
            "npsha",
        )
        sg = number(np_s.get("sg", 1.0), "npsha.sg")
        p_surf = number(np_s.get("p_atm_psia", 14.7), "npsha.p_atm_psia") + signed_number(np_s.get("tank_gauge_psig", 0.0), "npsha.tank_gauge_psig")
        p_vp = number(np_s["vapor_pressure_psia"], "npsha.vapor_pressure_psia", allow_zero=True)
        # Positive static_suction_head_ft = flooded suction; negative = suction lift!
        h_s = signed_number(np_s["static_suction_head_ft"], "npsha.static_suction_head_ft")
        h_f = number(np_s["suction_friction_loss_ft"], "npsha.suction_friction_loss_ft", allow_zero=True)
        npshr = number(np_s["npshr_ft"], "npsha.npshr_ft")
        min_m = number(np_s.get("min_margin_ft", 2.0), "npsha.min_margin_ft", allow_zero=True)
        npsha = ((p_surf - p_vp) * 2.3067 / sg) + h_s - h_f
        out["npsha"] = {
            "NPSHa_ft": round(npsha, 2), "NPSHr_ft": npshr,
            "margin_ft": round(npsha - npshr, 2),
            "status": "pass" if (npsha - npshr) >= min_m else "fail_cavitation_risk",
        }
    return out


def _parallel_manifold_balancing(spec: dict[str, Any]) -> dict[str, Any]:
    """Multi-branch parallel CDU / immersion / RDHx / cold-plate manifold balancing solver."""
    req = {"branches"}
    opt = {
        "arrangement", "fluid", "sg", "header_bay_dp_psi", "min_valve_dp_psi",
        "min_authority", "evidence",
    }
    check_keys(spec, req, req | opt, "parallel_manifold_balancing")
    arr = text(spec.get("arrangement", "direct_return"), "parallel_manifold_balancing.arrangement").lower()
    if arr not in ("direct_return", "reverse_return"):
        raise InputError("parallel_manifold_balancing.arrangement must be direct_return or reverse_return")
    fl = text(spec.get("fluid", "water"), "parallel_manifold_balancing.fluid").lower()
    sg_def, _ = _FLUID_PROPS.get(fl, (1.0, 1.0))
    sg = number(spec.get("sg", sg_def), "parallel_manifold_balancing.sg")
    bay_dp = number(spec.get("header_bay_dp_psi", 0.0), "parallel_manifold_balancing.header_bay_dp_psi", allow_zero=True)
    min_v_dp = number(spec.get("min_valve_dp_psi", 1.0), "parallel_manifold_balancing.min_valve_dp_psi", allow_zero=True)
    min_auth = number(spec["min_authority"], "parallel_manifold_balancing.min_authority") if "min_authority" in spec else None

    raw_branches = sequence(spec["branches"], "parallel_manifold_balancing.branches")
    if not raw_branches:
        raise InputError("parallel_manifold_balancing.branches must not be empty")
    n_br = len(raw_branches)

    parsed: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_branches):
        lbl = f"branches[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item,
            {"id", "flow_gpm", "unit_dp_psi"},
            {"id", "flow_gpm", "unit_dp_psi", "branch_runout_dp_psi", "header_path_dp_psi"},
            lbl,
        )
        hdr_dp = (
            number(item["header_path_dp_psi"], f"{lbl}.header_path_dp_psi", allow_zero=True)
            if "header_path_dp_psi" in item
            else (2.0 * idx * bay_dp if arr == "direct_return" else (n_br - 1) * bay_dp)
        )
        u_dp = number(item["unit_dp_psi"], f"{lbl}.unit_dp_psi")
        run_dp = number(item.get("branch_runout_dp_psi", 0.0), f"{lbl}.branch_runout_dp_psi", allow_zero=True)
        parsed.append({
            "id": text(item["id"], f"{lbl}.id"),
            "flow_gpm": number(item["flow_gpm"], f"{lbl}.flow_gpm"),
            "unit_dp_psi": u_dp,
            "runout_dp_psi": run_dp,
            "header_dp_psi": hdr_dp,
            "path_dp_no_valve_psi": u_dp + run_dp + hdr_dp,
        })

    idx_branch = max(parsed, key=lambda b: b["path_dp_no_valve_psi"])
    req_manifold_dp = idx_branch["path_dp_no_valve_psi"] + min_v_dp
    total_gpm = sum(b["flow_gpm"] for b in parsed)

    rows_out: list[dict[str, Any]] = []
    for b in parsed:
        v_dp = max(min_v_dp, req_manifold_dp - b["path_dp_no_valve_psi"])
        cv = (b["flow_gpm"] * math.sqrt(sg / v_dp)) if v_dp > 0 else math.inf
        auth = v_dp / (v_dp + b["unit_dp_psi"]) if (v_dp + b["unit_dp_psi"]) > 0 else 1.0
        # Unbalanced natural flow ratio relative to design flow (sqrt(manifold_no_valve / path_dp))
        unbal_ratio = math.sqrt(idx_branch["path_dp_no_valve_psi"] / max(b["path_dp_no_valve_psi"], 1e-6))
        rec: dict[str, Any] = {
            "id": b["id"],
            "flow_gpm": round(b["flow_gpm"], 2),
            "path_dp_without_valve_psi": round(b["path_dp_no_valve_psi"], 3),
            "required_valve_dp_psi": round(v_dp, 3),
            "required_Cv": round(cv, 3) if math.isfinite(cv) else None,
            "valve_authority": round(auth, 3),
            "unbalanced_flow_ratio": round(unbal_ratio, 3),
        }
        if min_auth is not None:
            rec["authority_status"] = "pass" if auth >= min_auth else "fail"
        rows_out.append(rec)

    return {
        "arrangement": arr,
        "fluid": fl,
        "sg": sg,
        "branch_count": n_br,
        "total_flow_gpm": round(total_gpm, 2),
        "index_branch_id": idx_branch["id"],
        "required_manifold_dp_psi": round(req_manifold_dp, 3),
        "required_manifold_head_ft": round(req_manifold_dp * 2.3066587 / sg, 2),
        "max_unbalanced_over_min_ratio": round(
            max(r["unbalanced_flow_ratio"] for r in rows_out) / max(min(r["unbalanced_flow_ratio"] for r in rows_out), 1e-6),
            3,
        ),
        "branches": rows_out,
    }


def size_heat_exchanger_and_hydronic_loop(data: object) -> dict[str, Any]:
    """Size plate heat exchangers (LMTD/e-NTU), expansion & thermal buffer tanks, valve Cv balancing & pump TAB/NPSHa."""
    data = mapping(data, "input")
    allowed = {
        "system_id", "evidence", "plate_hx", "expansion_and_buffer_tank",
        "valve_balancing_and_pump_tab", "parallel_manifold_balancing",
    }
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("plate_hx", "expansion_and_buffer_tank", "valve_balancing_and_pump_tab", "parallel_manifold_balancing")):
        raise InputError(
            "provide at least one of plate_hx, expansion_and_buffer_tank, valve_balancing_and_pump_tab or parallel_manifold_balancing"
        )
    out: dict[str, Any] = {
        "status": "partial",
        "system_id": text(data.get("system_id", "hydronic_loop"), "system_id"),
        "evidence": text(data["evidence"], "evidence"),
        "plate_hx": _plate_hx(mapping(data["plate_hx"], "plate_hx")) if "plate_hx" in data else None,
        "expansion_and_buffer_tank": (
            _expansion_and_buffer_tank(mapping(data["expansion_and_buffer_tank"], "expansion_and_buffer_tank"))
            if "expansion_and_buffer_tank" in data else None
        ),
        "valve_balancing_and_pump_tab": (
            _valve_balancing_and_pump_tab(mapping(data["valve_balancing_and_pump_tab"], "valve_balancing_and_pump_tab"))
            if "valve_balancing_and_pump_tab" in data else None
        ),
        "limitations": (
            "Applies counterflow/parallel LMTD and e-NTU plate HX relations, ASHRAE closed-loop expansion and "
            "stratified buffer-tank energy balance, Cv valve/manifold balancing, and affinity-law/NPSHa equations. "
            "Plate-port velocity/fouling curves, CFD tank baffle mixing, and VFD wire-to-water motor efficiency "
            "require independent verification."
        ),
    }
    if "parallel_manifold_balancing" in data:
        out["parallel_manifold_balancing"] = _parallel_manifold_balancing(
            mapping(data["parallel_manifold_balancing"], "parallel_manifold_balancing")
        )
    return out
