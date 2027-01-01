"""General IEEE 1584-2002 / IEEE 1584-2018 / Ralph Lee arc-flash incident energy, boundary & NFPA 70E PPE checker."""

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

# IEEE Std 1584-2018 Table 1: Intermediate arcing-current coefficients (k1..k10) at 600 V, 2700 V, 14300 V
_T1_IARC_2018: dict[tuple[int, str], tuple[float, ...]] = {
    (600, "VCB"): (-0.04287, 1.035, -0.083, 0.0, 0.0, -4.783e-9, 1.962e-6, -0.000229, 0.003141, 1.092),
    (600, "VCBB"): (-0.017432, 0.98, -0.05, 0.0, 0.0, -5.767e-9, 2.524e-6, -0.00034, 0.01187, 1.013),
    (600, "HCB"): (0.054922, 0.988, -0.11, 0.0, 0.0, -5.382e-9, 2.316e-6, -0.000302, 0.0091, 0.9725),
    (600, "VOA"): (0.043785, 1.04, -0.18, 0.0, 0.0, -4.783e-9, 1.962e-6, -0.000229, 0.003141, 1.092),
    (600, "HOA"): (0.111147, 1.008, -0.24, 0.0, 0.0, -3.895e-9, 1.641e-6, -0.000197, 0.002615, 1.1),
    (2700, "VCB"): (0.0065, 1.001, -0.024, -1.557e-12, 4.556e-10, -4.186e-8, 8.346e-7, 5.482e-5, -0.003191, 0.9729),
    (2700, "VCBB"): (0.002823, 0.995, -0.0125, 0.0, -9.204e-11, 2.901e-8, -3.262e-6, 0.0001569, -0.004003, 0.9825),
    (2700, "HCB"): (0.001011, 1.003, -0.0249, 0.0, 0.0, 4.859e-10, -1.814e-7, -9.128e-6, -0.0007, 0.9881),
    (2700, "VOA"): (-0.02395, 1.006, -0.0188, -1.557e-12, 4.556e-10, -4.186e-8, 8.346e-7, 5.482e-5, -0.003191, 0.9729),
    (2700, "HOA"): (0.000435, 1.006, -0.038, 0.0, 0.0, 7.859e-10, -1.914e-7, -9.128e-6, -0.0007, 0.9981),
    (14300, "VCB"): (0.005795, 1.015, -0.011, -1.557e-12, 4.556e-10, -4.186e-8, 8.346e-7, 5.482e-5, -0.003191, 0.9729),
    (14300, "VCBB"): (0.014827, 1.01, -0.01, 0.0, -9.204e-11, 2.901e-8, -3.262e-6, 0.0001569, -0.004003, 0.9825),
    (14300, "HCB"): (0.008693, 0.999, -0.02, 0.0, -5.043e-11, 2.233e-8, -3.046e-6, 0.000116, -0.001145, 0.9839),
    (14300, "VOA"): (0.005371, 1.0102, -0.029, -1.557e-12, 4.556e-10, -4.186e-8, 8.346e-7, 5.482e-5, -0.003191, 0.9729),
    (14300, "HOA"): (0.000904, 0.999, -0.02, 0.0, 0.0, 7.859e-10, -1.914e-7, -9.128e-6, -0.0007, 0.9981),
}

# IEEE Std 1584-2018 Table 2: Arcing-current variation factor VarCf polynomial coefficients (k1..k7)
_T2_VARCF_2018: dict[str, tuple[float, ...]] = {
    "VCB": (0.0, -1.4269e-6, 8.3137e-5, -1.9382e-3, 2.2366e-2, -1.2645e-1, 3.0226e-1),
    "VCBB": (1.1380e-6, -6.0287e-5, 1.2758e-3, -1.3778e-2, 8.0217e-2, -2.4066e-1, 3.3524e-1),
    "HCB": (0.0, -3.0970e-6, 1.6405e-4, -3.3609e-3, 3.3308e-2, -1.6182e-1, 3.4627e-1),
    "VOA": (9.5606e-7, -5.1543e-5, 1.1161e-3, -1.2420e-2, 7.5125e-2, -2.3584e-1, 3.3696e-1),
    "HOA": (0.0, -3.1555e-6, 1.6820e-4, -3.4607e-3, 3.4124e-2, -1.5990e-1, 3.4629e-1),
}

# IEEE Std 1584-2018 Tables 3, 4, 5: Incident-energy & AFB coefficients (k1..k13) at 600 V, 2700 V, 14300 V
_T345_ENERGY_2018: dict[tuple[int, str], tuple[float, ...]] = {
    (600, "VCB"): (0.753364, 0.566, 1.752636, 0.0, 0.0, -4.783e-9, 1.962e-6, -0.000229, 0.003141, 1.092, 0.0, -1.598, 0.957),
    (600, "VCBB"): (3.068459, 0.26, -0.098107, 0.0, 0.0, -5.767e-9, 2.524e-6, -0.00034, 0.01187, 1.013, -0.06, -1.809, 1.19),
    (600, "HCB"): (4.073745, 0.344, -0.370259, 0.0, 0.0, -5.382e-9, 2.316e-6, -0.000302, 0.0091, 0.9725, 0.0, -2.03, 1.036),
    (600, "VOA"): (0.679294, 0.746, 1.222636, 0.0, 0.0, -4.783e-9, 1.962e-6, -0.000229, 0.003141, 1.092, 0.0, -1.598, 0.997),
    (600, "HOA"): (3.470417, 0.465, -0.261863, 0.0, 0.0, -3.895e-9, 1.641e-6, -0.000197, 0.002615, 1.1, 0.0, -1.99, 1.04),
    (2700, "VCB"): (2.40021, 0.165, 0.354202, -1.557e-12, 4.556e-10, -4.186e-8, 8.346e-7, 5.482e-5, -0.003191, 0.9729, 0.0, -1.569, 0.9778),
    (2700, "VCBB"): (3.870592, 0.185, -0.736618, 0.0, -9.204e-11, 2.901e-8, -3.262e-6, 0.0001569, -0.004003, 0.9825, 0.0, -1.742, 1.09),
    (2700, "HCB"): (3.486391, 0.177, -0.193101, 0.0, 0.0, 4.859e-10, -1.814e-7, -9.128e-6, -0.0007, 0.9881, 0.027, -1.723, 1.055),
    (2700, "VOA"): (3.880724, 0.105, -1.906033, -1.557e-12, 4.556e-10, -4.186e-8, 8.346e-7, 5.482e-5, -0.003191, 0.9729, 0.0, -1.515, 1.115),
    (2700, "HOA"): (3.616266, 0.149, -0.761561, 0.0, 0.0, 7.859e-10, -1.914e-7, -9.128e-6, -0.0007, 0.9981, 0.0, -1.639, 1.078),
    (14300, "VCB"): (3.825917, 0.11, -0.999749, -1.557e-12, 4.556e-10, -4.186e-8, 8.346e-7, 5.482e-5, -0.003191, 0.9729, 0.0, -1.568, 0.99),
    (14300, "VCBB"): (3.644309, 0.215, -0.585522, 0.0, -9.204e-11, 2.901e-8, -3.262e-6, 0.0001569, -0.004003, 0.9825, 0.0, -1.677, 1.06),
    (14300, "HCB"): (3.044516, 0.125, 0.245106, 0.0, -5.043e-11, 2.233e-8, -3.046e-6, 0.000116, -0.001145, 0.9839, 0.0, -1.655, 1.084),
    (14300, "VOA"): (3.405454, 0.12, -0.93245, -1.557e-12, 4.556e-10, -4.186e-8, 8.346e-7, 5.482e-5, -0.003191, 0.9729, 0.0, -1.534, 0.979),
    (14300, "HOA"): (2.04049, 0.177, 1.005092, 0.0, 0.0, 7.859e-10, -1.914e-7, -9.128e-6, -0.0007, 0.9981, -0.05, -1.633, 1.151),
}

# IEEE Std 1584-2018 Table 6 & Table 7: Enclosure size correction factor CF
_T6_AB_2018: dict[str, tuple[float, float]] = {"VCB": (4.0, 20.0), "VCBB": (10.0, 24.0), "HCB": (10.0, 22.0)}
_T7_CF_2018: dict[tuple[str, str], tuple[float, float, float]] = {
    ("typical", "VCB"): (-0.000302, 0.03441, 0.4325),
    ("typical", "VCBB"): (-0.0002976, 0.032, 0.479),
    ("typical", "HCB"): (-0.0001923, 0.01935, 0.6899),
    ("shallow", "VCB"): (0.002222, -0.02556, 0.6222),
    ("shallow", "VCBB"): (-0.002778, 0.1194, -0.2778),
    ("shallow", "HCB"): (-0.0005556, 0.03722, 0.4778),
}


def _enclosure_cf_2018(ec: str, v_kv: float, h_mm: float | None, w_mm: float | None, d_mm: float | None) -> float:
    if ec in ("VOA", "HOA") or h_mm is None or w_mm is None:
        return 1.0
    is_shallow = (v_kv <= 0.600) and (h_mm < 508.0) and (w_mm < 508.0) and (d_mm is not None and d_mm <= 203.2)
    if is_shallow:
        ees = 0.5 * (h_mm + w_mm) / 25.4
        b1, b2, b3 = _T7_CF_2018[("shallow", ec)]
        return 1.0 / max(b1 * (ees ** 2) + b2 * ees + b3, 1e-6)

    a_c, b_c = _T6_AB_2018[ec]

    def _equiv_dim_in(dim_mm: float, apply_ab: bool) -> float:
        if dim_mm < 508.0:
            return 20.0
        if dim_mm <= 660.4:
            return dim_mm / 25.4
        clamped = min(dim_mm, 1244.6)
        if not apply_ab:
            return clamped / 25.4
        return (660.4 + (clamped - 660.4) * ((v_kv + a_c) / b_c)) / 25.4

    w1 = _equiv_dim_in(w_mm, True)
    h1 = _equiv_dim_in(h_mm, ec != "VCB")
    ees = max(20.0, 0.5 * (w1 + h1))
    b1, b2, b3 = _T7_CF_2018[("typical", ec)]
    return max(0.1, b1 * (ees ** 2) + b2 * ees + b3)


def _iarc_anchor_2018(anchor_v: int, ec: str, i_bf: float, g_mm: float) -> float:
    k1, k2, k3, k4, k5, k6, k7, k8, k9, k10 = _T1_IARC_2018[(anchor_v, ec)]
    poly = (
        k4 * (i_bf ** 6) + k5 * (i_bf ** 5) + k6 * (i_bf ** 4)
        + k7 * (i_bf ** 3) + k8 * (i_bf ** 2) + k9 * i_bf + k10
    )
    return (10.0 ** (k1 + k2 * math.log10(i_bf) + k3 * math.log10(g_mm))) * poly


def _interp_mv_2018(v_kv: float, y600: float, y2700: float, y14300: float) -> float:
    y1 = ((y2700 - y600) / 2.1) * (v_kv - 2.7) + y2700
    y2 = ((y14300 - y2700) / 11.6) * (v_kv - 14.3) + y14300
    if v_kv <= 2.7:
        return (y1 * (2.7 - v_kv) / 2.1) + (y2 * (v_kv - 0.6) / 2.1)
    return y2


def _energy_afb_anchor_2018(
    anchor_v: int,
    ec: str,
    i_bf: float,
    i_arc_anchor: float,
    i_arc_actual: float,
    g_mm: float,
    d_mm: float,
    t_s: float,
    cf_2018: float,
    eb_j_cm2: float,
) -> tuple[float, float]:
    k1, k2, k3, k4, k5, k6, k7, k8, k9, k10, k11, k12, k13 = _T345_ENERGY_2018[(anchor_v, ec)]
    denom = (
        k4 * (i_bf ** 7) + k5 * (i_bf ** 6) + k6 * (i_bf ** 5)
        + k7 * (i_bf ** 4) + k8 * (i_bf ** 3) + k9 * (i_bf ** 2) + k10 * i_bf
    )
    x_no_d = (
        k1
        + k2 * math.log10(g_mm)
        + (k3 * i_arc_anchor / denom)
        + k11 * math.log10(i_bf)
        + k13 * math.log10(i_arc_actual)
        + math.log10(1.0 / cf_2018)
    )
    t_ms = t_s * 1000.0
    e_j = (12.552 / 50.0) * t_ms * (10.0 ** (x_no_d + k12 * math.log10(d_mm)))
    if e_j <= 0.0 or t_ms <= 0.0:
        return 0.0, 0.0
    afb_mm = d_mm * ((e_j / eb_j_cm2) ** (-1.0 / k12))
    return e_j, afb_mm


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


def _eval_bus(item: dict[str, Any], lbl: str, default_edition: str = "2002") -> dict[str, Any]:
    req = {"id", "voltage_kv", "bolted_fault_ka", "clearing_time_s"}
    opt = {
        "edition", "electrode_config", "enclosure_h_mm", "enclosure_w_mm", "enclosure_d_mm",
        "max_arc_duration_s", "clearing_time_min_arc_s",
        "equipment_type", "grounding", "gap_mm", "working_distance_in", "working_distance_mm",
        "clearing_time_85pct_s", "enclosure_cf_override", "boundary_threshold_cal_cm2",
        "max_incident_energy_cal_cm2", "evidence",
    }
    check_keys(item, req, req | opt, lbl)
    bid = text(item["id"], f"{lbl}.id")
    edition = text(item.get("edition", default_edition), f"{lbl}.edition")
    if edition not in ("2002", "2018"):
        raise InputError(f"{lbl}.edition must be '2002' or '2018'")
    V_kv = number(item["voltage_kv"], f"{lbl}.voltage_kv")
    I_bf = number(item["bolted_fault_ka"], f"{lbl}.bolted_fault_ka")
    t_cap = number(item["max_arc_duration_s"], f"{lbl}.max_arc_duration_s") if "max_arc_duration_s" in item else None
    t_100 = number(item["clearing_time_s"], f"{lbl}.clearing_time_s")
    if t_cap is not None:
        t_100 = min(t_100, t_cap)
    if "clearing_time_min_arc_s" in item:
        t_85 = number(item["clearing_time_min_arc_s"], f"{lbl}.clearing_time_min_arc_s")
    elif "clearing_time_85pct_s" in item:
        t_85 = number(item["clearing_time_85pct_s"], f"{lbl}.clearing_time_85pct_s")
    else:
        t_85 = t_100
    if t_cap is not None:
        t_85 = min(t_85, t_cap)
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

    # IEEE 1584empirical model (0.208 kV to 15 kV)
    band = "lv" if V_kv <= 1.0 else ("mv5" if V_kv <= 5.0 else "mv15")
    def_g, def_d, x_exp = _DEFAULT_PARAMS[(band, eq)]
    G_mm = number(item.get("gap_mm", def_g), f"{lbl}.gap_mm")
    if "working_distance_mm" in item:
        D_mm = number(item["working_distance_mm"], f"{lbl}.working_distance_mm")
    elif "working_distance_in" in item:
        D_mm = number(item["working_distance_in"], f"{lbl}.working_distance_in") * 25.4
    else:
        D_mm = def_d

    if edition == "2018":
        def_ec = "VOA" if eq == "open_air" else "VCB"
        ec = text(item.get("electrode_config", def_ec), f"{lbl}.electrode_config").upper()
        if ec not in ("VCB", "VCBB", "HCB", "VOA", "HOA"):
            raise InputError(f"{lbl}.electrode_config must be VCB, VCBB, HCB, VOA or HOA")
        h_mm = number(item["enclosure_h_mm"], f"{lbl}.enclosure_h_mm") if "enclosure_h_mm" in item else None
        w_mm = number(item["enclosure_w_mm"], f"{lbl}.enclosure_w_mm") if "enclosure_w_mm" in item else None
        d_enc_mm = number(item["enclosure_d_mm"], f"{lbl}.enclosure_d_mm") if "enclosure_d_mm" in item else None
        cf_2018 = (
            number(item["enclosure_cf_override"], f"{lbl}.enclosure_cf_override")
            if "enclosure_cf_override" in item
            else _enclosure_cf_2018(ec, V_kv, h_mm, w_mm, d_enc_mm)
        )
        ia_600 = _iarc_anchor_2018(600, ec, I_bf, G_mm)
        ia_2700 = _iarc_anchor_2018(2700, ec, I_bf, G_mm)
        ia_14300 = _iarc_anchor_2018(14300, ec, I_bf, G_mm)
        if V_kv <= 0.600:
            rad = ((0.600 / V_kv) ** 2) * ((1.0 / (ia_600 ** 2)) - ((0.36 - (V_kv ** 2)) / (0.36 * (I_bf ** 2))))
            I_a100 = 1.0 / math.sqrt(max(rad, 1e-12))
        else:
            I_a100 = _interp_mv_2018(V_kv, ia_600, ia_2700, ia_14300)

        vc1, vc2, vc3, vc4, vc5, vc6, vc7 = _T2_VARCF_2018[ec]
        var_cf = (
            vc1 * (V_kv ** 6) + vc2 * (V_kv ** 5) + vc3 * (V_kv ** 4)
            + vc4 * (V_kv ** 3) + vc5 * (V_kv ** 2) + vc6 * V_kv + vc7
        )
        I_amin = I_a100 * (1.0 - 0.5 * var_cf)
        eb_j = eb_cal * 4.184

        def _eval_2018_case(ia_case: float, ia600_case: float, ia2700_case: float, ia14300_case: float, t_s: float) -> tuple[float, float]:
            if V_kv <= 0.600:
                ej, afb = _energy_afb_anchor_2018(600, ec, I_bf, ia_600, ia_case, G_mm, D_mm, t_s, cf_2018, eb_j)
                return ej / 4.184, afb
            e600, afb600 = _energy_afb_anchor_2018(600, ec, I_bf, ia600_case, ia600_case, G_mm, D_mm, t_s, cf_2018, eb_j)
            e2700, afb2700 = _energy_afb_anchor_2018(2700, ec, I_bf, ia2700_case, ia2700_case, G_mm, D_mm, t_s, cf_2018, eb_j)
            e14300, afb14300 = _energy_afb_anchor_2018(14300, ec, I_bf, ia14300_case, ia14300_case, G_mm, D_mm, t_s, cf_2018, eb_j)
            ej = _interp_mv_2018(V_kv, e600, e2700, e14300)
            afb = _interp_mv_2018(V_kv, afb600, afb2700, afb14300)
            return ej / 4.184, afb

        red_fac = 1.0 - 0.5 * var_cf
        e_100, afb_100 = _eval_2018_case(I_a100, ia_600, ia_2700, ia_14300, t_100)
        e_min, afb_min = _eval_2018_case(I_amin, ia_600 * red_fac, ia_2700 * red_fac, ia_14300 * red_fac, t_85)
        if e_min > e_100:
            e_gov, afb_gov, gov_case = e_min, afb_min, "reduced_min_arcing_current"
        else:
            e_gov, afb_gov, gov_case = e_100, afb_100, "100pct_arcing_current"
        ppe, min_rating = _ppe_category(e_gov)
        out_2018: dict[str, Any] = {
            "id": bid,
            "method": "IEEE_1584_2018_empirical",
            "electrode_config": ec,
            "enclosure_cf": round(cf_2018, 4),
            "voltage_kv": V_kv,
            "equipment_type": eq,
            "gap_mm": G_mm,
            "working_distance_in": round(D_mm / 25.4, 2),
            "bolted_fault_ka": I_bf,
            "arcing_current_100pct_ka": round(I_a100, 3),
            "arcing_current_85pct_ka": round(I_amin, 3),
            "arcing_current_min_ka": round(I_amin, 3),
            "var_cf": round(var_cf, 4),
            "incident_energy_100pct_cal_cm2": round(e_100, 3),
            "incident_energy_85pct_cal_cm2": round(e_min, 3),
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
            out_2018["max_incident_energy_cal_cm2"] = lim
            out_2018["status"] = "pass" if e_gov <= lim else "fail"
        return out_2018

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
    """Calculate bus-by-bus arc-flash arcing current (100% & reduced), incident energy, boundary & NFPA 70E PPE."""
    data = mapping(data, "input")
    req = {"evidence", "buses"}
    opt = {"study_id", "edition"}
    check_keys(data, req, req | opt, "input")
    def_ed = text(data.get("edition", "2002"), "edition")
    if def_ed not in ("2002", "2018"):
        raise InputError("edition must be '2002' or '2018'")
    buses_raw = sequence(data["buses"], "buses")
    if not buses_raw:
        raise InputError("buses must not be empty")
    results = [_eval_bus(mapping(raw, f"buses[{i}]"), f"buses[{i}]", def_ed) for i, raw in enumerate(buses_raw)]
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
