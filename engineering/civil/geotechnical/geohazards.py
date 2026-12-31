"""General geotechnical hazard checker: seismic liquefaction/lateral spread, expansive heave/slab curling/frost, and spatial anomaly zoning."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import Point, Polygon, mapping as shp_mapping
from shapely.ops import unary_union

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

_FT_TO_M = 0.3048
_PA_KSF = 2.1162166  # 1 atm = 101.325 kPa in ksf


def _liquefaction(spec: dict[str, Any]) -> dict[str, Any]:
    """Boulanger & Idriss (2014) CPT/SPT liquefaction triggering, settlement (Yoshimine) & Zhang (2004) LDI lateral spread."""
    req = {"pga_g", "Mw", "groundwater_depth_ft", "layers"}
    opt = {
        "method", "min_fs_liquefaction", "ground_slope_pct",
        "free_face_height_ft", "free_face_distance_ft", "evidence",
    }
    check_keys(spec, req, req | opt, "liquefaction")
    method = text(spec.get("method", "cpt"), "liquefaction.method").lower()
    if method not in ("cpt", "spt"):
        raise InputError("liquefaction.method must be cpt or spt")
    pga = number(spec["pga_g"], "liquefaction.pga_g")
    Mw = number(spec["Mw"], "liquefaction.Mw")
    gwt_ft = number(spec["groundwater_depth_ft"], "liquefaction.groundwater_depth_ft", allow_zero=True)
    min_fs = number(spec.get("min_fs_liquefaction", 1.1), "liquefaction.min_fs_liquefaction")

    msf = min(1.8, 6.9 * math.exp(-Mw / 4.0) - 0.058)

    layers_raw = sequence(spec["layers"], "liquefaction.layers")
    if not layers_raw:
        raise InputError("liquefaction.layers must not be empty")

    rows: list[dict[str, Any]] = []
    tot_settlement_in = 0.0
    ldi_ft = 0.0
    min_layer_fs = math.inf
    liq_layers = 0

    for idx, raw in enumerate(layers_raw):
        lbl = f"liquefaction.layers[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"depth_ft", "thickness_ft"},
            {"id", "depth_ft", "thickness_ft", "sigma_v_ksf", "sigma_vp_ksf",
             "unit_weight_pcf", "qc1ncs", "N1_60cs", "Ic", "plastic_nonliquefiable"},
            lbl,
        )
        lid = text(item.get("id", f"L{idx + 1}"), f"{lbl}.id")
        z_ft = number(item["depth_ft"], f"{lbl}.depth_ft")
        dz_ft = number(item["thickness_ft"], f"{lbl}.thickness_ft")
        gamma = number(item.get("unit_weight_pcf", 120.0), f"{lbl}.unit_weight_pcf")

        if "sigma_v_ksf" in item:
            sv = number(item["sigma_v_ksf"], f"{lbl}.sigma_v_ksf")
        else:
            sv = (gamma * z_ft) / 1000.0
        if "sigma_vp_ksf" in item:
            svp = number(item["sigma_vp_ksf"], f"{lbl}.sigma_vp_ksf")
        else:
            u_ksf = max(0.0, (z_ft - gwt_ft) * 62.4 / 1000.0)
            svp = max(0.05, sv - u_ksf)

        ic_val = number(item["Ic"], f"{lbl}.Ic", allow_zero=True) if "Ic" in item else None
        nonliq = bool(item.get("plastic_nonliquefiable", False)) or (z_ft < gwt_ft) or (ic_val is not None and ic_val >= 2.6)

        z_m = min(34.0, z_ft * _FT_TO_M)
        alpha_z = -1.012 - 1.126 * math.sin(z_m / 11.73 + 5.133)
        beta_z = 0.106 + 0.118 * math.sin(z_m / 11.28 + 5.142)
        rd = min(1.0, math.exp(alpha_z + beta_z * Mw))
        csr = 0.65 * pga * (sv / svp) * rd

        if nonliq:
            rows.append({
                "id": lid, "depth_ft": z_ft, "thickness_ft": dz_ft,
                "susceptible": False, "csr": round(csr, 4), "crr": None, "fs_liq": None,
                "volumetric_strain_pct": 0.0, "settlement_in": 0.0, "gamma_max_pct": 0.0,
            })
            continue

        if method == "cpt":
            if "qc1ncs" not in item:
                raise InputError(f"{lbl} requires qc1ncs for CPT liquefaction")
            q = number(item["qc1ncs"], f"{lbl}.qc1ncs")
            q_cap = min(q, 211.0)
            crr75 = math.exp((q_cap / 113.0) + ((q_cap / 1000.0) ** 2) - ((q_cap / 140.0) ** 3) + ((q_cap / 137.0) ** 4) - 2.80)
            c_sig = min(0.3, 1.0 / max(37.3 - 8.27 * (q_cap ** 0.264), 1.0))
            dr = max(0.2, min(1.0, 0.478 * (q ** 0.264) - 1.063))
            n_eq = 46.0 * (dr ** 2)
        else:
            if "N1_60cs" not in item:
                raise InputError(f"{lbl} requires N1_60cs for SPT liquefaction")
            n1 = number(item["N1_60cs"], f"{lbl}.N1_60cs", allow_zero=True)
            n_cap = min(n1, 37.0)
            crr75 = math.exp((n_cap / 14.1) + ((n_cap / 126.0) ** 2) - ((n_cap / 23.6) ** 3) + ((n_cap / 25.4) ** 4) - 2.80)
            c_sig = min(0.3, 1.0 / max(18.9 - 2.55 * math.sqrt(n_cap), 1.0))
            dr = max(0.2, min(1.0, math.sqrt(n1 / 46.0)))
            n_eq = n1

        k_sig = min(1.1, max(0.4, 1.0 - c_sig * math.log(svp / _PA_KSF)))
        crr = min(2.0, crr75 * msf * k_sig)
        fs = crr / csr if csr > 0 else 10.0
        min_layer_fs = min(min_layer_fs, fs)
        if fs < min_fs:
            liq_layers += 1

        # Post-liquefaction shear strain & volumetric reconsolidation strain (Idriss & Boulanger 2008)
        gamma_lim = max(0.0, 1.859 * ((1.1 - dr) ** 3))
        f_alpha = 0.032 + 0.69 * math.sqrt(dr) - 0.13 * dr
        if fs >= 2.0:
            gamma_max = 0.0
        elif fs <= f_alpha:
            gamma_max = gamma_lim
        else:
            gamma_max = min(gamma_lim, 0.035 * (2.0 - fs) * ((1.0 - f_alpha) / max(fs - f_alpha, 1e-6)))
        eps_v = 1.5 * math.exp(-0.369 * math.sqrt(max(n_eq, 0.1))) * min(0.08, gamma_max)
        d_sett_in = eps_v * dz_ft * 12.0
        tot_settlement_in += d_sett_in
        ldi_ft += gamma_max * dz_ft

        rows.append({
            "id": lid, "depth_ft": z_ft, "thickness_ft": dz_ft, "susceptible": True,
            "rd": round(rd, 4), "csr": round(csr, 4), "crr_7p5": round(crr75, 4),
            "K_sigma": round(k_sig, 4), "crr": round(crr, 4),
            "fs_liq": round(fs, 3), "status": "pass" if fs >= min_fs else "liquefies",
            "gamma_max_pct": round(gamma_max * 100.0, 2),
            "volumetric_strain_pct": round(eps_v * 100.0, 2),
            "settlement_in": round(d_sett_in, 3),
        })

    lat_spread: dict[str, Any] = {"LDI_ft": round(ldi_ft, 3), "LDI_in": round(ldi_ft * 12.0, 2)}
    if "ground_slope_pct" in spec:
        S_pct = number(spec["ground_slope_pct"], "liquefaction.ground_slope_pct", allow_zero=True)
        ld_ft = (S_pct + 0.2) * ldi_ft
        lat_spread["gentle_slope_LD_ft"] = round(ld_ft, 3)
        lat_spread["gentle_slope_LD_in"] = round(ld_ft * 12.0, 2)
    if "free_face_height_ft" in spec and "free_face_distance_ft" in spec:
        H_ff = number(spec["free_face_height_ft"], "liquefaction.free_face_height_ft")
        L_ff = number(spec["free_face_distance_ft"], "liquefaction.free_face_distance_ft")
        ratio = L_ff / H_ff
        ld_ff_ft = 6.0 * (ratio ** -0.8) * ldi_ft
        lat_spread["free_face_L_over_H"] = round(ratio, 2)
        lat_spread["free_face_LD_ft"] = round(ld_ff_ft, 3)
        lat_spread["free_face_LD_in"] = round(ld_ff_ft * 12.0, 2)

    return {
        "method": method,
        "MSF": round(msf, 4),
        "min_fs_liquefaction": round(min_layer_fs, 3) if math.isfinite(min_layer_fs) else None,
        "liquefying_layer_count": liq_layers,
        "total_settlement_in": round(tot_settlement_in, 3),
        "lateral_spreading": lat_spread,
        "status": "pass" if liq_layers == 0 else "liquefaction_triggered",
        "layers": rows,
    }


def _expansive_heave_curling_frost(spec: dict[str, Any]) -> dict[str, Any]:
    """Expansive-clay vertical swell heave, slab-on-grade shrinkage/thermal curling, and Stefan frost depth."""
    allowed = {"swell_layers", "max_heave_in", "slab_curling", "frost_depth", "evidence"}
    check_keys(spec, set(), allowed, "ground_movement")
    if not any(k in spec for k in ("swell_layers", "slab_curling", "frost_depth")):
        raise InputError("ground_movement requires at least one of swell_layers, slab_curling or frost_depth")

    out: dict[str, Any] = {}
    if "swell_layers" in spec:
        tot_heave = 0.0
        s_rows: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(spec["swell_layers"], "swell_layers")):
            lbl = f"swell_layers[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"thickness_ft", "free_swell_pct"},
                {"id", "thickness_ft", "free_swell_pct", "swell_pressure_ksf", "overburden_ksf"},
                lbl,
            )
            th = number(item["thickness_ft"], f"{lbl}.thickness_ft")
            fs_pct = number(item["free_swell_pct"], f"{lbl}.free_swell_pct", allow_zero=True)
            if "swell_pressure_ksf" in item and "overburden_ksf" in item:
                ps = number(item["swell_pressure_ksf"], f"{lbl}.swell_pressure_ksf")
                po = number(item["overburden_ksf"], f"{lbl}.overburden_ksf", allow_zero=True)
                supp = max(0.0, 1.0 - po / ps)
            else:
                supp = 1.0
            eff_pct = fs_pct * supp
            dh_in = (eff_pct / 100.0) * th * 12.0
            tot_heave += dh_in
            s_rows.append({
                "id": text(item.get("id", f"S{idx + 1}"), f"{lbl}.id"),
                "effective_swell_pct": round(eff_pct, 3),
                "heave_in": round(dh_in, 3),
            })
        h_out: dict[str, Any] = {"total_heave_in": round(tot_heave, 3), "layers": s_rows}
        if "max_heave_in" in spec:
            lim = number(spec["max_heave_in"], "max_heave_in")
            h_out["max_heave_in"] = lim
            h_out["status"] = "pass" if tot_heave <= lim else "fail"
        out["expansive_heave"] = h_out

    if "slab_curling" in spec:
        sc = mapping(spec["slab_curling"], "slab_curling")
        check_keys(
            sc, {"joint_spacing_ft", "slab_thickness_in"},
            {"joint_spacing_ft", "slab_thickness_in", "differential_shrinkage_strain",
             "temp_diff_F", "thermal_alpha_per_F", "max_curl_in"},
            "slab_curling",
        )
        L_in = number(sc["joint_spacing_ft"], "slab_curling.joint_spacing_ft") * 12.0
        h_in = number(sc["slab_thickness_in"], "slab_curling.slab_thickness_in")
        eps_sh = number(sc.get("differential_shrinkage_strain", 0.0), "slab_curling.differential_shrinkage_strain", allow_zero=True)
        dT = number(sc.get("temp_diff_F", 0.0), "slab_curling.temp_diff_F", allow_zero=True)
        alpha = number(sc.get("thermal_alpha_per_F", 5.5e-6), "slab_curling.thermal_alpha_per_F")
        eps_tot = eps_sh + alpha * dT
        # Unrestrained parabolic edge curl: delta = eps_diff * L^2 / (8 * h)
        delta_in = (eps_tot * (L_in ** 2)) / (8.0 * h_in)
        c_out: dict[str, Any] = {
            "total_differential_strain": round(eps_tot, 7),
            "unrestrained_edge_curl_in": round(delta_in, 4),
        }
        if "max_curl_in" in sc:
            lim = number(sc["max_curl_in"], "slab_curling.max_curl_in")
            c_out["max_curl_in"] = lim
            c_out["status"] = "pass" if delta_in <= lim else "fail"
        out["slab_curling"] = c_out

    if "frost_depth" in spec:
        fd = mapping(spec["frost_depth"], "frost_depth")
        check_keys(
            fd, {"freezing_index_F_days", "k_frozen_btu_hr_ft_F", "dry_unit_weight_pcf", "moisture_fraction"},
            {"freezing_index_F_days", "k_frozen_btu_hr_ft_F", "dry_unit_weight_pcf", "moisture_fraction",
             "n_surface_factor", "insulation_R_value", "embedment_depth_ft"},
            "frost_depth",
        )
        FI = number(fd["freezing_index_F_days"], "frost_depth.freezing_index_F_days")
        n_fac = number(fd.get("n_surface_factor", 0.8), "frost_depth.n_surface_factor")
        kf = number(fd["k_frozen_btu_hr_ft_F"], "frost_depth.k_frozen_btu_hr_ft_F")
        gd = number(fd["dry_unit_weight_pcf"], "frost_depth.dry_unit_weight_pcf")
        w = number(fd["moisture_fraction"], "frost_depth.moisture_fraction")
        Lw = 143.4 * gd * w  # BTU/ft^3
        zf_ft = math.sqrt((48.0 * kf * (n_fac * FI)) / Lw)
        # Equivalent soil thickness of rigid insulation R (hr*ft^2*F/BTU): d_eq = R * kf
        R_ins = number(fd.get("insulation_R_value", 0.0), "frost_depth.insulation_R_value", allow_zero=True)
        d_eq_ft = R_ins * kf
        zf_net_ft = max(0.0, zf_ft - d_eq_ft)
        f_out: dict[str, Any] = {
            "latent_heat_Lw_btu_per_ft3": round(Lw, 1),
            "uninsulated_frost_depth_ft": round(zf_ft, 3),
            "insulation_equiv_soil_ft": round(d_eq_ft, 3),
            "net_frost_depth_below_insulation_ft": round(zf_net_ft, 3),
        }
        if "embedment_depth_ft" in fd:
            emb = number(fd["embedment_depth_ft"], "frost_depth.embedment_depth_ft", allow_zero=True)
            f_out["embedment_depth_ft"] = emb
            f_out["status"] = "pass" if emb >= zf_net_ft else "fail"
        out["frost_depth"] = f_out
    return out


def _spatial_anomaly_zoning(spec: dict[str, Any]) -> dict[str, Any]:
    """Classify building pads against geophysical karst/void anomaly logs & export GeoJSON exclusion buffers."""
    req = {"anomalies", "pads"}
    opt = {"no_build_threshold", "pin_grout_threshold", "threshold_direction", "default_buffer_ft", "evidence"}
    check_keys(spec, req, req | opt, "spatial_anomaly_zoning")
    direction = text(spec.get("threshold_direction", "above"), "spatial_anomaly_zoning.threshold_direction").lower()
    if direction not in ("above", "below"):
        raise InputError("threshold_direction must be 'above' or 'below'")
    nb_th = signed_number(spec["no_build_threshold"], "no_build_threshold") if "no_build_threshold" in spec else None
    pg_th = signed_number(spec["pin_grout_threshold"], "pin_grout_threshold") if "pin_grout_threshold" in spec else None
    def_buf = number(spec.get("default_buffer_ft", 25.0), "default_buffer_ft", allow_zero=True)

    def _classify_val(val: float) -> str:
        if direction == "above":
            if nb_th is not None and val >= nb_th:
                return "no_build"
            if pg_th is not None and val >= pg_th:
                return "pin_grout"
            return "clear"
        if nb_th is not None and val <= nb_th:
            return "no_build"
        if pg_th is not None and val <= pg_th:
            return "pin_grout"
        return "clear"

    nb_geoms: list[Any] = []
    pg_geoms: list[Any] = []
    features: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(spec["anomalies"], "anomalies")):
        lbl = f"anomalies[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "x", "y"},
            {"id", "x", "y", "value", "severity", "buffer_ft"},
            lbl,
        )
        aid = text(item["id"], f"{lbl}.id")
        x = signed_number(item["x"], f"{lbl}.x")
        y = signed_number(item["y"], f"{lbl}.y")
        buf = number(item.get("buffer_ft", def_buf), f"{lbl}.buffer_ft", allow_zero=True)
        if "severity" in item:
            sev = text(item["severity"], f"{lbl}.severity").lower()
            if sev not in ("clear", "pin_grout", "no_build"):
                raise InputError(f"{lbl}.severity must be clear, pin_grout or no_build")
        elif "value" in item:
            sev = _classify_val(signed_number(item["value"], f"{lbl}.value"))
        else:
            raise InputError(f"{lbl} requires value or severity")
        if sev == "clear":
            continue
        geom = Point(x, y).buffer(max(buf, 0.1), quad_segs=16)
        (nb_geoms if sev == "no_build" else pg_geoms).append(geom)
        features.append({
            "type": "Feature",
            "properties": {"id": aid, "zone": sev, "buffer_ft": buf},
            "geometry": shp_mapping(geom),
        })

    nb_union = unary_union(nb_geoms) if nb_geoms else None
    pg_union = unary_union(pg_geoms) if pg_geoms else None

    pad_results: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(spec["pads"], "pads")):
        lbl = f"pads[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"id", "polygon"}, {"id", "polygon"}, lbl)
        pid = text(item["id"], f"{lbl}.id")
        pts = [(signed_number(p[0], f"{lbl}.x"), signed_number(p[1], f"{lbl}.y")) for p in sequence(item["polygon"], f"{lbl}.polygon")]
        poly = Polygon(pts)
        if not poly.is_valid or poly.area <= 0:
            raise InputError(f"{lbl}.polygon must be a valid non-empty polygon")
        nb_area = float(poly.intersection(nb_union).area) if nb_union is not None else 0.0
        pg_area = float(poly.intersection(pg_union).area) if pg_union is not None else 0.0
        if nb_area > 1e-6:
            zclass = "no_build"
        elif pg_area > 1e-6:
            zclass = "pin_grout"
        else:
            zclass = "clear"
        pad_results.append({
            "id": pid,
            "pad_area_ft2": round(poly.area, 1),
            "no_build_overlap_ft2": round(nb_area, 1),
            "pin_grout_overlap_ft2": round(pg_area, 1),
            "classification": zclass,
        })

    return {
        "no_build_anomaly_count": len(nb_geoms),
        "pin_grout_anomaly_count": len(pg_geoms),
        "pads": pad_results,
        "geojson": {"type": "FeatureCollection", "features": features},
    }


def check_geohazards_and_ground_movement(data: object) -> dict[str, Any]:
    """Screen seismic liquefaction/lateral spread, expansive-clay heave/slab curling/frost, and spatial anomaly zoning."""
    data = mapping(data, "input")
    allowed = {"site_id", "evidence", "liquefaction", "ground_movement", "spatial_anomaly_zoning"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("liquefaction", "ground_movement", "spatial_anomaly_zoning")):
        raise InputError("provide at least one of liquefaction, ground_movement or spatial_anomaly_zoning")
    return {
        "status": "partial",
        "site_id": text(data.get("site_id", "geohazard_site"), "site_id"),
        "evidence": text(data["evidence"], "evidence"),
        "liquefaction": _liquefaction(mapping(data["liquefaction"], "liquefaction")) if "liquefaction" in data else None,
        "ground_movement": _expansive_heave_curling_frost(mapping(data["ground_movement"], "ground_movement")) if "ground_movement" in data else None,
        "spatial_anomaly_zoning": (
            _spatial_anomaly_zoning(mapping(data["spatial_anomaly_zoning"], "spatial_anomaly_zoning"))
            if "spatial_anomaly_zoning" in data else None
        ),
        "limitations": (
            "Applies Boulanger & Idriss (2014) CPT/SPT liquefaction triggering, Idriss-Boulanger/Yoshimine "
            "settlement, Zhang (2004) LDI lateral spread, 1-D swell heave, unrestrained slab edge curl, "
            "Stefan frost penetration, and 2-D Shapely anomaly-buffer intersections. Site-specific fines "
            "content/Ic calibration, dynamic soil-structure interaction, slab restraint/self-weight curl "
            "reduction, and borehole confirmation of geophysical anomalies require independent review."
        ),
    }
