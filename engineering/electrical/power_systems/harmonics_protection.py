"""General IEEE 519 harmonic compliance & filter sizing, IEEE C37.112/IEC relay coordination, 87T & UL 1449 SPD checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

# IEEE 519-2022 Table 2: Maximum odd harmonic current distortion (% of I_L) for 120 V - 69 kV
# Rows: (max_Isc_IL, bin_3_10, bin_11_16, bin_17_22, bin_23_34, bin_35_50, TDD_limit)
_IEEE519_CURR_TABLE: tuple[tuple[float, float, float, float, float, float, float], ...] = (
    (20.0, 4.0, 2.0, 1.5, 0.6, 0.3, 5.0),
    (50.0, 7.0, 3.5, 2.5, 1.0, 0.5, 8.0),
    (100.0, 10.0, 4.5, 4.0, 1.5, 0.7, 12.0),
    (1000.0, 12.0, 5.5, 5.0, 2.0, 1.0, 15.0),
    (math.inf, 15.0, 7.0, 6.0, 2.5, 1.4, 20.0),
)

# IEEE C37.112 & IEC 60255 inverse-time overcurrent curve constants: t = TDS * (A / (M^p - 1) + B)
_TCC_CURVES: dict[str, tuple[float, float, float]] = {
    "ieee_moderately_inverse": (0.0515, 0.1140, 0.02),
    "ieee_very_inverse": (19.61, 0.491, 2.0),
    "ieee_extremely_inverse": (28.2, 0.1217, 2.0),
    "iec_standard_inverse": (0.14, 0.0, 0.02),
    "iec_very_inverse": (13.5, 0.0, 1.0),
    "iec_extremely_inverse": (80.0, 0.0, 2.0),
}


def _ieee519_voltage_limits(v_ll_kv: float) -> tuple[float, float]:
    """IEEE 519-2022 Table 1: (individual_pct, THD_pct)."""
    if v_ll_kv <= 1.0:
        return 5.0, 8.0
    if v_ll_kv <= 69.0:
        return 3.0, 5.0
    if v_ll_kv <= 161.0:
        return 1.5, 2.5
    return 1.0, 1.5


def _ieee519_current_row(isc_il: float) -> tuple[float, float, float, float, float, float]:
    for max_r, b1, b2, b3, b4, b5, tdd in _IEEE519_CURR_TABLE:
        if isc_il < max_r:
            return b1, b2, b3, b4, b5, tdd
    _, b1, b2, b3, b4, b5, tdd = _IEEE519_CURR_TABLE[-1]
    return b1, b2, b3, b4, b5, tdd


def _ieee519_harmonics(spec: dict[str, Any]) -> dict[str, Any]:
    """IEEE 519-2022 PCC voltage/current harmonic audit, transformer K-factor & passive filter sizing."""
    req = {"voltage_ll_kv", "I_sc_amps", "I_L_demand_amps", "harmonics"}
    opt = {"frequency_hz", "fundamental_current_amps", "filter_kvar", "filter_tuning_order", "evidence"}
    check_keys(spec, req, req | opt, "ieee519_harmonics")
    V_kv = number(spec["voltage_ll_kv"], "ieee519_harmonics.voltage_ll_kv")
    V_ln = (V_kv * 1000.0) / math.sqrt(3.0)
    I_sc = number(spec["I_sc_amps"], "ieee519_harmonics.I_sc_amps")
    I_L = number(spec["I_L_demand_amps"], "ieee519_harmonics.I_L_demand_amps")
    I_1 = number(spec.get("fundamental_current_amps", I_L), "ieee519_harmonics.fundamental_current_amps")
    freq = number(spec.get("frequency_hz", 60.0), "ieee519_harmonics.frequency_hz")

    isc_il = I_sc / I_L
    X_sc_ohm = V_ln / I_sc  # fundamental system reactance at PCC (assuming X >> R)
    v_ind_lim, v_thd_lim = _ieee519_voltage_limits(V_kv)
    b1, b2, b3, b4, b5, tdd_lim = _ieee519_current_row(isc_il)

    sum_ih2 = 0.0
    sum_vh2 = 0.0
    sum_k_num = 0.0
    rows: list[dict[str, Any]] = []
    any_curr_fail = False
    any_volt_fail = False

    for idx, raw in enumerate(sequence(spec["harmonics"], "ieee519_harmonics.harmonics")):
        lbl = f"harmonics[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"order"}, {"order", "current_amps", "pct_of_I1", "pct_of_IL"}, lbl)
        h = item["order"]
        if isinstance(h, bool) or not isinstance(h, int) or h < 2:
            raise InputError(f"{lbl}.order must be an integer >= 2")
        if "current_amps" in item:
            ih = number(item["current_amps"], f"{lbl}.current_amps", allow_zero=True)
        elif "pct_of_I1" in item:
            ih = (number(item["pct_of_I1"], f"{lbl}.pct_of_I1", allow_zero=True) / 100.0) * I_1
        elif "pct_of_IL" in item:
            ih = (number(item["pct_of_IL"], f"{lbl}.pct_of_IL", allow_zero=True) / 100.0) * I_L
        else:
            raise InputError(f"{lbl} requires current_amps, pct_of_I1 or pct_of_IL")

        pct_il = 100.0 * ih / I_L
        # Select odd bin limit (even harmonics limited to 25% of odd bin per IEEE 519 Table 2)
        if h < 11:
            odd_lim = b1
        elif h < 17:
            odd_lim = b2
        elif h < 23:
            odd_lim = b3
        elif h < 35:
            odd_lim = b4
        else:
            odd_lim = b5
        c_lim = odd_lim if (h % 2 == 1) else (0.25 * odd_lim)
        c_ok = pct_il <= c_lim
        if not c_ok:
            any_curr_fail = True

        # Induced harmonic bus voltage V_h = I_h * (h * X_sc)
        vh_v = ih * (h * X_sc_ohm)
        vh_pct = 100.0 * vh_v / V_ln
        v_ok = vh_pct <= v_ind_lim
        if not v_ok:
            any_volt_fail = True

        sum_ih2 += ih ** 2
        sum_vh2 += vh_pct ** 2
        sum_k_num += (ih ** 2) * (h ** 2)
        rows.append({
            "order": h, "current_amps": round(ih, 3),
            "pct_of_IL": round(pct_il, 3), "current_limit_pct": round(c_lim, 3),
            "current_status": "pass" if c_ok else "fail",
            "voltage_distortion_pct": round(vh_pct, 3), "voltage_limit_pct": v_ind_lim,
            "voltage_status": "pass" if v_ok else "fail",
        })

    i_rms = math.sqrt(I_1 ** 2 + sum_ih2)
    thd_i_pct = 100.0 * math.sqrt(sum_ih2) / I_1
    tdd_pct = 100.0 * math.sqrt(sum_ih2) / I_L
    thd_v_pct = math.sqrt(sum_vh2)
    k_factor = ((I_1 ** 2) + sum_k_num) / (i_rms ** 2)

    tdd_ok = tdd_pct <= tdd_lim
    v_thd_ok = thd_v_pct <= v_thd_lim

    out: dict[str, Any] = {
        "Isc_over_IL": round(isc_il, 2),
        "X_sc_ohm": round(X_sc_ohm, 5),
        "I_rms_amps": round(i_rms, 2),
        "THD_I_pct": round(thd_i_pct, 3),
        "TDD_pct": round(tdd_pct, 3),
        "TDD_limit_pct": tdd_lim,
        "THD_V_pct": round(thd_v_pct, 3),
        "THD_V_limit_pct": v_thd_lim,
        "transformer_K_factor": round(k_factor, 2),
        "current_compliance_status": "pass" if (tdd_ok and not any_curr_fail) else "fail",
        "voltage_compliance_status": "pass" if (v_thd_ok and not any_volt_fail) else "fail",
        "overall_status": "pass" if (tdd_ok and v_thd_ok and not any_curr_fail and not any_volt_fail) else "fail",
        "harmonics": rows,
    }

    if "filter_kvar" in spec:
        q_kvar = number(spec["filter_kvar"], "ieee519_harmonics.filter_kvar")
        ht = number(spec.get("filter_tuning_order", 4.7), "ieee519_harmonics.filter_tuning_order")
        # Three-phase wye-equivalent C and series reactor L tuned to h_t: Xc = V_ll^2 / Q_3ph, X_L = X_C / h_t^2
        S_sc_mva = math.sqrt(3.0) * V_kv * (I_sc / 1000.0)
        Xc_ohm = ((V_kv * 1000.0) ** 2) / (q_kvar * 1000.0)
        Xl_ohm = Xc_ohm / (ht ** 2)
        w0 = 2.0 * math.pi * freq
        C_uF = 1e6 / (w0 * Xc_ohm)
        L_mH = 1e3 * Xl_ohm / w0
        # Parallel resonance with system reactance X_sc: h_p = sqrt(Xc / (X_sc + X_L))
        hp_res = math.sqrt(Xc_ohm / (X_sc_ohm + Xl_ohm))
        out["passive_filter"] = {
            "filter_kvar": q_kvar, "tuning_order": ht,
            "Xc_ohm": round(Xc_ohm, 4), "Xl_ohm": round(Xl_ohm, 5),
            "C_per_phase_uF": round(C_uF, 2), "L_per_phase_mH": round(L_mH, 4),
            "S_sc_MVA": round(S_sc_mva, 2),
            "parallel_resonance_order": round(hp_res, 2),
            "near_odd_harmonic_warning": any(abs(hp_res - h_odd) < 0.35 for h_odd in (3, 5, 7, 11, 13)),
        }
    return out


def _relay_trip_time(dev: dict[str, Any], fault_amps: float) -> float | None:
    """Compute relay/breaker operating time (s) for a given fault current (51 long-time, 50ST short-time, 50 inst)."""
    # Instantaneous 50 element
    if dev.get("inst_pickup_amps") is not None and fault_amps >= dev["inst_pickup_amps"]:
        return dev["inst_time_s"]
    # Electronic LSIG Short-Time Delay (50ST) element
    if dev.get("short_time_pickup_amps") is not None and fault_amps >= dev["short_time_pickup_amps"]:
        st_d = dev["short_time_delay_s"]
        if dev.get("short_time_i2t"):
            # Standard UL 489 / ANSI C37 I^2t-IN ramp referenced to 8 * I_pickup_51, floored at st_d
            i_ref = 8.0 * dev["pickup_amps"]
            t_st = max(st_d, st_d * ((i_ref / fault_amps) ** 2))
        else:
            t_st = st_d
        return t_st + dev["breaker_clearing_s"]
    # Inverse-time 51 element
    pickup = dev["pickup_amps"]
    if fault_amps <= pickup:
        return None
    M = fault_amps / pickup
    A, B, p = _TCC_CURVES[dev["curve"]]
    t_51 = dev["tds"] * ((A / ((M ** p) - 1.0)) + B) + dev["breaker_clearing_s"]
    return t_51


def _relay_coordination(spec: dict[str, Any]) -> dict[str, Any]:
    """IEEE C37.112 / IEC 50/50ST/51 TCC coordination sweep, CTI check, 87T & IEEE C57.13 CT saturation check."""
    allowed = {"pairs", "transformer_87t", "ct_saturation", "evidence"}
    check_keys(spec, set(), allowed, "relay_coordination")
    if not any(k in spec for k in ("pairs", "transformer_87t", "ct_saturation")):
        raise InputError("relay_coordination requires pairs, transformer_87t and/or ct_saturation")

    out: dict[str, Any] = {}
    if "pairs" in spec:
        pair_results: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["pairs"], "relay_coordination.pairs")):
            lbl = f"pairs[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "upstream", "downstream", "fault_currents_amps"},
                {"id", "upstream", "downstream", "fault_currents_amps", "min_cti_s"},
                lbl,
            )
            min_cti = number(item.get("min_cti_s", 0.30), f"{lbl}.min_cti_s", allow_zero=True)

            def _parse_dev(d_raw: object, d_lbl: str) -> dict[str, Any]:
                dm = mapping(d_raw, d_lbl)
                check_keys(
                    dm, {"pickup_amps", "tds"},
                    {"name", "curve", "pickup_amps", "tds",
                     "short_time_pickup_amps", "short_time_delay_s", "short_time_i2t",
                     "inst_pickup_amps", "inst_time_s", "breaker_clearing_s"},
                    d_lbl,
                )
                curve = text(dm.get("curve", "ieee_very_inverse"), f"{d_lbl}.curve").lower()
                if curve not in _TCC_CURVES:
                    raise InputError(f"{d_lbl}.curve must be one of {sorted(_TCC_CURVES)}")
                st_i2t = dm.get("short_time_i2t", False)
                if not isinstance(st_i2t, bool):
                    raise InputError(f"{d_lbl}.short_time_i2t must be a boolean")
                return {
                    "name": text(dm.get("name", d_lbl), f"{d_lbl}.name"),
                    "curve": curve,
                    "pickup_amps": number(dm["pickup_amps"], f"{d_lbl}.pickup_amps"),
                    "tds": number(dm["tds"], f"{d_lbl}.tds"),
                    "short_time_pickup_amps": number(dm["short_time_pickup_amps"], f"{d_lbl}.short_time_pickup_amps")
                    if dm.get("short_time_pickup_amps") is not None else None,
                    "short_time_delay_s": number(dm.get("short_time_delay_s", 0.20), f"{d_lbl}.short_time_delay_s", allow_zero=True),
                    "short_time_i2t": st_i2t,
                    "inst_pickup_amps": number(dm["inst_pickup_amps"], f"{d_lbl}.inst_pickup_amps") if "inst_pickup_amps" in dm and dm["inst_pickup_amps"] is not None else None,
                    "inst_time_s": number(dm.get("inst_time_s", 0.05), f"{d_lbl}.inst_time_s", allow_zero=True),
                    "breaker_clearing_s": number(dm.get("breaker_clearing_s", 0.0), f"{d_lbl}.breaker_clearing_s", allow_zero=True),
                }

            up = _parse_dev(item["upstream"], f"{lbl}.upstream")
            dn = _parse_dev(item["downstream"], f"{lbl}.downstream")
            points: list[dict[str, Any]] = []
            violations = 0
            min_margin = math.inf
            for fi, f_raw in enumerate(sequence(item["fault_currents_amps"], f"{lbl}.fault_currents_amps")):
                If = number(f_raw, f"{lbl}.fault_currents_amps[{fi}]")
                t_up = _relay_trip_time(up, If)
                t_dn = _relay_trip_time(dn, If)
                if t_dn is None:
                    status = "downstream_no_trip"
                    margin = None
                    violations += 1
                elif t_up is None:
                    status = "pass_upstream_above_pickup"
                    margin = None
                else:
                    margin = t_up - t_dn
                    min_margin = min(min_margin, margin)
                    if margin >= min_cti:
                        status = "pass"
                    else:
                        status = "fail_miscoordination"
                        violations += 1
                points.append({
                    "fault_amps": If,
                    "t_downstream_s": round(t_dn, 4) if t_dn is not None else None,
                    "t_upstream_s": round(t_up, 4) if t_up is not None else None,
                    "cti_margin_s": round(margin, 4) if margin is not None else None,
                    "status": status,
                })
            pair_results.append({
                "id": text(item["id"], f"{lbl}.id"),
                "min_cti_required_s": min_cti,
                "min_observed_cti_s": round(min_margin, 4) if math.isfinite(min_margin) else None,
                "violation_count": violations,
                "status": "pass" if violations == 0 else "fail",
                "points": points,
            })
        out["pairs"] = pair_results

    if "transformer_87t" in spec:
        tx = mapping(spec["transformer_87t"], "relay_coordination.transformer_87t")
        check_keys(
            tx, {"mva_rating", "v_hv_kv", "v_lv_kv", "ct_hv_ratio", "ct_lv_ratio"},
            {"mva_rating", "v_hv_kv", "v_lv_kv", "ct_hv_ratio", "ct_lv_ratio",
             "min_pickup_pu", "slope1_pct", "inrush_multiplier", "second_harmonic_block_pct",
             "tap_changer_range_pct", "ct_error_pct"},
            "transformer_87t",
        )
        mva = number(tx["mva_rating"], "transformer_87t.mva_rating")
        vh = number(tx["v_hv_kv"], "transformer_87t.v_hv_kv")
        vl = number(tx["v_lv_kv"], "transformer_87t.v_lv_kv")
        ct_h = number(tx["ct_hv_ratio"], "transformer_87t.ct_hv_ratio")
        ct_l = number(tx["ct_lv_ratio"], "transformer_87t.ct_lv_ratio")
        fla_h = (mva * 1000.0) / (math.sqrt(3.0) * vh)
        fla_l = (mva * 1000.0) / (math.sqrt(3.0) * vl)
        i_sec_h = fla_h / ct_h
        i_sec_l = fla_l / ct_l
        mismatch_pct = 100.0 * abs(i_sec_h - i_sec_l) / max(i_sec_h, i_sec_l)
        tap_pct = number(tx.get("tap_changer_range_pct", 10.0), "transformer_87t.tap_changer_range_pct", allow_zero=True)
        ct_err_pct = number(tx.get("ct_error_pct", 10.0), "transformer_87t.ct_error_pct", allow_zero=True)
        req_slope1 = tap_pct + ct_err_pct + 5.0  # standard IEEE C37.91 margin
        slope1 = number(tx.get("slope1_pct", 25.0), "transformer_87t.slope1_pct")
        pickup_pu = number(tx.get("min_pickup_pu", 0.30), "transformer_87t.min_pickup_pu")
        inrush_mult = number(tx.get("inrush_multiplier", 8.0), "transformer_87t.inrush_multiplier")
        h2_block = number(tx.get("second_harmonic_block_pct", 15.0), "transformer_87t.second_harmonic_block_pct")
        out["transformer_87t"] = {
            "fla_hv_amps": round(fla_h, 2), "fla_lv_amps": round(fla_l, 2),
            "ct_secondary_hv_amps": round(i_sec_h, 3), "ct_secondary_lv_amps": round(i_sec_l, 3),
            "raw_ct_mismatch_pct": round(mismatch_pct, 2),
            "estimated_inrush_hv_amps": round(fla_h * inrush_mult, 1),
            "min_recommended_slope1_pct": round(req_slope1, 1),
            "configured_slope1_pct": slope1,
            "slope1_status": "pass" if slope1 >= req_slope1 else "fail",
            "pickup_pu": pickup_pu,
            "second_harmonic_block_pct": h2_block,
            "inrush_restraint_ok": 12.0 <= h2_block <= 20.0,
        }
    if "ct_saturation" in spec:
        ct_rows: list[dict[str, Any]] = []
        for c_idx, raw_c in enumerate(sequence(spec["ct_saturation"], "relay_coordination.ct_saturation")):
            clbl = f"ct_saturation[{c_idx}]"
            c_item = mapping(raw_c, clbl)
            check_keys(
                c_item,
                {"id", "ct_primary_amps", "ansi_c_class_v", "ct_winding_r_ohm", "max_fault_primary_amps"},
                {"id", "ct_primary_amps", "ct_secondary_amps", "ansi_c_class_v", "ct_winding_r_ohm",
                 "lead_one_way_ft", "lead_r_ohm_per_1000ft", "lead_loop_factor", "relay_burden_ohm",
                 "max_fault_primary_amps", "system_xr_ratio"},
                clbl,
            )
            ip = number(c_item["ct_primary_amps"], f"{clbl}.ct_primary_amps")
            isec_nom = number(c_item.get("ct_secondary_amps", 5.0), f"{clbl}.ct_secondary_amps")
            vc_rating = number(c_item["ansi_c_class_v"], f"{clbl}.ansi_c_class_v")
            rct = number(c_item["ct_winding_r_ohm"], f"{clbl}.ct_winding_r_ohm", allow_zero=True)
            lft = number(c_item.get("lead_one_way_ft", 0.0), f"{clbl}.lead_one_way_ft", allow_zero=True)
            rkft = number(c_item.get("lead_r_ohm_per_1000ft", 2.57), f"{clbl}.lead_r_ohm_per_1000ft", allow_zero=True)
            loop_fac = number(c_item.get("lead_loop_factor", 2.0), f"{clbl}.lead_loop_factor")
            z_rel = number(c_item.get("relay_burden_ohm", 0.05), f"{clbl}.relay_burden_ohm", allow_zero=True)
            if_pri = number(c_item["max_fault_primary_amps"], f"{clbl}.max_fault_primary_amps")
            xr = number(c_item.get("system_xr_ratio", 0.0), f"{clbl}.system_xr_ratio", allow_zero=True)

            r_leads = loop_fac * lft * rkft / 1000.0
            zb_tot = rct + r_leads + z_rel
            # IEEE C57.13 knee/excitation limit voltage ~ C_class + 20 * I_sec_nom * R_ct
            v_knee_lim = vc_rating + 20.0 * isec_nom * rct
            if_sec = if_pri * (isec_nom / ip)
            v_sec_ac = if_sec * zb_tot
            v_sec_dc = v_sec_ac * (1.0 + xr)
            ct_rows.append({
                "id": text(c_item["id"], f"{clbl}.id"),
                "total_burden_ohm": round(zb_tot, 4),
                "fault_secondary_amps": round(if_sec, 2),
                "ct_saturation_voltage_limit_v": round(v_knee_lim, 2),
                "required_ac_symmetrical_v": round(v_sec_ac, 2),
                "required_dc_offset_transient_v": round(v_sec_dc, 2),
                "ac_saturation_status": "pass" if v_sec_ac <= v_knee_lim else "fail_ac_saturation",
                "dc_transient_saturation_free": v_sec_dc <= v_knee_lim,
            })
        out["ct_saturation"] = ct_rows
    return out


def _spd_cascade(spec: dict[str, Any]) -> dict[str, Any]:
    """UL 1449 / IEEE C62.41 SPD cascade verification (VPR, MCOV, In, SCCR)."""
    req = {"stages"}
    opt = {"evidence"}
    check_keys(spec, req, req | opt, "spd_cascade")
    rows: list[dict[str, Any]] = []
    all_ok = True
    for idx, raw in enumerate(sequence(spec["stages"], "spd_cascade.stages")):
        lbl = f"stages[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "nominal_v_ln", "mcov_v", "vpr_v", "in_ka", "sccr_ka", "available_fault_ka"},
            {"id", "location_type", "nominal_v_ln", "mcov_v", "vpr_v", "in_ka", "sccr_ka",
             "available_fault_ka", "max_vpr_v", "min_in_ka"},
            lbl,
        )
        v_ln = number(item["nominal_v_ln"], f"{lbl}.nominal_v_ln")
        mcov = number(item["mcov_v"], f"{lbl}.mcov_v")
        vpr = number(item["vpr_v"], f"{lbl}.vpr_v")
        in_ka = number(item["in_ka"], f"{lbl}.in_ka")
        sccr = number(item["sccr_ka"], f"{lbl}.sccr_ka")
        isc = number(item["available_fault_ka"], f"{lbl}.available_fault_ka")
        loc = text(item.get("location_type", "type2"), f"{lbl}.location_type").lower()
        min_in = number(item.get("min_in_ka", 20.0 if loc == "type1" else 10.0), f"{lbl}.min_in_ka")
        max_vpr = number(item["max_vpr_v"], f"{lbl}.max_vpr_v") if "max_vpr_v" in item else None

        mcov_ok = mcov >= 1.15 * v_ln
        sccr_ok = sccr >= isc
        in_ok = in_ka >= min_in
        vpr_ok = True if max_vpr is None else (vpr <= max_vpr)
        ok = mcov_ok and sccr_ok and in_ok and vpr_ok
        if not ok:
            all_ok = False
        rows.append({
            "id": text(item["id"], f"{lbl}.id"),
            "location_type": loc,
            "mcov_ratio_to_vln": round(mcov / v_ln, 3),
            "mcov_status": "pass" if mcov_ok else "fail",
            "sccr_status": "pass" if sccr_ok else "fail",
            "in_status": "pass" if in_ok else "fail",
            "vpr_status": "pass" if vpr_ok else "fail",
            "status": "pass" if ok else "fail",
        })
    return {"all_pass": all_ok, "stages": rows}


def check_harmonics_and_protection(data: object) -> dict[str, Any]:
    """Screen IEEE 519 harmonics/filters, IEEE C37.112/IEC relay TCC coordination & 87T, and/or UL 1449 SPD cascades."""
    data = mapping(data, "input")
    allowed = {"study_id", "evidence", "ieee519_harmonics", "relay_coordination", "spd_cascade"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("ieee519_harmonics", "relay_coordination", "spd_cascade")):
        raise InputError("provide at least one of ieee519_harmonics, relay_coordination or spd_cascade")
    return {
        "status": "partial",
        "study_id": text(data.get("study_id", "pq_protection"), "study_id"),
        "evidence": text(data["evidence"], "evidence"),
        "ieee519_harmonics": _ieee519_harmonics(mapping(data["ieee519_harmonics"], "ieee519_harmonics")) if "ieee519_harmonics" in data else None,
        "relay_coordination": _relay_coordination(mapping(data["relay_coordination"], "relay_coordination")) if "relay_coordination" in data else None,
        "spd_cascade": _spd_cascade(mapping(data["spd_cascade"], "spd_cascade")) if "spd_cascade" in data else None,
        "limitations": (
            "Applies IEEE 519-2022 Table 1/2 PCC limits (purely inductive X_sc approximation), IEEE C37.112 / "
            "IEC 60255 inverse-time 50/51 curves, IEEE C37.91 87T mismatch screening, and UL 1449 SPD cascade checks. "
            "Multi-bus harmonic load flow, background utility distortion, molded-case breaker thermal-magnetic "
            "tolerance bands, CT saturation, and surge-lead-length voltage rise require separate verification."
        ),
    }
