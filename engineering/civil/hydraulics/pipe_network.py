"""General looped & branched pipe-network hydraulic solver (Hazen-Williams / Darcy-Weisbach) with N-1 break sweep."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import least_squares

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

_GPM_TO_CFS = 1.0 / 448.8311688
_PSI_TO_FT = 2.3066587  # fresh water at ~60 F (144 / 62.428)


def _colebrook_f(re: float, eps_over_d: float) -> float:
    if re <= 1e-6:
        return 0.02
    if re < 2300.0:
        return 64.0 / re
    # Swamee-Jain initial guess + 4 Newton iterations on 1/sqrt(f)
    inv_sf = -2.0 * math.log10(eps_over_d / 3.7 + 5.74 / (re ** 0.9))
    for _ in range(4):
        arg = eps_over_d / 3.7 + 2.51 * inv_sf / re
        g = inv_sf + 2.0 * math.log10(arg)
        dg = 1.0 + (2.0 / math.log(10.0)) * (2.51 / re) / arg
        inv_sf -= g / dg
    return 1.0 / (inv_sf ** 2)


def _pipe_headloss_ft(
    q_gpm: float,
    length_ft: float,
    diam_in: float,
    method: str,
    c_hw: float,
    roughness_in: float,
    k_minor: float,
    nu_ft2_s: float,
) -> float:
    """Unsigned pipe friction + minor head loss (ft) for flow magnitude q_gpm >= 0."""
    if q_gpm <= 1e-12:
        return 0.0
    q_cfs = q_gpm * _GPM_TO_CFS
    d_ft = diam_in / 12.0
    area = 0.25 * math.pi * (d_ft ** 2)
    v = q_cfs / area
    h_min = k_minor * (v ** 2) / (2.0 * 32.174)
    if method == "hazen_williams":
        r_hw = 4.727 * length_ft / ((c_hw ** 1.852) * (d_ft ** 4.8704))
        return r_hw * (q_cfs ** 1.852) + h_min
    re = v * d_ft / nu_ft2_s
    f = _colebrook_f(re, roughness_in / diam_in)
    return f * (length_ft / d_ft) * (v ** 2) / (2.0 * 32.174) + h_min


def _pipe_flow_gpm(
    dh_ft: float,
    length_ft: float,
    diam_in: float,
    method: str,
    c_hw: float,
    roughness_in: float,
    k_minor: float,
    nu_ft2_s: float,
    check_valve: bool = False,
    pump_h0_ft: float | None = None,
    pump_a_coeff: float = 0.0,
) -> float:
    """Solve signed flow Q (gpm) in a single pipe (with optional pump curve H_0 - a*Q^2 and check valve)."""
    if pump_h0_ft is not None:
        avail_h = dh_ft + pump_h0_ft
        if avail_h <= 1e-12:
            if check_valve:
                return 0.0
            # Reverse flow against pump shutoff when no check valve is installed
            return -_pipe_flow_gpm(-avail_h, length_ft, diam_in, method, c_hw, roughness_in, k_minor, nu_ft2_s)
        # Monotonic solve of _pipe_headloss_ft(Q) + pump_a_coeff * Q^2 = avail_h for Q > 0
        q_hi = math.sqrt(avail_h / pump_a_coeff) if pump_a_coeff > 1e-18 else max(
            10.0,
            _pipe_flow_gpm(avail_h, length_ft, diam_in, method, c_hw, roughness_in, k_minor, nu_ft2_s),
        )
        while _pipe_headloss_ft(q_hi, length_ft, diam_in, method, c_hw, roughness_in, k_minor, nu_ft2_s) + pump_a_coeff * (q_hi ** 2) < avail_h:
            q_hi *= 2.0
        q_lo = 0.0
        for _ in range(42):
            q_mid = 0.5 * (q_lo + q_hi)
            val = _pipe_headloss_ft(q_mid, length_ft, diam_in, method, c_hw, roughness_in, k_minor, nu_ft2_s) + pump_a_coeff * (q_mid ** 2)
            if val < avail_h:
                q_lo = q_mid
            else:
                q_hi = q_mid
            if (q_hi - q_lo) <= 1e-9 * max(1.0, q_mid):
                break
        return 0.5 * (q_lo + q_hi)

    if check_valve and dh_ft <= 0.0:
        return 0.0
    if abs(dh_ft) < 1e-12:
        return 0.0
    sgn = 1.0 if dh_ft > 0 else -1.0
    h = abs(dh_ft)
    d_ft = diam_in / 12.0
    area = 0.25 * math.pi * (d_ft ** 2)

    if method == "hazen_williams":
        # h_f = 4.727 * L * Q_cfs^1.852 / (C^1.852 * D_ft^4.8704) + K * (Q_cfs/A)^2 / (2g)
        r_hw = 4.727 * length_ft / ((c_hw ** 1.852) * (d_ft ** 4.8704))
        if k_minor <= 0.0:
            q_cfs = (h / r_hw) ** (1.0 / 1.852)
        else:
            r_min = k_minor / (2.0 * 32.174 * (area ** 2))
            q_cfs = (h / r_hw) ** (1.0 / 1.852)
            for _ in range(12):
                f_val = r_hw * (q_cfs ** 1.852) + r_min * (q_cfs ** 2) - h
                df_val = 1.852 * r_hw * (q_cfs ** 0.852) + 2.0 * r_min * q_cfs
                step = f_val / max(df_val, 1e-12)
                q_cfs = max(1e-9, q_cfs - step)
                if abs(step) < 1e-10 * max(1.0, q_cfs):
                    break
        return sgn * (q_cfs / _GPM_TO_CFS)

    # Darcy-Weisbach: h = (f * L/D + K) * V^2 / (2g)
    eps_d = roughness_in / diam_in
    f = 0.02
    v = math.sqrt(2.0 * 32.174 * h / max(f * (length_ft / d_ft) + k_minor, 1e-9))
    for _ in range(12):
        re = v * d_ft / nu_ft2_s
        f_new = _colebrook_f(re, eps_d)
        v_new = math.sqrt(2.0 * 32.174 * h / max(f_new * (length_ft / d_ft) + k_minor, 1e-9))
        if abs(v_new - v) < 1e-9 * max(1.0, v):
            v = v_new
            break
        v = 0.5 * v + 0.5 * v_new
    return sgn * (v * area / _GPM_TO_CFS)


def _solve_scenario(
    nodes: dict[str, dict[str, Any]],
    pipes: list[dict[str, Any]],
    closed_pipes: set[str],
    method: str,
    nu_ft2_s: float,
    fluid_sg: float,
    min_residual_psi: float | None,
    max_velocity_fps: float | None,
) -> dict[str, Any]:
    active_pipes = [p for p in pipes if p["id"] not in closed_pipes]
    fixed_nodes = {nid: n for nid, n in nodes.items() if n["fixed_head_ft"] is not None}
    var_ids = [nid for nid, n in nodes.items() if n["fixed_head_ft"] is None]
    if not fixed_nodes:
        raise InputError("network must have at least one fixed-head source/reservoir node")

    # Connectivity check from fixed-head sources
    adj: dict[str, list[str]] = {nid: [] for nid in nodes}
    for p in active_pipes:
        adj[p["from_node"]].append(p["to_node"])
        adj[p["to_node"]].append(p["from_node"])
    visited: set[str] = set()
    stack = list(fixed_nodes)
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        for nxt in adj[cur]:
            if nxt not in visited:
                stack.append(nxt)

    disconnected = sorted(nid for nid in nodes if nid not in visited)
    solve_var_ids = [nid for nid in var_ids if nid in visited]
    var_index = {nid: idx for idx, nid in enumerate(solve_var_ids)}

    # Initial guess: average fixed head (+ half pump shutoff if pumps exist so check-valved pumps start active)
    mean_h0 = sum(n["fixed_head_ft"] for n in fixed_nodes.values()) / len(fixed_nodes)
    max_pump_h0 = max((p["pump_h0_ft"] or 0.0 for p in active_pipes), default=0.0)
    x0 = np.full(len(solve_var_ids), mean_h0 + (0.5 * max_pump_h0 if max_pump_h0 > 0 else -5.0), dtype=float)

    def node_head(nid: str, x: np.ndarray) -> float:
        if nid in fixed_nodes:
            return float(fixed_nodes[nid]["fixed_head_ft"])
        return float(x[var_index[nid]])

    def residuals(x: np.ndarray) -> np.ndarray:
        bal = np.zeros(len(solve_var_ids), dtype=float)
        for nid, idx in var_index.items():
            bal[idx] = -nodes[nid]["demand_gpm"]
        for p in active_pipes:
            u, v = p["from_node"], p["to_node"]
            if u not in visited or v not in visited:
                continue
            dh = node_head(u, x) - node_head(v, x)
            q = _pipe_flow_gpm(
                dh, p["length_ft"], p["diameter_in"], method,
                p["C_hw"], p["roughness_in"], p["K_minor"], nu_ft2_s,
                check_valve=p["check_valve"],
                pump_h0_ft=p["pump_h0_ft"],
                pump_a_coeff=p["pump_a_coeff"],
            )
            if u in var_index:
                bal[var_index[u]] -= q
            if v in var_index:
                bal[var_index[v]] += q
        return bal

    max_imb = 0.0
    if solve_var_ids:
        sol = least_squares(residuals, x0, ftol=1e-10, xtol=1e-10, gtol=1e-10, max_nfev=600)
        heads_vec = sol.x
        max_imb = float(np.max(np.abs(sol.fun))) if sol.fun.size else 0.0
    else:
        heads_vec = np.array([], dtype=float)

    # Assemble node & pipe results
    node_out: dict[str, dict[str, Any]] = {}
    min_press = math.inf
    min_press_node = None
    for nid, n in nodes.items():
        if nid not in visited:
            node_out[nid] = {
                "connected": False, "elevation_ft": n["elevation_ft"],
                "demand_gpm": n["demand_gpm"], "hgl_ft": None, "pressure_psi": None,
            }
            continue
        hgl = node_head(nid, heads_vec)
        press = (hgl - n["elevation_ft"]) * fluid_sg / _PSI_TO_FT
        if nid not in fixed_nodes and press < min_press:
            min_press = press
            min_press_node = nid
        node_out[nid] = {
            "connected": True,
            "elevation_ft": n["elevation_ft"],
            "demand_gpm": n["demand_gpm"],
            "hgl_ft": round(hgl, 3),
            "pressure_psi": round(press, 2),
        }

    pipe_out: list[dict[str, Any]] = []
    max_vel = 0.0
    max_vel_pipe = None
    for p in pipes:
        if p["id"] in closed_pipes or p["from_node"] not in visited or p["to_node"] not in visited:
            pipe_out.append({
                "id": p["id"], "closed": p["id"] in closed_pipes,
                "flow_gpm": 0.0, "velocity_fps": 0.0, "headloss_ft": 0.0,
            })
            continue
        dh = node_head(p["from_node"], heads_vec) - node_head(p["to_node"], heads_vec)
        q = _pipe_flow_gpm(
            dh, p["length_ft"], p["diameter_in"], method,
            p["C_hw"], p["roughness_in"], p["K_minor"], nu_ft2_s,
            check_valve=p["check_valve"],
            pump_h0_ft=p["pump_h0_ft"],
            pump_a_coeff=p["pump_a_coeff"],
        )
        d_ft = p["diameter_in"] / 12.0
        vel = abs(q * _GPM_TO_CFS) / (0.25 * math.pi * (d_ft ** 2))
        if vel > max_vel:
            max_vel = vel
            max_vel_pipe = p["id"]
        hl_ft = _pipe_headloss_ft(
            abs(q), p["length_ft"], p["diameter_in"], method,
            p["C_hw"], p["roughness_in"], p["K_minor"], nu_ft2_s,
        )
        p_rec: dict[str, Any] = {
            "id": p["id"],
            "from_node": p["from_node"],
            "to_node": p["to_node"],
            "closed": False,
            "flow_gpm": round(q, 2),
            "velocity_fps": round(vel, 3),
            "headloss_ft": round(hl_ft, 3),
            "headloss_psi": round(hl_ft * fluid_sg / _PSI_TO_FT, 3),
        }
        if p["pump_h0_ft"] is not None:
            p_head = max(0.0, p["pump_h0_ft"] - p["pump_a_coeff"] * (q ** 2)) if q > 0 else p["pump_h0_ft"]
            p_rec["pump_head_added_ft"] = round(p_head, 3)
        pipe_out.append(p_rec)

    # Compute source inflows
    source_supply_gpm: dict[str, float] = {}
    for sid in fixed_nodes:
        outflow = 0.0
        for po in pipe_out:
            if po["closed"]:
                continue
            if po.get("from_node") == sid:
                outflow += po["flow_gpm"]
            elif po.get("to_node") == sid:
                outflow -= po["flow_gpm"]
        source_supply_gpm[sid] = round(outflow, 2)

    press_ok = True
    if min_residual_psi is not None:
        press_ok = (not disconnected) and (min_press >= min_residual_psi)
    vel_ok = True
    if max_velocity_fps is not None:
        vel_ok = max_vel <= max_velocity_fps

    return {
        "closed_pipes": sorted(closed_pipes),
        "disconnected_nodes": disconnected,
        "converged": max_imb < 0.05,
        "max_node_imbalance_gpm": round(max_imb, 5),
        "source_supply_gpm": source_supply_gpm,
        "min_residual_pressure_psi": round(min_press, 2) if math.isfinite(min_press) else None,
        "min_pressure_node": min_press_node,
        "max_velocity_fps": round(max_vel, 3),
        "max_velocity_pipe": max_vel_pipe,
        "pressure_status": "pass" if press_ok else "fail",
        "velocity_status": "pass" if vel_ok else "fail",
        "status": "pass" if (not disconnected and press_ok and vel_ok and max_imb < 0.05) else "fail",
        "nodes": node_out,
        "pipes": pipe_out,
    }


def solve_pipe_network_hydraulics(data: object) -> dict[str, Any]:
    """Solve steady-state looped/branched pipe network hydraulics (Hazen-Williams or Darcy-Weisbach) + N-1 break sweep."""
    data = mapping(data, "input")
    req = {"evidence", "nodes", "pipes"}
    opt = {
        "network_id", "method", "default_C_hw", "default_roughness_in",
        "kinematic_viscosity_ft2_s", "fluid_sg", "min_residual_pressure_psi", "max_velocity_fps",
        "closed_pipes", "run_n_minus_1_breaks", "break_pipe_ids",
    }
    check_keys(data, req, req | opt, "input")
    evidence = text(data["evidence"], "evidence")
    nid_net = text(data.get("network_id", "pipe_network"), "network_id")
    method = text(data.get("method", "hazen_williams"), "method").lower()
    if method not in ("hazen_williams", "darcy_weisbach"):
        raise InputError("method must be hazen_williams or darcy_weisbach")
    def_c = number(data.get("default_C_hw", 120.0), "default_C_hw")
    def_eps = number(data.get("default_roughness_in", 0.0018), "default_roughness_in", allow_zero=True)
    nu = number(data.get("kinematic_viscosity_ft2_s", 1.217e-5), "kinematic_viscosity_ft2_s")
    fluid_sg = number(data.get("fluid_sg", 1.0), "fluid_sg")
    min_p = number(data["min_residual_pressure_psi"], "min_residual_pressure_psi", allow_zero=True) if "min_residual_pressure_psi" in data else None
    max_v = number(data["max_velocity_fps"], "max_velocity_fps") if "max_velocity_fps" in data else None

    nodes: dict[str, dict[str, Any]] = {}
    for idx, raw in enumerate(sequence(data["nodes"], "nodes")):
        lbl = f"nodes[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id"},
            {"id", "elevation_ft", "demand_gpm", "fixed_head_ft", "fixed_pressure_psi"},
            lbl,
        )
        nid = text(item["id"], f"{lbl}.id")
        if nid in nodes:
            raise InputError(f"duplicate node id: {nid}")
        elev = signed_number(item.get("elevation_ft", 0.0), f"{lbl}.elevation_ft")
        dem = signed_number(item.get("demand_gpm", 0.0), f"{lbl}.demand_gpm")
        fh = None
        if "fixed_head_ft" in item and item["fixed_head_ft"] is not None:
            fh = signed_number(item["fixed_head_ft"], f"{lbl}.fixed_head_ft")
        elif "fixed_pressure_psi" in item and item["fixed_pressure_psi"] is not None:
            fh = elev + signed_number(item["fixed_pressure_psi"], f"{lbl}.fixed_pressure_psi") * _PSI_TO_FT / fluid_sg
        nodes[nid] = {"elevation_ft": elev, "demand_gpm": dem, "fixed_head_ft": fh}

    pipes: list[dict[str, Any]] = []
    seen_pipes: set[str] = set()
    for idx, raw in enumerate(sequence(data["pipes"], "pipes")):
        lbl = f"pipes[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "from_node", "to_node", "length_ft", "diameter_in"},
            {"id", "from_node", "to_node", "length_ft", "diameter_in", "C_hw", "roughness_in", "K_minor",
             "check_valve", "pump_shutoff_head_ft", "pump_design_flow_gpm", "pump_design_head_ft"},
            lbl,
        )
        pid = text(item["id"], f"{lbl}.id")
        if pid in seen_pipes:
            raise InputError(f"duplicate pipe id: {pid}")
        seen_pipes.add(pid)
        u = text(item["from_node"], f"{lbl}.from_node")
        v = text(item["to_node"], f"{lbl}.to_node")
        if u not in nodes or v not in nodes:
            raise InputError(f"{lbl} references unknown node ({u} -> {v})")
        if u == v:
            raise InputError(f"{lbl} cannot connect node {u} to itself")
        pump_keys = ("pump_shutoff_head_ft", "pump_design_flow_gpm", "pump_design_head_ft")
        has_pump = any(k in item and item[k] is not None for k in pump_keys)
        pump_h0 = None
        pump_a = 0.0
        if has_pump:
            if not all(k in item and item[k] is not None for k in pump_keys):
                raise InputError(f"{lbl} pump requires pump_shutoff_head_ft, pump_design_flow_gpm and pump_design_head_ft")
            pump_h0 = number(item["pump_shutoff_head_ft"], f"{lbl}.pump_shutoff_head_ft")
            q_des = number(item["pump_design_flow_gpm"], f"{lbl}.pump_design_flow_gpm")
            h_des = number(item["pump_design_head_ft"], f"{lbl}.pump_design_head_ft", allow_zero=True)
            if pump_h0 <= h_des:
                raise InputError(f"{lbl}.pump_shutoff_head_ft must exceed pump_design_head_ft")
            pump_a = (pump_h0 - h_des) / (q_des ** 2)
        cv_raw = item.get("check_valve", has_pump)
        if not isinstance(cv_raw, bool):
            raise InputError(f"{lbl}.check_valve must be a boolean")
        pipes.append({
            "id": pid, "from_node": u, "to_node": v,
            "length_ft": number(item["length_ft"], f"{lbl}.length_ft"),
            "diameter_in": number(item["diameter_in"], f"{lbl}.diameter_in"),
            "C_hw": number(item.get("C_hw", def_c), f"{lbl}.C_hw"),
            "roughness_in": number(item.get("roughness_in", def_eps), f"{lbl}.roughness_in", allow_zero=True),
            "K_minor": number(item.get("K_minor", 0.0), f"{lbl}.K_minor", allow_zero=True),
            "check_valve": cv_raw,
            "pump_h0_ft": pump_h0,
            "pump_a_coeff": pump_a,
        })

    base_closed = set(text(x, "closed_pipes item") for x in sequence(data.get("closed_pipes", []), "closed_pipes"))
    base_res = _solve_scenario(nodes, pipes, base_closed, method, nu, fluid_sg, min_p, max_v)

    n1_results = None
    run_n1 = data.get("run_n_minus_1_breaks", False)
    if not isinstance(run_n1, bool):
        raise InputError("run_n_minus_1_breaks must be a boolean")
    if run_n1 or "break_pipe_ids" in data:
        target_ids = (
            [text(x, "break_pipe_ids item") for x in sequence(data["break_pipe_ids"], "break_pipe_ids")]
            if "break_pipe_ids" in data
            else [p["id"] for p in pipes if p["id"] not in base_closed]
        )
        scenarios: list[dict[str, Any]] = []
        worst_p = math.inf
        worst_case = None
        for pid in target_ids:
            if pid not in seen_pipes:
                raise InputError(f"break_pipe_ids references unknown pipe: {pid}")
            sc = _solve_scenario(nodes, pipes, base_closed | {pid}, method, nu, fluid_sg, min_p, max_v)
            p_min = sc["min_residual_pressure_psi"]
            if p_min is not None and p_min < worst_p:
                worst_p = p_min
                worst_case = pid
            scenarios.append({
                "isolated_pipe": pid,
                "disconnected_nodes": sc["disconnected_nodes"],
                "min_residual_pressure_psi": p_min,
                "min_pressure_node": sc["min_pressure_node"],
                "max_velocity_fps": sc["max_velocity_fps"],
                "max_velocity_pipe": sc["max_velocity_pipe"],
                "status": sc["status"],
            })
        n1_results = {
            "cases_evaluated": len(scenarios),
            "failing_breaks": [s["isolated_pipe"] for s in scenarios if s["status"] != "pass"],
            "worst_residual_pressure_psi": round(worst_p, 2) if math.isfinite(worst_p) else None,
            "worst_break_pipe": worst_case,
            "all_pass": all(s["status"] == "pass" for s in scenarios),
            "scenarios": scenarios,
        }

    return {
        "status": "partial",
        "network_id": nid_net,
        "evidence": evidence,
        "method": method,
        "baseline": base_res,
        "n_minus_1_contingency": n1_results,
        "limitations": (
            "Steady-state incompressible pipe-network solver (Hazen-Williams or Darcy-Weisbach) with fixed-head "
            "sources. Transient water hammer/surge, dynamic fire-pump head-flow curves, PRV/check valves, and "
            "NFPA 24 / AHJ hydrant flow-test correlation require independent verification."
        ),
    }
