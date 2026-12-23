"""Screen supplied seismic demands across three diaphragm idealizations."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def screen_seismic_envelopes(data: object) -> dict[str, Any]:
    """Compare separately supplied model magnitudes with supplied capacities."""
    data = mapping(data, "input")
    keys = {"project_id", "basis", "evidence", "cases"}
    check_keys(data, {"project_id", "cases"}, keys, "input")
    project = text(data["project_id"], "project_id")
    basis = text(data["basis"], "basis") if data.get("basis") is not None else None
    if basis is not None and basis not in {"ASD", "LRFD"}:
        raise InputError("basis must be ASD or LRFD")
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    models = ("flexible", "rigid", "semi_rigid")
    cases = []
    missing_inputs: list[dict[str, str]] = [{"field": key} for key in ("basis", "evidence")
                                             if data.get(key) is None]
    seen_cases = set()
    for index, raw in enumerate(sequence(data["cases"], "cases")):
        label = f"cases[{index}]"
        case = mapping(raw, label)
        fields = {"id", "evidence", "checks"}
        check_keys(case, {"id", "checks"}, fields, label)
        ident = text(case["id"], f"{label}.id")
        if ident in seen_cases:
            raise InputError(f"duplicate case id {ident!r}")
        seen_cases.add(ident)
        case_evidence = text(case["evidence"], f"{label}.evidence") if case.get("evidence") is not None else None
        if case_evidence is None:
            missing_inputs.append({"case_id": ident, "field": "evidence"})
        checks = []
        seen_checks = set()
        for j, raw_check in enumerate(sequence(case["checks"], f"{label}.checks")):
            prefix = f"{label}.checks[{j}]"
            check = mapping(raw_check, prefix)
            fields = {"id", "unit", "capacity", "capacity_evidence", "models"}
            check_keys(check, {"id", "unit"}, fields, prefix)
            check_id = text(check["id"], f"{prefix}.id")
            if check_id in seen_checks:
                raise InputError(f"duplicate check id {check_id!r} in case {ident!r}")
            seen_checks.add(check_id)
            capacity = number(check["capacity"], f"{prefix}.capacity") if check.get("capacity") is not None else None
            if capacity is None:
                missing_inputs.append({"case_id": ident, "check_id": check_id, "field": "capacity"})
            capacity_evidence = (text(check["capacity_evidence"], f"{prefix}.capacity_evidence")
                                 if check.get("capacity_evidence") is not None else None)
            if capacity_evidence is None:
                missing_inputs.append({"case_id": ident, "check_id": check_id, "field": "capacity_evidence"})
            entries = mapping(check["models"], f"{prefix}.models") if check.get("models") is not None else {}
            check_keys(entries, set(), set(models), f"{prefix}.models")
            demands = {}
            for model in models:
                model_label = f"{prefix}.models.{model}"
                if entries.get(model) is None:
                    demands[model] = None
                else:
                    item = mapping(entries[model], model_label)
                    check_keys(item, set(), {"magnitude", "evidence"}, model_label)
                    magnitude = (number(item["magnitude"], f"{model_label}.magnitude", allow_zero=True)
                                 if item.get("magnitude") is not None else None)
                    model_evidence = (text(item["evidence"], f"{model_label}.evidence")
                                      if item.get("evidence") is not None else None)
                    demands[model] = {"magnitude": magnitude, "evidence": model_evidence}
                    if model_evidence is None:
                        missing_inputs.append({"case_id": ident, "check_id": check_id,
                                               "field": f"models.{model}.evidence"})
                if demands[model] is None or demands[model]["magnitude"] is None:
                    missing_inputs.append({"case_id": ident, "check_id": check_id, "field": f"models.{model}.magnitude"})
            known = {model: entry["magnitude"] for model, entry in demands.items()
                     if entry is not None and entry["magnitude"] is not None}
            known_maximum = max(known.values()) if known else None
            complete = len(known) == len(models)
            maximum = known_maximum if complete else None
            evidenced = [entry["magnitude"] for entry in demands.values()
                         if entry is not None and entry["magnitude"] is not None and entry["evidence"] is not None]
            evidence_complete = all(entry is not None and entry["evidence"] is not None
                                    for entry in demands.values())
            comparison = (
                "not_evaluated" if (basis is None or evidence is None or case_evidence is None
                                    or capacity is None or capacity_evidence is None) else
                "fail" if any(magnitude > capacity for magnitude in evidenced) else
                "pass" if complete and evidence_complete else "not_evaluated"
            )
            checks.append({
                "id": check_id, "unit": text(check["unit"], f"{prefix}.unit"),
                "capacity": capacity, "capacity_evidence": capacity_evidence,
                "models": demands, "envelope": maximum,
                "known_maximum": known_maximum,
                "governing_models": [model for model in models if known[model] == maximum] if complete else None,
                "comparison": comparison,
            })
        if not checks:
            raise InputError(f"{label}.checks must not be empty")
        cases.append({"id": ident, "evidence": case_evidence, "checks": checks})
    if not cases:
        raise InputError("cases must not be empty")
    return {
        "status": "partial", "project_id": project, "basis": basis, "evidence": evidence, "cases": cases,
        "missing_inputs": missing_inputs,
        "limitations": (
            "Compares caller-supplied nonnegative magnitudes and capacities independently for each "
            "case and check. Does not calculate or verify flexible, rigid or semi-rigid models, "
            "unit or basis compatibility, sign conventions, load cases, torsion, combinations, "
            "simultaneous forces, interaction, model or capacity applicability, required checks, "
            "or compliance. A passing comparison is not structural design approval."
        ),
    }
