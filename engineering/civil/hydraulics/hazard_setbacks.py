"""General API 521 / SFPE thermal radiation flux and Kingery-Bulmash / Hopkinson-Cranz blast overpressure setback checker."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

_FT_TO_M = 0.3048
_KW_M2_TO_BTU_HR_FT2 = 316.99833
_TNT_HEAT_MJ_PER_KG = 4.68

# UFC 3-340-02 (TM 5-1300) hemispherical surface-burst TNT scaled distance Z [m/kg^(1/3)] vs P_so [psi]
_KB_LOG_Z = np.log10(np.array([0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 7.0, 10.0, 15.0, 20.0, 30.0, 50.0, 100.0]))
_KB_LOG_P = np.log10(np.array([495.0, 150.0, 62.0, 32.0, 13.5, 7.6, 5.0, 2.85, 1.65, 0.94, 0.64, 0.38, 0.20, 0.088]))


def _kb_overpressure_psi(z_m_kg13: float) -> float:
    lz = math.log10(max(0.2, min(200.0, z_m_kg13)))
    # Linear extrapolation in log-log space outside table endpoints
    if lz <= float(_KB_LOG_Z[0]):
        slope = float((_KB_LOG_P[1] - _KB_LOG_P[0]) / (_KB_LOG_Z[1] - _KB_LOG_Z[0]))
        lp = float(_KB_LOG_P[0]) + slope * (lz - float(_KB_LOG_Z[0]))
    elif lz >= float(_KB_LOG_Z[-1]):
        slope = float((_KB_LOG_P[-1] - _KB_LOG_P[-2]) / (_KB_LOG_Z[-1] - _KB_LOG_Z[-2]))
        lp = float(_KB_LOG_P[-1]) + slope * (lz - float(_KB_LOG_Z[-1]))
    else:
        lp = float(np.interp(lz, _KB_LOG_Z, _KB_LOG_P))
    return 10.0 ** lp


def _kb_scaled_distance_for_psi(target_psi: float) -> float:
    lp = math.log10(max(1e-4, target_psi))
    # _KB_LOG_P is strictly decreasing -> reverse for np.interp
    lz = float(np.interp(lp, _KB_LOG_P[::-1], _KB_LOG_Z[::-1]))
    return 10.0 ** lz


def _thermal_radiation(spec: dict[str, Any]) -> dict[str, Any]:
    """API 521 / SFPE point-source thermal radiation incident flux and minimum standoff radius."""
    allowed = {
        "heat_release_MW", "heat_release_btu_per_hr", "burn_rate_kg_per_s", "heat_of_combustion_MJ_per_kg",
        "radiative_fraction", "transmissivity", "targets", "thresholds_kw_m2", "evidence",
    }
    check_keys(spec, set(), allowed, "thermal_radiation")
    if "heat_release_MW" in spec:
        Q_kw = number(spec["heat_release_MW"], "thermal_radiation.heat_release_MW") * 1000.0
    elif "heat_release_btu_per_hr" in spec:
        Q_kw = number(spec["heat_release_btu_per_hr"], "thermal_radiation.heat_release_btu_per_hr") * 0.00029307107
    elif "burn_rate_kg_per_s" in spec and "heat_of_combustion_MJ_per_kg" in spec:
        Q_kw = (
            number(spec["burn_rate_kg_per_s"], "thermal_radiation.burn_rate_kg_per_s")
            * number(spec["heat_of_combustion_MJ_per_kg"], "thermal_radiation.heat_of_combustion_MJ_per_kg")
            * 1000.0
        )
    else:
        raise InputError("thermal_radiation requires heat_release_MW, heat_release_btu_per_hr, or burn_rate_kg_per_s+heat_of_combustion_MJ_per_kg")

    chi_r = number(spec.get("radiative_fraction", 0.30), "thermal_radiation.radiative_fraction")
    tau = number(spec.get("transmissivity", 1.0), "thermal_radiation.transmissivity")
    if chi_r > 1.0 or tau > 1.0:
        raise InputError("radiative_fraction and transmissivity must be <= 1.0")
    Q_rad_kw = chi_r * tau * Q_kw

    out: dict[str, Any] = {
        "total_heat_release_MW": round(Q_kw / 1000.0, 3),
        "effective_radiant_power_MW": round(Q_rad_kw / 1000.0, 3),
    }

    if "thresholds_kw_m2" in spec:
        th_out: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["thresholds_kw_m2"], "thermal_radiation.thresholds_kw_m2")):
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                q_lim = number(raw, f"thresholds_kw_m2[{idx}]")
                lbl = f"{q_lim}_kW_m2"
            else:
                item = mapping(raw, f"thresholds_kw_m2[{idx}]")
                check_keys(item, {"flux_kw_m2"}, {"label", "flux_kw_m2"}, f"thresholds_kw_m2[{idx}]")
                q_lim = number(item["flux_kw_m2"], f"thresholds_kw_m2[{idx}].flux_kw_m2")
                lbl = text(item.get("label", f"{q_lim}_kW_m2"), f"thresholds_kw_m2[{idx}].label")
            r_m = math.sqrt(Q_rad_kw / (4.0 * math.pi * q_lim))
            th_out.append({
                "label": lbl,
                "threshold_kw_m2": q_lim,
                "threshold_btu_hr_ft2": round(q_lim * _KW_M2_TO_BTU_HR_FT2, 1),
                "min_standoff_m": round(r_m, 2),
                "min_standoff_ft": round(r_m / _FT_TO_M, 2),
            })
        out["threshold_standoffs"] = th_out

    if "targets" in spec:
        t_out: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["targets"], "thermal_radiation.targets")):
            lbl = f"targets[{idx}]"
            item = mapping(raw, lbl)
            check_keys(item, {"id"}, {"id", "distance_ft", "distance_m", "max_flux_kw_m2", "max_flux_btu_hr_ft2"}, lbl)
            if "distance_m" in item:
                r_m = number(item["distance_m"], f"{lbl}.distance_m")
            elif "distance_ft" in item:
                r_m = number(item["distance_ft"], f"{lbl}.distance_ft") * _FT_TO_M
            else:
                raise InputError(f"{lbl} requires distance_ft or distance_m")
            flux_kw = Q_rad_kw / (4.0 * math.pi * (r_m ** 2))
            flux_btu = flux_kw * _KW_M2_TO_BTU_HR_FT2
            rec: dict[str, Any] = {
                "id": text(item["id"], f"{lbl}.id"),
                "distance_ft": round(r_m / _FT_TO_M, 2),
                "incident_flux_kw_m2": round(flux_kw, 3),
                "incident_flux_btu_hr_ft2": round(flux_btu, 1),
            }
            if "max_flux_kw_m2" in item:
                lim = number(item["max_flux_kw_m2"], f"{lbl}.max_flux_kw_m2")
                rec["min_required_ft"] = round(math.sqrt(Q_rad_kw / (4.0 * math.pi * lim)) / _FT_TO_M, 2)
                rec["status"] = "pass" if flux_kw <= lim else "fail"
            elif "max_flux_btu_hr_ft2" in item:
                lim_b = number(item["max_flux_btu_hr_ft2"], f"{lbl}.max_flux_btu_hr_ft2")
                lim_k = lim_b / _KW_M2_TO_BTU_HR_FT2
                rec["min_required_ft"] = round(math.sqrt(Q_rad_kw / (4.0 * math.pi * lim_k)) / _FT_TO_M, 2)
                rec["status"] = "pass" if flux_btu <= lim_b else "fail"
            t_out.append(rec)
        out["targets"] = t_out
    return out


def _blast_overpressure(spec: dict[str, Any]) -> dict[str, Any]:
    """Hopkinson-Cranz / UFC 3-340-02 hemispherical TNT-equivalent blast side-on overpressure & standoff."""
    allowed = {
        "tnt_mass_kg", "tnt_mass_lb",
        "fuel_mass_kg", "fuel_mass_lb", "heat_of_combustion_MJ_per_kg", "yield_efficiency",
        "targets", "thresholds_psi", "evidence",
    }
    check_keys(spec, set(), allowed, "blast_overpressure")
    if "tnt_mass_kg" in spec:
        w_tnt_kg = number(spec["tnt_mass_kg"], "blast_overpressure.tnt_mass_kg")
    elif "tnt_mass_lb" in spec:
        w_tnt_kg = number(spec["tnt_mass_lb"], "blast_overpressure.tnt_mass_lb") * 0.45359237
    elif "fuel_mass_kg" in spec or "fuel_mass_lb" in spec:
        m_f = (
            number(spec["fuel_mass_kg"], "blast_overpressure.fuel_mass_kg")
            if "fuel_mass_kg" in spec
            else number(spec["fuel_mass_lb"], "blast_overpressure.fuel_mass_lb") * 0.45359237
        )
        hc = number(spec.get("heat_of_combustion_MJ_per_kg", 50.0), "blast_overpressure.heat_of_combustion_MJ_per_kg")
        eta = number(spec.get("yield_efficiency", 0.10), "blast_overpressure.yield_efficiency")
        w_tnt_kg = (eta * m_f * hc) / _TNT_HEAT_MJ_PER_KG
    else:
        raise InputError("blast_overpressure requires tnt_mass_kg, tnt_mass_lb, or fuel_mass_kg/lb")

    w13 = w_tnt_kg ** (1.0 / 3.0)
    out: dict[str, Any] = {
        "tnt_equivalent_kg": round(w_tnt_kg, 2),
        "tnt_equivalent_lb": round(w_tnt_kg / 0.45359237, 2),
    }

    if "thresholds_psi" in spec:
        th_out: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["thresholds_psi"], "blast_overpressure.thresholds_psi")):
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                p_lim = number(raw, f"thresholds_psi[{idx}]")
                lbl = f"{p_lim}_psi"
            else:
                item = mapping(raw, f"thresholds_psi[{idx}]")
                check_keys(item, {"overpressure_psi"}, {"label", "overpressure_psi"}, f"thresholds_psi[{idx}]")
                p_lim = number(item["overpressure_psi"], f"thresholds_psi[{idx}].overpressure_psi")
                lbl = text(item.get("label", f"{p_lim}_psi"), f"thresholds_psi[{idx}].label")
            z_req = _kb_scaled_distance_for_psi(p_lim)
            r_m = z_req * w13
            th_out.append({
                "label": lbl,
                "threshold_psi": p_lim,
                "scaled_distance_Z_m_kg13": round(z_req, 3),
                "min_standoff_m": round(r_m, 2),
                "min_standoff_ft": round(r_m / _FT_TO_M, 2),
            })
        out["threshold_standoffs"] = th_out

    if "targets" in spec:
        t_out: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["targets"], "blast_overpressure.targets")):
            lbl = f"targets[{idx}]"
            item = mapping(raw, lbl)
            check_keys(item, {"id"}, {"id", "distance_ft", "distance_m", "max_overpressure_psi"}, lbl)
            if "distance_m" in item:
                r_m = number(item["distance_m"], f"{lbl}.distance_m")
            elif "distance_ft" in item:
                r_m = number(item["distance_ft"], f"{lbl}.distance_ft") * _FT_TO_M
            else:
                raise InputError(f"{lbl} requires distance_ft or distance_m")
            z_val = r_m / w13
            p_psi = _kb_overpressure_psi(z_val)
            rec: dict[str, Any] = {
                "id": text(item["id"], f"{lbl}.id"),
                "distance_ft": round(r_m / _FT_TO_M, 2),
                "scaled_distance_Z_m_kg13": round(z_val, 3),
                "peak_side_on_overpressure_psi": round(p_psi, 3),
                "peak_side_on_overpressure_kpa": round(p_psi * 6.894757, 2),
            }
            if "max_overpressure_psi" in item:
                p_lim = number(item["max_overpressure_psi"], f"{lbl}.max_overpressure_psi")
                r_min_ft = (_kb_scaled_distance_for_psi(p_lim) * w13) / _FT_TO_M
                rec["min_required_ft"] = round(r_min_ft, 2)
                rec["status"] = "pass" if p_psi <= p_lim else "fail"
            t_out.append(rec)
        out["targets"] = t_out
    return out


def check_process_hazard_setbacks(data: object) -> dict[str, Any]:
    """Screen thermal radiation heat-flux setbacks (API 521/SFPE) and TNT-equivalent blast overpressure setbacks."""
    data = mapping(data, "input")
    allowed = {"facility_id", "evidence", "thermal_radiation", "blast_overpressure"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "thermal_radiation" not in data and "blast_overpressure" not in data:
        raise InputError("provide at least one of thermal_radiation or blast_overpressure")
    return {
        "status": "partial",
        "facility_id": text(data.get("facility_id", "energy_facility"), "facility_id"),
        "evidence": text(data["evidence"], "evidence"),
        "thermal_radiation": _thermal_radiation(mapping(data["thermal_radiation"], "thermal_radiation")) if "thermal_radiation" in data else None,
        "blast_overpressure": _blast_overpressure(mapping(data["blast_overpressure"], "blast_overpressure")) if "blast_overpressure" in data else None,
        "limitations": (
            "Applies point-source thermal radiation (API 521 / SFPE) and UFC 3-340-02 hemispherical TNT-equivalent "
            "side-on blast overpressure. Near-field flame geometry (solid-flame/wind tilt), vapor-cloud congestion "
            "(TNO Multi-Energy/Baker-Strehlow-Tang), blast impulse/reflection on facades, and NFPA 37/54/855 "
            "prescriptive equipment clearances require independent verification."
        ),
    }
