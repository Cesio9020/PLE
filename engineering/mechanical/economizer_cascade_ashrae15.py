"""General room pressure-cascade balance, water-side economizer changeover bins & ASHRAE 15/34 refrigerant safety checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

# ASHRAE 34 safety group and RCL (lb / 1000 ft^3)
_ASHRAE34_RCL: dict[str, tuple[str, float]] = {
    "r-134a": ("A1", 13.0),
    "r-513a": ("A1", 20.0),
    "r-1234ze(e)": ("A2L", 1.6),
    "r-1234ze": ("A2L", 1.6),
    "r-1233zd(e)": ("A1", 5.3),
    "r-1233zd": ("A1", 5.3),
    "r-514a": ("B1", 0.097),
    "r-32": ("A2L", 2.2),
    "r-454b": ("A2L", 2.0),
    "r-410a": ("A1", 26.0),
}


def _room_pressure_cascade(spec: dict[str, Any]) -> dict[str, Any]:
    """Multi-zone room pressure-cascade leakage balance (orifice Q = Cd*A*sqrt(2*dP/rho)) & DOAS makeup sizing."""
    req = {"rooms", "paths"}
    opt = {"air_density_kg_m3", "default_Cd", "evidence"}
    check_keys(spec, req, req | opt, "room_pressure_cascade")
    rho = number(spec.get("air_density_kg_m3", 1.20), "room_pressure_cascade.air_density_kg_m3")
    def_cd = number(spec.get("default_Cd", 0.65), "room_pressure_cascade.default_Cd")

    rooms: dict[str, dict[str, Any]] = {"outdoors": {"target_pa": 0.0, "supply_cfm": 0.0, "exhaust_cfm": 0.0, "return_cfm": 0.0}}
    room_order: list[str] = []
    for idx, raw in enumerate(sequence(spec["rooms"], "room_pressure_cascade.rooms")):
        lbl = f"rooms[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"id", "target_pressure_pa"}, {"id", "target_pressure_pa", "supply_cfm", "exhaust_cfm", "return_cfm"}, lbl)
        rid = text(item["id"], f"{lbl}.id")
        room_order.append(rid)
        rooms[rid] = {
            "target_pa": signed_number(item["target_pressure_pa"], f"{lbl}.target_pressure_pa"),
            "supply_cfm": number(item.get("supply_cfm", 0.0), f"{lbl}.supply_cfm", allow_zero=True),
            "exhaust_cfm": number(item.get("exhaust_cfm", 0.0), f"{lbl}.exhaust_cfm", allow_zero=True),
            "return_cfm": number(item.get("return_cfm", 0.0), f"{lbl}.return_cfm", allow_zero=True),
        }

    net_leak_out: dict[str, float] = {r: 0.0 for r in rooms}
    path_rows: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(spec["paths"], "room_pressure_cascade.paths")):
        lbl = f"paths[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"from_room", "to_room", "leakage_area_ft2"}, {"id", "from_room", "to_room", "leakage_area_ft2", "Cd"}, lbl)
        u = text(item["from_room"], f"{lbl}.from_room")
        v = text(item["to_room"], f"{lbl}.to_room")
        if u not in rooms or v not in rooms:
            raise InputError(f"{lbl} references unknown room ({u} -> {v})")
        a_m2 = number(item["leakage_area_ft2"], f"{lbl}.leakage_area_ft2", allow_zero=True) * 0.09290304
        cd = number(item.get("Cd", def_cd), f"{lbl}.Cd")
        dp_pa = rooms[u]["target_pa"] - rooms[v]["target_pa"]
        q_m3_s = math.copysign(cd * a_m2 * math.sqrt((2.0 * abs(dp_pa)) / rho), dp_pa)
        q_cfm = q_m3_s * 2118.88
        net_leak_out[u] += q_cfm
        net_leak_out[v] -= q_cfm
        path_rows.append({
            "id": text(item.get("id", f"{u}_to_{v}"), f"{lbl}.id"),
            "from_room": u, "to_room": v,
            "delta_p_pa": round(dp_pa, 2),
            "transfer_cfm": round(q_cfm, 1),
            "flow_direction": f"{u} -> {v}" if q_cfm >= 0 else f"{v} -> {u}",
        })

    room_rows: list[dict[str, Any]] = []
    for rid in room_order:
        rm = rooms[rid]
        # Steady-state air balance: Supply - (Return + Exhaust) must equal net_leak_out
        req_net_supply = net_leak_out[rid]
        prov_net_supply = rm["supply_cfm"] - rm["return_cfm"] - rm["exhaust_cfm"]
        imbalance = prov_net_supply - req_net_supply
        room_rows.append({
            "id": rid,
            "target_pressure_pa": rm["target_pa"],
            "net_leakage_out_cfm": round(req_net_supply, 1),
            "required_supply_minus_return_exhaust_cfm": round(req_net_supply, 1),
            "provided_net_cfm": round(prov_net_supply, 1),
            "makeup_adjustment_cfm": round(-imbalance, 1),
            "balanced": abs(imbalance) <= max(25.0, 0.05 * abs(req_net_supply)),
        })
    return {
        "total_outdoor_makeup_cfm": round(sum(max(0.0, r["net_leakage_out_cfm"]) for r in room_rows), 1),
        "rooms": room_rows,
        "paths": path_rows,
    }


def _waterside_economizer_bins(spec: dict[str, Any]) -> dict[str, Any]:
    """Water-side economizer (WSE) full / integrated / mechanical-chiller changeover bin analysis."""
    req = {"it_load_kw", "chws_temp_F", "chwr_temp_F", "tower_approach_F", "hx_approach_F", "bins"}
    opt = {"min_cws_temp_F", "chiller_kw_per_ton_design", "chiller_kw_per_ton_integrated", "evidence"}
    check_keys(spec, req, req | opt, "waterside_economizer_bins")
    p_it = number(spec["it_load_kw"], "waterside_economizer_bins.it_load_kw")
    chws = signed_number(spec["chws_temp_F"], "waterside_economizer_bins.chws_temp_F")
    chwr = signed_number(spec["chwr_temp_F"], "waterside_economizer_bins.chwr_temp_F")
    if chwr <= chws:
        raise InputError("chwr_temp_F must exceed chws_temp_F")
    a_ct = number(spec["tower_approach_F"], "waterside_economizer_bins.tower_approach_F", allow_zero=True)
    a_hx = number(spec["hx_approach_F"], "waterside_economizer_bins.hx_approach_F", allow_zero=True)
    min_cws = signed_number(spec.get("min_cws_temp_F", 40.0), "min_cws_temp_F")
    kw_ton_mech = number(spec.get("chiller_kw_per_ton_design", 0.60), "chiller_kw_per_ton_design")
    kw_ton_int = number(spec.get("chiller_kw_per_ton_integrated", 0.45), "chiller_kw_per_ton_integrated")

    tons = p_it / 3.51685
    hrs_full = hrs_int = hrs_mech = 0.0
    free_mwh = mech_mwh = chiller_elec_mwh = 0.0

    for idx, raw in enumerate(sequence(spec["bins"], "waterside_economizer_bins.bins")):
        lbl = f"bins[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"hours", "Twb_F"}, {"hours", "Twb_F"}, lbl)
        h = number(item["hours"], f"{lbl}.hours", allow_zero=True)
        twb = signed_number(item["Twb_F"], f"{lbl}.Twb_F")
        cws = max(min_cws, twb + a_ct)
        t_hx_out = cws + a_hx
        if t_hx_out <= chws:
            hrs_full += h
            free_mwh += (p_it * h) / 1000.0
        elif t_hx_out < chwr:
            hrs_int += h
            f_free = (chwr - t_hx_out) / (chwr - chws)
            free_mwh += (p_it * f_free * h) / 1000.0
            mech_mwh += (p_it * (1.0 - f_free) * h) / 1000.0
            chiller_elec_mwh += (tons * (1.0 - f_free) * kw_ton_int * h) / 1000.0
        else:
            hrs_mech += h
            mech_mwh += (p_it * h) / 1000.0
            chiller_elec_mwh += (tons * kw_ton_mech * h) / 1000.0

    tot_hrs = hrs_full + hrs_int + hrs_mech
    tot_cooling_mwh = free_mwh + mech_mwh
    return {
        "full_econ_max_wb_F": round(chws - a_ct - a_hx, 2),
        "integrated_econ_max_wb_F": round(chwr - a_ct - a_hx, 2),
        "total_hours": round(tot_hrs, 1),
        "full_free_cooling_hours": round(hrs_full, 1),
        "integrated_economizer_hours": round(hrs_int, 1),
        "mechanical_only_hours": round(hrs_mech, 1),
        "free_cooling_thermal_MWh": round(free_mwh, 1),
        "free_cooling_fraction_pct": round(100.0 * free_mwh / tot_cooling_mwh, 2) if tot_cooling_mwh > 0 else 0.0,
        "estimated_chiller_electric_MWh": round(chiller_elec_mwh, 1),
    }


def _ashrae15_refrigerant_safety(spec: dict[str, Any]) -> dict[str, Any]:
    """ASHRAE 15 / 34 refrigerant charge limit (RCL), A2L safety flags & machinery-room emergency exhaust."""
    req = {"refrigerant", "largest_circuit_charge_lb", "room_volume_ft3"}
    opt = {"room_floor_area_ft2", "rcl_lb_per_1000ft3", "safety_group", "provided_emergency_cfm", "evidence"}
    check_keys(spec, req, req | opt, "ashrae15_refrigerant_safety")
    ref_raw = text(spec["refrigerant"], "ashrae15_refrigerant_safety.refrigerant")
    ref_key = ref_raw.lower().replace(" ", "")
    charge_lb = number(spec["largest_circuit_charge_lb"], "largest_circuit_charge_lb")
    vol_ft3 = number(spec["room_volume_ft3"], "room_volume_ft3")

    if "rcl_lb_per_1000ft3" in spec:
        rcl = number(spec["rcl_lb_per_1000ft3"], "rcl_lb_per_1000ft3")
        grp = text(spec.get("safety_group", "custom"), "safety_group").upper()
    elif ref_key in _ASHRAE34_RCL:
        grp, rcl = _ASHRAE34_RCL[ref_key]
    else:
        raise InputError(f"unknown refrigerant {ref_raw!r}; supply rcl_lb_per_1000ft3 explicitly")

    conc_lb_kft3 = charge_lb / (vol_ft3 / 1000.0)
    max_charge_no_mach_room = rcl * (vol_ft3 / 1000.0)
    # ASHRAE 15 Eq. 8-1 emergency machinery room exhaust: Q = 100 * G^0.5 (CFM)
    q_emerg_cfm = 100.0 * math.sqrt(charge_lb)
    is_a2l = grp.endswith("2L") or grp.endswith("2") or grp.endswith("3")

    out: dict[str, Any] = {
        "refrigerant": ref_raw,
        "ashrae34_safety_group": grp,
        "is_flammable_or_A2L": is_a2l,
        "rcl_lb_per_1000ft3": rcl,
        "room_concentration_lb_per_1000ft3": round(conc_lb_kft3, 3),
        "max_charge_within_rcl_lb": round(max_charge_no_mach_room, 1),
        "exceeds_rcl_machinery_room_required": charge_lb > max_charge_no_mach_room,
        "ashrae15_emergency_exhaust_cfm": round(q_emerg_cfm, 1),
        "continuous_leak_detector_required": (charge_lb > max_charge_no_mach_room) or is_a2l,
    }
    if "room_floor_area_ft2" in spec:
        area = number(spec["room_floor_area_ft2"], "room_floor_area_ft2")
        out["normal_ventilation_0p5_cfm_per_ft2"] = round(0.5 * area, 1)
    if "provided_emergency_cfm" in spec:
        q_prov = number(spec["provided_emergency_cfm"], "provided_emergency_cfm", allow_zero=True)
        out["provided_emergency_cfm"] = q_prov
        out["emergency_ventilation_status"] = "pass" if q_prov >= q_emerg_cfm else "fail"
    return out


def analyze_economizer_cascade_and_ashrae15(data: object) -> dict[str, Any]:
    """Screen room pressure-cascade leakage balances, water-side economizer bins & ASHRAE 15/34 refrigerant safety."""
    data = mapping(data, "input")
    allowed = {"facility_id", "evidence", "room_pressure_cascade", "waterside_economizer_bins", "ashrae15_refrigerant_safety"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("room_pressure_cascade", "waterside_economizer_bins", "ashrae15_refrigerant_safety")):
        raise InputError("provide at least one of room_pressure_cascade, waterside_economizer_bins or ashrae15_refrigerant_safety")
    return {
        "status": "partial",
        "facility_id": text(data.get("facility_id", "mechanical_plant"), "facility_id"),
        "evidence": text(data["evidence"], "evidence"),
        "room_pressure_cascade": (
            _room_pressure_cascade(mapping(data["room_pressure_cascade"], "room_pressure_cascade"))
            if "room_pressure_cascade" in data else None
        ),
        "waterside_economizer_bins": (
            _waterside_economizer_bins(mapping(data["waterside_economizer_bins"], "waterside_economizer_bins"))
            if "waterside_economizer_bins" in data else None
        ),
        "ashrae15_refrigerant_safety": (
            _ashrae15_refrigerant_safety(mapping(data["ashrae15_refrigerant_safety"], "ashrae15_refrigerant_safety"))
            if "ashrae15_refrigerant_safety" in data else None
        ),
        "limitations": (
            "Applies orifice room-leakage air balance, steady-state WSE wet-bulb changeover thresholds, and "
            "ASHRAE 15/34 RCL & Eq. 8-1 emergency ventilation formulas. Dynamic door-opening pressure transients, "
            "chiller part-load/lift maps, A2L electrical area classification, and EPA AIM Act reporting require "
            "independent verification."
        ),
    }
