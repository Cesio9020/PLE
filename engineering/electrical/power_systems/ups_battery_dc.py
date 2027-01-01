"""General IEEE 485/1184 UPS battery string & DC feeder sizing plus UPS/DRUPS efficiency & TCO comparison."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _battery_dc_sizing(spec: dict[str, Any]) -> dict[str, Any]:
    """IEEE 485 / 1184 VRLA or Li-ion UPS/substation battery sizing (constant or multi-step), charger & DC feeder."""
    req = {"v_eod_string_v"}
    opt = {
        "it_load_kw", "inverter_efficiency", "runtime_min",
        "duty_cycle_steps", "nominal_dc_v",
        "chemistry", "aging_factor", "temp_factor", "design_margin",
        "cells_per_string", "watts_per_cell", "string_kw_rating", "string_ah_rating",
        "redundant_strings", "v_inv_min_v",
        "charger_recharge_hours", "continuous_dc_load_amps", "recharge_loss_factor",
        "overcharge_amps_per_string",
        "dc_feeder", "evidence",
    }
    check_keys(spec, req, req | opt, "battery_dc_sizing")
    v_eod = number(spec["v_eod_string_v"], "battery_dc_sizing.v_eod_string_v")
    v_nom = number(spec.get("nominal_dc_v", v_eod * 1.12), "battery_dc_sizing.nominal_dc_v")
    chem = text(spec.get("chemistry", "vrla"), "battery_dc_sizing.chemistry").lower()
    ka = number(spec.get("aging_factor", 1.25 if chem == "vrla" else 1.15), "battery_dc_sizing.aging_factor")
    kt = number(spec.get("temp_factor", 1.0), "battery_dc_sizing.temp_factor")
    kd = number(spec.get("design_margin", 1.0), "battery_dc_sizing.design_margin")
    n_red = spec.get("redundant_strings", 0)
    if isinstance(n_red, bool) or not isinstance(n_red, int) or n_red < 0:
        raise InputError("redundant_strings must be a non-negative integer")
    eta = number(spec.get("inverter_efficiency", 1.0), "battery_dc_sizing.inverter_efficiency")
    if eta > 1.0:
        raise InputError("battery_dc_sizing.inverter_efficiency must be <= 1.0 (e.g. 0.96)")

    duty_out: dict[str, Any] | None = None
    discharged_ah = 0.0
    if "duty_cycle_steps" in spec:
        raw_steps = sequence(spec["duty_cycle_steps"], "battery_dc_sizing.duty_cycle_steps")
        if not raw_steps:
            raise InputError("duty_cycle_steps must not be empty")
        steps: list[dict[str, Any]] = []
        for idx, raw in enumerate(raw_steps):
            slbl = f"duty_cycle_steps[{idx}]"
            s_item = mapping(raw, slbl)
            check_keys(
                s_item, {"duration_min"},
                {"id", "duration_min", "load_amps", "load_kw", "kt_capacity_factor"},
                slbl,
            )
            dur = number(s_item["duration_min"], f"{slbl}.duration_min")
            if "load_amps" in s_item:
                amps = number(s_item["load_amps"], f"{slbl}.load_amps", allow_zero=True)
                kw_dc = (amps * v_eod) / 1000.0
            elif "load_kw" in s_item:
                kw_dc = number(s_item["load_kw"], f"{slbl}.load_kw", allow_zero=True) / eta
                amps = (kw_dc * 1000.0) / v_eod
            else:
                raise InputError(f"{slbl} requires load_amps or load_kw")
            # Default Kt (Ah per peak Amp) = duration_hr when vendor Kt curve factor is not supplied
            kt_fac = number(s_item.get("kt_capacity_factor", dur / 60.0), f"{slbl}.kt_capacity_factor")
            steps.append({
                "id": text(s_item.get("id", f"P{idx + 1}"), f"{slbl}.id"),
                "duration_min": dur,
                "amps": amps,
                "kw_dc": kw_dc,
                "kt": kt_fac,
            })
        # IEEE 485 §6 section-by-section capacity evaluation
        sec_sizes: list[dict[str, Any]] = []
        max_uncorr_ah = 0.0
        gov_sec = 1
        for s_end in range(len(steps)):
            fs_val = 0.0
            for p_i in range(s_end + 1):
                a_prev = steps[p_i - 1]["amps"] if p_i > 0 else 0.0
                da = steps[p_i]["amps"] - a_prev
                # Remaining time from start of period p_i through end of section s_end
                rem_min = sum(steps[k]["duration_min"] for k in range(p_i, s_end + 1))
                # Use explicit kt on single-step / matching period, else scale proportionally to rem_min/60
                kt_eff = steps[p_i]["kt"] if p_i == s_end else max(steps[p_i]["kt"], rem_min / 60.0)
                fs_val += da * kt_eff
            fs_pos = max(0.0, fs_val)
            if fs_pos > max_uncorr_ah:
                max_uncorr_ah = fs_pos
                gov_sec = s_end + 1
            sec_sizes.append({"section": s_end + 1, "uncorrected_ah": round(fs_pos, 2)})

        rt_min = sum(s["duration_min"] for s in steps)
        discharged_ah = sum(s["amps"] * (s["duration_min"] / 60.0) for s in steps)
        design_ah = max_uncorr_ah * ka * kt * kd
        p_dc_kw = max(s["kw_dc"] for s in steps)
        p_dc_design_kw = p_dc_kw * ka * kt * kd
        energy_kwh = sum(s["kw_dc"] * (s["duration_min"] / 60.0) for s in steps)
        energy_design_kwh = energy_kwh * ka * kt * kd
        duty_out = {
            "step_count": len(steps),
            "discharged_net_ah": round(discharged_ah, 2),
            "max_uncorrected_ieee485_ah": round(max_uncorr_ah, 2),
            "required_design_ah": round(design_ah, 2),
            "governing_section": gov_sec,
            "sections": sec_sizes,
        }
    else:
        if not all(k in spec for k in ("it_load_kw", "inverter_efficiency", "runtime_min")):
            raise InputError("battery_dc_sizing requires (it_load_kw, inverter_efficiency, runtime_min) or duty_cycle_steps")
        p_it = number(spec["it_load_kw"], "battery_dc_sizing.it_load_kw")
        rt_min = number(spec["runtime_min"], "battery_dc_sizing.runtime_min")
        p_dc_kw = p_it / eta
        p_dc_design_kw = p_dc_kw * ka * kt * kd
        energy_kwh = p_dc_kw * (rt_min / 60.0)
        energy_design_kwh = p_dc_design_kw * (rt_min / 60.0)
        discharged_ah = ((p_dc_kw * 1000.0) / v_nom) * (rt_min / 60.0)

    if "string_ah_rating" in spec and duty_out is not None:
        s_ah = number(spec["string_ah_rating"], "battery_dc_sizing.string_ah_rating")
        n_min = max(1, math.ceil(duty_out["required_design_ah"] / s_ah))
        p_str_kw = (s_ah * v_nom) / 1000.0
    elif "string_kw_rating" in spec:
        p_str_kw = number(spec["string_kw_rating"], "battery_dc_sizing.string_kw_rating")
        n_min = max(1, math.ceil(p_dc_design_kw / p_str_kw))
    elif "cells_per_string" in spec and "watts_per_cell" in spec:
        n_cells = number(spec["cells_per_string"], "battery_dc_sizing.cells_per_string")
        wpc = number(spec["watts_per_cell"], "battery_dc_sizing.watts_per_cell")
        p_str_kw = (n_cells * wpc) / 1000.0
        n_min = max(1, math.ceil(p_dc_design_kw / p_str_kw))
    else:
        raise InputError("battery_dc_sizing requires string_kw_rating, string_ah_rating (with duty_cycle_steps), or cells_per_string+watts_per_cell")

    n_total = n_min + n_red
    i_eod_total = (p_dc_kw * 1000.0) / v_eod
    i_eod_per_str_n = i_eod_total / n_min
    i_eod_per_str_all = i_eod_total / n_total

    out: dict[str, Any] = {
        "chemistry": chem,
        "runtime_min": round(rt_min, 2),
        "P_dc_nominal_kw": round(p_dc_kw, 2),
        "P_dc_design_kw": round(p_dc_design_kw, 2),
        "net_energy_kwh": round(energy_kwh, 2),
        "design_energy_kwh": round(energy_design_kwh, 2),
        "single_string_kw": round(p_str_kw, 2),
        "min_strings_N": n_min,
        "total_strings_with_redundancy": n_total,
        "installed_capacity_kw": round(n_total * p_str_kw, 2),
        "I_eod_total_amps": round(i_eod_total, 1),
        "I_eod_per_string_N_amps": round(i_eod_per_str_n, 1),
        "I_eod_per_string_all_amps": round(i_eod_per_str_all, 1),
    }
    if duty_out is not None:
        out["ieee485_duty_cycle"] = duty_out
    if "charger_recharge_hours" in spec:
        t_rech = number(spec["charger_recharge_hours"], "battery_dc_sizing.charger_recharge_hours")
        i_cont = number(spec.get("continuous_dc_load_amps", 0.0), "battery_dc_sizing.continuous_dc_load_amps", allow_zero=True)
        f_loss = number(spec.get("recharge_loss_factor", 1.10 if chem == "vrla" else 1.03), "battery_dc_sizing.recharge_loss_factor")
        # Scale discharged Ah across all installed strings if redundant strings were added
        ah_bank = discharged_ah * (n_total / n_min)
        i_chg = (f_loss * ah_bank / t_rech) + i_cont
        out["charger_sizing"] = {
            "recharge_hours": t_rech,
            "bank_discharged_ah": round(ah_bank, 2),
            "continuous_dc_load_amps": i_cont,
            "required_charger_output_amps": round(i_chg, 2),
            "required_charger_kw": round((i_chg * v_nom) / 1000.0, 2),
        }
    if "overcharge_amps_per_string" in spec:
        i_oc = number(spec["overcharge_amps_per_string"], "battery_dc_sizing.overcharge_amps_per_string", allow_zero=True)
        n_cells_h2 = number(spec.get("cells_per_string", round(v_nom / 2.0)), "battery_dc_sizing.cells_per_string")
        # IEEE 485 / NFPA 855 electrolysis constant: ~0.000267 scfm H2 per cell per overcharge amp
        q_h2_cfm = 0.000267 * n_cells_h2 * n_total * i_oc
        out["hydrogen_evolution_cfm"] = round(q_h2_cfm, 5)

    if "dc_feeder" in spec:
        f = mapping(spec["dc_feeder"], "battery_dc_sizing.dc_feeder")
        check_keys(
            f, {"one_way_length_ft", "resistance_ohm_per_kft"},
            {"one_way_length_ft", "resistance_ohm_per_kft", "parallel_sets", "current_amps",
             "conductor_ampacity_amps", "max_vdrop_pct", "v_inv_min_v"},
            "dc_feeder",
        )
        L_ft = number(f["one_way_length_ft"], "dc_feeder.one_way_length_ft")
        r_kft = number(f["resistance_ohm_per_kft"], "dc_feeder.resistance_ohm_per_kft")
        n_par = number(f.get("parallel_sets", 1.0), "dc_feeder.parallel_sets")
        I_fdr = number(f.get("current_amps", i_eod_total), "dc_feeder.current_amps")
        # 2-way DC voltage drop = 2 * I * R_total
        r_tot = (r_kft * L_ft / 1000.0) / n_par
        v_drop = 2.0 * I_fdr * r_tot
        v_drop_pct = 100.0 * v_drop / v_eod
        v_deliv = v_eod - v_drop
        v_min = number(f.get("v_inv_min_v", spec.get("v_inv_min_v", 0.0)), "dc_feeder.v_inv_min_v", allow_zero=True)
        max_vd_pct = number(f.get("max_vdrop_pct", 2.0), "dc_feeder.max_vdrop_pct")

        f_out: dict[str, Any] = {
            "I_design_amps": round(I_fdr, 1),
            "v_drop_volts": round(v_drop, 3),
            "v_drop_pct": round(v_drop_pct, 3),
            "v_delivered_at_eod_v": round(v_deliv, 2),
            "vdrop_status": "pass" if v_drop_pct <= max_vd_pct else "fail",
            "inverter_cutoff_status": "pass" if v_deliv >= v_min else "fail",
        }
        if "conductor_ampacity_amps" in f:
            amp = number(f["conductor_ampacity_amps"], "dc_feeder.conductor_ampacity_amps") * n_par
            f_out["total_ampacity_amps"] = round(amp, 1)
            f_out["ampacity_status"] = "pass" if amp >= I_fdr else "fail"
        out["dc_feeder"] = f_out
    return out


def _ups_tco_comparison(spec: dict[str, Any]) -> dict[str, Any]:
    """Part-load efficiency, heat rejection & multi-year NPV TCO across static UPS / Li-ion / DRUPS options."""
    req = {"it_load_kw", "study_years", "discount_rate", "electricity_usd_per_kwh", "options"}
    opt = {"cooling_overhead_factor", "footprint_usd_per_sqft", "hours_per_year", "evidence"}
    check_keys(spec, req, req | opt, "ups_tco_comparison")
    p_it = number(spec["it_load_kw"], "ups_tco_comparison.it_load_kw")
    years = spec["study_years"]
    if isinstance(years, bool) or not isinstance(years, int) or years < 1:
        raise InputError("study_years must be a positive integer")
    disc = number(spec["discount_rate"], "ups_tco_comparison.discount_rate", allow_zero=True)
    elec = number(spec["electricity_usd_per_kwh"], "ups_tco_comparison.electricity_usd_per_kwh", allow_zero=True)
    cool_fac = number(spec.get("cooling_overhead_factor", 1.15), "ups_tco_comparison.cooling_overhead_factor")
    sqft_cost = number(spec.get("footprint_usd_per_sqft", 0.0), "ups_tco_comparison.footprint_usd_per_sqft", allow_zero=True)
    hrs = number(spec.get("hours_per_year", 8760.0), "ups_tco_comparison.hours_per_year")

    rows: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(spec["options"], "ups_tco_comparison.options")):
        lbl = f"options[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "capex_usd", "annual_om_usd"},
            {"id", "capex_usd", "annual_om_usd", "operating_efficiency", "load_fraction",
             "efficiency_curve", "footprint_sqft", "spares_capex_usd", "replacements"},
            lbl,
        )
        oid = text(item["id"], f"{lbl}.id")
        capex = number(item["capex_usd"], f"{lbl}.capex_usd", allow_zero=True)
        spares = number(item.get("spares_capex_usd", 0.0), f"{lbl}.spares_capex_usd", allow_zero=True)
        fp = number(item.get("footprint_sqft", 0.0), f"{lbl}.footprint_sqft", allow_zero=True)
        ann_om = number(item["annual_om_usd"], f"{lbl}.annual_om_usd", allow_zero=True)

        if "efficiency_curve" in item:
            pts = sorted(
                (number(mapping(p, f"{lbl}.eff")["load_pct"], "load_pct"),
                 number(mapping(p, f"{lbl}.eff")["efficiency"], "efficiency"))
                for p in sequence(item["efficiency_curve"], f"{lbl}.efficiency_curve")
            )
            lf_pct = number(item.get("load_fraction", 0.5), f"{lbl}.load_fraction") * 100.0
            eta = float(np.interp(lf_pct, [p[0] for p in pts], [p[1] for p in pts]))
        elif "operating_efficiency" in item:
            eta = number(item["operating_efficiency"], f"{lbl}.operating_efficiency")
        else:
            raise InputError(f"{lbl} requires operating_efficiency or efficiency_curve")
        if eta <= 0.0 or eta > 1.0:
            raise InputError(f"{lbl} efficiency must be in (0, 1]")

        loss_kw = p_it * ((1.0 / eta) - 1.0)
        heat_btuh = loss_kw * 3412.142
        ann_energy_loss_usd = loss_kw * cool_fac * hrs * elec

        # Present value of annual O&M + energy losses
        pv_om = sum(ann_om / ((1.0 + disc) ** y) for y in range(1, years + 1))
        pv_energy = sum(ann_energy_loss_usd / ((1.0 + disc) ** y) for y in range(1, years + 1))

        pv_repl = 0.0
        if "replacements" in item:
            for r_i, r_raw in enumerate(sequence(item["replacements"], f"{lbl}.replacements")):
                rm = mapping(r_raw, f"{lbl}.replacements[{r_i}]")
                check_keys(rm, {"year", "cost_usd"}, {"year", "cost_usd", "description"}, f"{lbl}.replacements[{r_i}]")
                yr = rm["year"]
                if isinstance(yr, bool) or not isinstance(yr, int) or yr < 1 or yr > years:
                    raise InputError(f"{lbl}.replacements[{r_i}].year must be in 1..{years}")
                pv_repl += number(rm["cost_usd"], f"{lbl}.replacements[{r_i}].cost_usd", allow_zero=True) / ((1.0 + disc) ** yr)

        fp_cost = fp * sqft_cost
        npv_tco = capex + spares + fp_cost + pv_om + pv_energy + pv_repl
        rows.append({
            "id": oid,
            "operating_efficiency": round(eta, 4),
            "continuous_loss_kw": round(loss_kw, 2),
            "heat_rejection_btu_per_hr": round(heat_btuh, 0),
            "annual_energy_loss_usd": round(ann_energy_loss_usd, 0),
            "initial_capex_plus_spares_space_usd": round(capex + spares + fp_cost, 0),
            "pv_om_usd": round(pv_om, 0),
            "pv_energy_loss_usd": round(pv_energy, 0),
            "pv_replacements_usd": round(pv_repl, 0),
            "npv_tco_usd": round(npv_tco, 0),
        })

    if not rows:
        raise InputError("ups_tco_comparison.options must not be empty")
    ranked = sorted(rows, key=lambda r: r["npv_tco_usd"])
    return {
        "study_years": years,
        "lowest_tco_option": ranked[0]["id"],
        "tco_spread_usd": round(ranked[-1]["npv_tco_usd"] - ranked[0]["npv_tco_usd"], 0),
        "options": rows,
    }


def size_ups_battery_and_dc_feeder(data: object) -> dict[str, Any]:
    """Size UPS VRLA/Li-ion battery strings & DC feeders (IEEE 485/1184) and/or compare UPS/DRUPS TCO."""
    data = mapping(data, "input")
    allowed = {"system_id", "evidence", "battery_dc_sizing", "ups_tco_comparison"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "battery_dc_sizing" not in data and "ups_tco_comparison" not in data:
        raise InputError("provide at least one of battery_dc_sizing or ups_tco_comparison")
    return {
        "status": "partial",
        "system_id": text(data.get("system_id", "ups_system"), "system_id"),
        "evidence": text(data["evidence"], "evidence"),
        "battery_dc_sizing": (
            _battery_dc_sizing(mapping(data["battery_dc_sizing"], "battery_dc_sizing"))
            if "battery_dc_sizing" in data else None
        ),
        "ups_tco_comparison": (
            _ups_tco_comparison(mapping(data["ups_tco_comparison"], "ups_tco_comparison"))
            if "ups_tco_comparison" in data else None
        ),
        "limitations": (
            "Applies IEEE 485/1184 constant-power battery string sizing, 2-way DC feeder resistance drop, "
            "and constant-load discounted TCO modeling. DC short-circuit interrupting ratings, battery room "
            "ventilation/NFPA 855 thermal-runaway spacing, recharge current sizing, and tax/depreciation "
            "effects require independent verification."
        ),
    }
