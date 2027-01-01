"""Tool schemas and dispatch for mechanical."""

from __future__ import annotations

import asyncio
import json
import posixpath
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError
from harness_tools.definition import tool

TOOLS = [
    tool(
        "check_pcw_flush_hydraulics",
        "Screen one caller-reconstructed cooling-water circuit using a selected flow, explicit velocity "
        "criterion, viscosity, lift, line dimensions and roughness, component bypasses and parallel skid "
        "curves, hose and strainer data. Calculates leg velocities, Darcy/Colebrook head, volumes and "
        "individual skid duty without curve extrapolation. This project method sums only single-leg main "
        "lines, assumes equal flow sharing and applies component rated drops at total circuit flow. "
        "Missing source references are reported and qualify the hydraulic screen; source validity, topology, "
        "pressure ratings, power, filtration and safety are not verified. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to flushing hydraulics YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "calculate_federal_cooling_lcc",
        "Price annual tower reports using a caller-selected water method, electricity, demand, "
        "makeup, blowdown and treatment rates; apply NIST DOE factors and listed capital "
        "events, and compare to a supplied basic design. Missing annual reports are flagged; "
        "other complete alternatives can still be priced. Read engineering/mechanical/"
        "README.md for the YAML and limitations. Does not select a compliant design.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to federal cooling cost request YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_federal_factors",
        "Calculate DOE present-value factors from a supplied NIST annual supplement XLSX "
        "for an explicitly chosen energy row, operating-year interval, water escalation "
        "and optional single-cost years. Read engineering/mechanical/README.md for "
        "the required YAML and limitations. Does not determine project eligibility.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to factor request YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_chiller_eir",
        "Calculate one water-cooled electric EIR chiller operating point from an IDF "
        "dataset and supplied temperatures and cooling load; missing small-load threshold "
        "withholds dependent false load and heat rejection. Read engineering/mechanical/"
        "README.md for YAML and limitations. Does not determine equipment compliance.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to chiller point YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_york_tower_annual",
        "Calculate annual cooling-tower scenario results, including cell staging, "
        "YorkCalc temperatures, cubic fan power and fixed-curve pump power. Optional "
        "reset control calculates fan operation; optional chiller_model couples "
        "electric EIR chillers to tower scenarios; optional water_balance estimates "
        "water use using an explicitly selected and evidenced method; optional heat_balance_review compares "
        "supplied cooling loads and compressor power with modeled rejection under an explicit balance. Read engineering/mechanical/"
        "README.md for YAML and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to annual tower scenario YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_york_tower_point",
        "Calculate a single YorkCalc cooling-tower point from a supplied IDF coefficient "
        "object, heat rejection, water and air flows, and wet bulb; missing operating inputs "
        "leave dependent results unknown. Read "
        "engineering/mechanical/README.md for YAML and limits. It does not simulate "
        "controls, chiller performance, water use, annual performance or compliance.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to tower-point YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "calculate_cooling_tower_lcc",
        "Calculate present value and net savings (against optional basic_alternative_id) for explicitly "
        "supplied cooling-system alternatives over study_years at discount_rate in real or nominal dollars. "
        "Reads YAML with initial_cost_usd (year 0), contiguous annual periods (electricity, water, "
        "maintenance, other, and optional wastewater/demand groups), and year-end events (investment, "
        "replacement, disposal, salvage). Partial/null optional groups retain known subtotals while "
        "withholding complete PV/savings. Does not size equipment or establish compliance. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to evidence-backed life-cycle cost YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "analyze_airside_psychrometrics_and_duct",
        "Analyze ASHRAE moist-air psychrometrics and CRAH coil capacity/condensate, CHW flow and N+1 "
        "fan-wall power, switchgear/transformer vault ventilation, louver free area and spot coolers, "
        "duct/exhaust pressure drop, floor tile schedules, and IEC weather-bin energy/water. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to air-side HVAC / psychrometrics / duct YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "size_heat_exchanger_and_hydronic_loop",
        "Size counterflow/parallel plate heat exchangers (LMTD/e-NTU, glycol/PAO/ester/fluorocarbon "
        "dielectric flows, booster heat pump), ASHRAE bladder expansion & buffer tanks, multi-branch "
        "parallel CDU/immersion/RDHx manifold balancing Cv, and pump affinity TAB / NPSHa. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to plate HX / hydronic / pump YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "analyze_water_hammer_and_chemistry",
        "Analyze pipe-riser transient water hammer (Korteweg wave speed, Joukowsky surge pressure, "
        "critical reflection time, polytropic bladder surge-vessel sizing) and/or cooling-tower water "
        "chemistry (APHA 2330 B Langelier LSI, Ryznar RSI, and cycles-of-concentration mass balance). "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to water-hammer / cooling-chemistry YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "analyze_acoustics_and_attenuation",
        "Compute ISO 9613-2 8-octave-band (63-8000 Hz) outdoor acoustic propagation across multiple "
        "chillers, generators, louvers and cooling towers with geometric divergence, atmospheric absorption, "
        "Maekawa barrier diffraction, silencer insertion loss, and IEC 61672 A-weighted property-line dBA. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to outdoor acoustics YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_fire_suppression_and_smoke",
        "Check NFPA 2001 Annex C clean-agent & inert-gas (FK-5-1-12, HFC-227ea, IG-55, IG-541) enclosure "
        "hold time, flooding mass, and overpressure relief-vent area, NFPA 72 VESDA pipe transport/dilution, "
        "and NFPA 855 battery-room LFL exhaust ventilation. See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to clean-agent / VESDA / LFL ventilation YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "check_pipe_expansion_and_vibration",
        "Check ASME B31.3 / Kellogg pipe thermal growth, U-loop/L-bend leg sizing, slide-shoe seating "
        "and brace-gusset clearance, anchor thrust, and ASHRAE spring-isolator transmissibility, inertia "
        "bases and braided flex-connector lateral offset. See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to pipe expansion / vibration isolation YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "analyze_thermal_stackup_and_condensation",
        "Check GPU cold-plate thermal-resistance stack-up, sealed two-phase immersion pod NCG purging, "
        "condenser-loss ride-through and API 520 rupture-disc relief sizing, quick-disconnect orifice "
        "spray/drip-tray spill containment, dew-point pipe insulation, and side-stream filtration. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to cold-plate / immersion / condensation YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
    tool(
        "analyze_economizer_cascade_and_ashrae15",
        "Check multi-zone DOAS/MAU room pressure-cascade leakage balances, water-side economizer (WSE) "
        "full/integrated/chiller changeover bins, and ASHRAE 15/34 low-GWP A1/A2L refrigerant RCL charge "
        "limits and machinery-room emergency exhaust. See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to pressure-cascade / WSE / ASHRAE 15 YAML."},
        output_path={"type": "string", "description": "Path for JSON report."},
    ),
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    read_bytes = getattr(self, "read_bytes", self.session.read_file)
    if "input_path" in args and "output_path" in args:
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
    if name == "calculate_chiller_eir":
      from engineering.common.validation import check_keys, mapping, text
      from engineering.mechanical.hvac.chiller_eir import calculate_chiller_eir

      raw = await read_bytes(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      keys = {"idf_path", "object_name", "leaving_chilled_water_c", "entering_condenser_water_c", "load_w"}
      check_keys(data, keys, keys | {"small_load_w"}, "input")
      idf_path = text(data["idf_path"], "idf_path")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(args["input_path"])),
          posixpath.normpath(self.path(idf_path)),
      }:
        raise InputError("output_path must differ from input_path and idf_path")
      idf_bytes = await read_bytes(idf_path)
      report = await asyncio.to_thread(
          calculate_chiller_eir,
          idf_bytes, text(data["object_name"], "object_name"),
          data["leaving_chilled_water_c"], data["entering_condenser_water_c"],
          data["load_w"], small_load_w=data.get("small_load_w"),
      )
      report["source_path"] = idf_path
      report["status"] = "partial"
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Chiller point only; verify inputs and equipment limits.\n"
          f"{contents}"
      )
    if name == "calculate_york_tower_annual":
      from engineering.common.validation import mapping, text
      from engineering.mechanical.cooling_towers.york_tower_annual import calculate_york_tower_annual

      raw = await read_bytes(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      coefficient_path = text(data.get("coefficient_path"), "coefficient_path")
      protected = {
          posixpath.normpath(self.path(args["input_path"])),
          posixpath.normpath(self.path(coefficient_path)),
      }
      coefficients = await read_bytes(coefficient_path)
      chiller_bytes = None
      if "chiller_model" in data:
          chiller_data = mapping(data["chiller_model"], "chiller_model")
          chiller_path = text(chiller_data.get("idf_path"), "chiller_model.idf_path")
          protected.add(posixpath.normpath(self.path(chiller_path)))
          chiller_bytes = await read_bytes(chiller_path)
      if posixpath.normpath(self.path(args["output_path"])) in protected:
          raise InputError("output_path must differ from input, coefficient and chiller IDF paths")
      report = await asyncio.to_thread(calculate_york_tower_annual, data, coefficients, chiller_bytes)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Annual scenario analysis only; verify inputs, assumptions and engineering suitability.\n"
          f"{contents}"
      )
    if name == "check_pcw_flush_hydraulics":
      from engineering.mechanical.pcw_flushing.hydraulics import check_pcw_flush_hydraulics

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(check_pcw_flush_hydraulics, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n"
                  f"Hydraulic screen: {report['hydraulic_screen']}\n{contents}")
    if name == "calculate_federal_cooling_lcc":
      from engineering.common.validation import mapping, sequence, text
      from engineering.mechanical.cooling_towers.federal_cooling_lcc import calculate_federal_cooling_lcc

      raw = await read_bytes(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      request = mapping(data.get("factor_request"), "factor_request")
      workbook_path = text(request.get("workbook_path"), "factor_request.workbook_path")
      output = posixpath.normpath(self.path(args["output_path"]))
      protected_paths = {posixpath.normpath(self.path(args["input_path"])),
                         posixpath.normpath(self.path(workbook_path))}
      for index, raw_item in enumerate(sequence(data.get("alternatives"), "alternatives")):
          item = mapping(raw_item, f"alternatives[{index}]")
          if item.get("annual_report_path") is not None:
              path = text(item["annual_report_path"], f"alternatives[{index}].annual_report_path")
              protected_paths.add(posixpath.normpath(self.path(path)))
      if output in protected_paths:
          raise InputError("output_path must differ from input, workbook and annual report paths")
      workbook = await read_bytes(workbook_path)
      annual_reports = {}
      for index, raw_item in enumerate(sequence(data.get("alternatives"), "alternatives")):
          item = mapping(raw_item, f"alternatives[{index}]")
          if item.get("annual_report_path") is None:
              continue
          path = text(item["annual_report_path"], f"alternatives[{index}].annual_report_path")
          if path not in annual_reports:
              annual_reports[path] = json.loads(await read_bytes(path))
      report = await asyncio.to_thread(calculate_federal_cooling_lcc, data, workbook, annual_reports)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify sources, event schedules and design feasibility.\n"
          f"{contents}"
      )
    if name == "calculate_federal_factors":
      from engineering.common.validation import mapping, text
      from engineering.common.economics.federal_factor_report import calculate_federal_factor_report

      raw = await read_bytes(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      workbook_path = text(data.get("workbook_path"), "workbook_path")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(args["input_path"])),
          posixpath.normpath(self.path(workbook_path)),
      }:
        raise InputError("output_path must differ from input_path and workbook_path")
      workbook = await read_bytes(workbook_path)
      report = await asyncio.to_thread(calculate_federal_factor_report, data, workbook)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify the source, factor selections, timing and costs.\n"
          f"{contents}"
      )
    if name == "calculate_york_tower_point":
      from engineering.common.validation import mapping, text
      from engineering.mechanical.cooling_towers.york_tower import calculate_york_tower_point

      raw = await read_bytes(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      coefficient_path = text(data.get("coefficient_path"), "coefficient_path")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(args["input_path"])),
          posixpath.normpath(self.path(coefficient_path)),
      }:
        raise InputError("output_path must differ from input_path and coefficient_path")
      coefficients = await read_bytes(coefficient_path)
      report = await asyncio.to_thread(calculate_york_tower_point, data, coefficients)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Fixed tower point only; verify inputs and engineering suitability.\n"
          f"{contents}"
      )
    if name == "calculate_cooling_tower_lcc":
      from engineering.mechanical.cooling_towers.cooling_tower_lcc import calculate_cooling_tower_lcc

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate_cooling_tower_lcc, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Discounted listed costs only; verify inputs and engineering suitability.\n"
          f"{contents}"
      )
    if name in (
        "analyze_airside_psychrometrics_and_duct",
        "size_heat_exchanger_and_hydronic_loop",
        "analyze_water_hammer_and_chemistry",
        "analyze_acoustics_and_attenuation",
        "check_fire_suppression_and_smoke",
        "check_pipe_expansion_and_vibration",
        "analyze_thermal_stackup_and_condensation",
        "analyze_economizer_cascade_and_ashrae15",
    ):
      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      if name == "analyze_airside_psychrometrics_and_duct":
        from engineering.mechanical.airside_hvac import analyze_airside_psychrometrics_and_duct as calculate
      elif name == "size_heat_exchanger_and_hydronic_loop":
        from engineering.mechanical.hydronic_hx import size_heat_exchanger_and_hydronic_loop as calculate
      elif name == "analyze_water_hammer_and_chemistry":
        from engineering.mechanical.surge_and_chemistry import analyze_water_hammer_and_chemistry as calculate
      elif name == "analyze_acoustics_and_attenuation":
        from engineering.mechanical.acoustics import analyze_acoustics_and_attenuation as calculate
      elif name == "check_fire_suppression_and_smoke":
        from engineering.mechanical.fire_suppression import check_fire_suppression_and_smoke as calculate
      elif name == "check_pipe_expansion_and_vibration":
        from engineering.mechanical.pipe_stress_vibration import check_pipe_expansion_and_vibration as calculate
      elif name == "analyze_thermal_stackup_and_condensation":
        from engineering.mechanical.thermal_stackup import analyze_thermal_stackup_and_condensation as calculate
      else:
        from engineering.mechanical.economizer_cascade_ashrae15 import analyze_economizer_cascade_and_ashrae15 as calculate
      raw = await read_bytes(args["input_path"])
      report = await asyncio.to_thread(calculate, yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: {report['status']}\n{contents}"
      )
    raise ValueError(f"unregistered mechanical tool: {name}")
