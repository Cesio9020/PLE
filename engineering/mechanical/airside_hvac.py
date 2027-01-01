"""General ASHRAE air-side psychrometrics/CRAH coil, duct/exhaust static loss, raised-floor tiles & IEC bin checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _pws_psia(t_f: float) -> float:
    """ASHRAE / Magnus-Tetens saturation vapor pressure of water (psia) from dry-bulb T (F)."""
    t_c = (t_f - 32.0) * 5.0 / 9.0
    if t_c >= 0.0:
        p_kpa = 0.61078 * math.exp((17.2694 * t_c) / (t_c + 237.3))
    else:
        p_kpa = 0.61078 * math.exp((21.8746 * t_c) / (t_c + 265.5))
    return p_kpa * 0.1450377377


def _patm_psia(alt_ft: float) -> float:
    """Standard atmosphere barometric pressure (psia) at altitude (ft)."""
    return 14.69595 * ((1.0 - 6.87535e-6 * alt_ft) ** 5.2559)


def _psychro_state(tdb_f: float, p_atm: float, rh_pct: float | None = None, twb_f: float | None = None) -> dict[str, float]:
    pws = _pws_psia(tdb_f)
    if rh_pct is not None:
        pw = (rh_pct / 100.0) * pws
        W = 0.621945 * pw / max(p_atm - pw, 1e-6)
    elif twb_f is not None:
        pws_wb = _pws_psia(twb_f)
        Ws_wb = 0.621945 * pws_wb / max(p_atm - pws_wb, 1e-6)
        # ASHRAE Handbook Eq. 35
        num = (1093.0 - 0.556 * twb_f) * Ws_wb - 0.240 * (tdb_f - twb_f)
        den = 1093.0 + 0.444 * tdb_f - twb_f
        W = max(0.0, num / den)
        pw = (W * p_atm) / (0.621945 + W)
        rh_pct = 100.0 * pw / pws
    else:
        raise InputError("psychrometric state requires rh_pct or twb_f")

    h_btu_lb = 0.240 * tdb_f + W * (1061.0 + 0.444 * tdb_f)
    # Specific volume v (ft^3/lb_da) = 0.370486 * (T_R) * (1 + 1.607858*W) / p_atm
    v_ft3_lb = 0.370486 * (tdb_f + 459.67) * (1.0 + 1.607858 * W) / p_atm
    rho_lb_ft3 = (1.0 + W) / v_ft3_lb
    # Dew point inversion
    pw_kpa = max(pw / 0.1450377377, 1e-6)
    ln_r = math.log(pw_kpa / 0.61078)
    tdp_c = (237.3 * ln_r) / (17.2694 - ln_r)
    tdp_f = tdp_c * 9.0 / 5.0 + 32.0

    # Wet-bulb via bisection if rh_pct was provided
    if twb_f is None:
        lo, hi = tdp_f, tdb_f
        for _ in range(40):
            mid = 0.5 * (lo + hi)
            pws_m = _pws_psia(mid)
            ws_m = 0.621945 * pws_m / max(p_atm - pws_m, 1e-6)
            w_m = ((1093.0 - 0.556 * mid) * ws_m - 0.240 * (tdb_f - mid)) / (1093.0 + 0.444 * tdb_f - mid)
            if w_m < W:
                lo = mid
            else:
                hi = mid
        twb_f = 0.5 * (lo + hi)

    return {
        "Tdb_F": round(tdb_f, 2), "Twb_F": round(twb_f, 2), "Tdp_F": round(tdp_f, 2),
        "RH_pct": round(rh_pct, 2), "W_lb_per_lb": round(W, 6),
        "h_btu_per_lb": round(h_btu_lb, 3), "rho_lb_per_ft3": round(rho_lb_ft3, 5),
    }


def _psychrometrics_and_coil(spec: dict[str, Any]) -> dict[str, Any]:
    """ASHRAE psychrometric entering/leaving coil capacity, CHW flow & N+1 fan-wall affinity power."""
    req = {"airflow_cfm", "entering_Tdb_F", "leaving_Tdb_F"}
    opt = {
        "altitude_ft", "entering_RH_pct", "entering_Twb_F", "leaving_RH_pct", "leaving_Twb_F",
        "chw_delta_T_F", "glycol_cp_factor", "glycol_sg",
        "installed_units", "redundant_units", "unit_rated_cfm", "unit_rated_fan_kw",
        "required_sensible_kw", "evidence",
    }
    check_keys(spec, req, req | opt, "psychrometrics_and_coil")
    cfm = number(spec["airflow_cfm"], "psychrometrics_and_coil.airflow_cfm")
    alt = number(spec.get("altitude_ft", 0.0), "psychrometrics_and_coil.altitude_ft", allow_zero=True)
    p_atm = _patm_psia(alt)
    t_in = signed_number(spec["entering_Tdb_F"], "psychrometrics_and_coil.entering_Tdb_F")
    t_out = signed_number(spec["leaving_Tdb_F"], "psychrometrics_and_coil.leaving_Tdb_F")

    st_in = _psychro_state(
        t_in, p_atm,
        rh_pct=number(spec["entering_RH_pct"], "entering_RH_pct", allow_zero=True) if "entering_RH_pct" in spec else (40.0 if "entering_Twb_F" not in spec else None),
        twb_f=signed_number(spec["entering_Twb_F"], "entering_Twb_F") if "entering_Twb_F" in spec else None,
    )
    if "leaving_RH_pct" in spec or "leaving_Twb_F" in spec:
        st_out = _psychro_state(
            t_out, p_atm,
            rh_pct=number(spec["leaving_RH_pct"], "leaving_RH_pct", allow_zero=True) if "leaving_RH_pct" in spec else None,
            twb_f=signed_number(spec["leaving_Twb_F"], "leaving_Twb_F") if "leaving_Twb_F" in spec else None,
        )
    else:
        # Sensible-only cooling (constant humidity ratio, clipped at 98% RH saturation)
        pws_out = _pws_psia(t_out)
        w_in = st_in["W_lb_per_lb"]
        pw_in = (w_in * p_atm) / (0.621945 + w_in)
        rh_out = min(98.0, 100.0 * pw_in / pws_out)
        st_out = _psychro_state(t_out, p_atm, rh_pct=rh_out)

    rho_std = 0.075
    rho_ratio = st_in["rho_lb_per_ft3"] / rho_std
    # Sensible heat (BTU/hr) = 60 * cfm * rho * 0.244 * dT (~1.085 * rho_ratio * cfm * dT)
    m_dot_lb_hr = 60.0 * cfm * st_in["rho_lb_per_ft3"] / (1.0 + st_in["W_lb_per_lb"])
    qs_btuh = m_dot_lb_hr * 0.244 * (t_in - t_out)
    qt_btuh = m_dot_lb_hr * (st_in["h_btu_per_lb"] - st_out["h_btu_per_lb"])
    qs_kw = qs_btuh / 3412.142
    qt_kw = qt_btuh / 3412.142
    shr = qs_btuh / qt_btuh if abs(qt_btuh) > 1e-6 else 1.0

    cond_lb_hr = max(0.0, m_dot_lb_hr * (st_in["W_lb_per_lb"] - st_out["W_lb_per_lb"]))
    out: dict[str, Any] = {
        "altitude_ft": alt, "patm_psia": round(p_atm, 3), "density_ratio": round(rho_ratio, 4),
        "entering_air": st_in, "leaving_air": st_out,
        "sensible_capacity_btuh": round(qs_btuh, 0),
        "sensible_capacity_kw": round(qs_kw, 2),
        "total_capacity_btuh": round(qt_btuh, 0),
        "total_capacity_kw": round(qt_kw, 2),
        "total_capacity_tons": round(qt_btuh / 12000.0, 2),
        "sensible_heat_ratio": round(shr, 4),
        "condensate_removal_lb_per_hr": round(cond_lb_hr, 2),
        "condensate_removal_gph": round(cond_lb_hr / 8.337, 3),
    }
    if "required_sensible_kw" in spec:
        req_kw = number(spec["required_sensible_kw"], "required_sensible_kw")
        out["capacity_status"] = "pass" if qs_kw >= req_kw else "fail"
    if "chw_delta_T_F" in spec:
        dt_w = number(spec["chw_delta_T_F"], "chw_delta_T_F")
        cp_fac = number(spec.get("glycol_cp_factor", 1.0), "glycol_cp_factor")
        sg = number(spec.get("glycol_sg", 1.0), "glycol_sg")
        gpm = qt_btuh / (500.4 * sg * cp_fac * dt_w)
        out["required_chw_gpm"] = round(gpm, 2)

    if all(k in spec for k in ("installed_units", "unit_rated_cfm", "unit_rated_fan_kw")):
        n_tot = spec["installed_units"]
        n_red = spec.get("redundant_units", 1)
        if isinstance(n_tot, bool) or not isinstance(n_tot, int) or n_tot < 1:
            raise InputError("installed_units must be a positive integer")
        if isinstance(n_red, bool) or not isinstance(n_red, int) or n_red < 0 or n_red >= n_tot:
            raise InputError("redundant_units must be in 0 .. installed_units - 1")
        q_unit = number(spec["unit_rated_cfm"], "unit_rated_cfm")
        p_unit = number(spec["unit_rated_fan_kw"], "unit_rated_fan_kw")
        n_act = n_tot - n_red
        # Normal (all N+1 running at reduced speed) vs N-1 failover
        q_norm_each = cfm / n_tot
        q_fail_each = cfm / n_act
        p_norm_tot = n_tot * p_unit * ((q_norm_each / q_unit) ** 3)
        p_fail_tot = n_act * p_unit * ((q_fail_each / q_unit) ** 3)
        out["fan_wall_redundancy"] = {
            "normal_cfm_per_unit": round(q_norm_each, 1),
            "failover_cfm_per_unit": round(q_fail_each, 1),
            "normal_total_fan_kw": round(p_norm_tot, 2),
            "failover_total_fan_kw": round(p_fail_tot, 2),
            "failover_airflow_status": "pass" if q_fail_each <= q_unit else "fail",
        }
    return out


def _duct_and_exhaust_pressure(spec: dict[str, Any]) -> dict[str, Any]:
    """ASHRAE duct / plenum / louver / diesel-exhaust static pressure drop and fan power savings."""
    req = {"airflow_cfm", "segments"}
    opt = {"gas_temp_F", "altitude_ft", "max_pressure_drop_inwg", "fan_efficiency", "evidence"}
    check_keys(spec, req, req | opt, "duct_and_exhaust_pressure")
    cfm = number(spec["airflow_cfm"], "duct_and_exhaust_pressure.airflow_cfm")
    t_f = signed_number(spec.get("gas_temp_F", 70.0), "duct_and_exhaust_pressure.gas_temp_F")
    alt = number(spec.get("altitude_ft", 0.0), "duct_and_exhaust_pressure.altitude_ft", allow_zero=True)
    p_atm = _patm_psia(alt)
    # Ideal gas air/exhaust density: rho = 0.075 * (p_atm / 14.696) * (529.67 / (T_F + 459.67))
    rho = 0.075 * (p_atm / 14.69595) * (529.67 / (t_f + 459.67))
    # Kinematic viscosity of air/exhaust scaled roughly with T^1.7 (standard 1.6e-4 ft^2/s at 70 F)
    nu = 1.60e-4 * (((t_f + 459.67) / 529.67) ** 1.7) * (14.69595 / p_atm)

    seg_rows: list[dict[str, Any]] = []
    tot_dp_inwg = 0.0
    for idx, raw in enumerate(sequence(spec["segments"], "duct_and_exhaust_pressure.segments")):
        lbl = f"segments[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id"},
            {"id", "diameter_in", "width_in", "height_in", "free_area_ft2", "length_ft",
             "roughness_ft", "loss_coeff_C", "fixed_dp_inwg"},
            lbl,
        )
        sid = text(item["id"], f"{lbl}.id")
        if "fixed_dp_inwg" in item and not any(k in item for k in ("diameter_in", "width_in", "free_area_ft2")):
            dp = number(item["fixed_dp_inwg"], f"{lbl}.fixed_dp_inwg", allow_zero=True)
            tot_dp_inwg += dp
            seg_rows.append({"id": sid, "dp_inwg": round(dp, 4)})
            continue

        if "diameter_in" in item:
            d_ft = number(item["diameter_in"], f"{lbl}.diameter_in") / 12.0
            area_ft2 = 0.25 * math.pi * (d_ft ** 2)
            de_ft = d_ft
        elif "width_in" in item and "height_in" in item:
            w_ft = number(item["width_in"], f"{lbl}.width_in") / 12.0
            h_ft = number(item["height_in"], f"{lbl}.height_in") / 12.0
            area_ft2 = w_ft * h_ft
            # Huebscher equivalent circular diameter
            de_ft = 1.30 * ((w_ft * h_ft) ** 0.625) / ((w_ft + h_ft) ** 0.25)
        elif "free_area_ft2" in item:
            area_ft2 = number(item["free_area_ft2"], f"{lbl}.free_area_ft2")
            de_ft = math.sqrt(4.0 * area_ft2 / math.pi)
        else:
            raise InputError(f"{lbl} requires diameter_in, width_in+height_in, free_area_ft2, or fixed_dp_inwg")

        v_fpm = cfm / area_ft2
        v_fps = v_fpm / 60.0
        # Velocity pressure (in. wg): Pv = rho * V_fps^2 / (2 * 32.174 * 5.202)
        pv_inwg = (rho * (v_fps ** 2)) / (2.0 * 32.174 * 5.20233)

        dp_fric = 0.0
        L_ft = number(item.get("length_ft", 0.0), f"{lbl}.length_ft", allow_zero=True)
        if L_ft > 0.0:
            eps = number(item.get("roughness_ft", 0.0003), f"{lbl}.roughness_ft", allow_zero=True)
            re = max(1000.0, v_fps * de_ft / nu)
            f_d = 0.25 / (math.log10(eps / (3.7 * de_ft) + 5.74 / (re ** 0.9)) ** 2)
            dp_fric = f_d * (L_ft / de_ft) * pv_inwg

        c_dyn = number(item.get("loss_coeff_C", 0.0), f"{lbl}.loss_coeff_C", allow_zero=True)
        dp_dyn = c_dyn * pv_inwg
        dp_fix = number(item.get("fixed_dp_inwg", 0.0), f"{lbl}.fixed_dp_inwg", allow_zero=True)
        dp_tot = dp_fric + dp_dyn + dp_fix
        tot_dp_inwg += dp_tot
        seg_rows.append({
            "id": sid, "velocity_fpm": round(v_fpm, 1), "velocity_pressure_inwg": round(pv_inwg, 4),
            "dp_friction_inwg": round(dp_fric, 4), "dp_dynamic_inwg": round(dp_dyn, 4),
            "dp_total_inwg": round(dp_tot, 4),
        })

    eta_fan = number(spec.get("fan_efficiency", 0.65), "fan_efficiency")
    fan_bhp = (cfm * tot_dp_inwg) / (6356.0 * eta_fan)
    out: dict[str, Any] = {
        "gas_density_lb_per_ft3": round(rho, 5),
        "total_dp_inwg": round(tot_dp_inwg, 4),
        "total_dp_kpa": round(tot_dp_inwg * 0.249089, 4),
        "fan_shaft_bhp": round(fan_bhp, 2),
        "fan_power_kw": round(fan_bhp * 0.7457, 2),
        "segments": seg_rows,
    }
    if "max_pressure_drop_inwg" in spec:
        lim = number(spec["max_pressure_drop_inwg"], "max_pressure_drop_inwg")
        out["max_pressure_drop_inwg"] = lim
        out["status"] = "pass" if tot_dp_inwg <= lim else "fail"
    return out


def _floor_tile_schedule(spec: dict[str, Any]) -> dict[str, Any]:
    """Raised-floor perforated tile airflow schedule (orifice Cd*A*sqrt(2*dP/rho)) vs rack IT airflow demand."""
    req = {"underfloor_static_inwg", "tiles"}
    opt = {"rack_delta_T_F", "altitude_ft", "default_tile_area_ft2", "default_Cd", "max_total_cfm", "evidence"}
    check_keys(spec, req, req | opt, "floor_tile_schedule")
    dp_inwg = number(spec["underfloor_static_inwg"], "floor_tile_schedule.underfloor_static_inwg")
    dt_f = number(spec.get("rack_delta_T_F", 20.0), "floor_tile_schedule.rack_delta_T_F")
    alt = number(spec.get("altitude_ft", 0.0), "floor_tile_schedule.altitude_ft", allow_zero=True)
    rho = 0.075 * (_patm_psia(alt) / 14.69595)
    def_area = number(spec.get("default_tile_area_ft2", 4.0), "default_tile_area_ft2")
    def_cd = number(spec.get("default_Cd", 0.62), "default_Cd")

    dp_psf = dp_inwg * 5.20233
    v_jet_fpm = 60.0 * math.sqrt((2.0 * 32.174 * dp_psf) / rho)

    rows: list[dict[str, Any]] = []
    tot_supply = 0.0
    tot_req = 0.0
    all_ok = True
    for idx, raw in enumerate(sequence(spec["tiles"], "floor_tile_schedule.tiles")):
        lbl = f"tiles[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "open_area_pct", "rack_kw"},
            {"id", "open_area_pct", "rack_kw", "tile_count", "tile_area_ft2", "Cd", "local_static_inwg"},
            lbl,
        )
        oa = number(item["open_area_pct"], f"{lbl}.open_area_pct", allow_zero=True) / 100.0
        rk = number(item["rack_kw"], f"{lbl}.rack_kw", allow_zero=True)
        cnt = number(item.get("tile_count", 1.0), f"{lbl}.tile_count")
        ta = number(item.get("tile_area_ft2", def_area), f"{lbl}.tile_area_ft2")
        cd = number(item.get("Cd", def_cd), f"{lbl}.Cd")
        loc_dp = number(item.get("local_static_inwg", dp_inwg), f"{lbl}.local_static_inwg")
        v_loc = 60.0 * math.sqrt((2.0 * 32.174 * loc_dp * 5.20233) / rho)
        cfm_sup = cnt * cd * (ta * oa) * v_loc
        # Required rack airflow: Q_btuh = 3412.14 * kW = 60 * cfm * rho * 0.244 * dT
        cfm_req = (3412.142 * rk) / (60.0 * rho * 0.244 * dt_f)
        tot_supply += cfm_sup
        tot_req += cfm_req
        ok = cfm_sup >= cfm_req
        if not ok:
            all_ok = False
        rows.append({
            "id": text(item["id"], f"{lbl}.id"),
            "rack_kw": rk, "required_cfm": round(cfm_req, 1),
            "supplied_cfm": round(cfm_sup, 1),
            "coverage_ratio": round(cfm_sup / cfm_req, 3) if cfm_req > 0 else None,
            "status": "pass" if ok else "fail_undercooled",
        })

    out: dict[str, Any] = {
        "nominal_jet_velocity_fpm": round(v_jet_fpm, 1),
        "total_required_cfm": round(tot_req, 1),
        "total_supplied_cfm": round(tot_supply, 1),
        "overall_airflow_ratio": round(tot_supply / tot_req, 3) if tot_req > 0 else None,
        "all_racks_pass": all_ok,
        "tiles": rows,
    }
    if "max_total_cfm" in spec:
        lim = number(spec["max_total_cfm"], "max_total_cfm")
        out["fan_budget_status"] = "pass" if tot_supply <= lim else "fail"
    return out


def _iec_weather_bin(spec: dict[str, Any]) -> dict[str, Any]:
    """Indirect evaporative cooler (IEC) weather-bin dispatch (dry/wet/DX hours, energy & makeup water)."""
    req = {"it_load_kw", "supply_setpoint_F", "return_temp_F", "hx_effectiveness_dry", "hx_effectiveness_wet", "bins"}
    opt = {"dx_cop", "fan_kw_per_mw_it", "cycles_of_concentration", "evidence"}
    check_keys(spec, req, req | opt, "iec_weather_bin")
    p_it = number(spec["it_load_kw"], "iec_weather_bin.it_load_kw")
    t_sup = signed_number(spec["supply_setpoint_F"], "iec_weather_bin.supply_setpoint_F")
    t_ret = signed_number(spec["return_temp_F"], "iec_weather_bin.return_temp_F")
    if t_ret <= t_sup:
        raise InputError("return_temp_F must exceed supply_setpoint_F")
    e_dry = number(spec["hx_effectiveness_dry"], "iec_weather_bin.hx_effectiveness_dry")
    e_wet = number(spec["hx_effectiveness_wet"], "iec_weather_bin.hx_effectiveness_wet")
    dx_cop = number(spec.get("dx_cop", 3.5), "iec_weather_bin.dx_cop")
    fan_kw = (p_it / 1000.0) * number(spec.get("fan_kw_per_mw_it", 55.0), "iec_weather_bin.fan_kw_per_mw_it", allow_zero=True)
    coc = number(spec.get("cycles_of_concentration", 4.0), "iec_weather_bin.cycles_of_concentration")
    if coc <= 1.0:
        raise InputError("cycles_of_concentration must be > 1.0")

    hrs_dry = hrs_wet = hrs_dx = 0.0
    tot_dx_kwh = tot_fan_kwh = tot_evap_gal = peak_makeup_gpm = 0.0
    for idx, raw in enumerate(sequence(spec["bins"], "iec_weather_bin.bins")):
        lbl = f"bins[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"hours", "Tdb_F", "Twb_F"}, {"hours", "Tdb_F", "Twb_F"}, lbl)
        h = number(item["hours"], f"{lbl}.hours", allow_zero=True)
        tdb = signed_number(item["Tdb_F"], f"{lbl}.Tdb_F")
        twb = signed_number(item["Twb_F"], f"{lbl}.Twb_F")

        t_leave_dry = t_ret - e_dry * max(0.0, t_ret - tdb)
        t_leave_wet = t_ret - e_wet * max(0.0, t_ret - twb)
        tot_fan_kwh += fan_kw * h
        if t_leave_dry <= t_sup:
            hrs_dry += h
        elif t_leave_wet <= t_sup:
            hrs_wet += h
            # Evaporative fraction of IT heat rejected via water evaporation (~1050 BTU/lb, 8.33 lb/gal)
            q_evap_kw = p_it * max(0.0, (t_leave_dry - t_sup) / max(t_ret - t_sup, 1e-6))
            evap_gpm = (q_evap_kw * 3412.142) / (60.0 * 1050.0 * 8.33)
            mu_gpm = evap_gpm * (coc / (coc - 1.0))
            peak_makeup_gpm = max(peak_makeup_gpm, mu_gpm)
            tot_evap_gal += mu_gpm * 60.0 * h
        else:
            hrs_dx += h
            q_dx_kw = p_it * ((t_leave_wet - t_sup) / (t_ret - t_sup))
            q_evap_kw = p_it - q_dx_kw
            tot_dx_kwh += (q_dx_kw / dx_cop) * h
            evap_gpm = (max(0.0, q_evap_kw) * 3412.142) / (60.0 * 1050.0 * 8.33)
            mu_gpm = evap_gpm * (coc / (coc - 1.0))
            peak_makeup_gpm = max(peak_makeup_gpm, mu_gpm)
            tot_evap_gal += mu_gpm * 60.0 * h

    tot_hrs = hrs_dry + hrs_wet + hrs_dx
    annual_it_kwh = p_it * tot_hrs
    wue_l_per_kwh = (tot_evap_gal * 3.78541) / annual_it_kwh if annual_it_kwh > 0 else 0.0
    return {
        "total_hours": round(tot_hrs, 1),
        "dry_mode_hours": round(hrs_dry, 1),
        "wet_evap_hours": round(hrs_wet, 1),
        "trim_dx_hours": round(hrs_dx, 1),
        "annual_fan_kwh": round(tot_fan_kwh, 0),
        "annual_dx_kwh": round(tot_dx_kwh, 0),
        "annual_cooling_kwh": round(tot_fan_kwh + tot_dx_kwh, 0),
        "annual_makeup_water_gal": round(tot_evap_gal, 0),
        "peak_makeup_water_gpm": round(peak_makeup_gpm, 2),
        "cooling_pue_adder": round((tot_fan_kwh + tot_dx_kwh) / annual_it_kwh, 4) if annual_it_kwh > 0 else None,
        "annual_WUE_L_per_kWh": round(wue_l_per_kwh, 4),
    }


def _vault_and_spot_ventilation(spec: dict[str, Any]) -> dict[str, Any]:
    """Switchgear/transformer vault sensible heat ventilation, louver free/gross area & spot-cooler heat balance."""
    req = {"heat_loss_kw"}
    opt = {
        "max_temp_rise_C", "max_temp_rise_F", "air_density_kg_m3", "air_cp_kj_kg_K",
        "max_louver_free_velocity_fpm", "louver_free_area_pct", "screen_derating_factor",
        "provided_louver_gross_area_ft2",
        "spot_cooler_mode", "spot_cooler_cop", "corridor_temp_diff_C", "exhaust_m3_s_per_kw_rejected",
        "evidence",
    }
    check_keys(spec, req, req | opt, "vault_and_spot_ventilation")
    q_kw = number(spec["heat_loss_kw"], "vault_and_spot_ventilation.heat_loss_kw")
    if "max_temp_rise_C" in spec:
        dt_c = number(spec["max_temp_rise_C"], "vault_and_spot_ventilation.max_temp_rise_C")
    elif "max_temp_rise_F" in spec:
        dt_c = number(spec["max_temp_rise_F"], "vault_and_spot_ventilation.max_temp_rise_F") * 5.0 / 9.0
    else:
        dt_c = 10.0
    rho = number(spec.get("air_density_kg_m3", 1.204), "vault_and_spot_ventilation.air_density_kg_m3")
    cp = number(spec.get("air_cp_kj_kg_K", 1.006), "vault_and_spot_ventilation.air_cp_kj_kg_K")

    q_m3_s = q_kw / (rho * cp * dt_c)
    q_cfm = q_m3_s * 2118.88
    v_free_fpm = number(spec.get("max_louver_free_velocity_fpm", 500.0), "max_louver_free_velocity_fpm")
    fa_pct = number(spec.get("louver_free_area_pct", 50.0), "louver_free_area_pct")
    if fa_pct > 100.0:
        raise InputError("louver_free_area_pct must be <= 100")
    scr_fac = number(spec.get("screen_derating_factor", 1.0), "screen_derating_factor")
    if scr_fac > 1.0:
        raise InputError("screen_derating_factor must be <= 1.0")

    free_area_ft2 = q_cfm / v_free_fpm
    gross_area_ft2 = free_area_ft2 / ((fa_pct / 100.0) * scr_fac)
    out: dict[str, Any] = {
        "heat_loss_kw": q_kw,
        "design_temp_rise_C": round(dt_c, 2),
        "design_temp_rise_F": round(dt_c * 1.8, 2),
        "required_airflow_m3_s": round(q_m3_s, 3),
        "required_airflow_cfm": round(q_cfm, 1),
        "min_louver_free_area_ft2": round(free_area_ft2, 2),
        "min_louver_free_area_m2": round(free_area_ft2 * 0.092903, 3),
        "min_louver_gross_area_ft2": round(gross_area_ft2, 2),
        "min_louver_gross_area_m2": round(gross_area_ft2 * 0.092903, 3),
    }
    if "provided_louver_gross_area_ft2" in spec:
        prov_g = number(spec["provided_louver_gross_area_ft2"], "provided_louver_gross_area_ft2")
        act_v_fpm = q_cfm / (prov_g * (fa_pct / 100.0) * scr_fac)
        out["provided_louver_gross_area_ft2"] = prov_g
        out["actual_free_area_velocity_fpm"] = round(act_v_fpm, 1)
        out["louver_status"] = "pass" if prov_g >= gross_area_ft2 else "fail_undersized"

    if "spot_cooler_mode" in spec:
        mode = text(spec["spot_cooler_mode"], "spot_cooler_mode").lower()
        if mode not in ("water_cooled", "ducted_single_hose", "ducted_dual_hose"):
            raise InputError("spot_cooler_mode must be water_cooled, ducted_single_hose or ducted_dual_hose")
        cop = number(spec.get("spot_cooler_cop", 3.0), "spot_cooler_cop")
        dt_corr = signed_number(spec.get("corridor_temp_diff_C", 0.0), "corridor_temp_diff_C")
        exh_fac = number(spec.get("exhaust_m3_s_per_kw_rejected", 0.055), "exhaust_m3_s_per_kw_rejected")
        if mode == "ducted_single_hose" and dt_corr > 0.0:
            # Single-hose exhaust depressurizes room and pulls warm corridor makeup air into the room
            inf_gain_per_kw_rej = rho * cp * exh_fac * dt_corr
            denom = 1.0 - inf_gain_per_kw_rej * (1.0 + 1.0 / cop)
            if denom <= 0.05:
                raise InputError("single-hose infiltration heat penalty exceeds spot-cooler net capacity")
            q_cool_req = q_kw / denom
        else:
            q_cool_req = q_kw
        w_elec_kw = q_cool_req / cop
        q_rej_kw = q_cool_req + w_elec_kw
        out["spot_cooler"] = {
            "mode": mode,
            "required_gross_cooling_kw": round(q_cool_req, 2),
            "required_gross_cooling_tons": round(q_cool_req / 3.51685, 2),
            "compressor_electric_kw": round(w_elec_kw, 2),
            "condenser_heat_rejected_kw": round(q_rej_kw, 2),
            "condenser_water_gpm_at_10F_rise": round((q_rej_kw * 3412.142) / (500.4 * 10.0), 2) if mode == "water_cooled" else 0.0,
            "condenser_exhaust_cfm": round(q_rej_kw * exh_fac * 2118.88, 1) if mode != "water_cooled" else 0.0,
        }
    return out


def analyze_airside_psychrometrics_and_duct(data: object) -> dict[str, Any]:
    """Screen ASHRAE psychrometrics/CRAH coils, duct/exhaust static drops, floor tiles, IEC bins & vault ventilation."""
    data = mapping(data, "input")
    allowed = {
        "system_id", "evidence", "psychrometrics_and_coil", "duct_and_exhaust_pressure",
        "floor_tile_schedule", "iec_weather_bin", "vault_and_spot_ventilation",
    }
    check_keys(data, {"evidence"}, allowed, "input")
    blocks = (
        "psychrometrics_and_coil", "duct_and_exhaust_pressure", "floor_tile_schedule",
        "iec_weather_bin", "vault_and_spot_ventilation",
    )
    if not any(k in data for k in blocks):
        raise InputError(f"provide at least one of {', '.join(blocks)}")
    out: dict[str, Any] = {
        "status": "partial",
        "system_id": text(data.get("system_id", "airside_hvac"), "system_id"),
        "evidence": text(data["evidence"], "evidence"),
        "psychrometrics_and_coil": _psychrometrics_and_coil(mapping(data["psychrometrics_and_coil"], "psychrometrics_and_coil")) if "psychrometrics_and_coil" in data else None,
        "duct_and_exhaust_pressure": _duct_and_exhaust_pressure(mapping(data["duct_and_exhaust_pressure"], "duct_and_exhaust_pressure")) if "duct_and_exhaust_pressure" in data else None,
        "floor_tile_schedule": _floor_tile_schedule(mapping(data["floor_tile_schedule"], "floor_tile_schedule")) if "floor_tile_schedule" in data else None,
        "iec_weather_bin": _iec_weather_bin(mapping(data["iec_weather_bin"], "iec_weather_bin")) if "iec_weather_bin" in data else None,
        "limitations": (
            "Applies ASHRAE moist-air psychrometrics, Huebscher/Darcy duct static losses, orifice raised-floor "
            "tile flow, steady-state IEC bin dispatch, and sensible vault/louver heat balance. 3-D underfloor "
            "recirculation/bypass CFD, coil row wetted-surface UA curves, and OEM fan-curve surge limits "
            "require separate verification."
        ),
    }
    if "vault_and_spot_ventilation" in data:
        out["vault_and_spot_ventilation"] = _vault_and_spot_ventilation(
            mapping(data["vault_and_spot_ventilation"], "vault_and_spot_ventilation")
        )
    return out
