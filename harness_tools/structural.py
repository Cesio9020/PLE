"""Tool schemas and dispatch for structural."""

from __future__ import annotations

import asyncio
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
        "calculate_roof_snow_drift",
        "Calculate one face's snow-drift surcharge using caller-supplied evidenced coefficients "
        "and supplied inputs. Missing geometry, snow inputs or formula coefficients are flagged. "
        "Not a complete snow-load or deck design; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to snow-drift YAML."},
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
        "check_panel_connections",
        "Screen supplied panel shears, embed locations, base connection and stability against supplied ASD "
        "criteria, flagging missing loads, details, criteria and evidence. Partial only; see engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to panel connection YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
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
    tool(
        "check_steel_member_and_composite",
        "Check steel column flexural/torsional buckling (AISC 360 Ch. E3/E4/E7), I-beam Lateral-Torsional "
        "Buckling (Ch. F2), axial-flexure interaction (Ch. H1), composite steel beams (Ch. I3.2), Ch. J10 "
        "web crippling, monorail hoist beams, and ASCE 7 §12.8 multi-story ELF & P-Delta stability. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to steel member / LTB / composite / ELF YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_steel_connection_and_baseplate",
        "Check steel gusset/plate tension yielding, rupture, Whitmore width and Thornton buckling, "
        "block shear (AISC 360 J4-5), directional fillet welds (J2-4), Design Guide 1 rectangular column "
        "base plates (concentric, small and large moment), and Part 9 prying action. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to steel connection / base plate YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_concrete_anchors_aci318",
        "Check cast-in or post-installed concrete anchor groups per ACI 318 Ch. 17: steel strength, "
        "concrete breakout in tension and shear (including parallel-to-edge 2x Vcbg), §17.6.5 adhesive "
        "bond strength (Nag), pullout, pryout, tension-shear interaction, and overturning demands. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to ACI 318 concrete anchor YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_slab_on_grade",
        "Check concrete slab-on-grade flexural stresses (Westergaard interior/edge/corner with Kelvin "
        "adjacent rack-post or dual-wheel superposition), joint load transfer, Friberg dowel bearing, "
        "fiber reinforcement (Re3), deflection, and ACI 318 punching shear. See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to slab-on-grade YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_concrete_wall_and_section",
        "Check ACI 318 slender/tilt-up concrete walls for out-of-plane P-delta magnification and service "
        "deflection (§11.8), rectangular RC sections for flexure and one-way shear (Ch. 22), shear wall "
        "openings for interrupted-bar replacement and jamb/header steel (§11.7.5), and in-plane concrete "
        "shear wall capacity and special boundary-element triggers/confinement (§18.10). "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to concrete wall / section YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_spread_footing_aci318",
        "Check ACI 318-19 isolated reinforced-concrete spread footings for two-way punching shear "
        "(interior/edge/corner with eccentric moment transfer), one-way beam shear, critical-section "
        "bottom and top-mat (uplift) flexural reinforcement, and column-to-footing concrete bearing. "
        "See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to ACI 318 spread footing YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_suspended_hanger_and_brace",
        "Check suspended MEP trapeze struts, AISC 360 threaded hanger rods, ASCE 7 Ch. 13 / NFPA 13 "
        "seismic sway braces, and ASCE 7 §29.4 rooftop cooler/louver roof-zone wind uplift and 2-tier "
        "curb-to-structure anchorage load paths. See engineering/structural/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to suspended hanger / sway brace / rooftop curb YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    read_bytes = getattr(self, "read_bytes", self.session.read_file)
    if "input_path" in args and "output_path" in args:
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
    if name == "solve_roof_shear_model":
      from engineering.structural.diaphragms.roof_shear_model import solve_roof_shear_model

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(solve_roof_shear_model, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; inspect regularization, geometry and load-path limitations.\n{contents}")
    if name == "calculate_roof_snow_drift":
      from engineering.structural.snow.roof_drift import calculate_roof_snow_drift

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate_roof_snow_drift, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; calculation: {report['calculation']}.\n" + contents)
    if name == "analyze_jointed_wall_segment":
      from engineering.structural.seismic.jointed_wall import analyze_jointed_wall_segment

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(analyze_jointed_wall_segment, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; unit response is not a design check.\n" + contents)
    if name == "calculate_one_story_seismic_loads":
      from engineering.structural.seismic.one_story_loads import calculate_one_story_seismic_loads

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate_one_story_seismic_loads, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; diaphragm design force is not selected.\n" + contents)
    if name in {"check_panel_connections", "screen_steel_bolt_group", "screen_eccentric_steel_bolt_group",
                "calculate_equipment_seismic", "calculate_asce716_equipment_seismic"}:
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      if name == "check_panel_connections":
        from engineering.structural.diaphragms.panel_connections import check_panel_connections as calculate
      elif name == "screen_steel_bolt_group":
        from engineering.structural.anchors.steel_bolts import screen_steel_bolt_group as calculate
      elif name == "screen_eccentric_steel_bolt_group":
        from engineering.structural.anchors.steel_bolts import screen_eccentric_steel_bolt_group as calculate
      elif name == "calculate_equipment_seismic":
        from engineering.structural.seismic.equipment_seismic import calculate_equipment_seismic as calculate
      else:
        from engineering.structural.seismic.equipment_seismic import calculate_asce716_equipment_seismic as calculate
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial; independently verify inputs and omitted checks.\n"
          f"{contents}"
      )
    if name == "screen_anchor_demands":
      from engineering.structural.anchors.anchor_screen import screen_anchor_demands

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(screen_anchor_demands, yaml.safe_load(raw.decode("utf-8")))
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

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate_equipment_wind, yaml.safe_load(raw.decode("utf-8")))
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

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(screen_roof_beam, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify loads, capacities, idealization and all unchecked requirements.\n"
          f"{contents}"
      )
    if name == "mesh_ifc_diaphragm":
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.ifc_diaphragm_mesh import mesh_ifc_slab

      raw = await read_bytes(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      ifc_p = _nonempty_text(data.get("ifc_path"), "ifc_path")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(args["input_path"])),
          posixpath.normpath(self.path(ifc_p)),
      }:
        raise InputError("output_path must differ from input_path and ifc_path")
      source = await read_bytes(self.path(ifc_p))
      report = await asyncio.to_thread(mesh_ifc_slab, data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "generate_wind_nodal_loads":
      from engineering.structural.steel_beams.beam_checks import _mapping, _nonempty_text
      from engineering.structural.diaphragms.wind_loads import calculate_wind_nodal_loads

      raw = await read_bytes(args["input_path"])
      data = _mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      coeff_p = _nonempty_text(data.get("coefficient_path"), "coefficient_path")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(args["input_path"])),
          posixpath.normpath(self.path(coeff_p)),
      }:
        raise InputError("output_path must differ from input_path and coefficient_path")
      coefficients = await read_bytes(self.path(coeff_p))
      report = await asyncio.to_thread(calculate_wind_nodal_loads, data, coefficients)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      warn_banner = ""
      if report.get("sign_warnings"):
        warn_banner = "SIGN CONVENTION WARNING:\n" + "\n".join(f"- {w}" for w in report["sign_warnings"]) + "\n"
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{warn_banner}{contents}")
    if name == "solve_semirigid_diaphragm":
      from engineering.structural.diaphragms.semirigid_diaphragm import solve_semirigid_diaphragm

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(solve_semirigid_diaphragm, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "check_flexible_diaphragm":
      from engineering.structural.diaphragms.diaphragm import check_flexible_diaphragm

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(check_flexible_diaphragm, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "check_steel_beam":
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = await asyncio.to_thread(lambda d: check_beam(beam_from_mapping(d)), data)
      contents = report_json(report) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{contents}"
      )
    if name in {
        "check_steel_member_and_composite",
        "check_steel_connection_and_baseplate",
        "check_concrete_anchors_aci318",
        "check_slab_on_grade",
        "check_concrete_wall_and_section",
        "check_spread_footing_aci318",
        "check_suspended_hanger_and_brace",
    }:
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      if name == "check_steel_member_and_composite":
        from engineering.structural.steel_beams.steel_member_composite import (
            check_steel_member_and_composite as calculate,
        )
      elif name == "check_steel_connection_and_baseplate":
        from engineering.structural.anchors.steel_connections_baseplate import (
            check_steel_connection_and_baseplate as calculate,
        )
      elif name == "check_concrete_anchors_aci318":
        from engineering.structural.anchors.aci318_anchors import (
            check_concrete_anchors_aci318 as calculate,
        )
      elif name == "check_slab_on_grade":
        from engineering.structural.concrete.slab_on_grade import (
            check_slab_on_grade as calculate,
        )
      elif name == "check_concrete_wall_and_section":
        from engineering.structural.concrete.wall_and_section import (
            check_concrete_wall_and_section as calculate,
        )
      elif name == "check_spread_footing_aci318":
        from engineering.structural.concrete.spread_footing import (
            check_spread_footing_aci318 as calculate,
        )
      else:
        from engineering.structural.anchors.hanger_and_brace import (
            check_suspended_hanger_and_brace as calculate,
        )
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{contents}"
      )
    raise ValueError(f"unregistered structural tool: {name}")
