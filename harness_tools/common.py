"""Tool schemas and dispatch for common."""

from __future__ import annotations

import asyncio
import json
import posixpath
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError
from harness_tools.definition import tool
from taskbridge import TaskError

TOOLS = [
    tool(
        "review_design_workflow",
        "Review a source-hashed design-verification ledger with explicit requirements, all declared cases, "
        "candidate observations and reviewed deliverable links. Reject unit mismatches and duplicate checks; "
        "do not select unverified or failed candidates by cost. Completeness is only relative to declared "
        "requirements; verification labels and engineering applicability require independent review.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to design workflow YAML/JSON."},
        output_path={"type": "string", "description": "Path for partial verification ledger JSON."},
    ),
    tool(
        "fill_review_template",
        "Create a draft by replacing uniquely identified simple paragraphs in a supplied "
        "Word template while preserving specified section headings and other package parts. "
        "Does not remove visual signatures or verify citations, content, signatures or approvals. "
        "See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to template-edit YAML."},
        output_path={"type": "string", "description": "Path for the new draft DOCX."},
    ),
    tool(
        "create_review_document",
        "Create an unsigned Word review from caller-authored sections and source references; "
        "include source file SHA-256 values. Does not verify cited claims, completeness, approvals, "
        "signatures or external actions. See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to review document YAML."},
        output_path={"type": "string", "description": "Path for the draft DOCX."},
    ),
    tool(
        "review_submission_package",
        "Review an explicitly supplied ZIP contract for required files, readable formats, workbook headers "
        "or key-value sheets, selected workbook row coverage (listed rows, or every combination of supplied "
        "key values) and literal numeric comparisons, "
        "and required top-level JSON field types; "
        "optionally use supplied CSV schemas "
        "and XLSX templates. "
        "Does not check engineering content; see engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to package review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_source_claims",
        "Compare caller-transcribed numeric claims and explicitly selected XLSX numeric cells, including workbooks in final ZIPs, "
        "with each other and optional explicit "
        "source-backed requirements, relative-change limits, selected component sums, or explicit products across any discipline. Reports discrepancies, missing values "
        "and incomparable units; does not interpret documents, calculate formulas, verify revisions, convert units, or choose "
        "an authoritative source. Alternatively, supply register and documents to look up every clause cited in a CSV or "
        "XLSX requirements register and flag citations that are absent from the cited document. "
        "See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to source-claim YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_numeric_records",
        "Compare selected numeric fields in a JSON record collection against other fields or "
        "explicit increments. Reports failed and missing values; does not verify units, "
        "engineering assumptions or source completeness. See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to numeric-record review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_drawing_observations",
        "Validate image hashes and pixel locations for model-transcribed observations and compare "
        "explicitly matched entity/property/location values. All observations remain unverified; "
        "it does not read drawing text or establish completeness. See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to drawing observations YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_ifc_schema",
        "Validate a final IFC4 model with EXPRESS rules and screen element spatial containment "
        "without selecting geometry. Reports candidates, not task-specific correctness or compliance. "
        "See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to IFC schema review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "check_ifc_geometry_candidates",
        "Validate an IFC4 model with EXPRESS rules and screen products selected by GlobalId "
        "or IFC class (optionally ObjectType) for "
        "overlapping world-coordinate bounding boxes and optionally run IFC geometry-engine "
        "intersection screening. Optionally compare counts, bounding dimensions, plan-region row counts "
        "and sizes per row to a caller-supplied inventory. Omitted products and task-specific rules are not checked. "
        "See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to IFC geometry review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "calculate_cost_buildup",
        "Apply a project's own additions, such as overhead, profit, escalation, contingency and bond, to direct costs "
        "in the order and on the bases supplied, for each item and in total, and compare stated totals. "
        "It has no built-in rates and does not verify them. See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to cost build-up YAML."},
        output_path={"type": "string", "description": "Path for the JSON report."},
    ),
    tool(
        "extract_review_markups",
        "Reconcile a review-log XML with annotations in selected drawing PDFs and identify "
        "sheet-like text candidates. Optional caller-supplied view bounds locate candidates. "
        "Does not verify callouts, review validity, or completeness; see engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to markup extraction YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
    tool(
        "trace_drawing_impacts",
        "Trace changed drawing views through explicitly supplied, reviewed view-to-view references. "
        "Does not verify the references or their completeness; see engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to drawing impact YAML."},
        output_path={"type": "string", "description": "Path for partial JSON report."},
    ),
]

async def review_register_citations(self: Any, data: Any, args: dict[str, Any], clip: Callable[..., str]) -> str:
    from engineering.common.register_review import needs_review, register_review_paths, review_register

    register_path, document_paths = register_review_paths(data)
    if posixpath.normpath(self.path(args["output_path"])) in {
        posixpath.normpath(self.path(path)) for path in [args["input_path"], register_path, *document_paths]
    }:
      raise InputError("output_path must differ from the input, register and document paths")
    sources: dict[str, bytes | None] = {register_path: await self.session.read_file(self.path(register_path))}
    for path in document_paths:
      try:
        sources[path] = await self.session.read_file(self.path(path))
      except TaskError:
        # Reported per document so one large or missing file does not stop the rest.
        sources[path] = None
    report = await asyncio.to_thread(review_register, data, sources)
    contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
    size = await self.session.write_file(args["output_path"], contents)
    flagged = [row for row in report["rows"] if needs_review(row)]
    return clip(
        f"Wrote {size} bytes to {args['output_path']}\n"
        f"Checker status: partial; {report['needs_review']} of {report['row_count']} register rows need review; "
        "found clauses are not verified as governing or correct.\n"
        + json.dumps({"status_counts": report["status_counts"], "documents": report["documents"],
                      "rows_needing_review": flagged}, indent=2)
    )


async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
    if name == "calculate_cost_buildup":
      from engineering.common.cost_buildup import calculate_cost_buildup

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from the input path")
      raw = await self.session.read_file(args["input_path"])
      report = calculate_cost_buildup(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\nChecker status: partial; arithmetic only.\n" + contents)
    if name == "review_numeric_records":
      from engineering.common.numeric_record_review import review_numeric_records
      from engineering.common.validation import mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source_path = text(data.get("source_path"), "source_path")
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(path)) for path in (args["input_path"], source_path)}:
        raise InputError("output_path must differ from the input and JSON source paths")
      report = review_numeric_records(data, await self.session.read_file(source_path))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Partial review of {report['record_count']} records; summary: {report['summary']}\n" + contents)
    if name == "review_drawing_observations":
      from engineering.common.visual_geometry.drawing_observations import drawing_source_paths, review_drawing_observations

      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      paths = drawing_source_paths(data)
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(path)) for path in [args["input_path"], *paths]}:
        raise InputError("output_path must differ from the input and image paths")
      sources = {path: await self.session.read_file(self.path(path)) for path in paths}
      report = review_drawing_observations(data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; all observations and comparisons are unverified.\n" + contents)
    if name == "fill_review_template":
      from hashlib import sha256
      from engineering.common.template_document import fill_review_template
      from engineering.common.validation import mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      template_path = text(data.get("template_path"), "template_path")
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(path)) for path in (args["input_path"], template_path)}:
        raise InputError("output_path must differ from the input and template paths")
      if not output.lower().endswith(".docx"):
        raise InputError("output_path must end in .docx")
      template = await self.session.read_file(template_path)
      contents = fill_review_template(data, template)
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}; template SHA-256 {sha256(template).hexdigest()}.\n"
              "Draft only; review content, citations and layout; no signature or approval is established.")
    if name == "create_review_document":
      from engineering.common.review_document import create_review_document, review_document_source_paths

      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      paths = review_document_source_paths(data)
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(path)) for path in [args["input_path"], *paths]}:
        raise InputError("output_path must differ from the input and source paths")
      if not output.lower().endswith(".docx"):
        raise InputError("output_path must end in .docx")
      sources = {path: await self.session.read_file(path) for path in paths}
      contents = create_review_document(data, sources)
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              "Unsigned draft; source claims, completeness and external actions require independent verification.")
    if name == "extract_review_markups":
      from engineering.common.visual_geometry.drawing_review import extract_review_markups
      from engineering.common.validation import mapping, sequence, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      log_path = text(data.get("review_log_path"), "review_log_path")
      paths = [text(mapping(item, "drawing").get("pdf_path"), "drawing.pdf_path")
               for item in sequence(data.get("drawings"), "drawings")]
      output = posixpath.normpath(self.path(args["output_path"]))
      protected = [args["input_path"], log_path, *paths]
      if output in {posixpath.normpath(self.path(path)) for path in protected}:
        raise InputError("output_path must differ from the input, log and PDF paths")
      log = await self.session.read_file(log_path)
      pdfs = {path: await self.session.read_file(path) for path in paths}
      report = extract_review_markups(data, log, pdfs)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; callouts and view ownership require review.\n"
                  f"{contents}")
    if name == "trace_drawing_impacts":
      from engineering.common.visual_geometry.drawing_review import trace_drawing_impacts

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = trace_drawing_impacts(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; reference coverage is unverified.\n"
                  f"{contents}")
    if name == "review_ifc_schema":
      from engineering.common.visual_geometry.ifc_geometry import review_ifc_schema
      from engineering.common.validation import mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source_path = text(data.get("ifc_path"), "ifc_path")
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(args["input_path"])),
                    posixpath.normpath(self.path(source_path))}:
        raise InputError("output_path must differ from the input and IFC paths")
      source = await self.session.read_file(source_path)
      report = review_ifc_schema(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      containment = report["spatial_containment"]["counts"]
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  f"Checker status: partial; {report['schema_issue_count']} schema issues; "
                  f"{containment['uncontained']} uncontained elements.\n{contents}")
    if name == "check_ifc_geometry_candidates":
      from engineering.common.visual_geometry.ifc_geometry import check_ifc_geometry_candidates
      from engineering.common.validation import mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      source_path = text(data.get("ifc_path"), "ifc_path")
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(args["input_path"])),
                    posixpath.normpath(self.path(source_path))}:
        raise InputError("output_path must differ from the input and IFC paths")
      source = await self.session.read_file(source_path)
      report = check_ifc_geometry_candidates(data, source)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      inventory = report["inventory"]
      inventory_summary = ""
      if inventory is not None:
        inventory_summary = (
            f" Inventory: {inventory['observed_count']} observed / {inventory['expected_count']} expected;"
            f" {len(inventory['unmatched_ids'])} unmatched and {len(inventory['ambiguous_ids'])} ambiguous sizes."
        )
        if inventory["sizes"] is not None:
          inventory_summary += " Sizes: " + "; ".join(
              f"{item['name']} {item['observed_count']}/{item['expected_count']}"
              for item in inventory["sizes"]
          ) + "."
        if inventory["rows"] is not None:
          rows = inventory["rows"]
          inventory_summary += " Rows: " + "; ".join(
              f"{item['name']} {item['observed_count']}/{item['expected_count']}"
              for item in rows["regions"]
          ) + f"; {len(rows['outside_ids'])} outside and {len(rows['ambiguous_ids'])} ambiguous."
          size_rows = [item for item in rows["regions"] if "size_counts_match" in item]
          if size_rows:
            inventory_summary += f" Row-size mismatches: {sum(not item['size_counts_match'] for item in size_rows)}."
      intersections = report["solid_intersections"]
      intersection_summary = (
          f" IFC geometry-engine solid-intersection candidates: {len(intersections)}; review every hit."
          f" Tessellated-bounds discrepancies: {sum(not item['tessellated_bounds_exceed_tolerance'] for item in intersections)}."
          if intersections is not None else " IFC solid-intersection screening was not run."
      )
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: partial; {len(report['candidate_pairs'])} bounding-box candidates; "
          f"{report['schema_issue_count']} schema issues.{intersection_summary}{inventory_summary}\n{contents}"
      )
    if name == "review_design_workflow":
      from engineering.common.design_workflow import design_workflow_paths, review_design_workflow

      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      paths = design_workflow_paths(data)
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in [args["input_path"], *paths]
      }:
        raise InputError("output_path must differ from the input and every evidence file")
      sources = {path: await self.session.read_file(self.path(path)) for path in paths}
      report = review_design_workflow(data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: partial; selection: {report['selection']['status']}; "
          f"{sum(candidate['status'] != 'within_declared_hard_checks' for candidate in report['candidates'])} "
          f"candidates failed or unverified.\n{contents}"
      )
    if name == "review_source_claims":
      from engineering.common.source_claims import review_source_claims, workbook_claim_paths

      raw = await self.session.read_file(args["input_path"])
      data = yaml.safe_load(raw.decode("utf-8"))
      if isinstance(data, dict) and "register" in data:
        return await review_register_citations(self, data, args, clip)
      paths = workbook_claim_paths(data)
      output = posixpath.normpath(self.path(args["output_path"]))
      if output in {posixpath.normpath(self.path(path)) for path in [args["input_path"], *paths]}:
        raise InputError("output_path must differ from input_path and workbook paths")
      sources = {path: await self.session.read_file(self.path(path)) for path in paths}
      report = review_source_claims(data, sources)
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      requirement_summary = report["requirement_summary"]
      requirement_flags = sum(requirement_summary[key] for key in
                              ("mismatches", "incomparable_units", "missing_claims", "incomplete"))
      workbook_flags = sum(row["status"] != "read_unverified" for row in report.get("workbook_claims", []))
      relative_flags = sum(row["comparison"] != "within_supplied_limit_unverified"
                           for row in report.get("relative_checks", []))
      sum_flags = sum(row["comparison"] != "within_tolerance_unverified" for row in report.get("sum_checks", []))
      product_flags = sum(row["comparison"] != "within_tolerance_unverified" for row in report.get("product_checks", []))
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: partial; {requirement_flags} requirement, {workbook_flags} workbook, "
          f"{relative_flags} relative and {sum_flags} sum checks need review; "
          f"{product_flags} product checks need review; "
          "source references and applicability are unverified.\n"
          f"{contents}"
      )
    if name == "review_submission_package":
      from engineering.common.package_review import review_package
      from engineering.common.validation import mapping, sequence, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      archive_path = text(data.get("archive_path"), "archive_path")
      source_paths = set()
      for raw_file in sequence(data.get("files"), "files"):
        row = mapping(raw_file, "file")
        for key in ("schema_path", "template_path"):
          if key in row:
            source_paths.add(text(row[key], key))
      protected = {args["input_path"], archive_path, *source_paths}
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(path)) for path in protected
      }:
        raise InputError("output_path must differ from the input, archive and contract source paths")
      source = await self.session.read_file(archive_path)
      contract_sources = {path: await self.session.read_file(path) for path in source_paths}
      report = review_package(data, source, contract_sources)
      contents = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              f"Checker status: partial; comparison: {report['comparison']}; "
              f"{len(report['issues'])} issues; "
              "engineering correctness not evaluated.\n" + clip(json.dumps(report["issues"]), 3000))
    raise ValueError(f"unregistered common tool: {name}")
