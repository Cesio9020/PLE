"""Tool schemas and dispatch for common."""

from __future__ import annotations

import json
import posixpath
from typing import Any, Callable

import yaml
from engineering.common.validation import InputError
from harness_tools.definition import tool

TOOLS = [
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
        "and required top-level JSON field types. "
        "Does not check engineering content; see engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to package review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
    tool(
        "review_source_claims",
        "Compare caller-transcribed numeric claims and source references across any discipline. "
        "Reports missing, inconsistent, or unverified agreement; does not read documents, "
        "verify revisions, convert units, or choose an authoritative source. "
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

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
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
      from engineering.common.drawing_observations import drawing_source_paths, review_drawing_observations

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
      from engineering.common.drawing_review import extract_review_markups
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
      from engineering.common.drawing_review import trace_drawing_impacts

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = trace_drawing_impacts(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(f"Wrote {size} bytes to {args['output_path']}\n"
                  "Checker status: partial; reference coverage is unverified.\n"
                  f"{contents}")
    if name == "check_ifc_geometry_candidates":
      from engineering.common.ifc_geometry import check_ifc_geometry_candidates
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
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: partial; {len(report['candidate_pairs'])} bounding-box candidates; "
          f"{report['schema_issue_count']} schema issues.{inventory_summary}\n{contents}"
      )
    if name == "review_source_claims":
      from engineering.common.source_claims import review_source_claims

      if posixpath.normpath(self.path(args["output_path"])) == posixpath.normpath(self.path(args["input_path"])):
        raise InputError("output_path must differ from input_path")
      raw = await self.session.read_file(args["input_path"])
      report = review_source_claims(yaml.safe_load(raw.decode("utf-8")))
      contents = json.dumps(report, indent=2, allow_nan=False) + "\n"
      size = await self.session.write_file(args["output_path"], contents)
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          "Checker status: partial; source references and applicability are unverified.\n"
          f"{contents}"
      )
    if name == "review_submission_package":
      from engineering.common.package_review import review_package
      from engineering.common.validation import mapping, text

      raw = await self.session.read_file(args["input_path"])
      data = mapping(yaml.safe_load(raw.decode("utf-8")), "input")
      archive_path = text(data.get("archive_path"), "archive_path")
      if posixpath.normpath(self.path(args["output_path"])) in {
          posixpath.normpath(self.path(archive_path)), posixpath.normpath(self.path(args["input_path"]))
      }:
        raise InputError("output_path must differ from the input and archive paths")
      source = await self.session.read_file(archive_path)
      report = review_package(data, source)
      contents = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()
      size = await self.session.write_file(args["output_path"], contents)
      return (f"Wrote {size} bytes to {args['output_path']}\n"
              f"Checker status: partial; comparison: {report['comparison']}; "
              "engineering contents not evaluated.\n" + clip(json.dumps(report["issues"]), 3000))
    raise ValueError(f"unregistered common tool: {name}")
