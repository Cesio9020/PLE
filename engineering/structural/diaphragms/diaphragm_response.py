"""Review sourced wall line loads and support-relative diaphragm drift."""

from __future__ import annotations

import hashlib
import json
import math
from io import BytesIO
from typing import Any

from openpyxl import load_workbook

from engineering.structural.diaphragms.diaphragm import _finite, _signed_number, _sum
from engineering.structural.diaphragms.diaphragm_schedule import _named_results, summarize_diaphragm
from engineering.structural.diaphragms.diaphragm_workbook import create_diaphragm_review_workbook
from engineering.structural.diaphragms.semirigid_diaphragm import _grid_point
from engineering.structural.steel_beams.beam_checks import (
    InputError, _check_keys, _mapping, _nonempty_text, _positive_number, _sequence,
)


def _read_json(contents: bytes, label: str):
    if not isinstance(contents, bytes):
        raise InputError(f"{label} bytes were not supplied")
    try:
        return _mapping(json.loads(contents.decode("utf-8-sig")), label)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{label} is not valid UTF-8 JSON: {exc}") from exc


def _nodal_loads(items: object, label: str) -> dict[tuple[int, int], tuple[float, float]]:
    grouped: dict[tuple[int, int], tuple[list[float], list[float]]] = {}
    for raw in _sequence(items, label):
        row = _mapping(raw, label)
        node = _grid_point(row.get("node"), f"{label}.node")
        x = _signed_number(row.get("x_kips"), f"{label}.x_kips")
        y = _signed_number(row.get("y_kips"), f"{label}.y_kips")
        values = grouped.setdefault(node, ([], []))
        values[0].append(x)
        values[1].append(y)
    return {node: (_sum(values[0], label), _sum(values[1], label)) for node, values in grouped.items()}


def review_diaphragm_response(
    data: object, analysis_bytes: bytes, model_bytes: bytes, wind_bytes: bytes
) -> dict[str, Any]:
    """Calculate partial case-wise response from explicitly matched source reports."""
    data = _mapping(data, "input")
    fields = {"evidence", "extraction", "model_path", "wind_report_path", "case_basis",
              "case_basis_evidence", "expected_cases", "expected_cases_evidence", "wall_panels"}
    _check_keys(data, fields, fields, "input")
    evidence = _nonempty_text(data["evidence"], "evidence")
    extraction = _mapping(data["extraction"], "extraction")
    model_path = _nonempty_text(data["model_path"], "model_path")
    wind_path = _nonempty_text(data["wind_report_path"], "wind_report_path")
    basis = _nonempty_text(data["case_basis"], "case_basis")
    if basis != "ASD":
        raise InputError("case_basis must be ASD")
    basis_evidence = _nonempty_text(data["case_basis_evidence"], "case_basis_evidence")
    cases_evidence = _nonempty_text(data["expected_cases_evidence"], "expected_cases_evidence")
    expected_cases = [_nonempty_text(value, "expected case")
                      for value in _sequence(data["expected_cases"], "expected_cases")]
    if not expected_cases or len(expected_cases) != len(set(expected_cases)):
        raise InputError("expected_cases must contain distinct case names")

    summary = summarize_diaphragm(extraction, analysis_bytes)
    analysis = _read_json(analysis_bytes, "analysis report")
    model = _read_json(model_bytes, "model")
    wind = _read_json(wind_bytes, "wind report")
    if wind.get("status") != "partial":
        raise InputError("wind report must be a partial tool result")
    h = _positive_number(model.get("mesh_size_ft"), "model.mesh_size_ft")
    if not math.isclose(h, _positive_number(analysis.get("mesh_size_ft"), "analysis.mesh_size_ft"),
                        rel_tol=0, abs_tol=1e-9):
        raise InputError("model and analysis mesh sizes differ")

    cells = set()
    nodes = set()
    for raw in _sequence(model.get("cells"), "model.cells"):
        row = _mapping(raw, "model cell")
        i, j = point = _grid_point(row.get("grid"), "model cell.grid")
        if point in cells:
            raise InputError(f"duplicate model cell {point}")
        cells.add(point)
        nodes.update(((i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)))
    if not nodes:
        raise InputError("model.cells must not be empty")
    bars = _named_results(model.get("bars", []), "id", "model bars")
    springs = _named_results(model.get("springs"), "id", "model springs")
    spring_data = {}
    for ident, spring in springs.items():
        node = _grid_point(spring.get("node"), f"spring {ident}.node")
        axis = _nonempty_text(spring.get("axis"), f"spring {ident}.axis")
        if node not in nodes or axis not in ("x", "y"):
            raise InputError(f"spring {ident!r} has an invalid node or axis")
        spring_data[ident] = {"node": node, "axis": axis,
                              "stiffness": _positive_number(spring.get("k_kip_per_in"), f"spring {ident}.stiffness")}
    if not all(any(s["axis"] == axis for s in spring_data.values()) for axis in ("x", "y")):
        raise InputError("model must contain springs in both axes")

    wall_inputs = _named_results(extraction.get("walls"), "id", "extraction walls")
    wall_panels = _named_results(data["wall_panels"], "line", "wall_panels")
    if set(wall_inputs) != set(wall_panels):
        raise InputError("wall_panels must match extraction walls")
    assigned_springs = []
    for wall in wall_inputs.values():
        assigned_springs.extend(_nonempty_text(value, "wall spring id")
                                for value in _sequence(wall.get("spring_ids"), "wall.spring_ids"))
    if len(assigned_springs) != len(set(assigned_springs)) or set(assigned_springs) != set(spring_data):
        raise InputError("wall spring IDs must assign every model spring exactly once")
    all_panels: dict[str, dict[str, Any]] = {}
    wall_lengths = {}
    wall_evidence = {}
    for line, entry in wall_panels.items():
        _check_keys(entry, {"line", "panels", "evidence"}, {"line", "panels", "evidence"}, f"wall {line}")
        source = wall_inputs[line]
        start = _positive_number(source.get("start_ft"), f"wall {line}.start_ft", allow_zero=True)
        end = _positive_number(source.get("end_ft"), f"wall {line}.end_ft")
        if end <= start:
            raise InputError(f"wall {line!r} has invalid extents")
        wall_lengths[line] = end - start
        wall_evidence[line] = _nonempty_text(entry["evidence"], f"wall {line}.evidence")
        intervals = []
        for raw in _sequence(entry["panels"], f"wall {line}.panels"):
            panel = _mapping(raw, f"wall {line}.panel")
            keys = {"id", "start_ft", "end_ft", "evidence"}
            _check_keys(panel, keys, keys, f"wall {line}.panel")
            ident = _nonempty_text(panel["id"], "panel.id")
            lo = _positive_number(panel["start_ft"], f"panel {ident}.start_ft", allow_zero=True)
            hi = _positive_number(panel["end_ft"], f"panel {ident}.end_ft")
            if ident in all_panels or not start <= lo < hi <= end:
                raise InputError(f"panel {ident!r} is duplicated or outside wall {line!r}")
            all_panels[ident] = {"line": line, "length": hi - lo,
                                 "evidence": _nonempty_text(panel["evidence"], f"panel {ident}.evidence")}
            intervals.append((lo, hi))
        intervals.sort()
        if not intervals or not math.isclose(intervals[0][0], start, abs_tol=1e-7, rel_tol=0) or not math.isclose(
            intervals[-1][1], end, abs_tol=1e-7, rel_tol=0
        ) or any(not math.isclose(a[1], b[0], abs_tol=1e-7, rel_tol=0)
                 for a, b in zip(intervals, intervals[1:])):
            raise InputError(f"panels on wall {line!r} must cover its length without gaps or overlaps")

    analysis_cases = _named_results(analysis.get("load_cases"), "name", "analysis cases")
    model_cases = _named_results(model.get("load_cases"), "name", "model cases")
    wind_cases = _named_results(wind.get("load_cases"), "name", "wind cases")
    if any(set(group) != set(expected_cases) for group in (analysis_cases, model_cases, wind_cases)):
        raise InputError("analysis, model and wind cases must match expected_cases")
    results = []
    expected_patch_ids = None
    for name in expected_cases:
        a = analysis_cases[name]
        m = model_cases[name]
        w = wind_cases[name]
        result_cells = set()
        for raw in _sequence(a.get("cell_unit_shears"), f"{name} cell shears"):
            row = _mapping(raw, f"{name} cell shear")
            point = _grid_point(row.get("grid"), f"{name} cell shear.grid")
            if point in result_cells:
                raise InputError(f"{name} has duplicate cell {point}")
            result_cells.add(point)
        if result_cells != cells:
            raise InputError(f"{name} cell shears must match model cells")
        if set(_named_results(a.get("bar_axial_forces"), "id", f"{name} bar forces")) != set(bars):
            raise InputError(f"{name} bar forces must match model bars")
        analysis_evidence = _nonempty_text(a.get("evidence"), f"{name} analysis evidence")
        wind_evidence = _nonempty_text(w.get("evidence"), f"{name} wind evidence")
        model_loads = _nodal_loads(m.get("nodal_loads"), f"{name} model loads")
        wind_loads = _nodal_loads(w.get("nodal_loads"), f"{name} wind loads")
        for node in model_loads.keys() | wind_loads.keys():
            if node not in nodes:
                raise InputError(f"{name} load node {node} is not in the model")
            for model_value, wind_value in zip(model_loads.get(node, (0.0, 0.0)), wind_loads.get(node, (0.0, 0.0))):
                if not math.isclose(model_value, wind_value, rel_tol=1e-9, abs_tol=1e-8):
                    raise InputError(f"{name} model and wind nodal loads differ at {node}")
        displacements = {}
        for raw in _sequence(a.get("nodal_displacements"), f"{name} displacements"):
            row = _mapping(raw, f"{name} displacement")
            node = _grid_point(row.get("node"), f"{name} displacement.node")
            if node in displacements:
                raise InputError(f"{name} has duplicate displacement node {node}")
            displacements[node] = {"x": _signed_number(row.get("x_in"), f"{name} x displacement"),
                                   "y": _signed_number(row.get("y_in"), f"{name} y displacement")}
        if set(displacements) != nodes:
            raise InputError(f"{name} displacement nodes must match model nodes")
        reactions = _named_results(a.get("spring_reactions"), "id", f"{name} reactions")
        if set(reactions) != set(spring_data):
            raise InputError(f"{name} reactions must match model springs")
        for ident, spring in spring_data.items():
            reaction = reactions[ident]
            if reaction.get("axis") != spring["axis"] or _grid_point(reaction.get("node"), "reaction.node") != spring["node"]:
                raise InputError(f"{name} reaction {ident!r} does not match model spring")
            value = _signed_number(reaction.get("reaction_kips"), f"{name} reaction {ident}")
            expected = _finite(-spring["stiffness"] * displacements[spring["node"]][spring["axis"]],
                               f"{name} reaction {ident}")
            if not math.isclose(value, expected, rel_tol=1e-8, abs_tol=1e-7):
                raise InputError(f"{name} reaction {ident!r} is inconsistent with model stiffness and displacement")

        drift = []
        for axis in ("x", "y"):
            selected = [spring for spring in spring_data.values() if spring["axis"] == axis]
            maximum_k = max(s["stiffness"] for s in selected)
            weights = [s["stiffness"] / maximum_k for s in selected]
            mean = _sum([weight * displacements[s["node"]][axis] for weight, s in zip(weights, selected)],
                        f"{name} weighted support displacement") / _sum(weights, f"{name} spring weights")
            mean = _finite(mean, f"{name} support displacement")
            maximum = max(abs(_finite(values[axis] - mean, f"{name} relative drift"))
                          for values in displacements.values())
            drift.append({"direction": axis, "support_mean_in": mean, "deflection_in": maximum})

        panel_rows = _named_results(w.get("panels"), "panel_id", f"{name} wind panels")
        if set(panel_rows) != set(all_panels):
            raise InputError(f"{name} wind panels must match the supplied panel inventory")
        patch_rows = _named_results(w.get("patches"), "patch_id", f"{name} wind patches")
        if expected_patch_ids is None:
            expected_patch_ids = set(patch_rows)
        elif set(patch_rows) != expected_patch_ids:
            raise InputError(f"{name} wind patch inventory differs across cases")
        panel_forces: dict[str, list[float]] = {ident: [] for ident in all_panels}
        for patch in patch_rows.values():
            ident = _nonempty_text(patch.get("panel_id"), f"{name} patch.panel_id")
            if ident not in all_panels or patch.get("wall_id") != all_panels[ident]["line"]:
                raise InputError(f"{name} patch has an unknown panel or incorrect wall")
            panel_forces[ident].append(_signed_number(patch.get("roof_force_lb"), f"{name} roof_force_lb"))
        signed_forces = {}
        for ident, info in all_panels.items():
            row = panel_rows[ident]
            if row.get("wall_id") != info["line"] or not panel_forces[ident]:
                raise InputError(f"{name} panel {ident!r} has an incorrect wall or no patches")
            total = _sum(panel_forces[ident], f"{name} panel {ident} roof force")
            line_load = _signed_number(row.get("roof_line_load_plf"), f"{name} panel {ident} line load")
            if not math.isclose(total, _finite(line_load * info["length"], f"{name} panel load"),
                                rel_tol=1e-9, abs_tol=1e-6):
                raise InputError(f"{name} panel {ident!r} patch forces disagree with its line load and length")
            signed_forces[ident] = total
        wall_rows = []
        for line, length in wall_lengths.items():
            total = _sum([signed_forces[ident] for ident, info in all_panels.items() if info["line"] == line],
                         f"{name} wall {line} roof force")
            wall_rows.append({"line": line, "signed_roof_force_lb": total,
                              "line_load_plf": abs(_finite(total / length, f"{name} wall line load")),
                              "evidence": wall_evidence[line]})
        results.append({"name": name, "analysis_evidence": analysis_evidence, "wind_evidence": wind_evidence,
                        "wall_line_loads": wall_rows, "drift": drift})

    return {
        "status": "partial", "evidence": evidence, "case_basis": basis,
        "case_basis_evidence": basis_evidence, "expected_cases_evidence": cases_evidence,
        "sources": {"analysis": summary["source"],
                    "model": {"path": model_path, "sha256": hashlib.sha256(model_bytes).hexdigest()},
                    "wind": {"path": wind_path, "sha256": hashlib.sha256(wind_bytes).hexdigest()}},
        "extraction": summary, "load_cases": results,
        "limitations": (
            "Panel patch roof forces are summed algebraically per wall before division by the supplied wall length. "
            "Drift is relative to the stiffness-weighted mean displacement of same-axis springs. "
            "Matching loads, springs and cases does not establish model correctness, source authenticity, "
            "the correct load basis, panel inventory or code compliance. Station ties remain as reported by the "
            "extraction; capacity, cost, drawings and complete design are not evaluated."
        ),
    }


def create_diaphragm_response_workbook(
    data: object, analysis_bytes: bytes, model_bytes: bytes, wind_bytes: bytes
) -> bytes:
    """Add partial wall-load and drift sheets to the diaphragm review workbook."""
    data = _mapping(data, "input")
    result = review_diaphragm_response(data, analysis_bytes, model_bytes, wind_bytes)
    workbook = load_workbook(BytesIO(create_diaphragm_review_workbook(data["extraction"], analysis_bytes)))

    def append(sheet, values):
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"

    meta = workbook["Review"]
    meta["B5"] = result["limitations"]
    meta["B5"].data_type = "s"
    append(meta, ["Station extraction limitations", result["extraction"]["limitations"]])
    append(meta, ["ASD basis evidence", result["case_basis_evidence"]])
    append(meta, ["Expected case evidence", result["expected_cases_evidence"]])
    append(meta, ["Model", result["sources"]["model"]["path"]])
    append(meta, ["Model SHA-256", result["sources"]["model"]["sha256"]])
    append(meta, ["Wind report", result["sources"]["wind"]["path"]])
    append(meta, ["Wind report SHA-256", result["sources"]["wind"]["sha256"]])
    walls = workbook.create_sheet("Wall line loads")
    drift = workbook.create_sheet("Relative drift")
    append(walls, ["Case", "Wall", "Signed roof force (lb)", "Line load magnitude (plf)", "Panel mapping evidence"])
    append(drift, ["Case", "Direction", "Weighted support mean (in)", "Maximum relative deflection (in)"])
    for case in result["load_cases"]:
        for wall in case["wall_line_loads"]:
            append(walls, [case["name"], wall["line"], wall["signed_roof_force_lb"],
                           wall["line_load_plf"], wall["evidence"]])
        for axis in case["drift"]:
            append(drift, [case["name"], axis["direction"], axis["support_mean_in"], axis["deflection_in"]])
    walls.freeze_panes = drift.freeze_panes = "A2"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
