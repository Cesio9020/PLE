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


def analyze_thermal_stackup_and_condensation(data: object) -> dict[str, Any]:
    """Screen GPU cold-plate thermal stack-up, pipe-insulation dew-point condensation, and side-stream filtration."""
    data = mapping(data, "input")
    allowed = {"system_id", "evidence", "cold_plate_stackup", "pipe_insulation_condensation", "sidestream_filtration"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("cold_plate_stackup", "pipe_insulation_condensation", "sidestream_filtration")):
        raise InputError("provide at least one of cold_plate_stackup, pipe_insulation_condensation or sidestream_filtration")
    return {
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
            "Applies 1-D steady-state thermal resistance stack-up, cylindrical radial conduction with uniform "
            "surface film coefficient, and well-mixed exponential filtration decay. Cold-plate transient power "
            "spikes, vapor-barrier seam continuity at valves/hangers, and filter cake DP loading require separate review."
        ),
    }
