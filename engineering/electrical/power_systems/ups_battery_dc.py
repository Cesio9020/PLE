"""General IEEE 485/1184 UPS battery string & DC feeder sizing plus UPS/DRUPS efficiency & TCO comparison."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _battery_dc_sizing(spec: dict[str, Any]) -> dict[str, Any]:
    """IEEE 485 / 1184 VRLA or Li-ion UPS battery string count, EOD DC current & 2-way DC feeder voltage drop."""
    req = {"it_load_kw", "inverter_efficiency", "runtime_min", "v_eod_string_v"}
    opt = {
        "chemistry", "aging_factor", "temp_factor", "design_margin",
        "cells_per_string", "watts_per_cell", "string_kw_rating",
        "redundant_strings", "v_inv_min_v",
        "dc_feeder", "evidence",
    }
    check_keys(spec, req, req | opt, "battery_dc_sizing")
    p_it = number(spec["it_load_kw"], "battery_dc_sizing.it_load_kw")
    eta = number(spec["inverter_efficiency"], "battery_dc_sizing.inverter_efficiency")
    if eta > 1.0:
        raise InputError("battery_dc_sizing.inverter_efficiency must be <= 1.0 (e.g. 0.96)")
    rt_min = number(spec["runtime_min"], "battery_dc_sizing.runtime_min")
    v_eod = number(spec["v_eod_string_v"], "battery_dc_sizing.v_eod_string_v")
    chem = text(spec.get("chemistry", "vrla"), "battery_dc_sizing.chemistry").lower()
    ka = number(spec.get("aging_factor", 1.25 if chem == "vrla" else 1.15), "battery_dc_sizing.aging_factor")
    kt = number(spec.get("temp_factor", 1.0), "battery_dc_sizing.temp_factor")
    kd = number(spec.get("design_margin", 1.0), "battery_dc_sizing.design_margin")
    n_red = spec.get("redundant_strings", 0)
    if isinstance(n_red, bool) or not isinstance(n_red, int) or n_red < 0:
        raise InputError("redundant_strings must be a non-negative integer")

    p_dc_kw = p_it / eta
    p_dc_design_kw = p_dc_kw * ka * kt * kd
    energy_kwh = p_dc_kw * (rt_min / 60.0)
    energy_design_kwh = p_dc_design_kw * (rt_min / 60.0)

    if "string_kw_rating" in spec:
        p_str_kw = number(spec["string_kw_rating"], "battery_dc_sizing.string_kw_rating")
    elif "cells_per_string" in spec and "watts_per_cell" in spec:
        n_cells = number(spec["cells_per_string"], "battery_dc_sizing.cells_per_string")
        wpc = number(spec["watts_per_cell"], "battery_dc_sizing.watts_per_cell")
        p_str_kw = (n_cells * wpc) / 1000.0
    else:
        raise InputError("battery_dc_sizing requires string_kw_rating or both cells_per_string and watts_per_cell")

    n_min = math.ceil(p_dc_design_kw / p_str_kw)
    n_total = n_min + n_red
    i_eod_total = (p_dc_kw * 1000.0) / v_eod
    i_eod_per_str_n = i_eod_total / n_min
    i_eod_per_str_all = i_eod_total / n_total

    out: dict[str, Any] = {
        "chemistry": chem,
        "runtime_min": rt_min,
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
