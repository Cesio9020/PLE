"""Tool schemas and dispatch for structural."""

from __future__ import annotations

import json
import posixpath
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError
from harness_tools.definition import tool
from engineering.structural.steel_beams.beam_checks import (
    beam_from_mapping,
    check_beam,
    report_json,
)

TOOLS = [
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
        "criteria. Partial only; see engineering/structural/README.md.",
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
        "Capacities and assumptions are supplied, not verified; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to eccentric bolt-group YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "screen_steel_bolt_group",
        "Screen concentric in-plane shear in an equally loaded steel bolt group against a supplied per-bolt "
        "capacity. Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to bolt-group YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_asce716_equipment_seismic",
        "Calculate the ASCE 7-16 equivalent-static horizontal component force from supplied parameters. "
        "Applicability, hazard, load combinations and anchorage require independent review.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to ASCE 7-16 seismic equipment YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_equipment_seismic",
        "Calculate horizontal equipment forces from supplied final seismic coefficients and weight; "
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
        "Inventory supplied and missing steel or concrete connection evidence. "
        "Read engineering/structural/README.md; this does not verify evidence or assess design adequacy.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to connection evidence YAML."},
        output_path={"type": "string", "description": "Path for partial JSON inventory."},
    ),
    tool(
        "screen_anchor_demands",
        "Compare supplied coincident individual anchor tension and shear demands "
        "against supplied independent limits. Read engineering/structural/README.md; "
        "interaction and group failures are not checked and this is not anchor design.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to anchor screening YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_equipment_wind",
        "Calculate equipment wind forces and moments from supplied velocity pressure "
        "parameters, coefficients, areas, directions and application points. Read "
        "engineering/structural/README.md for scope and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to equipment wind YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "screen_roof_beam",
        "Screen a simply supported beam's vertical load combinations and support reactions "
        "against caller-supplied capacities. Read engineering/structural/README.md for "
        "scope and limitations; no wind/seismic load generation or connection design.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to roof beam screening YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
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
