"""General Korteweg-Joukowsky water-hammer / surge-vessel sizing and APHA LSI/RSI cooling-water chemistry checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, signed_number, text

# Typical pipe Young's modulus E (GPa)
_PIPE_E_GPA: dict[str, float] = {
    "steel": 207.0,
    "ductile_iron": 165.0,
    "copper": 117.0,
    "hdpe": 1.0,
    "pvc": 2.8,
    "cpvc": 2.9,
}


def _water_hammer_surge(spec: dict[str, Any]) -> dict[str, Any]:
    """Korteweg elastic wave speed, Joukowsky surge pressure, reflection time & polytropic bladder surge vessel."""
    req = {"pipe_length_m", "inner_diameter_mm", "wall_thickness_mm", "velocity_m_s", "static_pressure_bar"}
    opt = {
        "pipe_material", "E_pipe_gpa", "fluid_bulk_modulus_gpa", "fluid_density_kg_m3",
        "restraint_psi", "closure_time_s", "pipe_rating_bar", "max_allowable_pressure_bar",
        "polytropic_n", "surge_vessel_precharge_bar_g", "p_atm_bar", "evidence",
    }
    check_keys(spec, req, req | opt, "water_hammer_surge")
    L_m = number(spec["pipe_length_m"], "water_hammer_surge.pipe_length_m")
    D_mm = number(spec["inner_diameter_mm"], "water_hammer_surge.inner_diameter_mm")
    e_mm = number(spec["wall_thickness_mm"], "water_hammer_surge.wall_thickness_mm")
    V_ms = number(spec["velocity_m_s"], "water_hammer_surge.velocity_m_s")
    p_stat_g = number(spec["static_pressure_bar"], "water_hammer_surge.static_pressure_bar", allow_zero=True)
    p_atm = number(spec.get("p_atm_bar", 1.01325), "water_hammer_surge.p_atm_bar")

    mat = text(spec.get("pipe_material", "steel"), "water_hammer_surge.pipe_material").lower()
    E_gpa = number(spec.get("E_pipe_gpa", _PIPE_E_GPA.get(mat, 207.0)), "water_hammer_surge.E_pipe_gpa")
    K_gpa = number(spec.get("fluid_bulk_modulus_gpa", 2.15), "water_hammer_surge.fluid_bulk_modulus_gpa")
    rho = number(spec.get("fluid_density_kg_m3", 998.0), "water_hammer_surge.fluid_density_kg_m3")
    psi = number(spec.get("restraint_psi", 0.91), "water_hammer_surge.restraint_psi")

    # Korteweg wave speed a (m/s)
    a_ms = math.sqrt(((K_gpa * 1e9) / rho) / (1.0 + (K_gpa / E_gpa) * (D_mm / e_mm) * psi))
    t_crit_s = (2.0 * L_m) / a_ms
    dp_jouk_bar = (rho * a_ms * V_ms) / 1e5

    tc = number(spec.get("closure_time_s", 0.0), "water_hammer_surge.closure_time_s", allow_zero=True)
    if tc <= t_crit_s:
        closure_regime = "rapid_full_joukowsky"
        dp_unprotected_bar = dp_jouk_bar
    else:
        closure_regime = "gradual_linear_allievi"
        dp_unprotected_bar = dp_jouk_bar * (t_crit_s / tc)

    p_peak_unprot_bar = p_stat_g + dp_unprotected_bar
    p_min_unprot_bar = p_stat_g - dp_unprotected_bar

    out: dict[str, Any] = {
        "wave_speed_m_s": round(a_ms, 1),
        "critical_reflection_time_s": round(t_crit_s, 4),
        "closure_regime": closure_regime,
        "joukowsky_delta_p_bar": round(dp_jouk_bar, 2),
        "unprotected_delta_p_bar": round(dp_unprotected_bar, 2),
        "unprotected_peak_pressure_bar_g": round(p_peak_unprot_bar, 2),
        "unprotected_peak_pressure_psig": round(p_peak_unprot_bar * 14.50377, 1),
        "column_separation_vacuum_risk": p_min_unprot_bar < -0.8,
    }
    if "pipe_rating_bar" in spec:
        p_rat = number(spec["pipe_rating_bar"], "water_hammer_surge.pipe_rating_bar")
        out["pipe_rating_bar_g"] = p_rat
        out["unprotected_status"] = "pass" if p_peak_unprot_bar <= p_rat else "fail_surge_vessel_required"

    # Polytropic bladder surge-vessel sizing (energy balance of water column kinetic energy into gas compression)
    if "max_allowable_pressure_bar" in spec or "pipe_rating_bar" in spec:
        p_max_g = number(spec.get("max_allowable_pressure_bar", spec.get("pipe_rating_bar")), "max_allowable_pressure_bar")
        p0_abs = (p_stat_g + p_atm) * 1e5  # Pa
        pmax_abs = (p_max_g + p_atm) * 1e5  # Pa
        if pmax_abs <= p0_abs:
            raise InputError("max_allowable_pressure_bar must exceed static_pressure_bar")
        n_poly = number(spec.get("polytropic_n", 1.2), "water_hammer_surge.polytropic_n")
        area_m2 = 0.25 * math.pi * ((D_mm / 1000.0) ** 2)
        ke_j = 0.5 * (rho * area_m2 * L_m) * (V_ms ** 2)
        # Work absorbed compressing gas from (P0, V0) to Pmax: W = P0*V0/(n-1) * [(Pmax/P0)^((n-1)/n) - 1]
        ratio_term = ((pmax_abs / p0_abs) ** ((n_poly - 1.0) / n_poly)) - 1.0
        v0_gas_m3 = ke_j * (n_poly - 1.0) / (p0_abs * ratio_term)
        # Pre-charge pressure (typically 0.85-0.90 * P_static_abs) -> total vessel volume V_total = V0 * (P0 / P_pre)^(1/n)
        p_pre_g = number(spec.get("surge_vessel_precharge_bar_g", 0.85 * p_stat_g), "surge_vessel_precharge_bar_g", allow_zero=True)
        p_pre_abs = (p_pre_g + p_atm) * 1e5
        v_tot_m3 = v0_gas_m3 * ((p0_abs / p_pre_abs) ** (1.0 / n_poly))
        out["surge_vessel"] = {
            "column_kinetic_energy_kj": round(ke_j / 1000.0, 2),
            "polytropic_n": n_poly,
            "recommended_precharge_bar_g": round(p_pre_g, 2),
            "required_operating_gas_volume_L": round(v0_gas_m3 * 1000.0, 1),
            "required_total_vessel_volume_L": round(v_tot_m3 * 1000.0, 1),
            "required_total_vessel_volume_gal": round(v_tot_m3 * 264.172, 1),
        }
    return out


def _cooling_water_chemistry(spec: dict[str, Any]) -> dict[str, Any]:
    """APHA 2330 B Langelier (LSI) / Ryznar (RSI) stability indices and cooling-tower CoC water mass balance."""
    req = {"makeup_pH", "makeup_calcium_hardness_ppm", "makeup_alkalinity_ppm", "makeup_tds_ppm", "water_temp_C"}
    opt = {
        "cycles_of_concentration", "basin_pH", "max_lsi", "max_tds_ppm",
        "circulation_gpm", "range_delta_T_F", "drift_pct", "evap_factor", "evidence",
    }
    check_keys(spec, req, req | opt, "cooling_water_chemistry")
    coc = number(spec.get("cycles_of_concentration", 4.0), "cooling_water_chemistry.cycles_of_concentration")
    if coc <= 1.0:
        raise InputError("cycles_of_concentration must be > 1.0")
    t_c = signed_number(spec["water_temp_C"], "cooling_water_chemistry.water_temp_C")
    ph_mu = number(spec["makeup_pH"], "cooling_water_chemistry.makeup_pH")
    ca_mu = number(spec["makeup_calcium_hardness_ppm"], "cooling_water_chemistry.makeup_calcium_hardness_ppm")
    alk_mu = number(spec["makeup_alkalinity_ppm"], "cooling_water_chemistry.makeup_alkalinity_ppm")
    tds_mu = number(spec["makeup_tds_ppm"], "cooling_water_chemistry.makeup_tds_ppm")

    ca_bas = ca_mu * coc
    alk_bas = alk_mu * coc
    tds_bas = tds_mu * coc
    # Empirical tower basin pH if not explicitly supplied: pH_basin ≈ 1.465 * log10(Alk) + 4.54 (Puckorius/Nalco)
    ph_bas = number(spec["basin_pH"], "cooling_water_chemistry.basin_pH") if "basin_pH" in spec else min(9.2, max(ph_mu, 1.465 * math.log10(max(alk_bas, 1.0)) + 4.54))

    def _lsi_rsi(ph: float, ca: float, alk: float, tds: float, tc: float) -> tuple[float, float, float]:
        A = (math.log10(max(tds, 1.0)) - 1.0) / 10.0
        B = -13.12 * math.log10(tc + 273.15) + 34.55
        C = math.log10(max(ca, 1.0)) - 0.4
        D = math.log10(max(alk, 1.0))
        phs = (9.3 + A + B) - (C + D)
        return phs, ph - phs, 2.0 * phs - ph

    phs, lsi, rsi = _lsi_rsi(ph_bas, ca_bas, alk_bas, tds_bas, t_c)
    max_lsi = signed_number(spec.get("max_lsi", 1.5), "cooling_water_chemistry.max_lsi")
    max_tds = number(spec["max_tds_ppm"], "cooling_water_chemistry.max_tds_ppm") if "max_tds_ppm" in spec else None

    if lsi > 0.5:
        tendency = "scale_forming"
    elif lsi < -0.5:
        tendency = "corrosive"
    else:
        tendency = "balanced"

    out: dict[str, Any] = {
        "cycles_of_concentration": coc,
        "basin_pH_used": round(ph_bas, 2),
        "basin_calcium_ppm": round(ca_bas, 1),
        "basin_alkalinity_ppm": round(alk_bas, 1),
        "basin_tds_ppm": round(tds_bas, 1),
        "pHs_saturation": round(phs, 3),
        "LSI": round(lsi, 3),
        "RSI": round(rsi, 3),
        "water_tendency": tendency,
        "lsi_status": "pass" if lsi <= max_lsi else "fail_scaling_risk",
    }
    if max_tds is not None:
        out["tds_status"] = "pass" if tds_bas <= max_tds else "fail_tds_exceeded"

    if "circulation_gpm" in spec and "range_delta_T_F" in spec:
        circ = number(spec["circulation_gpm"], "cooling_water_chemistry.circulation_gpm")
        rng = number(spec["range_delta_T_F"], "cooling_water_chemistry.range_delta_T_F")
        evap_fac = number(spec.get("evap_factor", 0.00085), "cooling_water_chemistry.evap_factor")
        drift_pct = number(spec.get("drift_pct", 0.001), "cooling_water_chemistry.drift_pct", allow_zero=True)
        evap_gpm = circ * rng * evap_fac
        drift_gpm = circ * (drift_pct / 100.0)
        # CoC = M / (B + D), M = E + B + D => B + D = E / (CoC - 1)
        blowdown_gpm = max(0.0, (evap_gpm / (coc - 1.0)) - drift_gpm)
        makeup_gpm = evap_gpm + blowdown_gpm + drift_gpm
        out["water_balance"] = {
            "evaporation_gpm": round(evap_gpm, 2),
            "drift_gpm": round(drift_gpm, 4),
            "blowdown_gpm": round(blowdown_gpm, 2),
            "makeup_gpm": round(makeup_gpm, 2),
            "makeup_gal_per_day": round(makeup_gpm * 1440.0, 0),
        }
    return out


def analyze_water_hammer_and_chemistry(data: object) -> dict[str, Any]:
    """Screen pipe water-hammer / bladder surge-vessel sizing and/or cooling-tower CoC & LSI/RSI water chemistry."""
    data = mapping(data, "input")
    allowed = {"system_id", "evidence", "water_hammer_surge", "cooling_water_chemistry"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "water_hammer_surge" not in data and "cooling_water_chemistry" not in data:
        raise InputError("provide at least one of water_hammer_surge or cooling_water_chemistry")
    return {
        "status": "partial",
        "system_id": text(data.get("system_id", "piping_water"), "system_id"),
        "evidence": text(data["evidence"], "evidence"),
        "water_hammer_surge": _water_hammer_surge(mapping(data["water_hammer_surge"], "water_hammer_surge")) if "water_hammer_surge" in data else None,
        "cooling_water_chemistry": _cooling_water_chemistry(mapping(data["cooling_water_chemistry"], "cooling_water_chemistry")) if "cooling_water_chemistry" in data else None,
        "limitations": (
            "Applies Korteweg-Joukowsky surge pressure with polytropic lumped-column vessel energy balance and "
            "APHA 2330 B LSI/RSI indices. Method-of-characteristics (MOC) multi-branch wave reflections, check-valve "
            "slam dynamics, silica/chloride/sulfate corrosion limits, and chemical scale-inhibitor thresholds "
            "require independent verification."
        ),
    }
