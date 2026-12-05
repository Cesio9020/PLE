"""Screen supplied seismic demands across three diaphragm idealizations."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def screen_seismic_envelopes(data: object) -> dict[str, Any]:
    """Compare separately supplied model magnitudes with supplied capacities."""
    data = mapping(data, "input")
    keys = {"project_id", "basis", "evidence", "cases"}
    check_keys(data, keys, keys, "input")
    project = text(data["project_id"], "project_id")
    basis = text(data["basis"], "basis")
    if basis not in {"ASD", "LRFD"}:
        raise InputError("basis must be ASD or LRFD")
    evidence = text(data["evidence"], "evidence")
    models = ("flexible", "rigid", "semi_rigid")
    cases = []
    seen_cases = set()
    for index, raw in enumerate(sequence(data["cases"], "cases")):
        label = f"cases[{index}]"
        case = mapping(raw, label)
        fields = {"id", "evidence", "checks"}
        check_keys(case, fields, fields, label)
        ident = text(case["id"], f"{label}.id")
        if ident in seen_cases:
            raise InputError(f"duplicate case id {ident!r}")
        seen_cases.add(ident)
        checks = []
        seen_checks = set()
        for j, raw_check in enumerate(sequence(case["checks"], f"{label}.checks")):
            prefix = f"{label}.checks[{j}]"
            check = mapping(raw_check, prefix)
            fields = {"id", "unit", "capacity", "capacity_evidence", "models"}
            check_keys(check, fields, fields, prefix)
            check_id = text(check["id"], f"{prefix}.id")
            if check_id in seen_checks:
                raise InputError(f"duplicate check id {check_id!r} in case {ident!r}")
            seen_checks.add(check_id)
            capacity = number(check["capacity"], f"{prefix}.capacity")
            entries = mapping(check["models"], f"{prefix}.models")
            check_keys(entries, set(models), set(models), f"{prefix}.models")
            demands = {}
            for model in models:
                model_label = f"{prefix}.models.{model}"
                item = mapping(entries[model], model_label)
                check_keys(item, {"magnitude", "evidence"}, {"magnitude", "evidence"}, model_label)
                demands[model] = {
                    "magnitude": number(item["magnitude"], f"{model_label}.magnitude", allow_zero=True),
                    "evidence": text(item["evidence"], f"{model_label}.evidence"),
                }
            maximum = max(item["magnitude"] for item in demands.values())
            checks.append({
                "id": check_id, "unit": text(check["unit"], f"{prefix}.unit"),
                "capacity": capacity, "capacity_evidence": text(check["capacity_evidence"],
                                                                  f"{prefix}.capacity_evidence"),
                "models": demands, "envelope": maximum,
                "governing_models": [model for model in models if demands[model]["magnitude"] == maximum],
                "comparison": "pass" if maximum <= capacity else "fail",
            })
        if not checks:
            raise InputError(f"{label}.checks must not be empty")
        cases.append({"id": ident, "evidence": text(case["evidence"], f"{label}.evidence"), "checks": checks})
    if not cases:
        raise InputError("cases must not be empty")
    return {
        "status": "partial", "project_id": project, "basis": basis, "evidence": evidence, "cases": cases,
        "limitations": (
            "Compares caller-supplied nonnegative magnitudes and capacities independently for each "
            "case and check. Does not calculate or verify flexible, rigid or semi-rigid models, "
            "unit or basis compatibility, sign conventions, load cases, torsion, combinations, "
            "simultaneous forces, interaction, model or capacity applicability, required checks, "
            "or compliance. A passing comparison is not structural design approval."
        ),
    }
