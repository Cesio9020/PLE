"""General IBC §1807.3.2 drilled-pier embedment and Broms (1964) lateral pile capacity checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, text


def _ibc_embedment(spec: dict[str, Any]) -> dict[str, Any]:
    """IBC §1807.3.2.1 (nonconstrained Eq. 18-1) & §1807.3.2.2 (constrained Eq. 18-2/18-3) embedment depth."""
    req = {"diameter_ft", "lateral_load_lb"}
    opt = {
        "load_height_ft", "ground_moment_lb_ft",
        "S_rate_psf_per_ft", "S1_psf", "S3_psf", "S_max_psf",
        "isolated_pole_factor", "constrained", "provided_depth_ft", "evidence",
    }
    check_keys(spec, req, req | opt, "ibc_embedment")
    b = number(spec["diameter_ft"], "ibc_embedment.diameter_ft")
    P = number(spec["lateral_load_lb"], "ibc_embedment.lateral_load_lb")
    if "load_height_ft" in spec:
        h = number(spec["load_height_ft"], "ibc_embedment.load_height_ft", allow_zero=True)
        Mg = P * h
    elif "ground_moment_lb_ft" in spec:
        Mg = number(spec["ground_moment_lb_ft"], "ibc_embedment.ground_moment_lb_ft", allow_zero=True)
        h = Mg / P
    else:
        raise InputError("ibc_embedment requires load_height_ft or ground_moment_lb_ft")

    constrained = spec.get("constrained", False)
    if not isinstance(constrained, bool):
        raise InputError("ibc_embedment.constrained must be a boolean")
    iso_fac = number(spec.get("isolated_pole_factor", 1.0), "ibc_embedment.isolated_pole_factor")
    S_max = number(spec["S_max_psf"], "ibc_embedment.S_max_psf") if "S_max_psf" in spec else math.inf

    if not constrained:
        if "S1_psf" in spec:
            S1 = min(number(spec["S1_psf"], "ibc_embedment.S1_psf") * iso_fac, S_max)
            A = (2.34 * P) / (S1 * b)
            d_req = 0.5 * A * (1.0 + math.sqrt(1.0 + (4.36 * h) / A))
        elif "S_rate_psf_per_ft" in spec:
            rate = number(spec["S_rate_psf_per_ft"], "ibc_embedment.S_rate_psf_per_ft") * iso_fac
            # Fixed-point solve: S1 evaluated at d/3 (capped at S_max)
            d_cur = 6.0
            for _ in range(100):
                S1 = min(rate * (d_cur / 3.0), S_max)
                A = (2.34 * P) / (S1 * b)
                d_new = 0.5 * A * (1.0 + math.sqrt(1.0 + (4.36 * h) / A))
                if abs(d_new - d_cur) < 1e-6:
                    d_cur = d_new
                    break
                d_cur = 0.5 * d_cur + 0.5 * d_new
            d_req = d_cur
            S1 = min(rate * (d_req / 3.0), S_max)
            A = (2.34 * P) / (S1 * b)
        else:
            raise InputError("nonconstrained ibc_embedment requires S_rate_psf_per_ft or S1_psf")
        out: dict[str, Any] = {
            "constraint": "nonconstrained_IBC_1807_3_2_1",
            "ground_moment_lb_ft": round(Mg, 2),
            "effective_load_height_ft": round(h, 4),
            "S1_used_psf": round(S1, 2),
            "A_ft": round(A, 4),
            "required_depth_ft": round(d_req, 3),
        }
    else:
        if "S3_psf" in spec:
            S3 = min(number(spec["S3_psf"], "ibc_embedment.S3_psf") * iso_fac, S_max)
            d_req = math.sqrt((4.25 * Mg) / (S3 * b)) if Mg > 0 else 0.0
        elif "S_rate_psf_per_ft" in spec:
            rate = number(spec["S_rate_psf_per_ft"], "ibc_embedment.S_rate_psf_per_ft") * iso_fac
            # S3 evaluated at full embedment depth d (capped at S_max)
            d_cur = 6.0
            for _ in range(100):
                S3 = min(rate * d_cur, S_max)
                d_new = math.sqrt((4.25 * Mg) / (S3 * b)) if Mg > 0 else 0.0
                if abs(d_new - d_cur) < 1e-6:
                    d_cur = d_new
                    break
                d_cur = 0.5 * d_cur + 0.5 * d_new
            d_req = d_cur
            S3 = min(rate * d_req, S_max)
        else:
            raise InputError("constrained ibc_embedment requires S_rate_psf_per_ft or S3_psf")
        out = {
            "constraint": "constrained_IBC_1807_3_2_2",
            "ground_moment_lb_ft": round(Mg, 2),
            "effective_load_height_ft": round(h, 4),
            "S3_used_psf": round(S3, 2),
            "required_depth_ft": round(d_req, 3),
        }

    if "provided_depth_ft" in spec:
        d_prov = number(spec["provided_depth_ft"], "ibc_embedment.provided_depth_ft")
        out["provided_depth_ft"] = d_prov
        out["dcr"] = round(d_req / d_prov, 4) if d_prov > 0 else None
        out["status"] = "pass" if d_prov >= d_req else "fail"
    return out


def _broms_lateral(spec: dict[str, Any]) -> dict[str, Any]:
    """Broms (1964) ultimate lateral capacity & max moment for short/long cohesive or cohesionless piers."""
    req = {"soil_type", "diameter_ft", "embedment_ft", "load_height_ft"}
    opt = {
        "head_condition", "cu_ksf", "gamma_eff_kcf", "phi_deg",
        "My_pier_kip_ft", "P_demand_kip", "safety_factor", "evidence",
    }
    check_keys(spec, req, req | opt, "broms_lateral")
    soil = text(spec["soil_type"], "broms_lateral.soil_type").lower()
    if soil not in ("cohesive", "cohesionless"):
        raise InputError("broms_lateral.soil_type must be cohesive or cohesionless")
    head = text(spec.get("head_condition", "free"), "broms_lateral.head_condition").lower()
    if head not in ("free", "fixed"):
        raise InputError("broms_lateral.head_condition must be free or fixed")
    B = number(spec["diameter_ft"], "broms_lateral.diameter_ft")
    L = number(spec["embedment_ft"], "broms_lateral.embedment_ft")
    e = number(spec["load_height_ft"], "broms_lateral.load_height_ft", allow_zero=True)
    sf = number(spec.get("safety_factor", 2.0), "broms_lateral.safety_factor")
    My = number(spec["My_pier_kip_ft"], "broms_lateral.My_pier_kip_ft") if "My_pier_kip_ft" in spec else None

    if soil == "cohesive":
        if "cu_ksf" not in spec:
            raise InputError("cohesive broms_lateral requires cu_ksf")
        cu = number(spec["cu_ksf"], "broms_lateral.cu_ksf")
        if L <= 1.5 * B:
            raise InputError("cohesive pier embedment_ft must exceed 1.5 * diameter_ft")
        p = 9.0 * cu * B  # kip/ft
        if head == "free":
            # Exact short cohesive free-head quadratic: (1/(4p)) H^2 + (e + 0.75B + 0.5L) H - (p/4)(L - 1.5B)^2 = 0
            qa = 1.0 / (4.0 * p)
            qb = e + 0.75 * B + 0.5 * L
            qc = -0.25 * p * ((L - 1.5 * B) ** 2)
            Hu_short = (-qb + math.sqrt(qb * qb - 4.0 * qa * qc)) / (2.0 * qa)
            f_s = Hu_short / p
            M_max_short = Hu_short * (e + 1.5 * B + 0.5 * f_s)
            Hu_long = None
            if My is not None:
                # (1/(2p)) H^2 + (e + 1.5B) H - My = 0
                la = 1.0 / (2.0 * p)
                lb = e + 1.5 * B
                Hu_long = (-lb + math.sqrt(lb * lb + 4.0 * la * My)) / (2.0 * la)
        else:
            Hu_short = p * (L - 1.5 * B)
            M_max_short = Hu_short * (0.5 * L + 0.75 * B)
            Hu_long = None
            if My is not None:
                la = 1.0 / (2.0 * p)
                lb = 1.5 * B
                Hu_long = (-lb + math.sqrt(lb * lb + 4.0 * la * (2.0 * My))) / (2.0 * la)
        extra = {"cu_ksf": cu, "pu_kip_per_ft": round(p, 3)}
    else:
        if "gamma_eff_kcf" not in spec or "phi_deg" not in spec:
            raise InputError("cohesionless broms_lateral requires gamma_eff_kcf and phi_deg")
        gamma = number(spec["gamma_eff_kcf"], "broms_lateral.gamma_eff_kcf")
        phi_deg = number(spec["phi_deg"], "broms_lateral.phi_deg")
        if phi_deg >= 60.0:
            raise InputError("broms_lateral.phi_deg must be < 60 deg")
        Kp = math.tan(math.radians(45.0 + 0.5 * phi_deg)) ** 2
        c_sand = 3.0 * gamma * Kp * B  # slope of p(z) = c_sand * z (kip/ft^2)
        if head == "free":
            Hu_short = (0.5 * gamma * Kp * B * (L ** 3)) / (e + L)
            f_s = math.sqrt((2.0 * Hu_short) / c_sand)
            M_max_short = Hu_short * (e + (2.0 / 3.0) * f_s)
            Hu_long = None
            if My is not None:
                # Solve H * (e + (2/3)*sqrt(2H/c_sand)) = My via bisection
                lo, hi = 0.0, max(1.0, My / max(e, 0.1))
                while hi * (e + (2.0 / 3.0) * math.sqrt(2.0 * hi / c_sand)) < My:
                    hi *= 2.0
                for _ in range(80):
                    mid = 0.5 * (lo + hi)
                    val = mid * (e + (2.0 / 3.0) * math.sqrt(2.0 * mid / c_sand))
                    if val < My:
                        lo = mid
                    else:
                        hi = mid
                Hu_long = 0.5 * (lo + hi)
        else:
            Hu_short = 1.5 * gamma * Kp * B * (L ** 2)
            M_max_short = gamma * Kp * B * (L ** 3)
            Hu_long = None
            if My is not None:
                k_fac = (2.0 / 3.0) * math.sqrt(2.0 / c_sand)
                Hu_long = (2.0 * My / k_fac) ** (2.0 / 3.0)
        extra = {"gamma_eff_kcf": gamma, "phi_deg": phi_deg, "Kp": round(Kp, 4)}

    if Hu_long is not None and Hu_long < Hu_short:
        mode = "long_flexible_pile_flexural_hinge"
        Hu_gov = Hu_long
        M_gov = My
    else:
        mode = "short_rigid_pile_soil_failure"
        Hu_gov = Hu_short
        M_gov = M_max_short

    H_allow = Hu_gov / sf
    out: dict[str, Any] = {
        "soil_type": soil,
        "head_condition": head,
        **extra,
        "Hu_short_kip": round(Hu_short, 3),
        "Hu_long_kip": round(Hu_long, 3) if Hu_long is not None else None,
        "governing_mode": mode,
        "Hu_governing_kip": round(Hu_gov, 3),
        "M_max_at_ultimate_kip_ft": round(M_gov, 3),
        "safety_factor": sf,
        "H_allowable_kip": round(H_allow, 3),
    }
    if "P_demand_kip" in spec:
        P_dem = number(spec["P_demand_kip"], "broms_lateral.P_demand_kip", allow_zero=True)
        out["P_demand_kip"] = P_dem
        out["actual_fs"] = round(Hu_gov / P_dem, 3) if P_dem > 0 else None
        out["dcr"] = round(P_dem / H_allow, 4) if H_allow > 0 else None
        out["status"] = "pass" if P_dem <= H_allow else "fail"
    return out


def check_drilled_pier_lateral(data: object) -> dict[str, Any]:
    """Screen drilled shaft / pier lateral embedment per IBC §1807.3.2 and/or Broms (1964) lateral capacity."""
    data = mapping(data, "input")
    allowed = {"pier_id", "evidence", "ibc_embedment", "broms_lateral"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "ibc_embedment" not in data and "broms_lateral" not in data:
        raise InputError("provide at least one of ibc_embedment or broms_lateral")
    return {
        "status": "partial",
        "pier_id": text(data.get("pier_id", "drilled_pier"), "pier_id"),
        "evidence": text(data["evidence"], "evidence"),
        "ibc_embedment": _ibc_embedment(mapping(data["ibc_embedment"], "ibc_embedment")) if "ibc_embedment" in data else None,
        "broms_lateral": _broms_lateral(mapping(data["broms_lateral"], "broms_lateral")) if "broms_lateral" in data else None,
        "limitations": (
            "Applies IBC §1807.3.2 empirical pole/pier embedment equations (ASD) and Broms (1964) single-layer "
            "ultimate lateral pile capacity. Layered soils, groundwater shifts, group shadowing, lateral deflection "
            "(p-y curves), axial skin friction/end bearing, and RC shaft rebar/shear require independent verification."
        ),
    }
