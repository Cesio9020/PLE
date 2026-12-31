"""General IEEE 1584-2002 / Ralph Lee arc-flash incident energy, boundary & NFPA 70E PPE checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

_DEFAULT_PARAMS: dict[tuple[str, str], tuple[float, float, float]] = {
    # (voltage_band, equipment_type): (gap_mm, working_dist_mm, x_exponent)
    ("lv", "open_air"): (25.0, 455.0, 2.000),
    ("lv", "switchgear"): (32.0, 610.0, 1.473),
    ("lv", "mcc_panel"): (25.0, 455.0, 1.641),
    ("lv", "cable"): (13.0, 455.0, 2.000),
    ("mv5", "open_air"): (102.0, 910.0, 2.000),
    ("mv5", "switchgear"): (102.0, 910.0, 0.973),
    ("mv5", "mcc_panel"): (102.0, 910.0, 0.973),
    ("mv5", "cable"): (13.0, 455.0, 2.000),
    ("mv15", "open_air"): (153.0, 910.0, 2.000),
    ("mv15", "switchgear"): (152.0, 910.0, 0.973),
    ("mv15", "mcc_panel"): (152.0, 910.0, 0.973),
    ("mv15", "cable"): (13.0, 455.0, 2.000),
}


def _ppe_category(energy_cal_cm2: float) -> tuple[str, float]:
    if energy_cal_cm2 <= 1.2:
        return "Below_1p2_No_Arc_PPE", 0.0
    if energy_cal_cm2 <= 4.0:
        return "PPE_Cat_1", 4.0
    if energy_cal_cm2 <= 8.0:
        return "PPE_Cat_2", 8.0
    if energy_cal_cm2 <= 25.0:
        return "PPE_Cat_3", 25.0
    if energy_cal_cm2 <= 40.0:
        return "PPE_Cat_4", 40.0
    return "Dangerous_Exceeds_40_No_Live_Work", 40.0


def _eval_bus(item: dict[str, Any], lbl: str) -> dict[str, Any]:
    req = {"id", "voltage_kv", "bolted_fault_ka", "clearing_time_s"}
    opt = {
        "equipment_type", "grounding", "gap_mm", "working_distance_in", "working_distance_mm",
        "clearing_time_85pct_s", "enclosure_cf_override", "boundary_threshold_cal_cm2",
        "max_incident_energy_cal_cm2", "evidence",
    }
    check_keys(item, req, req | opt, lbl)
    bid = text(item["id"], f"{lbl}.id")
    V_kv = number(item["voltage_kv"], f"{lbl}.voltage_kv")
    I_bf = number(item["bolted_fault_ka"], f"{lbl}.bolted_fault_ka")
    t_100 = number(item["clearing_time_s"], f"{lbl}.clearing_time_s")
    t_85 = number(item["clearing_time_85pct_s"], f"{lbl}.clearing_time_85pct_s") if "clearing_time_85pct_s" in item else t_100
    eq = text(item.get("equipment_type", "mcc_panel" if V_kv <= 1.0 else "switchgear"), f"{lbl}.equipment_type").lower()
    if eq not in ("open_air", "switchgear", "mcc_panel", "cable"):
        raise InputError(f"{lbl}.equipment_type must be open_air, switchgear, mcc_panel or cable")
    gnd = text(item.get("grounding", "solidly_grounded"), f"{lbl}.grounding").lower()
    if gnd not in ("solidly_grounded", "ungrounded", "hrg"):
        raise InputError(f"{lbl}.grounding must be solidly_grounded, ungrounded or hrg")
    eb_cal = number(item.get("boundary_threshold_cal_cm2", 1.2), f"{lbl}.boundary_threshold_cal_cm2")

    # Above 15 kV (or open-air > 15 kV): Ralph Lee theoretical equation
    if V_kv > 15.0:
        D_mm = (
            number(item["working_distance_mm"], f"{lbl}.working_distance_mm")
            if "working_distance_mm" in item
            else (number(item["working_distance_in"], f"{lbl}.working_distance_in") * 25.4 if "working_distance_in" in item else 910.0)
        )
        # E_J_cm2 = 2.142e6 * V_kV * I_bf_kA * t / D_mm^2
        e_j = (2.142e6 * V_kv * I_bf * t_100) / (D_mm ** 2)
        e_cal = e_j / 4.184
        afb_mm = math.sqrt((2.142e6 * V_kv * I_bf * t_100) / (eb_cal * 4.184))
        ppe, min_rating = _ppe_category(e_cal)
        out: dict[str, Any] = {
            "id": bid, "method": "Ralph_Lee_above_15kV",
            "voltage_kv": V_kv, "bolted_fault_ka": I_bf,
            "arcing_current_100pct_ka": round(I_bf, 3),
            "working_distance_in": round(D_mm / 25.4, 2),
            "incident_energy_cal_cm2": round(e_cal, 3),
            "incident_energy_j_cm2": round(e_j, 2),
            "arc_flash_boundary_in": round(afb_mm / 25.4, 2),
            "arc_flash_boundary_ft": round(afb_mm / 304.8, 2),
            "governing_case": "100pct_lee",
            "ppe_category": ppe, "min_arc_rating_cal_cm2": min_rating,
        }
        if "max_incident_energy_cal_cm2" in item:
            lim = number(item["max_incident_energy_cal_cm2"], f"{lbl}.max_incident_energy_cal_cm2")
            out["status"] = "pass" if e_cal <= lim else "fail"
        return out

    # IEEE 1584-2002 empirical model (0.208 kV to 15 kV)
    band = "lv" if V_kv <= 1.0 else ("mv5" if V_kv <= 5.0 else "mv15")
    def_g, def_d, x_exp = _DEFAULT_PARAMS[(band, eq)]
    G_mm = number(item.get("gap_mm", def_g), f"{lbl}.gap_mm")
    if "working_distance_mm" in item:
        D_mm = number(item["working_distance_mm"], f"{lbl}.working_distance_mm")
    elif "working_distance_in" in item:
        D_mm = number(item["working_distance_in"], f"{lbl}.working_distance_in") * 25.4
    else:
        D_mm = def_d

    is_box = eq in ("switchgear", "mcc_panel")
    if V_kv <= 1.0:
        K_arc = -0.097 if is_box else -0.153
        log_ibf = math.log10(I_bf)
        log_ia = K_arc + 0.662 * log_ibf + 0.0966 * V_kv + 0.000526 * G_mm + 0.5588 * V_kv * log_ibf - 0.00304 * G_mm * log_ibf
        I_a100 = 10.0 ** log_ia
        Cf = number(item.get("enclosure_cf_override", 1.5), f"{lbl}.enclosure_cf_override")
    else:
        log_ia = 0.00402 + 0.983 * math.log10(I_bf)
        I_a100 = 10.0 ** log_ia
        Cf = number(item.get("enclosure_cf_override", 1.0), f"{lbl}.enclosure_cf_override")

    I_a85 = 0.85 * I_a100
    K1 = -0.555 if is_box else -0.792
    K2 = -0.113 if gnd == "solidly_grounded" else 0.0

    def _energy_and_afb(ia_ka: float, t_s: float) -> tuple[float, float]:
        log_en = K1 + K2 + 1.081 * math.log10(ia_ka) + 0.0011 * G_mm
        En_cal = 10.0 ** log_en
        e_cal = Cf * En_cal * (t_s / 0.2) * ((610.0 / D_mm) ** x_exp)
        afb_mm = 610.0 * ((Cf * En_cal * (t_s / 0.2) / eb_cal) ** (1.0 / x_exp))
        return e_cal, afb_mm

    e_100, afb_100 = _energy_and_afb(I_a100, t_100)
    # 85% arcing current check is required by IEEE 1584 below 1 kV (and checked whenever t_85 differs)
    if V_kv <= 1.0 or "clearing_time_85pct_s" in item:
        e_85, afb_85 = _energy_and_afb(I_a85, t_85)
    else:
        e_85, afb_85 = 0.0, 0.0

    if e_85 > e_100:
        e_gov, afb_gov, gov_case = e_85, afb_85, "85pct_reduced_arcing_current"
    else:
        e_gov, afb_gov, gov_case = e_100, afb_100, "100pct_arcing_current"

    ppe, min_rating = _ppe_category(e_gov)
    out = {
        "id": bid,
        "method": "IEEE_1584_2002_empirical",
        "voltage_kv": V_kv,
        "equipment_type": eq,
        "grounding": gnd,
        "gap_mm": G_mm,
        "working_distance_in": round(D_mm / 25.4, 2),
        "bolted_fault_ka": I_bf,
        "arcing_current_100pct_ka": round(I_a100, 3),
        "arcing_current_85pct_ka": round(I_a85, 3),
        "incident_energy_100pct_cal_cm2": round(e_100, 3),
        "incident_energy_85pct_cal_cm2": round(e_85, 3) if e_85 > 0 else None,
        "governing_case": gov_case,
        "incident_energy_cal_cm2": round(e_gov, 3),
        "incident_energy_j_cm2": round(e_gov * 4.184, 2),
        "arc_flash_boundary_in": round(afb_gov / 25.4, 2),
        "arc_flash_boundary_ft": round(afb_gov / 304.8, 2),
        "ppe_category": ppe,
        "min_arc_rating_cal_cm2": min_rating,
    }
    if "max_incident_energy_cal_cm2" in item:
        lim = number(item["max_incident_energy_cal_cm2"], f"{lbl}.max_incident_energy_cal_cm2")
        out["max_incident_energy_cal_cm2"] = lim
        out["status"] = "pass" if e_gov <= lim else "fail"
    return out


def calculate_arc_flash_ieee1584(data: object) -> dict[str, Any]:
    """Calculate bus-by-bus arc-flash arcing current (100% & 85%), incident energy, boundary & NFPA 70E PPE."""
    data = mapping(data, "input")
    req = {"evidence", "buses"}
    opt = {"study_id"}
    check_keys(data, req, req | opt, "input")
    buses_raw = sequence(data["buses"], "buses")
    if not buses_raw:
        raise InputError("buses must not be empty")
    results = [_eval_bus(mapping(raw, f"buses[{i}]"), f"buses[{i}]") for i, raw in enumerate(buses_raw)]
    max_e = max(r["incident_energy_cal_cm2"] for r in results)
    worst_bus = max(results, key=lambda r: r["incident_energy_cal_cm2"])["id"]
    dangerous = [r["id"] for r in results if r["incident_energy_cal_cm2"] > 40.0]
    return {
        "status": "partial",
        "study_id": text(data.get("study_id", "arc_flash_study"), "study_id"),
        "evidence": text(data["evidence"], "evidence"),
        "bus_count": len(results),
        "max_incident_energy_cal_cm2": round(max_e, 3),
        "worst_bus_id": worst_bus,
        "buses_exceeding_40_cal": dangerous,
        "buses": results,
        "limitations": (
            "Uses IEEE 1584-2002 closed-form empirical equations (0.208-15 kV) with 85% reduced-arcing-current "
            "evaluation, Ralph Lee equation above 15 kV, and NFPA 70E PPE bands. If project specs mandate "
            "IEEE 1584-2018 electrode-orientation (VCB/VCBB/HCB) and enclosure-size correction factors or "
            "2-second max cutoff / current-limiting fuse models, verify those adjustments independently."
        ),
    }
