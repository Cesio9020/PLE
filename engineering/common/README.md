# Common engineering utilities

## Source-referenced review document

`create_review_document` writes an unsigned DOCX assembled from caller-authored
text and cited source files. Supply `input_path` YAML and a distinct `.docx`
`output_path`:

```yaml
title: "Interconnection review"
sources:
  - id: permit
    path: /filesystem/permit.pdf
    locator: "page 1, energization condition"
sections:
  - heading: "Determination"
    paragraphs:
      - text: "The permit identifies a condition to review."
        source_ids: [permit]
      - text: "The reviewing engineer must confirm applicability."
        source_ids: []
```

The source register includes each supplied locator and a SHA-256 hash of the
file read by the tool. A source may appear under multiple IDs and locators.
The tool rejects output paths that normalize to the YAML or a cited source
path; it does not detect symlink or hard-link aliases. The tool does not
interpret source files, validate citations or conclusions, establish inventory
completeness, sign the document, authorize work or create work packages.
Paragraphs may have no source IDs for authored commentary; that is not proof
that a factual statement is supported. Review the final document's content and
layout separately.

## Word template review draft

`fill_review_template` copies a supplied DOCX and substitutes caller-authored
text into exact, uniquely matching simple paragraphs. Supply `input_path` and
a different `.docx` `output_path`:

```yaml
template_path: /filesystem/memo-template.docx
preserve_paragraphs: ["1. PURPOSE", "2. FINDINGS"]
replacements:
  - paragraph: "Describe the purpose here."
    text: "Draft purpose; cite the source and page here."
  - paragraph: "List the findings here."
    text: "Draft finding; cite the source and page here."
```

The tool requires each preserved heading and replacement paragraph to occur
exactly once, and rejects complex or multi-text replacement paragraphs. It
preserves other ZIP members and existing section formatting. It reports the
template hash. A replacement must be one paragraph without tabs or newlines;
provide source references within the authored text. Output path protection
compares normalized paths, not filesystem aliases. Signed and macro-enabled
templates are rejected. The tool does not verify references or engineering,
create a signature or approve work; it does not remove visual signatures
already present in a template. Inspect the resulting layout and all template
fields. Do not populate someone else's signature.

`validation.py` provides shared input-validation helpers.
`economics/` contains the caller-supplied federal present-value factor
workbook reader and factor-report utility.

Use this area only for small helpers genuinely shared by multiple tested
calculators, such as a consistent result structure or carefully tested unit
conversion functions. Keep engineering assumptions and discipline-specific
rules in their own modules.

## Numeric JSON record review

`review_numeric_records` reads a JSON source and checks caller-selected numeric
fields across records. For example:

```yaml
source_path: /filesystem/design.json
collection_path: [groups, "*", members, "*"]
evidence: "Reviewed supplied design schedule"
comparisons:
  - name: bearing
    value_field: demand_ksf
    maximum_field: allowable_ksf
    unit: ksf
    evidence: "Both values use the same supplied load basis"
increments:
  - name: width_increment
    value_field: width_in
    increment: 3
    unit: in
    evidence: "Specified schedule increment"
```

Each `*` selects every key in the current JSON object; other path items select
literal keys. The selected values must be objects. Empty or missing branches
are errors, and invalid or missing numeric fields are reported as inconclusive.
One to 32 rules and up to 1,000 selected records are supported. Comparisons
use exact supplied numbers and increments; units are labels, not conversions.
The report includes the source hash, record paths and a summary. Output paths
cannot normalize to the YAML or source path; aliases are not detected. The
tool cannot verify values, criteria, units, load cases, completeness or design
compliance.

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

## Drawing observation review

`review_drawing_observations` records model-interpreted image observations
after `view_image`; it does not extract text from the image. Invoke with
`input_path` and `output_path` using a YAML file like this synthetic example:

```yaml
sources:
  - path: /filesystem/A101.png
    sha256: REPLACE_WITH_SHA256_FROM_VIEW_IMAGE
observations:
  - id: voltage-1
    source_path: /filesystem/A101.png
    box_px: [100, 200, 300, 240]
    entity: P1
    property: voltage
    location: room 1
    state: observed
    value: "480"
    unit: V
    unit_basis: callout
    unit_note_box_px: null
    unit_expected: true
  - id: voltage-2
    source_path: /filesystem/A101.png
    box_px: [400, 200, 600, 240]
    entity: P1
    property: voltage
    location: room 1
    state: unreadable
    value: null
    unit: null
    unit_basis: not_stated
    unit_note_box_px: null
    unit_expected: true
```

Coordinates are `[left, top, right, bottom]` in original source pixels, with
right and bottom exclusive. Each source must be a readable PNG/JPEG whose
actual SHA-256 matches the supplied hash. Each observation must cite an
in-bounds rectangle; a missing observation uses the region reviewed for it.
Use null for an unknown entity, property or location; such an observation is
flagged and not grouped. Use `observed`, `unreadable` or `missing` for state,
with a transcribed string value only for `observed`.

The unit basis is `callout`, `sheet_note`, `not_stated` or `not_applicable`.
Supply a unit only for the first two; `sheet_note` additionally requires
`unit_note_box_px` in the same source image. `unit_expected` flags missing
units without inventing them. If a separate drawing provides the unit, record
that as a separate observation; this tool does not infer a cross-file unit.

Comparisons group only exact supplied entity, property and location strings.
They flag differing transcribed values with identical units, differing or
missing units, and explicitly unreadable or missing observations. Text such
as `5` and `5.0` differs; no conversion, tolerance or revision precedence is
applied. The report counts distinct observed image hashes; copies of identical
bytes count once, but distinct image hashes do not establish independent
sources. Matching text is **unverified**, including repeated readings of one
source. The tool cannot find omitted observations, authenticate what the
image says, or prove that supplied identities, regions, units or sources
are correct. Review the source and resolve discrepancies independently
before using values for design. Output path protection uses normalized paths,
not symlink or hard-link alias detection.

## IFC geometry candidates

`check_ifc_geometry_candidates` reads an IFC4 file, runs IfcOpenShell schema
validation with EXPRESS rules, and compares world-coordinate axis-aligned
bounding boxes for explicitly selected products. Its YAML input is:

```yaml
ifc_path: /path/to/model.ifc
product_ids: [IFC_GLOBAL_ID_1, IFC_GLOBAL_ID_2]
overlap_tolerance_mm: 2
evidence: selection and model revision
solid_intersections: true
```

Replace the example IDs with 2–300 distinct actual `GlobalId` values. The
harness takes `input_path` and `output_path`; the output cannot overwrite the
input or IFC. The report includes the source hash, EXPRESS issue messages,
selected product bounds in metres and pairs whose box overlap exceeds the
specified tolerance on all three axes. Products without valid geometry are
errors. IfcOpenShell's EXPRESS validator requires `pytest` at runtime.

Alternatively, replace `product_ids` with `ifc_class: IfcFurniture` and,
optionally, `object_type: Rack` to select matching products, including
subtypes, by their exact IFC `ObjectType`. The selection must contain 2–300
products with distinct nonempty GlobalIds; it is not truncated. Use the bounds
and overlaps to check actual dimensions and spacing against independently
verified drawing data. Raw IFC placement coordinates are in project units;
some authoring APIs instead accept placement matrices in metres.

For an inventory review, add caller-transcribed counts and, optionally,
bounding dimensions. This synthetic example expects three products of one size
and one of another:

```yaml
ifc_path: /path/to/model.ifc
ifc_class: IfcFurniture
object_type: Rack
overlap_tolerance_mm: 2
evidence: "Example drawing schedule, revision A"
inventory:
  expected_count: 4
  size_tolerance_mm: 1
  sizes:
    - {name: standard, dimensions_mm: [600, 1200, 2000], count: 3}
    - {name: wide, dimensions_mm: [800, 1200, 2000], count: 1}
```

For class selection with an inventory, zero or one matching products are
accepted so missing inventory is reported, not silently skipped; the 300-product
limit still applies. `sizes` is optional, but when supplied its counts must sum
to `expected_count` and `size_tolerance_mm` is required. Each selected product
is compared using its world-axis bounding-box dimensions: width and depth may
swap, while height is vertical. The report lists each size's observed count
and products with no match or multiple matches. Arbitrarily rotated or
non-rectangular shapes can have different bounding dimensions than their
nominal dimensions. The tool does not read drawings, verify the supplied
inventory, confirm facing or check property sets; even matching counts and
sizes are not proof of correct reconstruction.

Optionally add `rows` under `inventory` to compare counts within
caller-defined rectangular plan regions, in world-coordinate millimetres:

```yaml
inventory:
  expected_count: 4
  rows:
    - {name: A, bounds_min_mm: [0, 0], bounds_max_mm: [5000, 1200], count: 2}
    - {name: B, bounds_min_mm: [0, 3000], bounds_max_mm: [5000, 4200], count: 2}
```

This is a synthetic example, not a drawing transcription. Regions are inclusive
at their boundaries and their expected counts must sum to `expected_count`.
Each product is assigned by the x/y centre of its world-axis bounding box,
ignoring elevation. Centres in overlapping regions are reported as ambiguous
and not counted; centres outside all regions are also reported. `matches` is
false if either list is nonempty or a region count differs.

When `sizes` is supplied, a row may also specify `size_counts` using every
declared size name, including explicit zero counts. For example, with the
standard and wide sizes above, two rows could each add
`size_counts: {standard: 2, wide: 0}` and
`size_counts: {standard: 1, wide: 1}` respectively. Each row's size counts
must sum to its count. The specified rows cannot exceed the overall size
counts, and must match them exactly when all rows specify sizes. The report
lists observed sizes and unmatched or ambiguous size IDs per specified row;
`matches` is false when a specified row's size distribution is unresolved or
differs. Rows without `size_counts` still compare only total counts.
The screen does not establish exact placement, row alignment, equipment
orientation, drawing interpretation or inventory completeness.

An overlapping box pair is only a **candidate**, not proof of solid
intersection. If the optional `solid_intersections` is true, the report also
contains intersections returned by IfcOpenShell's geometry engine using the
same tolerance in metres internally. The reported penetration and clash type
are engine results, not an independent proof of exact geometry or equivalence
to a particular task's clash rule. If omitted or false, this field is null.
The screen does not inspect unselected elements, verify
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
  - name: programme.json
    format: json
    required_fields: {rig_count: integer, assignments: object, pads: array}
```

List all required root-level files and, for each XLSX, every sheet and its
first-row headers in order. For CSV use `format: csv` and `headers` as an
ordered list. Filenames, sheets and columns not listed are flagged. XLSX,
CSV (UTF-8), text DXF (UTF-8), unencrypted PDF with at least one page,
nonempty UTF-8 Markdown and JSON objects are opened with their respective parsers.
JSON root fields in `required_fields` must exist and have the specified type:
`object`, `array`, `string`, `number`, `integer`, `boolean` or `null`. The
mapping may be omitted to check only that the JSON root is an object. Duplicate
JSON keys and nonfinite numbers are rejected; extra fields are permitted.
These checks do not validate nested fields, array contents or cross-file consistency.
Duplicate
ZIP members and archives exceeding 10,000 members or 512 MiB uncompressed
(including each XLSX) cannot pass this review. The harness protocol can
impose a smaller file-transfer limit. The tool writes a partial JSON report
with source hash and issues, and cannot overwrite its input or archive.

`structure_matches` only means the supplied contract passed these checks.
The tool does not verify the contract, nested JSON, data rows, contents of drawings or
calculations, engineering correctness or compliance. It does not run
automatically for arbitrary tasks. The final-answer check invokes the same
review automatically only for the specifically recognized Building A2 wind
instruction and the `ec_0205_d100` data-hall device takeoff instruction and
their known five-file schemas; otherwise the agent must invoke it with a
supplied contract. For the device task, the register header is from the cited
takeoff criteria manual rather than the instruction itself.

## Drawing review and view impacts

`extract_review_markups` reads a `markup_log` XML file and selected PDFs. It
matches comment `markup_ref` values to PDF annotation `/NM` identifiers,
retains unmatched annotations, and reports missing, unique or multiple
matches. PDF annotation authors, dates, colors, rectangles and notes are
reported as recorded; author agreement is not a validity determination.
Optional view bounds are caller-reviewed rectangles in unrotated PDF user
coordinates (points, origin at lower left for typical PDFs), not automatically
identified view blocks. An annotation overlapping multiple bounds reports
all candidates.

```yaml
review_log_path: /path/review-log.xml
drawings:
  - sheet: S-101
    pdf_path: /path/S-101.pdf
    views:
      - {id: "1", page: 1, bounds: [100, 100, 1000, 800], evidence: "S-101 view boundary"}
```

For each text fragment resembling a sheet designation, the report lists its
position, overlapping supplied views and short text fragments nearby. These
are **candidates**, not confirmed callouts or targets: title-block sheet IDs
can also match, and drawn graphics, text grouping, rotated/transformed pages,
images and fonts may not be recognized. Review the actual pages and source
scope, including superseded and record sheets where relevant. A missing match
does not establish that a comment is invalid. The report hashes the supplied
sources and cannot overwrite them.

`trace_drawing_impacts` takes an independently reviewed view-level graph and
traces references backwards from changed views, including across disciplines:

```yaml
package: example
coverage_evidence: "Reviewed supplied sheets; coverage is not independently verified"
views:
  - {sheet: S-501, view: A}
  - {sheet: M-101, view: "1"}
references:
  - from: {sheet: M-101, view: "1"}
    to: {sheet: S-501, view: A}
    evidence: "M-101 view 1 callout to S-501 view A"
changed_views:
  - {sheet: S-501, view: A}
```

The report distinguishes changed sheets from other impacted sheets and
includes one supporting reference path per affected view. Cycles are handled.
All endpoints must be listed; both tools use `input_path` and `output_path`.
The tracer does not read or authenticate drawing evidence, establish graph
completeness, classify comments, or determine the legal issue requirements.
