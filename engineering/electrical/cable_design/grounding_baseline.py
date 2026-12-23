"""Audit an ampacity-only grounding baseline against explicit thermal alternatives."""

from __future__ import annotations

from copy import deepcopy
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.thermal_installations import _integer, check_cable_tray, check_duct_bank


def check_grounding_baseline(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {
        "circuit", "material", "sets", "selected_phase_area_cmil", "proposed_baseline_area_cmil",
        "candidate_inventory_complete", "evidence", "duct_banks", "trays", "candidates",
    }
    check_keys(data, keys, keys, "input")
    circuit = text(data["circuit"], "circuit")
    material = text(data["material"], "material")
    sets = _integer(data["sets"], "sets", 1, 1000)
    selected = number(data["selected_phase_area_cmil"], "selected_phase_area_cmil")
    proposed = number(data["proposed_baseline_area_cmil"], "proposed_baseline_area_cmil")
    complete = data["candidate_inventory_complete"]
    if not isinstance(complete, bool):
        raise InputError("candidate_inventory_complete must be a boolean")
    evidence = text(data["evidence"], "evidence")
    missing_inputs: list[str] = []

    def groups(raw_groups: object, label: str, kind: str) -> dict[str, dict[str, Any]]:
        result = {}
        for index, raw in enumerate(sequence(raw_groups, label)):
            item_label = f"{label}[{index}]"
            group = mapping(raw, item_label)
            check_keys(group, {"id", "config"}, {"id", "config"}, item_label)
            ident = text(group["id"], f"{item_label}.id")
            if ident in result:
                raise InputError(f"{item_label}.id duplicates another group")
            config = deepcopy(dict(mapping(group["config"], f"{item_label}.config")))
            if kind == "bank":
                report = check_duct_bank(config)
                target = [item for item in report["ducts"] if item["circuit"] == circuit]
                if len(target) != sets:
                    raise InputError(f"{item_label} must have one occupied duct per selected set")
            else:
                report = check_cable_tray(config)
                target = [item for item in config["circuits"] if item["id"] == circuit]
                if len(target) != 1 or target[0]["sets"] != sets:
                    raise InputError(f"{item_label} must contain the selected circuit and matching sets")
            missing_inputs.extend(f"{item_label}.config.{key}" for key in report["missing_inputs"])
            result[ident] = config
        return result

    banks = groups(data["duct_banks"], "duct_banks", "bank")
    trays = groups(data["trays"], "trays", "tray")
    if not banks and not trays:
        raise InputError("at least one occupied duct bank or tray containing the circuit is required")
    expected: dict[str, float] = {}

    def consistent(name: str, value: float) -> None:
        if name in expected and not math.isclose(expected[name], value, rel_tol=1e-12, abs_tol=0.0):
            raise InputError(f"selected circuit has inconsistent {name} across thermal groups")
        expected[name] = value

    for config in banks.values():
        consistent("conductor rating", float(config["conductor_rating_c"]))
        for duct in config["ducts"]:
            if duct["occupied"] and duct["conductor"]["circuit"] == circuit:
                conductor = duct["conductor"]
                for name, field in (
                    ("conductor count", "current_carrying_conductors"),
                    ("operating current per set", "operating_current_a"),
                    ("design current per set", "design_current_a"),
                    ("bare diameter", "bare_diameter_m"),
                    ("insulated diameter", "insulated_diameter_m"),
                    ("AC resistance", "rac_ohm_per_m"),
                ):
                    consistent(name, float(conductor[field]))
    for config in trays.values():
        consistent("conductor rating", float(config["conductor_rating_c"]))
        item = next(item for item in config["circuits"] if item["id"] == circuit)
        consistent("conductor count", float(item["current_carrying_conductors_per_set"]))
        consistent("design current per set", float(item["design_current_a"]) / sets)
        consistent("insulated diameter", float(item["diameter_m"]))
        consistent("AC resistance", float(item["rac_ohm_per_m"]))
    all_groups = {("bank", ident) for ident in banks} | {("tray", ident) for ident in trays}
    raw_candidates = sequence(data["candidates"], "candidates")
    if not raw_candidates or len(raw_candidates) > 1000:
        raise InputError("candidates must contain between 1 and 1000 entries")
    results = []
    seen = set()
    for index, raw in enumerate(raw_candidates):
        label = f"candidates[{index}]"
        candidate = mapping(raw, label)
        fields = {
            "id", "phase_area_cmil", "bare_diameter_m", "insulated_diameter_m",
            "rac_ohm_per_m", "admissibility", "evidence", "termination_limits",
        }
        check_keys(candidate, fields, fields, label)
        ident = text(candidate["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"{label}.id duplicates another candidate")
        seen.add(ident)
        area = number(candidate["phase_area_cmil"], f"{label}.phase_area_cmil")
        bare = number(candidate["bare_diameter_m"], f"{label}.bare_diameter_m")
        insulated = number(candidate["insulated_diameter_m"], f"{label}.insulated_diameter_m")
        if bare >= insulated:
            raise InputError(f"{label} bare diameter must be less than insulated diameter")
        rac = number(candidate["rac_ohm_per_m"], f"{label}.rac_ohm_per_m")
        admissibility = text(candidate["admissibility"], f"{label}.admissibility")
        if admissibility not in ("pass", "fail", "inconclusive"):
            raise InputError(f"{label}.admissibility must be pass, fail or inconclusive")
        source = text(candidate["evidence"], f"{label}.evidence")
        limits = {}
        for li, raw_limit in enumerate(sequence(candidate["termination_limits"], f"{label}.termination_limits")):
            ll = f"{label}.termination_limits[{li}]"
            item = mapping(raw_limit, ll)
            check_keys(item, {"kind", "group_id", "limit_a_per_set"}, {"kind", "group_id", "limit_a_per_set"}, ll)
            kind = text(item["kind"], f"{ll}.kind")
            group_id = text(item["group_id"], f"{ll}.group_id")
            key = (kind, group_id)
            if key not in all_groups or key in limits:
                raise InputError(f"{ll} must uniquely identify a listed bank or tray")
            limits[key] = number(item["limit_a_per_set"], f"{ll}.limit_a_per_set")
        if set(limits) != all_groups:
            raise InputError(f"{label} must provide one termination limit for every group")

        bank_configs = deepcopy(banks)
        tray_configs = deepcopy(trays)
        geometry_failure = False
        geometry_inconclusive = False
        for group_id, config in bank_configs.items():
            for duct in config["ducts"]:
                if duct["occupied"] and duct["conductor"]["circuit"] == circuit:
                    if insulated >= duct["inside_diameter_m"]:
                        if config.get("evidence") is None:
                            geometry_inconclusive = True
                        else:
                            geometry_failure = True
                    duct["conductor"].update({
                        "bare_diameter_m": bare, "insulated_diameter_m": insulated,
                        "rac_ohm_per_m": rac, "termination_limit_a": limits[("bank", group_id)],
                    })
        for group_id, config in tray_configs.items():
            for item in config["circuits"]:
                if item["id"] == circuit:
                    item.update({
                        "diameter_m": insulated, "rac_ohm_per_m": rac,
                        "termination_limit_a_per_set": limits[("tray", group_id)],
                    })
        thermal_comparison = ("fail" if geometry_failure else "inconclusive" if geometry_inconclusive else "pass")
        if not geometry_failure and not geometry_inconclusive:
            bank_reports = [check_duct_bank(config) for config in bank_configs.values()]
            tray_reports = [check_cable_tray(config) for config in tray_configs.values()]
            thermal_checks = [
                item["comparison"]
                for report in bank_reports for item in report["ducts"] if item["circuit"] == circuit
            ] + [
                item["comparison"]
                for report in tray_reports for item in report["circuits"] if item["circuit"] == circuit
            ]
            thermal_comparison = ("fail" if "fail" in thermal_checks else
                                  "inconclusive" if any(check != "pass" for check in thermal_checks) else "pass")
        status = (
            "fail" if thermal_comparison == "fail" or admissibility == "fail"
            else "inconclusive" if thermal_comparison == "inconclusive" or admissibility == "inconclusive" else "pass"
        )
        results.append({
            "id": ident, "phase_area_cmil": area, "admissibility": admissibility,
            "thermal_comparison": thermal_comparison,
            "comparison": status, "evidence": source,
        })
    passing_areas = [item["phase_area_cmil"] for item in results if item["comparison"] == "pass"]
    at_baseline = [item for item in results if item["phase_area_cmil"] == proposed]
    smaller_passes = any(area < proposed for area in passing_areas)
    smaller_unresolved = any(
        item["phase_area_cmil"] < proposed and item["comparison"] == "inconclusive"
        for item in results
    )
    if proposed > selected or smaller_passes or (
        complete and at_baseline and all(item["comparison"] == "fail" for item in at_baseline)
    ):
        comparison = "fail"
    elif complete and not smaller_unresolved and any(item["comparison"] == "pass" for item in at_baseline):
        comparison = "pass"
    else:
        comparison = "inconclusive"
    return {
        "status": "partial", "circuit": circuit, "material": material, "evidence": evidence,
        "inputs": dict(data), "missing_inputs": missing_inputs, "candidates": results,
        "smallest_passing_candidate_area_cmil": min(passing_areas) if passing_areas else None,
        "baseline_comparison": comparison,
        "limitations": (
            "Audits one supplied thermal configuration, same material and set count, "
            "against the supplied candidate list. Candidate completeness, material, "
            "terminal and project-size admissibility, operating currents, source values "
            "and the applicability of the grounding rule are not verified. Other set "
            "counts, materials, routes and configurations are not searched. Other circuits' "
            "ampacities, grounding size, protection, duct fill and overall compliance "
            "are not determined."
        ),
    }
