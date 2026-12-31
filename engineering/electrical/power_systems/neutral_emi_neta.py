"""General triplen-harmonic neutral/K-factor derating, Biot-Savart magnetic-field EMI clearance & NETA IR checker."""

from __future__ import annotations

import cmath
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _triplen_neutral_and_kfactor(spec: dict[str, Any]) -> dict[str, Any]:
    """Compute triplen-harmonic neutral current, double-neutral trigger & IEEE C57.110 transformer derating."""
    req = {"phase_fundamental_amps", "harmonics"}
    opt = {"fundamental_neutral_unbalance_amps", "P_ec_r_pu", "neutral_ampacity_amps", "evidence"}
    check_keys(spec, req, req | opt, "triplen_neutral_and_kfactor")
    I1 = number(spec["phase_fundamental_amps"], "triplen_neutral_and_kfactor.phase_fundamental_amps")
    In_fund = number(spec.get("fundamental_neutral_unbalance_amps", 0.0), "fundamental_neutral_unbalance_amps", allow_zero=True)
    pec_r = number(spec.get("P_ec_r_pu", 0.15), "P_ec_r_pu", allow_zero=True)

    sum_ih2 = I1 ** 2
    sum_ih2_h2 = I1 ** 2
    sum_triplen_n2 = In_fund ** 2
    triplens: list[dict[str, Any]] = []

    for idx, raw in enumerate(sequence(spec["harmonics"], "triplen_neutral_and_kfactor.harmonics")):
        lbl = f"harmonics[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"order"}, {"order", "current_amps", "pct_of_I1"}, lbl)
        h = item["order"]
        if isinstance(h, bool) or not isinstance(h, int) or h < 2:
            raise InputError(f"{lbl}.order must be an integer >= 2")
        if "current_amps" in item:
            ih = number(item["current_amps"], f"{lbl}.current_amps", allow_zero=True)
        elif "pct_of_I1" in item:
            ih = (number(item["pct_of_I1"], f"{lbl}.pct_of_I1", allow_zero=True) / 100.0) * I1
        else:
            raise InputError(f"{lbl} requires current_amps or pct_of_I1")

        sum_ih2 += ih ** 2
        sum_ih2_h2 += (ih ** 2) * (h ** 2)
        if h % 3 == 0:
            # Zero-sequence triplen harmonics (3, 9, 15, ...) add 3x arithmetically in the neutral!
            in_h = 3.0 * ih
            sum_triplen_n2 += in_h ** 2
            triplens.append({"order": h, "phase_amps": round(ih, 2), "neutral_amps": round(in_h, 2)})

    I_phase_rms = math.sqrt(sum_ih2)
    I_neutral_rms = math.sqrt(sum_triplen_n2)
    ratio_n_ph = I_neutral_rms / I_phase_rms
    F_HL = sum_ih2_h2 / sum_ih2  # IEEE C57.110 harmonic loss factor (equals K-factor when I_rms = 1 pu)
    k_factor = sum_ih2_h2 / (I_phase_rms ** 2)
    i_max_pu = math.sqrt((1.0 + pec_r) / (1.0 + F_HL * pec_r))

    out: dict[str, Any] = {
        "I_phase_rms_amps": round(I_phase_rms, 2),
        "I_neutral_rms_amps": round(I_neutral_rms, 2),
        "neutral_to_phase_ratio": round(ratio_n_ph, 3),
        "double_neutral_recommended": ratio_n_ph > 1.0,
        "triplen_components": triplens,
        "harmonic_loss_factor_FHL": round(F_HL, 3),
        "K_factor": round(k_factor, 2),
        "P_ec_r_pu": pec_r,
        "ieee_c57_110_max_loading_pu": round(i_max_pu, 4),
        "ieee_c57_110_derating_pct": round(100.0 * (1.0 - i_max_pu), 2),
    }
    if "neutral_ampacity_amps" in spec:
        n_amp = number(spec["neutral_ampacity_amps"], "neutral_ampacity_amps")
        out["neutral_ampacity_amps"] = n_amp
        out["neutral_status"] = "pass" if I_neutral_rms <= n_amp else "fail"
    return out


def _biot_savart_uT(conductors: list[tuple[float, float, complex]], xt: float, yt: float) -> float:
    """Exact 2-D phasor Biot-Savart magnetic flux density B_rms (microTesla) at (xt, yt) [m]."""
    bx = 0j
    by = 0j
    for xc, yc, ic in conductors:
        dx = xt - xc
        dy = yt - yc
        r2 = dx * dx + dy * dy
        if r2 < 1e-10:
            return math.inf
        # mu0 / (2*pi) = 0.2 uT*m/A
        fac = 0.2 * ic / r2
        bx += -fac * dy
        by += fac * dx
    return math.sqrt(abs(bx) ** 2 + abs(by) ** 2)


def _magnetic_field_emi(spec: dict[str, Any]) -> dict[str, Any]:
    """2-D multi-conductor AC/DC Biot-Savart magnetic flux density (uT & mG) & minimum EMI clearance solver."""
    req = {"conductors", "targets"}
    opt = {"max_flux_uT", "solve_clearance_axis", "evidence"}
    check_keys(spec, req, req | opt, "magnetic_field_emi")

    conds: list[tuple[float, float, complex]] = []
    for idx, raw in enumerate(sequence(spec["conductors"], "magnetic_field_emi.conductors")):
        lbl = f"conductors[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"x_m", "y_m", "current_amps"}, {"x_m", "y_m", "current_amps", "phase_deg"}, lbl)
        xc = signed_number(item["x_m"], f"{lbl}.x_m")
        yc = signed_number(item["y_m"], f"{lbl}.y_m")
        ia = signed_number(item["current_amps"], f"{lbl}.current_amps")
        ph = signed_number(item.get("phase_deg", 0.0), f"{lbl}.phase_deg")
        conds.append((xc, yc, cmath.rect(ia, math.radians(ph))))
    if not conds:
        raise InputError("magnetic_field_emi.conductors must not be empty")

    cx_mean = sum(c[0] for c in conds) / len(conds)
    cy_mean = sum(c[1] for c in conds) / len(conds)
    default_lim = number(spec["max_flux_uT"], "magnetic_field_emi.max_flux_uT") if "max_flux_uT" in spec else None

    rows: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(spec["targets"], "magnetic_field_emi.targets")):
        lbl = f"targets[{idx}]"
        item = mapping(raw, lbl)
        check_keys(item, {"id", "x_m", "y_m"}, {"id", "x_m", "y_m", "max_flux_uT"}, lbl)
        xt = signed_number(item["x_m"], f"{lbl}.x_m")
        yt = signed_number(item["y_m"], f"{lbl}.y_m")
        b_ut = _biot_savart_uT(conds, xt, yt)
        lim = number(item["max_flux_uT"], f"{lbl}.max_flux_uT") if "max_flux_uT" in item else default_lim
        rec: dict[str, Any] = {
            "id": text(item["id"], f"{lbl}.id"),
            "flux_density_uT": round(b_ut, 4) if math.isfinite(b_ut) else None,
            "flux_density_mG": round(b_ut * 10.0, 3) if math.isfinite(b_ut) else None,
        }
        if lim is not None:
            rec["max_flux_uT"] = lim
            rec["status"] = "pass" if (math.isfinite(b_ut) and b_ut <= lim) else "fail"
            # Solve minimum radial clearance along centroid->target ray
            dx = xt - cx_mean
            dy = yt - cy_mean
            norm = math.hypot(dx, dy)
            ux, uy = (dx / norm, dy / norm) if norm > 1e-9 else (1.0, 0.0)
            lo = max(0.05, max(math.hypot(c[0] - cx_mean, c[1] - cy_mean) for c in conds) + 0.02)
            hi = lo
            while hi < 100.0 and _biot_savart_uT(conds, cx_mean + hi * ux, cy_mean + hi * uy) > lim:
                hi *= 1.5
            for _ in range(50):
                mid = 0.5 * (lo + hi)
                if _biot_savart_uT(conds, cx_mean + mid * ux, cy_mean + mid * uy) > lim:
                    lo = mid
                else:
                    hi = mid
            rec["min_clearance_from_bundle_center_m"] = round(0.5 * (lo + hi), 3)
            rec["min_clearance_from_bundle_center_in"] = round(0.5 * (lo + hi) * 39.37008, 2)
        rows.append(rec)
    return {"targets": rows}


def _neta_insulation_resistance(spec: dict[str, Any]) -> dict[str, Any]:
    """ANSI/NETA ATS-2025 temperature- & run-length-corrected insulation resistance, PI and DAR audit."""
    req = {"tests"}
    opt = {"reference_temp_C", "min_pi", "min_dar", "evidence"}
    check_keys(spec, req, req | opt, "neta_insulation_resistance")
    t_ref = signed_number(spec.get("reference_temp_C", 20.0), "neta_insulation_resistance.reference_temp_C")
    min_pi = number(spec.get("min_pi", 2.0), "neta_insulation_resistance.min_pi")
    min_dar = number(spec.get("min_dar", 1.25), "neta_insulation_resistance.min_dar")

    rows: list[dict[str, Any]] = []
    all_ok = True
    for idx, raw in enumerate(sequence(spec["tests"], "neta_insulation_resistance.tests")):
        lbl = f"tests[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "measured_mohm"},
            {"id", "measured_mohm", "temp_C", "run_length_ft", "min_mohm_per_100ft",
             "min_mohm_fixed", "measured_30s_mohm", "measured_10min_mohm", "apply_temp_correction"},
            lbl,
        )
        tid = text(item["id"], f"{lbl}.id")
        r_meas = number(item["measured_mohm"], f"{lbl}.measured_mohm", allow_zero=True)
        t_c = signed_number(item.get("temp_C", t_ref), f"{lbl}.temp_C")
        do_tc = item.get("apply_temp_correction", True)
        if not isinstance(do_tc, bool):
            raise InputError(f"{lbl}.apply_temp_correction must be a boolean")
        # IEEE 43 / NETA Table 100.14 halving per 10 C rule: K_T = 2^((T - T_ref)/10)
        kt = (2.0 ** ((t_c - t_ref) / 10.0)) if do_tc else 1.0
        r_corr = r_meas * kt

        # Length-normalized minimum (ANSI/NETA ATS-2025 §7.4 busway: R_min = R_base * (100 / L_ft))
        r_min = None
        if "min_mohm_per_100ft" in item and "run_length_ft" in item:
            base_100 = number(item["min_mohm_per_100ft"], f"{lbl}.min_mohm_per_100ft")
            L_ft = number(item["run_length_ft"], f"{lbl}.run_length_ft")
            r_min = base_100 * (100.0 / L_ft)
        elif "min_mohm_fixed" in item:
            r_min = number(item["min_mohm_fixed"], f"{lbl}.min_mohm_fixed")

        ir_ok = True if r_min is None else (r_corr >= r_min)
        rec: dict[str, Any] = {
            "id": tid,
            "measured_mohm": r_meas,
            "temp_correction_factor": round(kt, 4),
            "corrected_mohm": round(r_corr, 2),
            "min_required_mohm": round(r_min, 2) if r_min is not None else None,
            "ir_status": "pass" if ir_ok else "fail",
        }
        row_ok = ir_ok
        if "measured_10min_mohm" in item and r_meas > 0:
            pi = number(item["measured_10min_mohm"], f"{lbl}.measured_10min_mohm", allow_zero=True) / r_meas
            rec["PI"] = round(pi, 3)
            rec["pi_status"] = "pass" if pi >= min_pi else "fail"
            row_ok = row_ok and (pi >= min_pi)
        if "measured_30s_mohm" in item:
            r30 = number(item["measured_30s_mohm"], f"{lbl}.measured_30s_mohm")
            dar = r_meas / r30
            rec["DAR"] = round(dar, 3)
            rec["dar_status"] = "pass" if dar >= min_dar else "fail"
            row_ok = row_ok and (dar >= min_dar)
        rec["status"] = "pass" if row_ok else "fail"
        if not row_ok:
            all_ok = False
        rows.append(rec)
    return {"all_pass": all_ok, "failing_ids": [r["id"] for r in rows if r["status"] != "pass"], "tests": rows}


def check_neutral_emi_and_insulation(data: object) -> dict[str, Any]:
    """Screen triplen neutral heating / IEEE C57.110 K-factor derating, Biot-Savart EMI clearance & NETA IR tests."""
    data = mapping(data, "input")
    allowed = {"study_id", "evidence", "triplen_neutral_and_kfactor", "magnetic_field_emi", "neta_insulation_resistance"}
    check_keys(data, {"evidence"}, allowed, "input")
    if not any(k in data for k in ("triplen_neutral_and_kfactor", "magnetic_field_emi", "neta_insulation_resistance")):
        raise InputError(
            "provide at least one of triplen_neutral_and_kfactor, magnetic_field_emi or neta_insulation_resistance"
        )
    return {
        "status": "partial",
        "study_id": text(data.get("study_id", "neutral_emi_neta"), "study_id"),
        "evidence": text(data["evidence"], "evidence"),
        "triplen_neutral_and_kfactor": (
            _triplen_neutral_and_kfactor(mapping(data["triplen_neutral_and_kfactor"], "triplen_neutral_and_kfactor"))
            if "triplen_neutral_and_kfactor" in data else None
        ),
        "magnetic_field_emi": (
            _magnetic_field_emi(mapping(data["magnetic_field_emi"], "magnetic_field_emi"))
            if "magnetic_field_emi" in data else None
        ),
        "neta_insulation_resistance": (
            _neta_insulation_resistance(mapping(data["neta_insulation_resistance"], "neta_insulation_resistance"))
            if "neta_insulation_resistance" in data else None
        ),
        "limitations": (
            "Applies IEEE C57.110 harmonic eddy-loss derating, 2-D free-space Biot-Savart magnetic field (neglecting "
            "ferromagnetic conduit/tray shielding, which is conservative), and IEEE 43 / ANSI/NETA ATS-2025 "
            "temperature- and length-normalized insulation resistance checks. Confirm exact manufacturer NETA "
            "test-voltage & busway formulas independently."
        ),
    }
