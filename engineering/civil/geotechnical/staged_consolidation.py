"""Conditional linear one-dimensional staged consolidation estimates."""

from __future__ import annotations

from datetime import date
import math
from typing import Any

from engineering.common.validation import (
    InputError, check_keys, mapping, number, sequence, text,
)


def _date(value: object, label: str) -> date:
    raw = text(value, label)
    try:
        parsed = date.fromisoformat(raw)
    except ValueError as exc:
        raise InputError(f"{label} must use YYYY-MM-DD format") from exc
    if parsed.isoformat() != raw:
        raise InputError(f"{label} must use YYYY-MM-DD format")
    return parsed


def _degree(time_factor: float) -> float:
    if time_factor == 0:
        return 0.0
    if time_factor < 0.001:
        return 2 / math.sqrt(math.pi) * math.sqrt(time_factor)
    terms = []
    for n in range(1000):
        odd = 2 * n + 1
        term = math.exp(-odd * odd * math.pi**2 * time_factor / 4) / (odd * odd)
        terms.append(term)
        if term < 1e-16:
            break
    else:
        raise InputError("consolidation series did not converge")
    return 1 - 8 / math.pi**2 * math.fsum(terms)


def review_staged_consolidation(data: object) -> dict[str, Any]:
    """Estimate time response only for a declared complete linear stage history."""
    data = mapping(data, "input")
    keys = {
        "model_evidence", "layer_thickness_m", "coefficient_of_consolidation_m2_per_day",
        "soil_evidence", "drainage", "drainage_evidence", "history_basis",
        "history_evidence", "history_complete", "required_stage_ids", "stages",
        "assessment_dates",
    }
    check_keys(data, keys, keys, "input")
    model_evidence = text(data["model_evidence"], "model_evidence")
    thickness = number(data["layer_thickness_m"], "layer_thickness_m")
    cv = number(
        data["coefficient_of_consolidation_m2_per_day"],
        "coefficient_of_consolidation_m2_per_day",
    )
    soil_evidence = text(data["soil_evidence"], "soil_evidence")
    drainage = text(data["drainage"], "drainage")
    if drainage not in {"single", "double"}:
        raise InputError("drainage must be 'single' or 'double'")
    drainage_evidence = text(data["drainage_evidence"], "drainage_evidence")
    path = thickness if drainage == "single" else thickness / 2
    if path == 0 or not math.isfinite(path * path) or path * path == 0:
        raise InputError("drainage path is outside the supported numerical range")
    history_basis = text(data["history_basis"], "history_basis")
    if history_basis not in {"actual", "design_scenario", "unknown"}:
        raise InputError("history_basis must be 'actual', 'design_scenario', or 'unknown'")
    history_evidence = text(data["history_evidence"], "history_evidence")
    complete = data["history_complete"]
    if not isinstance(complete, bool):
        raise InputError("history_complete must be a boolean")
    if complete and history_basis == "unknown":
        raise InputError("a complete stage history requires a known history_basis")
    required = [
        text(v, f"required_stage_ids[{i}]")
        for i, v in enumerate(sequence(data["required_stage_ids"], "required_stage_ids"))
    ]
    if len(required) > 100 or len(required) != len(set(required)):
        raise InputError("required_stage_ids must contain at most 100 unique IDs")
    if complete and not required:
        raise InputError("a complete history requires at least one stage ID")
    stages: dict[str, dict[str, Any]] = {}
    for i, raw in enumerate(sequence(data["stages"], "stages")):
        label = f"stages[{i}]"
        stage = mapping(raw, label)
        fields = {
            "id", "date", "stress_increase_kpa", "stress_evidence",
            "ultimate_primary_increment_mm", "increment_evidence",
        }
        check_keys(stage, fields, fields, label)
        ident = text(stage["id"], f"{label}.id")
        if ident not in required or ident in stages:
            raise InputError(f"{label}.id must be a unique required stage ID")
        stages[ident] = {
            "id": ident,
            "date": _date(stage["date"], f"{label}.date").isoformat(),
            "stress_increase_kpa": number(stage["stress_increase_kpa"], f"{label}.stress_increase_kpa"),
            "stress_evidence": text(stage["stress_evidence"], f"{label}.stress_evidence"),
            "ultimate_primary_increment_mm": number(
                stage["ultimate_primary_increment_mm"], f"{label}.ultimate_primary_increment_mm"
            ),
            "increment_evidence": text(stage["increment_evidence"], f"{label}.increment_evidence"),
        }
    ratios = [
        stage["ultimate_primary_increment_mm"] / stage["stress_increase_kpa"]
        for stage in stages.values()
    ]
    if any(not math.isfinite(ratio) or ratio <= 0 for ratio in ratios):
        raise InputError("stage settlement-to-stress ratios are outside the supported numerical range")
    if ratios and any(
        not math.isclose(ratio, ratios[0], rel_tol=1e-3, abs_tol=0)
        for ratio in ratios[1:]
    ):
        raise InputError(
            "stage settlement-to-stress ratios must agree within 0.1% for constant compressibility"
        )
    dates = [
        _date(v, f"assessment_dates[{i}]")
        for i, v in enumerate(sequence(data["assessment_dates"], "assessment_dates"))
    ]
    if not 1 <= len(dates) <= 100 or len(dates) != len(set(dates)):
        raise InputError("assessment_dates must contain 1 to 100 unique dates")
    missing = [ident for ident in required if ident not in stages]
    ready = complete and not missing
    results: list[dict[str, Any]] = []
    for assessment_date in dates:
        contributions: list[dict[str, Any]] = []
        if ready:
            for ident in required:
                stage = stages[ident]
                elapsed = (assessment_date - date.fromisoformat(stage["date"])).days
                tv = cv * max(elapsed, 0) / (path * path)
                if not math.isfinite(tv) or (elapsed > 0 and tv == 0):
                    raise InputError("consolidation time factor is outside the supported numerical range")
                degree = _degree(tv)
                amount = stage["ultimate_primary_increment_mm"] * degree
                if not math.isfinite(amount) or (degree > 0 and amount == 0):
                    raise InputError("staged settlement is outside the supported numerical range")
                contributions.append({
                    "stage_id": ident,
                    "elapsed_days": max(elapsed, 0),
                    "status": "not_yet_applied" if elapsed < 0 else "applied",
                    "time_factor": tv,
                    "degree_of_consolidation": degree,
                    "primary_settlement_mm": amount,
                })
        try:
            total = math.fsum(c["primary_settlement_mm"] for c in contributions) if ready else None
        except OverflowError as exc:
            raise InputError("total staged settlement is not finite") from exc
        if total is not None and not math.isfinite(total):
            raise InputError("total staged settlement is not finite")
        results.append({
            "date": assessment_date.isoformat(),
            "primary_settlement_mm": total,
            "contributions": contributions,
            "status": "estimated" if ready else "not_assessed_incomplete_history",
        })
    return {
        "status": "partial" if ready else "incomplete",
        "model_evidence": model_evidence,
        "layer_thickness_m": thickness,
        "coefficient_of_consolidation_m2_per_day": cv,
        "soil_evidence": soil_evidence,
        "drainage": drainage,
        "drainage_evidence": drainage_evidence,
        "drainage_path_m": path,
        "history_basis": history_basis,
        "history_evidence": history_evidence,
        "history_complete": complete,
        "missing_stage_ids": missing,
        "stages": list(stages.values()),
        "assessment_dates": results,
        "limitations": (
            "Conditional one-dimensional Terzaghi solution with uniform initial excess "
            "pressure and instantaneous positive stages, constant cv and compressibility, "
            "unchanged drainage and linear superposition. Caller supplies dated stress and "
            "ultimate-primary increments; their relationship, completeness and cited evidence "
            "are not independently verified (ratios are compared within 0.1%). "
            "Nonlinear stress-dependent consolidation, unloading, gradual "
            "loading, secondary compression and observed-baseline reconciliation are not assessed."
        ),
    }
