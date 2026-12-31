"""General IEC 62305-3 External Lightning Protection System (LPS) rolling-sphere, separation & down-conductor checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

# IEC 62305-3 Tables 2, 4, 10: LPL -> (rolling_sphere_R_m, max_mesh_m, down_cond_spacing_m, ki)
_LPL_TABLE: dict[str, tuple[float, float, float, float]] = {
    "I": (20.0, 5.0, 10.0, 0.08),
    "II": (30.0, 10.0, 10.0, 0.06),
    "III": (45.0, 15.0, 15.0, 0.04),
    "IV": (60.0, 20.0, 20.0, 0.04),
}

_KM_TABLE: dict[str, float] = {
    "air": 1.0,
    "concrete": 0.5,
    "brick": 0.5,
    "solid": 0.5,
}


def check_lightning_protection_iec62305(data: object) -> dict[str, Any]:
    """Verify IEC 62305-3 rolling-sphere protection, separation distances (s = ki*kc/km * l) & down-conductor spacing."""
    data = mapping(data, "input")
    req = {"evidence", "lpl_class"}
    opt = {"structure_id", "rolling_sphere_checks", "separation_checks", "perimeter_m", "down_conductor_count", "mesh_size_m"}
    check_keys(data, req, req | opt, "input")

    lpl = text(data["lpl_class"], "lpl_class").upper().replace("LPL", "").strip()
    if lpl not in _LPL_TABLE:
        raise InputError("lpl_class must be I, II, III or IV")
    R_m, max_mesh_m, max_dc_m, ki = _LPL_TABLE[lpl]

    rs_results = None
    if "rolling_sphere_checks" in data:
        rs_results = []
        for idx, raw in enumerate(sequence(data["rolling_sphere_checks"], "rolling_sphere_checks")):
            lbl = f"rolling_sphere_checks[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "terminal_height_m"},
                {"id", "mode", "terminal_height_m", "terminal_spacing_m",
                 "object_height_m", "object_distance_m"},
                lbl,
            )
            cid = text(item["id"], f"{lbl}.id")
            ht = number(item["terminal_height_m"], f"{lbl}.terminal_height_m")
            mode = text(item.get("mode", "between_terminals" if "terminal_spacing_m" in item else "single_mast"), f"{lbl}.mode").lower()
            if mode == "between_terminals":
                d = number(item["terminal_spacing_m"], f"{lbl}.terminal_spacing_m")
                if d >= 2.0 * R_m:
                    pen = R_m
                    h_prot = max(0.0, ht - pen)
                else:
                    pen = R_m - math.sqrt(R_m ** 2 - (0.5 * d) ** 2)
                    h_prot = max(0.0, ht - pen)
                rec: dict[str, Any] = {
                    "id": cid, "mode": mode, "terminal_spacing_m": d,
                    "sphere_penetration_sag_m": round(pen, 3),
                    "protected_height_at_midpoint_m": round(h_prot, 3),
                }
                if "object_height_m" in item:
                    ho = number(item["object_height_m"], f"{lbl}.object_height_m", allow_zero=True)
                    rec["object_height_m"] = ho
                    rec["status"] = "pass" if ho <= h_prot else "fail"
            elif mode == "single_mast":
                ho = number(item.get("object_height_m", 0.0), f"{lbl}.object_height_m", allow_zero=True)
                ht_eff = min(ht, R_m)
                ho_eff = min(ho, R_m)
                r_prot = max(0.0, math.sqrt(ht_eff * (2.0 * R_m - ht_eff)) - math.sqrt(ho_eff * (2.0 * R_m - ho_eff)))
                rec = {
                    "id": cid, "mode": mode, "object_height_m": ho,
                    "protection_radius_at_object_m": round(r_prot, 3),
                }
                if "object_distance_m" in item:
                    do = number(item["object_distance_m"], f"{lbl}.object_distance_m", allow_zero=True)
                    rec["object_distance_m"] = do
                    rec["status"] = "pass" if do <= r_prot else "fail"
            else:
                raise InputError(f"{lbl}.mode must be between_terminals or single_mast")
            rs_results.append(rec)

    sep_results = None
    if "separation_checks" in data:
        sep_results = []
        for idx, raw in enumerate(sequence(data["separation_checks"], "separation_checks")):
            lbl = f"separation_checks[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "length_l_m"},
                {"id", "length_l_m", "kc", "material", "km", "provided_separation_m"},
                lbl,
            )
            sid_c = text(item["id"], f"{lbl}.id")
            l_m = number(item["length_l_m"], f"{lbl}.length_l_m")
            kc = number(item.get("kc", 0.66), f"{lbl}.kc")
            if "km" in item:
                km = number(item["km"], f"{lbl}.km")
            else:
                mat = text(item.get("material", "air"), f"{lbl}.material").lower()
                if mat not in _KM_TABLE:
                    raise InputError(f"{lbl}.material must be one of {sorted(_KM_TABLE)}")
                km = _KM_TABLE[mat]
            s_req_m = (ki * kc / km) * l_m
            s_rec: dict[str, Any] = {
                "id": sid_c, "ki": ki, "kc": kc, "km": km, "length_l_m": l_m,
                "required_separation_m": round(s_req_m, 4),
                "required_separation_in": round(s_req_m * 39.37008, 2),
            }
            if "provided_separation_m" in item:
                s_prov = number(item["provided_separation_m"], f"{lbl}.provided_separation_m", allow_zero=True)
                s_rec["provided_separation_m"] = s_prov
                s_rec["status"] = "pass" if s_prov >= s_req_m else "fail"
            sep_results.append(s_rec)

    dc_info = None
    if "perimeter_m" in data:
        perim = number(data["perimeter_m"], "perimeter_m")
        min_dc = max(2, math.ceil(perim / max_dc_m))
        dc_info = {"perimeter_m": perim, "max_spacing_m": max_dc_m, "min_down_conductors": min_dc}
        if "down_conductor_count" in data:
            cnt = data["down_conductor_count"]
            if isinstance(cnt, bool) or not isinstance(cnt, int) or cnt < 1:
                raise InputError("down_conductor_count must be a positive integer")
            dc_info["provided_count"] = cnt
            dc_info["avg_spacing_m"] = round(perim / cnt, 2)
            dc_info["status"] = "pass" if cnt >= min_dc else "fail"

    mesh_info = None
    if "mesh_size_m" in data:
        ms = number(data["mesh_size_m"], "mesh_size_m")
        mesh_info = {"provided_mesh_m": ms, "max_mesh_m": max_mesh_m, "status": "pass" if ms <= max_mesh_m else "fail"}

    return {
        "status": "partial",
        "structure_id": text(data.get("structure_id", "lps_structure"), "structure_id"),
        "evidence": text(data["evidence"], "evidence"),
        "lpl_class": lpl,
        "rolling_sphere_radius_m": R_m,
        "max_mesh_size_m": max_mesh_m,
        "max_down_conductor_spacing_m": max_dc_m,
        "ki": ki,
        "rolling_sphere_checks": rs_results,
        "separation_checks": sep_results,
        "down_conductors": dc_info,
        "mesh_check": mesh_info,
        "limitations": (
            "Applies IEC 62305-3 rolling-sphere geometry, simplified separation distance s = ki*kc*l/km, and "
            "Table 2/4 mesh/down-conductor spacing limits. Detailed 3-D CAD rolling-sphere intersections, "
            "multi-level roof kc network current splitting (Annex C), natural steel-frame bonding, and "
            "IEC 62305-2 risk assessment require independent verification."
        ),
    }
