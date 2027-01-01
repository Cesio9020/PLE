"""General ASME B31.3 pipe thermal expansion-loop/anchor thrust and ASHRAE spring vibration isolation checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, signed_number, text

# Linear thermal expansion coefficient alpha (1/C) & Young's modulus E (MPa)
_PIPE_PROPS: dict[str, tuple[float, float]] = {
    "carbon_steel": (11.7e-6, 203000.0),
    "stainless_304": (17.3e-6, 193000.0),
    "stainless_316": (16.0e-6, 193000.0),
    "copper": (16.6e-6, 117000.0),
    "hdpe": (1.2e-4, 1000.0),
    "pvc": (5.4e-5, 2800.0),
}


def _pipe_thermal_expansion(spec: dict[str, Any]) -> dict[str, Any]:
    """ASME B31.3 / Kellogg guided-cantilever thermal growth, U-loop / L-bend leg sizing & anchor friction thrust."""
    req = {"pipe_length_m", "outer_diameter_mm", "t_min_C", "t_max_C"}
    opt = {
        "material", "alpha_per_C", "E_mpa", "allowable_stress_SA_mpa",
        "loop_type", "loop_width_to_height_ratio", "provided_leg_length_m",
        "operating_pressure_bar", "wall_thickness_mm", "pipe_plus_fluid_kg_per_m",
        "shoe_friction_mu", "expansion_joint_eff_area_cm2",
        "station_from_anchor_m", "shoe_length_mm", "min_shoe_seat_margin_mm",
        "nearest_gusset_clearance_mm", "evidence",
    }
    check_keys(spec, req, req | opt, "pipe_thermal_expansion")
    L_m = number(spec["pipe_length_m"], "pipe_thermal_expansion.pipe_length_m")
    Do_mm = number(spec["outer_diameter_mm"], "pipe_thermal_expansion.outer_diameter_mm")
    t1 = signed_number(spec["t_min_C"], "pipe_thermal_expansion.t_min_C")
    t2 = signed_number(spec["t_max_C"], "pipe_thermal_expansion.t_max_C")
    dt_c = abs(t2 - t1)

    mat = text(spec.get("material", "carbon_steel"), "pipe_thermal_expansion.material").lower()
    a_def, e_def = _PIPE_PROPS.get(mat, _PIPE_PROPS["carbon_steel"])
    alpha = number(spec.get("alpha_per_C", a_def), "pipe_thermal_expansion.alpha_per_C")
    E_mpa = number(spec.get("E_mpa", e_def), "pipe_thermal_expansion.E_mpa")
    # ASME B31.3 default displacement stress range SA ≈ 1.5 * 138 MPa ≈ 207 MPa for A53/A106 Gr. B carbon steel
    SA_mpa = number(spec.get("allowable_stress_SA_mpa", 207.0), "pipe_thermal_expansion.allowable_stress_SA_mpa")

    delta_mm = alpha * (L_m * 1000.0) * dt_c
    loop_type = text(spec.get("loop_type", "u_loop"), "pipe_thermal_expansion.loop_type").lower()
    if loop_type not in ("u_loop", "l_bend", "z_bend"):
        raise InputError("loop_type must be u_loop, l_bend or z_bend")

    # Kellogg guided-cantilever leg sizing:
    # L-bend: L_req = sqrt(3 * E * Do * delta / (2 * SA)) (full delta absorbed by 1 leg)
    # U-loop (2 legs share delta/2 each; standard W = H/2 or general): H_req = sqrt(3 * E * Do * (delta/2) / (2 * SA))
    if loop_type == "l_bend":
        leg_req_mm = math.sqrt((3.0 * E_mpa * Do_mm * delta_mm) / (2.0 * SA_mpa))
        width_rec_mm = 0.0
    elif loop_type == "u_loop":
        w_ratio = number(spec.get("loop_width_to_height_ratio", 0.5), "loop_width_to_height_ratio")
        # Each side leg of a symmetric U-loop absorbs delta / 2 in guided bending
        leg_req_mm = math.sqrt((3.0 * E_mpa * Do_mm * (0.5 * delta_mm)) / (2.0 * SA_mpa))
        width_rec_mm = leg_req_mm * w_ratio
    else:
        leg_req_mm = math.sqrt((3.0 * E_mpa * Do_mm * delta_mm) / (2.0 * SA_mpa))
        width_rec_mm = 0.0

    # EJMA/ASME pipe guide spacing rule: 1st guide <= 4D, 2nd guide <= 14D
    first_guide_m = (4.0 * Do_mm) / 1000.0
    second_guide_m = (14.0 * Do_mm) / 1000.0

    out: dict[str, Any] = {
        "material": mat,
        "delta_T_C": round(dt_c, 2),
        "total_thermal_growth_mm": round(delta_mm, 2),
        "total_thermal_growth_in": round(delta_mm / 25.4, 3),
        "half_growth_each_anchor_mm": round(0.5 * delta_mm, 2),
        "loop_type": loop_type,
        "min_loop_leg_length_m": round(leg_req_mm / 1000.0, 3),
        "recommended_loop_width_m": round(width_rec_mm / 1000.0, 3) if width_rec_mm > 0 else None,
        "first_guide_max_m": round(first_guide_m, 2),
        "second_guide_max_m": round(second_guide_m, 2),
    }

    if "provided_leg_length_m" in spec:
        L_prov_mm = number(spec["provided_leg_length_m"], "provided_leg_length_m") * 1000.0
        d_eff = (0.5 * delta_mm) if loop_type == "u_loop" else delta_mm
        sigma_b_mpa = (3.0 * E_mpa * Do_mm * d_eff) / (2.0 * (L_prov_mm ** 2))
        out["provided_leg_stress_mpa"] = round(sigma_b_mpa, 2)
        out["stress_ratio"] = round(sigma_b_mpa / SA_mpa, 4)
        out["loop_status"] = "pass" if sigma_b_mpa <= SA_mpa else "fail"

    # Anchor forces: sliding shoe friction + optional loop bending force + optional expansion-joint pressure thrust
    f_fric_kn = 0.0
    if "pipe_plus_fluid_kg_per_m" in spec:
        w_kg_m = number(spec["pipe_plus_fluid_kg_per_m"], "pipe_plus_fluid_kg_per_m")
        mu = number(spec.get("shoe_friction_mu", 0.30), "shoe_friction_mu", allow_zero=True)
        # Half of run length slides toward each main anchor
        f_fric_kn = mu * (w_kg_m * (0.5 * L_m) * 9.80665) / 1000.0

    f_bend_kn = 0.0
    if "wall_thickness_mm" in spec:
        tw = number(spec["wall_thickness_mm"], "wall_thickness_mm")
        Di_mm = Do_mm - 2.0 * tw
        if Di_mm <= 0:
            raise InputError("wall_thickness_mm must be < outer_diameter_mm / 2")
        I_mm4 = (math.pi / 64.0) * (Do_mm ** 4 - Di_mm ** 4)
        L_use_mm = number(spec.get("provided_leg_length_m", leg_req_mm / 1000.0), "provided_leg_length_m") * 1000.0
        d_eff = (0.5 * delta_mm) if loop_type == "u_loop" else delta_mm
        # Guided cantilever thrust F = 12 * E * I * delta_eff / L^3 (N)
        f_bend_kn = (12.0 * E_mpa * I_mm4 * d_eff) / (L_use_mm ** 3) / 1000.0

    f_press_kn = 0.0
    if "operating_pressure_bar" in spec and "expansion_joint_eff_area_cm2" in spec:
        p_bar = number(spec["operating_pressure_bar"], "operating_pressure_bar", allow_zero=True)
        a_cm2 = number(spec["expansion_joint_eff_area_cm2"], "expansion_joint_eff_area_cm2")
        # 1 bar = 10 N/cm^2 -> kN = bar * cm^2 * 0.01
        f_press_kn = p_bar * a_cm2 * 0.01

    if f_fric_kn > 0 or f_bend_kn > 0 or f_press_kn > 0:
        out["anchor_thrust"] = {
            "friction_force_kN": round(f_fric_kn, 2),
            "loop_bending_force_kN": round(f_bend_kn, 2),
            "pressure_thrust_kN": round(f_press_kn, 2),
            "total_anchor_thrust_kN": round(f_fric_kn + f_bend_kn + f_press_kn, 2),
            "total_anchor_thrust_kip": round((f_fric_kn + f_bend_kn + f_press_kn) * 0.224809, 2),
        }

    if "shoe_length_mm" in spec or "nearest_gusset_clearance_mm" in spec:
        x_sta = number(spec.get("station_from_anchor_m", 0.5 * L_m), "station_from_anchor_m", allow_zero=True)
        d_sta_mm = alpha * (x_sta * 1000.0) * dt_c
        shoe_chk: dict[str, Any] = {
            "station_from_anchor_m": x_sta,
            "station_thermal_travel_mm": round(d_sta_mm, 2),
        }
        if "shoe_length_mm" in spec:
            s_len = number(spec["shoe_length_mm"], "shoe_length_mm")
            min_seat = number(spec.get("min_shoe_seat_margin_mm", 25.0), "min_shoe_seat_margin_mm", allow_zero=True)
            # Centered cold installation leaves 0.5 * shoe_length_mm travel to beam edge (or full shoe_length - min_seat if offset-preset)
            rem_seat = 0.5 * s_len - d_sta_mm
            shoe_chk["remaining_centered_seat_mm"] = round(rem_seat, 2)
            shoe_chk["shoe_seating_status"] = "pass" if rem_seat >= min_seat else "fail_unseating_risk"
        if "nearest_gusset_clearance_mm" in spec:
            g_clr = number(spec["nearest_gusset_clearance_mm"], "nearest_gusset_clearance_mm", allow_zero=True)
            rem_clr = g_clr - d_sta_mm
            shoe_chk["remaining_gusset_clearance_mm"] = round(rem_clr, 2)
            shoe_chk["gusset_clash_status"] = "pass" if rem_clr > 0.0 else "fail_clash"
        out["shoe_and_clearance_audit"] = shoe_chk
    return out


def _vibration_isolation(spec: dict[str, Any]) -> dict[str, Any]:
    """ASHRAE Ch. 49 SDOF spring-isolator transmissibility, static deflection & inertia-base mass ratio."""
    req = {"operating_rpm", "static_deflection_in"}
    opt = {
        "damping_ratio", "target_isolation_pct", "floor_static_deflection_in",
        "equipment_weight_lb", "inertia_base_weight_lb", "min_mass_ratio",
        "flex_connector_live_length_in", "flex_max_lateral_offset_in", "expected_lateral_offset_in",
        "evidence",
    }
    check_keys(spec, req, req | opt, "vibration_isolation")
    rpm = number(spec["operating_rpm"], "vibration_isolation.operating_rpm")
    d_st = number(spec["static_deflection_in"], "vibration_isolation.static_deflection_in")
    zeta = number(spec.get("damping_ratio", 0.02), "vibration_isolation.damping_ratio", allow_zero=True)
    fd_hz = rpm / 60.0
    fn_hz = (1.0 / (2.0 * math.pi)) * math.sqrt(386.0886 / d_st)
    r = fd_hz / fn_hz
    trans = math.sqrt((1.0 + (2.0 * zeta * r) ** 2) / (((1.0 - r * r) ** 2) + (2.0 * zeta * r) ** 2))
    iso_pct = 100.0 * (1.0 - trans)

    out: dict[str, Any] = {
        "driving_freq_hz": round(fd_hz, 2),
        "natural_freq_hz": round(fn_hz, 3),
        "frequency_ratio_fd_over_fn": round(r, 3),
        "transmissibility": round(trans, 4),
        "isolation_efficiency_pct": round(iso_pct, 2),
        "resonance_warning": r < 1.5,
    }
    if "target_isolation_pct" in spec:
        tgt = number(spec["target_isolation_pct"], "target_isolation_pct")
        if tgt >= 100.0:
            raise InputError("target_isolation_pct must be < 100")
        t_lim = 1.0 - tgt / 100.0
        # Undamped minimum frequency ratio r_min = sqrt(1 + 1/t_lim)
        r_min = math.sqrt(1.0 + 1.0 / t_lim)
        fn_max = fd_hz / r_min
        d_req = 386.0886 / ((2.0 * math.pi * fn_max) ** 2)
        out["min_required_deflection_in"] = round(d_req, 3)
        out["isolation_status"] = "pass" if iso_pct >= tgt else "fail"

    if "floor_static_deflection_in" in spec:
        df = number(spec["floor_static_deflection_in"], "floor_static_deflection_in")
        ratio = d_st / df
        out["isolator_to_floor_deflection_ratio"] = round(ratio, 2)
        out["floor_stiffness_status"] = "pass" if ratio >= 5.0 else "fail_flexible_floor"

    if "equipment_weight_lb" in spec and "inertia_base_weight_lb" in spec:
        we = number(spec["equipment_weight_lb"], "equipment_weight_lb")
        wb = number(spec["inertia_base_weight_lb"], "inertia_base_weight_lb", allow_zero=True)
        mr = wb / we
        min_mr = number(spec.get("min_mass_ratio", 1.5), "min_mass_ratio")
        out["inertia_base_mass_ratio"] = round(mr, 3)
        out["inertia_base_status"] = "pass" if mr >= min_mr else "fail"

    if "expected_lateral_offset_in" in spec and "flex_max_lateral_offset_in" in spec:
        off_act = number(spec["expected_lateral_offset_in"], "expected_lateral_offset_in", allow_zero=True)
        off_max = number(spec["flex_max_lateral_offset_in"], "flex_max_lateral_offset_in")
        fc_out: dict[str, Any] = {
            "expected_lateral_offset_in": off_act,
            "max_allowable_offset_in": off_max,
            "offset_dcr": round(off_act / off_max, 4),
            "status": "pass" if off_act <= off_max else "fail_excess_offset",
        }
        if "flex_connector_live_length_in" in spec:
            fc_out["live_length_in"] = number(spec["flex_connector_live_length_in"], "flex_connector_live_length_in")
        out["flex_connector"] = fc_out
    return out


def check_pipe_expansion_and_vibration(data: object) -> dict[str, Any]:
    """Screen ASME B31.3 pipe thermal expansion loops/anchor thrust and/or ASHRAE spring vibration isolation."""
    data = mapping(data, "input")
    allowed = {"system_id", "evidence", "pipe_thermal_expansion", "vibration_isolation"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "pipe_thermal_expansion" not in data and "vibration_isolation" not in data:
        raise InputError("provide at least one of pipe_thermal_expansion or vibration_isolation")
    return {
        "status": "partial",
        "system_id": text(data.get("system_id", "piping_mech"), "system_id"),
        "evidence": text(data["evidence"], "evidence"),
        "pipe_thermal_expansion": (
            _pipe_thermal_expansion(mapping(data["pipe_thermal_expansion"], "pipe_thermal_expansion"))
            if "pipe_thermal_expansion" in data else None
        ),
        "vibration_isolation": (
            _vibration_isolation(mapping(data["vibration_isolation"], "vibration_isolation"))
            if "vibration_isolation" in data else None
        ),
        "limitations": (
            "Applies Kellogg guided-cantilever pipe flexibility (neglecting elbow flexibility factors k/SIF, "
            "which is conservative for stress) and SDOF vibration isolation. Full 3-D pipe stress analysis "
            "(CAESAR II / AutoPIPE), seismic snubber restraint, and braided flex-connector lateral-offset "
            "ratings require independent verification."
        ),
    }
