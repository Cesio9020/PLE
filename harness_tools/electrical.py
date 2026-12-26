"""Tool schemas and dispatch for electrical."""

from __future__ import annotations

import json
import posixpath
import shlex
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError
from harness_tools.definition import tool
from engineering.electrical.interconnection.interval_load import check_interval_load, check_interval_load_workbook
from engineering.electrical.interconnection.equipment_list import check_equipment_list
from engineering.electrical.interconnection.feeder_capacity import review_feeder_capacity
from engineering.electrical.cable_design.raceway_circuit import check_raceway_circuit
from engineering.electrical.cable_design.cable_constraints import check_cable_constraints, check_common_cable_constraints
from engineering.electrical.cable_design.cable_cost import calculate_cable_cost
from engineering.electrical.cable_design.cable_selection import screen_raceway_candidates
from engineering.electrical.cable_design.cable_project import check_cable_project
from engineering.electrical.cable_design.project_selection import optimize_raceway_project
from engineering.electrical.cable_design.shared_thermal_selection import optimize_shared_thermal_project
from engineering.electrical.cable_design.voltage_drop import check_voltage_drop_circuit
from engineering.electrical.cable_design.cable_pulling import check_cable_pull
from engineering.electrical.cable_design.conveyance_route import check_conveyance_route
from engineering.electrical.cable_design.conveyance_workbook import create_conveyance_workbook
from engineering.electrical.cable_design.conveyance_geometry import analyze_conveyance_geometry
from engineering.electrical.cable_design.conveyance_coverage import review_conveyance_coverage
from engineering.electrical.cable_design.route_lengths import measure_dxf_routes
from engineering.electrical.cable_design.route_coverage import check_route_coverage, route_coverage_source_paths
from engineering.electrical.device_takeoff.device_bom import calculate_device_bom
from engineering.electrical.device_takeoff.device_counts import aggregate_device_observations
from engineering.electrical.device_takeoff.symbol_candidates import find_symbol_candidates
from engineering.electrical.device_takeoff.assembly_review import review_device_assembly
from engineering.electrical.cable_design.ampacity_floor import check_ampacity_floor, review_cable_full_fault
from engineering.electrical.cable_design.grounding_baseline import check_grounding_baseline
from engineering.electrical.source_rows import extract_source_rows
from engineering.electrical.specifications.ufgs import (
    inspect_ufgs, create_ufgs_docx, review_ufgs_decisions, review_ufgs_flags,
)
from engineering.electrical.specifications.ifc_extract import extract_electrical_ifc
from engineering.electrical.specifications.generator_steps import check_generator_steps
from engineering.electrical.specifications.package import review_spec_package
from engineering.electrical.specifications.short_circuit import calculate_short_circuit
from engineering.electrical.specifications.photometric import calculate_photometric_room, calculate_photometric_project
from engineering.electrical.cable_design.thermal_installations import check_cable_tray, check_duct_bank

TOOLS = [
    tool(
        "review_power_data_dependencies",
        "Bound power/data loss times for a caller-evidenced, acyclic, all-dependencies-required "
        "graph under one fixed scenario; compare required nodes at a horizon. Missing source "
        "states or backup durations produce bounds, not assumed success; missing inventory confirmation "
        "or evidence withholds overall availability. No restoration or "
        "alternative-path simulation; not an energization authorization. See "
        "engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to dependency-review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "review_solar_minimum",
        "Apply caller-supplied interval and disposition criteria to complete calendar months "
        "of XLSX AMI data and compare a supplied prior memo's minimum; flags a missing comparison basis. "
        "Optionally compare caller-transcribed "
        "other screens and disposition; they are not independently evaluated. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to solar minimum review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "review_interconnection_readiness",
        "Review caller-evidenced requirements for supplemental review, PTO or backfeed. "
        "Separate out-of-scope reviews, blockers, unknowns, time-sensitive verification and recorded deadline forecasts; "
        "Missing inventory confirmation, evidence, owners, actions or forecast details are flagged without hiding known blockers. "
        "Optionally prepare a pending-item handoff and compare transcribed coverage in each deliverable. "
        "Does not authorize energization or verify inventory completeness; see engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to operation-specific readiness YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "check_interval_load",
        "Compare capacity in kW with a minimum from a fixed-local-clock interval "
        "load series. Read configuration YAML and either its csv_path CSV with "
        "exactly timestamp,load_kw columns, or xlsx_path, sheet_name, "
        "timestamp_column and load_column as Excel letters, and first_data_row "
        "and last_data_row as inclusive row numbers. XLSX data must be literal "
        "date-time/ISO text and numeric kW, not formulas. Select and verify the "
        "complete source range and units; the tool does not infer them. Provide "
        "source_evidence, criteria_evidence, "
        "capacity_kw and capacity_evidence for a comparison, period_start and period_end_exclusive "
        "as quoted local YYYY-MM-DDTHH:MM:SS midnight timestamps, cadence_minutes, "
        "window_start and window_end as quoted HH:MM, window_end_inclusive boolean, "
        "exclusions as a list of start/end_exclusive/reason/evidence, "
        "exclusions_confirmed boolean, and exclusions_review_evidence. "
        "Missing capacity or review evidence does not prevent an observed minimum but withholds comparisons. Missing intervals "
        "prevent a pass but a confirmed eligible reading below capacity establishes "
        "a failure; unconfirmed exclusions or an empty window remain inconclusive. Fixed clock only; "
        "does not handle daylight-saving transitions, verify evidence, select the "
        "governing rule, or approve interconnection. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to interval-review YAML."},
        output_path={"type": "string", "description": "JSON report path; must be a different file from the YAML and data source."},
    ),
    tool(
        "review_feeder_capacity",
        "Reconcile a cited feeder-capacity baseline and explicitly selected project observations. "
        "Enter all capacities in kW, evidence and review dates; identify each project as already_in_baseline, "
        "deduct, exclude, exclude_by_date or unresolved. The date-based treatment requires a cited "
        "adjustment_cutoff.excluded_through and a selected queue date on or before that date; it does not "
        "claim the project is in the baseline. Conflicting observations need review evidence. An incomplete inventory, "
        "stale queue snapshot, unresolved treatment or unreviewed differences makes the comparison inconclusive. "
        "Optional reported_claim compares a transcribed response with the selected scenario; a numeric match "
        "does not establish current capacity or an upper bound, and different baselines may have different deductions. "
        "The candidate is screening arithmetic only, not current hosting capacity or interconnection approval. "
        "See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to feeder-capacity review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_equipment_list",
        "Compare documented installed manufacturer/model identities with selected "
        "XLSX listing ranges. YAML requires xlsx_path, edition, quoted "
        "edition_effective_date and review_date (YYYY-MM-DD), "
        "edition_evidence, catalog_evidence, ranges and components. Omitted or null "
        "current_edition_confirmed and catalog_complete flags are reported as unknown. Each range "
        "specifies sheet_name, manufacturer_column, model_column and inclusive "
        "first_data_row and last_data_row. Each component specifies site, "
        "component, manufacturer, model and evidence; optional previous specifies "
        "manufacturer, model and evidence. Enter the actual installed equipment "
        "and check for later substitutions. Only exact trimmed, case-insensitive "
        "matches are compared. An unconfirmed current edition or incomplete "
        "catalog can make absence inconclusive. The tool does not verify source "
        "evidence, firmware, all installed devices, listing conditions, waivers "
        "or permission to operate. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to equipment-review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_raceway_circuit",
        "Review one chosen interior-raceway conductor for ampacity and voltage "
        "drop. Supply candidate_evidence, criteria_evidence, load_evidence, "
        "design_current_a, vd_load_a, sets, phases (1 or 3), "
        "system_voltage_v, one_way_length_ft, lagging power_factor, "
        "r_ohm_per_kft, x_ohm_per_kft, reference_ampacity_a_per_set, "
        "reference_ambient_c, insulation_rating_c, ambient_c, "
        "current_carrying_conductors_per_raceway, termination_limit_a_per_set, "
        "upstream_drop_pct, upstream_evidence, circuit_vd_limit_pct and "
        "cumulative_vd_limit_pct for complete comparisons; missing inputs or evidence are flagged. "
        "Uses ambient sqrt((insulation - ambient) / "
        "(insulation - reference ambient)) and grouping sqrt(3 / N) for N > 3; "
        "only use if supported by the project. Compare supplied values and "
        "upstream percent on the correct voltage basis. Does not select cable, "
        "check duct-bank/tray heating, protection, grounding or other safety "
        "requirements. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to raceway-circuit review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_duct_bank",
        "Compare occupied duct sets using the documented simplified image-method "
        "thermal model and caller-supplied dimensions, material properties, "
        "operating currents, temperature-corrected AC resistances, termination "
        "limits and complete duct inventory; optionally compare reported per-set "
        "ampacities to the limiting duct in the supplied bank. Thermal passes "
        "require explicit inventory confirmation; missing model or reported evidence withholds dependent comparisons. Read engineering/electrical/README.md "
        "for the required YAML. Reserved ducts cannot be occupied. Does not verify "
        "inputs, check fill or select cable.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to duct-bank review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_cable_tray",
        "Compare tray circuit ampacities under the documented shared solar and "
        "group-heating model, with the grouping factor stated in the project's design standard, "
        "and compare the selected cable diameter sum with "
        "the supplied tray limit. Thermal passes require explicit inventory "
        "confirmation; missing fill criteria or evidence do not block thermal calculations. "
        "Read engineering/electrical/README.md for the "
        "required YAML and inventory limitations. Does not verify inputs, cable "
        "spacing or select cable.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to tray review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_cable_constraints",
        "Compare a selected cable against supplied terminal size/count, parallel-set "
        "rules, proportional grounding, and per-raceway fill and jam criteria; "
        "missing inputs or evidence are flagged while independent checks remain available. Read "
        "engineering/electrical/README.md for the required YAML and limitations. "
        "Does not verify table values, protective devices, or complete compliance.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to selected-cable review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_cable_cost",
        "Calculate a cost ledger from supplied conductor-foot, termination and "
        "raceway quantities, material/labor prices and conductor quantity break, flagging missing inputs. "
        "Read engineering/electrical/README.md for the required YAML and scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to project cost ledger YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "screen_raceway_candidates",
        "Compare supplied interior-raceway alternatives using existing electrical and "
        "geometry checks, and rank passing options by supplied cost when checks and "
        "cost evidence are complete. Read "
        "engineering/electrical/README.md for the required YAML and limitations. "
        "Not a global optimizer or compliance approval.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to candidate screening YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_cable_project",
        "Compare supplied project phase sizes and set counts, and accumulate "
        "explicit voltage-drop paths with caller-documented resets. Flags missing "
        "criteria or drops while retaining independent checks. Read "
        "engineering/electrical/README.md for the required YAML and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to project-check YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "optimize_raceway_project",
        "Exhaustively compare supplied individually screened interior-raceway "
        "options, shared voltage-drop paths, phase-size count and conductor "
        "quantity-break cost. At most 10,000 combinations; no duct/tray heating "
        "or full compliance review. Read engineering/electrical/README.md for "
        "the required YAML and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to project alternatives YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "optimize_shared_thermal_project",
        "Compare supplied duct-bank and tray cable options with shared thermal "
        "calculations, size limits, voltage-drop paths and cost. Supports calculated "
        "voltage-drop cases and grounding/terminal comparisons; set "
        "require_calculated_checks true to require them. Other checks remain "
        "independently reviewed. Read engineering/electrical/README.md for the required "
        "YAML and limitations; not a compliance approval.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to shared-thermal project YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_voltage_drop_circuit",
        "Calculate balanced AC voltage drop for supplied circuit sections and "
        "load cases. Missing values or evidence are flagged while independent calculations continue; unsupported comparisons are withheld. "
        "Read engineering/electrical/README.md for inputs and scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to voltage-drop YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_cable_pull",
        "Screen both directions of a three-single-cable pull using supplied "
        "horizontal sections, vertical straights and explicitly approximate vertical bends, "
        "using supplied limits and friction; missing limits are flagged without blocking "
        "independent pull calculations. Read "
        "engineering/electrical/README.md for scope and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to cable-pulling YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_conveyance_route",
        "Screen supplied site route continuity, lengths and selected tree-zone interactions "
        "using caller-supplied evidenced route criteria; missing cover or clearance inputs "
        "leave dependent checks inconclusive. "
        "Read engineering/electrical/README.md for scope and inputs.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to site route YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "create_conveyance_workbook",
        "Populate the issued conveyance workbook template from supplied records with live roll-up formulas. "
        "Read engineering/electrical/README.md for inputs and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to workbook input YAML."},
        output_path={"type": "string", "description": "Path for XLSX workbook."},
    ),
    tool(
        "analyze_conveyance_geometry",
        "Calculate tangencies and lengths of caller-classified bends on a selected DXF polyline "
        "and supplied terminal riser elbows; missing radii or riser lengths withhold dependent "
        "geometry and totals. Read engineering/electrical/README.md for scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to geometry YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "review_conveyance_coverage",
        "Check selected item, alternative, route, pull, takeoff and citation coverage in an issued "
        "conveyance workbook; optionally screen a Markdown report for placeholders and selected content. "
        "Read engineering/electrical/README.md for limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to coverage YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "inspect_ufgs",
        "Index SpecsIntact guide text and markup; missing source evidence is reported. "
        "Does not make tailoring decisions. "
        "Read engineering/electrical/README.md for scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to guide inspection YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "create_ufgs_docx",
        "Assemble a DOCX from explicitly edited, source-linked guide paragraphs. "
        "Read engineering/electrical/README.md; this does not tailor the specification automatically.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to specification editing YAML."},
        output_path={"type": "string", "description": "Path for DOCX."},
    ),
    tool(
        "review_ufgs_decisions",
        "Check retain, edit or omit decisions for indexed SpecsIntact text blocks; "
        "missing inputs leave dependent decisions incomplete. "
        "Read engineering/electrical/README.md for scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to guide decision YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "review_ufgs_flags",
        "Flag draft DOCX bracket, blank and NOTE markers and suggest matching guide blocks with adjacent "
        "markup for manual review, even when evidence is missing. Matches are not verified provenance or tailoring decisions. "
        "See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to guide and draft review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "extract_electrical_ifc",
        "Extract IFC4 space footprints, fixture placements and conduit polyline axes; "
        "missing route selections or evidence do not block model extraction. "
        "Read engineering/electrical/README.md for limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to IFC extraction YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_generator_steps",
        "Check an explicitly supplied generator load sequence for voltage dip, recovery time and running load. "
        "The recovery-time coefficients and whether emergency loads must start first come from the project's basis. "
        "Missing model inputs, limits or supporting evidence are flagged without blocking independent calculations; unsupported comparisons are withheld. "
        "Read engineering/electrical/README.md for required inputs.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to generator step YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "review_spec_package",
        "Review selected nested specification DOCX files and design-basis workbook structure. "
        "Read engineering/electrical/README.md for limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to package review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_short_circuit",
        "Calculate three-phase bolted-fault currents for a supplied radial network. The motor-contribution rule "
        "(multiple of full-load amperes and the voltages it applies to) must come from the project's study basis. "
        "Missing motor and rating inputs are flagged without blocking independent results. "
        "Read engineering/electrical/README.md for scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to fault study YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_photometric_room",
        "Calculate illuminance for a supplied rectangular room and LM-63 file using the project's stated method; "
        "missing input watts or watt evidence are flagged without blocking independent results. "
        "Read engineering/electrical/README.md for scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to room calculation YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_photometric_project",
        "Calculate illuminance for supplied rectangular rooms and whole-building LPD. The work plane, grid, "
        "interreflection option, target margin and criteria must come from the project's documents; "
        "missing power, criteria or supporting evidence are flagged without blocking independent results. "
        "Read engineering/electrical/README.md for scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to project calculation YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_common_cable_constraints",
        "Compare supplied selected-cable grounding, parallel set and terminal "
        "values without requiring raceway geometry; missing inputs or evidence are flagged. Read "
        "engineering/electrical/README.md for inputs and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to cable constraints YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "extract_source_rows",
        "Extract explicitly selected literal XLSX or CSV rows and columns, preserving "
        "source coordinates and SHA-256, flagging missing units or source evidence. "
        "Read engineering/electrical/README.md for "
        "the required YAML and source-verification limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-selection YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "measure_dxf_routes",
        "Measure selected straight-segment DXF route layers; missing vertical lengths, "
        "allowances or evidence leave full lengths unknown. Read engineering/electrical/README.md "
        "for supported geometry and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to route-measurement YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_route_coverage",
        "Compare selected circuit schedule rows to supplied DXF plan layers and "
        "riser callouts, and measure supported routes even with missing risers or allowances. Read "
        "engineering/electrical/README.md for inputs and source-selection limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to route-coverage YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_device_bom",
        "Calculate device assembly attribution and purchase quantities using "
        "supplied price bands, spares and cartons; missing inputs retain independent quantities and costs. Optionally review selected "
        "assembly requirements against supplied capability tags. Read "
        "engineering/electrical/README.md for inputs and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to device BOM YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "aggregate_device_observations",
        "Aggregate caller-reviewed legend and device observations into takeoff, "
        "location and condition tables, optionally reconciling selected type, "
        "sheet/type and type/condition counts against the final ZIP. Missing counts retain "
        "known subtotals but make dependent comparisons inconclusive; unresolved symbols "
        "can make exact comparisons inconclusive. Read engineering/electrical/README.md "
        "for inputs and limitations; no automatic symbol recognition.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to reviewed device observations YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "find_symbol_candidates",
        "Locate possible matches for a selected raster symbol crop in a PNG plan "
        "region, flagging missing identity or source evidence. Candidates are not counts; "
        "review every match and missed symbol. "
        "Read engineering/electrical/README.md for inputs and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to symbol search YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "review_device_assembly",
        "Compare supplied item capability tags with explicitly sourced assembly "
        "requirements and forbidden tags, withholding conclusions without required evidence. "
        "Read engineering/electrical/README.md; "
        "does not establish product compliance.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to assembly review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_ampacity_floor",
        "Compare total corrected ampacity with documented circuit current and an explicitly "
        "applicable device-rating floor; flags missing inputs or evidence and optionally reviews a reported schedule current. "
        "Does not determine protective coordination "
        "or code compliance. Read engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to ampacity-floor YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "review_cable_full_fault",
        "Compare a draft's stated current against a supplied current requirement, corrected "
        "parallel-set ampacity and full fault duty per set using supplied duration ratings, flagging missing inputs or evidence. "
        "Use only where the cited criteria require full fault per set and equal-or-longer "
        "duration selection. Inputs are not independently verified. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to cable full-fault review YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_grounding_baseline",
        "Audit a supplied ampacity-only grounding baseline against explicit "
        "same-material, same-set-count candidates in one shared thermal configuration. "
        "Read engineering/electrical/README.md for inputs and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to grounding-baseline YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    if name == "review_power_data_dependencies":
      from engineering.electrical.interconnection.dependency_review import review_power_data_dependencies

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = review_power_data_dependencies(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; {report['comparison']}; not an authorization.\n" + contents)
    if name == "review_solar_minimum":
      from engineering.electrical.interconnection.solar_review import review_solar_minimum
      from engineering.common.validation import mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      config = mapping(data.get("interval_review"), "interval_review")
      path = text(config.get("xlsx_path"), "interval_review.xlsx_path")
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(p)) for p in (args["input_path"], path)}:
        raise InputError("output_path must differ from input and workbook paths")
      workbook = await self.session.read_file(path)
      report = review_solar_minimum(data, workbook)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      supplemental = (f"Supplemental: {report['supplemental_review']['assessment']}; other screens transcribed. "
                      if "supplemental_review" in report else "Other screens not evaluated. ")
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; Screen D: {report['screen_d']['comparison']}; "
                  f"{supplemental}No interconnection approval.\n" + contents)
    if name == "review_interconnection_readiness":
      from engineering.electrical.interconnection.readiness import review_interconnection_readiness

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = review_interconnection_readiness(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; {report['comparison']}; not an authorization.\n" + contents)
    if name == "review_feeder_capacity":
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = review_feeder_capacity(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n"
                  f"Comparison: {report['comparison']}\n{contents}")
    if name == "check_interval_load":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      if not isinstance(data, dict):
        raise ValueError("input must be a mapping")
      if ("csv_path" in data) == ("xlsx_path" in data):
        raise ValueError("input must provide exactly one of csv_path or xlsx_path")
      path = data.get("csv_path", data.get("xlsx_path"))
      if not isinstance(path, str) or not path.strip():
        raise ValueError("source path must be a non-empty string")
      script = (
          "import os, sys\n"
          "try:\n"
          "    output = os.stat(sys.argv[1])\n"
          "except FileNotFoundError:\n"
          "    print('distinct')\n"
          "else:\n"
          "    print('same' if any(os.path.samestat(output, os.stat(p)) "
          "for p in sys.argv[2:]) else 'distinct')\n"
      )
      paths = (args["output_path"], args["input_path"], path)
      command = "python3 -c " + shlex.quote(script) + " " + " ".join(
          shlex.quote(self.path(p)) for p in paths
      )
      check = await self.session.exec(command, 20)
      if check.get("exit_code") != 0 or check.get("timed_out") or check.get("truncated"):
        raise InputError(f"could not check output_path against inputs: {check.get('output', '')}")
      identity = check.get("output", "").strip()
      if identity == "same":
        raise InputError("output_path must differ from the configuration and source paths")
      if identity != "distinct":
        raise InputError(f"unexpected output-path check result: {identity!r}")
      source_raw = await self.session.read_file(path)
      if "xlsx_path" in data:
        report = check_interval_load_workbook(data, source_raw)
      else:
        report = check_interval_load(data, source_raw.decode("utf-8"))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n"
          f"Comparison: {report['comparison']}\n{contents}"
      )
    if name == "extract_source_rows":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      if not isinstance(data, dict):
        raise ValueError("input must be a mapping")
      path = data.get("source_path")
      if not isinstance(path, str) or not path.strip():
        raise ValueError("source_path must be a non-empty string")
      source = await self.session.read_file(path)
      report = extract_source_rows(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "measure_dxf_routes":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      if not isinstance(data, dict):
        raise ValueError("input must be a mapping")
      path = data.get("source_path")
      if not isinstance(path, str) or not path.strip():
        raise ValueError("source_path must be a non-empty string")
      source = await self.session.read_file(path)
      report = measure_dxf_routes(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "check_route_coverage":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      paths = route_coverage_source_paths(data)
      sources = {path: await self.session.read_file(path) for path in paths}
      report = check_route_coverage(data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n"
                  f"Coverage: {report['coverage']}\n{contents}")
    if name == "find_symbol_candidates":
      from engineering.common.validation import mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      template_path = text(data.get("template_path"), "template_path")
      plan_path = text(data.get("plan_path"), "plan_path")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in (args["input_path"], template_path, plan_path)
      }:
        raise InputError("output_path must differ from the input and image paths")
      template = await self.session.read_file(template_path)
      plan = await self.session.read_file(plan_path)
      report = find_symbol_candidates(data, template, plan)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n"
                  f"Candidates: {len(report['candidates'])}; truncated: {report['truncated']}\n"
                  f"Nearby suppressed peaks: {len(report['suppressed_nearby_peaks'])}; "
                  f"truncated: {report['suppressed_nearby_peaks_truncated']}\n{contents}")
    if name == "check_equipment_list":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      if not isinstance(data, dict):
        raise ValueError("input must be a mapping")
      path = data.get("xlsx_path")
      if not isinstance(path, str) or not path.strip():
        raise ValueError("xlsx_path must be a non-empty string")
      workbook = await self.session.read_file(path)
      report = check_equipment_list(data, workbook)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{contents}"
      )
    if name == "check_raceway_circuit":
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = check_raceway_circuit(data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n"
          f"Ampacity: {report['ampacity_comparison']}; "
          f"circuit voltage drop: {report['circuit_drop_comparison']}; "
          f"cumulative voltage drop: {report['cumulative_drop_comparison']}\n"
          f"{contents}"
      )
    if name in ("analyze_conveyance_geometry", "review_conveyance_coverage"):
      from engineering.common.validation import mapping, text
      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source_key = "source_path" if name == "analyze_conveyance_geometry" else "workbook_path"
      source_path = text(data.get(source_key), source_key)
      report_path = (text(data["report_path"], "report_path")
                     if name == "review_conveyance_coverage" and "report_path" in data else None)
      protected = [args["input_path"], source_path] + ([report_path] if report_path else [])
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in protected
      }:
        raise InputError("output_path must differ from input and source paths")
      source = await self.session.read_file(source_path)
      report_source = await self.session.read_file(report_path) if report_path else None
      report = (analyze_conveyance_geometry(data, source) if name == "analyze_conveyance_geometry"
                else review_conveyance_coverage(data, source, report_source))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name in ("calculate_short_circuit", "calculate_photometric_room", "calculate_photometric_project"):
      from engineering.common.validation import mapping, sequence, text
      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      paths = []
      if name == "calculate_photometric_room":
        paths = [text(data.get("photometric_path"), "photometric_path")]
      elif name == "calculate_photometric_project":
        for row in sequence(data.get("rooms"), "rooms"):
          calculation = mapping(mapping(row, "room").get("calculation"), "room.calculation")
          paths.append(text(calculation.get("photometric_path"), "photometric_path"))
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in [args["input_path"], *paths]
      }:
        raise InputError("output_path must differ from the input and source paths")
      if name == "calculate_short_circuit":
        report = calculate_short_circuit(data)
      elif name == "calculate_photometric_room":
        report = calculate_photometric_room(data, await self.session.read_file(paths[0]))
      else:
        sources = {path: await self.session.read_file(path) for path in set(paths)}
        report = calculate_photometric_project(data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name in ("inspect_ufgs", "review_ufgs_decisions", "review_ufgs_flags", "create_ufgs_docx",
                "extract_electrical_ifc", "review_spec_package", "check_generator_steps"):
      from engineering.common.validation import mapping, text
      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      input_paths = [args["input_path"]]
      if name != "check_generator_steps":
        source_key = "archive_path" if name == "review_spec_package" else "source_path"
        source_path = text(data.get(source_key), source_key)
        input_paths.append(source_path)
      if name == "review_ufgs_flags":
        draft_path = text(data.get("draft_path"), "draft_path")
        input_paths.append(draft_path)
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in input_paths
      }:
        raise InputError("output_path must differ from the input and source paths")
      if name == "check_generator_steps":
        report = check_generator_steps(data)
      else:
        source = await self.session.read_file(source_path)
        if name == "create_ufgs_docx":
          contents = create_ufgs_docx(data, source)
          size = await self.session.write_file(args["output_path"], contents)
          return (f"Wrote {size} bytes to {args['output_path']}\n"
                  "Draft only; guide choices, numbering, engineering and completeness require review.")
        if name == "review_ufgs_flags":
          report = review_ufgs_flags(data, source, await self.session.read_file(draft_path))
        else:
          checks = {"inspect_ufgs": inspect_ufgs, "review_ufgs_decisions": review_ufgs_decisions,
                    "extract_electrical_ifc": extract_electrical_ifc,
                    "review_spec_package": review_spec_package}
          report = checks[name](data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "create_conveyance_workbook":
      from engineering.common.validation import mapping, text
      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      template = await self.session.read_file(text(data.get("template_path"), "template_path"))
      contents = create_conveyance_workbook(data, template)
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              "Checker status: partial; supplied records and formulas require independent review, "
              "not a complete conveyance study.")
    if name == "aggregate_device_observations":
      from engineering.common.validation import mapping, text
      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source_path = None
      if "takeoff_reconciliation" in data:
        config = mapping(data["takeoff_reconciliation"], "takeoff_reconciliation")
        source_path = text(config.get("archive_path"), "takeoff_reconciliation.archive_path")
      protected = [args["input_path"]] + ([source_path] if source_path else [])
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in protected
      }:
        raise InputError("output_path must differ from input and source paths")
      source = await self.session.read_file(source_path) if source_path else None
      report = aggregate_device_observations(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name in ("check_duct_bank", "check_cable_tray", "check_cable_constraints", "calculate_cable_cost", "screen_raceway_candidates", "check_cable_project", "optimize_raceway_project", "optimize_shared_thermal_project", "check_voltage_drop_circuit", "check_common_cable_constraints", "check_ampacity_floor", "review_cable_full_fault", "check_grounding_baseline", "calculate_device_bom", "review_device_assembly", "check_cable_pull", "check_conveyance_route"):
      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      checks = {
          "check_duct_bank": check_duct_bank,
          "check_cable_tray": check_cable_tray,
          "check_cable_constraints": check_cable_constraints,
          "calculate_cable_cost": calculate_cable_cost,
          "screen_raceway_candidates": screen_raceway_candidates,
          "check_cable_project": check_cable_project,
          "optimize_raceway_project": optimize_raceway_project,
          "optimize_shared_thermal_project": optimize_shared_thermal_project,
          "check_voltage_drop_circuit": check_voltage_drop_circuit,
          "check_cable_pull": check_cable_pull,
          "check_conveyance_route": check_conveyance_route,
          "check_common_cable_constraints": check_common_cable_constraints,
          "check_ampacity_floor": check_ampacity_floor,
          "review_cable_full_fault": review_cable_full_fault,
          "check_grounding_baseline": check_grounding_baseline,
          "calculate_device_bom": calculate_device_bom,
          "review_device_assembly": review_device_assembly,
      }
      report = checks[name](data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      review_summary = (f"Assembly review: {report['assembly_review_summary']['comparison']}; "
                        f"issues: {report['assembly_review_summary']['issues']}\n"
                        if name == "calculate_device_bom" else "")
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{review_summary}{contents}"
      )
    raise ValueError(f"unregistered electrical tool: {name}")
