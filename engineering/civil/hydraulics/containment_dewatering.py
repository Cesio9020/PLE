"""General SPCC secondary oil containment, OWS, excavation dewatering drawdown & sedimentation tank checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

_GAL_PER_FT3 = 7.48051948
_FT_TO_M = 0.3048
_GPM_TO_M3_S = 6.30901964e-5


def _secondary_containment(spec: dict[str, Any]) -> dict[str, Any]:
    """SPCC (40 CFR 112) transformer/fuel secondary containment volume balance, freeboard & optional OWS check."""
    req = {"largest_unit_oil_gal"}
    opt = {
        "basin_area_ft2", "wall_height_ft", "gross_basin_volume_ft3", "sump_volume_ft3",
        "catchment_area_ft2", "displaced_volume_ft3", "pad_area_ft2", "pad_height_ft",
        "gravel_depth_ft", "gravel_void_ratio",
        "rainfall_in", "deluge_gpm", "deluge_duration_min",
        "min_freeboard_in", "min_oil_capacity_factor", "ows", "evidence",
    }
    check_keys(spec, req, req | opt, "secondary_containment")
    oil_gal = number(spec["largest_unit_oil_gal"], "secondary_containment.largest_unit_oil_gal", allow_zero=True)
    oil_fac = number(spec.get("min_oil_capacity_factor", 1.0), "secondary_containment.min_oil_capacity_factor")
    oil_req_ft3 = (oil_gal * oil_fac) / _GAL_PER_FT3

    sump_ft3 = number(spec.get("sump_volume_ft3", 0.0), "secondary_containment.sump_volume_ft3", allow_zero=True)
    basin_area = number(spec["basin_area_ft2"], "secondary_containment.basin_area_ft2") if "basin_area_ft2" in spec else None
    wall_h = number(spec["wall_height_ft"], "secondary_containment.wall_height_ft") if "wall_height_ft" in spec else None
    if "gross_basin_volume_ft3" in spec:
        gross_ft3 = number(spec["gross_basin_volume_ft3"], "secondary_containment.gross_basin_volume_ft3")
    elif basin_area is not None and wall_h is not None:
        gross_ft3 = basin_area * wall_h
    else:
        raise InputError("secondary_containment requires gross_basin_volume_ft3 or both basin_area_ft2 and wall_height_ft")

    pad_area = number(spec.get("pad_area_ft2", 0.0), "secondary_containment.pad_area_ft2", allow_zero=True)
    pad_h = number(spec.get("pad_height_ft", wall_h or 0.0), "secondary_containment.pad_height_ft", allow_zero=True)
    pad_disp = pad_area * (min(pad_h, wall_h) if wall_h is not None else pad_h)
    extra_disp = number(spec.get("displaced_volume_ft3", 0.0), "secondary_containment.displaced_volume_ft3", allow_zero=True)

    gravel_depth = number(spec.get("gravel_depth_ft", 0.0), "secondary_containment.gravel_depth_ft", allow_zero=True)
    gravel_void = number(spec.get("gravel_void_ratio", 0.35), "secondary_containment.gravel_void_ratio")
    if gravel_void > 1.0:
        raise InputError("secondary_containment.gravel_void_ratio must be <= 1.0")
    net_plan_area = max(0.0, (basin_area or 0.0) - pad_area)
    gravel_solid_disp = net_plan_area * min(gravel_depth, wall_h or gravel_depth) * (1.0 - gravel_void)

    total_disp = pad_disp + extra_disp + gravel_solid_disp
    net_total_ft3 = max(0.0, gross_ft3 + sump_ft3 - total_disp)

    # Storm rainfall + fire deluge volumes
    rain_in = number(spec.get("rainfall_in", 0.0), "secondary_containment.rainfall_in", allow_zero=True)
    catch_area = number(spec["catchment_area_ft2"], "secondary_containment.catchment_area_ft2") if "catchment_area_ft2" in spec else (basin_area or 0.0)
    if rain_in > 0 and catch_area <= 0:
        raise InputError("catchment_area_ft2 or basin_area_ft2 is required when rainfall_in > 0")
    rain_ft3 = (rain_in / 12.0) * catch_area

    deluge_gpm = number(spec.get("deluge_gpm", 0.0), "secondary_containment.deluge_gpm", allow_zero=True)
    deluge_min = number(spec.get("deluge_duration_min", 0.0), "secondary_containment.deluge_duration_min", allow_zero=True)
    deluge_ft3 = (deluge_gpm * deluge_min) / _GAL_PER_FT3

    req_ft3 = oil_req_ft3 + rain_ft3 + deluge_ft3
    min_fb_in = number(spec.get("min_freeboard_in", 0.0), "secondary_containment.min_freeboard_in", allow_zero=True)
    fb_vol_reserve = net_plan_area * (min_fb_in / 12.0) if (wall_h is not None and basin_area is not None) else 0.0
    net_usable_ft3 = max(0.0, net_total_ft3 - fb_vol_reserve)

    # Liquid depth & actual freeboard when basin_area & wall_h are known
    liq_depth_ft = None
    actual_fb_in = None
    if basin_area is not None and wall_h is not None and net_plan_area > 0:
        rem_ft3 = max(0.0, req_ft3 - sump_ft3)
        gravel_cap = net_plan_area * gravel_depth * gravel_void
        if rem_ft3 <= gravel_cap and gravel_depth > 0:
            liq_depth_ft = rem_ft3 / (net_plan_area * gravel_void)
        else:
            liq_depth_ft = gravel_depth + (rem_ft3 - gravel_cap) / net_plan_area
        actual_fb_in = (wall_h - liq_depth_ft) * 12.0

    out: dict[str, Any] = {
        "required_oil_ft3": round(oil_req_ft3, 2),
        "required_rainfall_ft3": round(rain_ft3, 2),
        "required_fire_deluge_ft3": round(deluge_ft3, 2),
        "total_required_ft3": round(req_ft3, 2),
        "total_required_gal": round(req_ft3 * _GAL_PER_FT3, 1),
        "gross_plus_sump_ft3": round(gross_ft3 + sump_ft3, 2),
        "total_displacement_ft3": round(total_disp, 2),
        "net_capacity_total_ft3": round(net_total_ft3, 2),
        "net_capacity_below_freeboard_ft3": round(net_usable_ft3, 2),
        "net_capacity_below_freeboard_gal": round(net_usable_ft3 * _GAL_PER_FT3, 1),
        "liquid_depth_ft": round(liq_depth_ft, 3) if liq_depth_ft is not None else None,
        "actual_freeboard_in": round(actual_fb_in, 2) if actual_fb_in is not None else None,
        "utilization_ratio": round(req_ft3 / net_usable_ft3, 4) if net_usable_ft3 > 0 else None,
        "status": "pass" if (net_usable_ft3 >= req_ft3 and (actual_fb_in is None or actual_fb_in >= min_fb_in - 1e-6)) else "fail",
    }

    if "ows" in spec:
        ows = mapping(spec["ows"], "secondary_containment.ows")
        check_keys(
            ows, {"design_flow_gpm", "surface_area_ft2"},
            {"design_flow_gpm", "surface_area_ft2", "volume_gal", "oil_sg", "droplet_diameter_um",
             "water_viscosity_pa_s", "min_detention_min"},
            "secondary_containment.ows",
        )
        q_gpm = number(ows["design_flow_gpm"], "ows.design_flow_gpm")
        a_ft2 = number(ows["surface_area_ft2"], "ows.surface_area_ft2")
        sg_oil = number(ows.get("oil_sg", 0.88), "ows.oil_sg")
        if sg_oil >= 1.0:
            raise InputError("ows.oil_sg must be < 1.0 for gravity oil separation")
        d_um = number(ows.get("droplet_diameter_um", 150.0), "ows.droplet_diameter_um")
        mu = number(ows.get("water_viscosity_pa_s", 1.002e-3), "ows.water_viscosity_pa_s")
        d_m = d_um * 1e-6
        v_rise_m_s = (9.80665 * 1000.0 * (1.0 - sg_oil) * (d_m ** 2)) / (18.0 * mu)
        v_or_m_s = (q_gpm * _GPM_TO_M3_S) / (a_ft2 * (_FT_TO_M ** 2))
        ows_out: dict[str, Any] = {
            "stokes_rise_velocity_ft_per_min": round((v_rise_m_s / _FT_TO_M) * 60.0, 4),
            "surface_overflow_rate_ft_per_min": round((v_or_m_s / _FT_TO_M) * 60.0, 4),
            "separation_safety_factor": round(v_rise_m_s / v_or_m_s, 3),
            "separation_status": "pass" if v_rise_m_s >= v_or_m_s else "fail",
        }
        if "volume_gal" in ows:
            vol_gal = number(ows["volume_gal"], "ows.volume_gal")
            td_min = vol_gal / q_gpm
            ows_out["detention_time_min"] = round(td_min, 2)
            if "min_detention_min" in ows:
                min_td = number(ows["min_detention_min"], "ows.min_detention_min")
                ows_out["detention_status"] = "pass" if td_min >= min_td else "fail"
        out["ows"] = ows_out
    return out


def _dewatering(spec: dict[str, Any]) -> dict[str, Any]:
    """Dupuit-Thiem excavation groundwater inflow/drawdown, adjacent settlement screen & sedimentation tank."""
    allowed = {
        "aquifer_type", "hydraulic_conductivity_ft_per_day", "aquifer_thickness_ft",
        "required_drawdown_ft", "excavation_length_ft", "excavation_width_ft",
        "equivalent_radius_ft", "radius_of_influence_ft",
        "observation_points", "sedimentation_tank", "evidence",
    }
    check_keys(spec, set(), allowed, "dewatering")
    if "hydraulic_conductivity_ft_per_day" not in spec and "sedimentation_tank" not in spec:
        raise InputError("dewatering requires groundwater parameters and/or sedimentation_tank")

    out: dict[str, Any] = {}
    q_gpm_calc = None
    if "hydraulic_conductivity_ft_per_day" in spec:
        for req_k in ("aquifer_thickness_ft", "required_drawdown_ft"):
            if req_k not in spec:
                raise InputError(f"dewatering groundwater analysis requires {req_k}")
        aq = text(spec.get("aquifer_type", "unconfined"), "dewatering.aquifer_type").lower()
        if aq not in ("unconfined", "confined"):
            raise InputError("dewatering.aquifer_type must be unconfined or confined")
        k_ft_day = number(spec["hydraulic_conductivity_ft_per_day"], "dewatering.hydraulic_conductivity_ft_per_day")
        H = number(spec["aquifer_thickness_ft"], "dewatering.aquifer_thickness_ft")
        s_req = number(spec["required_drawdown_ft"], "dewatering.required_drawdown_ft")
        if aq == "unconfined" and s_req >= H:
            raise InputError("for unconfined dewatering, required_drawdown_ft must be < aquifer_thickness_ft")

        if "equivalent_radius_ft" in spec:
            re_ft = number(spec["equivalent_radius_ft"], "dewatering.equivalent_radius_ft")
        elif "excavation_length_ft" in spec and "excavation_width_ft" in spec:
            L_ex = number(spec["excavation_length_ft"], "dewatering.excavation_length_ft")
            W_ex = number(spec["excavation_width_ft"], "dewatering.excavation_width_ft")
            re_ft = math.sqrt((L_ex * W_ex) / math.pi)
        else:
            raise InputError("dewatering requires equivalent_radius_ft or both excavation_length_ft and excavation_width_ft")

        if "radius_of_influence_ft" in spec:
            R0_ft = number(spec["radius_of_influence_ft"], "dewatering.radius_of_influence_ft")
            r_method = "caller_supplied"
        else:
            # Sichardt empirical formula: R0_m = 3000 * s_m * sqrt(k_m_s)
            k_m_s = (k_ft_day * _FT_TO_M) / 86400.0
            s_m = s_req * _FT_TO_M
            R0_ft = (3000.0 * s_m * math.sqrt(k_m_s)) / _FT_TO_M
            r_method = "sichardt"

        R_outer = re_ft + R0_ft
        ln_ratio = math.log(R_outer / re_ft)
        hw = H - s_req
        if aq == "unconfined":
            Q_ft3_day = (math.pi * k_ft_day * (H ** 2 - hw ** 2)) / ln_ratio
        else:
            Q_ft3_day = (2.0 * math.pi * k_ft_day * H * s_req) / ln_ratio
        q_gpm_calc = (Q_ft3_day * _GAL_PER_FT3) / 1440.0

        obs_out: list[dict[str, Any]] = []
        if "observation_points" in spec:
            for idx, raw in enumerate(sequence(spec["observation_points"], "dewatering.observation_points")):
                lbl = f"observation_points[{idx}]"
                item = mapping(raw, lbl)
                check_keys(
                    item, {"id", "distance_from_edge_ft"},
                    {"id", "distance_from_edge_ft", "max_drawdown_ft", "compressible_thickness_ft",
                     "modulus_Es_ksf", "max_settlement_in"},
                    lbl,
                )
                oid = text(item["id"], f"{lbl}.id")
                dist = number(item["distance_from_edge_ft"], f"{lbl}.distance_from_edge_ft", allow_zero=True)
                r = re_ft + dist
                if r >= R_outer:
                    s_r = 0.0
                elif aq == "confined":
                    s_r = s_req * (math.log(R_outer / r) / ln_ratio)
                else:
                    h_r = math.sqrt(hw ** 2 + (H ** 2 - hw ** 2) * (math.log(r / re_ft) / ln_ratio))
                    s_r = max(0.0, H - h_r)
                d_sigma_psf = 62.4 * s_r
                rec: dict[str, Any] = {
                    "id": oid,
                    "distance_from_edge_ft": dist,
                    "drawdown_ft": round(s_r, 3),
                    "delta_effective_stress_psf": round(d_sigma_psf, 1),
                }
                if "max_drawdown_ft" in item:
                    max_dd = number(item["max_drawdown_ft"], f"{lbl}.max_drawdown_ft", allow_zero=True)
                    rec["drawdown_status"] = "pass" if s_r <= max_dd else "fail"
                if "compressible_thickness_ft" in item and "modulus_Es_ksf" in item:
                    hc_ft = number(item["compressible_thickness_ft"], f"{lbl}.compressible_thickness_ft")
                    es_ksf = number(item["modulus_Es_ksf"], f"{lbl}.modulus_Es_ksf")
                    sett_in = ((d_sigma_psf / 1000.0) / es_ksf) * hc_ft * 12.0
                    rec["estimated_settlement_in"] = round(sett_in, 4)
                    if "max_settlement_in" in item:
                        lim_s = number(item["max_settlement_in"], f"{lbl}.max_settlement_in")
                        rec["settlement_status"] = "pass" if sett_in <= lim_s else "fail"
                obs_out.append(rec)

        out["groundwater"] = {
            "aquifer_type": aq,
            "equivalent_radius_ft": round(re_ft, 3),
            "radius_of_influence_ft": round(R0_ft, 2),
            "radius_method": r_method,
            "inflow_ft3_per_day": round(Q_ft3_day, 1),
            "inflow_gpm": round(q_gpm_calc, 2),
            "observation_points": obs_out,
        }

    if "sedimentation_tank" in spec:
        st = mapping(spec["sedimentation_tank"], "dewatering.sedimentation_tank")
        check_keys(
            st, {"surface_area_ft2", "volume_gal"},
            {"flow_gpm", "surface_area_ft2", "volume_gal", "min_detention_min",
             "max_overflow_gpm_per_ft2", "target_particle_um", "particle_sg", "water_viscosity_pa_s"},
            "dewatering.sedimentation_tank",
        )
        q_tank = number(st["flow_gpm"], "sedimentation_tank.flow_gpm") if "flow_gpm" in st else q_gpm_calc
        if q_tank is None or q_tank <= 0:
            raise InputError("sedimentation_tank requires flow_gpm (or groundwater inflow)")
        a_ft2 = number(st["surface_area_ft2"], "sedimentation_tank.surface_area_ft2")
        vol_gal = number(st["volume_gal"], "sedimentation_tank.volume_gal")
        sg_s = number(st.get("particle_sg", 2.65), "sedimentation_tank.particle_sg")
        mu = number(st.get("water_viscosity_pa_s", 1.002e-3), "sedimentation_tank.water_viscosity_pa_s")

        sor_gpm_ft2 = q_tank / a_ft2
        v_or_m_s = (q_tank * _GPM_TO_M3_S) / (a_ft2 * (_FT_TO_M ** 2))
        d_cutoff_m = math.sqrt((18.0 * mu * v_or_m_s) / (9.80665 * 1000.0 * (sg_s - 1.0)))
        d_cutoff_um = d_cutoff_m * 1e6
        td_min = vol_gal / q_tank

        st_out: dict[str, Any] = {
            "flow_gpm": round(q_tank, 2),
            "surface_overflow_rate_gpm_per_ft2": round(sor_gpm_ft2, 4),
            "detention_time_min": round(td_min, 2),
            "stokes_cutoff_diameter_um": round(d_cutoff_um, 2),
        }
        checks_ok = True
        if "min_detention_min" in st:
            min_td = number(st["min_detention_min"], "sedimentation_tank.min_detention_min")
            ok = td_min >= min_td
            st_out["detention_status"] = "pass" if ok else "fail"
            checks_ok = checks_ok and ok
        if "max_overflow_gpm_per_ft2" in st:
            max_sor = number(st["max_overflow_gpm_per_ft2"], "sedimentation_tank.max_overflow_gpm_per_ft2")
            ok = sor_gpm_ft2 <= max_sor
            st_out["overflow_status"] = "pass" if ok else "fail"
            checks_ok = checks_ok and ok
        if "target_particle_um" in st:
            tgt = number(st["target_particle_um"], "sedimentation_tank.target_particle_um")
            ok = d_cutoff_um <= tgt
            st_out["particle_capture_status"] = "pass" if ok else "fail"
            checks_ok = checks_ok and ok
        st_out["status"] = "pass" if checks_ok else "fail"
        out["sedimentation_tank"] = st_out
    return out


def _buoyancy_flotation(spec: dict[str, Any]) -> dict[str, Any]:
    """Underground concrete detention vault / wet-well / tank buoyancy & flotation stability check."""
    req = {"plan_area_ft2", "submerged_height_ft", "structure_dead_weight_kip"}
    opt = {
        "displaced_volume_ft3", "soil_overburden_depth_ft", "soil_unit_weight_pcf",
        "soil_submerged_depth_ft", "water_unit_weight_pcf", "skin_friction_kip",
        "anti_flotation_collar_weight_kip", "anchor_uplift_capacity_kip",
        "min_buoyancy_fs", "evidence",
    }
    check_keys(spec, req, req | opt, "buoyancy_flotation")
    area = number(spec["plan_area_ft2"], "buoyancy_flotation.plan_area_ft2")
    h_sub = number(spec["submerged_height_ft"], "buoyancy_flotation.submerged_height_ft", allow_zero=True)
    W_struct = number(spec["structure_dead_weight_kip"], "buoyancy_flotation.structure_dead_weight_kip", allow_zero=True)
    gw = number(spec.get("water_unit_weight_pcf", 62.4), "buoyancy_flotation.water_unit_weight_pcf")
    disp_ft3 = (
        number(spec["displaced_volume_ft3"], "buoyancy_flotation.displaced_volume_ft3", allow_zero=True)
        if "displaced_volume_ft3" in spec else area * h_sub
    )
    F_buoy_kip = (disp_ft3 * gw) / 1000.0

    # Soil overburden above vault roof (buoyant unit weight below groundwater, total weight above)
    soil_d = number(spec.get("soil_overburden_depth_ft", 0.0), "buoyancy_flotation.soil_overburden_depth_ft", allow_zero=True)
    soil_g = number(spec.get("soil_unit_weight_pcf", 120.0), "buoyancy_flotation.soil_unit_weight_pcf")
    soil_sub_d = min(soil_d, number(spec.get("soil_submerged_depth_ft", 0.0), "buoyancy_flotation.soil_submerged_depth_ft", allow_zero=True))
    soil_dry_d = soil_d - soil_sub_d
    W_soil_kip = (area * (soil_dry_d * soil_g + soil_sub_d * max(0.0, soil_g - gw))) / 1000.0

    W_fric = number(spec.get("skin_friction_kip", 0.0), "buoyancy_flotation.skin_friction_kip", allow_zero=True)
    W_collar = number(spec.get("anti_flotation_collar_weight_kip", 0.0), "buoyancy_flotation.anti_flotation_collar_weight_kip", allow_zero=True)
    W_anc = number(spec.get("anchor_uplift_capacity_kip", 0.0), "buoyancy_flotation.anchor_uplift_capacity_kip", allow_zero=True)
    min_fs = number(spec.get("min_buoyancy_fs", 1.25), "buoyancy_flotation.min_buoyancy_fs")

    W_res_dead = W_struct + W_soil_kip + W_collar
    W_res_total = W_res_dead + W_fric + W_anc
    fs_dead = (W_res_dead / F_buoy_kip) if F_buoy_kip > 0 else None
    fs_total = (W_res_total / F_buoy_kip) if F_buoy_kip > 0 else None
    deficit_kip = max(0.0, min_fs * F_buoy_kip - W_res_total)
    return {
        "displaced_volume_ft3": round(disp_ft3, 2),
        "buoyant_uplift_force_kip": round(F_buoy_kip, 2),
        "base_uplift_pressure_psf": round(gw * h_sub, 1),
        "W_structure_kip": round(W_struct, 2),
        "W_soil_overburden_kip": round(W_soil_kip, 2),
        "W_resisting_dead_only_kip": round(W_res_dead, 2),
        "W_resisting_total_kip": round(W_res_total, 2),
        "buoyancy_fs_dead_only": round(fs_dead, 3) if fs_dead is not None else None,
        "buoyancy_fs_total": round(fs_total, 3) if fs_total is not None else None,
        "min_buoyancy_fs": min_fs,
        "ballast_or_anchor_deficit_kip": round(deficit_kip, 2),
        "status": "pass" if (fs_total is None or fs_total >= min_fs) else "fail",
    }


def check_containment_and_dewatering(data: object) -> dict[str, Any]:
    """Screen SPCC secondary oil containment/OWS, excavation dewatering/settling, and/or buried vault buoyancy."""
    data = mapping(data, "input")
    allowed = {"facility_id", "evidence", "secondary_containment", "dewatering", "buoyancy_flotation"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("secondary_containment", "dewatering", "buoyancy_flotation")):
        raise InputError("provide at least one of secondary_containment, dewatering or buoyancy_flotation")
    return {
        "status": "partial",
        "facility_id": text(data.get("facility_id", "site_facility"), "facility_id"),
        "evidence": text(data["evidence"], "evidence"),
        "secondary_containment": (
            _secondary_containment(mapping(data["secondary_containment"], "secondary_containment"))
            if "secondary_containment" in data else None
        ),
        "dewatering": (
            _dewatering(mapping(data["dewatering"], "dewatering"))
            if "dewatering" in data else None
        ),
        "buoyancy_flotation": (
            _buoyancy_flotation(mapping(data["buoyancy_flotation"], "buoyancy_flotation"))
            if "buoyancy_flotation" in data else None
        ),
        "limitations": (
            "Applies 40 CFR 112 volume-balance accounting, API 421 ideal Stokes oil/sediment separation, "
            "steady-state Dupuit-Thiem / Sichardt homogeneous-aquifer drawdown, and rigid-body Archimedes "
            "buoyancy equilibrium. Layered hydrogeology, transient pumping, vault base-slab bending under "
            "uplift, NPDES turbidity limits, and fire-code valves require independent verification."
        ),
    }
