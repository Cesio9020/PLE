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
        constraints["individual_conductor_fit_comparison"], constraints["jam_comparison"],
    ]
    if check_upstream:
        comparisons.append(raceway["cumulative_drop_comparison"])
    for terminal in constraints["terminals"]:
        comparisons.extend([terminal["size_comparison"], terminal["count_comparison"]])
    return "fail" if "fail" in comparisons else "inconclusive" if "inconclusive" in comparisons else "pass"


def screen_raceway_candidates(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"evidence", "candidates"}
    check_keys(data, keys, keys, "input")
    evidence = text(data["evidence"], "evidence")
    candidates = sequence(data["candidates"], "candidates")
    if not candidates or len(candidates) > 1000:
        raise InputError("candidates must contain between 1 and 1000 entries")
    seen = set()
    common = None
    results = []
    for index, raw in enumerate(candidates):
        label = f"candidates[{index}]"
        candidate = mapping(raw, label)
        fields = {"id", "raceway_check", "constraints", "installed_cost_usd", "cost_evidence"}
        check_keys(candidate, fields, fields, label)
        ident = text(candidate["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another candidate")
        seen.add(ident)
        cost = number(candidate["installed_cost_usd"], f"{label}.installed_cost_usd", allow_zero=True)
        cost_evidence = text(candidate["cost_evidence"], f"{label}.cost_evidence")
        raceway = check_raceway_circuit(candidate["raceway_check"])
        constraints = check_cable_constraints(candidate["constraints"])
        raceway_inputs = raceway["inputs"]
        constraint_inputs = constraints["inputs"]
        if raceway["circuit"] != constraints["circuit"] or raceway_inputs["sets"] != constraint_inputs["sets"]:
            raise InputError(f"{label} circuit and set count must match between checks")
        comparable_fields = (
            "circuit", "design_current_a", "vd_load_a", "phases", "system_voltage_v",
            "one_way_length_ft", "power_factor", "upstream_drop_pct",
            "circuit_vd_limit_pct", "cumulative_vd_limit_pct",
        )
        current = tuple(raceway_inputs[field] for field in comparable_fields)
        if common is None:
            common = current
        elif current != common:
            raise InputError(f"{label} must use the same circuit, load, path and voltage-drop criteria")
        status = _candidate_status(raceway, constraints, check_upstream=True)
        results.append({
            "id": ident, "implemented_checks": status,
            "installed_cost_usd": cost, "cost_evidence": cost_evidence,
            "raceway": raceway, "constraints": constraints,
        })
    passing = [item for item in results if item["implemented_checks"] == "pass"]
    passing.sort(key=lambda item: (item["installed_cost_usd"], item["id"]))
    return {
        "status": "partial", "evidence": evidence, "candidates": results,
        "lowest_cost_passing_candidate": passing[0]["id"] if passing else None,
        "limitations": (
            "Ranks only the supplied options by caller-supplied cost after the implemented "
            "individual circuit comparisons. Does not verify candidate completeness, source "
            "values, protection, connected equipment, tray or duct bank heating, path-wide "
            "voltage-drop budgets, shared size limits, the project quantity break or global "
            "cost optimality. A passing candidate is not a compliant or approved design."
        ),
    }
