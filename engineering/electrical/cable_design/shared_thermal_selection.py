"""Bounded selection with recalculated shared duct-bank and tray heating."""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from itertools import product
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.electrical.cable_design.ampacity_floor import check_ampacity_floor
from engineering.electrical.cable_design.cable_constraints import check_common_cable_constraints
from engineering.electrical.cable_design.cable_project import check_cable_project
from engineering.electrical.cable_design.grounding_baseline import check_grounding_baseline
from engineering.electrical.cable_design.project_selection import _complete_cost_ledger, _cost_lines, _MAX_COMBINATIONS
from engineering.electrical.cable_design.raceway_circuit import _temperature
from engineering.electrical.cable_design.thermal_installations import _integer, check_cable_tray, check_duct_bank
from engineering.electrical.cable_design.voltage_drop import check_voltage_drop_circuit


def optimize_shared_thermal_project(data: object) -> dict[str, Any]:
    """Compare explicit options using shared thermal models and supplied reviews."""
    data = mapping(data, "input")
    keys = {
        "evidence", "circuit_inventory_complete", "cost_inventory_complete",
        "paths_complete", "thermal_inventory_complete", "conductor_rating_c",
        "count_above_cmil", "maximum_distinct_sizes", "maximum_sets",
        "quantity_break_ft", "conductor_discount_fraction", "fixed_cost_lines",
        "duct_banks", "trays", "circuits", "paths",
    }
    check_keys(data, keys, keys | {"require_calculated_checks", "require_baseline_audit"}, "input")
    evidence = text(data["evidence"], "evidence")
    require_calculated = data.get("require_calculated_checks", False)
    if not isinstance(require_calculated, bool):
        raise InputError("require_calculated_checks must be a boolean")
    require_baseline = data.get("require_baseline_audit", False)
    if not isinstance(require_baseline, bool):
        raise InputError("require_baseline_audit must be a boolean")
    for field in ("circuit_inventory_complete", "cost_inventory_complete", "paths_complete", "thermal_inventory_complete"):
        if data[field] is not True:
            raise InputError(f"{field} must be confirmed true before project selection")
    rating = _temperature(data["conductor_rating_c"], "conductor_rating_c")
    threshold = number(data["count_above_cmil"], "count_above_cmil")
    max_sizes = _integer(data["maximum_distinct_sizes"], "maximum_distinct_sizes", 1, 1000)
    max_sets = _integer(data["maximum_sets"], "maximum_sets", 1, 1000)
    cost_base = {
        "evidence": evidence, "inventory_complete": True,
        "quantity_break_ft": data["quantity_break_ft"],
        "conductor_discount_fraction": data["conductor_discount_fraction"],
    }
    fixed = _cost_lines(data["fixed_cost_lines"], "fixed")
    if fixed:
        _complete_cost_ledger({**cost_base, "lines": fixed})

    missing_inputs: list[str] = []

    def groups(raw_groups: object, label: str, member_key: str) -> dict[str, dict[str, Any]]:
        items = sequence(raw_groups, label)
        if len(items) > 1000:
            raise InputError(f"{label} must contain at most 1000 entries")
        result = {}
        for index, raw in enumerate(items):
            item_label = f"{label}[{index}]"
            group = mapping(raw, item_label)
            check_keys(group, {"id", "config"}, {"id", "config"}, item_label)
            ident = text(group["id"], f"{item_label}.id")
            if ident in result:
                raise InputError(f"{item_label}.id duplicates another group")
            config = dict(mapping(group["config"], f"{item_label}.config"))
            if _temperature(config.get("conductor_rating_c"), f"{item_label}.config.conductor_rating_c") != rating:
                raise InputError(f"{item_label} must use the common conductor rating")
            if config.get("thermal_inventory_complete", True) is not True:
                raise InputError(f"{item_label}.config.thermal_inventory_complete must be true for selection")
            config["thermal_inventory_complete"] = True
            members = sequence(config.get(member_key), f"{item_label}.config.{member_key}")
            normalized_members = []
            if member_key == "circuits":
                config["additional_cables"] = list(sequence(config.get("additional_cables"), f"{item_label}.config.additional_cables"))
                if config.get("fill_inventory_complete") is not True:
                    raise InputError(f"{item_label} requires a complete tray fill inventory")
            member_ids = set()
            for mi, member_raw in enumerate(members):
                member = mapping(member_raw, f"{item_label}.config.{member_key}[{mi}]")
                member_id = text(member.get("id"), f"{item_label}.config.{member_key}[{mi}].id")
                if member_id in member_ids:
                    raise InputError(f"{item_label} contains duplicate member ids")
                member_ids.add(member_id)
                normalized_members.append(dict(member))
            config[member_key] = normalized_members
            if member_key == "ducts":
                report = check_duct_bank(config, _allow_empty=True)
            else:
                report = check_cable_tray(config, _allow_empty=True)
            missing_inputs.extend(f"{item_label}.config.{key}" for key in report["missing_inputs"])
            result[ident] = config
        return result

    banks = groups(data["duct_banks"], "duct_banks", "ducts")
    trays = groups(data["trays"], "trays", "circuits")
    if not banks and not trays:
        raise InputError("at least one duct bank or tray is required")
    raw_circuits = sequence(data["circuits"], "circuits")
    if not raw_circuits or len(raw_circuits) > 1000:
        raise InputError("circuits must contain between 1 and 1000 entries")
    circuits = []
    seen_circuits = set()
    sizes: dict[str, float] = {}
    for ci, circuit_raw in enumerate(raw_circuits):
        label = f"circuits[{ci}]"
        circuit = mapping(circuit_raw, label)
        fields = {
            "id", "evidence", "operating_current_a", "design_current_a",
            "voltage_v", "options",
        }
        check_keys(circuit, fields, fields | {"circuit_limit_pct", "phases", "voltage_drop_cases", "protection_basis"}, label)
        calculated = "voltage_drop_cases" in circuit
        if calculated != ("phases" in circuit):
            raise InputError(f"{label} must provide both phases and voltage_drop_cases")
        if calculated == ("circuit_limit_pct" in circuit):
            raise InputError(f"{label} must provide case limits when calculated, or circuit_limit_pct for a supplied drop")
        if require_calculated and not calculated:
            raise InputError(f"{label} requires calculated voltage-drop cases")
        ident = text(circuit["id"], f"{label}.id")
        if ident in seen_circuits:
            raise InputError(f"{label}.id duplicates another circuit")
        seen_circuits.add(ident)
        parsed: dict[str, Any] = {
            "id": ident, "evidence": text(circuit["evidence"], f"{label}.evidence"),
            "operating": number(circuit["operating_current_a"], f"{label}.operating_current_a", allow_zero=True),
            "design": number(circuit["design_current_a"], f"{label}.design_current_a"),
            "voltage": number(circuit["voltage_v"], f"{label}.voltage_v"),
            "calculated": calculated,
        }
        if not calculated:
            parsed["circuit_limit"] = number(circuit["circuit_limit_pct"], f"{label}.circuit_limit_pct")
        parsed["protection_basis"] = None
        if "protection_basis" in circuit:
            basis = mapping(circuit["protection_basis"], f"{label}.protection_basis")
            basis_fields = {"device_rating_a", "device_floor_applies", "device_evidence", "applicability_evidence"}
            check_keys(basis, basis_fields, basis_fields, f"{label}.protection_basis")
            floor_input_review = check_ampacity_floor({
                **dict(basis), "circuit": ident, "design_current_a": parsed["design"],
                "corrected_ampacity_a": 0, "load_evidence": parsed["evidence"],
            })
            if floor_input_review["missing_inputs"]:
                raise InputError(f"{label}.protection_basis inputs are incomplete: "
                                 + ", ".join(floor_input_review["missing_inputs"]))
            parsed["protection_basis"] = dict(basis)
        raw_options = sequence(circuit["options"], f"{label}.options")
        if not raw_options or len(raw_options) > 1000:
            raise InputError(f"{label}.options must contain between 1 and 1000 entries")
        options = []
        seen_options = set()
        common_route = None
        common_voltage_route = None
        for oi, option_raw in enumerate(raw_options):
            ol = f"{label}.options[{oi}]"
            option = mapping(option_raw, ol)
            option_fields = {
                "id", "evidence", "phase_size", "phase_area_cmil", "sets",
                "current_carrying_conductors_per_set", "bare_diameter_m",
                "insulated_diameter_m", "rac_ohm_per_m",
                "independent_review", "duct_assignments", "tray_assignments", "cost_lines",
            }
            check_keys(option, option_fields, option_fields | {"drop_pct", "voltage_segments", "common_constraints", "baseline_audit"}, ol)
            if calculated:
                if "voltage_segments" not in option or "drop_pct" in option:
                    raise InputError(f"{ol} must provide voltage_segments instead of drop_pct")
            elif "drop_pct" not in option or "voltage_segments" in option:
                raise InputError(f"{ol} must provide drop_pct without voltage_segments")
            if require_calculated and "common_constraints" not in option:
                raise InputError(f"{ol} requires common_constraints")
            if require_baseline and "baseline_audit" not in option:
                raise InputError(f"{ol} requires baseline_audit")
            baseline_audit = None
            if "baseline_audit" in option:
                if "common_constraints" not in option:
                    raise InputError(f"{ol}.baseline_audit requires common_constraints")
                audit = mapping(option["baseline_audit"], f"{ol}.baseline_audit")
                audit_fields = {"material", "candidate_inventory_complete", "evidence", "candidates"}
                check_keys(audit, audit_fields, audit_fields, f"{ol}.baseline_audit")
                text(audit["material"], f"{ol}.baseline_audit.material")
                text(audit["evidence"], f"{ol}.baseline_audit.evidence")
                if not isinstance(audit["candidate_inventory_complete"], bool):
                    raise InputError(f"{ol}.baseline_audit.candidate_inventory_complete must be a boolean")
                audit_candidates = sequence(audit["candidates"], f"{ol}.baseline_audit.candidates")
                if not audit_candidates or len(audit_candidates) > 1000:
                    raise InputError(f"{ol}.baseline_audit.candidates must contain between 1 and 1000 entries")
                baseline_audit = dict(audit)
            option_id = text(option["id"], f"{ol}.id")
            if option_id in seen_options:
                raise InputError(f"{ol}.id duplicates another option")
            seen_options.add(option_id)
            size = text(option["phase_size"], f"{ol}.phase_size")
            area = number(option["phase_area_cmil"], f"{ol}.phase_area_cmil")
            if size in sizes and sizes[size] != area:
                raise InputError(f"{ol} gives a different area for the same phase size")
            sizes[size] = area
            sets = _integer(option["sets"], f"{ol}.sets", 1, 1000)
            n = _integer(option["current_carrying_conductors_per_set"], f"{ol}.current_carrying_conductors_per_set", 1, 10000)
            bare = number(option["bare_diameter_m"], f"{ol}.bare_diameter_m")
            insulated = number(option["insulated_diameter_m"], f"{ol}.insulated_diameter_m")
            if bare >= insulated:
                raise InputError(f"{ol} bare diameter must be smaller than insulated diameter")
            rac = number(option["rac_ohm_per_m"], f"{ol}.rac_ohm_per_m")
            voltage_review = None
            if calculated:
                voltage_review = check_voltage_drop_circuit({
                    "circuit": ident, "evidence": circuit["evidence"], "sets": sets,
                    "phases": circuit["phases"], "system_voltage_v": circuit["voltage_v"],
                    "segments": option["voltage_segments"], "cases": circuit["voltage_drop_cases"],
                })
                if voltage_review["missing_inputs"]:
                    raise InputError(f"{ol}: voltage-drop inputs are incomplete: "
                                     + ", ".join(voltage_review["missing_inputs"]))
                voltage_route = tuple(
                    (segment["id"], segment["one_way_length_ft"])
                    for segment in voltage_review["inputs"]["segments"]
                )
                if common_voltage_route is not None and voltage_route != common_voltage_route:
                    raise InputError(f"{ol} voltage segments must describe the same route as the other options")
                common_voltage_route = voltage_route
                drops = {case["id"]: case for case in voltage_review["cases"]}
            else:
                drop = number(option["drop_pct"], f"{ol}.drop_pct", allow_zero=True)
                drops = {"supplied": {"drop_pct": drop, "circuit_limit_pct": parsed["circuit_limit"]}}
            common_review = None
            common_failure = False
            egc_failure = False
            if "common_constraints" in option:
                common_review = check_common_cable_constraints(option["common_constraints"])
                if common_review["missing_inputs"]:
                    raise InputError(f"{ol}.common_constraints inputs are incomplete: "
                                     + ", ".join(common_review["missing_inputs"]))
                common_inputs = common_review["inputs"]
                if common_review["circuit"] != ident or common_inputs["sets"] != sets or common_inputs["phase_area_cmil"] != area:
                    raise InputError(f"{ol}.common_constraints circuit, sets and phase area must match the option")
                comparisons = [
                    common_review["set_count_comparison"], common_review["parallel_size_comparison"],
                    common_review["egc_material_comparison"],
                ]
                egc_failure = common_review["egc_area_comparison"] == "fail"
                if baseline_audit is None:
                    comparisons.append(common_review["egc_area_comparison"])
                for terminal in common_review["terminals"]:
                    comparisons.extend((terminal["size_comparison"], terminal["count_comparison"]))
                common_failure = "fail" in comparisons
            review = mapping(option["independent_review"], f"{ol}.independent_review")
            check_keys(review, {"comparison", "evidence"}, {"comparison", "evidence"}, f"{ol}.independent_review")
            comparison = text(review["comparison"], f"{ol}.independent_review.comparison")
            if comparison not in ("pass", "fail", "inconclusive"):
                raise InputError(f"{ol}.independent_review.comparison must be pass, fail or inconclusive")
            review_evidence = text(review["evidence"], f"{ol}.independent_review.evidence")
            bank_assignments = []
            seen_banks = set()
            geometry_failure = False
            geometry_inconclusive = False
            for ai, raw in enumerate(sequence(option["duct_assignments"], f"{ol}.duct_assignments")):
                al = f"{ol}.duct_assignments[{ai}]"
                assignment = mapping(raw, al)
                af = {"bank_id", "duct_ids", "termination_limit_a_per_set"}
                check_keys(assignment, af, af, al)
                bank_id = text(assignment["bank_id"], f"{al}.bank_id")
                if bank_id not in banks or bank_id in seen_banks:
                    raise InputError(f"{al}.bank_id must identify a bank used only once by this option")
                seen_banks.add(bank_id)
                ids = [text(x, f"{al}.duct_ids") for x in sequence(assignment["duct_ids"], f"{al}.duct_ids")]
                available = {text(mapping(d, al).get("id"), al) for d in sequence(banks[bank_id]["ducts"], al)}
                if len(ids) != sets or len(set(ids)) != sets or not set(ids) <= available:
                    raise InputError(f"{al}.duct_ids must identify one distinct existing duct per set")
                doesnt_fit = any(
                    insulated >= number(duct["inside_diameter_m"], f"{al}.inside_diameter_m")
                    for duct in banks[bank_id]["ducts"] if duct["id"] in ids
                )
                if banks[bank_id].get("evidence") is None:
                    geometry_inconclusive = True
                elif doesnt_fit:
                    geometry_failure = True
                bank_assignments.append({
                    "bank_id": bank_id, "duct_ids": ids,
                    "termination": number(assignment["termination_limit_a_per_set"], f"{al}.termination_limit_a_per_set"),
                })
            tray_assignments = []
            seen_trays = set()
            for ai, raw in enumerate(sequence(option["tray_assignments"], f"{ol}.tray_assignments")):
                al = f"{ol}.tray_assignments[{ai}]"
                assignment = mapping(raw, al)
                af = {"tray_id", "termination_limit_a_per_set", "additional_cables"}
                check_keys(assignment, af, af, al)
                tray_id = text(assignment["tray_id"], f"{al}.tray_id")
                if tray_id not in trays or tray_id in seen_trays:
                    raise InputError(f"{al}.tray_id must identify a tray used only once by this option")
                seen_trays.add(tray_id)
                additional = list(sequence(assignment["additional_cables"], f"{al}.additional_cables"))
                tray_assignments.append({
                    "tray_id": tray_id, "additional_cables": additional,
                    "termination": number(assignment["termination_limit_a_per_set"], f"{al}.termination_limit_a_per_set"),
                })
            route = (frozenset(seen_banks), frozenset(seen_trays))
            if not seen_banks and not seen_trays:
                raise InputError(f"{ol} must use at least one duct bank or tray")
            if common_route is not None and route != common_route:
                raise InputError(f"{ol} must use the same banks and trays as the circuit's other options")
            common_route = route
            lines = _cost_lines(option["cost_lines"], f"c{ci}o{oi}")
            if not lines or not any(line.get("category") == "conductor" for line in lines):
                raise InputError(f"{ol}.cost_lines must include conductor footage")
            ledger = _complete_cost_ledger({**cost_base, "lines": lines})
            if Decimal(ledger["conductor_length_ft"]) <= 0:
                raise InputError(f"{ol}.cost_lines must include positive conductor footage")
            options.append({
                "id": option_id, "evidence": text(option["evidence"], f"{ol}.evidence"),
                "size": size, "area": area, "sets": sets, "n": n, "bare": bare,
                "diameter": insulated, "rac": rac, "drops": drops,
                "voltage_review": voltage_review, "common_review": common_review,
                "common_failure": common_failure,
                "egc_failure": egc_failure, "baseline_audit": baseline_audit,
                "review": {"comparison": comparison, "evidence": review_evidence},
                "geometry_failure": geometry_failure, "geometry_inconclusive": geometry_inconclusive,
                "banks": bank_assignments, "trays": tray_assignments, "cost_lines": lines,
            })
        parsed["options"] = options
        circuits.append(parsed)
    if len(set(sizes.values())) != len(sizes):
        raise InputError("phase sizes with the same area must use one canonical label")

    for bank_id, config in banks.items():
        for raw in sequence(config["ducts"], f"duct_banks.{bank_id}.ducts"):
            duct = mapping(raw, f"duct_banks.{bank_id}.ducts")
            if duct.get("occupied") is True:
                conductor = mapping(duct.get("conductor"), f"duct_banks.{bank_id}.conductor")
                if conductor.get("circuit") in seen_circuits:
                    raise InputError(f"duct_banks.{bank_id} fixed load duplicates a selectable circuit")
    for tray_id, config in trays.items():
        for raw in sequence(config["circuits"], f"trays.{tray_id}.circuits"):
            if mapping(raw, f"trays.{tray_id}.circuits").get("id") in seen_circuits:
                raise InputError(f"trays.{tray_id} fixed load duplicates a selectable circuit")

    raw_paths = sequence(data["paths"], "paths")
    if not raw_paths or len(raw_paths) > 1000:
        raise InputError("paths must contain between 1 and 1000 entries")
    paths = []
    referenced = set()
    referenced_cases = set()
    circuit_by_id = {c["id"]: c for c in circuits}
    for pi, raw in enumerate(raw_paths):
        label = f"paths[{pi}]"
        path = mapping(raw, label)
        fields = {"id", "evidence", "initial_voltage_v", "initial_upstream_pct", "segments"}
        check_keys(path, fields, fields, label)
        segments = []
        for si, raw_segment in enumerate(sequence(path["segments"], f"{label}.segments")):
            sl = f"{label}.segments[{si}]"
            segment = mapping(raw_segment, sl)
            sf = {"circuit", "cumulative_limit_pct", "reset_before", "evidence"}
            check_keys(segment, sf, sf | {"case_id"}, sl)
            circuit_id = text(segment["circuit"], f"{sl}.circuit")
            if circuit_id not in seen_circuits:
                raise InputError(f"{sl}.circuit must identify a listed circuit")
            circuit = circuit_by_id[circuit_id]
            if circuit["calculated"]:
                case_id = text(segment.get("case_id"), f"{sl}.case_id")
                if case_id not in circuit["options"][0]["drops"]:
                    raise InputError(f"{sl}.case_id must identify a case of that circuit")
                referenced_cases.add((circuit_id, case_id))
            elif "case_id" in segment:
                raise InputError(f"{sl}.case_id is not supported for a supplied drop")
            referenced.add(circuit_id)
            segments.append(dict(segment))
        paths.append({**dict(path), "segments": segments})
    if referenced != seen_circuits:
        raise InputError("every listed circuit must occur in at least one path")
    for circuit in circuits:
        if circuit["calculated"]:
            for case_id in circuit["options"][0]["drops"]:
                if (circuit["id"], case_id) not in referenced_cases:
                    raise InputError(f"voltage case {case_id!r} of circuit {circuit['id']!r} is not included in any path")

    def project_review(choice: tuple[dict[str, Any], ...]) -> dict[str, Any]:
        selected = {c["id"]: (c, option) for c, option in zip(circuits, choice)}
        project_circuits = [
            {"id": c["id"], "phase_size": option["size"], "phase_area_cmil": option["area"],
             "sets": option["sets"], "evidence": option["evidence"]}
            for c, option in zip(circuits, choice)
        ]
        project_paths = []
        for path in paths:
            segments = []
            for segment in path["segments"]:
                c, option = selected[segment["circuit"]]
                case_id = segment.get("case_id", "supplied")
                case = option["drops"][case_id]
                segments.append({
                    **{key: value for key, value in segment.items() if key != "case_id"},
                    "voltage_v": c["voltage"], "drop_pct": case["drop_pct"],
                    "circuit_limit_pct": case["circuit_limit_pct"],
                })
            project_paths.append({**path, "segments": segments})
        report = check_cable_project({
            "evidence": evidence, "inventory_complete": True, "count_above_cmil": threshold,
            "maximum_distinct_sizes": max_sizes, "maximum_sets": max_sets,
            "circuits": project_circuits, "paths": project_paths,
        })
        for path, path_result in zip(paths, report["paths"]):
            for segment, result in zip(path["segments"], path_result["segments"]):
                result["case_id"] = segment.get("case_id")
        return report

    project_review(tuple(c["options"][0] for c in circuits))
    eligible = [
        [option for option in c["options"] if option["review"]["comparison"] == "pass"
         and not option["geometry_failure"] and not option["geometry_inconclusive"]
         and not option["common_failure"]]
        for c in circuits
    ]
    combinations = 0 if any(not opts for opts in eligible) else 1
    for opts in eligible:
        combinations *= len(opts)
        if combinations > _MAX_COMBINATIONS:
            raise InputError(f"search exceeds {_MAX_COMBINATIONS} combinations; narrow the candidate set")
    audit_work = combinations * sum(
        max((len(option["baseline_audit"]["candidates"]) if option["baseline_audit"] else 0) for option in opts)
        for opts in eligible if opts
    )
    if audit_work > 100000:
        raise InputError("baseline audit exceeds 100000 candidate evaluations; narrow the candidate set")
    best: dict[str, Any] | None = None
    best_cost: Decimal | None = None
    passing = conflicts = baseline_inconclusive = baseline_failed = thermal_inconclusive = 0
    for choice in product(*eligible):
        project = project_review(choice)
        if project["size_standardization_comparison"] != "pass" or any(
            c["sets_comparison"] != "pass" for c in project["circuits"]
        ) or any(
            s["circuit_comparison"] != "pass" or s["cumulative_comparison"] != "pass"
            for path in project["paths"] for s in path["segments"]
        ):
            continue
        bank_configs = deepcopy(banks)
        tray_configs = deepcopy(trays)
        conflict = False
        for circuit, option in zip(circuits, choice):
            for assignment in option["banks"]:
                config = bank_configs[assignment["bank_id"]]
                for duct in config["ducts"]:
                    if duct["id"] not in assignment["duct_ids"]:
                        continue
                    if duct["occupied"] or duct["reserved"]:
                        conflict = True
                        break
                    duct["occupied"] = True
                    duct["conductor"] = {
                        "circuit": circuit["id"], "current_carrying_conductors": option["n"],
                        "operating_current_a": circuit["operating"] / option["sets"],
                        "design_current_a": circuit["design"] / option["sets"],
                        "rac_ohm_per_m": option["rac"], "bare_diameter_m": option["bare"],
                        "insulated_diameter_m": option["diameter"],
                        "termination_limit_a": assignment["termination"],
                    }
                if conflict:
                    break
            if conflict:
                break
            for assignment in option["trays"]:
                config = tray_configs[assignment["tray_id"]]
                config["circuits"].append({
                    "id": circuit["id"], "sets": option["sets"],
                    "current_carrying_conductors_per_set": option["n"],
                    "diameter_m": option["diameter"], "rac_ohm_per_m": option["rac"],
                    "design_current_a": circuit["design"],
                    "termination_limit_a_per_set": assignment["termination"],
                })
                config["additional_cables"].extend(assignment["additional_cables"])
        if conflict:
            conflicts += 1
            continue
        bank_reports = []
        for bank_id, config in bank_configs.items():
            bank_reports.append({"id": bank_id, "report": check_duct_bank(config, _allow_empty=True)})
        tray_reports = []
        for tray_id, config in tray_configs.items():
            tray_reports.append({"id": tray_id, "report": check_cable_tray(config, _allow_empty=True)})
        thermal_checks = [d["comparison"] for bank in bank_reports for d in bank["report"]["ducts"]]
        thermal_checks.extend(tray["report"]["fill_comparison"] for tray in tray_reports)
        thermal_checks.extend(c["comparison"] for tray in tray_reports for c in tray["report"]["circuits"])
        if "fail" in thermal_checks:
            continue
        if any(check != "pass" for check in thermal_checks):
            thermal_inconclusive += 1
            continue
        baseline_reports = []
        baseline_status = "pass"
        for index, (circuit, option) in enumerate(zip(circuits, choice)):
            audit = option["baseline_audit"]
            if audit is None:
                continue
            candidate_inputs = []
            standardization = []
            for raw in audit["candidates"]:
                candidate = dict(mapping(raw, f"{circuit['id']}.baseline_audit.candidates"))
                area = number(candidate.get("phase_area_cmil"), "baseline candidate phase_area_cmil")
                admissibility = text(candidate.get("admissibility"), "baseline candidate admissibility")
                if admissibility not in ("pass", "fail", "inconclusive"):
                    raise InputError("baseline candidate admissibility must be pass, fail or inconclusive")
                sizes_used = {
                    other["area"] for oi, other in enumerate(choice)
                    if oi != index and other["area"] > threshold
                }
                if area > threshold:
                    sizes_used.add(area)
                status = "pass" if len(sizes_used) <= max_sizes else "fail"
                standardization.append({"id": candidate.get("id"), "comparison": status})
                if status == "fail":
                    candidate["admissibility"] = "fail"
                candidate_inputs.append(candidate)
            report = check_grounding_baseline({
                "circuit": circuit["id"], "material": audit["material"], "sets": option["sets"],
                "selected_phase_area_cmil": option["area"],
                "proposed_baseline_area_cmil": option["common_review"]["inputs"]["ampacity_only_phase_area_cmil"],
                "candidate_inventory_complete": audit["candidate_inventory_complete"],
                "evidence": audit["evidence"], "candidates": candidate_inputs,
                "duct_banks": [
                    {"id": bank["id"], "config": bank["report"]["inputs"]}
                    for bank in bank_reports
                    if any(duct["circuit"] == circuit["id"] for duct in bank["report"]["ducts"])
                ],
                "trays": [
                    {"id": tray["id"], "config": tray["report"]["inputs"]}
                    for tray in tray_reports
                    if any(item["circuit"] == circuit["id"] for item in tray["report"]["circuits"])
                ],
            })
            baseline_reports.append({"review": report, "project_size_comparisons": standardization})
            if report["baseline_comparison"] == "fail":
                baseline_status = "fail"
            elif report["baseline_comparison"] == "inconclusive" and baseline_status != "fail":
                baseline_status = "inconclusive"
            elif report["baseline_comparison"] == "pass" and option["egc_failure"]:
                baseline_status = "fail"
        if baseline_status == "fail":
            baseline_failed += 1
            continue
        if baseline_status == "inconclusive":
            baseline_inconclusive += 1
            continue
        floor_reports = []
        for circuit, option in zip(circuits, choice):
            basis = circuit["protection_basis"]
            if basis is None:
                continue
            capacities = [
                duct["corrected_ampacity_a"] * option["sets"]
                for bank in bank_reports for duct in bank["report"]["ducts"]
                if duct["circuit"] == circuit["id"]
            ] + [
                item["corrected_ampacity_a_total"]
                for tray in tray_reports for item in tray["report"]["circuits"]
                if item["circuit"] == circuit["id"]
            ]
            if not capacities:
                raise InputError(f"no thermal ampacity found for circuit {circuit['id']!r}")
            floor = check_ampacity_floor({
                **basis, "circuit": circuit["id"], "design_current_a": circuit["design"],
                "corrected_ampacity_a": min(capacities), "load_evidence": circuit["evidence"],
            })
            floor_reports.append(floor)
        if any(floor["ampacity_comparison"] != "pass" for floor in floor_reports):
            continue
        ledger = _complete_cost_ledger({
            **cost_base, "lines": fixed + [line for option in choice for line in option["cost_lines"]],
        })
        total = Decimal(ledger["listed_installed_usd"])
        passing += 1
        if best_cost is None or total < best_cost:
            best_cost = total
            best = {
                "selected_options": [
                    {
                        "circuit": c["id"], "option": option["id"], "independent_review": option["review"],
                        "voltage_drop_review": option["voltage_review"],
                        "common_constraints_review": option["common_review"],
                    }
                    for c, option in zip(circuits, choice)
                ],
                "duct_banks": bank_reports, "trays": tray_reports,
                "ampacity_floor_reviews": floor_reports,
                "grounding_baseline_reviews": baseline_reports,
                "project_review": project, "cost_ledger": ledger,
            }
    unresolved = baseline_inconclusive > 0 or thermal_inconclusive > 0 or any(
        (option["review"]["comparison"] == "inconclusive" or option["geometry_inconclusive"])
        and option["review"]["comparison"] != "fail" and not option["geometry_failure"]
        and not option["common_failure"]
        for c in circuits for option in c["options"]
    )
    if best is not None:
        outcome = "candidate_found_with_inconclusive_options" if unresolved else "minimum_among_supplied_options"
    else:
        outcome = "inconclusive" if unresolved else "no_combination_passes_implemented_checks"
    return {
        "status": "partial", "search_outcome": outcome, "evidence": evidence, "inputs": dict(data),
        "missing_inputs": missing_inputs,
        "option_reviews": [
            {"circuit": c["id"], "options": [
                {"id": option["id"], "independent_review": option["review"],
                 "individual_duct_fit_comparison": ("fail" if option["geometry_failure"] else
                                                    "inconclusive" if option["geometry_inconclusive"] else "pass"),
                 "common_constraints_comparison": (
                     "not_calculated" if option["common_review"] is None else
                     "fail" if option["common_failure"] or option["egc_failure"] else "pass"
                 ),
                 "voltage_drop_basis": "calculated" if option["voltage_review"] is not None else "supplied"}
                for option in c["options"]
            ]} for c in circuits
        ],
        "combinations_examined": combinations, "duct_assignment_conflicts": conflicts,
        "device_floor_not_checked_circuits": [c["id"] for c in circuits if c["protection_basis"] is None],
        "baseline_audit_not_supplied_circuits": [
            c["id"] for c in circuits if any(option["baseline_audit"] is None for option in c["options"])
        ],
        "baseline_failed_combinations": baseline_failed,
        "baseline_inconclusive_combinations": baseline_inconclusive,
        "thermal_inconclusive_combinations": thermal_inconclusive,
        "passing_combinations": passing, "inconclusive_options_excluded": unresolved,
        "lowest_cost_passing_combination": best,
        "limitations": (
            "Recalculates the supplied simplified shared-thermal models and project comparisons "
            "for supplied options only. Voltage drops and common constraints may be supplied "
            "or calculated as indicated in each option; other reviews remain caller-supplied. "
            "Grounding baseline audits, when supplied, cover only same-material and same-set "
            "alternatives in the current thermal configuration; candidate completeness and "
            "nonthermal admissibility remain caller-supplied. Inventory completeness, source data, "
            "costs, actual spacing, fault duty, device coordination, and code applicability are unverified. "
            "No mixed conductor ratings, alternative group routes, "
            "or more than 10000 combinations. This is not a compliance or safety approval "
            "and does not prove a global project minimum."
        ),
    }
