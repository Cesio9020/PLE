"""Radial three-phase bolted-fault calculation using explicit complex impedances."""

from __future__ import annotations

import math
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


def _impedance(magnitude: float, xr: float) -> complex:
    resistance = magnitude / math.hypot(1, xr)
    return complex(resistance, resistance * xr)


def _positive_integer(value: object, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise InputError(f"{label} must be a positive integer")
    return value


def calculate_short_circuit(data: object) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"basis_evidence", "source", "buses"}
    check_keys(data, keys, keys | {"motor_contribution", "prefault_voltage_pu", "closed_transition_ties"}, "input")
    basis = text(data["basis_evidence"], "basis_evidence")
    source = mapping(data["source"], "source")
    source_keys = {"voltage_v", "fault_mva", "x_r", "evidence"}
    check_keys(source, source_keys, source_keys, "source")
    source_voltage = number(source["voltage_v"], "source.voltage_v")
    mva = number(source["fault_mva"], "source.fault_mva")
    source_xr = number(source["x_r"], "source.x_r", allow_zero=True)
    source_evidence = text(source["evidence"], "source.evidence")
    source_z = _impedance(source_voltage ** 2 / (mva * 1_000_000), source_xr)

    nodes: dict[str, dict[str, Any]] = {}
    missing_inputs: list[dict[str, str]] = []
    prefault = (number(data["prefault_voltage_pu"], "prefault_voltage_pu")
                if data.get("prefault_voltage_pu") is not None else 1.0)
    multiplier: float | None = None
    motor_voltages: list[float] = []
    motor_rule = None
    if data.get("motor_contribution") is None:
        missing_inputs.append({"bus": "all", "field": "motor_contribution"})
    else:
        rule = mapping(data["motor_contribution"], "motor_contribution")
        rule_keys = {"fla_multiplier", "voltages_v", "evidence"}
        check_keys(rule, rule_keys, rule_keys, "motor_contribution")
        multiplier = number(rule["fla_multiplier"], "motor_contribution.fla_multiplier", allow_zero=True)
        motor_voltages = [number(value, "motor_contribution.voltages_v")
                          for value in sequence(rule["voltages_v"], "motor_contribution.voltages_v")]
        motor_rule = {"fla_multiplier": multiplier, "voltages_v": motor_voltages,
                      "evidence": text(rule["evidence"], "motor_contribution.evidence")}
    for index, raw in enumerate(sequence(data["buses"], "buses")):
        label = f"buses[{index}]"
        row = mapping(raw, label)
        fields = {"id", "upstream", "voltage_v", "elements", "motor_fla_a",
                  "minimum_rating_ka", "standard_ratings_ka", "evidence"}
        optional = {"motor_fla_a", "minimum_rating_ka", "standard_ratings_ka"}
        check_keys(row, fields - optional, fields, label)
        ident = text(row["id"], f"{label}.id")
        if ident in nodes:
            raise InputError(f"duplicate bus {ident}")
        upstream = row["upstream"]
        if upstream is not None:
            upstream = text(upstream, f"{label}.upstream")
        ratings = ([number(value, f"{label}.standard_ratings_ka")
                    for value in sequence(row["standard_ratings_ka"], f"{label}.standard_ratings_ka")]
                   if row.get("standard_ratings_ka") is not None else None)
        if ratings is not None and (not ratings or ratings != sorted(set(ratings))):
            raise InputError(f"{label}.standard_ratings_ka must be strictly increasing")
        for field in sorted(optional):
            if row.get(field) is None:
                missing_inputs.append({"bus": ident, "field": field})
        nodes[ident] = {
            "upstream": upstream,
            "voltage_v": number(row["voltage_v"], f"{label}.voltage_v"),
            "motor_fla_a": (number(row["motor_fla_a"], f"{label}.motor_fla_a", allow_zero=True)
                            if row.get("motor_fla_a") is not None else None),
            "minimum_rating_ka": (number(row["minimum_rating_ka"], f"{label}.minimum_rating_ka", allow_zero=True)
                                  if row.get("minimum_rating_ka") is not None else None),
            "standard_ratings_ka": ratings,
            "evidence": text(row["evidence"], f"{label}.evidence"),
            "elements": sequence(row["elements"], f"{label}.elements"),
        }
    if not nodes:
        raise InputError("buses must not be empty")
    resolved: dict[str, tuple[float, complex, list[dict[str, Any]]]] = {}
    visiting: set[str] = set()

    def resolve(ident: str) -> tuple[float, complex, list[dict[str, Any]]]:
        if ident in resolved:
            return resolved[ident]
        if ident in visiting:
            raise InputError(f"cycle at bus {ident}")
        if ident not in nodes:
            raise InputError(f"unknown upstream bus {ident}")
        visiting.add(ident)
        node = nodes[ident]
        voltage, z, _ = resolve(node["upstream"]) if node["upstream"] else (source_voltage, source_z, [])
        components = []
        for index, raw in enumerate(node["elements"]):
            label = f"bus {ident}.elements[{index}]"
            element = mapping(raw, label)
            kind = text(element.get("kind"), f"{label}.kind")
            if kind == "transformer":
                fields = {"kind", "primary_v", "secondary_v", "kva", "impedance_pct", "x_r", "evidence"}
                check_keys(element, fields, fields, label)
                primary = number(element["primary_v"], f"{label}.primary_v")
                secondary = number(element["secondary_v"], f"{label}.secondary_v")
                if not math.isclose(primary, voltage, rel_tol=1e-9):
                    raise InputError(f"{label}: primary voltage does not match upstream voltage")
                kva = number(element["kva"], f"{label}.kva")
                percent = number(element["impedance_pct"], f"{label}.impedance_pct")
                xr = number(element["x_r"], f"{label}.x_r", allow_zero=True)
                z = z * (secondary / primary) ** 2
                component = _impedance((percent / 100) * secondary ** 2 / (kva * 1000), xr)
                voltage = secondary
            elif kind == "cable":
                fields = {"kind", "length_ft", "sets", "r_ohm_per_1000ft", "x_ohm_per_1000ft", "evidence"}
                check_keys(element, fields, fields, label)
                length = number(element["length_ft"], f"{label}.length_ft", allow_zero=True)
                sets = _positive_integer(element["sets"], f"{label}.sets")
                resistance = number(element["r_ohm_per_1000ft"], f"{label}.r_ohm_per_1000ft", allow_zero=True)
                reactance = number(element["x_ohm_per_1000ft"], f"{label}.x_ohm_per_1000ft", allow_zero=True)
                component = complex(resistance, reactance) * length / (1000 * sets)
            elif kind in ("busway", "reactor", "impedance"):
                sets = _positive_integer(element.get("sets", 1), f"{label}.sets")
                if "r_ohm" in element or "x_ohm" in element:
                    check_keys(element, {"kind", "r_ohm", "x_ohm", "evidence"},
                               {"kind", "r_ohm", "x_ohm", "sets", "evidence"}, label)
                    r_val = number(element["r_ohm"], f"{label}.r_ohm", allow_zero=True)
                    x_val = number(element["x_ohm"], f"{label}.x_ohm", allow_zero=True)
                    component = complex(r_val, x_val) / sets
                else:
                    check_keys(element, {"kind", "length_ft", "r_ohm_per_1000ft", "x_ohm_per_1000ft", "evidence"},
                               {"kind", "length_ft", "sets", "r_ohm_per_1000ft", "x_ohm_per_1000ft", "evidence"}, label)
                    length = number(element["length_ft"], f"{label}.length_ft", allow_zero=True)
                    resistance = number(element["r_ohm_per_1000ft"], f"{label}.r_ohm_per_1000ft", allow_zero=True)
                    reactance = number(element["x_ohm_per_1000ft"], f"{label}.x_ohm_per_1000ft", allow_zero=True)
                    component = complex(resistance, reactance) * length / (1000 * sets)
            else:
                raise InputError(f"{label}: unsupported component {kind!r}")
            z += component
            if not all(math.isfinite(value) for value in (z.real, z.imag)) or abs(z) == 0:
                raise InputError(f"{label}: impedance exceeds the supported numeric range")
            components.append({"kind": kind, "voltage_v": voltage, "r_ohm": component.real,
                               "x_ohm": component.imag, "evidence": text(element["evidence"], f"{label}.evidence")})
        if not math.isclose(voltage, node["voltage_v"], rel_tol=1e-9):
            raise InputError(f"bus {ident}: final component voltage differs from bus voltage")
        visiting.remove(ident)
        resolved[ident] = (voltage, z, components)
        return resolved[ident]

    for ident in nodes:
        resolve(ident)
    results = []
    issues = []
    for ident, node in nodes.items():
        voltage, z, components = resolved[ident]
        motor_fla = 0.0
        motor_buses = []
        missing_motor_buses = []
        # Without a supplied rule, any motor leaves the total unknown.
        if multiplier is None or any(math.isclose(voltage, value, rel_tol=1e-9) for value in motor_voltages):
            for candidate, candidate_node in nodes.items():
                if not math.isclose(candidate_node["voltage_v"], voltage, rel_tol=1e-9):
                    continue
                current = candidate
                while current is not None and math.isclose(nodes[current]["voltage_v"], voltage, rel_tol=1e-9):
                    if current == ident:
                        candidate_motor = candidate_node["motor_fla_a"]
                        if candidate_motor is None:
                            missing_motor_buses.append(candidate)
                        else:
                            motor_fla += candidate_motor
                        if candidate_motor:
                            motor_buses.append(candidate)
                        break
                    current = nodes[current]["upstream"]
        elif node["motor_fla_a"]:
            issues.append(f"{ident}: motor load at {voltage:g} V is neglected under the supplied motor rule")
        if not math.isfinite(motor_fla):
            raise InputError(f"bus {ident}: accumulated motor current exceeds the supported numeric range")
        utility_ka = prefault * voltage / (math.sqrt(3) * abs(z) * 1000)
        known_motor_ka = (multiplier * motor_fla / 1000 if multiplier is not None else
                          None if motor_fla else 0.0)
        motor_ka = known_motor_ka if not missing_motor_buses else None
        total = utility_ka + motor_ka if motor_ka is not None else None
        if not all(math.isfinite(value) for value in (utility_ka, known_motor_ka, total) if value is not None):
            raise InputError(f"bus {ident}: fault current exceeds the supported numeric range")
        ratings, minimum = node["standard_ratings_ka"], node["minimum_rating_ka"]
        rating_complete = total is not None and ratings is not None and minimum is not None
        rating = (next((value for value in ratings if value >= total and value >= minimum), None)
                  if rating_complete else None)
        if rating_complete and rating is None:
            issues.append(f"{ident}: no supplied standard rating meets the calculated current and minimum")
        if missing_motor_buses:
            issues.append(f"{ident}: motor contribution is unknown for {', '.join(missing_motor_buses)}")
        if known_motor_ka is None:
            issues.append(f"{ident}: motor contribution rule was not supplied")
        if ratings is None or minimum is None:
            issues.append(f"{ident}: standard ratings or minimum rating were not supplied")
        results.append({"bus": ident, "upstream": node["upstream"], "voltage_v": voltage,
                        "equivalent_r_ohm": z.real, "equivalent_x_ohm": z.imag,
                        "utility_fault_ka": utility_ka, "motor_contribution_ka": motor_ka,
                        "known_motor_contribution_ka": known_motor_ka, "motor_buses": motor_buses,
                        "missing_motor_buses": missing_motor_buses, "available_fault_ka": total,
                        "specified_rating_ka": rating,
                        "rating_status": "not_evaluated" if not rating_complete else
                                         "selected" if rating is not None else "no_adequate_rating",
                        "elements": components, "evidence": node["evidence"]})
    out_report: dict[str, Any] = {
        "status": "partial", "basis_evidence": basis, "prefault_voltage_pu": prefault,
        "motor_contribution": motor_rule,
        "source": {"voltage_v": source_voltage, "fault_mva": mva, "x_r": source_xr,
                   "r_ohm": source_z.real, "x_ohm": source_z.imag, "evidence": source_evidence},
        "buses": results, "issues": issues, "missing_inputs": missing_inputs,
        "limitations": "Three-phase bolted faults in a supplied radial network (plus optional closed-transition "
        "parallel dual-source tie evaluations). Adds motor current "
        "arithmetically as the supplied multiple of full-load amperes, at each bus and at upstream buses of the "
        "same voltage; it does not carry motor current through transformers, use motor impedances, or model "
        "generators as sources. Does not verify the supplied motor rule, network "
        "topology, cable selection, motor inventory, utility revision, ratings, protection coordination, "
        "asymmetrical duties or engineering compliance.",
    }
    if data.get("closed_transition_ties") is not None:
        bus_map = {r["bus"]: r for r in results}
        tie_rows: list[dict[str, Any]] = []
        for t_idx, raw_t in enumerate(sequence(data["closed_transition_ties"], "closed_transition_ties")):
            tlbl = f"closed_transition_ties[{t_idx}]"
            t_item = mapping(raw_t, tlbl)
            check_keys(
                t_item,
                {"id", "bus_a", "bus_b", "evidence"},
                {"id", "bus_a", "bus_b", "tie_r_ohm", "tie_x_ohm", "breaker_rating_ka", "evidence"},
                tlbl,
            )
            tid = text(t_item["id"], f"{tlbl}.id")
            ba = text(t_item["bus_a"], f"{tlbl}.bus_a")
            bb = text(t_item["bus_b"], f"{tlbl}.bus_b")
            if ba not in resolved or bb not in resolved:
                raise InputError(f"{tlbl}: unknown bus in ({ba}, {bb})")
            va, za, _ = resolved[ba]
            vb, zb, _ = resolved[bb]
            if not math.isclose(va, vb, rel_tol=1e-9):
                raise InputError(f"{tlbl}: closed-transition tie buses must share the same voltage ({va} vs {vb})")
            zt = complex(
                number(t_item.get("tie_r_ohm", 0.0), f"{tlbl}.tie_r_ohm", allow_zero=True),
                number(t_item.get("tie_x_ohm", 0.0), f"{tlbl}.tie_x_ohm", allow_zero=True),
            )
            zeq_a = (za * (zb + zt)) / (za + zb + zt)
            zeq_b = (zb * (za + zt)) / (za + zb + zt)
            ika_a = prefault * va / (math.sqrt(3) * abs(zeq_a) * 1000.0)
            ika_b = prefault * vb / (math.sqrt(3) * abs(zeq_b) * 1000.0)
            m_a = bus_map[ba]["motor_contribution_ka"]
            m_b = bus_map[bb]["motor_contribution_ka"]
            # Deduplicate shared motor buses if both paths share any downstream motor bus
            if m_a is not None and m_b is not None:
                shared_mb = set(bus_map[ba]["motor_buses"]) & set(bus_map[bb]["motor_buses"])
                shared_fla = sum((nodes[mb]["motor_fla_a"] or 0.0) for mb in shared_mb)
                m_comb: float | None = m_a + m_b - ((multiplier or 0.0) * shared_fla / 1000.0)
            else:
                m_comb = None
            gov_util_ka = max(ika_a, ika_b)
            gov_tot_ka = (gov_util_ka + m_comb) if m_comb is not None else None
            brk_ka = (
                number(t_item["breaker_rating_ka"], f"{tlbl}.breaker_rating_ka")
                if t_item.get("breaker_rating_ka") is not None else None
            )
            chk_ka = gov_tot_ka if gov_tot_ka is not None else gov_util_ka
            status = "not_evaluated" if brk_ka is None else ("pass" if chk_ka <= brk_ka else "fail_exceeds_kaic")
            if status == "fail_exceeds_kaic":
                issues.append(f"tie {tid}: closed-transition parallel fault ({chk_ka:.2f} kA) exceeds breaker rating ({brk_ka:.2f} kA)")
            tie_rows.append({
                "id": tid, "bus_a": ba, "bus_b": bb, "voltage_v": va,
                "parallel_utility_fault_bus_a_ka": round(ika_a, 3),
                "parallel_utility_fault_bus_b_ka": round(ika_b, 3),
                "combined_motor_contribution_ka": round(m_comb, 3) if m_comb is not None else None,
                "governing_parallel_fault_ka": round(chk_ka, 3),
                "breaker_rating_ka": brk_ka,
                "status": status,
                "evidence": text(t_item["evidence"], f"{tlbl}.evidence"),
            })
        out_report["closed_transition_ties"] = tie_rows
    return out_report
