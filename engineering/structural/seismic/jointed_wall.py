"""Linear jointed-panel wall-segment response to a unit lateral force."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def analyze_jointed_wall_segment(data: object) -> dict[str, Any]:
    """Condense solid cantilever panels tied to one roof displacement."""
    data = mapping(data, "input")
    keys = {"segment_id", "evidence", "height_ft", "concrete_strength_psi", "panels", "joints"}
    check_keys(data, {"segment_id", "panels", "joints"}, keys, "input")
    segment_id = text(data["segment_id"], "segment_id")
    evidence = text(data["evidence"], "evidence") if data.get("evidence") is not None else None
    missing_inputs = [key for key in ("evidence", "height_ft", "concrete_strength_psi") if data.get(key) is None]
    height = (number(number(data["height_ft"], "height_ft") * 12, "height in inches")
              if data.get("height_ft") is not None else None)
    fc = number(data["concrete_strength_psi"], "concrete_strength_psi") if data.get("concrete_strength_psi") is not None else None
    elastic = number(57 * math.sqrt(fc), "elastic modulus") if fc is not None else None
    shear = number(elastic / 2.4, "shear modulus") if elastic is not None else None
    raw_panels = sequence(data["panels"], "panels")
    if not 1 <= len(raw_panels) <= 100:
        raise InputError("panels must contain 1 to 100 solid panels")
    panels = []
    seen = set()
    for index, raw in enumerate(raw_panels):
        label = f"panels[{index}]"
        panel = mapping(raw, label)
        fields = {"id", "length_ft", "thickness_in", "evidence"}
        check_keys(panel, {"id"}, fields, label)
        ident = text(panel["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"duplicate panel id {ident!r}")
        seen.add(ident)
        missing_inputs.extend(f"{label}.{key}" for key in ("length_ft", "thickness_in", "evidence")
                              if panel.get(key) is None)
        panels.append({
            "id": ident,
            "length_in": (number(number(panel["length_ft"], f"{label}.length_ft") * 12,
                                 f"{label}.length in inches") if panel.get("length_ft") is not None else None),
            "thickness_in": (number(panel["thickness_in"], f"{label}.thickness_in")
                             if panel.get("thickness_in") is not None else None),
            "evidence": text(panel["evidence"], f"{label}.evidence") if panel.get("evidence") is not None else None,
        })
    raw_joints = sequence(data["joints"], "joints")
    if len(raw_joints) != len(panels) - 1:
        raise InputError("joints must contain one entry between each adjacent panel")
    joints = []
    joint_ids = set()
    for index, raw in enumerate(raw_joints):
        label = f"joints[{index}]"
        joint = mapping(raw, label)
        fields = {"id", "stiffness_kip_per_in", "evidence"}
        check_keys(joint, {"id"}, fields, label)
        ident = text(joint["id"], f"{label}.id")
        if ident in joint_ids:
            raise InputError(f"duplicate joint id {ident!r}")
        joint_ids.add(ident)
        missing_inputs.extend(f"{label}.{key}" for key in ("stiffness_kip_per_in", "evidence")
                              if joint.get(key) is None)
        joints.append({
            "id": ident,
            "stiffness_kip_per_in": (number(joint["stiffness_kip_per_in"],
                                             f"{label}.stiffness_kip_per_in", allow_zero=True)
                                     if joint.get("stiffness_kip_per_in") is not None else None),
            "evidence": text(joint["evidence"], f"{label}.evidence") if joint.get("evidence") is not None else None,
        })

    section_properties = []
    for panel in panels:
        length, thickness = panel["length_in"], panel["thickness_in"]
        try:
            area = number(length * thickness, "panel area") if length is not None and thickness is not None else None
            inertia = (number(0.5 * thickness * length ** 3 / 12, "panel inertia")
                       if length is not None and thickness is not None else None)
            bending = number(elastic * inertia, "panel flexural rigidity") if elastic is not None and inertia is not None else None
            shear_rigidity = number(shear * (5 / 6) * area, "panel shear rigidity") if shear is not None and area is not None else None
            axial = number(elastic * area / height, "panel axial stiffness") if elastic is not None and area is not None and height is not None else None
        except (OverflowError, ZeroDivisionError) as exc:
            raise InputError("panel geometry exceeds the supported numeric range") from exc
        section_properties.append({
            "id": panel["id"], "area_in2": area, "cracked_inertia_in4": inertia,
            "flexural_rigidity_kip_in2": bending, "shear_rigidity_kip": shear_rigidity,
            "axial_stiffness_kip_per_in": axial,
        })

    limitations = (
        "Linear response per unit lateral force of solid full-height fixed-base panels tied to "
        "a common roof displacement, using cracked flexural stiffness and supplied joint springs. "
        "Panel order, geometry, material applicability, joint stiffness and roof chord restraint "
        "must be independently verified. Does not model openings or partial-height spandrels, "
        "foundations, erection conditions, roof diaphragm distribution, load combinations, "
        "joint capacity, tie-down design, stability, drift limits or code compliance."
    )
    if missing_inputs:
        return {
            "status": "partial", "analysis_status": "not_evaluated_missing_inputs",
            "segment_id": segment_id, "evidence": evidence,
            "height_ft": height / 12 if height is not None else None, "concrete_strength_psi": fc,
            "segment_stiffness_kip_per_in": None, "section_properties": section_properties,
            "panels": [{"id": panel["id"], "evidence": panel["evidence"],
                        "lateral_shear_kip_per_kip": None, "base_moment_kip_in_per_kip": None,
                        "axial_kip_per_kip": None} for panel in panels],
            "joints": [{**joint, "left_panel": panels[index]["id"], "right_panel": panels[index + 1]["id"],
                        "shear_kip_per_kip": None} for index, joint in enumerate(joints)],
            "missing_inputs": missing_inputs, "limitations": limitations,
        }

    assert height is not None
    size = 1 + 2 * len(panels)
    matrix = np.zeros((size, size))
    for index, panel in enumerate(panels):
        props = section_properties[index]
        bending, shear_rigidity, axial = (props["flexural_rigidity_kip_in2"], props["shear_rigidity_kip"],
                                           props["axial_stiffness_kip_per_in"])
        assert bending is not None and shear_rigidity is not None and axial is not None
        try:
            compliance = np.array([
                [height ** 3 / (3 * bending) + height / shear_rigidity,
                 height ** 2 / (2 * bending)],
                [height ** 2 / (2 * bending), height / bending],
            ])
        except (OverflowError, ZeroDivisionError) as exc:
            raise InputError("panel geometry exceeds the supported numeric range") from exc
        if not np.all(np.isfinite(compliance)):
            raise InputError("panel compliance exceeds the supported numeric range")
        try:
            flex = np.linalg.inv(compliance)
        except np.linalg.LinAlgError as exc:
            raise InputError("panel compliance is singular") from exc
        vertical, rotation = 1 + 2 * index, 2 + 2 * index
        matrix[np.ix_([0, rotation], [0, rotation])] += flex
        matrix[vertical, vertical] += axial
        panel["flex"] = flex
        panel["axial"] = axial

    vectors = []
    for index, joint in enumerate(joints):
        vector = np.zeros(size)
        vector[1 + 2 * index] = 1
        vector[2 + 2 * index] = panels[index]["length_in"] / 2
        vector[3 + 2 * index] = -1
        vector[4 + 2 * index] = panels[index + 1]["length_in"] / 2
        matrix += joint["stiffness_kip_per_in"] * np.outer(vector, vector)
        vectors.append(vector)
    if not np.all(np.isfinite(matrix)):
        raise InputError("wall stiffness exceeds the supported numeric range")
    force = np.zeros(size)
    force[0] = 1
    try:
        displacement = np.linalg.solve(matrix, force)
    except np.linalg.LinAlgError as exc:
        raise InputError("wall stiffness is singular") from exc
    residual = matrix @ displacement - force
    if (not np.all(np.isfinite(displacement)) or not np.all(np.isfinite(residual))
            or np.max(np.abs(residual)) > 1e-7 or displacement[0] <= 0):
        raise InputError("wall solution is invalid or has excessive equilibrium residual")
    stiffness = number(1 / displacement[0], "segment stiffness")
    panel_results = []
    for index, panel in enumerate(panels):
        vertical, rotation = 1 + 2 * index, 2 + 2 * index
        top_shear, top_moment = panel["flex"] @ displacement[[0, rotation]]
        base_moment = height * top_shear - top_moment
        axial_force = panel["axial"] * displacement[vertical]
        if not all(math.isfinite(v) for v in (top_shear, base_moment, axial_force)):
            raise InputError("panel response exceeds the supported numeric range")
        panel_results.append({
            "id": panel["id"], "evidence": panel["evidence"],
            "lateral_shear_kip_per_kip": float(top_shear),
            "base_moment_kip_in_per_kip": float(base_moment),
            "axial_kip_per_kip": float(axial_force),
        })
    joint_results = []
    for index, joint in enumerate(joints):
        slip = float(vectors[index] @ displacement)
        joint_force = slip * joint["stiffness_kip_per_in"]
        if not math.isfinite(joint_force):
            raise InputError("joint force exceeds the supported numeric range")
        joint_results.append({
            **joint, "left_panel": panels[index]["id"], "right_panel": panels[index + 1]["id"],
            "shear_kip_per_kip": joint_force,
        })
    return {
        "status": "partial", "segment_id": segment_id, "evidence": evidence,
        "height_ft": height / 12, "concrete_strength_psi": fc,
        "segment_stiffness_kip_per_in": stiffness,
        "panels": panel_results, "joints": joint_results, "section_properties": section_properties,
        "analysis_status": "evaluated", "missing_inputs": [], "limitations": limitations,
    }
