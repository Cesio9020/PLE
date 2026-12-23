"""Screen an explicitly supplied power and data dependency graph."""

from __future__ import annotations

from collections import deque
import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def review_power_data_dependencies(data: object) -> dict[str, Any]:
    """Bound loss times for an all-of dependency graph without restoration."""
    data = mapping(data, "input")
    fields = {"scenario", "scenario_evidence", "horizon_hours", "inventory_complete",
              "inventory_evidence", "nodes", "required_nodes"}
    check_keys(data, fields - {"inventory_complete", "inventory_evidence"}, fields, "input")
    scenario = text(data["scenario"], "scenario")
    scenario_evidence = text(data["scenario_evidence"], "scenario_evidence")
    horizon = number(data["horizon_hours"], "horizon_hours", allow_zero=True)
    if horizon > 1_000_000:
        raise InputError("horizon_hours must not exceed 1000000")
    complete = data.get("inventory_complete")
    if complete is not None and not isinstance(complete, bool):
        raise InputError("inventory_complete must be a boolean or null")
    inventory_evidence = (text(data["inventory_evidence"], "inventory_evidence")
                          if data.get("inventory_evidence") is not None else None)
    raw_nodes = sequence(data["nodes"], "nodes")
    if not 1 <= len(raw_nodes) <= 500:
        raise InputError("nodes must contain 1 to 500 entries")
    nodes: dict[str, dict[str, Any]] = {}
    for i, raw in enumerate(raw_nodes):
        label = f"nodes[{i}]"
        item = mapping(raw, label)
        common = {"id", "kind", "evidence"}
        kind = text(item.get("kind"), f"{label}.kind")
        if kind == "source":
            check_keys(item, common, common | {"state"}, label)
        elif kind == "dependent":
            check_keys(item, common | {"dependencies", "backup_evidence"},
                       common | {"dependencies", "backup_hours", "backup_evidence"}, label)
        else:
            raise InputError(f"{label}.kind must be source or dependent")
        ident = text(item["id"], f"{label}.id")
        if ident in nodes:
            raise InputError(f"duplicate node ID {ident!r}")
        evidence = text(item["evidence"], f"{label}.evidence")
        if kind == "source":
            state = text(item["state"], f"{label}.state") if item.get("state") is not None else "unknown"
            if state not in ("available", "unavailable", "unknown"):
                raise InputError(f"{label}.state must be available, unavailable or unknown")
            nodes[ident] = {"id": ident, "kind": kind, "evidence": evidence, "state": state,
                            "missing_inputs": ["state"] if state == "unknown" else []}
            continue
        backup = item.get("backup_hours")
        if backup is not None:
            backup = number(backup, f"{label}.backup_hours", allow_zero=True)
            if backup > 1_000_000:
                raise InputError(f"{label}.backup_hours must not exceed 1000000")
        dependencies = []
        seen = set()
        for j, raw_edge in enumerate(sequence(item["dependencies"], f"{label}.dependencies")):
            edge_label = f"{label}.dependencies[{j}]"
            edge = mapping(raw_edge, edge_label)
            edge_fields = {"node", "kind", "evidence"}
            check_keys(edge, edge_fields, edge_fields, edge_label)
            parent = text(edge["node"], f"{edge_label}.node")
            edge_kind = text(edge["kind"], f"{edge_label}.kind")
            if edge_kind not in ("power", "data", "other"):
                raise InputError(f"{edge_label}.kind must be power, data or other")
            if parent in seen:
                raise InputError(f"{label} has duplicate dependency {parent!r}")
            seen.add(parent)
            dependencies.append({"node": parent, "kind": edge_kind,
                                 "evidence": text(edge["evidence"], f"{edge_label}.evidence")})
        if not dependencies:
            raise InputError(f"{label}.dependencies must not be empty")
        nodes[ident] = {"id": ident, "kind": kind, "evidence": evidence,
                        "dependencies": dependencies, "backup_hours": backup,
                        "backup_evidence": text(item["backup_evidence"], f"{label}.backup_evidence"),
                        "missing_inputs": ["backup_hours"] if backup is None else []}

    required = []
    for raw in sequence(data["required_nodes"], "required_nodes"):
        ident = text(raw, "required_nodes entry")
        if ident not in nodes:
            raise InputError(f"unknown required node {ident!r}")
        if ident in required:
            raise InputError(f"duplicate required node {ident!r}")
        required.append(ident)
    if not required:
        raise InputError("required_nodes must not be empty")

    children: dict[str, list[str]] = {ident: [] for ident in nodes}
    remaining = {}
    for ident, node in nodes.items():
        deps = node.get("dependencies", [])
        remaining[ident] = len(deps)
        for edge in deps:
            parent = edge["node"]
            if parent not in nodes:
                raise InputError(f"node {ident!r} references unknown dependency {parent!r}")
            children[parent].append(ident)
    queue = deque(ident for ident in nodes if remaining[ident] == 0)
    order = []
    while queue:
        ident = queue.popleft()
        order.append(ident)
        for child in children[ident]:
            remaining[child] -= 1
            if remaining[child] == 0:
                queue.append(child)
    if len(order) != len(nodes):
        raise InputError("dependency graph must be acyclic")

    bounds: dict[str, tuple[float, float]] = {}
    results = []
    for ident in order:
        node = nodes[ident]
        if node["kind"] == "source":
            state = node["state"]
            lower, upper = ((math.inf, math.inf) if state == "available" else
                            (0.0, 0.0) if state == "unavailable" else (0.0, math.inf))
        else:
            deps = node["dependencies"]
            first_lower = min(bounds[edge["node"]][0] for edge in deps)
            first_upper = min(bounds[edge["node"]][1] for edge in deps)
            backup = node["backup_hours"]
            lower = first_lower + (backup if backup is not None else 0.0)
            upper = first_upper + (backup if backup is not None else math.inf)
        bounds[ident] = (lower, upper)
        # A loss exactly at the horizon cannot support an observation at that instant.
        outcome = ("modeled_loss_by_horizon" if upper <= horizon else
                   "modeled_available_at_horizon" if lower > horizon else "inconclusive")
        results.append({
            **node, "earliest_loss_hours": None if math.isinf(lower) else lower,
            "latest_loss_hours": None if math.isinf(upper) else upper,
            "earliest_loss_unbounded": math.isinf(lower),
            "latest_loss_unbounded": math.isinf(upper),
            "comparison": outcome,
        })

    by_id = {node["id"]: node for node in results}
    checks = [by_id[ident]["comparison"] for ident in required]
    comparison = ("modeled_loss_by_horizon" if "modeled_loss_by_horizon" in checks else
                  "inconclusive" if complete is not True or inventory_evidence is None
                  or "inconclusive" in checks else
                  "modeled_available_at_horizon")
    return {
        "status": "partial", "scenario": scenario, "scenario_evidence": scenario_evidence,
        "horizon_hours": horizon, "inventory_complete": complete,
        "inventory_evidence": inventory_evidence, "comparison": comparison,
        "missing_inputs": ([{"node_id": None, "field": field}
                            for field in ("inventory_complete", "inventory_evidence") if data.get(field) is None] +
                           [{"node_id": node["id"], "field": field}
                            for node in results for field in node["missing_inputs"]]),
        "required_nodes": required, "nodes": results,
        "limitations": (
            "Caller-supplied single scenario with all listed dependencies required. Source availability "
            "holds throughout the horizon or is unknown; no restoration, switching, recharge, load "
            "sharing or alternative paths are simulated. Backup is assumed initially ready and can "
            "cover the entire node, including every dependency; do not model UPS power as backup "
            "for a missing data feed. Bounds, evidence, battery duration and completeness are not "
            "independently verified. A modeled loss is conditional on the supplied graph and scenario; "
            "availability at the horizon does not establish valid measurements or authorize operation."
        ),
    }
