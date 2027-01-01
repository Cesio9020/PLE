"""Serve-side global combinatorial (HiGHS MILP) and 2D parametric site/corridor layout optimizer."""

from __future__ import annotations

import heapq
import math
from typing import Any

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, differential_evolution, linprog, milp, minimize
import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import nearest_points, unary_union
from shapely.prepared import prep

from engineering.common.validation import InputError, mapping, number, sequence, signed_number, text

MAX_MILP_VARS = 5000
MAX_MILP_CONSTRAINTS = 5000
MAX_SITE_PADS = 60


def _xy(raw: Any, label: str) -> tuple[float, float]:
    seq = sequence(raw, label)
    if len(seq) != 2:
        raise InputError(f"{label} must be [x, y]")
    return (
        float(signed_number(seq[0], f"{label}[0]")),
        float(signed_number(seq[1], f"{label}[1]")),
    )


def _poly(raw: Any, label: str) -> Polygon:
    pts = [_xy(p, f"{label}[{i}]") for i, p in enumerate(sequence(raw, label))]
    if len(pts) < 3:
        raise InputError(f"{label} requires at least 3 [x, y] vertices")
    poly = Polygon(pts)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if isinstance(poly, MultiPolygon):
        poly = max(poly.geoms, key=lambda g: g.area)
    if poly.is_empty or poly.area <= 1e-9:
        raise InputError(f"{label} has zero or invalid polygon area")
    return poly


def _pad_box_poly(cx: float, cy: float, w: float, h: float, rot_deg: float) -> tuple[Polygon, list[list[float]]]:
    rad = math.radians(rot_deg)
    c_r, s_r = math.cos(rad), math.sin(rad)
    hw, hh = 0.5 * w, 0.5 * h
    local = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    corners = [[cx + dx * c_r - dy * s_r, cy + dx * s_r + dy * c_r] for dx, dy in local]
    return Polygon(corners), corners


def _solve_milp_mode(spec: dict[str, Any]) -> dict[str, Any]:
    """Solve Mixed-Integer / Linear Optimization via HiGHS with Top-K solutions and elastic IIS diagnosis."""
    sense = str(spec.get("sense", "minimize")).strip().lower()
    if sense not in ("minimize", "min", "maximize", "max"):
        raise InputError("sense must be 'minimize' or 'maximize'")
    maximize = sense in ("maximize", "max")

    raw_vars = sequence(spec.get("variables"), "variables")
    if not raw_vars:
        raise InputError("milp mode requires a non-empty 'variables' list")
    if len(raw_vars) > MAX_MILP_VARS:
        raise InputError(f"variables exceeds {MAX_MILP_VARS} limit")

    var_names: list[str] = []
    var_index: dict[str, int] = {}
    lbs: list[float] = []
    ubs: list[float] = []
    costs: list[float] = []
    integrality: list[int] = []

    for i, rv in enumerate(raw_vars):
        vm = mapping(rv, f"variables[{i}]")
        vname = text(vm.get("name"), f"variables[{i}].name")
        if vname in var_index:
            raise InputError(f"duplicate variable name {vname!r}")
        vtype = str(vm.get("type", "continuous")).strip().lower()
        cost = float(signed_number(vm.get("cost", 0.0), f"variables[{i}].cost"))
        if vtype in ("binary", "bool", "boolean"):
            lb, ub, integ = 0.0, 1.0, 1
        elif vtype in ("integer", "int"):
            lb = float(signed_number(vm["lb"], f"variables[{i}].lb")) if vm.get("lb") is not None else 0.0
            ub = float(signed_number(vm["ub"], f"variables[{i}].ub")) if vm.get("ub") is not None else np.inf
            integ = 1
        elif vtype in ("continuous", "float", "real"):
            lb = float(signed_number(vm["lb"], f"variables[{i}].lb")) if vm.get("lb") is not None else 0.0
            ub = float(signed_number(vm["ub"], f"variables[{i}].ub")) if vm.get("ub") is not None else np.inf
            integ = 0
        else:
            raise InputError(f"variables[{i}].type {vtype!r} must be 'continuous', 'integer', or 'binary'")
        if lb > ub:
            raise InputError(f"variables[{i}] ({vname}): lb ({lb}) > ub ({ub})")
        var_index[vname] = i
        var_names.append(vname)
        lbs.append(lb)
        ubs.append(ub)
        costs.append(-cost if maximize else cost)
        integrality.append(integ)

    n_vars = len(var_names)
    raw_cons = sequence(spec.get("constraints", []), "constraints")
    if len(raw_cons) > MAX_MILP_CONSTRAINTS:
        raise InputError(f"constraints exceeds {MAX_MILP_CONSTRAINTS} limit")

    a_rows: list[np.ndarray] = []
    c_lbs: list[float] = []
    c_ubs: list[float] = []
    c_meta: list[dict[str, Any]] = []

    for j, rc in enumerate(raw_cons):
        cm = mapping(rc, f"constraints[{j}]")
        cid = text(cm.get("id", f"C{j + 1:03d}"), f"constraints[{j}].id")
        terms = mapping(cm.get("terms"), f"constraints[{j}].terms")
        if not terms:
            raise InputError(f"constraints[{j}] ({cid}) must have non-empty terms")
        row = np.zeros(n_vars, dtype=float)
        for vname, coeff in terms.items():
            if str(vname) not in var_index:
                raise InputError(f"constraints[{j}] ({cid}) references unknown variable {vname!r}")
            row[var_index[str(vname)]] += float(signed_number(coeff, f"constraints[{j}].terms.{vname}"))
        op = str(cm.get("op", "<=")).strip().lower()
        rhs = float(signed_number(cm.get("rhs"), f"constraints[{j}].rhs"))
        if op in ("<=", "le", "lte"):
            clb, cub, norm_op = -np.inf, rhs, "<="
        elif op in (">=", "ge", "gte"):
            clb, cub, norm_op = rhs, np.inf, ">="
        elif op in ("==", "=", "eq"):
            clb, cub, norm_op = rhs, rhs, "=="
        else:
            raise InputError(f"constraints[{j}] ({cid}) unsupported op {op!r}; use '<=', '>=', or '=='")
        a_rows.append(row)
        c_lbs.append(clb)
        c_ubs.append(cub)
        c_meta.append({"id": cid, "op": norm_op, "rhs": rhs})

    c_vec = np.array(costs, dtype=float)
    integ_arr = np.array(integrality, dtype=int)
    has_discrete = bool(np.any(integ_arr == 1))
    default_k = 3 if has_discrete else 1
    num_solutions = int(number(spec.get("num_solutions", default_k), "num_solutions"))
    num_solutions = max(1, min(10, num_solutions))
    time_limit = float(number(spec.get("time_limit_sec", 10.0), "time_limit_sec"))
    time_limit = max(0.5, min(30.0, time_limit))

    base_a = np.vstack(a_rows) if a_rows else np.zeros((0, n_vars), dtype=float)
    cur_rows = list(a_rows)
    cur_lbs = list(c_lbs)
    cur_ubs = list(c_ubs)
    cur_c = list(costs)
    cur_var_lbs = list(lbs)
    cur_var_ubs = list(ubs)
    cur_integ = list(integrality)

    solutions: list[dict[str, Any]] = []
    binary_indices = [idx for idx in range(n_vars) if integrality[idx] == 1 and lbs[idx] == 0.0 and ubs[idx] == 1.0]
    bounded_int_indices = [
        idx for idx in range(n_vars)
        if integrality[idx] == 1 and idx not in binary_indices
        and math.isfinite(lbs[idx]) and math.isfinite(ubs[idx]) and (ubs[idx] - lbs[idx]) <= 10_000.0
    ]

    for k_idx in range(num_solutions):
        cur_n = len(cur_c)
        if cur_rows:
            mat = np.zeros((len(cur_rows), cur_n), dtype=float)
            for ri, rv in enumerate(cur_rows):
                mat[ri, :len(rv)] = rv
            constraints_arg = [LinearConstraint(mat, np.array(cur_lbs, dtype=float), np.array(cur_ubs, dtype=float))]
        else:
            constraints_arg = None
        res = milp(
            c=np.array(cur_c, dtype=float),
            integrality=np.array(cur_integ, dtype=int) if has_discrete else None,
            bounds=Bounds(np.array(cur_var_lbs, dtype=float), np.array(cur_var_ubs, dtype=float)),
            constraints=constraints_arg,
            options={"time_limit": time_limit / max(1, num_solutions if k_idx > 0 else 1)},
        )
        # Accept proven optimal (res.success) OR time-limit feasible incumbent (status == 1 with valid x)
        if res.x is None or (not res.success and getattr(res, "status", None) != 1):
            break
        x = np.array(res.x[:n_vars], dtype=float)
        for idx in range(n_vars):
            if integrality[idx] == 1:
                x[idx] = float(round(x[idx]))
        obj_val = float(-np.dot(c_vec, x) if maximize else np.dot(c_vec, x))
        val_dict = {var_names[idx]: (int(round(x[idx])) if integrality[idx] == 1 else round(float(x[idx]), 8)) for idx in range(n_vars)}

        margins: list[dict[str, Any]] = []
        min_slack = math.inf
        for j, meta in enumerate(c_meta):
            lhs_val = float(np.dot(base_a[j], x))
            rhs_val = meta["rhs"]
            if meta["op"] == "<=":
                slack = rhs_val - lhs_val
            elif meta["op"] == ">=":
                slack = lhs_val - rhs_val
            else:
                slack = -abs(lhs_val - rhs_val)
            min_slack = min(min_slack, slack)
            margins.append({
                "id": meta["id"],
                "op": meta["op"],
                "lhs": round(lhs_val, 8),
                "rhs": round(rhs_val, 8),
                "slack": round(slack, 8),
                "satisfied": slack >= -1e-6,
            })
        if not res.success and min_slack < -1e-4:
            break

        solutions.append({
            "rank": k_idx + 1,
            "objective": round(obj_val, 8),
            "optimality": "proven_optimal" if res.success else "time_limit_incumbent",
            "min_constraint_slack": round(0.0 if min_slack == math.inf else min_slack, 8),
            "values": val_dict,
            **({"constraint_margins": margins} if k_idx == 0 else {}),
        })

        # Add canonical no-good cut across binaries and bounded integer variables to find next distinct integer solution
        if (not binary_indices and not bounded_int_indices) or k_idx + 1 >= num_solutions:
            break
        if not bounded_int_indices:
            cut_row = np.zeros(len(cur_c), dtype=float)
            ones_count = 0
            for b_i in binary_indices:
                if x[b_i] >= 0.5:
                    cut_row[b_i] = 1.0
                    ones_count += 1
                else:
                    cut_row[b_i] = -1.0
            cur_rows.append(cut_row)
            cur_lbs.append(-np.inf)
            cur_ubs.append(float(ones_count - 1))
        else:
            # General bounded-integer + binary no-good cut: sum(changed binaries) + sum(d_lo_i + d_hi_i) >= 1
            diff_terms: list[tuple[int, float]] = []
            diff_const = 0.0
            for b_i in binary_indices:
                if x[b_i] >= 0.5:
                    # 1 - x_b
                    diff_terms.append((b_i, -1.0))
                    diff_const += 1.0
                else:
                    diff_terms.append((b_i, 1.0))
            for i_idx in bounded_int_indices:
                xv = round(x[i_idx])
                span = max(1.0, ubs[i_idx] - lbs[i_idx])
                if xv > lbs[i_idx] + 0.5:
                    d_lo = len(cur_c)
                    cur_c.append(0.0)
                    cur_var_lbs.append(0.0)
                    cur_var_ubs.append(1.0)
                    cur_integ.append(1)
                    # x_i <= xv - 1 + span * (1 - d_lo)  =>  x_i + span * d_lo <= xv - 1 + span
                    r_lo = np.zeros(len(cur_c), dtype=float)
                    r_lo[i_idx] = 1.0
                    r_lo[d_lo] = span
                    cur_rows.append(r_lo)
                    cur_lbs.append(-np.inf)
                    cur_ubs.append(float(xv - 1.0 + span))
                    diff_terms.append((d_lo, 1.0))
                if xv < ubs[i_idx] - 0.5:
                    d_hi = len(cur_c)
                    cur_c.append(0.0)
                    cur_var_lbs.append(0.0)
                    cur_var_ubs.append(1.0)
                    cur_integ.append(1)
                    # x_i >= xv + 1 - span * (1 - d_hi)  =>  x_i - span * d_hi >= xv + 1 - span
                    r_hi = np.zeros(len(cur_c), dtype=float)
                    r_hi[i_idx] = 1.0
                    r_hi[d_hi] = -span
                    cur_rows.append(r_hi)
                    cur_lbs.append(float(xv + 1.0 - span))
                    cur_ubs.append(np.inf)
                    diff_terms.append((d_hi, 1.0))
            if not diff_terms:
                break
            r_sum = np.zeros(len(cur_c), dtype=float)
            for col_i, coeff in diff_terms:
                r_sum[col_i] += coeff
            cur_rows.append(r_sum)
            cur_lbs.append(float(1.0 - diff_const))
            cur_ubs.append(np.inf)

    if solutions:
        best = solutions[0]
        return {
            "status": "optimal",
            "mode": "milp",
            "sense": "maximize" if maximize else "minimize",
            "solution_count": len(solutions),
            "best_objective": best["objective"],
            "best_values": best["values"],
            "constraint_margins": best.get("constraint_margins", []),
            "solutions": solutions,
        }

    # Infeasible: run fast elastic L1 relaxation LP to pinpoint conflicting constraints
    diagnosis: list[dict[str, Any]] = []
    if len(base_a):
        m_con = len(base_a)
        # Augmented x (n_vars) + s_pos (m_con) + s_neg (m_con)
        a_ub_list: list[np.ndarray] = []
        b_ub_list: list[float] = []
        for j, meta in enumerate(c_meta):
            if meta["op"] in ("<=", "=="):
                r = np.zeros(n_vars + 2 * m_con, dtype=float)
                r[:n_vars] = base_a[j]
                r[n_vars + j] = -1.0
                a_ub_list.append(r)
                b_ub_list.append(meta["rhs"])
            if meta["op"] in (">=", "=="):
                r = np.zeros(n_vars + 2 * m_con, dtype=float)
                r[:n_vars] = -base_a[j]
                r[n_vars + m_con + j] = -1.0
                a_ub_list.append(r)
                b_ub_list.append(-meta["rhs"])
        c_elas = np.zeros(n_vars + 2 * m_con, dtype=float)
        c_elas[n_vars:] = 1.0
        bounds_elas = [
            *[(lbs[i], None if np.isinf(ubs[i]) else ubs[i]) for i in range(n_vars)],
            *[(0.0, None) for _ in range(2 * m_con)],
        ]
        lp_res = linprog(c_elas, A_ub=np.vstack(a_ub_list), b_ub=np.array(b_ub_list), bounds=bounds_elas, method="highs")
        if lp_res.success and lp_res.x is not None:
            for j, meta in enumerate(c_meta):
                viol = float(lp_res.x[n_vars + j] + lp_res.x[n_vars + m_con + j])
                if viol > 1e-6:
                    diagnosis.append({
                        "constraint_id": meta["id"],
                        "op": meta["op"],
                        "rhs": meta["rhs"],
                        "minimum_relaxation_needed": round(viol, 6),
                    })

    return {
        "status": "infeasible",
        "mode": "milp",
        "sense": "maximize" if maximize else "minimize",
        "solution_count": 0,
        "infeasibility_diagnosis": diagnosis,
    }


def _shortest_corridor_2d(
    p_start: tuple[float, float],
    p_end: tuple[float, float],
    obstacles: list[Polygon],
    site_poly: Polygon,
    clearance: float,
) -> tuple[list[tuple[float, float]], float, float]:
    """Find shortest 2D visibility-graph polyline around obstacles inside site_poly.

    Returns (waypoints_xy, routed_length,crossing_violation_penalty).
    """
    direct = LineString([p_start, p_end])
    if p_start == p_end:
        return [p_start, p_end], 0.0, 0.0

    obs_buffered: list[Polygon] = []
    for ob in obstacles:
        b = ob.buffer(max(clearance, 1e-3), join_style="mitre") if clearance > 0 else ob
        if not b.is_empty:
            obs_buffered.append(b)
    if not obs_buffered and site_poly.contains(direct):
        return [p_start, p_end], float(direct.length), 0.0

    obs_union = unary_union(obs_buffered) if obs_buffered else Polygon()
    # Shrink by tiny epsilon so tangent corner-to-corner segments are allowed
    forbid_interior = obs_union.buffer(-1e-4) if not obs_union.is_empty else Polygon()
    prep_forbid = prep(forbid_interior) if not forbid_interior.is_empty else None
    site_padded = site_poly.buffer(1e-3)
    prep_site = prep(site_padded)

    if (prep_forbid is None or not prep_forbid.intersects(direct)) and prep_site.contains(direct):
        return [p_start, p_end], float(direct.length), 0.0

    # Collect exterior vertices of obstacle union (simplified slightly) inside site_padded
    nodes: list[tuple[float, float]] = [p_start, p_end]
    geoms = list(obs_union.geoms) if isinstance(obs_union, MultiPolygon) else ([obs_union] if not obs_union.is_empty else [])
    for g in geoms:
        simp = g.buffer(max(0.15, clearance * 0.1), join_style="mitre").simplify(0.05)
        coords = list(simp.exterior.coords)[:-1]
        for vx, vy in coords[:32]:
            pt = Point(vx, vy)
            if prep_site.contains(pt) and (prep_forbid is None or not prep_forbid.contains(pt)):
                nodes.append((float(vx), float(vy)))
    # Also include concave site corners if needed
    for vx, vy in list(site_poly.buffer(-max(clearance, 0.1)).exterior.coords)[:-1][:24]:
        pt = Point(vx, vy)
        if prep_forbid is None or not prep_forbid.contains(pt):
            nodes.append((float(vx), float(vy)))

    n_nodes = len(nodes)
    g_dist = [math.inf] * n_nodes
    parent = [-1] * n_nodes
    g_dist[0] = 0.0
    pq: list[tuple[float, float, int]] = [(math.dist(p_start, p_end), 0.0, 0)]

    while pq:
        _, g_cur, u = heapq.heappop(pq)
        if g_cur > g_dist[u] + 1e-9:
            continue
        if u == 1:
            path: list[tuple[float, float]] = []
            curr = 1
            while curr != -1:
                path.append(nodes[curr])
                curr = parent[curr]
            path.reverse()
            return path, g_cur, 0.0
        ux, uy = nodes[u]
        for v in range(n_nodes):
            if v == u:
                continue
            vx, vy = nodes[v]
            w = math.hypot(vx - ux, vy - uy)
            ng = g_cur + w
            if ng + 1e-9 >= g_dist[v]:
                continue
            seg = LineString([(ux, uy), (vx, vy)])
            # Allow endpoints (0 or 1) that start on a pad boundary if only interior is checked
            if u in (0, 1) or v in (0, 1):
                # Trim 1% near start/end when start/end is a pad center/edge
                if w > 0.2:
                    t0 = 0.02 if u in (0, 1) else 0.0
                    t1 = 0.98 if v in (0, 1) else 1.0
                    p_a = (ux + t0 * (vx - ux), uy + t0 * (vy - uy))
                    p_b = (ux + t1 * (vx - ux), uy + t1 * (vy - uy))
                    seg_chk = LineString([p_a, p_b])
                else:
                    seg_chk = seg
            else:
                seg_chk = seg
            if not prep_site.contains(seg_chk):
                continue
            if prep_forbid is not None and prep_forbid.intersects(seg_chk):
                continue
            g_dist[v] = ng
            parent[v] = u
            heapq.heappush(pq, (ng + math.hypot(p_end[0] - vx, p_end[1] - vy), ng, v))

    # Fallback straight line with explicit crossing penalty so optimizer moves pads out of conflict
    inter_len = float(direct.intersection(obs_union).length) if not obs_union.is_empty else 0.0
    out_len = float(direct.difference(site_padded).length)
    return [p_start, p_end], float(direct.length), max(1.0, inter_len + out_len) * 25.0


def _solve_site_layout_2d_mode(spec: dict[str, Any]) -> dict[str, Any]:
    """Solve coupled 2D parametric site/equipment layout + non-crossing corridors + LOS acoustic screening."""
    if spec.get("site_boundary_xy") is not None:
        site_poly = _poly(spec["site_boundary_xy"], "site_boundary_xy")
    elif spec.get("site_bounds_xy") is not None:
        sb = sequence(spec["site_bounds_xy"], "site_bounds_xy")
        if len(sb) != 2:
            raise InputError("site_bounds_xy must be [[xmin, ymin], [xmax, ymax]]")
        (x0, y0), (x1, y1) = _xy(sb[0], "site_bounds_xy[0]"), _xy(sb[1], "site_bounds_xy[1]")
        site_poly = Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    else:
        raise InputError("site_layout_2d requires 'site_boundary_xy' or 'site_bounds_xy'")

    default_setback = float(signed_number(spec.get("default_boundary_setback", 0.0), "default_boundary_setback"))
    s_minx, s_miny, s_maxx, s_maxy = site_poly.bounds

    exclusions: list[dict[str, Any]] = []
    for i, re_z in enumerate(sequence(spec.get("exclusion_zones", []), "exclusion_zones")):
        em = mapping(re_z, f"exclusion_zones[{i}]")
        eid = text(em.get("id", f"EX-{i + 1}"), f"exclusion_zones[{i}].id")
        epoly = _poly(em.get("polygon_xy"), f"exclusion_zones[{i}].polygon_xy")
        buf = float(signed_number(em.get("buffer", 0.0), f"exclusion_zones[{i}].buffer"))
        if buf > 0:
            epoly = epoly.buffer(buf, join_style="mitre")
        exclusions.append({
            "id": eid,
            "poly": epoly,
            "forbid_pads": bool(em.get("forbid_pads", True)),
            "forbid_corridors": bool(em.get("forbid_corridors", True)),
        })

    raw_pads = sequence(spec.get("pads"), "pads")
    if not raw_pads:
        raise InputError("site_layout_2d requires a non-empty 'pads' list")
    if len(raw_pads) > MAX_SITE_PADS:
        raise InputError(f"pads exceeds {MAX_SITE_PADS} limit")

    pads_cfg: list[dict[str, Any]] = []
    pad_idx_map: dict[str, int] = {}
    var_bounds: list[tuple[float, float]] = []

    for i, rp in enumerate(raw_pads):
        pm = mapping(rp, f"pads[{i}]")
        pid = text(pm.get("id"), f"pads[{i}].id")
        if pid in pad_idx_map:
            raise InputError(f"duplicate pad id {pid!r}")
        w, h = _xy(pm.get("size_xy"), f"pads[{i}].size_xy")
        if w <= 0 or h <= 0:
            raise InputError(f"pads[{i}] ({pid}) size_xy must be positive")
        hz = float(signed_number(pm.get("height_z", 4.0), f"pads[{i}].height_z"))
        setback = float(signed_number(pm.get("setback", default_setback), f"pads[{i}].setback"))
        phase = int(number(pm.get("phase", 1), f"pads[{i}].phase"))
        fixed_xy = _xy(pm["fixed_xy"], f"pads[{i}].fixed_xy") if pm.get("fixed_xy") is not None else None
        fixed_rot = float(signed_number(pm.get("fixed_rotation_deg", 0.0), f"pads[{i}].fixed_rotation_deg"))
        allow_rot90 = bool(pm.get("allow_90_deg_rotation", False)) and fixed_xy is None

        v_x_idx: int | None = None
        v_rot_idx: int | None = None
        if fixed_xy is None:
            half_min = 0.5 * min(w, h) + max(0.0, setback)
            bx0, by0 = s_minx + half_min, s_miny + half_min
            bx1, by1 = s_maxx - half_min, s_maxy - half_min
            if pm.get("search_bounds_xy") is not None:
                sb = sequence(pm["search_bounds_xy"], f"pads[{i}].search_bounds_xy")
                (sx0, sy0), (sx1, sy1) = _xy(sb[0], "sb[0]"), _xy(sb[1], "sb[1]")
                bx0, by0 = max(bx0, sx0), max(by0, sy0)
                bx1, by1 = min(bx1, sx1), min(by1, sy1)
            if bx0 > bx1:
                bx0 = bx1 = 0.5 * (s_minx + s_maxx)
            if by0 > by1:
                by0 = by1 = 0.5 * (s_miny + s_maxy)
            v_x_idx = len(var_bounds)
            var_bounds.append((bx0, bx1))
            var_bounds.append((by0, by1))
            if allow_rot90:
                v_rot_idx = len(var_bounds)
                var_bounds.append((0.0, 1.0))

        inset_poly = site_poly.buffer(-setback) if setback > 0 else site_poly
        pad_idx_map[pid] = i
        pads_cfg.append({
            "id": pid,
            "w": w,
            "h": h,
            "height_z": hz,
            "setback": setback,
            "phase": phase,
            "fixed_xy": fixed_xy,
            "fixed_rot": fixed_rot,
            "v_x_idx": v_x_idx,
            "v_rot_idx": v_rot_idx,
            "inset_poly": inset_poly,
        })

    seps_cfg: list[dict[str, Any]] = []
    for i, rs in enumerate(sequence(spec.get("separations", []), "separations")):
        sm = mapping(rs, f"separations[{i}]")
        pa = text(sm.get("pad_a"), f"separations[{i}].pad_a")
        pb = text(sm.get("pad_b"), f"separations[{i}].pad_b")
        if pa not in pad_idx_map or pb not in pad_idx_map:
            raise InputError(f"separations[{i}] references unknown pad ({pa!r}, {pb!r})")
        min_d = float(signed_number(sm["min_distance"], "min_distance")) if sm.get("min_distance") is not None else 0.0
        max_d = float(signed_number(sm["max_distance"], "max_distance")) if sm.get("max_distance") is not None else None
        seps_cfg.append({
            "id": str(sm.get("id") or f"SEP_{pa}_{pb}"),
            "ia": pad_idx_map[pa],
            "ib": pad_idx_map[pb],
            "min_d": min_d,
            "max_d": max_d,
        })

    # Implicit non-overlap between all distinct pads unless explicitly allowed
    explicit_pairs = {(min(s["ia"], s["ib"]), max(s["ia"], s["ib"])) for s in seps_cfg}
    min_default_gap = float(signed_number(spec.get("default_pad_clearance", 0.5), "default_pad_clearance"))
    for ia in range(len(pads_cfg)):
        for ib in range(ia + 1, len(pads_cfg)):
            if (ia, ib) not in explicit_pairs and min_default_gap >= 0:
                seps_cfg.append({
                    "id": f"CLEAR_{pads_cfg[ia]['id']}_{pads_cfg[ib]['id']}",
                    "ia": ia,
                    "ib": ib,
                    "min_d": min_default_gap,
                    "max_d": None,
                })

    pt_dists_cfg: list[dict[str, Any]] = []
    for i, rpd in enumerate(sequence(spec.get("point_distances", []), "point_distances")):
        pdm = mapping(rpd, f"point_distances[{i}]")
        pid = text(pdm.get("pad"), f"point_distances[{i}].pad")
        if pid not in pad_idx_map:
            raise InputError(f"point_distances[{i}] unknown pad {pid!r}")
        if pdm.get("polyline_xy") is not None:
            pts = [_xy(p, "pt") for p in sequence(pdm["polyline_xy"], f"point_distances[{i}].polyline_xy")]
            ref_geom = LineString(pts) if len(pts) >= 2 else Point(pts[0])
        else:
            ref_geom = Point(_xy(pdm.get("point_xy"), f"point_distances[{i}].point_xy"))
        pt_dists_cfg.append({
            "id": str(pdm.get("id") or f"DIST_{pid}_{i + 1}"),
            "ip": pad_idx_map[pid],
            "geom": ref_geom,
            "min_d": float(signed_number(pdm["min_distance"], "min_d")) if pdm.get("min_distance") is not None else None,
            "max_d": float(signed_number(pdm["max_distance"], "max_d")) if pdm.get("max_distance") is not None else None,
        })

    corridors_cfg: list[dict[str, Any]] = []
    for i, rc in enumerate(sequence(spec.get("corridors", []), "corridors")):
        cm = mapping(rc, f"corridors[{i}]")
        cid = text(cm.get("id", f"CORR_{i + 1}"), f"corridors[{i}].id")
        from_pad = pad_idx_map[text(cm["from_pad"], "from_pad")] if cm.get("from_pad") is not None else None
        from_xy = _xy(cm["from_xy"], f"corridors[{i}].from_xy") if cm.get("from_xy") is not None else None
        to_pad = pad_idx_map[text(cm["to_pad"], "to_pad")] if cm.get("to_pad") is not None else None
        to_xy = _xy(cm["to_xy"], f"corridors[{i}].to_xy") if cm.get("to_xy") is not None else None
        if from_pad is None and from_xy is None:
            raise InputError(f"corridors[{i}] requires from_pad or from_xy")
        if to_pad is None and to_xy is None:
            raise InputError(f"corridors[{i}] requires to_pad or to_xy")
        raw_avoid = cm.get("avoid_pads", "ALL_OTHER")
        if raw_avoid == "ALL_OTHER":
            avoid_idxs = [k for k in range(len(pads_cfg)) if k not in {from_pad, to_pad}]
        else:
            avoid_idxs = [pad_idx_map[text(p, "avoid_pads item")] for p in sequence(raw_avoid, f"corridors[{i}].avoid_pads")]
        reach_checks = []
        for ri, rchk in enumerate(sequence(cm.get("pad_reach_checks", []), f"corridors[{i}].pad_reach_checks")):
            rm = mapping(rchk, "pad_reach_check")
            rpad = text(rm.get("pad"), "pad")
            if rpad not in pad_idx_map:
                raise InputError(f"corridors[{i}].pad_reach_checks[{ri}] unknown pad {rpad!r}")
            reach_checks.append({
                "id": str(rm.get("id") or f"REACH_{cid}_{rpad}"),
                "ip": pad_idx_map[rpad],
                "max_d": float(number(rm.get("max_distance"), "max_distance")),
            })
        corridors_cfg.append({
            "id": cid,
            "from_pad": from_pad,
            "from_xy": from_xy,
            "to_pad": to_pad,
            "to_xy": to_xy,
            "max_len": float(number(cm["max_length"], "max_length")) if cm.get("max_length") is not None else None,
            "clearance": float(signed_number(cm.get("clearance", 0.5), "clearance")),
            "avoid_idxs": avoid_idxs,
            "avoid_exclusions": bool(cm.get("avoid_exclusions", True)),
            "reach_checks": reach_checks,
        })

    los_cfg: list[dict[str, Any]] = []
    for i, rl in enumerate(sequence(spec.get("los_screening", []), "los_screening")):
        lm = mapping(rl, f"los_screening[{i}]")
        lid = str(lm.get("id") or f"LOS_{i + 1}")
        src_pad = pad_idx_map[text(lm["source_pad"], "source_pad")] if lm.get("source_pad") is not None else None
        src_xy = _xy(lm["source_xy"], "source_xy") if lm.get("source_xy") is not None else None
        if src_pad is None and src_xy is None:
            raise InputError(f"los_screening[{i}] requires source_pad or source_xy")
        rec_xy = _xy(lm.get("receiver_xy"), f"los_screening[{i}].receiver_xy")
        barriers = [pad_idx_map[text(b, "barrier_pads item")] for b in sequence(lm.get("barrier_pads"), f"los_screening[{i}].barrier_pads")]
        if not barriers:
            raise InputError(f"los_screening[{i}] requires non-empty barrier_pads")
        los_cfg.append({
            "id": lid,
            "src_pad": src_pad,
            "src_xy": src_xy,
            "src_z": float(signed_number(lm.get("source_z", 2.0), "source_z")),
            "rec_xy": rec_xy,
            "rec_z": float(signed_number(lm.get("receiver_z", 1.5), "receiver_z")),
            "barriers": barriers,
            "min_excess_z": float(signed_number(lm.get("min_barrier_excess_z", 0.0), "min_barrier_excess_z")),
        })

    obj_cfg = mapping(spec.get("objective", {}), "objective")
    w_corr = float(signed_number(obj_cfg.get("minimize_corridor_lengths_weight", 1.0), "minimize_corridor_lengths_weight"))
    w_comp = float(signed_number(obj_cfg.get("compact_pads_weight", 0.02), "compact_pads_weight"))
    site_cx, site_cy = site_poly.centroid.x, site_poly.centroid.y

    pad_excl_polys = [e["poly"] for e in exclusions if e["forbid_pads"]]
    corr_excl_polys = [e["poly"] for e in exclusions if e["forbid_corridors"]]

    def _signed_site_clearance(poly: Polygon) -> float:
        if site_poly.contains(poly):
            return float(site_poly.boundary.distance(poly))
        overhang_pts = [
            float(Point(c).distance(site_poly))
            for c in poly.exterior.coords
            if not site_poly.covers(Point(c))
        ]
        lin_over = max(overhang_pts, default=0.0)
        area_over = math.sqrt(max(0.0, float(poly.difference(site_poly).area)))
        return -max(lin_over, area_over)

    def decode_and_evaluate(vec: np.ndarray, *, full_report: bool = False) -> tuple[float, dict[str, Any] | None]:
        polys: list[Polygon] = []
        centers: list[tuple[float, float]] = []
        rots: list[float] = []
        corners_all: list[list[list[float]]] = []

        for p in pads_cfg:
            if p["fixed_xy"] is not None:
                cx, cy = p["fixed_xy"]
                rot = p["fixed_rot"]
            else:
                vi = p["v_x_idx"]
                cx, cy = float(vec[vi]), float(vec[vi + 1])
                rot = (p["fixed_rot"] + 90.0) if (p["v_rot_idx"] is not None and vec[p["v_rot_idx"]] >= 0.5) else p["fixed_rot"]
            poly, crn = _pad_box_poly(cx, cy, p["w"], p["h"], rot)
            polys.append(poly)
            centers.append((cx, cy))
            rots.append(rot)
            corners_all.append(crn)

        hard_viol = 0.0
        soft_cost = 0.0
        audit: list[dict[str, Any]] = []

        # 1. Boundary setback containment
        for i, p in enumerate(pads_cfg):
            inset = p["inset_poly"]
            if inset.is_empty:
                viol = 10.0
            elif inset.contains(polys[i]):
                viol = 0.0
            else:
                diff = polys[i].difference(inset)
                viol = math.sqrt(max(0.0, float(diff.area))) + float(polys[i].centroid.distance(inset))
            hard_viol += viol
            soft_cost += w_comp * math.hypot(centers[i][0] - site_cx, centers[i][1] - site_cy)
            if full_report:
                b_clr = _signed_site_clearance(polys[i])
                audit.append({
                    "id": f"SETBACK_{p['id']}",
                    "kind": "boundary_setback",
                    "observed": round(b_clr, 4),
                    "limit": f">= {p['setback']}",
                    "margin": round(b_clr - p["setback"], 4),
                    "passed": viol <= 1e-4,
                })

        # 2. Exclusion zones
        for i, p in enumerate(pads_cfg):
            for ex in exclusions:
                if not ex["forbid_pads"]:
                    continue
                if polys[i].intersects(ex["poly"]):
                    inter = polys[i].intersection(ex["poly"])
                    area_v = float(inter.area)
                    if area_v > 1e-7:
                        pen = math.sqrt(area_v) + 0.5
                        hard_viol += pen
                        if full_report:
                            audit.append({
                                "id": f"EXCL_{p['id']}_{ex['id']}",
                                "kind": "exclusion_zone",
                                "observed": round(-math.sqrt(area_v), 4),
                                "limit": "> 0 (no overlap)",
                                "margin": round(-math.sqrt(area_v), 4),
                                "passed": False,
                            })
                        continue
                if full_report:
                    d_ex = float(polys[i].distance(ex["poly"]))
                    audit.append({
                        "id": f"EXCL_{p['id']}_{ex['id']}",
                        "kind": "exclusion_zone",
                        "observed": round(d_ex, 4),
                        "limit": ">= 0",
                        "margin": round(d_ex, 4),
                        "passed": True,
                    })

        # 3. Pairwise separations (and non-overlap)
        for s in seps_cfg:
            pa, pb = polys[s["ia"]], polys[s["ib"]]
            d = float(pa.distance(pb))
            overlap_pen = 0.0
            if d <= 1e-7 and pa.intersects(pb):
                ov_area = float(pa.intersection(pb).area)
                if ov_area > 1e-7:
                    overlap_pen = math.sqrt(ov_area) + 0.5
            signed_d = -overlap_pen if overlap_pen > 0 else d
            if signed_d < s["min_d"]:
                hard_viol += (s["min_d"] - signed_d)
            if s["max_d"] is not None and d > s["max_d"]:
                hard_viol += (d - s["max_d"])
            if full_report and not s["id"].startswith("CLEAR_"):
                ok = signed_d >= s["min_d"] - 1e-4 and (s["max_d"] is None or d <= s["max_d"] + 1e-4)
                margin = min(
                    signed_d - s["min_d"],
                    (s["max_d"] - d) if s["max_d"] is not None else math.inf,
                )
                audit.append({
                    "id": s["id"],
                    "kind": "separation",
                    "observed": round(signed_d, 4),
                    "limit": f"[{s['min_d']}, {s['max_d'] if s['max_d'] is not None else 'inf'}]",
                    "margin": round(margin, 4),
                    "passed": ok,
                })
            elif full_report and signed_d < s["min_d"] - 1e-4:
                audit.append({
                    "id": s["id"],
                    "kind": "pad_overlap" if overlap_pen > 0 else "pad_clearance",
                    "observed": round(signed_d, 4),
                    "limit": f">= {s['min_d']}",
                    "margin": round(signed_d - s["min_d"], 4),
                    "passed": False,
                })

        # 4. Point / polyline distances
        for pd in pt_dists_cfg:
            d = float(polys[pd["ip"]].distance(pd["geom"]))
            v_min = max(0.0, pd["min_d"] - d) if pd["min_d"] is not None else 0.0
            v_max = max(0.0, d - pd["max_d"]) if pd["max_d"] is not None else 0.0
            hard_viol += v_min + v_max
            if full_report:
                margin = min(
                    (d - pd["min_d"]) if pd["min_d"] is not None else math.inf,
                    (pd["max_d"] - d) if pd["max_d"] is not None else math.inf,
                )
                audit.append({
                    "id": pd["id"],
                    "kind": "point_or_line_distance",
                    "observed": round(d, 4),
                    "limit": f"[{pd['min_d'] or 0.0}, {pd['max_d'] if pd['max_d'] is not None else 'inf'}]",
                    "margin": round(0.0 if margin == math.inf else margin, 4),
                    "passed": (v_min + v_max) <= 1e-4,
                })

        # 5. LOS acoustic / visual barrier screening
        for lc in los_cfg:
            sx, sy = centers[lc["src_pad"]] if lc["src_pad"] is not None else lc["src_xy"]
            rx, ry = lc["rec_xy"]
            ray = LineString([(sx, sy), (rx, ry)])
            ray_len = max(float(ray.length), 1e-6)
            best_z_margin = -math.inf
            best_lat_dist = math.inf
            screened = False
            for bi in lc["barriers"]:
                bpoly = polys[bi]
                bh = pads_cfg[bi]["height_z"]
                if bpoly.intersects(ray):
                    inter = bpoly.intersection(ray)
                    coords = shapely.get_coordinates(inter)
                    sample_pts = (
                        [(float(xy[0]), float(xy[1])) for xy in coords]
                        if len(coords)
                        else [(float(inter.centroid.x), float(inter.centroid.y))]
                    )
                    z_m = -math.inf
                    for px, py in sample_pts:
                        t = min(1.0, max(0.0, math.hypot(px - sx, py - sy) / ray_len))
                        z_los = lc["src_z"] + t * (lc["rec_z"] - lc["src_z"]) + lc["min_excess_z"]
                        z_m = max(z_m, bh - z_los)
                    best_z_margin = max(best_z_margin, z_m)
                    best_lat_dist = 0.0
                    if z_m >= -1e-4:
                        screened = True
                else:
                    best_lat_dist = min(best_lat_dist, float(bpoly.distance(ray)))
            if not screened:
                if best_lat_dist == 0.0 and best_z_margin > -math.inf:
                    hard_viol += abs(best_z_margin) + 0.5
                else:
                    hard_viol += best_lat_dist + 0.5
            if full_report:
                audit.append({
                    "id": lc["id"],
                    "kind": "los_screening",
                    "observed": round(best_z_margin if best_lat_dist == 0.0 else -best_lat_dist, 4),
                    "limit": ">= 0.0 m above sightline",
                    "margin": round(best_z_margin if best_lat_dist == 0.0 else -best_lat_dist, 4),
                    "passed": screened,
                })

        # 6. Obstacle-avoiding corridors (utilities & roads)
        corr_reports: list[dict[str, Any]] = []
        for cc in corridors_cfg:
            p0 = centers[cc["from_pad"]] if cc["from_pad"] is not None else cc["from_xy"]
            p1 = centers[cc["to_pad"]] if cc["to_pad"] is not None else cc["to_xy"]
            obs_list = [polys[k] for k in cc["avoid_idxs"]]
            if cc["avoid_exclusions"]:
                obs_list.extend(corr_excl_polys)
            # Snap start/end outside source/dest pad boundaries toward each other (safe for LineString/MultiPoint intersections)
            if cc["from_pad"] is not None and p0 != p1:
                seg01 = LineString([p0, p1])
                b_inter = polys[cc["from_pad"]].boundary.intersection(seg01)
                if not b_inter.is_empty:
                    pt_b = nearest_points(b_inter, Point(p1))[0]
                    p0 = (float(pt_b.x), float(pt_b.y))
            if cc["to_pad"] is not None and p0 != p1:
                seg01 = LineString([p0, p1])
                b_inter = polys[cc["to_pad"]].boundary.intersection(seg01)
                if not b_inter.is_empty:
                    pt_b = nearest_points(b_inter, Point(p0))[0]
                    p1 = (float(pt_b.x), float(pt_b.y))

            wpts, r_len, cross_pen = _shortest_corridor_2d(p0, p1, obs_list, site_poly, cc["clearance"])
            hard_viol += cross_pen
            soft_cost += w_corr * r_len
            if cc["max_len"] is not None and r_len > cc["max_len"]:
                hard_viol += (r_len - cc["max_len"])
            route_geom = LineString(wpts) if len(wpts) >= 2 else Point(wpts[0])
            for rchk in cc["reach_checks"]:
                rd = float(polys[rchk["ip"]].distance(route_geom))
                if rd > rchk["max_d"]:
                    hard_viol += (rd - rchk["max_d"])
                if full_report:
                    audit.append({
                        "id": rchk["id"],
                        "kind": "corridor_pad_reach",
                        "observed": round(rd, 4),
                        "limit": f"<= {rchk['max_d']}",
                        "margin": round(rchk["max_d"] - rd, 4),
                        "passed": rd <= rchk["max_d"] + 1e-4,
                    })
            if full_report:
                if cc["max_len"] is not None:
                    audit.append({
                        "id": f"LEN_{cc['id']}",
                        "kind": "corridor_max_length",
                        "observed": round(r_len, 4),
                        "limit": f"<= {cc['max_len']}",
                        "margin": round(cc["max_len"] - r_len, 4),
                        "passed": r_len <= cc["max_len"] + 1e-4 and cross_pen <= 1e-4,
                    })
                corr_reports.append({
                    "id": cc["id"],
                    "waypoints_xy": [[round(x, 4), round(y, 4)] for x, y in wpts],
                    "length": round(r_len, 4),
                    "max_length": cc["max_len"],
                    "slack": round((cc["max_len"] - r_len), 4) if cc["max_len"] is not None else None,
                    "crosses_forbidden": cross_pen > 1e-4,
                })

        _ = pad_excl_polys
        total_score = hard_viol * 10_000.0 + soft_cost
        if not full_report:
            return total_score, None

        pad_reports = []
        for i, p in enumerate(pads_cfg):
            b_clr = _signed_site_clearance(polys[i])
            pad_reports.append({
                "id": p["id"],
                "phase": p["phase"],
                "center_xy": [round(centers[i][0], 4), round(centers[i][1], 4)],
                "size_xy": [round(p["w"], 4), round(p["h"], 4)],
                "rotation_deg": round(rots[i], 3),
                "height_z": p["height_z"],
                "footprint_xy": [[round(x, 4), round(y, 4)] for x, y in corners_all[i]],
                "boundary_clearance": round(b_clr, 4),
            })

        failed = [a for a in audit if not a["passed"]]
        return total_score, {
            "status": "optimal" if not failed and hard_viol <= 1e-4 else "best_effort_infeasible",
            "mode": "site_layout_2d",
            "all_constraints_satisfied": not failed and hard_viol <= 1e-4,
            "hard_violation_total": round(hard_viol, 6),
            "soft_objective": round(soft_cost, 4),
            "pads": pad_reports,
            "corridors": corr_reports,
            "constraint_audit": audit,
            "failed_constraint_count": len(failed),
            "failed_constraints": failed,
        }

    if not var_bounds:
        _, rep = decode_and_evaluate(np.zeros(0, dtype=float), full_report=True)
        assert rep is not None
        return rep

    restarts = max(1, min(6, int(number(spec.get("restarts", 2), "restarts"))))
    maxiter = max(25, min(250, int(number(spec.get("max_iter", 65), "max_iter"))))
    base_seed = int(number(spec.get("seed", 42), "seed"))

    best_vec = np.array([0.5 * (lo + hi) for lo, hi in var_bounds], dtype=float)
    best_val, _ = decode_and_evaluate(best_vec, full_report=False)

    for r_idx in range(restarts):
        de_res = differential_evolution(
            lambda x: decode_and_evaluate(x, full_report=False)[0],
            bounds=var_bounds,
            maxiter=maxiter,
            popsize=max(7, min(12, 42 // max(1, len(var_bounds)))),
            seed=base_seed + r_idx * 97,
            polish=False,
            tol=1e-3,
            updating="deferred",
            workers=1,
        )
        cand_x = np.array(de_res.x, dtype=float)
        pol = minimize(
            lambda x: decode_and_evaluate(np.clip(x, [b[0] for b in var_bounds], [b[1] for b in var_bounds]), full_report=False)[0],
            cand_x,
            method="Powell",
            bounds=var_bounds,
            options={"maxiter": 100, "ftol": 1e-4},
        )
        pol_x = np.clip(np.array(pol.x, dtype=float), [b[0] for b in var_bounds], [b[1] for b in var_bounds])
        pol_val, pol_rep = decode_and_evaluate(pol_x, full_report=True)
        if pol_val < best_val:
            best_val = pol_val
            best_vec = pol_x
        if pol_rep is not None and pol_rep["all_constraints_satisfied"] and r_idx >= 1:
            break

    _, final_report = decode_and_evaluate(best_vec, full_report=True)
    assert final_report is not None
    return final_report


def solve_engineering_optimization(spec_data: Any) -> dict[str, Any]:
    """Dispatch serve-side global MILP or 2D parametric site/corridor optimization."""
    spec = mapping(spec_data, "spec")
    mode = str(spec.get("mode") or ("site_layout_2d" if ("pads" in spec or "site_boundary_xy" in spec or "site_bounds_xy" in spec) else "milp")).strip().lower()
    if mode in ("milp", "lp", "discrete", "linear"):
        return _solve_milp_mode(spec)
    if mode in ("site_layout_2d", "site_layout", "layout_2d"):
        return _solve_site_layout_2d_mode(spec)
    raise InputError(f"unsupported optimization mode {mode!r}; use 'milp' or 'site_layout_2d'")
