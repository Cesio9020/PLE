"""General 3-phase busway/RPP load balancing (normal & N-1), ISO/IEC 30134-2 PUE meter audit & feeder loss NPV."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text

_PHASE_WEIGHTS: dict[str, tuple[float, float, float]] = {
    "A": (1.0, 0.0, 0.0),
    "B": (0.0, 1.0, 0.0),
    "C": (0.0, 0.0, 1.0),
    "AB": (0.5, 0.5, 0.0),
    "BC": (0.0, 0.5, 0.5),
    "CA": (0.5, 0.0, 0.5),
    "ABC": (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0),
}


def _summarize_bus(kw_a: float, kw_b: float, kw_c: float, v_ll: float, pf: float, max_unb: float) -> dict[str, Any]:
    v_ln = v_ll / math.sqrt(3.0)
    ia = (kw_a * 1000.0) / (v_ln * pf)
    ib = (kw_b * 1000.0) / (v_ln * pf)
    ic = (kw_c * 1000.0) / (v_ln * pf)
    avg = (ia + ib + ic) / 3.0
    unb = (100.0 * max(abs(ia - avg), abs(ib - avg), abs(ic - avg)) / avg) if avg > 1e-9 else 0.0
    # Vector sum of 120-deg displaced fundamental phase currents: I_N = sqrt(Ia^2+Ib^2+Ic^2 - IaIb - IbIc - IcIa)
    i_n = math.sqrt(max(0.0, ia * ia + ib * ib + ic * ic - ia * ib - ib * ic - ic * ia))
    return {
        "total_kw": round(kw_a + kw_b + kw_c, 2),
        "phase_kw": {"A": round(kw_a, 2), "B": round(kw_b, 2), "C": round(kw_c, 2)},
        "phase_amps": {"A": round(ia, 2), "B": round(ib, 2), "C": round(ic, 2)},
        "neutral_fundamental_amps": round(i_n, 2),
        "unbalance_pct": round(unb, 2),
        "max_unbalance_pct": max_unb,
        "status": "pass" if unb <= max_unb else "fail",
    }


def _phase_balancing(spec: dict[str, Any]) -> dict[str, Any]:
    """Check 3-phase A/B/C balance under normal and N-1 dual-corded failover + optional greedy rebalancing."""
    req = {"voltage_ll_v", "loads"}
    opt = {"power_factor", "max_unbalance_pct", "optimize_rebalance", "evidence"}
    check_keys(spec, req, req | opt, "phase_balancing")
    v_ll = number(spec["voltage_ll_v"], "phase_balancing.voltage_ll_v")
    pf = number(spec.get("power_factor", 0.98), "phase_balancing.power_factor")
    if pf > 1.0:
        raise InputError("phase_balancing.power_factor must be <= 1.0")
    max_unb = number(spec.get("max_unbalance_pct", 5.0), "phase_balancing.max_unbalance_pct", allow_zero=True)
    opt_rebal = spec.get("optimize_rebalance", False)
    if not isinstance(opt_rebal, bool):
        raise InputError("phase_balancing.optimize_rebalance must be a boolean")

    loads: list[dict[str, Any]] = []
    for idx, raw in enumerate(sequence(spec["loads"], "phase_balancing.loads")):
        lbl = f"loads[{idx}]"
        item = mapping(raw, lbl)
        check_keys(
            item, {"id", "kw"},
            {"id", "kw", "phase", "bus_a_phase", "bus_b_phase", "bus_a_share", "dual_corded"},
            lbl,
        )
        lid = text(item["id"], f"{lbl}.id")
        kw = number(item["kw"], f"{lbl}.kw", allow_zero=True)
        dual = item.get("dual_corded", "bus_b_phase" in item)
        if not isinstance(dual, bool):
            raise InputError(f"{lbl}.dual_corded must be a boolean")
        pa = text(item.get("bus_a_phase", item.get("phase", "ABC")), f"{lbl}.bus_a_phase").upper()
        pb = text(item.get("bus_b_phase", pa), f"{lbl}.bus_b_phase").upper() if dual else None
        if pa not in _PHASE_WEIGHTS or (pb is not None and pb not in _PHASE_WEIGHTS):
            raise InputError(f"{lbl} phase must be one of {sorted(_PHASE_WEIGHTS)}")
        share_a = number(item.get("bus_a_share", 0.5 if dual else 1.0), f"{lbl}.bus_a_share", allow_zero=True)
        if share_a > 1.0:
            raise InputError(f"{lbl}.bus_a_share must be <= 1.0")
        loads.append({"id": lid, "kw": kw, "dual": dual, "pa": pa, "pb": pb, "share_a": share_a})
    if not loads:
        raise InputError("phase_balancing.loads must not be empty")

    def _accumulate(items: list[dict[str, Any]], mode: str) -> tuple[list[float], list[float]]:
        ba = [0.0, 0.0, 0.0]
        bb = [0.0, 0.0, 0.0]
        for ld in items:
            if mode == "normal":
                wa = _PHASE_WEIGHTS[ld["pa"]]
                for i in range(3):
                    ba[i] += ld["kw"] * ld["share_a"] * wa[i]
                if ld["dual"] and ld["pb"] is not None:
                    wb = _PHASE_WEIGHTS[ld["pb"]]
                    for i in range(3):
                        bb[i] += ld["kw"] * (1.0 - ld["share_a"]) * wb[i]
            elif mode == "failover_to_A":
                wa = _PHASE_WEIGHTS[ld["pa"]]
                for i in range(3):
                    ba[i] += ld["kw"] * wa[i]
            elif mode == "failover_to_B":
                if ld["dual"] and ld["pb"] is not None:
                    wb = _PHASE_WEIGHTS[ld["pb"]]
                    for i in range(3):
                        bb[i] += ld["kw"] * wb[i]
                else:
                    wa = _PHASE_WEIGHTS[ld["pa"]]
                    for i in range(3):
                        ba[i] += ld["kw"] * wa[i]
        return ba, bb

    ba_n, bb_n = _accumulate(loads, "normal")
    ba_fa, _ = _accumulate(loads, "failover_to_A")
    _, bb_fb = _accumulate(loads, "failover_to_B")
    has_dual = any(ld["dual"] for ld in loads)

    out: dict[str, Any] = {
        "normal_bus_A": _summarize_bus(*ba_n, v_ll, pf, max_unb),
        "normal_bus_B": _summarize_bus(*bb_n, v_ll, pf, max_unb) if has_dual else None,
        "failover_all_on_bus_A": _summarize_bus(*ba_fa, v_ll, pf, max_unb) if has_dual else None,
        "failover_all_on_bus_B": _summarize_bus(*bb_fb, v_ll, pf, max_unb) if has_dual else None,
    }

    if opt_rebal:
        # Greedy LPT assignment preserving single-phase vs line-to-line load types
        sorted_lds = sorted(loads, key=lambda d: -d["kw"])
        totals_a = [0.0, 0.0, 0.0]
        totals_b = [0.0, 0.0, 0.0]
        reassigned: list[dict[str, Any]] = []
        for ld in sorted_lds:
            def _pick(orig: str, totals: list[float], add_kw: float) -> str:
                if orig == "ABC":
                    cands = ("ABC",)
                elif len(orig) == 2:
                    cands = ("AB", "BC", "CA")
                else:
                    cands = ("A", "B", "C")
                best_p = orig
                best_spread = math.inf
                for c in cands:
                    w = _PHASE_WEIGHTS[c]
                    trial = [totals[i] + add_kw * w[i] for i in range(3)]
                    sp = max(trial) - min(trial)
                    if sp < best_spread - 1e-9:
                        best_spread = sp
                        best_p = c
                w = _PHASE_WEIGHTS[best_p]
                for i in range(3):
                    totals[i] += add_kw * w[i]
                return best_p

            new_pa = _pick(ld["pa"], totals_a, ld["kw"])
            new_pb = _pick(ld["pb"], totals_b, ld["kw"]) if (ld["dual"] and ld["pb"] is not None) else None
            reassigned.append({**ld, "pa": new_pa, "pb": new_pb})
        r_ba_n, r_bb_n = _accumulate(reassigned, "normal")
        r_ba_fa, _ = _accumulate(reassigned, "failover_to_A")
        _, r_bb_fb = _accumulate(reassigned, "failover_to_B")
        out["rebalanced_plan"] = {
            "normal_bus_A": _summarize_bus(*r_ba_n, v_ll, pf, max_unb),
            "normal_bus_B": _summarize_bus(*r_bb_n, v_ll, pf, max_unb) if has_dual else None,
            "failover_all_on_bus_A": _summarize_bus(*r_ba_fa, v_ll, pf, max_unb) if has_dual else None,
            "failover_all_on_bus_B": _summarize_bus(*r_bb_fb, v_ll, pf, max_unb) if has_dual else None,
            "assignments": [
                {"id": r["id"], "bus_a_phase": r["pa"], **({"bus_b_phase": r["pb"]} if r["pb"] else {})}
                for r in reassigned
            ],
        }
    return out


def _pue_energy_audit(spec: dict[str, Any]) -> dict[str, Any]:
    """ISO/IEC 30134-2 PUE/DCiE meter closure audit and/or Al-vs-Cu feeder / transformer loss capitalization."""
    allowed = {"pue_meters", "loss_comparison", "evidence"}
    check_keys(spec, set(), allowed, "pue_energy_audit")
    if "pue_meters" not in spec and "loss_comparison" not in spec:
        raise InputError("pue_energy_audit requires pue_meters and/or loss_comparison")

    out: dict[str, Any] = {}
    if "pue_meters" in spec:
        pm = mapping(spec["pue_meters"], "pue_energy_audit.pue_meters")
        check_keys(
            pm, {"total_facility_energy_kwh", "it_equipment_energy_kwh"},
            {"total_facility_energy_kwh", "it_equipment_energy_kwh", "category",
             "cooling_energy_kwh", "power_loss_energy_kwh", "misc_energy_kwh",
             "target_pue", "max_closure_error_pct"},
            "pue_meters",
        )
        e_tot = number(pm["total_facility_energy_kwh"], "pue_meters.total_facility_energy_kwh")
        e_it = number(pm["it_equipment_energy_kwh"], "pue_meters.it_equipment_energy_kwh")
        pue = e_tot / e_it
        dcie_pct = 100.0 * e_it / e_tot
        pue_out: dict[str, Any] = {
            "iso_30134_2_category": text(pm.get("category", "Category_1_UPS_output"), "pue_meters.category"),
            "PUE": round(pue, 4),
            "DCiE_pct": round(dcie_pct, 2),
            "overhead_energy_kwh": round(e_tot - e_it, 2),
        }
        if "target_pue" in pm:
            tgt = number(pm["target_pue"], "pue_meters.target_pue")
            pue_out["target_pue"] = tgt
            pue_out["pue_status"] = "pass" if pue <= tgt else "fail"
        if any(k in pm for k in ("cooling_energy_kwh", "power_loss_energy_kwh", "misc_energy_kwh")):
            e_cool = number(pm.get("cooling_energy_kwh", 0.0), "pue_meters.cooling_energy_kwh", allow_zero=True)
            e_pl = number(pm.get("power_loss_energy_kwh", 0.0), "pue_meters.power_loss_energy_kwh", allow_zero=True)
            e_misc = number(pm.get("misc_energy_kwh", 0.0), "pue_meters.misc_energy_kwh", allow_zero=True)
            sub_sum = e_it + e_cool + e_pl + e_misc
            err_pct = 100.0 * (e_tot - sub_sum) / e_tot
            max_err = number(pm.get("max_closure_error_pct", 2.0), "pue_meters.max_closure_error_pct", allow_zero=True)
            pue_out.update({
                "submeter_sum_kwh": round(sub_sum, 2),
                "unmetered_residual_kwh": round(e_tot - sub_sum, 2),
                "closure_error_pct": round(err_pct, 3),
                "closure_status": "pass" if abs(err_pct) <= max_err else "fail_meter_mismatch",
                "pue_components": {
                    "IT": 1.0,
                    "cooling": round(e_cool / e_it, 4),
                    "power_distribution_loss": round(e_pl / e_it, 4),
                    "misc": round(e_misc / e_it, 4),
                },
            })
        out["pue_audit"] = pue_out

    if "loss_comparison" in spec:
        lc = mapping(spec["loss_comparison"], "pue_energy_audit.loss_comparison")
        check_keys(
            lc, {"study_years", "discount_rate", "electricity_usd_per_kwh", "alternatives"},
            {"study_years", "discount_rate", "electricity_usd_per_kwh", "hours_per_year", "load_factor", "alternatives"},
            "loss_comparison",
        )
        yrs = lc["study_years"]
        if isinstance(yrs, bool) or not isinstance(yrs, int) or yrs < 1:
            raise InputError("loss_comparison.study_years must be a positive integer")
        disc = number(lc["discount_rate"], "loss_comparison.discount_rate", allow_zero=True)
        rate = number(lc["electricity_usd_per_kwh"], "loss_comparison.electricity_usd_per_kwh", allow_zero=True)
        hrs = number(lc.get("hours_per_year", 8760.0), "loss_comparison.hours_per_year")
        lf = number(lc.get("load_factor", 1.0), "loss_comparison.load_factor")
        pv_factor = sum(1.0 / ((1.0 + disc) ** y) for y in range(1, yrs + 1))

        alt_rows: list[dict[str, Any]] = []
        for idx, raw in enumerate(sequence(lc["alternatives"], "loss_comparison.alternatives")):
            lbl = f"alternatives[{idx}]"
            item = mapping(raw, lbl)
            check_keys(
                item, {"id", "initial_cost_usd"},
                {"id", "initial_cost_usd", "current_amps", "resistance_ohm_per_kft", "length_ft",
                 "parallel_sets", "phases", "no_load_loss_kw", "full_load_loss_kw"},
                lbl,
            )
            init = number(item["initial_cost_usd"], f"{lbl}.initial_cost_usd", allow_zero=True)
            loss_kw = 0.0
            if "current_amps" in item and "resistance_ohm_per_kft" in item and "length_ft" in item:
                I = number(item["current_amps"], f"{lbl}.current_amps", allow_zero=True) * lf
                r_kft = number(item["resistance_ohm_per_kft"], f"{lbl}.resistance_ohm_per_kft")
                L_ft = number(item["length_ft"], f"{lbl}.length_ft")
                n_p = number(item.get("parallel_sets", 1.0), f"{lbl}.parallel_sets")
                n_ph = number(item.get("phases", 3.0), f"{lbl}.phases")
                r_phase = (r_kft * L_ft / 1000.0) / n_p
                loss_kw += n_ph * (I ** 2) * r_phase / 1000.0
            if "no_load_loss_kw" in item or "full_load_loss_kw" in item:
                p_nl = number(item.get("no_load_loss_kw", 0.0), f"{lbl}.no_load_loss_kw", allow_zero=True)
                p_fl = number(item.get("full_load_loss_kw", 0.0), f"{lbl}.full_load_loss_kw", allow_zero=True)
                loss_kw += p_nl + p_fl * (lf ** 2)
            ann_loss_usd = loss_kw * hrs * rate
            pv_loss_usd = ann_loss_usd * pv_factor
            alt_rows.append({
                "id": text(item["id"], f"{lbl}.id"),
                "continuous_loss_kw": round(loss_kw, 3),
                "annual_loss_cost_usd": round(ann_loss_usd, 1),
                "pv_loss_cost_usd": round(pv_loss_usd, 0),
                "total_npv_usd": round(init + pv_loss_usd, 0),
            })
        if not alt_rows:
            raise InputError("loss_comparison.alternatives must not be empty")
        best = min(alt_rows, key=lambda r: r["total_npv_usd"])
        out["loss_comparison"] = {
            "lowest_npv_alternative": best["id"],
            "alternatives": alt_rows,
        }
    return out


def check_phase_balance_and_pue(data: object) -> dict[str, Any]:
    """Check 3-phase busway/RPP load balancing (normal & N-1), ISO/IEC 30134-2 PUE closure & feeder/transformer loss NPV."""
    data = mapping(data, "input")
    allowed = {"facility_id", "evidence", "phase_balancing", "pue_energy_audit"}
    check_keys(data, {"evidence"}, allowed, "input")
    if "phase_balancing" not in data and "pue_energy_audit" not in data:
        raise InputError("provide at least one of phase_balancing or pue_energy_audit")
    return {
        "status": "partial",
        "facility_id": text(data.get("facility_id", "data_hall"), "facility_id"),
        "evidence": text(data["evidence"], "evidence"),
        "phase_balancing": _phase_balancing(mapping(data["phase_balancing"], "phase_balancing")) if "phase_balancing" in data else None,
        "pue_energy_audit": _pue_energy_audit(mapping(data["pue_energy_audit"], "pue_energy_audit")) if "pue_energy_audit" in data else None,
        "limitations": (
            "Computes balanced-pf phase currents and fundamental neutral current (triplen 3rd/9th harmonics "
            "add arithmetically in the neutral and require separate verification), ISO/IEC 30134-2 energy-ratio "
            "PUE closure, and constant-load-factor I^2R loss capitalization."
        ),
    }
