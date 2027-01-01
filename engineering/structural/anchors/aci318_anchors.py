"""General ACI 318 Ch. 17 concrete anchor group strength and tension-shear interaction checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


def _projected_span(count: int, spacing: float, edge_neg: float, edge_pos: float, half_cone: float) -> float:
    """Exact 1-D projected length of n equally spaced anchor cones bounded by two edges."""
    if count <= 1:
        return min(edge_neg, half_cone) + min(edge_pos, half_cone)
    return min(edge_neg, half_cone) + (count - 1) * min(spacing, 2.0 * half_cone) + min(edge_pos, half_cone)


def _overturning_demands(spec: dict[str, Any]) -> dict[str, Any]:
    """Compute rigid-base equipment overturning anchor tension and shear demands."""
    req = {"Fp_lb", "Wp_lb", "cg_height_in", "bolt_span_in", "tension_anchors_per_row", "total_anchors"}
    opt = {"dead_load_factor", "omega0", "vertical_seismic_ev_lb", "evidence"}
    check_keys(spec, req, req | opt, "overturning")
    Fp = number(spec["Fp_lb"], "overturning.Fp_lb", allow_zero=True)
    Wp = number(spec["Wp_lb"], "overturning.Wp_lb")
    h_cg = number(spec["cg_height_in"], "overturning.cg_height_in")
    span = number(spec["bolt_span_in"], "overturning.bolt_span_in")
    n_tens = number(spec["tension_anchors_per_row"], "overturning.tension_anchors_per_row")
    n_tot = number(spec["total_anchors"], "overturning.total_anchors")
    dl_factor = number(spec.get("dead_load_factor", 0.9), "overturning.dead_load_factor", allow_zero=True)
    omega0 = number(spec.get("omega0", 1.0), "overturning.omega0")
    Ev = number(spec.get("vertical_seismic_ev_lb", 0.0), "overturning.vertical_seismic_ev_lb", allow_zero=True)

    Fp_eff = Fp * omega0
    W_resisting = max(0.0, dl_factor * Wp - Ev)
    M_ot = Fp_eff * h_cg
    M_res = W_resisting * (0.5 * span)
    net_T_row = max(0.0, (M_ot - M_res) / span)
    return {
        "Fp_effective_lb": round(Fp_eff, 2),
        "resisting_dead_load_lb": round(W_resisting, 2),
        "overturning_moment_lb_in": round(M_ot, 2),
        "resisting_moment_lb_in": round(M_res, 2),
        "group_row_tension_Nua_lb": round(net_T_row, 2),
        "per_anchor_tension_Nua_lb": round(net_T_row / n_tens, 2),
        "total_shear_Vua_lb": round(Fp_eff, 2),
        "per_anchor_shear_Vua_lb": round(Fp_eff / n_tot, 2),
    }


def check_concrete_anchors_aci318(data: object) -> dict[str, Any]:
    """Verify cast-in or post-installed concrete anchors per ACI 318 Ch. 17."""
    data = mapping(data, "input")
    req = {"evidence", "anchor_type", "fc_psi", "hef_in", "da_in", "Ase_in2", "futa_psi", "ha_in"}
    opt = {
        "anchor_id", "cracked_concrete", "seismic_design", "lambda_a",
        "nx", "ny", "sx_in", "sy_in",
        "ca1_in", "ca2_neg_in", "ca2_pos_in", "ca1_back_in",
        "eN_in", "eV_in", "kc", "Np_single_lb", "Vsa_single_lb", "cac_in",
        "tau_bond_psi", "tau_cr_psi", "tau_uncr_psi", "phi_bond_N",
        "shear_parallel_to_ca1",
        "phi_sa_N", "phi_sa_V", "phi_cb_N", "phi_cb_V", "phi_p_N", "phi_cp_V",
        "Nua_group_lb", "Vua_group_lb", "overturning",
    }
    check_keys(data, req, req | opt, "input")

    evidence = text(data["evidence"], "evidence")
    anchor_id = text(data.get("anchor_id", "anchor_group"), "anchor_id")
    anchor_type = text(data["anchor_type"], "anchor_type").lower()
    if anchor_type not in ("cast_in", "post_installed"):
        raise InputError("anchor_type must be 'cast_in' or 'post_installed'")
    cracked = data.get("cracked_concrete", True)
    seismic = data.get("seismic_design", False)
    if not isinstance(cracked, bool) or not isinstance(seismic, bool):
        raise InputError("cracked_concrete and seismic_design must be booleans")

    fc = number(data["fc_psi"], "fc_psi")
    hef = number(data["hef_in"], "hef_in")
    da = number(data["da_in"], "da_in")
    Ase = number(data["Ase_in2"], "Ase_in2")
    futa = number(data["futa_psi"], "futa_psi")
    ha = number(data["ha_in"], "ha_in")
    lam = number(data.get("lambda_a", 1.0), "lambda_a")

    nx = data.get("nx", 1)
    ny = data.get("ny", 1)
    if isinstance(nx, bool) or not isinstance(nx, int) or nx < 1 or isinstance(ny, bool) or not isinstance(ny, int) or ny < 1:
        raise InputError("nx and ny must be positive integers")
    n_total = nx * ny
    sx = number(data.get("sx_in", 0.0), "sx_in", allow_zero=True)
    sy = number(data.get("sy_in", 0.0), "sy_in", allow_zero=True)
    if nx > 1 and sx <= 0:
        raise InputError("sx_in must be > 0 when nx > 1")
    if ny > 1 and sy <= 0:
        raise InputError("sy_in must be > 0 when ny > 1")

    large_edge = 10.0 * hef
    ca1 = number(data.get("ca1_in", large_edge), "ca1_in")
    ca1_back = number(data.get("ca1_back_in", large_edge), "ca1_back_in")
    ca2_neg = number(data.get("ca2_neg_in", large_edge), "ca2_neg_in")
    ca2_pos = number(data.get("ca2_pos_in", large_edge), "ca2_pos_in")
    eN = number(data.get("eN_in", 0.0), "eN_in", allow_zero=True)
    eV = number(data.get("eV_in", 0.0), "eV_in", allow_zero=True)

    # Default ACI 318 strength reduction factors (Condition B: no supplementary reinforcement)
    phi_sa_N = number(data.get("phi_sa_N", 0.75), "phi_sa_N")
    phi_sa_V = number(data.get("phi_sa_V", 0.65), "phi_sa_V")
    phi_cb_N = number(data.get("phi_cb_N", 0.70 if anchor_type == "cast_in" else 0.65), "phi_cb_N")
    phi_cb_V = number(data.get("phi_cb_V", 0.70), "phi_cb_V")
    phi_p_N = number(data.get("phi_p_N", 0.70 if anchor_type == "cast_in" else 0.65), "phi_p_N")
    phi_cp_V = number(data.get("phi_cp_V", 0.70), "phi_cp_V")
    kc = number(data.get("kc", 24.0 if anchor_type == "cast_in" else 17.0), "kc")
    seismic_factor = 0.75 if seismic else 1.0

    # --- TENSION ---
    Nsa = n_total * Ase * futa
    phi_Nsa = phi_sa_N * Nsa

    # Concrete breakout in tension (ACI 318 §17.6.2)
    edges = [ca1, ca1_back, ca2_neg, ca2_pos]
    close_edges = [c for c in edges if c < 1.5 * hef]
    hef_eff = hef
    hef_reduced = False
    if len(close_edges) >= 3:
        s_max = max(sx if nx > 1 else 0.0, sy if ny > 1 else 0.0)
        hef_eff = max(max(close_edges) / 1.5, s_max / 3.0)
        hef_reduced = hef_eff < hef

    ANc0 = 9.0 * (hef_eff ** 2)
    proj_x = _projected_span(nx, sx, ca1, ca1_back, 1.5 * hef_eff)
    proj_y = _projected_span(ny, sy, ca2_neg, ca2_pos, 1.5 * hef_eff)
    ANc = proj_x * proj_y
    Nb = kc * lam * math.sqrt(fc) * (hef_eff ** 1.5)
    ca_min = min(edges)
    psi_ed_N = 1.0 if ca_min >= 1.5 * hef_eff else (0.7 + 0.3 * ca_min / (1.5 * hef_eff))
    psi_ec_N = min(1.0, 1.0 / (1.0 + 2.0 * eN / (3.0 * hef_eff)))
    psi_c_N = 1.0 if cracked else (1.25 if anchor_type == "cast_in" else 1.4)
    if anchor_type == "post_installed" and not cracked and "cac_in" in data:
        cac = number(data["cac_in"], "cac_in")
        psi_cp_N = min(1.0, max(ca_min / cac, 1.5 * hef_eff / cac))
    else:
        psi_cp_N = 1.0
    Ncbg = (ANc / ANc0) * psi_ec_N * psi_ed_N * psi_c_N * psi_cp_N * Nb
    phi_Ncbg = phi_cb_N * seismic_factor * Ncbg

    # Pullout (optional ESR/cast-in value)
    phi_Npn = None
    pullout_info = None
    if "Np_single_lb" in data and data["Np_single_lb"] is not None:
        Np1 = number(data["Np_single_lb"], "Np_single_lb")
        psi_c_P = 1.0 if cracked else 1.4
        Npn_grp = n_total * psi_c_P * Np1
        phi_Npn = phi_p_N * seismic_factor * Npn_grp
        pullout_info = {"Np_single_lb": Np1, "psi_c_P": psi_c_P, "phi_Npn_group_lb": round(phi_Npn, 2)}

    tension_modes = {"steel_tension": phi_Nsa, "concrete_breakout_tension": phi_Ncbg}
    if phi_Npn is not None:
        tension_modes["concrete_pullout"] = phi_Npn

    # Adhesive bond strength in tension (ACI 318-19 §17.6.5)
    bond_info = None
    has_bond = any(k in data and data[k] is not None for k in ("tau_bond_psi", "tau_cr_psi", "tau_uncr_psi"))
    if has_bond:
        if "tau_bond_psi" in data and data["tau_bond_psi"] is not None:
            tau_k = number(data["tau_bond_psi"], "tau_bond_psi")
            tau_uncr_ref = number(data.get("tau_uncr_psi", tau_k), "tau_uncr_psi")
        elif cracked:
            if "tau_cr_psi" not in data or data["tau_cr_psi"] is None:
                raise InputError("cracked_concrete: true with adhesive bond requires tau_cr_psi or tau_bond_psi")
            tau_k = number(data["tau_cr_psi"], "tau_cr_psi")
            tau_uncr_ref = number(data.get("tau_uncr_psi", tau_k * 1.4), "tau_uncr_psi")
        else:
            if "tau_uncr_psi" not in data or data["tau_uncr_psi"] is None:
                raise InputError("cracked_concrete: false with adhesive bond requires tau_uncr_psi or tau_bond_psi")
            tau_k = number(data["tau_uncr_psi"], "tau_uncr_psi")
            tau_uncr_ref = tau_k
        c_na = 10.0 * da * math.sqrt(tau_uncr_ref / 1100.0)
        ana0 = 4.0 * (c_na ** 2)
        ana = _projected_span(nx, sx, ca1, ca1_back, c_na) * _projected_span(ny, sy, ca2_neg, ca2_pos, c_na)
        nba = lam * tau_k * math.pi * da * hef
        psi_ed_na = 1.0 if ca_min >= c_na else (0.7 + 0.3 * (ca_min / c_na))
        psi_ec_na = min(1.0, 1.0 / (1.0 + eN / c_na))
        nag = (ana / ana0) * psi_ec_na * psi_ed_na * nba
        phi_b_n = number(data.get("phi_bond_N", 0.65), "phi_bond_N")
        phi_nag = phi_b_n * seismic_factor * nag
        tension_modes["adhesive_bond_tension"] = phi_nag
        bond_info = {
            "tau_used_psi": tau_k,
            "c_Na_in": round(c_na, 3),
            "ANa_in2": round(ana, 2),
            "ANa0_in2": round(ana0, 2),
            "Nba_lb": round(nba, 2),
            "psi_ed_Na": round(psi_ed_na, 4),
            "phi_Nag_group_lb": round(phi_nag, 2),
        }

    gov_tension_mode = min(tension_modes, key=tension_modes.get)  # type: ignore[arg-type]
    phi_Nn = tension_modes[gov_tension_mode]

    # --- SHEAR ---
    if "Vsa_single_lb" in data and data["Vsa_single_lb"] is not None:
        Vsa = n_total * number(data["Vsa_single_lb"], "Vsa_single_lb")
    else:
        Vsa = n_total * 0.6 * Ase * futa
    phi_Vsa = phi_sa_V * Vsa

    # Concrete breakout in shear perpendicular to ca1 (ACI 318 §17.7.2)
    le = min(hef, 8.0 * da)
    Vb_a = 7.0 * ((le / da) ** 0.2) * math.sqrt(da) * lam * math.sqrt(fc) * (ca1 ** 1.5)
    Vb_b = 9.0 * lam * math.sqrt(fc) * (ca1 ** 1.5)
    Vb = min(Vb_a, Vb_b)
    AVc0 = 4.5 * (ca1 ** 2)
    width_v = _projected_span(ny, sy, ca2_neg, ca2_pos, 1.5 * ca1)
    depth_v = min(ha, 1.5 * ca1)
    AVc = width_v * depth_v
    ca2_min = min(ca2_neg, ca2_pos)
    psi_ed_V = 1.0 if ca2_min >= 1.5 * ca1 else (0.7 + 0.3 * ca2_min / (1.5 * ca1))
    psi_ec_V = min(1.0, 1.0 / (1.0 + 2.0 * eV / (3.0 * ca1)))
    psi_c_V = 1.0 if cracked else 1.4
    psi_h_V = max(1.0, math.sqrt((1.5 * ca1) / ha))
    par_edge = data.get("shear_parallel_to_ca1", False)
    if not isinstance(par_edge, bool):
        raise InputError("shear_parallel_to_ca1 must be a boolean")
    if par_edge:
        # ACI 318-19 §17.7.2.1(c): shear parallel to edge permits 2x Vcbg with psi_ed_V = 1.0
        Vcbg = 2.0 * (AVc / AVc0) * psi_ec_V * 1.0 * psi_c_V * psi_h_V * Vb
    else:
        Vcbg = (AVc / AVc0) * psi_ec_V * psi_ed_V * psi_c_V * psi_h_V * Vb
    phi_Vcbg = phi_cb_V * Vcbg

    # Concrete pryout (ACI 318 §17.7.3; §17.7.3.1b uses min(Nag, Ncbg) for adhesive anchors)
    kcp = 1.0 if hef_eff < 2.5 else 2.0
    Vcp = kcp * (min(nag, Ncbg) if bond_info is not None else Ncbg)
    phi_Vcp = phi_cp_V * Vcp

    shear_modes = {
        "steel_shear": phi_Vsa,
        "concrete_breakout_shear": phi_Vcbg,
        "concrete_pryout": phi_Vcp,
    }
    gov_shear_mode = min(shear_modes, key=shear_modes.get)  # type: ignore[arg-type]
    phi_Vn = shear_modes[gov_shear_mode]

    # --- DEMANDS & INTERACTION ---
    ot_res = _overturning_demands(mapping(data["overturning"], "overturning")) if "overturning" in data else None
    Nua = number(data["Nua_group_lb"], "Nua_group_lb", allow_zero=True) if "Nua_group_lb" in data else (
        ot_res["group_row_tension_Nua_lb"] if ot_res is not None else None
    )
    Vua = number(data["Vua_group_lb"], "Vua_group_lb", allow_zero=True) if "Vua_group_lb" in data else (
        ot_res["total_shear_Vua_lb"] if ot_res is not None else None
    )

    interaction = None
    if Nua is not None or Vua is not None:
        rN = (Nua / phi_Nn) if Nua is not None else 0.0
        rV = (Vua / phi_Vn) if Vua is not None else 0.0
        # ACI 318 §17.8: linear <= 1.2 (exempt if either ratio <= 0.2) and ACI 318-19 5/3 power law <= 1.0
        power_val = (rN ** (5.0 / 3.0)) + (rV ** (5.0 / 3.0))
        linear_val = rN + rV
        linear_pass = (rN <= 1.0 and rV <= 1.0) and (rN <= 0.2 or rV <= 0.2 or linear_val <= 1.2)
        power_pass = (rN <= 1.0 and rV <= 1.0) and (power_val <= 1.0)
        interaction = {
            "Nua_group_lb": Nua,
            "Vua_group_lb": Vua,
            "tension_dcr": round(rN, 4),
            "shear_dcr": round(rV, 4),
            "linear_sum": round(linear_val, 4),
            "linear_status": "pass" if linear_pass else "fail",
            "power_5_3_sum": round(power_val, 4),
            "power_5_3_status": "pass" if power_pass else "fail",
        }

    return {
        "status": "partial",
        "anchor_id": anchor_id,
        "evidence": evidence,
        "anchor_type": anchor_type,
        "n_total": n_total,
        "cracked_concrete": cracked,
        "seismic_design": seismic,
        "seismic_reduction_factor": seismic_factor,
        "hef_effective_in": round(hef_eff, 4),
        "hef_reduced_for_3_edges": hef_reduced,
        "overturning_demands": ot_res,
        "tension": {
            "phi_Nsa_lb": round(phi_Nsa, 2),
            "ANc_in2": round(ANc, 2), "ANc0_in2": round(ANc0, 2),
            "Nb_lb": round(Nb, 2), "psi_ed_N": round(psi_ed_N, 4),
            "psi_ec_N": round(psi_ec_N, 4), "psi_c_N": psi_c_N, "psi_cp_N": round(psi_cp_N, 4),
            "phi_Ncbg_lb": round(phi_Ncbg, 2),
            "pullout": pullout_info,
            "adhesive_bond": bond_info,
            "governing_mode": gov_tension_mode,
            "phi_Nn_lb": round(phi_Nn, 2),
        },
        "shear": {
            "phi_Vsa_lb": round(phi_Vsa, 2),
            "AVc_in2": round(AVc, 2), "AVc0_in2": round(AVc0, 2),
            "Vb_lb": round(Vb, 2), "psi_ed_V": round(psi_ed_V, 4),
            "psi_ec_V": round(psi_ec_V, 4), "psi_c_V": psi_c_V, "psi_h_V": round(psi_h_V, 4),
            "phi_Vcbg_lb": round(phi_Vcbg, 2),
            "kcp": kcp, "phi_Vcp_lb": round(phi_Vcp, 2),
            "governing_mode": gov_shear_mode,
            "phi_Vn_lb": round(phi_Vn, 2),
        },
        "interaction": interaction,
        "limitations": (
            "Applies ACI 318 Ch. 17 steel, concrete breakout, optional pullout, pryout and tension-shear interaction "
            "(both linear §17.8 and 5/3 power law). Side-face blowout, adhesive bond strength (Na), shear parallel to edge, "
            "rear-row shear redistribution, and ductile seismic yielding criteria (§17.10.5.3) require separate verification "
            "against the specific ICC-ES ESR report and project criteria."
        ),
    }
