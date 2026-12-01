# Common engineering utilities

`validation.py` provides shared input-validation helpers.
`economics/` contains the caller-supplied federal present-value factor
workbook reader and factor-report utility.

Use this area only for small helpers genuinely shared by multiple tested
calculators, such as a consistent result structure or carefully tested unit
conversion functions. Keep engineering assumptions and discipline-specific
rules in their own modules.

## Source-claim review

`review_source_claims` compares explicitly transcribed numeric claims from any
discipline. The harness tool accepts `input_path` and `output_path`; its report
cannot overwrite the input. Example:

```yaml
project_id: example
required_parameters: [height, flow]
claims:
  - parameter: height
    value: 12
    unit: ft
    source_file: drawing-A101.pdf
    locator: section 1
    revision: C
  - parameter: height
    value: 14
    unit: ft
    source_file: specification.pdf
    locator: section 3
    revision: B
```

Each required parameter is reported as `missing`, `incomparable_units`,
`different_values`, `single_source_unverified`, or `agree_unverified`.
Comparisons use exact numeric values and identical unit strings; the tool does
not convert units or apply tolerances. It does not read or authenticate
sources, verify revisions, determine authority or applicability, or resolve
conflicts. The existing `review_structural_source_claims` tool remains
available with its original schema and behavior.

## IFC geometry candidates

`check_ifc_geometry_candidates` reads an IFC4 file, runs IfcOpenShell schema
validation with EXPRESS rules, and compares world-coordinate axis-aligned
bounding boxes for explicitly selected products. Its YAML input is:

```yaml
ifc_path: /path/to/model.ifc
product_ids: [IFC_GLOBAL_ID_1, IFC_GLOBAL_ID_2]
overlap_tolerance_mm: 2
evidence: selection and model revision
```

Replace the example IDs with 2–300 distinct actual `GlobalId` values. The
harness takes `input_path` and `output_path`; the output cannot overwrite the
input or IFC. The report includes the source hash, EXPRESS issue messages,
selected product bounds in metres and pairs whose box overlap exceeds the
specified tolerance on all three axes. Products without valid geometry are
errors. IfcOpenShell's EXPRESS validator requires `pytest` at runtime.

An overlapping box pair is only a **candidate**, not proof of solid
intersection. The screen does not inspect unselected elements, verify
connectivity or the task-specific IFC property schema, or establish engineering
compliance. A report with no candidates is not an approval.

## Submission package review

`review_submission_package` uses `input_path` and `output_path` to compare a
ZIP against a caller-supplied contract. For example:

```yaml
archive_path: /filesystem/project/output/submission.zip
evidence: Cite the issued task's required files and workbook schema
files:
  - name: schedule.xlsx
    format: xlsx
    sheets:
      Schedule: [id, value]
  - {name: plan.dxf, format: dxf}
  - {name: calculations.pdf, format: pdf}
  - {name: design_basis.md, format: markdown}
```

List all required root-level files and, for each XLSX, every sheet and its
first-row headers in order. For CSV use `format: csv` and `headers` as an
ordered list. Filenames, sheets and columns not listed are flagged. XLSX,
CSV (UTF-8), text DXF (UTF-8), unencrypted PDF with at least one page, and
nonempty UTF-8 Markdown are opened with their respective parsers. Duplicate
ZIP members and archives exceeding 10,000 members or 512 MiB uncompressed
(including each XLSX) cannot pass this review. The harness protocol can
impose a smaller file-transfer limit. The tool writes a partial JSON report
with source hash and issues, and cannot overwrite its input or archive.

`structure_matches` only means the supplied contract passed these checks.
The tool does not verify the contract, data rows, contents of drawings or
calculations, engineering correctness or compliance. It does not run
automatically for arbitrary tasks. The final-answer check invokes the same
review automatically only for the specifically recognized Building A2 wind
instruction and the `ec_0205_d100` data-hall device takeoff instruction and
their known five-file schemas; otherwise the agent must invoke it with a
supplied contract. For the device task, the register header is from the cited
takeoff criteria manual rather than the instruction itself.
