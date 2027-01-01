"""Grouped specialist tool catalog and token-aware tool ranking for general mode."""

from __future__ import annotations

import re
from typing import Any

# Ordered sub-topic groups and concise 4-8 word purpose tags for every specialist tool.
CATALOG_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Civil — Geotech & Foundations", (
        ("review_footing_stress", "Boussinesq elastic footing pressure superposition"),
        ("check_clay_settlement", "1-D primary consolidation settlement in clay"),
        ("review_staged_consolidation", "time-rate 1-D consolidation for dated stages"),
        ("review_layered_settlement", "2:1 layered elastic settlement & aggregate piers"),
        ("check_footing_settlement_review", "multi-footing total/differential settlement & monitoring"),
        ("review_wall_footing_stability", "retaining/wall footing sliding, uplift & eccentricity"),
        ("check_mse_wall", "MSE retaining wall Mononobe-Okabe seismic & geogrid pullout/rupture"),
        ("check_mat_foundation", "rigid mat biaxial bearing, buoyancy, mass ratio & vibration"),
        ("check_drilled_pier_lateral", "IBC/Broms drilled pier lateral & GEC-10 axial/uplift"),
        ("check_geohazards_and_ground_movement", "liquefaction/LDI, expansive heave, slab curling, frost & karst zoning"),
        ("review_excavation_uplift", "confined groundwater hydraulic heave / plug uplift"),
        ("review_excavation_support", "anchored shoring toe geometry, anchor load & bond"),
    )),
    ("Civil — Earthworks, Grading, Pavement, Routes & Crossings", (
        ("check_fill_compaction_acceptance", "Proctor dry density, moisture & lift test frequency"),
        ("calculate_earthwork_grading", "cut/fill balance, shrinkage/swell, FFE shift, slopes & berm FS"),
        ("check_pavement_and_crane_bearing", "AASHTO 1993 pavement/CBR & crane outrigger/track bearing/boom"),
        ("check_route_clearance_and_crossing", "swept-path, breakover, sag, culvert axles & AREMA buried casing"),
    )),
    ("Civil — Water, Stormwater, Containment & Hazard Setbacks", (
        ("review_spillway", "spillway freeboard & broad-crested weir capacity"),
        ("solve_pipe_network_hydraulics", "looped/pumped pipe network HGL, velocity & N-1 break sweep"),
        ("analyze_stormwater_and_hydraulics", "TR-55 Tc/runoff, pond routing, sewer/swale, riprap & box culvert"),
        ("check_containment_and_dewatering", "SPCC oil/glycol containment, dewatering, settling & vault buoyancy"),
        ("check_process_hazard_setbacks", "API 521 thermal radiation flux & UFC 3-340-02 blast overpressure"),
    )),
    ("Electrical — Cables, Raceways & Thermal", (
        ("check_raceway_circuit", "interior-raceway ampacity derating & voltage drop"),
        ("check_voltage_drop_circuit", "multi-section balanced AC voltage drop"),
        ("check_duct_bank", "underground duct-bank image-method thermal ampacity"),
        ("check_cable_tray", "cable-tray shared solar/group thermal ampacity & fill"),
        ("check_cable_constraints", "terminals, parallel sets, grounding/EGC conductor & conduit fill/jam"),
        ("check_cable_pull", "1-4 cable conduit pulling tension, exact vertical bend & sidewall"),
        ("measure_dxf_routes", "DXF straight-polyline route lengths, units, rises & allowances"),
    )),
    ("Electrical — Power Systems, Protection, Grounding & LPS", (
        ("calculate_short_circuit", "3-phase bolted-fault current, motors & closed-transition ties"),
        ("calculate_arc_flash_ieee1584", "IEEE 1584-2002/2018 & Lee arc-flash energy, boundary & PPE"),
        ("check_harmonics_and_protection", "IEEE 519 harmonics, LSIG/TCC/87T/CT saturation & UL 1449 SPD"),
        ("calculate_substation_ground_grid_ieee80", "IEEE 80-2013 substation earth-grid Rg, GPR, mesh & step voltages"),
        ("check_lightning_protection_iec62305", "IEC 62305-3 LPS rolling-sphere, separation distance & down-conductors"),
        ("check_neutral_emi_and_insulation", "triplen neutral/C57.110 K-factor, Biot-Savart EMI & NETA IR"),
    )),
    ("Electrical — Backup Power, DC Racks, PUE, Lighting & BIM", (
        ("check_generator_steps", "generator step-load voltage dip, recovery & kW"),
        ("size_ups_battery_and_dc_feeder", "IEEE 485 stepped UPS/DC battery, charger, v-drop & TCO"),
        ("check_backup_fuel_runtime", "diesel tank geometry (heel/ullage) & autonomous runtime hours"),
        ("analyze_dc_rack_power_and_bbu", "54V/±400V/800VDC AI rack loss/copper & shelf/busbar/BBU hold-up"),
        ("check_phase_balance_and_pue", "3-phase A/B/C busway balancing, ISO 30134-2 PUE & loss NPV"),
        ("calculate_photometric_project", "indoor room illuminance grid & LPD from IES files"),
        ("check_interval_load", "fixed-clock CSV/XLSX interval kW minimum & exclusions"),
        ("extract_electrical_ifc", "IFC4 room footprints, fixture counts & conduit polylines"),
    )),
    ("Electrical — UFGS / SpecsIntact Specs", (
        ("inspect_ufgs", "index SpecsIntact .sec XML guide blocks & markup"),
        ("create_ufgs_docx", "assemble edited source-linked UFGS spec DOCX"),
        ("review_ufgs_decisions", "check retain/edit/omit decisions on UFGS blocks"),
        ("review_ufgs_flags", "flag draft DOCX brackets, blanks & NOTE markers"),
    )),
    ("Mechanical — Cooling, HVAC, Hydronics, Acoustics & Fire", (
        ("calculate_chiller_eir", "EnergyPlus IDF electric EIR chiller operating point"),
        ("calculate_york_tower_point", "single-point YorkCalc cooling-tower performance"),
        ("calculate_york_tower_annual", "annual bin tower staging, reset, chiller & water balance"),
        ("calculate_federal_factors", "NIST/DOE FEMP present-value escalation factors"),
        ("calculate_federal_cooling_lcc", "DOE/FEMP cooling life-cycle cost comparison"),
        ("calculate_cooling_tower_lcc", "multi-period NPV/LCC across cooling alternatives"),
        ("check_pcw_flush_hydraulics", "Darcy-Weisbach flushing circuit head, velocity & pump duty"),
        ("analyze_airside_psychrometrics_and_duct", "ASHRAE psychrometrics/CRAH, vault louvers, ducts, tiles & IEC"),
        ("size_heat_exchanger_and_hydronic_loop", "plate HX/immersion LMTD, tanks, manifold Cv & pump TAB/NPSHa"),
        ("analyze_water_hammer_and_chemistry", "Joukowsky water-hammer surge vessel & APHA LSI/RSI tower chemistry"),
        ("analyze_acoustics_and_attenuation", "ISO 9613-2 octave-band acoustics, Maekawa barriers & property-line dBA"),
        ("check_fire_suppression_and_smoke", "NFPA 2001 clean-agent/inert hold & vent, VESDA & LFL exhaust"),
        ("check_pipe_expansion_and_vibration", "ASME B31.3 expansion loops/shoes & spring/flex vibration"),
        ("analyze_thermal_stackup_and_condensation", "cold-plate, 2-phase immersion relief, QD spill, dewpoint & filter"),
        ("analyze_economizer_cascade_and_ashrae15", "DOAS room pressure cascade, WSE changeover bins & ASHRAE 15/34 RCL"),
    )),
    ("Structural — Steel Members, Connections & Anchors", (
        ("check_steel_beam", "prismatic steel beam bending, shear & deflection"),
        ("screen_roof_beam", "simply supported beam load combinations & reactions"),
        ("check_steel_member_and_composite", "AISC Ch. E/F2-LTB/H/I column/beam/composite, J10, monorail & ELF"),
        ("check_steel_connection_and_baseplate", "gusset Whitmore, block shear, weld, DG1 base plate & prying"),
        ("screen_steel_bolt_group", "concentric in-plane steel bolt group shear"),
        ("screen_eccentric_steel_bolt_group", "eccentric shear + moment elastic bolt group"),
        ("screen_anchor_demands", "individual anchor tension & shear demand limits"),
        ("check_concrete_anchors_aci318", "ACI 318 Ch. 17 breakout, adhesive bond, pullout, pryout & interaction"),
        ("check_suspended_hanger_and_brace", "trapeze strut, rod, seismic sway-brace & rooftop curb anchorage"),
    )),
    ("Structural — Concrete Slabs, Footings & Walls", (
        ("check_slab_on_grade", "Westergaard/Kelvin SOG dual-load flexure, dowels, fiber & punching"),
        ("check_spread_footing_aci318", "ACI 318 spread footing punching, 1-way shear, uplift & rebar"),
        ("check_concrete_wall_and_section", "ACI 318 slender wall P-delta, RC section, openings & §18.10 SBE"),
    )),
    ("Structural — Wind, Seismic & Snow Loads", (
        ("calculate_equipment_wind", "equipment wind forces & overturning moments"),
        ("calculate_equipment_seismic", "equipment horizontal seismic force from final Cs"),
        ("calculate_asce716_equipment_seismic", "ASCE 7-16 Ch. 13 component seismic Fp & bounds"),
        ("calculate_one_story_seismic_loads", "one-story seismic weight, base shear & diaphragm Fpx"),
        ("generate_wind_nodal_loads", "facade/parapet wind pressures to mesh nodal loads"),
        ("calculate_roof_snow_drift", "single-face ASCE snow-drift surcharge"),
    )),
    ("Structural — Diaphragms, Roofs & Precast Panels", (
        ("check_flexible_diaphragm", "flexible diaphragm strip shears & wall allocations"),
        ("solve_semirigid_diaphragm", "square-mesh linear FEM semi-rigid diaphragm solver"),
        ("solve_roof_shear_model", "pure-shear panel, axial bar & spring roof FEM solver"),
        ("mesh_ifc_diaphragm", "extract flat IFC slab footprint into square mesh cells"),
        ("analyze_jointed_wall_segment", "jointed precast wall stiffness & unit responses"),
        ("check_panel_connections", "precast panel shear, embeds, base & tie-down stability"),
    )),
)

CATALOG_BLURBS: dict[str, str] = {
    name: blurb for _, entries in CATALOG_GROUPS for name, blurb in entries
}

# Search-index blurbs for common direct tools (not repeated in the specialist catalog).
_COMMON_SEARCH_BLURBS: dict[str, str] = {
    "check_ifc_geometry_candidates": "IFC solid clash intersection 0mm touching contact clearance bounding box inventory",
    "render_ifc_views": "IFC 3D visual preview plan elevation isometric z-slice PNG",
    "review_ifc_schema": "IFC4 EXPRESS schema validation spatial containment placeholder null geometry",
    "check_ifc_connectivity": "IFC 3D routing continuity connected components islands slope elevation Pset audit",
    "inspect_dxf_geometry": "DXF 2D CAD layers units extents blocks ATTRIB text length area spatial overlap touch clearance setback containment",
    "extract_pdf_tables": "PDF schedule table rows columns coordinate bounding boxes AcroForm annotations",
    "diff_engineering_files": "PDF visual diff redline IFC XLSX DOCX DXF JSON revision compare",
    "search_project_documents": "project document inventory query search PDF annotations DOCX comments tracked deletions hidden Excel sheets emails RFI superseded",
    "review_source_claims": "numeric claim reconciliation requirements register clause citation lookup",
    "review_submission_package": "ZIP archive deliverable contract workbook sheets headers row coverage",
    "calculate_cost_buildup": "overhead profit contingency escalation bond cost buildup subtotal",
    "build_ifc_model": "build author create generate 3D IFC4 BIM site model patch starter route pipe duct tray solution script",
    "build_dxf_drawing": "build author create generate edit 2D DXF CAD drawing template layers lwpolyline mtext block titleblock",
    "solve_engineering_optimization": "MILP linear integer combinatorial solver top-k site layout pads corridors global optimization",
}

_NEGATION_RE = re.compile(r"\b(?:it\s+|this\s+|neither\s+)?does\s+not\b[^.]*\.?", re.I)

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "for", "from", "has",
    "how", "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "what",
    "which", "with",
})

_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"light", "lighting", "luminaire", "lamp", "footcandle", "lux", "ies", "lpd", "photometric", "illuminance"}),
    frozenset({"heave", "uplift", "buoyancy", "boil"}),
    frozenset({"proctor", "compaction", "earthwork", "density", "moisture"}),
    frozenset({"weir", "spillway", "freeboard", "overflow"}),
    frozenset({"fault", "short", "kaic", "aic", "transformer"}),
    frozenset({"egc", "grounding", "earthing"}),
    frozenset({"conduit", "raceway", "duct", "pull", "pulling", "sidewall"}),
    frozenset({"specsintact", "ufgs", "sec"}),
    frozenset({"clash", "collision", "intersection", "touching", "clearance", "overlap"}),
    frozenset({"setback", "buffer", "containment", "polygon", "dxf", "cad"}),
    frozenset({"diff", "revision", "compare", "addendum", "redline"}),
    frozenset({"continuity", "connected", "connectivity", "island", "slope", "pset"}),
    frozenset({"schedule", "table", "acroform", "annotation", "markup"}),
    frozenset({"search", "find", "comment", "hidden", "superseded", "rfi", "email"}),
    frozenset({"retaining", "sliding", "overturning", "eccentricity"}),
    frozenset({"consolidation", "settlement", "boussinesq", "clay", "footing"}),
    frozenset({"shoring", "tieback", "excavation"}),
    frozenset({"chiller", "eir", "idf", "energyplus"}),
    frozenset({"lcc", "npv", "femp", "nist", "lifecycle"}),
    frozenset({"hydraulic", "hydraulics", "darcy", "colebrook", "flush", "pump", "head"}),
    frozenset({"seismic", "earthquake", "asce"}),
    frozenset({"diaphragm", "precast", "tilt"}),
    frozenset({"snow", "drift", "surcharge"}),
    frozenset({"composite", "stud", "studs", "ilb", "crippling", "monorail", "hoist", "fatigue", "trolley", "ltb", "multistory"}),
    frozenset({"gusset", "whitmore", "thornton", "baseplate", "prying", "weld", "fillet", "cbf"}),
    frozenset({"breakout", "pullout", "pryout", "epoxy", "adhesive", "bond", "embedment", "hef", "aci318"}),
    frozenset({"westergaard", "forklift", "sog", "subbase", "subgrade", "dowel", "dowels"}),
    frozenset({"tiltup", "slender", "pdelta", "ledger", "jamb", "penetration", "sleeve", "sbe", "confinement", "boundary"}),
    frozenset({"mat", "vibration", "resonance", "rpm", "rocking", "biaxial", "kern"}),
    frozenset({"pier", "caisson", "broms", "drilled", "pole", "shaft"}),
    frozenset({"trapeze", "hanger", "sway", "busway", "strut", "unistrut", "stiffener", "curb", "rooftop"}),
    frozenset({"hydrant", "loop", "looped", "hazen", "residual", "firewater", "main"}),
    frozenset({"stormwater", "detention", "ponds", "pond", "manning", "swale", "riprap", "culvert", "runoff", "blowdown", "tr55", "sewer"}),
    frozenset({"spcc", "containment", "deluge", "ows", "dewatering", "drawdown", "sichardt", "dupuit", "turbidity", "sedimentation", "glycol", "flotation"}),
    frozenset({"grading", "cut", "fill", "haul", "ffe", "shrinkage", "swell", "berm", "earthwork"}),
    frozenset({"pavement", "aashto", "esal", "cbr", "crane", "outrigger", "crawler", "boom", "undercut"}),
    frozenset({"mse", "geogrid", "pullout", "mononobe", "okabe", "rankine"}),
    frozenset({"liquefaction", "cpt", "spt", "ldi", "expansive", "curling", "frost", "stefan", "karst", "sinkhole", "resistivity", "geojson"}),
    frozenset({"swept", "turning", "breakover", "sag", "hose", "arema", "cooper", "casing", "spangler", "barlow", "railroad", "jack"}),
    frozenset({"radiation", "flux", "blast", "overpressure", "tnt", "turbine", "microgrid", "standoff", "flare"}),
    frozenset({"arc", "flash", "ieee1584", "nfpa70e", "ppe", "incident", "vcb", "vcbb", "hcb"}),
    frozenset({"harmonic", "harmonics", "thd", "tdd", "ieee519", "relay", "tcc", "cti", "87t", "lsig", "inrush", "spd", "vpr", "mcov", "sccr"}),
    frozenset({"ups", "vrla", "battery", "batteries", "liion", "drups", "eod", "tco", "charger"}),
    frozenset({"unbalance", "balancing", "busway", "rpp", "neutral", "pue", "dcie", "submeter"}),
    frozenset({"fuel", "diesel", "heel", "ullage", "gph", "runtime", "tank", "tanks"}),
    frozenset({"gpr", "ieee80", "touch", "mesh", "sverak", "substation", "earthgrid"}),
    frozenset({"lightning", "lps", "iec62305", "sphere", "lpl"}),
    frozenset({"bbu", "orv3", "hpr", "sidecar", "800vdc", "400vdc", "holdup", "shelf"}),
    frozenset({"triplen", "emi", "magnetic", "biot", "savart", "megger", "neta", "insulation", "kfactor"}),
    frozenset({"psychrometric", "psychrometrics", "crah", "ahu", "plenum", "exhaust", "backpressure", "tile", "perforated", "iec", "evaporative", "vault", "louver"}),
    frozenset({"hx", "exchanger", "lmtd", "ntu", "cdu", "pg25", "pao", "rdhx", "buffer", "expansion", "npsha", "cavitation", "affinity", "tab", "picv", "manifold"}),
    frozenset({"hammer", "joukowsky", "surge", "bladder", "riser", "lsi", "rsi", "langelier", "ryznar", "scaling", "hardness", "alkalinity"}),
    frozenset({"acoustic", "acoustics", "noise", "dba", "octave", "maekawa", "silencer", "barrier", "iso9613"}),
    frozenset({"vesda", "aspirating", "novec", "fk5112", "ig55", "ig541", "nfpa2001", "ela", "lfl", "offgas", "suppression", "smoke"}),
    frozenset({"b31", "kellogg", "isolator", "transmissibility", "inertia", "spring", "shoe"}),
    frozenset({"coldplate", "tim", "junction", "condensation", "dewpoint", "sidestream", "filtration", "immersion", "rupture", "drip"}),
    frozenset({"economizer", "wse", "doas", "cascade", "pressurization", "ashrae15", "refrigerant", "rcl", "a2l", "r1234ze", "r513a"}),
)


def _stem(word: str) -> str:
    if word in ("grounding", "bearing", "shoring", "curling", "pulling", "retaining", "lighting", "spreading"):
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 5 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    if len(word) > 4 and re.search(r"(?:sh|ch|x|z|s)es$", word):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


_SYNONYM_MAP: dict[str, frozenset[str]] = {}
for _grp in _SYNONYM_GROUPS:
    _stems = frozenset(_stem(w) for w in _grp)
    for _w in _grp:
        _st = _stem(_w)
        _SYNONYM_MAP[_st] = _SYNONYM_MAP.get(_st, frozenset()) | (_stems - {_st})


def _tokenize(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w and w not in _STOPWORDS]


def format_specialist_catalog(specialist_tools: dict[str, list[dict[str, Any]]]) -> str:
    """Render the grouped specialist catalog with concise purpose tags for GENERAL_SYSTEM."""
    available = {
        t["function"]["name"]
        for tools in specialist_tools.values()
        for t in tools
    }
    lines: list[str] = []
    covered: set[str] = set()
    for heading, entries in CATALOG_GROUPS:
        shown = [f"{name} ({blurb})" for name, blurb in entries if name in available]
        if shown:
            lines.append(f"- {heading}: " + "; ".join(shown))
            covered.update(name for name, _ in entries if name in available)
    # Fallback for any newly added specialist tool not yet listed in CATALOG_GROUPS.
    extras = sorted(available - covered)
    if extras:
        lines.append("- Other specialist: " + "; ".join(extras))
    return "\n".join(lines)


def rank_tools_scored(query: str, tools: dict[str, str], limit: int = 8) -> list[tuple[str, float]]:
    """Score tools by whole-word, stem and domain-synonym matches (no substring collisions)."""
    q_clean = query.strip().lower()
    if not q_clean:
        return []
    q_tokens = _tokenize(q_clean)
    if not q_tokens:
        return []
    q_unique = list(dict.fromkeys(q_tokens))
    q_stems = [(tok, _stem(tok)) for tok in q_unique]

    scored: list[tuple[str, float]] = []
    min_threshold = 1.5 if len(q_stems) == 1 else 2.0

    for name, desc in tools.items():
        name_lower = name.lower()
        name_tokens = set(_tokenize(name_lower))
        name_stems = {_stem(w) for w in name_tokens}
        blurb = CATALOG_BLURBS.get(name) or _COMMON_SEARCH_BLURBS.get(name, "")
        blurb_tokens = set(_tokenize(blurb))
        blurb_stems = {_stem(w) for w in blurb_tokens}
        positive_desc = _NEGATION_RE.sub("", desc)
        desc_tokens = set(_tokenize(positive_desc))
        desc_stems = {_stem(w) for w in desc_tokens}

        pts = 100.0 if q_clean == name_lower else 0.0
        matched_terms = 0
        for tok, st in q_stems:
            term_pts = 0.0
            if tok in name_tokens:
                term_pts = max(term_pts, 6.0)
            elif st in name_stems:
                term_pts = max(term_pts, 4.5)
            if tok in blurb_tokens:
                term_pts += 3.5
            elif st in blurb_stems:
                term_pts += 2.5
            elif tok in desc_tokens:
                term_pts += 2.0
            elif st in desc_stems:
                term_pts += 1.4
            if term_pts == 0.0:
                syns = _SYNONYM_MAP.get(st, frozenset())
                if syns & name_stems:
                    term_pts = max(term_pts, 2.0)
                if syns & (blurb_stems | desc_stems):
                    term_pts += 1.0
            if term_pts > 0.0:
                matched_terms += 1
                pts += term_pts

        if matched_terms > 0:
            pts += (matched_terms / len(q_stems)) * 3.0
        if pts >= min_threshold:
            scored.append((name, round(pts, 3)))

    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:limit]
