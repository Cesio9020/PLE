"""Tool schemas and dispatch for electrical."""

from __future__ import annotations

import asyncio
import json
import posixpath
import shlex
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError
from harness_tools.definition import tool
from engineering.electrical.interconnection.interval_load import check_interval_load, check_interval_load_workbook
from engineering.electrical.cable_design.raceway_circuit import check_raceway_circuit
from engineering.electrical.cable_design.cable_constraints import check_cable_constraints
from engineering.electrical.cable_design.voltage_drop import check_voltage_drop_circuit
from engineering.electrical.cable_design.cable_pulling import check_cable_pull
from engineering.electrical.cable_design.route_lengths import measure_dxf_routes
from engineering.electrical.specifications.ufgs import (
    inspect_ufgs, create_ufgs_docx, review_ufgs_decisions, review_ufgs_flags,
)
from engineering.electrical.specifications.ifc_extract import extract_electrical_ifc
from engineering.electrical.specifications.generator_steps import check_generator_steps
from engineering.electrical.specifications.short_circuit import calculate_short_circuit
from engineering.electrical.specifications.photometric import calculate_photometric_project
from engineering.electrical.cable_design.thermal_installations import check_cable_tray, check_duct_bank

TOOLS = [
    tool(
        "check_interval_load",
        "Compare capacity in kW against the observed minimum from a fixed-local-clock interval load "
        "CSV (timestamp,load_kw) or XLSX sheet/column/row range (literal timestamps and numeric kW, no "
        "formulas). Requires period_start/period_end_exclusive, cadence_minutes, daytime window bounds, "
        "exclusions with confirmation/evidence, and source/criteria evidence. Missing capacity withholds "
        "comparison while reporting observed minimum; missing intervals block a pass but confirmed eligible "
        "readings below capacity establish failure. Fixed clock only (no DST); does not approve "
        "interconnection. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to interval-review YAML."},
        output_path={"type": "string", "description": "JSON report path; must be a different file from the YAML and data source."},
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
        "Screen both directions of a 1- to 4-cable conduit pull using supplied horizontal sections, "
        "vertical straights, exact Rifenburg/Southwire vertical bends (vertical_bend_exact), or "
        "explicitly approximate vertical bends (vertical_bend_approx). Read engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to cable-pulling YAML."},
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
        "calculate_short_circuit",
        "Calculate three-phase bolted-fault currents for a supplied radial network (including transformers, "
        "cables, busways, reactors, motor contributions, and optional closed-transition parallel dual-source "
        "ties). Missing motor and rating inputs are flagged without blocking independent results. "
        "Read engineering/electrical/README.md for scope.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to fault study YAML."},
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
        "measure_dxf_routes",
        "Measure selected straight-segment DXF route layers; missing vertical lengths, "
        "allowances or evidence leave full lengths unknown. Read engineering/electrical/README.md "
        "for supported geometry and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to route-measurement YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_arc_flash_ieee1584",
        "Calculate bus-by-bus arc-flash arcing current (100% and reduced), incident energy "
        "(cal/cm^2 and J/cm^2), arc-flash boundary distance, and NFPA 70E PPE categories per "
        "IEEE 1584-2002, IEEE 1584-2018 (VCB/VCBB/HCB/VOA/HOA & enclosure CF), and Ralph Lee (>15 kV). "
        "See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to arc-flash study YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_harmonics_and_protection",
        "Check IEEE 519-2022 PCC voltage/current harmonics (THD, TDD, K-factor, passive filter & "
        "parallel resonance), IEEE C37.112 / IEC 60255 50/50ST(LSIG)/51 relay TCC coordination (CTI sweep), "
        "87T differential/inrush, IEEE C57.13 CT saturation, and UL 1449 SPD cascades. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to harmonics / protection / SPD YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "size_ups_battery_and_dc_feeder",
        "Size VRLA or Li-ion UPS/substation battery strings (IEEE 485/1184 constant or multi-step duty "
        "cycles, charger recharge amps, H2 evolution) and 2-way DC feeder voltage drop to inverter cutoff, "
        "and/or compare Static UPS vs. DRUPS NPV TCO. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to UPS battery / TCO YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_phase_balance_and_pue",
        "Check 3-phase A/B/C busway/RPP load balancing (normal and N-1 dual-corded failover, neutral "
        "current, optional greedy rebalancing), ISO/IEC 30134-2 PUE/DCiE meter closure, and Al-vs-Cu "
        "feeder / transformer I^2R loss capitalization. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to phase-balance / PUE / loss YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_backup_fuel_runtime",
        "Compute exact horizontal/vertical cylindrical and rectangular bulk/day fuel-tank usable "
        "volume (deducting unusable bottom heel, pump cutout, and top ullage) against generator fuel "
        "consumption curves to verify autonomous runtime hours. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to backup fuel runtime YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_substation_ground_grid_ieee80",
        "Calculate AC substation earth-grid resistance (Sverak), GPR, mesh voltage Em, step voltage Es, "
        "surface-layer derating Cs, 50/70 kg tolerable touch/step limits, and Onderdonk conductor sizing "
        "per IEEE 80-2013. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to IEEE 80 ground-grid YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_lightning_protection_iec62305",
        "Check IEC 62305-3 External Lightning Protection System (LPL I-IV) rolling-sphere protection "
        "sag/height and mast radius, separation distance s = ki*kc*l/km, roof mesh size, and "
        "down-conductor perimeter spacing. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to IEC 62305-3 LPS YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "analyze_dc_rack_power_and_bbu",
        "Compare high-density AC/DC rack architectures (54 VDC, ±400 V, 800 VDC, 415 VAC line current, "
        "conversion & I^2R losses, copper mass) and/or audit rack power-shelf N+M redundancy, DC busbar "
        "ampacity, and BBU hold-up ride-through vs. generator transfer time. See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to DC rack / BBU YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_neutral_emi_and_insulation",
        "Check triplen-harmonic neutral current & IEEE C57.110 transformer K-factor derating, 2-D "
        "phasor Biot-Savart magnetic-field EMI flux density (uT/mG) & minimum separation clearance, and "
        "ANSI/NETA ATS-2025 temperature- & run-length-corrected Megger insulation resistance / PI / DAR. "
        "See engineering/electrical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to neutral / EMI / NETA IR YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
]


async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    read_bytes = getattr(self, "read_bytes", self.session.read_file)
    if name == "check_interval_load":
      raw = await read_bytes(args["input_path"])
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
      source_raw = await read_bytes(path)
      if "xlsx_path" in data:
        report = await asyncio.to_thread(check_interval_load_workbook, data, source_raw)
      else:
        report = await asyncio.to_thread(check_interval_load, data, source_raw.decode("utf-8"))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n"
          f"Comparison: {report['comparison']}\n{contents}"
      )
    if name == "measure_dxf_routes":
      raw = await read_bytes(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      if not isinstance(data, dict):
        raise ValueError("input must be a mapping")
      path = data.get("source_path")
      if not isinstance(path, str) or not path.strip():
        raise ValueError("source_path must be a non-empty string")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(args["input_path"])),
          posixpath.normpath(self.path(path)),
      }:
        raise InputError("output_path must differ from input_path and source_path")
      source = await read_bytes(path)
      report = await asyncio.to_thread(measure_dxf_routes, data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name == "check_raceway_circuit":
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      report = await asyncio.to_thread(check_raceway_circuit, data)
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
    if name in ("calculate_short_circuit", "calculate_photometric_project"):
      from engineering.common.validation import mapping, sequence, text
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from the input and source paths")
      raw = await read_bytes(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      paths = []
      if name == "calculate_photometric_project":
        for row in sequence(data.get("rooms"), "rooms"):
          calculation = mapping(mapping(row, "room").get("calculation"), "room.calculation")
          paths.append(text(calculation.get("photometric_path"), "photometric_path"))
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in [args["input_path"], *paths]
      }:
        raise InputError("output_path must differ from the input and source paths")
      if name == "calculate_short_circuit":
        report = await asyncio.to_thread(calculate_short_circuit, data)
      else:
        sources = {path: await read_bytes(path) for path in set(paths)}
        report = await asyncio.to_thread(calculate_photometric_project, data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name in ("inspect_ufgs", "review_ufgs_decisions", "review_ufgs_flags", "create_ufgs_docx",
                "extract_electrical_ifc", "check_generator_steps"):
      from engineering.common.validation import mapping, text
      raw = await read_bytes(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      input_paths = [args["input_path"]]
      if name != "check_generator_steps":
        source_path = text(data.get("source_path"), "source_path")
        input_paths.append(source_path)
      if name == "review_ufgs_flags":
        draft_path = text(data.get("draft_path"), "draft_path")
        input_paths.append(draft_path)
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in input_paths
      }:
        raise InputError("output_path must differ from the input and source paths")
      if name == "check_generator_steps":
        report = await asyncio.to_thread(check_generator_steps, data)
      else:
        read_bytes = getattr(self, "read_bytes", self.session.read_file)
        source = await read_bytes(source_path)
        if name == "create_ufgs_docx":
          contents = await asyncio.to_thread(create_ufgs_docx, data, source)
          size = await self.session.write_file(args["output_path"], contents)
          return (f"Wrote {size} bytes to {args['output_path']}\n"
                  "Draft only; guide choices, numbering, engineering and completeness require review.")
        if name == "review_ufgs_flags":
          draft_raw = await read_bytes(draft_path)
          report = await asyncio.to_thread(review_ufgs_flags, data, source, draft_raw)
        else:
          checks = {"inspect_ufgs": inspect_ufgs, "review_ufgs_decisions": review_ufgs_decisions,
                    "extract_electrical_ifc": extract_electrical_ifc}
          report = await asyncio.to_thread(checks[name], data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n{contents}")
    if name in ("check_duct_bank", "check_cable_tray", "check_cable_constraints",
                "check_voltage_drop_circuit", "check_cable_pull"):
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      checks = {
          "check_duct_bank": check_duct_bank,
          "check_cable_tray": check_cable_tray,
          "check_cable_constraints": check_cable_constraints,
          "check_voltage_drop_circuit": check_voltage_drop_circuit,
          "check_cable_pull": check_cable_pull,
      }
      report = await asyncio.to_thread(checks[name], data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{contents}"
      )
    if name in (
        "calculate_arc_flash_ieee1584",
        "check_harmonics_and_protection",
        "size_ups_battery_and_dc_feeder",
        "check_phase_balance_and_pue",
        "check_backup_fuel_runtime",
        "calculate_substation_ground_grid_ieee80",
        "check_lightning_protection_iec62305",
        "analyze_dc_rack_power_and_bbu",
        "check_neutral_emi_and_insulation",
    ):
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      if name == "calculate_arc_flash_ieee1584":
        from engineering.electrical.power_systems.arc_flash import calculate_arc_flash_ieee1584 as calculate
      elif name == "check_harmonics_and_protection":
        from engineering.electrical.power_systems.harmonics_protection import check_harmonics_and_protection as calculate
      elif name == "size_ups_battery_and_dc_feeder":
        from engineering.electrical.power_systems.ups_battery_dc import size_ups_battery_and_dc_feeder as calculate
      elif name == "check_phase_balance_and_pue":
        from engineering.electrical.power_systems.phase_balance_pue import check_phase_balance_and_pue as calculate
      elif name == "check_backup_fuel_runtime":
        from engineering.electrical.power_systems.fuel_runtime import check_backup_fuel_runtime as calculate
      elif name == "calculate_substation_ground_grid_ieee80":
        from engineering.electrical.power_systems.ground_grid_ieee80 import calculate_substation_ground_grid_ieee80 as calculate
      elif name == "check_lightning_protection_iec62305":
        from engineering.electrical.power_systems.lightning_iec62305 import check_lightning_protection_iec62305 as calculate
      elif name == "analyze_dc_rack_power_and_bbu":
        from engineering.electrical.power_systems.dc_rack_bbu import analyze_dc_rack_power_and_bbu as calculate
      else:
        from engineering.electrical.power_systems.neutral_emi_neta import check_neutral_emi_and_insulation as calculate
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{contents}"
      )
    raise ValueError(f"unregistered electrical tool: {name}")
