"""Re-run a sourced set of diaphragm models and compare one selected reaction."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

import yaml

from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _sequence,
)
from engineering.structural.diaphragms.mesh_convergence import compare_mesh_reactions
from engineering.structural.diaphragms.semirigid_diaphragm import solve_semirigid_diaphragm


def study_levels(data: object) -> tuple[Mapping[str, object], list[tuple[str, str]]]:
    """Validate study configuration and return ordered level IDs and model paths."""
    data = _mapping(data, "input")
    keys = {"evidence", "levels", "comparison"}
    _check_keys(data, keys, keys, "input")
    _nonempty_text(data["evidence"], "evidence")
    levels = []
    for index, value in enumerate(_sequence(data["levels"], "levels")):
        label = f"levels[{index}]"
        row = _mapping(value, label)
        _check_keys(row, {"id", "model_path"}, {"id", "model_path"}, label)
        levels.append((_nonempty_text(row["id"], f"{label}.id"),
                       _nonempty_text(row["model_path"], f"{label}.model_path")))
    if not 2 <= len(levels) <= 5:
        raise InputError("levels must contain 2 to 5 models")
    if len({ident for ident, _ in levels}) != len(levels):
        raise InputError("level IDs must be distinct")
    if len({path for _, path in levels}) != len(levels):
        raise InputError("level model paths must be distinct")
    comparison = _mapping(data["comparison"], "comparison")
    required = {"evidence", "coarse_level", "fine_level", "case_name", "spring_ids",
                "relative_limit", "reference_mesh"}
    _check_keys(comparison, required, required, "comparison")
    coarse = _nonempty_text(comparison["coarse_level"], "comparison.coarse_level")
    fine = _nonempty_text(comparison["fine_level"], "comparison.fine_level")
    ids = {ident for ident, _ in levels}
    if coarse == fine or coarse not in ids or fine not in ids:
        raise InputError("comparison levels must identify two different supplied levels")
    return data, levels


def run_diaphragm_study(data: object, models: Mapping[str, bytes]) -> dict[str, Any]:
    """Run explicit models and compare an explicitly selected spring group."""
    data, levels = study_levels(data)
    if not isinstance(models, Mapping):
        raise InputError("model contents must be supplied by path")
    reports = {}
    source_info = {}
    case_names: set[str] | None = None
    for ident, path in levels:
        content = models.get(path)
        if not isinstance(content, bytes):
            raise InputError(f"model bytes missing for {path!r}")
        try:
            model = yaml.safe_load(content.decode("utf-8-sig"))
        except (UnicodeDecodeError, yaml.YAMLError) as exc:
            raise InputError(f"model {path!r} is not valid UTF-8 YAML or JSON: {exc}") from exc
        report = solve_semirigid_diaphragm(model)
        cases = {case["name"] for case in report["load_cases"]}
        if case_names is not None and cases != case_names:
            raise InputError("all levels must contain the same load case names")
        case_names = cases
        reports[ident] = report
        source_info[ident] = {"model_path": path, "sha256": hashlib.sha256(content).hexdigest()}
    comparison = _mapping(data["comparison"], "comparison")
    coarse_id = _nonempty_text(comparison["coarse_level"], "comparison.coarse_level")
    fine_id = _nonempty_text(comparison["fine_level"], "comparison.fine_level")
    config = {key: comparison[key] for key in
              ("evidence", "case_name", "spring_ids", "relative_limit", "reference_mesh")}
    config.update({"coarse_path": f"study:{coarse_id}", "fine_path": f"study:{fine_id}"})
    result = compare_mesh_reactions(
        config, json.dumps(reports[coarse_id], allow_nan=False).encode(),
        json.dumps(reports[fine_id], allow_nan=False).encode(),
    )
    return {
        "status": "partial", "evidence": data["evidence"],
        "levels": [{"id": ident, "source": source_info[ident], "report": reports[ident]}
                   for ident, _ in levels],
        "comparison": result,
        "limitations": "Runs the supplied models and compares only one selected spring-group reaction. "
                       "Matching case names and spring IDs do not prove physical equivalence, correct "
                       "loads, geometry, material properties, design adequacy or complete convergence. "
                       "The caller must independently verify model sources, mapping and the comparison criterion.",
    }
