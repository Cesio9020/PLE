"""Tool schemas and dispatch for mechanical."""

from __future__ import annotations

import json
import posixpath
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError
from harness_tools.definition import tool

TOOLS = [
    tool(
        "review_mep_routes",
        "Screen caller-supplied orthogonal MEP centerlines, or limited candidate axes extracted from selected "
        "IFC4 flow segments, for geometric connectivity candidates and optional independently "
        "transcribed drawing-entry proximity with optional source-image observation records and selected IFC "
        "port topology, optional port-to-axis-endpoint and selected port-face overlap screens, body vertical-envelope comparisons, and analytic plan-distance row coverage "
        "in IFC mode; or row coverage, elevation bands, "
        "candidate AABB overlaps and optional CRAH, headroom, separation, PDU and sprinkler screens "
        "in caller-supplied centerline mode. "
        "Inferred IFC axes and proximity do not prove joints or connectivity. "
        "Not a solid-clash, code or complete routing check. See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to MEP routing review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "analyze_cfd_log",
        "Summarize selected printed OpenFOAM initial residuals and compare a caller-supplied observed "
        "period with a supplied plume correlation, flagging missing inputs; pseudo-time is not physical time. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to CFD log review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "review_cfd_configuration",
        "Compare explicit rules with supported top-level scalar OpenFOAM dictionary entries, flagging missing rule inputs. "
        "Does not inspect the whole case or establish compliance. See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to configuration review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "review_cfd_mesh",
        "Compare caller-transcribed mesh identity and turbulence treatments, calculate LES plume "
        "resolution and optional TKE checks, flagging missing band and TKE inputs. "
        "Does not verify a RANS run or validate physics. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to CFD mesh review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "estimate_cfd_runtime",
        "Scale a caller-supplied benchmark and separately track required conditions, time-step and "
        "Courant margins, flagging missing inputs. Reports serial matrix wall time and uncertainty; not a guaranteed cost. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to CFD runtime estimate YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "analyze_fire_timeseries",
        "Interpolate first observed crossings of caller-supplied temperature-rise criteria in a CSV, "
        "with explicit time and temperature units and source hash. Flags missing criterion inputs; "
        "does not infer governance from incomplete criteria. No extrapolation or certification. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to fire time-series YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "compare_fire_validation",
        "Compare a supplied simulation prediction with a test value, signed error, RSS uncertainty "
        "and supplied acceptance criterion; flags missing inputs and leaves dependent comparisons unevaluated. "
        "A known-component RSS subtotal is not complete uncertainty when components are missing. "
        "Amendment documentation is caller-asserted, not verified. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to validation comparison YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "review_fire_assembly",
        "Compare caller-transcribed test, model and certification assembly attributes and source references. "
        "Optionally identify the model scope and a required-attribute list; missing, different or incomparable "
        "attributes are flagged, and agreement is unverified. "
        "See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to assembly evidence YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "check_cooling_roof_layout",
        "Check supplied rectangular tower layouts against equipment and framing zones, "
        "average support load, intake, obstruction, cell and basin clearances. "
        "Missing inventories, load inputs or clearance criteria are flagged; independent checks still run. "
        "Read engineering/mechanical/README.md for scope and limitations.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to roof layout YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "check_cooling_design",
        "Check coupled full-fan design and one-cell-out cooling conditions, equipment "
        "flow limits and supplied average roof-support pressures. Missing support inputs "
        "are flagged without blocking cooling checks. Read engineering/"
        "mechanical/README.md for inputs and limitations; not design approval.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to cooling design-check YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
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
        "check_cooling_plant_limits",
        "Compare annual cooling-plant makeup and peak coincident demand plus separately "
        "simulated 24-hour design-day makeup and blowdown against supplied limits. "
        "Missing limits are flagged without blocking other comparisons. "
        "Read engineering/mechanical/README.md for YAML and limitations. Does not "
        "establish design compliance.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to plant limit-check YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "review_equipment_rental",
        "Apportion caller-supplied equipment daily rates across circuit activities using 24-hour "
        "calendar days, merging same-circuit overlap and flagging simultaneous cross-circuit use. "
        "Missing rates or activity times are flagged while independent calculations continue. "
        "Does not verify schedule completeness or equipment availability. See engineering/mechanical/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to rental review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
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
        "Calculate the present value of explicitly supplied cooling-system alternatives. "
        "YAML requires study_years, discount_rate (decimal annual rate), dollar_basis "
        "('real' or 'nominal'), evidence, and alternatives. Each alternative requires "
        "id, evidence, initial_cost_usd, periods, and events. Each period requires "
        "start_year, end_year, electricity_kwh, electricity_usd_per_kwh, water_m3, "
        "water_usd_per_m3, maintenance_usd, other_usd, and evidence; periods must cover "
        "every year exactly once. Optional wastewater and demand fields can be omitted "
        "as complete groups to exclude those charges. Partial or null groups are reported "
        "as missing; known subtotals remain available while complete present value and "
        "savings are withheld. Optional basic_alternative_id selects an alternative to "
        "calculate net savings. "
        "Each event requires year, kind ('investment', 'replacement', "
        "'disposal', or 'salvage'), amount_usd, and evidence. Initial costs occur at year 0; annual "
        "costs and events occur at year end. Use verified values in the stated dollar "
        "basis, with escalation already reflected in periods. This does not size a "
        "system, verify costs or establish project compliance.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to evidence-backed life-cycle cost YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    if name == "review_mep_routes":
      from engineering.common.validation import mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source = text(data["ifc_path"], "ifc_path") if "ifc_path" in data else None
      output = posixpath.normpath(self.path(args["output_path"]))
      protected = [args["input_path"]] + ([source] if source is not None else [])
      observation_raw = None
      image_paths = []
      if "drawing_observations" in data:
          if source is None:
              raise InputError("drawing_observations requires IFC mode")
          from engineering.common.visual_geometry.drawing_observations import drawing_source_paths

          options = mapping(data["drawing_observations"], "drawing_observations")
          observation_path = text(options.get("path"), "drawing_observations.path")
          observation_raw = await self.session.read_file(observation_path)
          image_paths = drawing_source_paths(yaml.safe_load(observation_raw.decode("utf-8")))
          if len(image_paths) > 10:
              raise InputError("drawing_observations supports at most 10 source images")
          protected.extend([observation_path, *image_paths])
      if output in {posixpath.normpath(self.path(path)) for path in protected}:
          raise InputError("output_path must differ from the input and source paths")
      if source is not None:
          from engineering.mechanical.mep_ifc_routes import review_ifc_mep_routes
          images = None
          if observation_raw is not None:
              images = {}
              size = 0
              for path in image_paths:
                  image = await self.session.read_file(self.path(path))
                  size += len(image)
                  if size > 30_000_000:
                      raise InputError("drawing observation images exceed the 30 MB combined limit")
                  images[path] = image
          report = review_ifc_mep_routes(data, await self.session.read_file(source), observation_raw, images)
      else:
          from engineering.mechanical.mep_routing import review_mep_routes
          report = review_mep_routes(data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      summary = "Checker status: partial; connectivity and clash candidates require independent review.\n"
      if source is not None and report["port_topology"] is not None:
          topology = report["port_topology"]
          summary += (f"Port topology: {len(topology['ports'])} selected ports; "
                      f"{len(topology['products_without_ports'])} selected products without ports; "
                      f"{len(topology['connections'])} IFC port pairs.\n")
          summary += f"Entry-port comparison: {report['entry_port_comparison']['status']}.\n"
      if source is not None and report["drawing_observation_review"] is not None:
          summary += f"Drawing observation review: {report['drawing_observation_review']['status']}.\n"
      if source is not None and "vertical_envelope" in report:
          summary += f"Vertical envelope comparison: {report['vertical_envelope']['comparison']}.\n"
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"{summary}{contents}")
    if name in {"analyze_cfd_log", "review_cfd_configuration", "review_cfd_mesh", "estimate_cfd_runtime"}:
      from engineering.common.validation import mapping, text
      from engineering.mechanical.cfd_review import (
          analyze_cfd_log, estimate_cfd_runtime, review_cfd_configuration, review_cfd_mesh,
      )

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source_key = {"analyze_cfd_log": "log_path", "review_cfd_configuration": "dictionary_path"}.get(name)
      protected = [args["input_path"]]
      source_path = None
      if source_key is not None:
          source_path = text(data.get(source_key), source_key)
          protected.append(source_path)
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(path)) for path in protected}:
          raise InputError("output_path must differ from the input and source paths")
      if name == "analyze_cfd_log":
          if source_path is None:
              raise InputError("log_path is required")
          report = analyze_cfd_log(data, await self.session.read_file(source_path))
      elif name == "review_cfd_configuration":
          if source_path is None:
              raise InputError("dictionary_path is required")
          report = review_cfd_configuration(data, await self.session.read_file(source_path))
      elif name == "review_cfd_mesh":
          report = review_cfd_mesh(data)
      else:
          report = estimate_cfd_runtime(data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; sources and engineering applicability require review.\n"
                  f"{contents}")
    if name in {"analyze_fire_timeseries", "compare_fire_validation", "review_fire_assembly"}:
      from engineering.common.validation import mapping, text
      from engineering.mechanical.fire_validation import (
          analyze_fire_timeseries, compare_fire_validation, review_fire_assembly,
      )

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      protected = [args["input_path"]]
      if name == "analyze_fire_timeseries":
          source_path = text(data.get("series_path"), "series_path")
          protected.append(source_path)
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(path)) for path in protected}:
          raise InputError("output_path must differ from the input and source paths")
      if name == "analyze_fire_timeseries":
          report = analyze_fire_timeseries(data, await self.session.read_file(source_path))
      elif name == "compare_fire_validation":
          report = compare_fire_validation(data)
      else:
          report = review_fire_assembly(data)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      coverage = (f" Assembly coverage: {report['coverage']['comparison']}; "
                  f"missing attributes: {report['coverage']['missing_attributes']}.\n"
                  if name == "review_fire_assembly" else "")
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; sources and engineering applicability require review.\n"
                  f"{coverage}{contents}")
    if name == "calculate_chiller_eir":
      from engineering.common.validation import check_keys, mapping, text
      from engineering.mechanical.hvac.chiller_eir import calculate_chiller_eir

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      keys = {"idf_path", "object_name", "leaving_chilled_water_c", "entering_condenser_water_c", "load_w"}
      check_keys(data, keys, keys | {"small_load_w"}, "input")
      idf_path = text(data["idf_path"], "idf_path")
      idf_bytes = await self.session.read_file(idf_path)
      report = calculate_chiller_eir(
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

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      coefficient_path = text(data.get("coefficient_path"), "coefficient_path")
      coefficients = await self.session.read_file(coefficient_path)
      chiller_bytes = None
      if "chiller_model" in data:
          chiller_data = mapping(data["chiller_model"], "chiller_model")
          chiller_path = text(chiller_data.get("idf_path"), "chiller_model.idf_path")
          chiller_bytes = await self.session.read_file(chiller_path)
      report = calculate_york_tower_annual(data, coefficients, chiller_bytes)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Annual scenario analysis only; verify inputs, assumptions and engineering suitability.\n"
          f"{contents}"
      )
    if name == "check_cooling_roof_layout":
      from engineering.mechanical.cooling_towers.roof_layout import check_cooling_roof_layout

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = check_cooling_roof_layout(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify sources and all unchecked design requirements.\n"
          f"{contents}"
      )
    if name == "check_cooling_design":
      from engineering.common.validation import mapping, text
      from engineering.mechanical.cooling_towers.design_checks import check_cooling_design

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      coefficients = await self.session.read_file(text(data.get("coefficient_path"), "coefficient_path"))
      chiller = await self.session.read_file(text(data.get("chiller_path"), "chiller_path"))
      report = check_cooling_design(data, coefficients, chiller)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify sources and all unchecked design requirements.\n"
          f"{contents}"
      )
    if name == "review_equipment_rental":
      from engineering.mechanical.pcw_flushing.equipment_rental import review_equipment_rental

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = review_equipment_rental(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: partial\n{contents}")
    if name == "check_pcw_flush_hydraulics":
      from engineering.mechanical.pcw_flushing.hydraulics import check_pcw_flush_hydraulics

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = check_pcw_flush_hydraulics(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: {report['status']}\n"
                  f"Hydraulic screen: {report['hydraulic_screen']}\n{contents}")
    if name == "check_cooling_plant_limits":
      from engineering.common.validation import mapping, text
      from engineering.mechanical.cooling_towers.plant_limits import check_cooling_plant_limits

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      annual_path = text(data.get("annual_report_path"), "annual_report_path")
      day_path = text(data.get("design_day_report_path"), "design_day_report_path")
      annual = json.loads(await self.session.read_file(annual_path))
      day = json.loads(await self.session.read_file(day_path))
      report = check_cooling_plant_limits(data, annual, day)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Verify sources and all unchecked design requirements.\n"
          f"{contents}"
      )
    if name == "calculate_federal_cooling_lcc":
      from engineering.common.validation import mapping, sequence, text
      from engineering.mechanical.cooling_towers.federal_cooling_lcc import calculate_federal_cooling_lcc

      raw = await self.session.read_file(args["input_path"])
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
      workbook = await self.session.read_file(workbook_path)
      annual_reports = {}
      for index, raw_item in enumerate(sequence(data.get("alternatives"), "alternatives")):
          item = mapping(raw_item, f"alternatives[{index}]")
          if item.get("annual_report_path") is None:
              continue
          path = text(item["annual_report_path"], f"alternatives[{index}].annual_report_path")
          if path not in annual_reports:
              annual_reports[path] = json.loads(await self.session.read_file(path))
      report = calculate_federal_cooling_lcc(data, workbook, annual_reports)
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

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      workbook_path = text(data.get("workbook_path"), "workbook_path")
      workbook = await self.session.read_file(workbook_path)
      report = calculate_federal_factor_report(data, workbook)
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

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      coefficient_path = text(data.get("coefficient_path"), "coefficient_path")
      coefficients = await self.session.read_file(coefficient_path)
      report = calculate_york_tower_point(data, coefficients)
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

      raw = await self.session.read_file(args["input_path"])
      report = calculate_cooling_tower_lcc(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial\n"
          "Discounted listed costs only; verify inputs and engineering suitability.\n"
          f"{contents}"
      )
    raise ValueError(f"unregistered mechanical tool: {name}")
