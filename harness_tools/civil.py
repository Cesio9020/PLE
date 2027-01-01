"""Tool schemas and dispatch for civil."""

from __future__ import annotations

import asyncio
import json
import posixpath
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError
from harness_tools.definition import tool
from engineering.civil.earthworks.earthwork_checks import (
    calculate_fill_compaction_acceptance,
)
from engineering.civil.geotechnical.geotechnical_checks import (
    calculate_footing_settlement_review,
    calculate_primary_consolidation,
)

TOOLS = [
    tool(
        "review_footing_stress",
        "Superpose caller-supplied uniform net pressures on axis-aligned rectangular footings "
        "at selected points below a common base using a homogeneous elastic Boussinesq model. "
        "Missing scheduled footings, geometry or pressures leave complete totals unavailable; known contributions "
        "and their subtotal remain explicit, with no subtotal if none are calculable. "
        "other loads and source applicability "
        "are not verified. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to footing stress YAML."},
        output_path={"type": "string", "description": "Path for partial stress report JSON."},
    ),
    tool(
        "review_staged_consolidation",
        "Estimate conditional linear 1-D consolidation at requested dates from explicit "
        "dated stress and ultimate-settlement increments, constant cv and drainage assumptions. "
        "Incomplete histories or stage inputs retain calculable stage responses and subtotals "
        "but no complete-history estimate; missing inputs include their paths, null/omitted state, "
        "and dependent result. "
        "It does not derive actual "
        "construction loads or validate nonlinear behavior. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to staged consolidation YAML."},
        output_path={"type": "string", "description": "Path for partial time review JSON."},
    ),
    tool(
        "review_layered_settlement",
        "Screen caller-supplied rectangular footing loads and layered elastic moduli using a 2:1 stress "
        "distribution, optionally including an aggregate-pier upper zone, and compare selected adjacent "
        "settlements. Missing comparison limits do not block settlement, distortion or pier calculations. "
        "A missing footing load does not block other footings; load-dependent results for it remain unavailable. "
        "Incomplete soil profiles retain known settlement lower bounds; they cannot pass. "
        "Not a complete foundation design. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to layered settlement YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_wall_footing_stability",
        "Screen caller-supplied wall-footing sliding, uplift and eccentricity load cases; "
        "reports missing cases or numerical inputs with their path, omitted/null state and dependent result; "
        "independent checks continue and known resistance subtotals remain distinct from complete resistance. "
        "Does not derive loads or soil resistance or establish foundation safety. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to stability-review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_spillway",
        "Screen caller-supplied spillway stage, freeboard and conditional broad-crested weir capacity; "
        "missing values are flagged while independent calculations continue. "
        "A flow comparison requires an evidenced spillway_discharge basis; missing or partial basis "
        "inputs are reported without blocking capacity. Basin inflow and unknown are not compared. "
        "The caller must verify stage and flow "
        "represent the same event. Does not route floods, check apron or downstream flow, or approve a design. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to spillway review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_excavation_support",
        "Screen caller-supplied excavation toe geometry and conditional anchor load/bond arithmetic. "
        "Reports missing inputs with path, omitted/null state and dependent result; flags penetration below the "
        "assumed soil layer; "
        "preserves independent load/capacity calculations. Optionally compares undrained strength with "
        "a comparable source range and screens a uniform clay toe moment as a separate model. "
        "Does not solve wall equilibrium or approve "
        "excavation. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to support-review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_excavation_uplift",
        "Compare a uniform soil-plug resistance with specified confined groundwater heads "
        "and a supplied factor of safety. Missing global inputs are reported while independent "
        "scenario pressures remain calculable using structured missing-input records. Reports the "
        "calculated head limit and unknown scenarios. "
        "Does not check seepage, shoring or authorize excavation; see engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to excavation uplift review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "check_clay_settlement",
        "Calculate 1-D primary consolidation settlement for layered clay from verified project inputs. "
        "Reads YAML with layers (each requiring id, thickness_m, compression_method 'piecewise' or "
        "'project_virgin_after_preconsolidation', initial_void_ratio, Cc/Cr, initial/preconsolidation "
        "stresses, stress_increase_kpa, evidence, and per-field numeric_provenance checked within 0.1% "
        "unit-conversion tolerance). Missing settlement_limit_mm or provenance leaves only the limit "
        "comparison unassessed. Always partial; does not derive stress increases or prove total-settlement "
        "compliance. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={
            "type": "string",
            "description": "Task-container path to verified settlement YAML.",
        },
        output_path={
            "type": "string",
            "description": "Task-container path for the JSON report.",
        },
    ),
    tool(
        "check_footing_settlement_review",
        "Compare supplied immediate and calculated primary consolidation settlement across multiple "
        "footings, adjacent pairs, and dated monitoring readings against schedule lists and criteria. "
        "Requires footing-specific stress_scope, compression_method, and numeric_provenance (checked "
        "within 0.1% unit conversion; supports negative_downward sign convention with evidence). "
        "Missing limits, schedules, or calculations remain incomplete/unassessed rather than zero. "
        "Optional required_monitoring_mappings, staged_load_history, and same-date monitoring_comparisons "
        "are recorded without predicting stabilization or staged timing. Never clears a foundation. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={
            "type": "string",
            "description": "Task-container path to verified footing-review YAML.",
        },
        output_path={
            "type": "string",
            "description": "Task-container path for the JSON report.",
        },
    ),
    tool(
        "check_fill_compaction_acceptance",
        "Compare supplied slab-on-grade fill compaction records (field dry density, moisture, Proctor "
        "reference, material source, and lift test frequency) against explicit project earthwork criteria. "
        "Checks relative compaction, explicit or optimum-offset moisture bounds, density-unit matching, "
        "material-source and test/Proctor method compatibility (with optional reassessment_evidence), "
        "per-lift testing frequency by distinct scheduled location, and missing/unexpected tests and lots. "
        "Withholds moisture checks when material source is missing or mismatched; never infers criteria "
        "or approves materials. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={
            "type": "string",
            "description": "Task-container path to verified compaction YAML.",
        },
        output_path={
            "type": "string",
            "description": "Task-container path for the JSON review report.",
        },
    ),
    tool(
        "check_mat_foundation",
        "Check a rigid rectangular mat or equipment pad foundation for biaxial soil bearing "
        "(including 2-D cracked-base partial-contact equilibrium), groundwater buoyancy uplift, overturning "
        "and sliding factors of safety, foundation-to-equipment mass ratio, and vertical/rocking natural "
        "frequencies against operating RPM/Hz resonance bands. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to mat foundation YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_drilled_pier_lateral",
        "Check drilled shaft / pole / caisson lateral embedment per IBC §1807.3.2 (nonconstrained and "
        "constrained ground surface), Broms (1964) ultimate lateral capacity and maximum bending moment, "
        "and/or FHWA GEC-10 axial compression (alpha/beta skin friction + end bearing) and uplift capacity. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to drilled pier YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "solve_pipe_network_hydraulics",
        "Solve steady-state looped or branched pipe-network hydraulics (Hazen-Williams or Darcy-Weisbach, "
        "with optional pump curves, check valves and fluid SG) for node HGL, residual pressures, pipe flows "
        "and velocities, plus optional N-1 single-pipe break sweep. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to pipe network YAML."},
        output_path={"type": "string", "description": "Path for JSON hydraulic report."},
    ),
    tool(
        "analyze_stormwater_and_hydraulics",
        "Analyze Rational/SCS-CN stormwater runoff (with optional TR-55/Kirpich Tc and IDF curve), "
        "Modified Puls level-pool detention pond routing with multi-stage outlets and thermal mixing, "
        "Manning open-channel/swale or circular gravity sewer normal depth and riprap D50, and FHWA HDS-5 "
        "circular or box culvert headwater. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to stormwater / channel / culvert YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_containment_and_dewatering",
        "Check SPCC (40 CFR 112) secondary oil/glycol containment volumes, freeboard and API 421 oil-water "
        "separators, Dupuit-Thiem / Sichardt excavation dewatering inflow, drawdown/settlement and "
        "sedimentation-tank Stokes settling, and/or underground detention vault buoyancy/flotation FS. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to containment / dewatering / buoyancy YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_earthwork_grading",
        "Compute site mass-grading earthwork cut/fill balance across zones, elevation grids or cross-sections "
        "with shrinkage/swell haul-off conversion, optional balanced-FFE elevation shift solver, ramp/swale "
        "slope checks, and infinite-slope berm stability. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to earthwork grading YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_pavement_and_crane_bearing",
        "Check AASHTO 1993 rigid/flexible pavement sizing, CBR subgrade correlations and undercut screening, "
        "and/or crane outrigger-mat and crawler-track ground-bearing pressure, 2:1 buried utility surcharge, "
        "excavation exclusion setback and boom clearance. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to pavement / crane-pad YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_mse_wall",
        "Check FHWA GEC-11 / AASHTO Mechanically Stabilized Earth (MSE) retaining walls for external static "
        "and Mononobe-Okabe seismic stability (sliding, overturning, eccentricity, Meyerhof bearing) and "
        "internal geogrid/steel-strip rupture and pullout resistance. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to MSE retaining wall YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_geohazards_and_ground_movement",
        "Check Boulanger & Idriss (2014) CPT/SPT seismic liquefaction triggering, post-liquefaction settlement "
        "and Zhang (2004) LDI lateral spreading, expansive-clay swell heave, slab-on-grade curling, Stefan "
        "frost penetration/insulation, and spatial geophysical anomaly zoning with GeoJSON export. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to geohazards / ground movement YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_route_clearance_and_crossing",
        "Check heavy-haul and fire-apparatus swept-path turning envelopes, parabolic vertical-curve breakover "
        "clearances, overhead-line sag, grade/hose-reach limits, box-culvert multi-axle live-load moments, "
        "and/or AREMA Cooper E80 / AASHTO buried casing Spangler deflection, buckling and Barlow hoop stress. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to vehicle route / buried crossing YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_process_hazard_setbacks",
        "Check API 521 / SFPE point-source thermal radiation heat-flux standoffs and Hopkinson-Cranz / "
        "UFC 3-340-02 TNT-equivalent blast side-on overpressure standoffs for energy, gas-turbine, BESS "
        "and fuel yard site layouts. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to thermal radiation / blast setback YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    read_bytes = getattr(self, "read_bytes", self.session.read_file)
    if "input_path" in args and "output_path" in args:
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
    if name in ("review_footing_stress", "review_staged_consolidation", "review_layered_settlement", "review_wall_footing_stability", "review_spillway"):
      from engineering.civil.geotechnical.footing_stress import review_footing_stress
      from engineering.civil.geotechnical.staged_consolidation import review_staged_consolidation
      from engineering.civil.geotechnical.layered_settlement import review_layered_settlement
      from engineering.civil.geotechnical.wall_footing_stability import review_wall_footing_stability
      from engineering.civil.spillway_review import review_spillway

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      checks = {"review_footing_stress": review_footing_stress,
                "review_staged_consolidation": review_staged_consolidation,
                "review_layered_settlement": review_layered_settlement,
                "review_wall_footing_stability": review_wall_footing_stability,
                "review_spillway": review_spillway}
      report = await asyncio.to_thread(checks[name], yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: {report['status']}\n"
                  "Partial review; inputs and full design require independent verification.\n" + contents)
    if name == "review_excavation_support":
      from engineering.civil.geotechnical.excavation_support import review_excavation_support

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(review_excavation_support, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Partial review; supplied evidence and full design require independent verification.\n" + contents)
    if name == "review_excavation_uplift":
      from engineering.civil.geotechnical.excavation_uplift import review_excavation_uplift

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(review_excavation_uplift, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Partial plug-uplift screen; not an excavation authorization.\n" + contents)
    if name == "check_fill_compaction_acceptance":
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = await asyncio.to_thread(calculate_fill_compaction_acceptance, data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n"
          f"Criteria outcome: {report['criteria_outcome']}\n"
          f"{contents}"
      )
    if name == "check_clay_settlement":
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = await asyncio.to_thread(calculate_primary_consolidation, data)
      self.settlement_input_failures = 0
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          f"Primary consolidation: "
          f"{report['primary_consolidation_settlement_mm']:.3f} mm\n"
          "Primary component vs total limit: "
          f"{report['primary_component_vs_total_limit']}\n"
          f"{contents}"
      )
    if name == "check_footing_settlement_review":
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = await asyncio.to_thread(calculate_footing_settlement_review, data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n"
          f"Missing input items: {len(report['missing_inputs'])}\n"
          f"{contents}"
      )
    if name in (
        "check_mat_foundation",
        "check_drilled_pier_lateral",
        "solve_pipe_network_hydraulics",
        "analyze_stormwater_and_hydraulics",
        "check_containment_and_dewatering",
        "calculate_earthwork_grading",
        "check_pavement_and_crane_bearing",
        "check_mse_wall",
        "check_geohazards_and_ground_movement",
        "check_route_clearance_and_crossing",
        "check_process_hazard_setbacks",
    ):
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      if name == "check_mat_foundation":
        from engineering.civil.geotechnical.mat_foundation import check_mat_foundation as calculate
      elif name == "check_drilled_pier_lateral":
        from engineering.civil.geotechnical.drilled_pier import check_drilled_pier_lateral as calculate
      elif name == "solve_pipe_network_hydraulics":
        from engineering.civil.hydraulics.pipe_network import solve_pipe_network_hydraulics as calculate
      elif name == "analyze_stormwater_and_hydraulics":
        from engineering.civil.hydraulics.stormwater_channel import analyze_stormwater_and_hydraulics as calculate
      elif name == "check_containment_and_dewatering":
        from engineering.civil.hydraulics.containment_dewatering import check_containment_and_dewatering as calculate
      elif name == "calculate_earthwork_grading":
        from engineering.civil.earthworks.grading_balance import calculate_earthwork_grading as calculate
      elif name == "check_pavement_and_crane_bearing":
        from engineering.civil.geotechnical.pavement_crane import check_pavement_and_crane_bearing as calculate
      elif name == "check_mse_wall":
        from engineering.civil.geotechnical.mse_wall import check_mse_wall as calculate
      elif name == "check_geohazards_and_ground_movement":
        from engineering.civil.geotechnical.geohazards import check_geohazards_and_ground_movement as calculate
      elif name == "check_route_clearance_and_crossing":
        from engineering.civil.site_transport.route_crossing import check_route_clearance_and_crossing as calculate
      else:
        from engineering.civil.hydraulics.hazard_setbacks import check_process_hazard_setbacks as calculate
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{contents}"
      )
    raise ValueError(f"unregistered civil tool: {name}")
