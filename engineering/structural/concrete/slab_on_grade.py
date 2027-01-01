"""General Westergaard / PCA / ACI 360 concrete slab-on-grade flexural stress and punching checker."""

from __future__ import annotations

import math
from typing import Any

from scipy.special import kei, keip, ker

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _kelvin_adjacent_stress_psi(p_adj_lb: float, spacing_in: float, ell_in: float, h_in: float, nu: float) -> tuple[float, float]:
    """Exact Timoshenko-Westergaard interior plate tangential stress & deflection at offset spacing_in from p_adj_lb."""
    if p_adj_lb <= 0.0 or spacing_in <= 1e-6:
        return 0.0, 0.0
    x = spacing_in / ell_in
    if x > 6.0:
        return 0.0, 0.0
    ker_x = float(ker(x))
    keip_x = float(keip(x))
    kei_x = float(kei(x))
    m_rad = (p_adj_lb / (2.0 * math.pi)) * (ker_x - ((1.0 - nu) / x) * keip_x)
    m_theta = (p_adj_lb / (2.0 * math.pi)) * (nu * ker_x + ((1.0 - nu) / x) * keip_x)
    m_pos = max(0.0, m_rad, m_theta)
    # D = E*h^3 / (12*(1-nu^2)) = k * ell^4 => w(x) = -(P / (2*pi*k*ell^2)) * kei(x)
    return (6.0 * m_pos) / (h_in ** 2), -kei_x / (2.0 * math.pi)


def _dowel_joint_check(spec: dict[str, Any], fc_psi: float, ell_in: float) -> dict[str, Any]:
    """Friberg / ACI 360R-10 construction-joint round dowel concrete bearing & steel shear check."""
    req = {"dowel_diameter_in", "dowel_spacing_in", "transferred_load_lb"}
    opt = {"joint_opening_in", "fy_dowel_psi", "dowel_support_modulus_pci", "Es_psi", "evidence"}
    check_keys(spec, req, req | opt, "dowel_joint")
    db = number(spec["dowel_diameter_in"], "dowel_joint.dowel_diameter_in")
    sd = number(spec["dowel_spacing_in"], "dowel_joint.dowel_spacing_in")
    pt = number(spec["transferred_load_lb"], "dowel_joint.transferred_load_lb")
    zj = number(spec.get("joint_opening_in", 0.125), "dowel_joint.joint_opening_in", allow_zero=True)
    fy = number(spec.get("fy_dowel_psi", 60000.0), "dowel_joint.fy_dowel_psi")
    kd = number(spec.get("dowel_support_modulus_pci", 1500000.0), "dowel_joint.dowel_support_modulus_pci")
    es = number(spec.get("Es_psi", 29000000.0), "dowel_joint.Es_psi")

    le_grp = 1.8 * ell_in
    n_side = int(le_grp // sd)
    n_eff = 1.0 + 2.0 * sum(max(0.0, 1.0 - (i * sd) / le_grp) for i in range(1, n_side + 1))
    pd_crit = pt / n_eff
    id_in4 = (math.pi / 64.0) * (db ** 4)
    beta_d = ((kd * db) / (4.0 * es * id_in4)) ** 0.25
    sigma_brg = (kd * pd_crit * (2.0 + beta_d * zj)) / (4.0 * (beta_d ** 3) * es * id_in4)
    sigma_allow = max(0.4, (4.0 - db) / 3.0) * fc_psi
    area_d = 0.25 * math.pi * (db ** 2)
    phi_vs = 0.75 * 0.60 * fy * area_d
    return {
        "effective_engaged_dowels": round(n_eff, 3),
        "critical_dowel_load_lb": round(pd_crit, 2),
        "concrete_bearing_stress_psi": round(sigma_brg, 1),
        "allowable_bearing_stress_psi": round(sigma_allow, 1),
        "bearing_dcr": round(sigma_brg / sigma_allow, 4),
        "bearing_status": "pass" if sigma_brg <= sigma_allow else "fail",
        "phi_Vs_dowel_shear_lb": round(phi_vs, 1),
        "shear_dcr": round(pd_crit / phi_vs, 4),
        "shear_status": "pass" if pd_crit <= phi_vs else "fail",
    }


def check_slab_on_grade(data: object) -> dict[str, Any]:
    """Verify concrete slab-on-grade flexural stresses (interior/edge/corner), deflection and punching shear."""
    data = mapping(data, "input")
    req = {"evidence", "thickness_in", "fc_psi", "subgrade_k_pci", "load_cases"}
    opt = {
        "slab_id", "Ec_psi", "poisson_ratio", "modulus_of_rupture_psi", "fr_factor",
        "fiber_Re3_pct", "safety_factor", "joint_load_transfer_fraction",
        "lambda_concrete", "phi_shear", "effective_depth_ratio", "dowel_joint",
    }
    check_keys(data, req, req | opt, "input")
    evidence = text(data["evidence"], "evidence")
    slab_id = text(data.get("slab_id", "slab_on_grade"), "slab_id")
    h = number(data["thickness_in"], "thickness_in")
    fc = number(data["fc_psi"], "fc_psi")
    k = number(data["subgrade_k_pci"], "subgrade_k_pci")
    nu = number(data.get("poisson_ratio", 0.15), "poisson_ratio", allow_zero=True)
    if nu >= 0.5:
        raise InputError("poisson_ratio must be < 0.5")
    Ec = number(data["Ec_psi"], "Ec_psi") if "Ec_psi" in data else 57000.0 * math.sqrt(fc)
    fr_factor = number(data.get("fr_factor", 7.5), "fr_factor")
    fr_plain = number(data["modulus_of_rupture_psi"], "modulus_of_rupture_psi") if "modulus_of_rupture_psi" in data else fr_factor * math.sqrt(fc)
    re3 = number(data.get("fiber_Re3_pct", 0.0), "fiber_Re3_pct", allow_zero=True)
    fr_eff = fr_plain * (1.0 + re3 / 100.0)
    sf = number(data.get("safety_factor", 1.7), "safety_factor")
    allowable_stress = fr_eff / sf
    lte = number(data.get("joint_load_transfer_fraction", 0.0), "joint_load_transfer_fraction", allow_zero=True)
    if lte > 0.5:
        raise InputError("joint_load_transfer_fraction must be between 0 and 0.5 (fraction of load transferred across joint)")
    lam = number(data.get("lambda_concrete", 1.0), "lambda_concrete")
    phi_v = number(data.get("phi_shear", 0.75), "phi_shear")
    d_ratio = number(data.get("effective_depth_ratio", 0.85), "effective_depth_ratio")
    d_eff = h * d_ratio

    # Radius of relative stiffness ell = [Ec * h^3 / (12 * (1 - nu^2) * k)]^(1/4)
    ell = ((Ec * (h ** 3)) / (12.0 * (1.0 - nu ** 2) * k)) ** 0.25

    cases_raw = sequence(data["load_cases"], "load_cases")
    if not cases_raw:
        raise InputError("load_cases must not be empty")

    results: list[dict[str, Any]] = []
    for idx, raw in enumerate(cases_raw):
        lbl = f"load_cases[{idx}]"
        item = mapping(raw, lbl)
        c_req = {"id", "load_lb"}
        c_opt = {
            "location", "contact_area_in2", "contact_width_in", "contact_length_in",
            "tire_pressure_psi", "load_factor_punching", "joint_load_transfer_fraction",
            "adjacent_loads", "evidence",
        }
        check_keys(item, c_req, c_req | c_opt, lbl)
        cid = text(item["id"], f"{lbl}.id")
        P = number(item["load_lb"], f"{lbl}.load_lb")
        loc = text(item.get("location", "interior"), f"{lbl}.location").lower()
        if loc not in ("interior", "edge", "corner", "all"):
            raise InputError(f"{lbl}.location must be interior, edge, corner or all")

        if "contact_area_in2" in item:
            area = number(item["contact_area_in2"], f"{lbl}.contact_area_in2")
            cx = cy = math.sqrt(area)
        elif "contact_width_in" in item and "contact_length_in" in item:
            cx = number(item["contact_width_in"], f"{lbl}.contact_width_in")
            cy = number(item["contact_length_in"], f"{lbl}.contact_length_in")
            area = cx * cy
        elif "tire_pressure_psi" in item:
            tp = number(item["tire_pressure_psi"], f"{lbl}.tire_pressure_psi")
            area = P / tp
            cx = cy = math.sqrt(area)
        else:
            raise InputError(f"{lbl} requires contact_area_in2, contact_width_in+contact_length_in, or tire_pressure_psi")

        a = math.sqrt(area / math.pi)
        b = (math.sqrt(1.6 * (a ** 2) + (h ** 2)) - 0.675 * h) if a < 1.724 * h else a
        ratio_lb = max(ell / max(b, 1e-6), 1.0001)

        # Westergaard flexural stresses (psi)
        sigma_int = (0.316 * P / (h ** 2)) * (4.0 * math.log10(ratio_lb) + 1.069)
        sigma_edge_free = (0.572 * P / (h ** 2)) * (4.0 * math.log10(ratio_lb) + 0.359)
        case_lte = number(item["joint_load_transfer_fraction"], f"{lbl}.joint_load_transfer_fraction", allow_zero=True) if "joint_load_transfer_fraction" in item else lte
        if case_lte > 0.5:
            raise InputError(f"{lbl}.joint_load_transfer_fraction must be <= 0.5")
        sigma_edge_joint = sigma_edge_free * (1.0 - case_lte)
        sigma_corner_free = (3.0 * P / (h ** 2)) * max(0.0, 1.0 - ((a * math.sqrt(2.0) / ell) ** 0.6))
        sigma_corner_joint = sigma_corner_free * (1.0 - case_lte)

        # Elastic subgrade deflections (Westergaard)
        delta_int = P / (8.0 * k * (ell ** 2))
        delta_edge = 0.431 * P / (k * (ell ** 2)) * (1.0 - case_lte)

        # Optional superposition of closely spaced adjacent rack posts or dual forklift wheels (< 2.5 * ell)
        adj_stress_add = 0.0
        adj_defl_add = 0.0
        if "adjacent_loads" in item:
            for a_idx, raw_a in enumerate(sequence(item["adjacent_loads"], f"{lbl}.adjacent_loads")):
                a_item = mapping(raw_a, f"{lbl}.adjacent_loads[{a_idx}]")
                check_keys(a_item, {"load_lb", "spacing_in"}, {"id", "load_lb", "spacing_in"}, f"{lbl}.adjacent_loads[{a_idx}]")
                pa = number(a_item["load_lb"], f"{lbl}.adjacent_loads[{a_idx}].load_lb", allow_zero=True)
                sa = number(a_item["spacing_in"], f"{lbl}.adjacent_loads[{a_idx}].spacing_in")
                ds_psi, dw_fac = _kelvin_adjacent_stress_psi(pa, sa, ell, h, nu)
                adj_stress_add += ds_psi
                adj_defl_add += (pa / (k * (ell ** 2))) * dw_fac
            sigma_int += adj_stress_add
            sigma_edge_free += adj_stress_add
            sigma_edge_joint += adj_stress_add * (1.0 - case_lte)
            delta_int += adj_defl_add
            delta_edge += adj_defl_add * (1.0 - case_lte)

        # Punching shear check (ACI 318 §22.6.5, interior 4-sided perimeter)
        lf_punch = number(item.get("load_factor_punching", 1.6), f"{lbl}.load_factor_punching")
        Vu = P * lf_punch
        b0 = 2.0 * (cx + d_eff) + 2.0 * (cy + d_eff)
        beta_c = max(cx, cy) / min(cx, cy)
        vc_psi = min(4.0, 2.0 + 4.0 / beta_c) * lam * math.sqrt(fc)
        phi_Vc = phi_v * vc_psi * b0 * d_eff

        if loc == "interior":
            gov_stress = sigma_int
        elif loc == "edge":
            gov_stress = sigma_edge_joint
        elif loc == "corner":
            gov_stress = sigma_corner_joint
        else:
            gov_stress = max(sigma_int, sigma_edge_joint, sigma_corner_joint)

        dcr_flex = gov_stress / allowable_stress
        dcr_punch = Vu / phi_Vc
        results.append({
            "id": cid,
            "location": loc,
            "load_lb": P,
            "contact_area_in2": round(area, 3),
            "contact_radius_a_in": round(a, 4),
            "westergaard_b_in": round(b, 4),
            "stress_interior_psi": round(sigma_int, 2),
            "stress_edge_free_psi": round(sigma_edge_free, 2),
            "stress_edge_with_lte_psi": round(sigma_edge_joint, 2),
            "stress_corner_free_psi": round(sigma_corner_free, 2),
            "stress_corner_with_lte_psi": round(sigma_corner_joint, 2),
            "governing_stress_psi": round(gov_stress, 2),
            "actual_safety_factor": round(fr_eff / gov_stress, 3) if gov_stress > 0 else None,
            "flexural_dcr": round(dcr_flex, 4),
            "flexural_status": "pass" if dcr_flex <= 1.0 else "fail",
            "deflection_interior_in": round(delta_int, 5),
            "deflection_edge_in": round(delta_edge, 5),
            "punching": {
                "Vu_lb": round(Vu, 2),
                "b0_in": round(b0, 3),
                "d_eff_in": round(d_eff, 3),
                "phi_Vc_lb": round(phi_Vc, 2),
                "dcr": round(dcr_punch, 4),
                "status": "pass" if dcr_punch <= 1.0 else "fail",
            },
        })

        if adj_stress_add > 0.0:
            results[-1]["adjacent_superposed_stress_psi"] = round(adj_stress_add, 2)

    out_sog: dict[str, Any] = {
        "status": "partial",
        "slab_id": slab_id,
        "evidence": evidence,
        "thickness_in": h,
        "fc_psi": fc,
        "Ec_psi": round(Ec, 1),
        "subgrade_k_pci": k,
        "radius_of_relative_stiffness_ell_in": round(ell, 3),
        "fr_plain_psi": round(fr_plain, 2),
        "fiber_Re3_pct": re3,
        "fr_effective_psi": round(fr_eff, 2),
        "safety_factor": sf,
        "allowable_flexural_stress_psi": round(allowable_stress, 2),
        "cases": results,
        "limitations": (
            "Uses closed-form Westergaard elastic-plate equations with optional Kelvin-function adjacent-load "
            "superposition, joint load-transfer factor, fiber residual Re3, and Friberg dowel bearing check. "
            "Curling/shrinkage warping stresses and PCA high-cycle fatigue repetitions require separate verification."
        ),
    }
    if "dowel_joint" in data:
        out_sog["dowel_joint"] = _dowel_joint_check(mapping(data["dowel_joint"], "dowel_joint"), fc, ell)
    return out_sog
