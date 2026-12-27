"""Tool schemas and dispatch for civil."""

from __future__ import annotations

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
from engineering.civil.site_layout.site_ifc import create_site_ifc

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
        "review_estimate",
        "Reconcile caller-transcribed estimate rows, quantities and selected schedule prices, "
        "including carried Actual/unmatched amounts and an optional bond calculation. "
        "Unpriced rows leave the complete subtotal and bond unresolved; the separate known-amounts "
        "subtotal excludes them. Missing bond inputs leave independent subtotals and unrounded values available. "
        "Does not inspect plans, find missing items or verify prices. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to estimate reconciliation YAML."},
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
        "review_frontage_trees",
        "Reconcile supplied frontage lengths and tree counts using an explicitly chosen ratio "
        "and rounding method; optionally compare each segment independently with comparison_scope "
        "per_segment and estimate irrigation. Missing irrigation rate or baseline is reported while "
        "independent amounts remain available. Partial frontage-length and tree-count subtotals "
        "do not replace complete inventory totals or comparisons. "
        "Does not verify actual planting, spacing, water supply or approval. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to frontage-review YAML."},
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
        "generate_frame_schedule",
        "Generate a candidate frame programme from issued CSVs and caller-supplied "
        "scaffold widths, reshoring choices and evidenced additional role dependencies. Writes a JSON report containing "
        "programme and occupancy CSV text and temporary works with proposed reshore dates. "
        "Greedy and partial; not construction approval. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-selection YAML."},
        output_path={"type": "string", "description": "Path for candidate JSON report."},
    ),
    tool(
        "check_frame_temporary",
        "Compare selected proposed frame shoring, scaffold, bracing and crane "
        "values with explicitly selected project schedules, parameters and "
        "catalogues. Missing geometry, storey or slab rows leave only the affected zone inconclusive; "
        "other zones are still checked. Partial only, not a design or safety approval. "
        "See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-selection YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_frame_programme",
        "Review a proposed concrete frame programme against explicitly selected "
        "activity, zone, mix and parameter CSVs and temporary-works JSON. Checks "
        "activity coverage, logic, strike ages and selected daily resource limits. "
        "Supply activity_codes when the project names its activity types differently. "
        "A missing mix row makes only that zone's age checks and an otherwise-on-time "
        "completion comparison inconclusive; independent resource checks remain available. "
        "Does not approve construction or temporary works. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-selection YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_site_ifc",
        "Parse and tessellate an IFC4 file and compare selected geometry, "
        "properties, storeys and network data with a supplied site layout. "
        "Does not verify site feasibility. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to YAML with layout and ifc_path."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_site_design",
        "Check supplied phased site layout for selected road and MV connections, "
        "hazard separations, retention area, cost caps and sampled visual sightlines. "
        "Does not read IFC or establish overall feasibility. See engineering/civil/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to site design review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_site_layout",
        "Check supplied rectangular site-layout inputs against explicit parcel "
        "setbacks, wetland buffers, point-source noise, phase inventories and "
        "cross-phase MV footprint conflicts. Read engineering/civil/README.md. "
        "Does not read IFC or establish overall feasibility.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to site review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "create_site_ifc",
        "Create an IFC4 site with supplied rectangular building solids, storeys, "
        "and network JSON, with the property names the project requires. Read engineering/civil/README.md for the input "
        "schema and limitations. Does not verify site feasibility.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to site layout YAML."},
        output_path={"type": "string", "description": "Path for the IFC4 file."},
    ),
    tool(
        "check_clay_settlement",
        "Calculate only 1-D primary consolidation settlement for layered clay. "
        "A missing settlement limit, evidence, or numeric provenance leaves the "
        "comparison unassessed but does not block the settlement arithmetic. Read YAML with "
        "a "
        "non-empty layers list. Each layer requires id, thickness_m, "
        "compression_method, compression_method_evidence, "
        "initial_void_ratio, compression_index, recompression_index, "
        "initial_effective_stress_kpa, preconsolidation_stress_kpa, "
        "stress_increase_kpa, evidence, and numeric_provenance. The "
        "numeric_provenance mapping must contain one record for each numeric "
        "field in its object. Each record requires source_file, locator, "
        "reported_value, reported_unit, used_value, used_unit, and conversion. "
        "For unchanged units, reported_value and used_value must match and "
        "conversion must be 'none'; for converted values, record the "
        "conversion. Supported length, pressure, and dimensionless units are "
        "checked numerically with a 0.1% relative tolerance; unsupported or "
        "incompatible units are rejected. The checker verifies that "
        "used_value matches the calculation input but does not open the cited "
        "source file or parse the conversion note. compression_method must be "
        "'piecewise' or 'project_virgin_after_preconsolidation'; select the "
        "method from the cited project basis. The latter uses Cc from initial "
        "stress when final stress exceeds preconsolidation stress. Stress "
        "increases must be verified from project analysis; this tool does not "
        "derive them. Writes a JSON report whose status is always partial; "
        "the primary component comparison is not a total-settlement pass.",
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
        "Compare supplied immediate and primary settlement components for "
        "multiple footings, supplied adjacent pairs, and monitoring readings. "
        "A footing-specific stress_scope is required to calculate that footing's settlement; "
        "an omitted scope or a separately scoped point leaves it incomplete. "
        "Total and differential limits and their evidence are optional; missing criteria or provenance for a "
        "supplied criterion leave dependent comparisons unassessed but do not block independent calculations. "
        "Read YAML requiring footing_schedule_evidence, required_footing_ids, "
        "adjacency_schedule_evidence, required_adjacent_pairs, "
        "footings, "
        "adjacent_pairs, monitoring_schedule_evidence, "
        "required_monitoring_point_ids, and monitoring_points. "
        "When supplied, numeric_provenance maps each top-level numeric criterion to a "
        "provenance record. Footing immediate settlement values, pair "
        "spacings, every monitoring reading, and each layer numeric field "
        "also require numeric_provenance. Each record requires source_file, "
        "locator, reported_value, reported_unit, used_value, used_unit, and "
        "conversion. Supported length, pressure, and dimensionless units are "
        "checked numerically with a 0.1% relative tolerance; unsupported or "
        "incompatible units are rejected. The checker verifies that "
        "used_value matches the calculation input but does not open the cited "
        "source file or parse the conversion note. "
        "required_adjacent_pairs contains footing_a/footing_b pairs from the "
        "cited adjacency schedule. The required monitoring IDs come from the "
        "cited monitoring schedule; missing or unexpected entries make the "
        "report incomplete. Each footing requires id and "
        "evidence; layers and immediate_settlement_mm with its evidence are "
        "needed to compute its total. Combine immediate and primary values "
        "only when they are distinct components on compatible footing and "
        "load bases. Optionally add each footing's stress_scope with kind "
        "'footing' and matching footing_id, or kind 'point' and location, "
        "plus evidence, load_basis and load_basis_evidence. A stress scoped to "
        "a separate point is not applied to that footing; an omitted scope is "
        "unchecked. Scope and load-basis evidence are not independently verified. "
        "Each layer uses the same explicit "
        "compression_method and evidence fields as check_clay_settlement. "
        "Pairs require footing_a, footing_b, spacing_m, and evidence. "
        "Monitoring points require id, footing_id, evidence, and dated "
        "readings with date in YYYY-MM-DD format and positive-downward "
        "cumulative_downward_settlement_mm. For a negative-downward source, "
        "each reading must provide reported_sign_convention: negative_downward "
        "and sign_convention_evidence, preserve the signed source value in "
        "numeric_provenance and describe the sign and unit conversion. "
        "Positive source values under that convention are rejected as uplift. "
        "Optional required_monitoring_mappings entries contain point_id, "
        "footing_id and evidence; mismatches and missing entries are flagged. "
        "Optionally provide staged_load_history with availability "
        "'qualitative_only', 'dated_quantitative' or 'unknown' and evidence. "
        "The tool records this declaration but does not calculate staged or "
        "time-dependent settlement. "
        "Optional monitoring_comparisons "
        "select point_a, point_b, date, pair_evidence, and "
        "common_baseline_evidence; they report same-date observed differences "
        "only, not ultimate differential settlement or compliance. Cite and "
        "verify the point relationship and compatible baseline independently. "
        "Missing readings are not treated as zero. Missing calculations are reported "
        "as incomplete, never zero. Monitoring rates are not a stability "
        "judgment; this tool never clears the foundation.",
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
        "Compare supplied slab-on-grade fill compaction records with explicit "
        "project criteria. Read YAML requiring test_schedule_evidence, "
        "required_tests (each with id, lot_id, lift_id, and location; use an "
        "empty list if the independent schedule is unavailable), "
        "lot_schedule_evidence, required_lot_ids, lots, and tests. Each lot "
        "requires material_source and its evidence (use null if not established), "
        "reference_proctor_method and evidence, maximum_dry_density with "
        "density_unit and evidence, "
        "minimum_relative_compaction_percent and evidence, either explicit "
        "minimum_moisture_percent/maximum_moisture_percent or the Proctor "
        "optimum and below/above-optimum moisture offsets in percentage "
        "points, with evidence, plus "
        "allowed_field_test_methods and evidence, and a lifts list with "
        "id/area_sqft/evidence. Supply testing_frequency criteria from the "
        "specification when stated. Do not infer thresholds, moisture ranges, "
        "or frequency. Each test requires id, lot_id, lift_id, location, ISO "
        "date, field_test_method, reference_proctor_method, field_dry_density, "
        "density_unit, moisture_percent, and evidence; material_source may be "
        "included when established by a record. A test reported against a "
        "different Proctor method may include reassessment_evidence for a "
        "comparison using the independently substantiated lot reference; "
        "the report mismatch remains flagged and source and units must match. "
        "Moisture criteria are not assessed when material source is missing "
        "or mismatched. Density units must "
        "match the lot reference exactly; the tool does not convert density "
        "units. It calculates relative compaction as field dry density divided "
        "by the lot's maximum dry density, times 100. It checks recorded "
        "criteria, per-lift test frequency by distinct scheduled location, "
        "material-source compatibility, "
        "method compatibility, test lot/lift/location agreement, and "
        "missing/unexpected tests and lots. "
        "The report is not formal material acceptance or engineering approval.",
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
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    if name in ("review_footing_stress", "review_staged_consolidation", "review_layered_settlement", "review_wall_footing_stability", "review_estimate", "review_spillway"):
      from engineering.civil.geotechnical.footing_stress import review_footing_stress
      from engineering.civil.geotechnical.staged_consolidation import review_staged_consolidation
      from engineering.civil.geotechnical.layered_settlement import review_layered_settlement
      from engineering.civil.geotechnical.wall_footing_stability import review_wall_footing_stability
      from engineering.civil.estimate_review import review_estimate
      from engineering.civil.spillway_review import review_spillway

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      checks = {"review_footing_stress": review_footing_stress,
                "review_staged_consolidation": review_staged_consolidation,
                "review_layered_settlement": review_layered_settlement,
                "review_wall_footing_stability": review_wall_footing_stability,
                "review_estimate": review_estimate, "review_spillway": review_spillway}
      report = checks[name](yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: {report['status']}\n"
                  "Partial review; inputs and full design require independent verification.\n" + contents)
    if name in ("review_excavation_support", "review_frontage_trees"):
      from engineering.civil.geotechnical.excavation_support import review_excavation_support
      from engineering.civil.site_layout.frontage_trees import review_frontage_trees

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      check = review_excavation_support if name == "review_excavation_support" else review_frontage_trees
      report = check(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Partial review; supplied evidence and full design require independent verification.\n" + contents)
    if name == "review_excavation_uplift":
      from engineering.civil.geotechnical.excavation_uplift import review_excavation_uplift

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = review_excavation_uplift(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Partial plug-uplift screen; not an excavation authorization.\n" + contents)
    if name == "generate_frame_schedule":
      from engineering.civil.construction_planning.frame_schedule_generator import SOURCE_KEYS, generate_frame_schedule
      from engineering.common.validation import check_keys, mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      keys = SOURCE_KEYS | {"evidence", "additional_role_dependencies", "role_dependencies_evidence"}
      check_keys(data, keys, keys | {"activity_codes"}, "input")
      sources = {key: await self.session.read_file(text(data[key], key)) for key in sorted(SOURCE_KEYS)}
      report = generate_frame_schedule(data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return f"Wrote {size} bytes to {args['output_path']}\nCandidate is not construction approval."
    if name == "check_frame_temporary":
      from engineering.civil.construction_planning.frame_temporary import CONFIG_KEYS, SOURCE_KEYS, check_frame_temporary
      from engineering.common.validation import check_keys, mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      check_keys(data, CONFIG_KEYS, CONFIG_KEYS, "input")
      sources = {
          key: await self.session.read_file(text(data[key], key))
          for key in sorted(SOURCE_KEYS)
      }
      report = check_frame_temporary(data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "check_frame_programme":
      from engineering.civil.construction_planning.frame_programme import SOURCE_KEYS, check_frame_programme
      from engineering.common.validation import check_keys, mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      check_keys(data, SOURCE_KEYS | {"evidence"}, SOURCE_KEYS | {"evidence", "activity_codes"}, "input")
      sources = {
          key: await self.session.read_file(text(data[key], key))
          for key in sorted(SOURCE_KEYS)
      }
      report = check_frame_programme(data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "check_site_ifc":
      from engineering.civil.site_layout.site_ifc_review import check_site_ifc
      from engineering.common.validation import check_keys, mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      check_keys(data, {"layout", "ifc_path"}, {"layout", "ifc_path"}, "input")
      ifc_path = text(data["ifc_path"], "ifc_path")
      report = check_site_ifc(data["layout"], await self.session.read_file(ifc_path))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}; comparison: {report['comparison']}\n{contents}")
    if name == "check_site_design":
      from engineering.civil.site_layout.site_design import check_site_design

      raw = await self.session.read_file(args["input_path"])
      report = check_site_design(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "check_site_layout":
      from engineering.civil.site_layout.site_review import check_site_layout

      raw = await self.session.read_file(args["input_path"])
      report = check_site_layout(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "create_site_ifc":
      raw = await self.session.read_file(args["input_path"])
      contents = create_site_ifc(yaml.safe_load(raw.decode("utf-8")))
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "IFC generated from supplied inputs; site feasibility and compliance are not checked."
      )
    if name == "check_fill_compaction_acceptance":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = calculate_fill_compaction_acceptance(data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n"
          f"Criteria outcome: {report['criteria_outcome']}\n"
          f"{contents}"
      )
    if name == "check_clay_settlement":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = calculate_primary_consolidation(data)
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
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = calculate_footing_settlement_review(data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n"
          f"Missing input items: {len(report['missing_inputs'])}\n"
          f"{contents}"
      )
    raise ValueError(f"unregistered civil tool: {name}")
