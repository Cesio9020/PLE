"""General ISO 9613-2 / ASHRAE 8-octave-band outdoor acoustic propagation, Maekawa barrier & silencer checker."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text

_OCTAVE_HZ = (63, 125, 250, 500, 1000, 2000, 4000, 8000)
# IEC 61672 standard A-weighting corrections (dB) at 63..8000 Hz
_A_WEIGHT_DB = (-26.2, -16.1, -8.6, -3.2, 0.0, 1.2, 1.0, -1.1)
# ISO 9613-1 Table 2 atmospheric absorption alpha (dB/km) at 20 C, 50% RH
_ISO_ALPHA_DB_KM = (0.1, 0.4, 1.0, 1.9, 3.7, 9.7, 32.8, 117.0)
_SPEED_OF_SOUND_M_S = 343.0


def _parse_8band(raw: object, lbl: str) -> list[float]:
    seq = sequence(raw, lbl)
    if len(seq) != 8:
        raise InputError(f"{lbl} must have exactly 8 octave-band values (63..8000 Hz)")
    return [signed_number(v, f"{lbl}[{i}]") for i, v in enumerate(seq)]


def _log_sum(levels_db: list[float]) -> float:
    valid = [L for L in levels_db if L > -200.0]
    if not valid:
        return -999.0
    m = max(valid)
    return m + 10.0 * math.log10(sum(10.0 ** ((L - m) / 10.0) for L in valid))


def _maekawa_barrier_db(delta_m: float, freq_hz: float, max_cap_db: float = 20.0) -> float:
    """ISO 9613-2 / Maekawa single-edge barrier diffraction loss (dB)."""
    if delta_m <= 0.0:
        return 0.0
    lam = _SPEED_OF_SOUND_M_S / freq_hz
    nf = (2.0 * delta_m) / lam
    att = 10.0 * math.log10(3.0 + 20.0 * nf)
    return min(max_cap_db, max(0.0, att))


def analyze_acoustics_and_attenuation(data: object) -> dict[str, Any]:
    """Compute ISO 9613-2 8-octave-band receiver Lp, Maekawa barrier loss, silencer IL & overall dBA."""
    data = mapping(data, "input")
    req = {"evidence", "sources", "receivers"}
    opt = {"site_id", "hemispherical_ground", "include_atm_absorption"}
    check_keys(data, req, req | opt, "input")

    hemi = data.get("hemispherical_ground", True)
    incl_atm = data.get("include_atm_absorption", True)
    if not isinstance(hemi, bool) or not isinstance(incl_atm, bool):
        raise InputError("hemispherical_ground and include_atm_absorption must be booleans")
    div_const = 8.0 if hemi else 11.0  # 20*log10(d) + 8 (Q=2 hemispherical) vs +11 (Q=1 spherical)

    sources: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(data["sources"], "sources")):
        lbl = f"sources[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "x_m", "y_m", "lw_octave_db"},
            {"id", "x_m", "y_m", "z_m", "count", "lw_octave_db", "silencer_il_db", "barrier_height_m", "barrier_distance_from_source_m"},
            lbl,
        )
        lw = _parse_8band(item["lw_octave_db"], f"{lbl}.lw_octave_db")
        sil = _parse_8band(item["silencer_il_db"], f"{lbl}.silencer_il_db") if "silencer_il_db" in item else [0.0] * 8
        cnt = number(item.get("count", 1.0), f"{lbl}.count")
        cnt_db = 10.0 * math.log10(cnt)
        eff_lw = [lw[i] + cnt_db - sil[i] for i in range(8)]
        sources.append({
            "id": text(item["id"], f"{lbl}.id"),
            "x": signed_number(item["x_m"], f"{lbl}.x_m"),
            "y": signed_number(item["y_m"], f"{lbl}.y_m"),
            "z": signed_number(item.get("z_m", 2.0), f"{lbl}.z_m"),
            "eff_lw": eff_lw,
            "bar_h": signed_number(item["barrier_height_m"], f"{lbl}.barrier_height_m") if "barrier_height_m" in item else None,
            "bar_d": number(item["barrier_distance_from_source_m"], f"{lbl}.barrier_distance_from_source_m") if "barrier_distance_from_source_m" in item else None,
        })
    if not sources:
        raise InputError("sources must not be empty")

    recv_results: list[dict[str, Any]] = []
    for r_i, raw in enumerate(sequence(data["receivers"], "receivers")):
        lbl = f"receivers[{r_i}]"
        item = mapping(raw, lbl)
        check_keys(item, {"id", "x_m", "y_m"}, {"id", "x_m", "y_m", "z_m", "limit_dba"}, lbl)
        rx = signed_number(item["x_m"], f"{lbl}.x_m")
        ry = signed_number(item["y_m"], f"{lbl}.y_m")
        rz = signed_number(item.get("z_m", 1.5), f"{lbl}.z_m")

        band_contribs: list[list[float]] = [[] for _ in range(8)]
        source_dba: list[dict[str, Any]] = []
        for s in sources:
            horiz = math.hypot(rx - s["x"], ry - s["y"])
            d_sr = max(1.0, math.hypot(horiz, rz - s["z"]))
            a_div = 20.0 * math.log10(d_sr) + div_const

            # Optional single screen/barrier path difference delta = d_sb + d_br - d_sr
            delta_m = 0.0
            if s["bar_h"] is not None and s["bar_d"] is not None and 0.0 < s["bar_d"] < horiz:
                d_sb = math.hypot(s["bar_d"], s["bar_h"] - s["z"])
                d_br = math.hypot(horiz - s["bar_d"], s["bar_h"] - rz)
                # Line of sight height at barrier
                z_los = s["z"] + (rz - s["z"]) * (s["bar_d"] / horiz)
                if s["bar_h"] > z_los:
                    delta_m = max(0.0, d_sb + d_br - d_sr)

            lp_s_a: list[float] = []
            for bi, f_hz in enumerate(_OCTAVE_HZ):
                a_atm = (_ISO_ALPHA_DB_KM[bi] * d_sr / 1000.0) if incl_atm else 0.0
                a_bar = _maekawa_barrier_db(delta_m, f_hz)
                lp = s["eff_lw"][bi] - a_div - a_atm - a_bar
                band_contribs[bi].append(lp)
                lp_s_a.append(lp + _A_WEIGHT_DB[bi])
            source_dba.append({
                "source_id": s["id"],
                "distance_m": round(d_sr, 2),
                "path_diff_delta_m": round(delta_m, 3),
                "contribution_dba": round(_log_sum(lp_s_a), 2),
            })

        total_bands = [_log_sum(band_contribs[bi]) for bi in range(8)]
        total_bands_a = [total_bands[bi] + _A_WEIGHT_DB[bi] for bi in range(8)]
        total_dba = _log_sum(total_bands_a)
        total_db_lin = _log_sum(total_bands)
        dom_idx = max(range(8), key=lambda i: total_bands_a[i])

        rec: dict[str, Any] = {
            "id": text(item["id"], f"{lbl}.id"),
            "total_dBA": round(total_dba, 2),
            "total_dB_linear": round(total_db_lin, 2),
            "dominant_a_weighted_band_hz": _OCTAVE_HZ[dom_idx],
            "octave_lp_db": {str(f): round(total_bands[i], 2) for i, f in enumerate(_OCTAVE_HZ)},
            "source_contributions": sorted(source_dba, key=lambda x: -x["contribution_dba"]),
        }
        if "limit_dba" in item:
            lim = number(item["limit_dba"], f"{lbl}.limit_dba")
            rec["limit_dBA"] = lim
            rec["margin_or_exceedance_dB"] = round(lim - total_dba, 2)
            rec["required_additional_attenuation_dB"] = round(max(0.0, total_dba - lim), 2)
            rec["status"] = "pass" if total_dba <= lim else "fail"
        recv_results.append(rec)

    return {
        "status": "partial",
        "site_id": text(data.get("site_id", "acoustic_site"), "site_id"),
        "evidence": text(data["evidence"], "evidence"),
        "propagation_model": "ISO_9613_2_hemispherical" if hemi else "ISO_9613_2_spherical",
        "receivers": recv_results,
        "limitations": (
            "Applies ISO 9613-2 point-source divergence, ISO 9613-1 20C/50%RH atmospheric absorption, "
            "Maekawa single-edge barrier diffraction (capped at 20 dB), and IEC 61672 A-weighting. "
            "Soft-ground porous absorption Agr, facade reflections, meteorological inversion/wind gradients, "
            "and tonal penalties require independent acoustic modeling."
        ),
    }
