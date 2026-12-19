"""Review explicitly modeled IFC ports and selected internal-path assertions."""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

import ifcopenshell
import ifcopenshell.util.placement
import numpy as np

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.common.visual_geometry.ifc_routes import ifc_length_scale_mm


def review_ifc_port_topology(model: ifcopenshell.file, selected_ids: list[str], raw: object) -> dict[str, Any]:
    data = mapping(raw, "port_topology")
    keys = {"additional_product_ids", "internal_connections", "entry_port_id", "target_port_ids",
            "max_port_gap_mm", "contact_review"}
    check_keys(data, set(), keys, "port_topology")
    additional = [text(value, "additional_product_ids item") for value in
                  sequence(data.get("additional_product_ids", []), "additional_product_ids")]
    product_ids = selected_ids + additional
    if len(product_ids) > 300 or len(set(product_ids)) != len(product_ids):
        raise InputError("port topology requires at most 300 distinct selected and additional product IDs")
    roots = model.by_type("IfcRoot")
    root_counts: dict[str, int] = defaultdict(int)
    for root in roots:
        if root.GlobalId:
            root_counts[root.GlobalId] += 1
    if any(root_counts[ident] != 1 for ident in product_ids):
        raise InputError("port topology product IDs must be unique within the IFC")
    products = []
    for ident in product_ids:
        try:
            product = model.by_guid(ident)
        except RuntimeError as exc:
            raise InputError(f"port topology product not found: {ident}") from exc
        if product is None or not product.is_a("IfcDistributionElement"):
            raise InputError(f"port topology product must be an IfcDistributionElement: {ident}")
        products.append(product)
    selected_steps = {product.id() for product in products}
    relations = model.by_type("IfcRelConnectsPorts")
    nests = model.by_type("IfcRelNests")
    port_elements = model.by_type("IfcRelConnectsPortToElement")
    if len(relations) + len(nests) + len(port_elements) > 50_000:
        raise InputError("IFC exceeds the 50000 port and nesting relationship review limit")
    owner_steps: dict[int, set[int]] = defaultdict(set)
    for relation in nests:
        if relation.RelatingObject is not None:
            for item in relation.RelatedObjects or ():
                if item.is_a("IfcDistributionPort"):
                    owner_steps[item.id()].add(relation.RelatingObject.id())
    for relation in port_elements:
        if relation.RelatingPort is not None and relation.RelatedElement is not None:
            if relation.RelatingPort.is_a("IfcDistributionPort"):
                owner_steps[relation.RelatingPort.id()].add(relation.RelatedElement.id())
    ports = [model.by_id(step) for step, owners in owner_steps.items() if owners & selected_steps]
    if len(ports) > 2000:
        raise InputError("IFC selection exceeds the 2000 port review limit")
    port_ids = [port.GlobalId for port in ports]
    if (any(not isinstance(ident, str) or not ident for ident in port_ids)
            or len(set(port_ids)) != len(port_ids)
            or any(root_counts[ident] != 1 for ident in port_ids)):
        raise InputError("selected ports must have distinct IFC GlobalIds unique within the model")
    by_id = dict(zip(port_ids, ports))
    selected_port_steps = {port.id() for port in ports}
    scale = ifc_length_scale_mm(model)

    def position(port: ifcopenshell.entity_instance) -> tuple[list[float] | None, str | None]:
        if port.ObjectPlacement is None or not port.ObjectPlacement.is_a("IfcLocalPlacement"):
            return None, "missing or unsupported local placement"
        try:
            matrix = ifcopenshell.util.placement.get_local_placement(port.ObjectPlacement)
            point = matrix[:3, 3] * scale
            if not np.all(np.isfinite(point)) or np.any(np.abs(point) > 10_000_000):
                return None, "invalid or out-of-range placement"
            return point.tolist(), None
        except (AttributeError, IndexError, TypeError, ValueError, RuntimeError, RecursionError) as exc:
            return None, f"invalid port placement: {exc}"

    positions = {port.id(): position(port) for port in ports}
    product_reports = [{
        "id": product.GlobalId, "ifc_class": product.is_a(), "name": product.Name,
        "port_ids": [port.GlobalId for port in ports if product.id() in owner_steps[port.id()]],
    } for product in products]
    port_reports = []
    for port in ports:
        owners = [model.by_id(step) for step in sorted(owner_steps[port.id()])]
        point, problem = positions[port.id()]
        port_reports.append({
            "id": port.GlobalId, "name": port.Name, "flow_direction": port.FlowDirection,
            "owner_ids": [owner.GlobalId for owner in owners], "ownership_ambiguous": len(owners) != 1,
            "position_mm": point, "position_issue": problem,
        })

    grouped: dict[tuple[int, int], list[Any]] = defaultdict(list)
    peers: dict[int, set[int]] = defaultdict(set)
    for relation in relations:
        first, second = relation.RelatingPort, relation.RelatedPort
        if first is None or second is None:
            continue
        a, b = first.id(), second.id()
        if a not in selected_port_steps and b not in selected_port_steps:
            continue
        grouped[tuple(sorted((a, b)))].append(relation)
        peers[a].add(b)
        peers[b].add(a)
    if len(grouped) > 10_000:
        raise InputError("IFC selection exceeds the 10000 port-pair review limit")
    max_gap = number(data["max_port_gap_mm"], "port_topology.max_port_gap_mm", allow_zero=True) \
        if "max_port_gap_mm" in data else None
    if max_gap is not None and max_gap > 10_000_000:
        raise InputError("port_topology.max_port_gap_mm is out of range")
    adjacency: dict[str, set[str]] = {ident: set() for ident in port_ids}
    geometry_adjacency: dict[str, set[str]] = {ident: set() for ident in port_ids}
    connection_reports = []
    for (a, b), group in grouped.items():
        first, second = model.by_id(a), model.by_id(b)
        first_id = first.GlobalId or f"#{a}"
        second_id = second.GlobalId or f"#{b}"
        first_owner, second_owner = owner_steps.get(a, set()), owner_steps.get(b, set())
        concerns = []
        if a == b:
            concerns.append("self_connection")
        if len(first_owner) != 1 or len(second_owner) != 1:
            concerns.append("missing_or_ambiguous_port_owner")
        if len(peers[a]) > 1 or len(peers[b]) > 1:
            concerns.append("port_has_multiple_peers")
        if first_owner and first_owner == second_owner:
            concerns.append("same_owner_connection")
        realizing = {rel.RealizingElement.id() if rel.RealizingElement else None for rel in group}
        if len(realizing) > 1:
            concerns.append("inconsistent_realizing_element")
        if any(step is not None and step not in selected_steps for step in realizing):
            concerns.append("realizing_element_outside_selection")
        both_selected = a in selected_port_steps and b in selected_port_steps
        point_a = positions[a][0] if a in positions else position(first)[0]
        point_b = positions[b][0] if b in positions else position(second)[0]
        gap = float(np.linalg.norm(np.array(point_a) - np.array(point_b))) \
            if point_a is not None and point_b is not None else None
        exceeds = gap > max_gap if gap is not None and max_gap is not None else None
        if both_selected and not concerns:
            adjacency[first_id].add(second_id)
            adjacency[second_id].add(first_id)
            if exceeds is False:
                geometry_adjacency[first_id].add(second_id)
                geometry_adjacency[second_id].add(first_id)
        connection_reports.append({
            "ports": [first_id, second_id], "both_selected": both_selected, "issues": concerns,
            "port_owner_ids": [
                [model.by_id(step).GlobalId or f"#{step}" for step in sorted(owner_set)]
                for owner_set in (first_owner, second_owner)
            ],
            "relations": [{"id": rel.GlobalId, "from_port": rel.RelatingPort.GlobalId,
                           "to_port": rel.RelatedPort.GlobalId,
                           "realizing_element_id": (rel.RealizingElement.GlobalId or f"#{rel.RealizingElement.id()}")
                           if rel.RealizingElement else None}
                          for rel in group],
            "gap_mm": gap, "gap_exceeds_tolerance": exceeds,
        })

    raw_internal = sequence(data.get("internal_connections", []), "port_topology.internal_connections")
    if len(raw_internal) > 2000:
        raise InputError("port_topology.internal_connections exceeds 2000 entries")
    internal, seen = [], set()
    for raw_item in raw_internal:
        item = mapping(raw_item, "internal connection")
        check_keys(item, {"port_ids", "evidence"}, {"port_ids", "evidence"}, "internal connection")
        ids = [text(value, "internal connection port ID") for value in sequence(item["port_ids"], "port_ids")]
        if len(ids) != 2 or ids[0] == ids[1] or any(ident not in by_id for ident in ids):
            raise InputError("internal connection requires two distinct selected port IDs")
        key = tuple(sorted(ids))
        if key in seen:
            raise InputError("duplicate internal connection")
        seen.add(key)
        first_owner = owner_steps[by_id[ids[0]].id()]
        second_owner = owner_steps[by_id[ids[1]].id()]
        if len(first_owner) != 1 or first_owner != second_owner:
            raise InputError("internal connection ports must have the same unambiguous owner")
        evidence = text(item["evidence"], "internal connection evidence")
        adjacency[ids[0]].add(ids[1])
        adjacency[ids[1]].add(ids[0])
        geometry_adjacency[ids[0]].add(ids[1])
        geometry_adjacency[ids[1]].add(ids[0])
        internal.append({"port_ids": ids, "owner_id": model.by_id(next(iter(first_owner))).GlobalId,
                         "evidence": evidence})

    entry = text(data["entry_port_id"], "port_topology.entry_port_id") if "entry_port_id" in data else None
    targets = [text(value, "target_port_ids item") for value in
               sequence(data.get("target_port_ids", []), "target_port_ids")]
    if len(targets) > 2000 or len(set(targets)) != len(targets):
        raise InputError("target_port_ids must contain at most 2000 distinct ports")
    if targets and entry is None:
        raise InputError("target_port_ids requires entry_port_id")
    if (entry is not None and entry not in by_id) or any(ident not in by_id for ident in targets):
        raise InputError("entry and target ports must belong to selected products")
    if entry is not None and len(owner_steps[by_id[entry].id()]) != 1:
        raise InputError("entry port must have an unambiguous owner")

    def reachable(graph: dict[str, set[str]]) -> set[str]:
        if entry is None:
            return set()
        visited = {entry}
        queue = deque([entry])
        while queue:
            for neighbour in graph[queue.popleft()] - visited:
                visited.add(neighbour)
                queue.append(neighbour)
        return visited

    reached = reachable(adjacency)
    geometry_reached = reachable(geometry_adjacency) if max_gap is not None else set()
    result = {
        "status": "partial", "products": product_reports,
        "products_without_ports": [product["id"] for product in product_reports if not product["port_ids"]],
        "ports": port_reports, "connections": connection_reports, "internal_connections": internal,
        "entry_port_id": entry, "max_port_gap_mm": max_gap,
        "reachable_port_ids": sorted(reached) if entry is not None else None,
        "external_gap_screened_reachable_port_ids": sorted(geometry_reached)
        if entry is not None and max_gap is not None else None,
        "targets": [{"port_id": ident, "modeled_path_found": ident in reached,
                     "external_gap_screened_path_found": ident in geometry_reached if max_gap is not None else None}
                    for ident in targets],
        "limitations": (
            "Paths use selected IFC port relationships and caller-asserted internal connections, treated as "
            "undirected; internal paths are never inferred from element ownership. Missing ports, ambiguous "
            "ownership, multiple peers, omitted products and paths outside the selection limit the review. "
            "Other IFC relationship types are not traced. "
            "A model relationship or a small port gap does not prove a physical connection, correct system, "
            "flow direction, drawing entry, completeness or compliance. Port locations and IFC schema require "
            "independent validation. Gap-screened paths test external port gaps only and still rely on the "
            "supplied internal assertions."
        ),
    }
    if "contact_review" in data:
        from engineering.mechanical.ifc_joint_contact import review_joint_contacts

        result["contact_review"] = review_joint_contacts(model, data["contact_review"], port_reports,
                                                         connection_reports)
    return result
