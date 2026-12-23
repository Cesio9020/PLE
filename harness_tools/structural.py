"""Tool schemas and dispatch for structural."""

from __future__ import annotations

import json
import posixpath
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError, mapping, text
from harness_tools.definition import tool
from engineering.structural.steel_beams.beam_checks import (
    beam_from_mapping,
    check_beam,
    report_json,
)

TOOLS = [
    tool(
        "solve_roof_shear_model",
        "Solve explicit rectangular pure-shear panels, axial bars and springs under wind or seismic "
        "load cases, with optional sourced absolute or two-support-line displacement limits and load-work bounds. "
        "Explicit bonded panel-edge compatibility for framing nodes is supported. "
        "Partial only, not a design; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to roof shear-model YAML."},
        output_path={"type": "string", "description": "Path for partial JSON response."},
    ),
    tool(
        "review_roof_member_forces",
        "Compare selected roof-model bar forces with caller-supplied member and splice capacities "
        "using explicit per-case factors. Missing selected bars withhold complete demand and passing results; "
        "known lower-bound exceedances remain visible. Missing factors or evidence withhold "
        "affected comparisons; "
        "flags model load-path or opening warnings; "
        "not a complete design. See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to member-review YAML with model_path."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "screen_roof_deck",
        "Compare deck candidates under uniform gravity and uplift using supplied, evidenced "
        "properties, coefficients and attachment criteria; optional candidate-specific shear demand. "
        "Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to roof-deck candidate YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "screen_roof_erection",
        "Screen one panel under supplied equal-uniform erection loading, deflection and bearing criteria. "
        "Missing inputs and mismatched span conditions are flagged; independently calculable deflection "
        "is conditional. Not a complete erection design. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to roof erection-screen YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_roof_deck_zones",
        "Read roof zone rows from XLSX or a ZIP using a caller-supplied workbook contract and "
        "attachment criteria. Opening-edge zones and roof bounds require caller verification. "
        "Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to zone review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "screen_roof_snow",
        "Screen IFC roof cells against supplied rectangular obstruction and parapet drifts "
        "using caller-supplied, evidenced drift coefficients. Missing inputs are flagged; unevaluated faces make "
        "the governing envelope incomplete, with evaluated-band bounds available. "
        "Partial only, not a deck design; "
        "see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to roof snow-screen YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "calculate_roof_snow_drift",
        "Calculate one face's snow-drift surcharge using caller-supplied evidenced coefficients "
        "and supplied inputs. Missing geometry, snow inputs or formula coefficients are flagged. "
        "Not a complete snow-load or deck design; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to snow-drift YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_roof_cells",
        "Screen rectangular roof cells against projected openings in a selected IFC slab; "
        "conservatively exclude opening contact and flag partial perimeter cells. "
        "Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to roof-cell review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "screen_seismic_envelopes",
        "Compare supplied flexible, rigid and semi-rigid demand magnitudes with supplied capacities "
        "case by case; missing basis, cases' evidence, models and capacities are flagged without blocking independent results. "
        "Does not generate or verify models, cases or capacities; not design approval. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to seismic envelope YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "analyze_jointed_wall_segment",
        "Calculate partial linear stiffness and unit-force responses of solid, jointed precast "
        "wall panels tied to a common roof displacement. Missing inputs retain conditional panel properties "
        "but withhold unit responses. No design approval or capacity checks; "
        "see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to jointed-wall YAML."},
        output_path={"type": "string", "description": "Path for partial JSON response."},
    ),
    tool(
        "calculate_one_story_seismic_loads",
        "Calculate partial one-story seismic weight, base shear and diaphragm force terms "
        "from supplied weights and a final response coefficient, flagging missing inputs or weight roles. Does not select a final "
        "diaphragm force or establish code compliance; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to seismic load YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "screen_panel_connection_batch",
        "Screen supplied panels from explicitly mapped, coincident diaphragm spring reactions. "
        "Optionally compare supplied weld-detail notation. Inputs and report compatibility require review; "
        "see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to panel batch YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "create_panel_connection_review_workbook",
        "Export an unapproved panel-connection review workbook, optionally including weld-detail notation. "
        "Not a complete task schedule or design; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to panel batch YAML."},
        output_path={"type": "string", "description": "Path for partial XLSX review."},
    ),
    tool(
        "check_panel_connections",
        "Screen supplied panel shears, embed locations, base connection and stability against supplied ASD "
        "criteria, flagging missing loads, details, criteria and evidence. Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to panel connection YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "review_diaphragm_response",
        "Calculate partial wall line loads and support-relative drift from explicitly matched source reports. "
        "Mappings and engineering assumptions require review; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path for YAML response review input."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "create_diaphragm_response_workbook",
        "Export partial diaphragm response and unresolved station candidates to a review workbook. "
        "This is not a complete design or submission; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path for YAML response review input."},
        output_path={"type": "string", "description": "Path for partial review XLSX."},
    ),
    tool(
        "create_diaphragm_review_workbook",
        "Export selected diaphragm analysis results and station candidates to a partial review workbook. "
        "This is not a complete task schedule or design. See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to diaphragm extraction YAML."},
        output_path={"type": "string", "description": "Path for partial review XLSX."},
    ),
    tool(
        "summarize_diaphragm_results",
        "Extract selected wall reactions, station unit shears and chord-bar "
        "forces from a semi-rigid JSON report using caller-supplied mappings. "
        "Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to extraction YAML."},
        output_path={"type": "string", "description": "Path for JSON results."},
    ),
    tool(
        "run_diaphragm_mesh_study",
        "Run supplied diaphragm models at multiple mesh levels and compare one "
        "selected spring-group reaction. Partial only; physical equivalence and "
        "overall convergence must be independently verified.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to mesh-study YAML."},
        output_path={"type": "string", "description": "Path for JSON results."},
    ),
    tool(
        "compare_diaphragm_mesh_reactions",
        "Compare a selected signed spring-group reaction across coarse and "
        "fine semi-rigid reports using an explicitly selected denominator "
        "and tolerance. Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to comparison YAML."},
        output_path={"type": "string", "description": "Path for JSON results."},
    ),
    tool(
        "build_diaphragm_pier_springs",
        "Calculate candidate cantilever pier stiffnesses and nearest mesh nodes "
        "from supplied panels and openings. Partial only; ambiguous node ties "
        "require explicit choices. See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-backed pier YAML."},
        output_path={"type": "string", "description": "Path for JSON results."},
    ),
    tool(
        "mesh_ifc_diaphragm",
        "Extract a selected flat IFC slab footprint and create square diaphragm "
        "mesh cells by centre inclusion. Reads a YAML source selection; partial "
        "only, not a complete structural model. See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-selection YAML."},
        output_path={"type": "string", "description": "Path for JSON results."},
    ),
    tool(
        "generate_wind_nodal_loads",
        "Compute patch pressures, roof reactions and consistent mesh nodal wind "
        "loads from an explicit YAML model and coefficient CSV. Supports optional "
        "eccentric torsion; partial only, not a complete wind design. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-backed wind YAML."},
        output_path={"type": "string", "description": "Path for JSON results."},
    ),
    tool(
        "solve_semirigid_diaphragm",
        "Analyze explicit square-mesh diaphragm cells, axial bars, springs "
        "and nodal load cases with a linear membrane model. Writes partial "
        "JSON; does not build the model or establish design compliance. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to evidence-backed model YAML."},
        output_path={"type": "string", "description": "Path for JSON results."},
    ),
    tool(
        "check_flexible_diaphragm",
        "Calculate statically determinate shears and allocated wall forces for "
        "one simply supported flexible diaphragm strip under explicitly supplied "
        "load cases. Reads YAML and writes a partial JSON report; does not "
        "derive wind pressures or verify the structural design. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to evidence-backed diaphragm YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_steel_beam",
        "Read a YAML beam definition from the task container, run the offline "
        "limited-scope steel beam checker, and write its JSON report back to "
        "the task container. Use only verified inputs; this is not design "
        "approval.",
        ["input_path", "output_path"],
        input_path={
            "type": "string",
            "description": "Task-container path to verified beam input YAML.",
        },
        output_path={
            "type": "string",
            "description": "Task-container path for the JSON report.",
        },
    ),
    tool(
        "screen_eccentric_steel_bolt_group",
        "Screen elastic in-plane forces on a supplied steel bolt layout with shear and centroidal moment. "
        "Flags missing loads, bolt capacities and scoped evidence; supplied assumptions are not verified; "
        "see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to eccentric bolt-group YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "screen_steel_bolt_group",
        "Screen concentric in-plane shear in an equally loaded steel bolt group against a supplied per-bolt "
        "capacity, flagging missing loads, count, capacity or scoped evidence. Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to bolt-group YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_asce716_equipment_seismic",
        "Calculate the ASCE 7-16 equivalent-static horizontal component force and available force bounds, "
        "flagging missing inputs. "
        "Applicability, hazard, load combinations and anchorage require independent review.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to ASCE 7-16 seismic equipment YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_equipment_seismic",
        "Calculate horizontal equipment forces from supplied final seismic coefficients and weight, flagging missing inputs; "
        "no code factors or hazards are selected. See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to seismic equipment YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "review_structural_source_claims",
        "Compare manually transcribed numeric source claims and flag missing or differing values. "
        "This does not verify sources or choose governing revisions.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-claim YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "assess_connection_readiness",
        "Inventory supplied, incomplete and missing steel or concrete connection evidence. "
        "Read engineering/structural/README.md; this does not verify evidence or assess design adequacy.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to connection evidence YAML."},
        output_path={"type": "string", "description": "Path for partial JSON inventory."},
    ),
    tool(
        "screen_anchor_demands",
        "Compare supplied coincident individual anchor tension and shear demands "
        "against supplied independent limits. Missing demand inventories, capacities and scoped evidence are flagged. "
        "Read engineering/structural/README.md; "
        "interaction and group failures are not checked and this is not anchor design.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to anchor screening YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_equipment_wind",
        "Calculate equipment wind forces and moments from supplied velocity pressure "
        "parameters, coefficients, areas, directions and application points. Missing reference, velocity or component "
        "inputs are flagged without blocking independent results. Read "
        "engineering/structural/README.md for scope and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to equipment wind YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "screen_roof_beam",
        "Screen a simply supported beam's vertical load combinations and support reactions "
        "against caller-supplied capacities. Missing factors, capacities or evidence are flagged; "
        "incomplete combinations are not checked. "
        "Read engineering/structural/README.md for "
        "scope and limitations; no wind/seismic load generation or connection design.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to roof beam screening YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    if name == "review_roof_member_forces":
      from engineering.structural.diaphragms.roof_member_review import review_roof_member_forces

      output = posixpath.normpath(self.path(args["output_path"]))
      if output == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      model_path = text(data.get("model_path"), "model_path")
      if output == posixpath.normpath(self.path(model_path)):
        raise InputError("output_path must differ from model_path")
      model = json.loads((await self.session.read_file(model_path)).decode("utf-8"))
      report = review_roof_member_forces(data, model)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: partial\n{contents}")
    if name == "solve_roof_shear_model":
      from engineering.structural.diaphragms.roof_shear_model import solve_roof_shear_model

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = solve_roof_shear_model(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; inspect regularization, geometry and load-path limitations.\n")
    if name == "review_roof_deck_zones":
      from engineering.structural.diaphragms.roof_deck_screen import review_roof_deck_zones

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source_path = text(data.get("source_path"), "source_path")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(args["input_path"])), posixpath.normpath(self.path(source_path))
      }:
        raise InputError("output_path must differ from input_path and source_path")
      source = await self.session.read_file(self.path(source_path))
      report = review_roof_deck_zones(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      issue_rows = sum(bool(row["issues"]) for row in report["rows"])
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; {issue_rows} rows need review; "
                  f"{len(report['unknown_opening_edge_zone_ids'])} unknown opening-edge zone IDs.\n{contents}")
    if name == "screen_roof_erection":
      from engineering.structural.diaphragms.roof_erection import screen_roof_erection

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = screen_roof_erection(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; {len(report['missing_inputs'])} missing inputs. "
                  f"Inspect each check and its limitations.\n{contents}")
    if name == "screen_roof_deck":
      from engineering.structural.diaphragms.roof_deck_screen import screen_roof_deck

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = screen_roof_deck(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; diaphragm demand and other limitations require review.\n"
                  + contents)
    if name == "screen_roof_snow":
      from engineering.structural.snow.roof_envelope import screen_roof_snow

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      roof_cells = mapping(data.get("roof_cells"), "roof_cells")
      source_path = text(roof_cells.get("ifc_path"), "roof_cells.ifc_path")
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(args["input_path"])),
                    posixpath.normpath(self.path(source_path))}:
        raise InputError("output_path must differ from the input and IFC paths")
      source = await self.session.read_file(source_path)
      report = screen_roof_snow(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; {len(report['unevaluated_faces'])} faces not evaluated.\n")
    if name == "calculate_roof_snow_drift":
      from engineering.structural.snow.roof_drift import calculate_roof_snow_drift

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = calculate_roof_snow_drift(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; calculation: {report['calculation']}.\n" + contents)
    if name == "review_roof_cells":
      from engineering.structural.diaphragms.roof_cells import review_roof_cells

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source_path = text(data.get("ifc_path"), "ifc_path")
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(args["input_path"])),
                    posixpath.normpath(self.path(source_path))}:
        raise InputError("output_path must differ from the input and IFC paths")
      source = await self.session.read_file(source_path)
      report = review_roof_cells(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; opening contacts and perimeter cells require review.\n"
                  + contents)
    if name == "screen_seismic_envelopes":
      from engineering.structural.seismic.envelope import screen_seismic_envelopes

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = screen_seismic_envelopes(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; supplied demands and capacities are unverified.\n" + contents)
    if name == "analyze_jointed_wall_segment":
      from engineering.structural.seismic.jointed_wall import analyze_jointed_wall_segment

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = analyze_jointed_wall_segment(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; unit response is not a design check.\n" + contents)
    if name == "calculate_one_story_seismic_loads":
      from engineering.structural.seismic.one_story_loads import calculate_one_story_seismic_loads

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = calculate_one_story_seismic_loads(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; diaphragm design force is not selected.\n" + contents)
    if name in {"check_panel_connections", "screen_steel_bolt_group", "screen_eccentric_steel_bolt_group", "calculate_equipment_seismic",
                "calculate_asce716_equipment_seismic", "review_structural_source_claims"}:
      if name == "check_panel_connections":
        from engineering.structural.diaphragms.panel_connections import check_panel_connections as calculate
      elif name == "screen_steel_bolt_group":
        from engineering.structural.anchors.steel_bolts import screen_steel_bolt_group as calculate
      elif name == "screen_eccentric_steel_bolt_group":
        from engineering.structural.anchors.steel_bolts import screen_eccentric_steel_bolt_group as calculate
      elif name == "calculate_equipment_seismic":
        from engineering.structural.seismic.equipment_seismic import calculate_equipment_seismic as calculate
      elif name == "calculate_asce716_equipment_seismic":
        from engineering.structural.seismic.equipment_seismic import calculate_asce716_equipment_seismic as calculate
      else:
        from engineering.structural.source_claims import review_structural_source_claims as calculate
      raw = await self.session.read_file(args["input_path"])
      report = calculate(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial; independently verify inputs and omitted checks.\n"
          f"{contents}"
      )
    if name == "assess_connection_readiness":
      from engineering.structural.anchors.connection_readiness import assess_connection_readiness

      raw = await self.session.read_file(args["input_path"])
      report = assess_connection_readiness(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Evidence is unverified; this is not a design or readiness determination.\n"
          f"{contents}"
      )
    if name == "screen_anchor_demands":
      from engineering.structural.anchors.anchor_screen import screen_anchor_demands

      raw = await self.session.read_file(args["input_path"])
      report = screen_anchor_demands(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify demands, capacities and all unchecked failure modes.\n"
          f"{contents}"
      )
    if name == "calculate_equipment_wind":
      from engineering.structural.wind.equipment_wind import calculate_equipment_wind

      raw = await self.session.read_file(args["input_path"])
      report = calculate_equipment_wind(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify criteria, geometry and all unchecked requirements.\n"
          f"{contents}"
      )
    if name == "screen_roof_beam":
      from engineering.structural.steel_beams.roof_beam_screen import screen_roof_beam

      raw = await self.session.read_file(args["input_path"])
      report = screen_roof_beam(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify loads, capacities, idealization and all unchecked requirements.\n"
          f"{contents}"
      )
    if name in {"screen_panel_connection_batch", "create_panel_connection_review_workbook"}:
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.panel_connection_batch import (
          create_panel_connection_review_workbook, screen_panel_connection_batch,
      )

      raw = await self.session.read_file(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      analysis = await self.session.read_file(_nonempty_text(data.get("analysis_path"), "analysis_path"))
      piers = await self.session.read_file(_nonempty_text(data.get("pier_report_path"), "pier_report_path"))
      if name == "screen_panel_connection_batch":
        report = screen_panel_connection_batch(data, analysis, piers)
        contents = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()
      else:
        contents = create_panel_connection_review_workbook(data, analysis, piers)
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              "Checker status: partial; panel review only, not a complete design or submission.")
    if name in {"review_diaphragm_response", "create_diaphragm_response_workbook"}:
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.diaphragm_response import (
          create_diaphragm_response_workbook, review_diaphragm_response,
      )

      raw = await self.session.read_file(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      extraction = _mapping(data.get("extraction"), "extraction")
      analysis = await self.session.read_file(_nonempty_text(extraction.get("report_path"), "extraction.report_path"))
      model = await self.session.read_file(_nonempty_text(data.get("model_path"), "model_path"))
      wind = await self.session.read_file(_nonempty_text(data.get("wind_report_path"), "wind_report_path"))
      if name == "review_diaphragm_response":
        report = review_diaphragm_response(data, analysis, model, wind)
        contents = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()
      else:
        contents = create_diaphragm_response_workbook(data, analysis, model, wind)
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              "Checker status: partial; response review only, not a complete design or submission.")
    if name == "create_diaphragm_review_workbook":
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.diaphragm_workbook import create_diaphragm_review_workbook

      raw = await self.session.read_file(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source = await self.session.read_file(_nonempty_text(data.get("report_path"), "report_path"))
      contents = create_diaphragm_review_workbook(data, source)
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              "Checker status: partial; review workbook only, not a complete design or submission.")
    if name == "summarize_diaphragm_results":
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.diaphragm_schedule import summarize_diaphragm

      raw = await self.session.read_file(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source = await self.session.read_file(_nonempty_text(data.get("report_path"), "report_path"))
      report = summarize_diaphragm(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}"
    if name == "run_diaphragm_mesh_study":
      from engineering.structural.diaphragms.diaphragm_study import run_diaphragm_study, study_levels

      raw = await self.session.read_file(args["input_path"])
      data, levels = study_levels(yaml.safe_load(raw.decode("utf-8")))
      models = {path: await self.session.read_file(path) for _, path in levels}
      report = run_diaphragm_study(data, models)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              f"Checker status: {report['status']}; comparison: {report['comparison']['comparison']}")
    if name == "compare_diaphragm_mesh_reactions":
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.mesh_convergence import compare_mesh_reactions

      raw = await self.session.read_file(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      coarse = await self.session.read_file(_nonempty_text(data.get("coarse_path"), "coarse_path"))
      fine = await self.session.read_file(_nonempty_text(data.get("fine_path"), "fine_path"))
      report = compare_mesh_reactions(data, coarse, fine)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return f"Wrote {size} bytes to {args['output_path']}\nComparison: {report['comparison']}"
    if name == "build_diaphragm_pier_springs":
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.pier_springs import build_pier_springs

      raw = await self.session.read_file(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      mesh = await self.session.read_file(_nonempty_text(data.get("mesh_path"), "mesh_path"))
      report = build_pier_springs(data, mesh)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              f"Checker status: {report['status']}; mapping: {report['mapping_status']}")
    if name == "mesh_ifc_diaphragm":
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.ifc_diaphragm_mesh import mesh_ifc_slab

      raw = await self.session.read_file(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source = await self.session.read_file(_nonempty_text(data.get("ifc_path"), "ifc_path"))
      report = mesh_ifc_slab(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}"
    if name == "generate_wind_nodal_loads":
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.wind_loads import calculate_wind_nodal_loads

      raw = await self.session.read_file(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      coefficients = await self.session.read_file(_nonempty_text(data.get("coefficient_path"), "coefficient_path"))
      report = calculate_wind_nodal_loads(data, coefficients)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}"
    if name == "solve_semirigid_diaphragm":
      from engineering.structural.diaphragms.semirigid_diaphragm import solve_semirigid_diaphragm

      raw = await self.session.read_file(args["input_path"])
      report = solve_semirigid_diaphragm(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}"
    if name == "check_flexible_diaphragm":
      from engineering.structural.diaphragms.diaphragm import check_flexible_diaphragm

      raw = await self.session.read_file(args["input_path"])
      report = check_flexible_diaphragm(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "check_steel_beam":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = check_beam(beam_from_mapping(data))
      contents = report_json(report) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{contents}"
      )
    raise ValueError(f"unregistered structural tool: {name}")
