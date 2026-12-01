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
        "review_submission_package",
        "Review an explicitly supplied ZIP contract for required files, readable formats and workbook headers. "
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
        "check_ifc_geometry_candidates",
        "Validate an IFC4 model with EXPRESS rules and screen selected products for "
        "overlapping world-coordinate bounding boxes. Box overlaps are candidates, "
        "not verified solid clashes; omitted products and task-specific rules are not checked. "
        "See engineering/common/README.md.",
        ["input_path", "output_path"],
        input_path={"type": "string", "description": "Path to IFC geometry review YAML."},
        output_path={"type": "string", "description": "Path for partial JSON review."},
    ),
]

async def dispatch(self: Any, name: str, args: dict[str, Any], clip: Callable[..., str]) -> str:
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
      return clip(
          f"Wrote {size} bytes to {args['output_path']}\n"
          f"Checker status: partial; {len(report['candidate_pairs'])} bounding-box candidates; "
          f"{report['schema_issue_count']} schema issues.\n{contents}"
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
