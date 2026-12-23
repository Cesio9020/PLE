"""Screen supplied interior-raceway options; not a whole-project optimizer."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.cable_constraints import check_cable_constraints
from engineering.electrical.cable_design.raceway_circuit import check_raceway_circuit


def _candidate_status(raceway: dict[str, Any], constraints: dict[str, Any], *, check_upstream: bool) -> str:
    comparisons = [
        raceway["ampacity_comparison"], raceway["circuit_drop_comparison"],
        constraints["set_count_comparison"], constraints["parallel_size_comparison"],
        constraints["egc_area_comparison"], constraints["egc_material_comparison"],
        constraints["raceway_fill_comparison"], constraints["raceway_reference_size_comparison"],
        constraints["individual_conductor_fit_comparison"],
        "pass" if constraints["jam_comparison"] == "not_applicable" else constraints["jam_comparison"],
    ]
    if check_upstream:
        comparisons.append(raceway["cumulative_drop_comparison"])
    if constraints["terminals"] is None:
        comparisons.append("inconclusive")
    for terminal in constraints["terminals"] or []:
        comparisons.extend([terminal["size_comparison"], terminal["count_comparison"]])
    return ("fail" if "fail" in comparisons else
            "inconclusive" if any(value != "pass" for value in comparisons) else "pass")


def screen_raceway_candidates(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"evidence", "candidates"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["evidence"], "evidence")
    candidates = sequence(data["candidates"], "candidates")
    if not candidates or len(candidates) > 1000:
        raise InputError("candidates must contain between 1 and 1000 entries")
    seen = set()
    common: dict[str, object] = {}
    results = []
    missing_inputs = []
    for index, raw in enumerate(candidates):
        label = f"candidates[{index}]"
        candidate = mapping(raw, label)
        fields = {"id", "raceway_check", "constraints", "installed_cost_usd", "cost_evidence"}
        check_keys(candidate, fields - {"installed_cost_usd", "cost_evidence"}, fields, label)
        ident = text(candidate["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another candidate")
        seen.add(ident)
        for key in ("installed_cost_usd", "cost_evidence"):
            if candidate.get(key) is None:
                missing_inputs.append(f"{label}.{key}")
        cost = (number(candidate["installed_cost_usd"], f"{label}.installed_cost_usd", allow_zero=True)
                if candidate.get("installed_cost_usd") is not None else None)
        cost_evidence = (text(candidate["cost_evidence"], f"{label}.cost_evidence")
                         if candidate.get("cost_evidence") is not None else None)
        raceway = check_raceway_circuit(candidate["raceway_check"])
        constraints = check_cable_constraints(candidate["constraints"])
        raceway_inputs = raceway["inputs"]
        constraint_inputs = constraints["inputs"]
        r_sets, c_sets = raceway_inputs["sets"], constraint_inputs["sets"]
        if (raceway["circuit"] != constraints["circuit"] or
                (r_sets is not None and c_sets is not None and r_sets != c_sets)):
            raise InputError(f"{label} circuit and set count must match between checks")
        comparable_fields = (
            "circuit", "design_current_a", "vd_load_a", "phases", "system_voltage_v",
            "one_way_length_ft", "power_factor", "upstream_drop_pct",
            "circuit_vd_limit_pct", "cumulative_vd_limit_pct",
        )
        for field in comparable_fields:
            value = raceway_inputs[field]
            if value is not None:
                if field in common and common[field] != value:
                    raise InputError(f"{label} must use the same circuit, load, path and voltage-drop criteria")
                common[field] = value
        status = _candidate_status(raceway, constraints, check_upstream=True)
        if status != "fail" and (r_sets is None or c_sets is None or
                                  any(raceway_inputs[field] is None for field in comparable_fields)):
            status = "inconclusive"
        results.append({
            "id": ident, "implemented_checks": status,
            "installed_cost_usd": cost, "cost_evidence": cost_evidence,
            "raceway": raceway, "constraints": constraints,
        })
    passing = [item for item in results if item["implemented_checks"] == "pass"]
    priced = [item for item in passing if item["installed_cost_usd"] is not None and item["cost_evidence"] is not None]
    priced.sort(key=lambda item: (item["installed_cost_usd"], item["id"]))
    unresolved = [item["id"] for item in results if item["implemented_checks"] == "inconclusive"]
    unpriced = [item["id"] for item in passing if item["installed_cost_usd"] is None or item["cost_evidence"] is None]
    ranking_status = ("inconclusive" if unresolved or unpriced else "ranked" if passing else "no_passing_candidates")
    confirmed_lowest = priced[0]["id"] if priced else None
    return {
        "status": "partial", "evidence": evidence, "candidates": results, "missing_inputs": missing_inputs,
        "ranking_status": ranking_status, "unresolved_candidate_ids": unresolved,
        "unpriced_passing_candidate_ids": unpriced,
        "lowest_priced_confirmed_passing_candidate": confirmed_lowest,
        "lowest_cost_passing_candidate": confirmed_lowest if ranking_status == "ranked" else None,
        "limitations": (
            "Ranks only the supplied options by caller-supplied cost after the implemented "
            "individual circuit comparisons. A confirmed priced candidate is provisional when "
            "other options have inconclusive checks or passing options lack cost evidence. "
            "Does not verify candidate completeness, source "
            "values, protection, connected equipment, tray or duct bank heating, path-wide "
            "voltage-drop budgets, shared size limits, the project quantity break or global "
            "cost optimality. A passing candidate is not a compliant or approved design."
        ),
    }
