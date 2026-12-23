"""Exhaustive selection from a bounded set of interior-raceway options."""

from __future__ import annotations

from decimal import Decimal
from itertools import product
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.cable_constraints import check_cable_constraints
from engineering.electrical.cable_design.cable_cost import calculate_cable_cost
from engineering.electrical.cable_design.cable_project import check_cable_project
from engineering.electrical.cable_design.cable_selection import _candidate_status
from engineering.electrical.cable_design.raceway_circuit import check_raceway_circuit
from engineering.electrical.cable_design.thermal_installations import _integer


_MAX_COMBINATIONS = 10000
_COMPARABLE_FIELDS = (
    "circuit", "design_current_a", "vd_load_a", "phases", "system_voltage_v",
    "one_way_length_ft", "power_factor", "ambient_c", "circuit_vd_limit_pct",
)


def _cost_lines(raw_lines: object, prefix: str) -> list[dict[str, object]]:
    lines = sequence(raw_lines, prefix)
    converted = []
    original_ids = set()
    for index, raw in enumerate(lines):
        line = dict(mapping(raw, f"{prefix}[{index}]"))
        original_id = text(line.get("id"), f"{prefix}[{index}].id")
        if original_id in original_ids:
            raise InputError(f"{prefix} contains a duplicate line id")
        original_ids.add(original_id)
        line["id"] = f"{prefix}:{index}:{original_id}"
        converted.append(line)
    return converted


def _complete_cost_ledger(data: object) -> dict[str, Any]:
    ledger = calculate_cable_cost(data)
    if ledger["missing_inputs"]:
        raise InputError("cost inputs are incomplete: " + ", ".join(ledger["missing_inputs"]))
    return ledger


def optimize_raceway_project(data: object) -> dict[str, Any]:
    """Find a minimum among supplied individually screened options, within a fixed bound."""
    data = mapping(data, "input")
    keys = {
        "evidence", "count_above_cmil", "maximum_distinct_sizes", "maximum_sets",
        "quantity_break_ft", "conductor_discount_fraction", "fixed_cost_lines",
        "circuit_inventory_complete", "cost_inventory_complete", "paths_complete",
        "circuits", "paths",
    }
    check_keys(data, keys, keys, "input")
    evidence = text(data["evidence"], "evidence")
    for field in ("circuit_inventory_complete", "cost_inventory_complete", "paths_complete"):
        if data[field] is not True:
            raise InputError(f"{field} must be confirmed true before project selection")
    threshold = number(data["count_above_cmil"], "count_above_cmil")
    max_sizes = _integer(data["maximum_distinct_sizes"], "maximum_distinct_sizes", 1, 1000)
    max_sets = _integer(data["maximum_sets"], "maximum_sets", 1, 1000)
    cost_base = {
        "evidence": evidence, "inventory_complete": True,
        "quantity_break_ft": data["quantity_break_ft"],
        "conductor_discount_fraction": data["conductor_discount_fraction"],
    }
    fixed_lines = sequence(data["fixed_cost_lines"], "fixed_cost_lines")
    circuits = sequence(data["circuits"], "circuits")
    paths = sequence(data["paths"], "paths")
    if not circuits or len(circuits) > 1000:
        raise InputError("circuits must contain between 1 and 1000 entries")
    if not paths or len(paths) > 1000:
        raise InputError("paths must contain between 1 and 1000 entries")

    fixed = _cost_lines(fixed_lines, "fixed")
    parsed_circuits = []
    seen_circuits = set()
    sizes: dict[str, float] = {}
    comparable_by_circuit: dict[str, tuple[object, ...]] = {}
    for ci, raw in enumerate(circuits):
        label = f"circuits[{ci}]"
        circuit = mapping(raw, label)
        check_keys(circuit, {"id", "options"}, {"id", "options"}, label)
        ident = text(circuit["id"], f"{label}.id")
        if ident in seen_circuits:
            raise InputError(f"{label}.id duplicates another circuit")
        seen_circuits.add(ident)
        options = sequence(circuit["options"], f"{label}.options")
        if not options or len(options) > 1000:
            raise InputError(f"{label}.options must contain between 1 and 1000 entries")
        parsed_options = []
        seen_options = set()
        for oi, option_raw in enumerate(options):
            option_label = f"{label}.options[{oi}]"
            option = mapping(option_raw, option_label)
            fields = {"id", "phase_size", "raceway_check", "constraints", "cost_lines"}
            check_keys(option, fields, fields, option_label)
            option_id = text(option["id"], f"{option_label}.id")
            if option_id in seen_options:
                raise InputError(f"{option_label}.id duplicates another option")
            seen_options.add(option_id)
            size = text(option["phase_size"], f"{option_label}.phase_size")
            raceway = check_raceway_circuit(option["raceway_check"])
            constraints = check_cable_constraints(option["constraints"])
            for name, result in (("raceway_check", raceway), ("constraints", constraints)):
                if result["missing_inputs"]:
                    raise InputError(f"{option_label}.{name} inputs are incomplete: "
                                     + ", ".join(result["missing_inputs"]))
            r_inputs = raceway["inputs"]
            c_inputs = constraints["inputs"]
            if ident != raceway["circuit"] or ident != constraints["circuit"] or r_inputs["sets"] != c_inputs["sets"]:
                raise InputError(f"{option_label} circuit and set count must match both checks")
            current = tuple(r_inputs[field] for field in _COMPARABLE_FIELDS)
            if ident in comparable_by_circuit and current != comparable_by_circuit[ident]:
                raise InputError(f"{option_label} must use the same circuit, load, route and individual criteria")
            comparable_by_circuit[ident] = current
            area = number(c_inputs["phase_area_cmil"], f"{option_label}.constraints.phase_area_cmil")
            if size in sizes and sizes[size] != area:
                raise InputError(f"{option_label} gives a different area for the same phase size")
            sizes[size] = area
            line_list = _cost_lines(option["cost_lines"], f"c{ci}o{oi}")
            if not line_list or not any(line.get("category") == "conductor" for line in line_list):
                raise InputError(f"{option_label}.cost_lines must include conductor footage")
            ledger = _complete_cost_ledger({**cost_base, "lines": line_list})
            if Decimal(ledger["conductor_length_ft"]) <= 0:
                raise InputError(f"{option_label}.cost_lines must include positive conductor footage")
            parsed_options.append({
                "id": option_id, "phase_size": size, "raceway": raceway,
                "constraints": constraints, "cost_lines": line_list,
                "individual_status": _candidate_status(raceway, constraints, check_upstream=False),
            })
        parsed_circuits.append({"id": ident, "options": parsed_options})
    if len(set(sizes.values())) != len(sizes):
        raise InputError("phase sizes with the same area must use one canonical label")
    if fixed:
        _complete_cost_ledger({**cost_base, "lines": fixed})

    parsed_paths = []
    referenced = set()
    for pi, raw in enumerate(paths):
        label = f"paths[{pi}]"
        path = mapping(raw, label)
        fields = {"id", "evidence", "initial_voltage_v", "initial_upstream_pct", "segments"}
        check_keys(path, fields, fields, label)
        segments = sequence(path["segments"], f"{label}.segments")
        parsed_segments = []
        for si, segment_raw in enumerate(segments):
            segment_label = f"{label}.segments[{si}]"
            segment = mapping(segment_raw, segment_label)
            segment_fields = {"circuit", "cumulative_limit_pct", "reset_before", "evidence"}
            check_keys(segment, segment_fields, segment_fields, segment_label)
            circuit_id = text(segment["circuit"], f"{segment_label}.circuit")
            if circuit_id not in seen_circuits:
                raise InputError(f"{segment_label}.circuit must identify a listed circuit")
            referenced.add(circuit_id)
            parsed_segments.append(dict(segment))
        parsed_paths.append({**dict(path), "segments": parsed_segments})
    if referenced != seen_circuits:
        raise InputError("every listed circuit must occur in at least one path")

    def project_review(choice: tuple[dict[str, Any], ...]) -> dict[str, Any]:
        selected = {c["id"]: option for c, option in zip(parsed_circuits, choice)}
        project_circuits = [
            {
                "id": circuit["id"], "phase_size": option["phase_size"],
                "phase_area_cmil": option["constraints"]["inputs"]["phase_area_cmil"],
                "sets": option["constraints"]["inputs"]["sets"],
                "evidence": option["constraints"]["evidence"],
            }
            for circuit, option in zip(parsed_circuits, choice)
        ]
        project_paths = []
        for path in parsed_paths:
            segments = []
            for segment in path["segments"]:
                r = selected[segment["circuit"]]["raceway"]
                segments.append({
                    **segment, "voltage_v": r["inputs"]["system_voltage_v"],
                    "drop_pct": r["drop_pct"],
                    "circuit_limit_pct": r["inputs"]["circuit_vd_limit_pct"],
                })
            project_paths.append({**path, "segments": segments})
        return check_cable_project({
            "evidence": evidence, "inventory_complete": True, "count_above_cmil": threshold,
            "maximum_distinct_sizes": max_sizes, "maximum_sets": max_sets,
            "circuits": project_circuits, "paths": project_paths,
        })

    # Validate all paths even when individual checks leave no selectable option.
    project_review(tuple(c["options"][0] for c in parsed_circuits))
    eligible = [
        [option for option in circuit["options"] if option["individual_status"] == "pass"]
        for circuit in parsed_circuits
    ]
    combinations = 0 if any(not options for options in eligible) else 1
    for options in eligible:
        combinations *= len(options)
        if combinations > _MAX_COMBINATIONS:
            raise InputError(f"search exceeds {_MAX_COMBINATIONS} combinations; narrow the candidate set")
    best: dict[str, Any] | None = None
    best_cost: Decimal | None = None
    feasible = 0
    for choice in product(*eligible):
        project = project_review(choice)
        if project["size_standardization_comparison"] != "pass":
            continue
        if any(c["sets_comparison"] != "pass" for c in project["circuits"]):
            continue
        if any(
            segment["circuit_comparison"] != "pass" or segment["cumulative_comparison"] != "pass"
            for path in project["paths"] for segment in path["segments"]
        ):
            continue
        ledger_lines = fixed + [line for option in choice for line in option["cost_lines"]]
        ledger = _complete_cost_ledger({**cost_base, "lines": ledger_lines})
        total = Decimal(ledger["listed_installed_usd"])
        feasible += 1
        if best_cost is None or total < best_cost:
            best_cost = total
            best = {
                "selected_options": [
                    {
                        "circuit": circuit["id"], "option": option["id"],
                        "raceway_review": option["raceway"],
                        "constraints_review": option["constraints"],
                    }
                    for circuit, option in zip(parsed_circuits, choice)
                ],
                "project_review": project, "cost_ledger": ledger,
            }
    unresolved = any(
        option["individual_status"] == "inconclusive"
        for circuit in parsed_circuits for option in circuit["options"]
    )
    if best is not None:
        outcome = "candidate_found_with_inconclusive_options" if unresolved else "minimum_among_supplied_options"
    else:
        outcome = "inconclusive" if unresolved else "no_combination_passes_implemented_checks"
    return {
        "status": "partial", "search_outcome": outcome, "evidence": evidence,
        "inputs": dict(data),
        "individual_screen": [
            {
                "circuit": circuit["id"],
                "options": [
                    {"id": option["id"], "implemented_checks": option["individual_status"]}
                    for option in circuit["options"]
                ],
            }
            for circuit in parsed_circuits
        ],
        "combinations_examined": combinations, "passing_combinations": feasible,
        "inconclusive_options_excluded": unresolved, "lowest_cost_passing_combination": best,
        "limitations": (
            "Exhaustive only over individually passing, caller-supplied interior-raceway options "
            "and listed paths, with a fixed search limit. The result is not proof of global cost "
            "optimality or code compliance. Cost quantities and prices, candidate completeness, "
            "path completeness, source data and resets are not verified. Duct-bank/tray shared "
            "heating, protection coordination, multi-condition voltage drop, equipment compatibility "
            "and other unimplemented criteria require separate engineering review. Candidate "
            "upstream-drop inputs are ignored; listed paths supply the cumulative basis."
        ),
    }
