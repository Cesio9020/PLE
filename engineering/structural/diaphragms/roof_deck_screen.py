"""Conditional NORDECK B-36 gravity and attachment candidate screen."""

from __future__ import annotations

from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text
from engineering.structural.steel_beams.beam_checks import _integer


_METHOD = "EOR-DC-RD-01 Rev 2 and NORDECK B-36 2026"
_PROPERTIES = {
    # gage: thickness, weight, inertia, negative modulus, end reaction, pull-over, buckling
    22: (0.0295, 1.6, 0.169, 0.192, 1180, 298, 1350),
    20: (0.0358, 1.9, 0.208, 0.235, 1520, 362, 1750),
    18: (0.0474, 2.5, 0.285, 0.319, 2310, 479, 2600),
    16: (0.0598, 3.1, 0.361, 0.400, 3080, 604, 3400),
}


def _comparison(demand: float, capacity: float) -> dict[str, Any]:
    return {"demand": demand, "capacity": capacity,
            "status": "passes_screen" if demand <= capacity else "fails_screen"}


def screen_roof_deck(data: object) -> dict[str, Any]:
    """Compare specified configurations at one uniformly loaded roof location."""
    data = mapping(data, "input")
    keys = {"method", "evidence", "snow_psf", "roof_live_psf", "collateral_dead_psf",
            "roofing_dead_psf", "net_uplift_psf", "bearing_in", "support_thickness_in",
            "edge_or_opening", "candidates"}
    check_keys(data, keys, keys, "input")
    method = text(data["method"], "method")
    if method != _METHOD:
        raise InputError(f"method must explicitly select {_METHOD}")
    evidence = text(data["evidence"], "evidence")
    snow = number(data["snow_psf"], "snow_psf", allow_zero=True)
    live = number(data["roof_live_psf"], "roof_live_psf", allow_zero=True)
    dead = number(data["collateral_dead_psf"], "collateral_dead_psf", allow_zero=True)
    roofing = number(data["roofing_dead_psf"], "roofing_dead_psf", allow_zero=True)
    wind = number(data["net_uplift_psf"], "net_uplift_psf", allow_zero=True)
    bearing = number(data["bearing_in"], "bearing_in")
    support = number(data["support_thickness_in"], "support_thickness_in")
    if roofing > dead:
        raise InputError("roofing_dead_psf must not exceed collateral_dead_psf")
    if bearing < 1.5 or support < 0.125:
        raise InputError("catalogue requires at least 1.5 in bearing and 0.125 in steel supports")
    edge = data["edge_or_opening"]
    if not isinstance(edge, bool):
        raise InputError("edge_or_opening must be a boolean")
    entries = sequence(data["candidates"], "candidates")
    if not entries or len(entries) > 100:
        raise InputError("candidates must contain 1 to 100 configurations")
    reports = []
    seen = set()
    for i, item in enumerate(entries):
        label = f"candidates[{i}]"
        row = mapping(item, label)
        required = {"id", "gage", "support_fasteners", "sidelap_type", "sidelaps_per_span"}
        check_keys(row, required, required | {"shear_demand_plf", "shear_evidence"}, label)
        ident = text(row["id"], f"{label}.id")
        if ident in seen:
            raise InputError(f"duplicate candidate id {ident!r}")
        seen.add(ident)
        gage = _integer(row["gage"], f"{label}.gage")
        if gage not in _PROPERTIES:
            raise InputError(f"{label}.gage must be 22, 20, 18 or 16")
        n = _integer(row["support_fasteners"], f"{label}.support_fasteners")
        if n not in (4, 5, 7, 9):
            raise InputError(f"{label}.support_fasteners must be 4, 5, 7 or 9")
        typ = text(row["sidelap_type"], f"{label}.sidelap_type")
        if typ not in ("SCREW-10", "BP"):
            raise InputError(f"{label}.sidelap_type must be SCREW-10 or BP")
        if typ == "BP" and gage < 20:
            raise InputError(f"{label}: BP is not permitted on gage 18 or 16")
        ns = _integer(row["sidelaps_per_span"], f"{label}.sidelaps_per_span")
        if ns not in (2, 3, 4, 5):
            raise InputError(f"{label}.sidelaps_per_span must be 2, 3, 4 or 5")
        if ("shear_demand_plf" in row) != ("shear_evidence" in row):
            raise InputError(f"{label} must provide both shear_demand_plf and shear_evidence")
        thickness, weight, inertia, modulus, end_capacity, pull_over, buckling = _PROPERTIES[gage]
        total = number(dead + weight + max(snow, live), f"{label} total gravity", allow_zero=True)
        capacity = 1000 * (40 / 1.67) * modulus / (6 ** 2 * 12 / 10)
        deflection = number(0.0069 * (max(snow, live) / 12) * 72 ** 4
                            / (29_500_000 * inertia), f"{label} deflection", allow_zero=True)
        end_reaction = number(0.4 * 6 * total, f"{label} end reaction", allow_zero=True)
        uplift_demand = max(0.0, wind - 0.9 * (roofing + weight))
        uplift_capacity = 0.5 * pull_over * n / (3 * 6)
        connector_ratio = 1.0 if typ == "SCREW-10" else 95 / 310
        nominal = round(min(
            buckling, 480 * (thickness / 0.0358) ** 0.85 * (n / 4) ** 0.55
            * (1 + 0.28 * (ns - 2) * connector_ratio)))
        stiffness = round(12 * (thickness / 0.0358) ** 0.90 * (n / 4) ** 0.45
                          * (1 + 0.35 * (ns - 2) * connector_ratio), 1)
        shear: dict[str, Any] = {"status": "not_evaluated", "reason":
                                 "No candidate-specific diaphragm shear demand supplied."}
        if "shear_demand_plf" in row:
            demand = number(row["shear_demand_plf"], f"{label}.shear_demand_plf", allow_zero=True)
            shear = _comparison(demand, 0.70 * nominal)
            shear["evidence"] = text(row["shear_evidence"], f"{label}.shear_evidence")
        reports.append({
            "id": ident, "gage": gage, "support_pattern": f"36/{n}",
            "sidelap_type": typ, "sidelaps_per_span": ns,
            "deck_weight_psf": weight, "nominal_shear_plf": nominal,
            "design_shear_plf": 0.70 * nominal, "g_prime_kip_per_in": stiffness,
            "uniform_total_gravity_psf": _comparison(total, capacity),
            "variable_load_deflection_in": _comparison(deflection, 72 / 240),
            "uniform_end_reaction_plf": _comparison(end_reaction, float(end_capacity)),
            "net_fastener_uplift_psf": _comparison(uplift_demand, uplift_capacity),
            "attachment_minimum": {
                "status": "passes_screen" if not edge or (n >= 7 and ns >= 3) else "fails_screen",
                "basis": "36/7 and 3 sidelaps at roof boundaries and opening edges" if edge
                         else "Boundary/opening minimum not selected; 2 sidelaps minimum at 6 ft span.",
            },
            "diaphragm_shear": shear,
        })
    return {
        "status": "partial", "method": method, "evidence": evidence,
        "inputs": {"snow_psf": snow, "roof_live_psf": live, "collateral_dead_psf": dead,
                   "roofing_dead_psf": roofing, "net_uplift_psf": wind,
                   "bearing_in": bearing, "support_thickness_in": support,
                   "edge_or_opening": edge, "span_ft": 6, "spans": 3},
        "candidates": reports,
        "limitations": (
            "Single location, 6 ft three-span continuous NORDECK B-36 panels under uniform "
            "gravity and uplift. Uniform end reaction assumes equal uniform load on all three "
            "spans. Variable and partial-span patterns, interior bearing, erection, concentrated "
            "loads, pull-out, support and sidelap connection details, load paths, and zoning are "
            "not checked. Caller supplies and verifies loads, geometry, conditions and any "
            "candidate-specific diaphragm demand. Shear comparison does not generate a lateral "
            "model or check deflection, classification, chords or collectors. This is not a "
            "complete design or approval."
        ),
    }
