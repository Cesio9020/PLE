"""General high-density AC/DC rack power architecture comparison and power-shelf / BBU ride-through checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

_CU_RHO_OHM_MM2_PER_M = 0.017241  # annealed copper at 20 C (scaled by temp factor)
_CU_DENSITY_KG_PER_M3 = 8960.0


def _dc_architecture_compare(spec: dict[str, Any]) -> dict[str, Any]:
    """Compare AC and DC distribution architectures (54 VDC, ±400 V, 800 VDC, 415 VAC) for current, I^2R loss & copper mass."""
    req = {"rack_power_kw", "architectures"}
    opt = {"run_length_m", "conductor_temp_C", "target_current_density_a_per_mm2", "max_vdrop_pct", "evidence"}
    check_keys(spec, req, req | opt, "dc_architecture_compare")
    p_kw = number(spec["rack_power_kw"], "dc_architecture_compare.rack_power_kw")
    L_m = number(spec.get("run_length_m", 10.0), "dc_architecture_compare.run_length_m")
    t_c = number(spec.get("conductor_temp_C", 75.0), "dc_architecture_compare.conductor_temp_C")
    j_max = number(spec.get("target_current_density_a_per_mm2", 3.0), "dc_architecture_compare.target_current_density_a_per_mm2")
    max_vd_pct = number(spec.get("max_vdrop_pct", 2.0), "dc_architecture_compare.max_vdrop_pct")
    rho_t = _CU_RHO_OHM_MM2_PER_M * (1.0 + 0.00393 * (t_c - 20.0))

    rows: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(spec["architectures"], "dc_architecture_compare.architectures")):
        lbl = f"architectures[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "system_type", "voltage_v"},
            {"id", "system_type", "voltage_v", "power_factor", "stage_efficiencies",
             "conductor_area_mm2", "conductor_count", "run_length_m"},
            lbl,
        )
        aid = text(item["id"], f"{lbl}.id")
        stype = text(item["system_type"], f"{lbl}.system_type").lower()
        if stype not in ("dc_2wire", "dc_bipolar_3wire", "ac_3ph", "ac_1ph"):
            raise InputError(f"{lbl}.system_type must be dc_2wire, dc_bipolar_3wire, ac_3ph or ac_1ph")
        V = number(item["voltage_v"], f"{lbl}.voltage_v")
        pf = number(item.get("power_factor", 1.0 if stype.startswith("dc") else 0.98), f"{lbl}.power_factor")
        run_m = number(item.get("run_length_m", L_m), f"{lbl}.run_length_m")

        eta_chain = 1.0
        if "stage_efficiencies" in item:
            for s_i, e_raw in enumerate(sequence(item["stage_efficiencies"], f"{lbl}.stage_efficiencies")):
                ev = number(e_raw, f"{lbl}.stage_efficiencies[{s_i}]")
                if ev > 1.0:
                    raise InputError(f"{lbl}.stage_efficiencies[{s_i}] must be <= 1.0")
                eta_chain *= ev

        p_in_kw = p_kw / eta_chain
        conv_loss_kw = p_in_kw - p_kw

        if stype in ("dc_2wire", "dc_bipolar_3wire"):
            # For ±400 V bipolar balanced, supply voltage_v = 800 V pole-to-pole (neutral carries 0 balanced current)
            I_line = (p_in_kw * 1000.0) / V
            n_active = 2.0
            n_cond_total = number(item.get("conductor_count", 2.0 if stype == "dc_2wire" else 3.0), f"{lbl}.conductor_count")
            vd_factor = 2.0
        elif stype == "ac_3ph":
            I_line = (p_in_kw * 1000.0) / (math.sqrt(3.0) * V * pf)
            n_active = 3.0
            n_cond_total = number(item.get("conductor_count", 3.0), f"{lbl}.conductor_count")
            vd_factor = math.sqrt(3.0)
        else:
            I_line = (p_in_kw * 1000.0) / (V * pf)
            n_active = 2.0
            n_cond_total = number(item.get("conductor_count", 2.0), f"{lbl}.conductor_count")
            vd_factor = 2.0

        if "conductor_area_mm2" in item:
            area_mm2 = number(item["conductor_area_mm2"], f"{lbl}.conductor_area_mm2")
        else:
            area_amp = I_line / j_max
            area_vd = (vd_factor * I_line * rho_t * run_m) / (V * (max_vd_pct / 100.0))
            area_mm2 = max(area_amp, area_vd)

        r_one_way_ohm = (rho_t * run_m) / area_mm2
        p_i2r_kw = (n_active * (I_line ** 2) * r_one_way_ohm) / 1000.0
        v_drop_v = vd_factor * I_line * r_one_way_ohm
        v_drop_pct = 100.0 * v_drop_v / V
        cu_mass_kg = (n_cond_total * (area_mm2 * 1e-6) * run_m) * _CU_DENSITY_KG_PER_M3

        rows.append({
            "id": aid, "system_type": stype, "voltage_v": V,
            "chain_efficiency": round(eta_chain, 4),
            "line_current_amps": round(I_line, 2),
            "conductor_area_per_pole_mm2": round(area_mm2, 2),
            "copper_mass_kg": round(cu_mass_kg, 2),
            "conversion_loss_kw": round(conv_loss_kw, 3),
            "resistive_loss_kw": round(p_i2r_kw, 3),
            "resistive_loss_pct": round(100.0 * p_i2r_kw / p_in_kw, 3),
            "voltage_drop_v": round(v_drop_v, 3),
            "voltage_drop_pct": round(v_drop_pct, 3),
            "total_loss_kw": round(conv_loss_kw + p_i2r_kw, 3),
        })

    if not rows:
        raise InputError("dc_architecture_compare.architectures must not be empty")
    base = rows[0]
    for r in rows:
        r["copper_ratio_vs_first"] = round(r["copper_mass_kg"] / base["copper_mass_kg"], 4) if base["copper_mass_kg"] > 0 else None
        r["current_ratio_vs_first"] = round(r["line_current_amps"] / base["line_current_amps"], 4) if base["line_current_amps"] > 0 else None

    return {
        "rack_power_kw": p_kw,
        "copper_resistivity_ohm_mm2_m": round(rho_t, 5),
        "lowest_copper_architecture": min(rows, key=lambda r: r["copper_mass_kg"])["id"],
        "lowest_total_loss_architecture": min(rows, key=lambda r: r["total_loss_kw"])["id"],
        "architectures": rows,
    }


def _rack_shelf_and_bbu(spec: dict[str, Any]) -> dict[str, Any]:
    """Verify high-density rack power-shelf N+M capacity, DC busbar ampacity, and BBU hold-up vs transfer time."""
    req = {"rack_load_kw", "bus_voltage_v", "shelf_rated_kw", "installed_shelves"}
    opt = {
        "redundant_shelves", "busbar_ampacity_amps", "busbar_count",
        "bbu_module_usable_wh", "bbu_module_max_kw", "bbu_installed_modules", "bbu_redundant_modules",
        "bbu_efficiency", "bbu_eol_factor", "required_holdup_s", "generator_transfer_time_s",
        "trigger_voltage_v", "bus_normal_voltage_v", "trigger_delay_ms", "evidence",
    }
    check_keys(spec, req, req | opt, "rack_shelf_and_bbu")
    p_rack = number(spec["rack_load_kw"], "rack_shelf_and_bbu.rack_load_kw")
    v_bus = number(spec["bus_voltage_v"], "rack_shelf_and_bbu.bus_voltage_v")
    p_shelf = number(spec["shelf_rated_kw"], "rack_shelf_and_bbu.shelf_rated_kw")
    n_shelves = spec["installed_shelves"]
    n_red = spec.get("redundant_shelves", 1)
    if isinstance(n_shelves, bool) or not isinstance(n_shelves, int) or n_shelves < 1:
        raise InputError("installed_shelves must be a positive integer")
    if isinstance(n_red, bool) or not isinstance(n_red, int) or n_red < 0 or n_red >= n_shelves:
        raise InputError("redundant_shelves must be in 0 .. installed_shelves - 1")

    n_active = n_shelves - n_red
    cap_total = n_shelves * p_shelf
    cap_redundant = n_active * p_shelf
    i_bus_total = (p_rack * 1000.0) / v_bus
    n_bars = number(spec.get("busbar_count", 1.0), "rack_shelf_and_bbu.busbar_count")
    i_per_bar = i_bus_total / n_bars

    out: dict[str, Any] = {
        "rack_load_kw": p_rack,
        "installed_shelf_capacity_kw": round(cap_total, 2),
        "redundant_shelf_capacity_kw": round(cap_redundant, 2),
        "shelf_redundancy_dcr": round(p_rack / cap_redundant, 4),
        "shelf_redundancy_status": "pass" if p_rack <= cap_redundant else "fail",
        "total_bus_current_amps": round(i_bus_total, 1),
        "current_per_busbar_amps": round(i_per_bar, 1),
    }
    if "busbar_ampacity_amps" in spec:
        bar_amp = number(spec["busbar_ampacity_amps"], "rack_shelf_and_bbu.busbar_ampacity_amps")
        out["busbar_ampacity_amps"] = bar_amp
        out["busbar_utilization_pct"] = round(100.0 * i_per_bar / bar_amp, 2)
        out["busbar_status"] = "pass" if i_per_bar <= bar_amp else "fail"

    if "bbu_module_usable_wh" in spec and "bbu_installed_modules" in spec:
        wh_mod = number(spec["bbu_module_usable_wh"], "rack_shelf_and_bbu.bbu_module_usable_wh")
        n_bbu = spec["bbu_installed_modules"]
        n_bbu_red = spec.get("bbu_redundant_modules", 1)
        if isinstance(n_bbu, bool) or not isinstance(n_bbu, int) or n_bbu < 1:
            raise InputError("bbu_installed_modules must be a positive integer")
        if isinstance(n_bbu_red, bool) or not isinstance(n_bbu_red, int) or n_bbu_red < 0 or n_bbu_red >= n_bbu:
            raise InputError("bbu_redundant_modules must be in 0 .. bbu_installed_modules - 1")
        eta_bbu = number(spec.get("bbu_efficiency", 0.96), "rack_shelf_and_bbu.bbu_efficiency")
        eol = number(spec.get("bbu_eol_factor", 0.80), "rack_shelf_and_bbu.bbu_eol_factor")
        n_bbu_act = n_bbu - n_bbu_red
        usable_wh_eol = n_bbu_act * wh_mod * eol * eta_bbu
        holdup_s = (usable_wh_eol / (p_rack * 1000.0)) * 3600.0
        bbu_out: dict[str, Any] = {
            "active_bbu_modules_N": n_bbu_act,
            "eol_usable_energy_wh": round(usable_wh_eol, 1),
            "holdup_time_eol_s": round(holdup_s, 1),
        }
        if "bbu_module_max_kw" in spec:
            p_bbu_cap = n_bbu_act * number(spec["bbu_module_max_kw"], "rack_shelf_and_bbu.bbu_module_max_kw")
            bbu_out["bbu_power_capacity_kw"] = round(p_bbu_cap, 2)
            bbu_out["bbu_power_status"] = "pass" if p_bbu_cap >= p_rack else "fail"
        req_s = number(
            spec.get("required_holdup_s", spec.get("generator_transfer_time_s", 0.0)),
            "rack_shelf_and_bbu.required_holdup_s", allow_zero=True,
        )
        if req_s > 0.0:
            bbu_out["required_holdup_s"] = req_s
            bbu_out["holdup_margin_s"] = round(holdup_s - req_s, 1)
            bbu_out["holdup_status"] = "pass" if holdup_s >= req_s else "fail"
        out["bbu"] = bbu_out
    return out


def analyze_dc_rack_power_and_bbu(data: object) -> dict[str, Any]:
    """Compare high-density AC/DC rack architectures and/or audit rack power-shelf, busbar & BBU hold-up ride-through."""
    data = mapping(data, "input")
    allowed = {"system_id", "evidence", "dc_architecture_compare", "rack_shelf_and_bbu"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "dc_architecture_compare" not in data and "rack_shelf_and_bbu" not in data:
        raise InputError("provide at least one of dc_architecture_compare or rack_shelf_and_bbu")
    return {
        "status": "partial",
        "system_id": text(data.get("system_id", "ai_rack_power"), "system_id"),
        "evidence": text(data["evidence"], "evidence"),
        "dc_architecture_compare": (
            _dc_architecture_compare(mapping(data["dc_architecture_compare"], "dc_architecture_compare"))
            if "dc_architecture_compare" in data else None
        ),
        "rack_shelf_and_bbu": (
            _rack_shelf_and_bbu(mapping(data["rack_shelf_and_bbu"], "rack_shelf_and_bbu"))
            if "rack_shelf_and_bbu" in data else None
        ),
        "limitations": (
            "Applies steady-state DC/AC current, resistive I^2R, copper mass, and constant-power BBU hold-up "
            "equations. Skin/proximity AC impedance, DC fault arc interruption, NEC 706.31 disconnect rules, "
            "busbar contact resistance, and transient GPU slew-rate capacitance require separate verification."
        ),
    }
