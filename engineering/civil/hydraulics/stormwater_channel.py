"""General stormwater runoff, level-pool detention/thermal routing, open-channel Manning/riprap & culvert checker."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _runoff(spec: dict[str, Any]) -> dict[str, Any]:
    """Rational method (Q = C*i*A) and/or SCS/NRCS Curve Number runoff depth & volume."""
    allowed = {"method", "C_rational", "intensity_in_per_hr", "area_acres", "CN", "rainfall_P_in", "ia_ratio", "evidence"}
    check_keys(spec, {"area_acres"}, allowed, "runoff")
    area_ac = number(spec["area_acres"], "runoff.area_acres")
    out: dict[str, Any] = {"area_acres": area_ac}
    if "C_rational" in spec and "intensity_in_per_hr" in spec:
        C = number(spec["C_rational"], "runoff.C_rational")
        i_hr = number(spec["intensity_in_per_hr"], "runoff.intensity_in_per_hr", allow_zero=True)
        # 1 ac-in/hr = 1.00833 cfs (standard Rational method uses Q = C * i * A)
        Q_cfs = C * i_hr * area_ac
        out["rational"] = {"C": C, "i_in_per_hr": i_hr, "Q_peak_cfs": round(Q_cfs, 3)}
    if "CN" in spec and "rainfall_P_in" in spec:
        CN = number(spec["CN"], "runoff.CN")
        if CN > 100.0:
            raise InputError("runoff.CN must be <= 100")
        P = number(spec["rainfall_P_in"], "runoff.rainfall_P_in", allow_zero=True)
        ia_r = number(spec.get("ia_ratio", 0.2), "runoff.ia_ratio", allow_zero=True)
        S = (1000.0 / CN) - 10.0
        Ia = ia_r * S
        Q_in = 0.0 if P <= Ia else ((P - Ia) ** 2) / (P - Ia + S)
        vol_acft = (Q_in / 12.0) * area_ac
        vol_ft3 = vol_acft * 43560.0
        out["scs_cn"] = {
            "CN": CN, "S_in": round(S, 4), "Ia_in": round(Ia, 4),
            "runoff_depth_in": round(Q_in, 4),
            "runoff_volume_ac_ft": round(vol_acft, 4),
            "runoff_volume_ft3": round(vol_ft3, 1),
        }
    if "rational" not in out and "scs_cn" not in out:
        raise InputError("runoff requires (C_rational + intensity_in_per_hr) and/or (CN + rainfall_P_in)")
    return out


def _outlet_discharge_cfs(wsel: float, outlets: list[dict[str, Any]]) -> float:
    q_tot = 0.0
    for o in outlets:
        kind = o["type"]
        inv = o["invert_ft"]
        if wsel <= inv:
            continue
        if kind == "orifice":
            area = o["area_ft2"]
            cd = o["Cd"]
            h_eff = wsel - o["center_ft"]
            if h_eff > 0:
                q_tot += cd * area * math.sqrt(2.0 * 32.174 * h_eff)
        elif kind == "weir":
            h = wsel - inv
            q_tot += o["Cw"] * o["length_ft"] * (h ** 1.5)
        elif kind == "v_notch":
            h = wsel - inv
            half_rad = math.radians(0.5 * o["angle_deg"])
            q_tot += o["Cv"] * math.tan(half_rad) * (h ** 2.5)
    return q_tot


def _detention_routing(spec: dict[str, Any]) -> dict[str, Any]:
    """Level-pool (Modified Puls) detention pond routing with multi-stage outlets & optional thermal mixing."""
    req = {"stage_storage", "inflow_hydrograph_cfs", "dt_min"}
    opt = {
        "outlets", "rating_discharge_cfs", "initial_wsel_ft", "top_of_berm_ft",
        "min_freeboard_ft", "max_outflow_cfs", "thermal", "evidence",
    }
    check_keys(spec, req, req | opt, "detention_routing")
    dt_min = number(spec["dt_min"], "detention_routing.dt_min")
    dt_s = dt_min * 60.0

    # Parse stage-storage table
    ss_raw = sequence(spec["stage_storage"], "detention_routing.stage_storage")
    if len(ss_raw) < 2:
        raise InputError("detention_routing.stage_storage needs at least 2 elevation points")
    elevs: list[float] = []
    stors: list[float] = []
    rating_q: list[float] = []
    has_direct_q = False
    for idx, raw in enumerate(ss_raw):
        item = mapping(raw, f"stage_storage[{idx}]")
        check_keys(item, {"elevation_ft"}, {"elevation_ft", "storage_ft3", "storage_ac_ft", "discharge_cfs"}, f"stage_storage[{idx}]")
        el = signed_number(item["elevation_ft"], f"stage_storage[{idx}].elevation_ft")
        if "storage_ft3" in item:
            st = number(item["storage_ft3"], f"stage_storage[{idx}].storage_ft3", allow_zero=True)
        elif "storage_ac_ft" in item:
            st = number(item["storage_ac_ft"], f"stage_storage[{idx}].storage_ac_ft", allow_zero=True) * 43560.0
        else:
            raise InputError(f"stage_storage[{idx}] requires storage_ft3 or storage_ac_ft")
        elevs.append(el)
        stors.append(st)
        if "discharge_cfs" in item:
            has_direct_q = True
            rating_q.append(number(item["discharge_cfs"], f"stage_storage[{idx}].discharge_cfs", allow_zero=True))
    if any(elevs[i + 1] <= elevs[i] for i in range(len(elevs) - 1)):
        raise InputError("stage_storage elevations must be strictly increasing")

    # Parse outlets if provided
    outlets: list[dict[str, Any]] = []
    if "outlets" in spec:
        for idx, raw in enumerate(sequence(spec["outlets"], "detention_routing.outlets")):
            lbl = f"outlets[{idx}]"
            item = mapping(raw, lbl)
            kind = text(item.get("type"), f"{lbl}.type").lower()
            if kind == "orifice":
                check_keys(item, {"type", "invert_ft"}, {"type", "invert_ft", "diameter_in", "area_ft2", "Cd", "count"}, lbl)
                inv = signed_number(item["invert_ft"], f"{lbl}.invert_ft")
                cnt = number(item.get("count", 1.0), f"{lbl}.count")
                if "diameter_in" in item:
                    d_ft = number(item["diameter_in"], f"{lbl}.diameter_in") / 12.0
                    area = cnt * 0.25 * math.pi * (d_ft ** 2)
                    ctr = inv + 0.5 * d_ft
                elif "area_ft2" in item:
                    area = cnt * number(item["area_ft2"], f"{lbl}.area_ft2")
                    ctr = inv + 0.5 * math.sqrt(4.0 * (area / cnt) / math.pi)
                else:
                    raise InputError(f"{lbl} orifice requires diameter_in or area_ft2")
                outlets.append({"type": "orifice", "invert_ft": inv, "center_ft": ctr, "area_ft2": area, "Cd": number(item.get("Cd", 0.62), f"{lbl}.Cd")})
            elif kind == "weir":
                check_keys(item, {"type", "crest_ft", "length_ft"}, {"type", "crest_ft", "length_ft", "Cw"}, lbl)
                outlets.append({
                    "type": "weir",
                    "invert_ft": signed_number(item["crest_ft"], f"{lbl}.crest_ft"),
                    "length_ft": number(item["length_ft"], f"{lbl}.length_ft"),
                    "Cw": number(item.get("Cw", 3.1), f"{lbl}.Cw"),
                })
            elif kind == "v_notch":
                check_keys(item, {"type", "invert_ft"}, {"type", "invert_ft", "angle_deg", "Cv"}, lbl)
                outlets.append({
                    "type": "v_notch",
                    "invert_ft": signed_number(item["invert_ft"], f"{lbl}.invert_ft"),
                    "angle_deg": number(item.get("angle_deg", 90.0), f"{lbl}.angle_deg"),
                    "Cv": number(item.get("Cv", 2.5), f"{lbl}.Cv"),
                })
            else:
                raise InputError(f"{lbl}.type must be orifice, weir or v_notch")
    elif not has_direct_q:
        raise InputError("detention_routing requires outlets or discharge_cfs in stage_storage")

    # Build dense stage-storage-outflow & Modified Puls (2S/dt + O) table
    e_arr = np.linspace(elevs[0], elevs[-1], 401)
    s_arr = np.interp(e_arr, elevs, stors)
    if outlets:
        o_arr = np.array([_outlet_discharge_cfs(float(e), outlets) for e in e_arr])
        if has_direct_q and len(rating_q) == len(elevs):
            o_arr = o_arr + np.interp(e_arr, elevs, rating_q)
    else:
        o_arr = np.interp(e_arr, elevs, rating_q)
    psi_arr = (2.0 * s_arr / dt_s) + o_arr

    inflows = [number(v, "inflow_hydrograph_cfs item", allow_zero=True) for v in sequence(spec["inflow_hydrograph_cfs"], "inflow_hydrograph_cfs")]
    if len(inflows) < 2:
        raise InputError("inflow_hydrograph_cfs must have at least 2 timesteps")

    init_wsel = signed_number(spec.get("initial_wsel_ft", elevs[0]), "detention_routing.initial_wsel_ft")
    s_cur = float(np.interp(init_wsel, e_arr, s_arr))
    o_cur = float(np.interp(init_wsel, e_arr, o_arr))

    wsels = [init_wsel]
    outflows = [o_cur]
    storages = [s_cur]
    overtopped = False
    for i in range(len(inflows) - 1):
        rhs = inflows[i] + inflows[i + 1] + (2.0 * s_cur / dt_s - o_cur)
        if rhs > float(psi_arr[-1]):
            overtopped = True
            rhs = float(psi_arr[-1])
        e_next = float(np.interp(rhs, psi_arr, e_arr))
        s_next = float(np.interp(e_next, e_arr, s_arr))
        o_next = float(np.interp(e_next, e_arr, o_arr))
        wsels.append(e_next)
        storages.append(s_next)
        outflows.append(o_next)
        s_cur, o_cur = s_next, o_next

    q_in_peak = max(inflows)
    q_out_peak = max(outflows)
    max_wsel = max(wsels)
    max_stor = max(storages)
    inflow_vol_ft3 = float(np.trapezoid(inflows, dx=dt_s))
    outflow_vol_ft3 = float(np.trapezoid(outflows, dx=dt_s))

    out: dict[str, Any] = {
        "peak_inflow_cfs": round(q_in_peak, 3),
        "peak_outflow_cfs": round(q_out_peak, 3),
        "attenuation_pct": round(100.0 * (1.0 - q_out_peak / q_in_peak), 2) if q_in_peak > 0 else 0.0,
        "max_wsel_ft": round(max_wsel, 3),
        "max_storage_ft3": round(max_stor, 1),
        "max_storage_ac_ft": round(max_stor / 43560.0, 4),
        "inflow_volume_ft3": round(inflow_vol_ft3, 1),
        "outflow_volume_ft3": round(outflow_vol_ft3, 1),
        "exceeded_stage_table": overtopped,
    }
    if "max_outflow_cfs" in spec:
        q_cap = number(spec["max_outflow_cfs"], "detention_routing.max_outflow_cfs")
        out["max_outflow_cap_cfs"] = q_cap
        out["outflow_status"] = "pass" if (not overtopped and q_out_peak <= q_cap) else "fail"
    if "top_of_berm_ft" in spec:
        berm = signed_number(spec["top_of_berm_ft"], "detention_routing.top_of_berm_ft")
        fb = berm - max_wsel
        out["freeboard_ft"] = round(fb, 3)
        if "min_freeboard_ft" in spec:
            min_fb = number(spec["min_freeboard_ft"], "detention_routing.min_freeboard_ft", allow_zero=True)
            out["freeboard_status"] = "pass" if (not overtopped and fb >= min_fb) else "fail"

    # Optional thermal mixing & surface heat-loss attenuation (e.g. blowdown + stormwater pond)
    if "thermal" in spec:
        th = mapping(spec["thermal"], "detention_routing.thermal")
        check_keys(
            th,
            {"streams", "max_discharge_temp_F"},
            {"streams", "max_discharge_temp_F", "equilibrium_temp_F", "surface_area_ft2", "decay_coeff_ft_per_day", "retention_volume_ft3"},
            "detention_routing.thermal",
        )
        q_sum = 0.0
        qt_sum = 0.0
        for s_idx, s_raw in enumerate(sequence(th["streams"], "thermal.streams")):
            si = mapping(s_raw, f"thermal.streams[{s_idx}]")
            check_keys(si, {"flow_cfs", "temp_F"}, {"id", "flow_cfs", "temp_F"}, f"thermal.streams[{s_idx}]")
            qf = number(si["flow_cfs"], f"thermal.streams[{s_idx}].flow_cfs", allow_zero=True)
            tf = signed_number(si["temp_F"], f"thermal.streams[{s_idx}].temp_F")
            q_sum += qf
            qt_sum += qf * tf
        if q_sum <= 0:
            raise InputError("thermal.streams total flow_cfs must be > 0")
        T_mix = qt_sum / q_sum
        T_out = T_mix
        if "equilibrium_temp_F" in th and "surface_area_ft2" in th:
            Te = signed_number(th["equilibrium_temp_F"], "thermal.equilibrium_temp_F")
            As_ft2 = number(th["surface_area_ft2"], "thermal.surface_area_ft2")
            k_ft_day = number(th.get("decay_coeff_ft_per_day", 1.5), "thermal.decay_coeff_ft_per_day", allow_zero=True)
            q_ft3_day = q_sum * 86400.0
            # Completely-mixed steady cooling: T_out = Te + (T_mix - Te) / (1 + k*As/Q)
            # Plug-flow cooling: T_out = Te + (T_mix - Te) * exp(-k*As/Q)
            ntu = k_ft_day * As_ft2 / q_ft3_day
            T_out_cstr = Te + (T_mix - Te) / (1.0 + ntu)
            T_out_plug = Te + (T_mix - Te) * math.exp(-ntu)
            T_out = T_out_cstr  # conservative (higher temp when T_mix > Te)
        else:
            T_out_cstr = T_mix
            T_out_plug = T_mix
        T_lim = signed_number(th["max_discharge_temp_F"], "thermal.max_discharge_temp_F")
        out["thermal"] = {
            "total_mixed_flow_cfs": round(q_sum, 4),
            "mixed_temp_F": round(T_mix, 2),
            "cooled_temp_cstr_conservative_F": round(T_out_cstr, 2),
            "cooled_temp_plug_flow_F": round(T_out_plug, 2),
            "max_discharge_temp_F": T_lim,
            "status": "pass" if T_out <= T_lim else "fail",
        }
    return out


def _open_channel(spec: dict[str, Any]) -> dict[str, Any]:
    """Manning's open-channel / swale normal depth, velocity, Froude, shear stress & optional riprap D50."""
    req = {"flow_cfs", "slope_ft_per_ft", "manning_n"}
    opt = {
        "bottom_width_ft", "side_slope_z", "channel_depth_ft", "min_freeboard_ft",
        "max_velocity_fps", "max_shear_psf", "riprap_sg", "evidence",
    }
    check_keys(spec, req, req | opt, "open_channel")
    Q = number(spec["flow_cfs"], "open_channel.flow_cfs")
    S = number(spec["slope_ft_per_ft"], "open_channel.slope_ft_per_ft")
    n = number(spec["manning_n"], "open_channel.manning_n")
    b = number(spec.get("bottom_width_ft", 0.0), "open_channel.bottom_width_ft", allow_zero=True)
    z = number(spec.get("side_slope_z", 3.0), "open_channel.side_slope_z", allow_zero=True)
    if b <= 0 and z <= 0:
        raise InputError("open_channel requires bottom_width_ft > 0 or side_slope_z > 0")

    def q_of_y(y: float) -> float:
        A = (b + z * y) * y
        P = b + 2.0 * y * math.sqrt(1.0 + z * z)
        R = A / P
        return (1.486 / n) * A * (R ** (2.0 / 3.0)) * math.sqrt(S)

    lo, hi = 1e-6, 1.0
    while q_of_y(hi) < Q:
        hi *= 2.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if q_of_y(mid) < Q:
            lo = mid
        else:
            hi = mid
    y_n = 0.5 * (lo + hi)
    A = (b + z * y_n) * y_n
    P = b + 2.0 * y_n * math.sqrt(1.0 + z * z)
    T = b + 2.0 * z * y_n
    R = A / P
    D_hyd = A / T
    V = Q / A
    Fr = V / math.sqrt(32.174 * D_hyd)
    tau_psf = 62.4 * R * S

    # Riprap D50 sizing via Isbash (high turbulence, C=0.86) and Shields/HEC-15 shear (F* = 0.047)
    sg = number(spec.get("riprap_sg", 2.65), "open_channel.riprap_sg")
    d50_isbash_ft = (V ** 2) / (2.0 * 32.174 * (sg - 1.0) * (0.86 ** 2))
    d50_shear_ft = tau_psf / (0.047 * (sg - 1.0) * 62.4)
    d50_in = max(d50_isbash_ft, d50_shear_ft) * 12.0

    out: dict[str, Any] = {
        "normal_depth_ft": round(y_n, 4),
        "flow_area_ft2": round(A, 3),
        "hydraulic_radius_ft": round(R, 4),
        "top_width_ft": round(T, 3),
        "velocity_fps": round(V, 3),
        "froude_number": round(Fr, 3),
        "flow_regime": "supercritical" if Fr > 1.0 else "subcritical",
        "bed_shear_stress_psf": round(tau_psf, 3),
        "recommended_riprap_D50_in": round(d50_in, 2),
    }
    if "channel_depth_ft" in spec:
        depth = number(spec["channel_depth_ft"], "open_channel.channel_depth_ft")
        fb = depth - y_n
        out["freeboard_ft"] = round(fb, 3)
        min_fb = number(spec.get("min_freeboard_ft", 0.0), "open_channel.min_freeboard_ft", allow_zero=True)
        out["capacity_status"] = "pass" if fb >= min_fb else "fail"
    if "max_velocity_fps" in spec:
        v_lim = number(spec["max_velocity_fps"], "open_channel.max_velocity_fps")
        out["velocity_status"] = "pass" if V <= v_lim else "fail"
    if "max_shear_psf" in spec:
        t_lim = number(spec["max_shear_psf"], "open_channel.max_shear_psf")
        out["shear_status"] = "pass" if tau_psf <= t_lim else "fail"
    return out


def _culvert(spec: dict[str, Any]) -> dict[str, Any]:
    """FHWA HDS-5 circular culvert inlet- vs outlet-control headwater screening."""
    req = {"flow_cfs", "diameter_in", "length_ft", "slope_ft_per_ft"}
    opt = {"manning_n", "Ke_entrance", "tailwater_ft", "max_headwater_ft", "count", "evidence"}
    check_keys(spec, req, req | opt, "culvert")
    Q_tot = number(spec["flow_cfs"], "culvert.flow_cfs")
    cnt = number(spec.get("count", 1.0), "culvert.count")
    Q = Q_tot / cnt
    D_ft = number(spec["diameter_in"], "culvert.diameter_in") / 12.0
    L = number(spec["length_ft"], "culvert.length_ft")
    S = number(spec["slope_ft_per_ft"], "culvert.slope_ft_per_ft", allow_zero=True)
    n = number(spec.get("manning_n", 0.013), "culvert.manning_n")
    Ke = number(spec.get("Ke_entrance", 0.5), "culvert.Ke_entrance", allow_zero=True)
    TW = number(spec.get("tailwater_ft", 0.0), "culvert.tailwater_ft", allow_zero=True)

    A = 0.25 * math.pi * (D_ft ** 2)
    R_full = D_ft / 4.0
    V_full = Q / A
    hv = (V_full ** 2) / (2.0 * 32.174)

    # Inlet control submerged orifice approximation (Cd = 0.62 for square-edge headwall, 0.72 grooved)
    Cd_in = 0.62 if Ke >= 0.4 else 0.72
    HW_inlet = ((Q / (Cd_in * A)) ** 2) / (2.0 * 32.174) + 0.5 * D_ft

    # Outlet control (FHWA HDS-5 Eq. 4): HW_o = max(TW, 0.85*D) + (1 + Ke + 29*n^2*L/R^(4/3)) * V^2/(2g) - L*S
    hf_factor = (29.0 * (n ** 2) * L) / (R_full ** (4.0 / 3.0))
    H_loss = (1.0 + Ke + hf_factor) * hv
    ho = max(TW, 0.85 * D_ft)
    HW_outlet = ho + H_loss - L * S

    HW_gov = max(HW_inlet, HW_outlet)
    ctrl = "inlet_control" if HW_inlet >= HW_outlet else "outlet_control"
    out: dict[str, Any] = {
        "flow_per_barrel_cfs": round(Q, 3),
        "full_flow_velocity_fps": round(V_full, 3),
        "HW_inlet_ft": round(HW_inlet, 3),
        "HW_outlet_ft": round(HW_outlet, 3),
        "governing_control": ctrl,
        "HW_governing_ft": round(HW_gov, 3),
        "HW_over_D": round(HW_gov / D_ft, 3),
    }
    if "max_headwater_ft" in spec:
        hw_lim = number(spec["max_headwater_ft"], "culvert.max_headwater_ft")
        out["max_headwater_ft"] = hw_lim
        out["status"] = "pass" if HW_gov <= hw_lim else "fail"
    return out


def analyze_stormwater_and_hydraulics(data: object) -> dict[str, Any]:
    """Screen stormwater runoff, level-pool detention/thermal routing, Manning open-channel/riprap, and/or culverts."""
    data = mapping(data, "input")
    allowed = {"site_id", "evidence", "runoff", "detention_routing", "open_channel", "culvert"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("runoff", "detention_routing", "open_channel", "culvert")):
        raise InputError("provide at least one of runoff, detention_routing, open_channel or culvert")
    return {
        "status": "partial",
        "site_id": text(data.get("site_id", "stormwater_site"), "site_id"),
        "evidence": text(data["evidence"], "evidence"),
        "runoff": _runoff(mapping(data["runoff"], "runoff")) if "runoff" in data else None,
        "detention_routing": _detention_routing(mapping(data["detention_routing"], "detention_routing")) if "detention_routing" in data else None,
        "open_channel": _open_channel(mapping(data["open_channel"], "open_channel")) if "open_channel" in data else None,
        "culvert": _culvert(mapping(data["culvert"], "culvert")) if "culvert" in data else None,
        "limitations": (
            "Applies Rational/SCS-CN runoff, Modified Puls level-pool routing, Manning's uniform-flow normal depth, "
            "Isbash/Shields riprap D50, and HDS-5 circular culvert screening. Gradually varied backwater profiles "
            "(HEC-RAS), tailwater submergence of outlet orifices, unsteady culvert inlet charts, and local MS4/SWPPP "
            "criteria require independent verification."
        ),
    }
