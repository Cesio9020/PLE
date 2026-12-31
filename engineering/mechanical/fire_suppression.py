"""General NFPA 2001 clean-agent hold-time, NFPA 72 VESDA aspirating smoke transport & NFPA 855 LFL ventilation checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _agent_props(agent: str, t_c: float) -> tuple[float, float | None]:
    """Return (pure_agent_vapor_density_kg_m3, specific_volume_s_m3_kg or None for inert)."""
    a = agent.lower().replace("-", "_")
    if a in ("fk_5_1_12", "novec_1230", "fk5112"):
        s = 0.0664 + 0.000274 * t_c
        return 1.0 / s, s
    if a in ("hfc_227ea", "fm_200", "hfc227ea"):
        s = 0.1269 + 0.000513 * t_c
        return 1.0 / s, s
    if a in ("ig_55", "ig55", "argonite"):
        return 1.41 * (293.15 / (t_c + 273.15)), None
    if a in ("ig_541", "ig541", "inergen"):
        return 1.41 * (293.15 / (t_c + 273.15)), None
    raise InputError(f"unsupported agent {agent!r}; use fk_5_1_12, hfc_227ea, ig_55, ig_541 or supply agent_density_kg_m3")


def _clean_agent_hold_time(spec: dict[str, Any]) -> dict[str, Any]:
    """NFPA 2001 Annex C enclosure descending-interface hold time, agent mass & ELA limit check."""
    req = {"enclosure_volume_m3", "enclosure_height_m", "protected_height_m", "design_conc_pct", "ela_m2"}
    opt = {
        "agent", "agent_density_kg_m3", "temp_C", "lower_leakage_fraction",
        "orifice_Cd", "min_hold_time_min", "evidence",
    }
    check_keys(spec, req, req | opt, "clean_agent_hold_time")
    V = number(spec["enclosure_volume_m3"], "clean_agent_hold_time.enclosure_volume_m3")
    H = number(spec["enclosure_height_m"], "clean_agent_hold_time.enclosure_height_m")
    H_min = number(spec["protected_height_m"], "clean_agent_hold_time.protected_height_m")
    if H_min >= H:
        raise InputError("protected_height_m must be < enclosure_height_m")
    C_pct = number(spec["design_conc_pct"], "clean_agent_hold_time.design_conc_pct")
    if C_pct >= 100.0:
        raise InputError("design_conc_pct must be < 100")
    ela = number(spec["ela_m2"], "clean_agent_hold_time.ela_m2")
    t_c = signed_number(spec.get("temp_C", 20.0), "clean_agent_hold_time.temp_C")
    f_low = number(spec.get("lower_leakage_fraction", 0.50), "clean_agent_hold_time.lower_leakage_fraction")
    if not (0.0 < f_low < 1.0):
        raise InputError("lower_leakage_fraction must be strictly between 0 and 1")
    cd = number(spec.get("orifice_Cd", 0.61), "clean_agent_hold_time.orifice_Cd")
    min_hold = number(spec.get("min_hold_time_min", 10.0), "clean_agent_hold_time.min_hold_time_min")

    rho_air = 1.204 * (293.15 / (t_c + 273.15))
    if "agent_density_kg_m3" in spec:
        rho_ag = number(spec["agent_density_kg_m3"], "clean_agent_hold_time.agent_density_kg_m3")
        s_vol = None
        ag_name = text(spec.get("agent", "custom"), "clean_agent_hold_time.agent")
    else:
        ag_name = text(spec.get("agent", "fk_5_1_12"), "clean_agent_hold_time.agent")
        rho_ag, s_vol = _agent_props(ag_name, t_c)

    c_frac = C_pct / 100.0
    rho_mix = c_frac * rho_ag + (1.0 - c_frac) * rho_air
    if rho_mix <= rho_air:
        raise InputError("descending-interface hold time requires agent-air mixture denser than ambient air")

    A_floor = V / H
    lla = f_low * ela
    ula = (1.0 - f_low) * ela
    a_eff = 1.0 / math.sqrt((1.0 / (lla ** 2)) + ((rho_air / rho_mix) / (ula ** 2)))
    g_eff = math.sqrt((2.0 * 9.80665 * (rho_mix - rho_air)) / rho_mix)
    t_hold_s = (2.0 * A_floor * (math.sqrt(H) - math.sqrt(H_min))) / (cd * a_eff * g_eff)
    t_hold_min = t_hold_s / 60.0
    max_allow_ela = ela * (t_hold_min / min_hold)

    out: dict[str, Any] = {
        "agent": ag_name,
        "rho_air_kg_m3": round(rho_air, 4),
        "rho_mix_kg_m3": round(rho_mix, 4),
        "effective_leakage_area_m2": round(a_eff, 5),
        "hold_time_min": round(t_hold_min, 2),
        "min_hold_time_min": min_hold,
        "max_allowable_ela_m2": round(max_allow_ela, 5),
        "status": "pass" if t_hold_min >= min_hold else "fail",
    }
    if s_vol is not None:
        w_kg = (V / s_vol) * (C_pct / (100.0 - C_pct))
        out["required_agent_mass_kg"] = round(w_kg, 2)
        out["required_agent_mass_lb"] = round(w_kg * 2.20462, 2)
    return out


def _aspirating_smoke_transport(spec: dict[str, Any]) -> dict[str, Any]:
    """NFPA 72 / VESDA aspirating pipe transport-time & hole-dilution sensitivity check."""
    req = {"segments"}
    opt = {"max_transport_time_s", "detector_alarm_obs_pct_per_ft", "total_detector_flow_lpm",
           "worst_hole_flow_lpm", "max_hole_sensitivity_pct_per_ft", "evidence"}
    check_keys(spec, req, req | opt, "aspirating_smoke_transport")
    max_t = number(spec.get("max_transport_time_s", 120.0), "aspirating_smoke_transport.max_transport_time_s")

    tot_t = 0.0
    seg_rows: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(spec["segments"], "aspirating_smoke_transport.segments")):
        lbl = f"segments[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"id", "length_m", "inner_diameter_mm", "flow_lpm"}, {"id", "length_m", "inner_diameter_mm", "flow_lpm"}, lbl)
        L = number(item["length_m"], f"{lbl}.length_m")
        d_m = number(item["inner_diameter_mm"], f"{lbl}.inner_diameter_mm") / 1000.0
        q_m3_s = number(item["flow_lpm"], f"{lbl}.flow_lpm") / 60000.0
        area = 0.25 * math.pi * (d_m ** 2)
        vel = q_m3_s / area
        dt = L / vel
        tot_t += dt
        seg_rows.append({"id": text(item["id"], f"{lbl}.id"), "velocity_m_s": round(vel, 3), "transit_time_s": round(dt, 2)})

    out: dict[str, Any] = {
        "total_transport_time_s": round(tot_t, 2),
        "max_transport_time_s": max_t,
        "transport_status": "pass" if tot_t <= max_t else "fail",
        "segments": seg_rows,
    }
    if all(k in spec for k in ("detector_alarm_obs_pct_per_ft", "total_detector_flow_lpm", "worst_hole_flow_lpm")):
        det_obs = number(spec["detector_alarm_obs_pct_per_ft"], "detector_alarm_obs_pct_per_ft")
        q_tot = number(spec["total_detector_flow_lpm"], "total_detector_flow_lpm")
        q_hole = number(spec["worst_hole_flow_lpm"], "worst_hole_flow_lpm")
        dil_ratio = q_tot / q_hole
        hole_obs = det_obs * dil_ratio
        out["dilution_ratio"] = round(dil_ratio, 2)
        out["effective_hole_sensitivity_pct_per_ft"] = round(hole_obs, 4)
        if "max_hole_sensitivity_pct_per_ft" in spec:
            lim = number(spec["max_hole_sensitivity_pct_per_ft"], "max_hole_sensitivity_pct_per_ft")
            out["sensitivity_status"] = "pass" if hole_obs <= lim else "fail"
    return out


def _gas_dilution_ventilation(spec: dict[str, Any]) -> dict[str, Any]:
    """NFPA 855 / IMC battery-room off-gas LFL dilution exhaust ventilation check."""
    req = {"room_volume_ft3", "gas_release_cfm", "gas_lfl_vol_pct", "exhaust_cfm"}
    opt = {"max_lfl_fraction_pct", "mixing_safety_factor", "min_ach", "evidence"}
    check_keys(spec, req, req | opt, "gas_dilution_ventilation")
    vol = number(spec["room_volume_ft3"], "gas_dilution_ventilation.room_volume_ft3")
    q_gas = number(spec["gas_release_cfm"], "gas_dilution_ventilation.gas_release_cfm", allow_zero=True)
    lfl_pct = number(spec["gas_lfl_vol_pct"], "gas_dilution_ventilation.gas_lfl_vol_pct")
    q_exh = number(spec["exhaust_cfm"], "gas_dilution_ventilation.exhaust_cfm")
    max_lfl_frac = number(spec.get("max_lfl_fraction_pct", 25.0), "max_lfl_fraction_pct")
    k_mix = number(spec.get("mixing_safety_factor", 1.0), "mixing_safety_factor")

    # Effective steady-state room concentration (% by volume) with mixing factor k_mix >= 1
    conc_vol_pct = 100.0 * k_mix * q_gas / (q_exh + q_gas)
    pct_of_lfl = 100.0 * conc_vol_pct / lfl_pct
    target_vol_frac = (max_lfl_frac / 100.0) * (lfl_pct / 100.0)
    req_exh_cfm = (k_mix * q_gas / target_vol_frac) - q_gas if target_vol_frac > 0 else math.inf
    ach = (q_exh * 60.0) / vol

    out: dict[str, Any] = {
        "ach": round(ach, 2),
        "steady_state_vol_pct": round(conc_vol_pct, 4),
        "pct_of_LFL": round(pct_of_lfl, 2),
        "max_allowed_pct_of_LFL": max_lfl_frac,
        "required_exhaust_cfm": round(max(0.0, req_exh_cfm), 1),
        "lfl_status": "pass" if pct_of_lfl <= max_lfl_frac else "fail",
    }
    if "min_ach" in spec:
        min_a = number(spec["min_ach"], "min_ach")
        out["ach_status"] = "pass" if ach >= min_a else "fail"
    return out


def check_fire_suppression_and_smoke(data: object) -> dict[str, Any]:
    """Screen NFPA 2001 clean-agent hold time, NFPA 72 VESDA transport/dilution & NFPA 855 LFL gas ventilation."""
    data = mapping(data, "input")
    allowed = {"zone_id", "evidence", "clean_agent_hold_time", "aspirating_smoke_transport", "gas_dilution_ventilation"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("clean_agent_hold_time", "aspirating_smoke_transport", "gas_dilution_ventilation")):
        raise InputError("provide at least one of clean_agent_hold_time, aspirating_smoke_transport or gas_dilution_ventilation")
    return {
        "status": "partial",
        "zone_id": text(data.get("zone_id", "fire_zone"), "zone_id"),
        "evidence": text(data["evidence"], "evidence"),
        "clean_agent_hold_time": _clean_agent_hold_time(mapping(data["clean_agent_hold_time"], "clean_agent_hold_time")) if "clean_agent_hold_time" in data else None,
        "aspirating_smoke_transport": _aspirating_smoke_transport(mapping(data["aspirating_smoke_transport"], "aspirating_smoke_transport")) if "aspirating_smoke_transport" in data else None,
        "gas_dilution_ventilation": _gas_dilution_ventilation(mapping(data["gas_dilution_ventilation"], "gas_dilution_ventilation")) if "gas_dilution_ventilation" in data else None,
        "limitations": (
            "Applies NFPA 2001 Annex C sharp descending-interface orifice drainage, NFPA 72 cumulative pipe "
            "plug-flow transport time, and well-mixed LFL gas dilution. Door-fan blower exponent n != 0.5, "
            "enclosure overpressure venting, VESDA pipe-branch hydraulic friction balancing, and local dead-zone "
            "CFD plumes require independent verification."
        ),
    }
