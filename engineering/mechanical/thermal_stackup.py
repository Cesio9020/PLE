"""General cold-plate thermal stack-up, pipe-insulation condensation thickness & side-stream filtration checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, signed_number, text


def _cold_plate_stackup(spec: dict[str, Any]) -> dict[str, Any]:
    """Direct-to-chip cold-plate junction-to-coolant thermal resistance stack-up with TIM aging & maldistribution."""
    req = {
        "chip_tdp_W", "supply_coolant_C", "nominal_branch_flow_lpm",
        "R_jc_C_per_W", "R_tim_C_per_W", "R_coldplate_nom_C_per_W", "max_junction_C",
    }
    opt = {
        "chips_in_series_on_branch", "fluid_density_kg_m3", "fluid_cp_J_kg_K",
        "tim_aging_multiplier", "flow_maldistribution_factor", "convective_exponent",
        "min_margin_C", "evidence",
    }
    check_keys(spec, req, req | opt, "cold_plate_stackup")
    q_chip = number(spec["chip_tdp_W"], "cold_plate_stackup.chip_tdp_W")
    t_sup = signed_number(spec["supply_coolant_C"], "cold_plate_stackup.supply_coolant_C")
    q_lpm = number(spec["nominal_branch_flow_lpm"], "cold_plate_stackup.nominal_branch_flow_lpm")
    r_jc = number(spec["R_jc_C_per_W"], "cold_plate_stackup.R_jc_C_per_W", allow_zero=True)
    r_tim_bol = number(spec["R_tim_C_per_W"], "cold_plate_stackup.R_tim_C_per_W", allow_zero=True)
    r_cp_nom = number(spec["R_coldplate_nom_C_per_W"], "cold_plate_stackup.R_coldplate_nom_C_per_W", allow_zero=True)
    tj_max = signed_number(spec["max_junction_C"], "cold_plate_stackup.max_junction_C")

    n_ser = number(spec.get("chips_in_series_on_branch", 1.0), "chips_in_series_on_branch")
    rho = number(spec.get("fluid_density_kg_m3", 1023.0), "fluid_density_kg_m3")
    cp = number(spec.get("fluid_cp_J_kg_K", 3950.0), "fluid_cp_J_kg_K")
    tim_age = number(spec.get("tim_aging_multiplier", 1.0), "tim_aging_multiplier")
    mald = number(spec.get("flow_maldistribution_factor", 1.0), "flow_maldistribution_factor")
    if mald > 1.0:
        raise InputError("flow_maldistribution_factor represents worst-branch flow ratio and must be <= 1.0")
    exp_n = number(spec.get("convective_exponent", 0.6), "convective_exponent", allow_zero=True)
    min_marg = number(spec.get("min_margin_C", 0.0), "min_margin_C", allow_zero=True)

    # Worst-case branch mass flow
    m_dot_eff = (q_lpm * mald / 60000.0) * rho  # kg/s
    dt_coolant_total = (n_ser * q_chip) / (m_dot_eff * cp)
    # Downstream chip sees coolant heated by upstream chips plus half of its own sensible rise (mean bulk temp)
    t_coolant_local = t_sup + ((n_ser - 0.5) * q_chip) / (m_dot_eff * cp)
    t_return_worst = t_sup + dt_coolant_total

    r_tim_eol = r_tim_bol * tim_age
    r_cp_worst = r_cp_nom * (mald ** (-exp_n))
    r_tot = r_jc + r_tim_eol + r_cp_worst
    tj_worst = t_coolant_local + q_chip * r_tot
    margin = tj_max - tj_worst
    return {
        "effective_branch_flow_lpm": round(q_lpm * mald, 3),
        "worst_branch_return_C": round(t_return_worst, 2),
        "worst_branch_delta_T_C": round(dt_coolant_total, 2),
        "local_mean_coolant_C": round(t_coolant_local, 2),
        "R_tim_aged_C_per_W": round(r_tim_eol, 5),
        "R_coldplate_worst_C_per_W": round(r_cp_worst, 5),
        "R_total_C_per_W": round(r_tot, 5),
        "T_junction_worst_C": round(tj_worst, 2),
        "max_junction_C": tj_max,
        "thermal_margin_C": round(margin, 2),
        "status": "pass" if margin >= min_marg else "fail",
    }


def _pipe_insulation_condensation(spec: dict[str, Any]) -> dict[str, Any]:
    """Cylindrical radial heat-transfer condensation check & minimum closed-cell pipe insulation thickness."""
    req = {"ambient_Tdb_C", "ambient_RH_pct", "fluid_temp_C", "pipe_od_mm", "insulation_k_W_m_K"}
    opt = {"h_outer_W_m2_K", "dewpoint_margin_C", "provided_thickness_mm", "evidence"}
    check_keys(spec, req, req | opt, "pipe_insulation_condensation")
    t_amb = signed_number(spec["ambient_Tdb_C"], "pipe_insulation_condensation.ambient_Tdb_C")
    rh = number(spec["ambient_RH_pct"], "pipe_insulation_condensation.ambient_RH_pct")
    if rh > 100.0:
        raise InputError("ambient_RH_pct must be <= 100")
    t_fl = signed_number(spec["fluid_temp_C"], "pipe_insulation_condensation.fluid_temp_C")
    do_m = number(spec["pipe_od_mm"], "pipe_insulation_condensation.pipe_od_mm") / 1000.0
    k_ins = number(spec["insulation_k_W_m_K"], "pipe_insulation_condensation.insulation_k_W_m_K")
    h_o = number(spec.get("h_outer_W_m2_K", 9.0), "pipe_insulation_condensation.h_outer_W_m2_K")
    dp_marg = number(spec.get("dewpoint_margin_C", 1.0), "pipe_insulation_condensation.dewpoint_margin_C", allow_zero=True)

    # Magnus dew point (C)
    gamma = (17.2694 * t_amb) / (t_amb + 237.3) + math.log(rh / 100.0)
    t_dp = (237.3 * gamma) / (17.2694 - gamma)
    t_surf_target = t_dp + dp_marg
    r1 = 0.5 * do_m

    def _surface_temp_and_q(thick_m: float) -> tuple[float, float]:
        r2 = r1 + thick_m
        r_ins = math.log(r2 / r1) / (2.0 * math.pi * k_ins) if thick_m > 0 else 0.0
        r_conv = 1.0 / (2.0 * math.pi * r2 * h_o)
        q_w_m = (t_amb - t_fl) / (r_ins + r_conv)
        t_s = t_amb - q_w_m * r_conv
        return t_s, q_w_m

    condensation_risk_bare = t_fl < t_surf_target
    if not condensation_risk_bare or t_amb <= t_surf_target:
        t_min_mm = 0.0
    else:
        lo, hi = 0.0, 0.50  # up to 500 mm
        while _surface_temp_and_q(hi)[0] < t_surf_target and hi < 2.0:
            hi *= 2.0
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if _surface_temp_and_q(mid)[0] < t_surf_target:
                lo = mid
            else:
                hi = mid
        t_min_mm = 0.5 * (lo + hi) * 1000.0

    out: dict[str, Any] = {
        "ambient_dewpoint_C": round(t_dp, 2),
        "target_surface_temp_C": round(t_surf_target, 2),
        "bare_pipe_condensation_risk": condensation_risk_bare,
        "min_insulation_thickness_mm": round(t_min_mm, 2),
        "min_insulation_thickness_in": round(t_min_mm / 25.4, 3),
    }
    if "provided_thickness_mm" in spec:
        tp_mm = number(spec["provided_thickness_mm"], "provided_thickness_mm", allow_zero=True)
        ts_p, q_p = _surface_temp_and_q(tp_mm / 1000.0)
        out["provided_thickness_mm"] = tp_mm
        out["surface_temp_C"] = round(ts_p, 2)
        out["heat_gain_W_per_m"] = round(q_p, 2)
        out["status"] = "pass" if ts_p >= t_surf_target else "fail_condensation_risk"
    return out


def _sidestream_filtration(spec: dict[str, Any]) -> dict[str, Any]:
    """Closed-loop side-stream bypass filtration turnover time and cleanliness concentration decay."""
    req = {"system_volume_gal"}
    opt = {
        "sidestream_flow_gpm", "main_loop_flow_gpm", "bypass_pct",
        "filter_efficiency", "target_reduction_pct", "elapsed_hours", "evidence",
    }
    check_keys(spec, req, req | opt, "sidestream_filtration")
    v_gal = number(spec["system_volume_gal"], "sidestream_filtration.system_volume_gal")
    if "sidestream_flow_gpm" in spec:
        q_s = number(spec["sidestream_flow_gpm"], "sidestream_filtration.sidestream_flow_gpm")
    elif "main_loop_flow_gpm" in spec and "bypass_pct" in spec:
        q_s = number(spec["main_loop_flow_gpm"], "main_loop_flow_gpm") * (number(spec["bypass_pct"], "bypass_pct") / 100.0)
    else:
        raise InputError("sidestream_filtration requires sidestream_flow_gpm or (main_loop_flow_gpm + bypass_pct)")
    eta = number(spec.get("filter_efficiency", 0.90), "sidestream_filtration.filter_efficiency")
    if eta > 1.0:
        raise InputError("filter_efficiency must be <= 1.0")
    tgt_red = number(spec.get("target_reduction_pct", 95.0), "sidestream_filtration.target_reduction_pct")
    if not (0.0 < tgt_red < 100.0):
        raise InputError("target_reduction_pct must be strictly between 0 and 100")

    tau_hr = (v_gal / q_s) / 60.0
    lam_per_hr = eta / tau_hr
    t_target_hr = -math.log(1.0 - tgt_red / 100.0) / lam_per_hr
    out: dict[str, Any] = {
        "sidestream_flow_gpm": round(q_s, 2),
        "turnovers_per_day": round(24.0 / tau_hr, 2),
        "single_turnover_hours": round(tau_hr, 3),
        "hours_to_target_reduction": round(t_target_hr, 2),
        "turnovers_to_target_reduction": round(t_target_hr / tau_hr, 2),
    }
    if "elapsed_hours" in spec:
        t_el = number(spec["elapsed_hours"], "elapsed_hours", allow_zero=True)
        rem_pct = 100.0 * math.exp(-lam_per_hr * t_el)
        out["remaining_particulate_pct_at_elapsed"] = round(rem_pct, 2)
        out["achieved_reduction_pct"] = round(100.0 - rem_pct, 2)
    return out


def _two_phase_immersion_relief(spec: dict[str, Any]) -> dict[str, Any]:
    """Two-phase immersion pod NCG partial-pressure audit, condenser-loss ride-through & API 520 vapor relief sizing."""
    req = {"it_load_kw", "latent_heat_hfg_kj_kg", "molecular_weight_g_mol", "set_pressure_kpa_g", "vapor_headspace_m3"}
    opt = {
        "operating_temp_C", "vapor_pressure_at_op_kpa_abs", "operating_headspace_kpa_abs",
        "overpressure_pct", "backpressure_kpa_g", "p_atm_kpa",
        "k_isentropic", "compressibility_Z", "kd_discharge_coeff",
        "provided_orifice_area_cm2", "min_ride_through_s", "evidence",
    }
    check_keys(spec, req, req | opt, "two_phase_immersion_relief")
    q_kw = number(spec["it_load_kw"], "two_phase_immersion_relief.it_load_kw")
    hfg = number(spec["latent_heat_hfg_kj_kg"], "two_phase_immersion_relief.latent_heat_hfg_kj_kg")
    mw_g = number(spec["molecular_weight_g_mol"], "two_phase_immersion_relief.molecular_weight_g_mol")
    p_set_g = number(spec["set_pressure_kpa_g"], "two_phase_immersion_relief.set_pressure_kpa_g")
    v_head = number(spec["vapor_headspace_m3"], "two_phase_immersion_relief.vapor_headspace_m3")
    t_op_c = signed_number(spec.get("operating_temp_C", 50.0), "two_phase_immersion_relief.operating_temp_C")
    p_atm = number(spec.get("p_atm_kpa", 101.325), "two_phase_immersion_relief.p_atm_kpa")
    op_pct = number(spec.get("overpressure_pct", 10.0), "two_phase_immersion_relief.overpressure_pct", allow_zero=True)
    p_back_g = number(spec.get("backpressure_kpa_g", 0.0), "two_phase_immersion_relief.backpressure_kpa_g", allow_zero=True)
    k_iso = number(spec.get("k_isentropic", 1.08), "two_phase_immersion_relief.k_isentropic")
    if k_iso <= 1.0:
        raise InputError("k_isentropic must exceed 1.0")
    z_fac = number(spec.get("compressibility_Z", 0.95), "two_phase_immersion_relief.compressibility_Z")
    kd = number(spec.get("kd_discharge_coeff", 0.62), "two_phase_immersion_relief.kd_discharge_coeff")

    m_dot_kg_s = q_kw / hfg
    p_op_abs = number(spec.get("operating_headspace_kpa_abs", p_atm), "operating_headspace_kpa_abs")
    p_lift_abs = p_atm + p_set_g
    p1_rel_abs = p_atm + p_set_g * (1.0 + op_pct / 100.0)
    p2_back_abs = p_atm + p_back_g
    if p2_back_abs >= p1_rel_abs:
        raise InputError("backpressure_kpa_g must be less than relieving pressure")

    t_k = t_op_c + 273.15
    mw_kg = mw_g / 1000.0
    r_univ = 8.3144626
    dp_pa = max(0.0, (p_lift_abs - p_op_abs) * 1000.0)
    dm_head_kg = (dp_pa * v_head * mw_kg) / (z_fac * r_univ * t_k)
    t_ride_s = dm_head_kg / m_dot_kg_s if m_dot_kg_s > 0 else math.inf

    # API 520 / ASME Sec. VIII compressible vapor orifice flux
    r_crit = (2.0 / (k_iso + 1.0)) ** (k_iso / (k_iso - 1.0))
    r_act = p2_back_abs / p1_rel_abs
    if r_act <= r_crit:
        flow_regime = "choked_sonic"
        c_exp = math.sqrt(k_iso * ((2.0 / (k_iso + 1.0)) ** ((k_iso + 1.0) / (k_iso - 1.0))))
    else:
        flow_regime = "subcritical"
        c_exp = math.sqrt((2.0 * k_iso / (k_iso - 1.0)) * (r_act ** (2.0 / k_iso)) * (1.0 - (r_act ** ((k_iso - 1.0) / k_iso))))

    flux_kg_m2_s = kd * c_exp * (p1_rel_abs * 1000.0) * math.sqrt(mw_kg / (z_fac * r_univ * t_k))
    a_req_m2 = m_dot_kg_s / flux_kg_m2_s
    a_req_cm2 = a_req_m2 * 1e4
    d_req_mm = math.sqrt(4.0 * (a_req_m2 * 1e6) / math.pi)

    out: dict[str, Any] = {
        "boiloff_mass_rate_kg_s": round(m_dot_kg_s, 4),
        "boiloff_mass_rate_kg_hr": round(m_dot_kg_s * 3600.0, 2),
        "relieving_pressure_kpa_abs": round(p1_rel_abs, 2),
        "flow_regime": flow_regime,
        "headspace_ride_through_s": round(t_ride_s, 2),
        "required_orifice_area_cm2": round(a_req_cm2, 3),
        "min_orifice_diameter_mm": round(d_req_mm, 2),
    }
    if "vapor_pressure_at_op_kpa_abs" in spec:
        p_vap = number(spec["vapor_pressure_at_op_kpa_abs"], "vapor_pressure_at_op_kpa_abs", allow_zero=True)
        p_ncg = max(0.0, p_op_abs - p_vap)
        ncg_mol_pct = 100.0 * p_ncg / p_op_abs if p_op_abs > 0 else 0.0
        out["ncg_partial_pressure_kpa"] = round(p_ncg, 2)
        out["ncg_mole_fraction_pct"] = round(ncg_mol_pct, 2)
        out["ncg_purge_required"] = ncg_mol_pct > 1.0
    if "min_ride_through_s" in spec:
        min_rt = number(spec["min_ride_through_s"], "min_ride_through_s", allow_zero=True)
        out["ride_through_status"] = "pass" if t_ride_s >= min_rt else "fail"
    if "provided_orifice_area_cm2" in spec:
        a_prov = number(spec["provided_orifice_area_cm2"], "provided_orifice_area_cm2")
        out["provided_orifice_area_cm2"] = a_prov
        out["relief_sizing_status"] = "pass" if a_prov >= a_req_cm2 else "fail_undersized"
    return out


def _liquid_leak_containment(spec: dict[str, Any]) -> dict[str, Any]:
    """Quick-disconnect coupling orifice leak rate, ballistic spray trajectory onto busbars & drip-tray spill check."""
    req = {"line_pressure_kpa_g", "leak_orifice_diameter_mm", "detection_plus_isolation_time_s", "drip_tray_capacity_L"}
    opt = {
        "fluid_density_kg_m3", "orifice_Cd", "residual_draindown_L",
        "qd_elevation_above_busbar_m", "horizontal_distance_to_busbar_m", "evidence",
    }
    check_keys(spec, req, req | opt, "liquid_leak_containment")
    dp_pa = number(spec["line_pressure_kpa_g"], "liquid_leak_containment.line_pressure_kpa_g") * 1000.0
    d_m = number(spec["leak_orifice_diameter_mm"], "liquid_leak_containment.leak_orifice_diameter_mm") / 1000.0
    t_iso = number(spec["detection_plus_isolation_time_s"], "liquid_leak_containment.detection_plus_isolation_time_s")
    v_tray = number(spec["drip_tray_capacity_L"], "liquid_leak_containment.drip_tray_capacity_L")
    rho = number(spec.get("fluid_density_kg_m3", 1020.0), "liquid_leak_containment.fluid_density_kg_m3")
    cd = number(spec.get("orifice_Cd", 0.62), "liquid_leak_containment.orifice_Cd")
    v_drain = number(spec.get("residual_draindown_L", 0.0), "liquid_leak_containment.residual_draindown_L", allow_zero=True)

    area_m2 = 0.25 * math.pi * (d_m ** 2)
    v_ideal = math.sqrt((2.0 * dp_pa) / rho)
    q_m3_s = cd * area_m2 * v_ideal
    q_l_s = q_m3_s * 1000.0
    v_spill_l = q_l_s * t_iso + v_drain

    out: dict[str, Any] = {
        "jet_ideal_velocity_m_s": round(v_ideal, 2),
        "leak_rate_L_per_s": round(q_l_s, 3),
        "leak_rate_L_per_min": round(q_l_s * 60.0, 2),
        "total_spill_volume_L": round(v_spill_l, 2),
        "drip_tray_capacity_L": v_tray,
        "containment_status": "pass" if v_tray >= v_spill_l else "fail_overflow",
    }
    if "qd_elevation_above_busbar_m" in spec:
        dz = number(spec["qd_elevation_above_busbar_m"], "qd_elevation_above_busbar_m", allow_zero=True)
        t_fall = math.sqrt((2.0 * dz) / 9.80665)
        x_reach = v_ideal * t_fall
        out["unshielded_horizontal_spray_reach_m"] = round(x_reach, 2)
        if "horizontal_distance_to_busbar_m" in spec:
            x_bus = number(spec["horizontal_distance_to_busbar_m"], "horizontal_distance_to_busbar_m", allow_zero=True)
            out["busbar_spray_impingement_risk"] = x_reach >= x_bus
    return out


def analyze_thermal_stackup_and_condensation(data: object) -> dict[str, Any]:
    """Screen GPU cold-plate stack-up, pipe condensation, filtration, two-phase immersion relief & QD leak containment."""
    data = mapping(data, "input")
    allowed = {
        "system_id", "evidence", "cold_plate_stackup", "pipe_insulation_condensation",
        "sidestream_filtration", "two_phase_immersion_relief", "liquid_leak_containment",
    }
    check_keys(data, {"evidence"}, allowed, "input")
    blocks = (
        "cold_plate_stackup", "pipe_insulation_condensation", "sidestream_filtration",
        "two_phase_immersion_relief", "liquid_leak_containment",
    )
    if not any(k in data for k in blocks):
        raise InputError(f"provide at least one of {', '.join(blocks)}")
    out: dict[str, Any] = {
        "status": "partial",
        "system_id": text(data.get("system_id", "liquid_thermal"), "system_id"),
        "evidence": text(data["evidence"], "evidence"),
        "cold_plate_stackup": _cold_plate_stackup(mapping(data["cold_plate_stackup"], "cold_plate_stackup")) if "cold_plate_stackup" in data else None,
        "pipe_insulation_condensation": (
            _pipe_insulation_condensation(mapping(data["pipe_insulation_condensation"], "pipe_insulation_condensation"))
            if "pipe_insulation_condensation" in data else None
        ),
        "sidestream_filtration": (
            _sidestream_filtration(mapping(data["sidestream_filtration"], "sidestream_filtration"))
            if "sidestream_filtration" in data else None
        ),
        "limitations": (
            "Applies 1-D steady-state thermal resistance stack-up, cylindrical radial conduction, exponential "
            "filtration decay, API 520 ideal/Z-corrected vapor relief, and Bernoulli orifice leak kinematics. "
            "Two-phase swell/foam two-phase relief (DIERS), vapor-barrier seam continuity, and cake DP loading "
            "require separate review."
        ),
    }
    if "two_phase_immersion_relief" in data:
        out["two_phase_immersion_relief"] = _two_phase_immersion_relief(
            mapping(data["two_phase_immersion_relief"], "two_phase_immersion_relief")
        )
    if "liquid_leak_containment" in data:
        out["liquid_leak_containment"] = _liquid_leak_containment(
            mapping(data["liquid_leak_containment"], "liquid_leak_containment")
        )
    return out
