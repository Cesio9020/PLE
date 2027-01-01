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
`visual_geometry/` contains the shared image preparation, drawing observations,
PDF drawing review and IFC geometry implementations. Existing direct imports
from the former `engineering.common` drawing and IFC module paths remain
available; harness tool names are unchanged. These tools do not independently
interpret drawings or establish model or engineering correctness.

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
requirements:
  - parameter: height
    value: 12
    unit: ft
    tolerance: 0.1
    source_file: governing-criteria.pdf
    locator: Table 2
    revision: C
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
not convert units or apply tolerances when comparing claims to each other.
Optional `requirements` compare each matching claim with an explicitly
transcribed criterion. Use the same unit label; `tolerance` is an optional
absolute tolerance in that unit and defaults to zero. The optional `operator`
is `equals` (default) or `at_most`; the latter compares the provided signed
value, so supply a magnitude when the criterion governs magnitude. The report flags
individual claims outside the criterion and missing or incomparable claims;
even matching values remain unverified. It does not read or authenticate
sources, verify revisions, determine authority or applicability, or resolve
conflicts.

### Register citations

With `register` and `documents` instead of claims, `review_source_claims` looks up
every clause cited in a CSV or XLSX requirements register:

```yaml
register:
  path: /filesystem/project/output/submission.zip
  archive_member: register.xlsx   # only when the register is inside a ZIP
  sheet: Register                 # needed when the workbook has several sheets
  document_column: document
  clause_column: clause
  value_column: value             # optional
documents:
  - path: /filesystem/project/criteria.pdf
    names: ["CRIT-1", "Design Criteria"]
  - path: /filesystem/project/old/criteria_rev0.pdf
    names: ["CRIT-1 Rev 0"]
    use: not_governing
```

Headers must be in row 1. A document matches by its file name or any listed
name; the longest match wins and ties are reported. PDF, DOCX, XLSX and text
formats are read. Files over the 10 MB transfer limit and scanned PDFs cannot be
searched: extract the text to a `.txt` file and list that instead.

Each row is `clause_found_unverified`, `clause_not_found`, `clause_not_confirmed`,
`clause_not_recognized`, `document_not_supplied`, `document_ambiguous`,
`document_not_governing`, `document_unreadable` or `citation_incomplete`. Clauses that
appear only within running text may be cross-references, and values absent from
the text after the clause are listed. `clause_not_confirmed` means the text is
incomplete, for example because Word generates the numbers. Subparagraphs such as
`(a)` are not checked; for one written like `6.g`, clause 6 is looked up and the row
is flagged with `subparagraph_not_checked`. Only `clause_not_found` and
`document_not_governing` suggest that a citation is wrong; the other flagged rows
need the document read before they are changed. A found clause is not evidence that it governs or supports
the row, and the register's completeness is not assessed.

For explicitly selected workbook values, `review_source_claims` additionally
accepts `workbook_claims` entries:

```yaml
workbook_claims:
  - parameter: height
    path: /filesystem/output/plant.xlsx
    sheet: DesignPoint
    label_cell: A2
    expected_label: DesignHeight_ft
    cell: B2
    unit: ft
    revision: draft
```

The tool reads literal numeric cells and records workbook SHA-256 values.
To review a workbook inside the final ZIP, set `path` to the ZIP and add
`archive_member: seismic_calculations.xlsx`; the member must be a root-level
XLSX filename. The report records both ZIP and workbook hashes.
Missing sheets, mismatched labels, blank or nonnumeric values, and formulas
are reported as incomplete; formulas and cached results are not evaluated.
Select the correct cells, units and label independently. Workbook contents and
criteria remain unverified. Up to 50 cell claims across 10 workbooks are
supported; output cannot normalize to any input workbook or archive path.

For a selected coarse/fine result, provide distinct required parameters with
exactly one complete claim each and add:

```yaml
relative_checks:
  - name: selected shear change
    coarse_parameter: coarse_shear
    fine_parameter: fine_shear
    reference: fine
    relative_limit: 0.05
    evidence: cited criterion and comparable cases
```

The change is `abs(fine - coarse) / abs(reference)`. Missing or multiple
claims, unresolved workbook cells, differing unit labels and a zero
reference are inconclusive. Exactly identical values are also inconclusive,
because a copied or placeholder value looks the same as a converged one; some
quantities genuinely do not vary with the mesh, so confirm that each value comes
from its own analysis run. The selected values, case equivalence, mesh
ordering, criterion and units require independent review; this is not proof of
overall mesh convergence or design adequacy.

For a selected reported total and its components, supply distinct parameters
with exactly one complete claim each:

```yaml
sum_checks:
  - name: selected weight total
    components: [roof_weight, equipment_weight, wall_weight]
    total: reported_weight
    tolerance: 0.1
    evidence: "Workbook description of included components"
```

The reported difference is `total - sum(components)`, compared with the
absolute tolerance in the shared unit. Missing or multiple claims, unresolved
cells, different unit labels and nonfinite arithmetic are inconclusive. The
tool cannot establish that all components were included, that they belong in
the sum, or that the values, units and selected engineering basis are correct.

For an explicitly sourced product relationship, use distinct selected claims:

```yaml
product_checks:
  - name: condenser water heat balance
    factors:
      - {parameter: flow, unit: gpm}
      - {parameter: temperature_range, unit: deg F}
    coefficient: 500
    result_parameter: heat_rejection
    result_unit: Btu/h
    operator: equals
    tolerance: 100
    evidence: "Selected water properties and heat-balance basis"
```

The reported difference is `result - coefficient * product(factors)`;
`operator: at_least` instead checks that the result is no lower than the
product, within the absolute tolerance in the result unit. Missing, multiple,
unreadable or unit-mismatched claims and nonfinite arithmetic are
inconclusive. Units and the coefficient are caller-supplied; the tool does not
perform dimensional analysis, evaluate formulas or validate the relationship.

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

## IFC visual views

`render_ifc_views` renders an IFC model (IFC4 or IFC2x3, UTF-8 STEP up to
25 MB) directly to a PNG image using `ifcopenshell.geom`, `numpy` and Pillow,
and supplies the image on the next model turn like `view_image` (subject to the
four-image-per-turn cap). It does not count as a 2D drawing view.

Inputs:

- `ifc_path` (required): path to the IFC file in the task container.
- `view` (optional, default `"sheet"`): `"sheet"` renders a 2×2 composite
  (1800×1350 px) containing top plan (X-Y), isometric 3D, front elevation (X-Z)
  and side elevation (Y-Z); `"plan"`, `"front"`, `"side"` or `"iso"` renders a
  single 1400×1050 px panel.
- `ifc_classes` (optional): list of IFC class names to include (subclass
  matching via `is_a`).
- `exclude_classes` (optional): list of IFC classes to hide (default
  `[IfcOpeningElement, IfcFeatureElementSubtraction, IfcSpace]`); pass e.g.
  `["IfcRoof", "IfcSlab", "IfcOpeningElement", "IfcSpace"]` to expose interiors
  in top plan view.
- `z_range_m` (optional): `[z_min_m, z_max_m]` horizontal slice in world metres
  to isolate one storey or ceiling plenum.
- `highlight_ids` (optional): IFC `GlobalId` values to highlight in high
  contrast while dimming other elements. Highlighted elements are prioritized
  when `max_elements` truncates the model.
- `labels` (optional, default `true`): labels highlighted elements (up to 40),
  or all elements when the rendered model has at most 25 elements.
- `max_elements` (optional, default `1500`, max `3000`): caps rendered elements
  to bound runtime and memory.
- `output_path` (optional): saves a copy of the PNG in the task container; must
  differ from `ifc_path`.

Orthographic panels plot world coordinates in metres with a coordinate grid,
axis ticks and a scale bar so unit errors, offsets and floating or disconnected
elements stand out visually. The footer legend reports schema, source length
unit, counts by `IfcClass`, skipped/bbox-proxy/truncated counts and world
extents. Elements with missing or failing meshes are skipped and reported
rather than aborting; very dense meshes (over 15,000 triangles per element or
120,000 total) fall back to bounding-box proxies.

Limitations: painter's-algorithm previews are approximate visual screening
aids—intersecting or nested solids may overdraw imperfectly, and the preview
does not verify EXPRESS schema rules, joints, physical connectivity, clashes or
exact dimensions. Pair it with `review_ifc_schema` and
`check_ifc_geometry_candidates` for numeric and schema checks.

## IFC schema review

`review_ifc_schema` validates an IFC4 file with IfcOpenShell EXPRESS rules
without requiring a geometry selection. Supply `ifc_path` and `evidence` in
the input YAML; the partial JSON report includes the source hash, issue count
and up to 100 messages. It also reports direct and inherited spatial
containment for IFC elements, with up to 200 uncontained, ambiguous or cyclic
relationship candidates. Parent links follow IfcOpenShell's hierarchy; a
reported container is not proof it is the one the task requires, and unusual
relationships need manual review. Schema validity does not establish task-specific
identity, geometry, connectivity or engineering compliance. The completion
check also runs this review for explicitly identified IFC output paths.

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
intersection. For whole-model or cross-discipline clash checks, pass either:

- `all_products: true` (optional `exclude_classes`, default
  `[IfcOpeningElement, IfcFeatureElementSubtraction, IfcSpace]`, and
  `max_products` up to `5000`), or
- `set_a` and `set_b` (each mapping `ifc_class`, `ifc_classes`, `product_ids`,
  or `all_products`, e.g. checking routed `IfcFlowSegment`/`IfcFlowFitting`
  against structural `IfcWall`/`IfcSlab`/`IfcColumn`/`IfcBeam`).

Whole-model and `set_a`/`set_b` modes automatically skip and report
unrenderable products in `unscreened_products` instead of aborting (also
available on `ifc_class`/`product_ids` via `skip_unrenderable: true`), and
default `allow_ifc2x3: true` so IFC2x3 models can be screened (skipping
IFC4-only EXPRESS validation).
If the optional `solid_intersections` is true, the report also
contains intersections returned by IfcOpenShell's geometry engine using the
same tolerance in metres internally, plus `enclosed_aabb_candidates` for any
AABB-enclosed pairs not reported by the engine (such as flush-embedded solids).
The reported penetration and clash type are engine results, not an independent
proof of exact geometry or equivalence to a particular task's clash rule. Each
hit also includes signed `tessellated_bounds_overlap_mm` and
`tessellated_bounds_exceed_tolerance`; if these disagree with the engine result,
investigate both rather than discarding the hit. Tessellated bounds are
approximate. If omitted or false, the intersections field is null.

Because solid-intersection checks with a positive overlap tolerance exclude
0 mm face-to-face touches (which strict clash graders can still flag when new
MEP/equipment elements touch walls, slabs, columns or other services), two
optional contact/clearance checks are also supported:

- `check_touching: true`: reports 0 mm face/edge contacts (including identical
  coplanar faces) and sub-tolerance overlaps not already listed in
  `solid_intersections`, in `touching_contacts` with both element classes, names
  and `contact_kind` (`touching_or_near_zero` or `sub_tolerance_overlap`).
- `min_clearance_mm: <positive number>`: reports pairs separated by less than
  `min_clearance_mm` (including 0 mm touches and sub-tolerance overlaps, minus
  pairs already in `solid_intersections`), in `clearance_violations` with exact
  surface `clearance_mm` (`0.0` when touching/overlapping) and
  `touching_or_overlapping`. Pair with `set_a` (new/routed elements) vs `set_b`
  (walls/slabs/structure/other services) to catch unintended zero-clearance
  wall/floor contacts without noise from pre-existing architectural shell joints
  or intentional same-service butt joints.

The screen does not inspect unselected elements, verify
connectivity or the task-specific IFC property schema, or establish engineering
compliance. A report with no candidates is not an approval.

## Submission package review

### Declared design-verification workflow

`review_design_workflow` uses `input_path` and `output_path` to review a
reusable YAML/JSON ledger before selecting candidates by cost. It does not
generate a design or infer the complete task requirements.

- `evidence`: overall scope and assumptions.
- `sources`: entries with `id`, `path`, lowercase `sha256`, `role`
  (`criteria`, `analysis`, `deliverable`) and a nonempty `locator`.
  The tool reads the actual files and reports changed hashes.
- `requirements`: entries with `id`, `description`, boolean `hard`, unique
  nonempty `cases`, `operator` (`le`, `ge`, `eq`, `is_true`), `limit`, `unit`
  and `source_ids` referencing criteria. Boolean checks require `limit: true`
  and `unit: boolean`.
- `candidates`: entries with unique `id`, `observations` and `deliverables`.
  Observations contain `requirement_id`, `case`, `value`, matching `unit`,
  `verification` (`verified`, `unverified`), `evidence_ids` and `evidence`.
  A missing value must be null and unverified; missing cases remain visible.
  Deliverables contain a deliverable-role `evidence_id`, `requirement_ids`,
  `verification` and `evidence`. Reviewed deliverable links must cover every
  hard requirement before a candidate is eligible.
- Optional candidate `cost` contains nonnegative `value`, `unit`,
  `verification`, `evidence_ids` and `evidence`. Missing/unverified costs
  prevent selection; incomparable cost units are rejected.

Failed hard checks exclude candidates. Unknown hard checks, changed evidence and
missing reviewed deliverables cannot become a pass. Selection is only the
lowest supplied cost among the eligible declared candidates, not a globally
optimal or certified design. Up to 50 source entries, 100 requirements,
1,000 requirement/case combinations and 20 candidates are supported.
Evidence is bounded to 16 MiB per file and 64 MiB total.

Verification labels are caller assertions, not proof. Establish model and
load-path validity independently; use `review_source_claims` for actual
workbook-cell consistency and `review_submission_package` for file formats,
headers and required rows. Hashes do not establish source authority,
revisions, physical applicability or truthful measurement extraction.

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
    key_value_sheets:
      DesignPoint: {DesignLoad_tons: number, Method: string}
    allow_extra_sheets: true
  - {name: plan.dxf, format: dxf}
  - {name: calculations.pdf, format: pdf}
  - {name: design_basis.md, format: markdown}
  - name: programme.json
    format: json
    required_fields: {rig_count: integer, assignments: object, pads: array}
```

List all required root-level files and, for each XLSX, specify table sheet
first-row headers in order in `sheets` and/or two-column sheets in
`key_value_sheets`. The latter checks exact required keys in column A and
finite numeric or nonempty string values in column B; missing and duplicate
required keys are flagged. Formulas must have cached values. Extra keys are
ignored. Alternatively, use `template_path` instead of both sheet
specifications to read sheet names and first-row headers from a supplied XLSX
template. Set `allow_extra_sheets: true` when the task permits extra sheets;
the default flags them. For CSV use `format: csv` with either an ordered `headers` list or
`schema_path` pointing to a JSON object with an ordered `columns` array. The
report hashes these contract sources; their applicability still requires
review. Filenames and table columns not listed are flagged. XLSX,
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
with source hashes and issues, and cannot overwrite its input, archive or
contract sources.

`structure_matches` only means the supplied contract passed these checks.
The tool does not verify the contract, nested JSON, other data rows, contents of drawings or
calculations, engineering correctness or compliance. It does not run
automatically; the agent must invoke it with a supplied contract.

For selected XLSX table rows, add `row_coverage` to the corresponding file
specification. For example:

```yaml
  - name: results.xlsx
    format: xlsx
    sheets:
      Stations: [case, wall, fraction, shear]
    row_coverage:
      - sheet: Stations
        key_columns: [case, wall, fraction]
        numeric_columns: [shear]
        required_rows:
          - [case-1, wall-A, 0.25]
          - [case-1, wall-A, 0.5]
        evidence: source for the required combinations and result columns
```

When every combination of the key values is required, replace `required_rows`
with `required_combinations`, listing the values for each key column:

```yaml
        required_combinations:
          case: [case-1, case-2]
          wall: [wall-A, wall-B]
          fraction: [0.25, 0.5]
```

This example requires eight rows. Supply exactly one of the two forms, and take
the values from the governing documents rather than from the workbook under
review. If only some combinations apply, list them in `required_rows`.

Each specified sheet must have an explicit or template-derived header
contract. The tool checks up to 5,000 required keys and 5,000 data rows:
missing keys, duplicate or invalid keys, and missing, formula or nonfinite
numeric values are reported. Text and numeric keys are compared exactly;
blank numeric values and formulas are not treated as verified results. Extra
valid keys are permitted; `numeric_columns` may be empty for key-only
checks. A match does not establish that the supplied rows cover all cases,
that the results are correct, or that the requirements were interpreted
correctly. Additional workbook sheets can be allowed with
`allow_extra_sheets: true`.

To compare selected literal values in every populated row, list both column
names in `numeric_columns` and add, for example:

```yaml
        comparisons:
          - demand_column: demand
            capacity_column: capacity
            evidence: source for the comparison and matching units
```

Both names must be distinct numeric columns. The check flags a signed demand
greater than its capacity, including on extra rows. Equality passes this
comparison. Formula cells and missing or nonfinite values are flagged rather
than compared. The caller must verify sign conventions, units, combinations,
capacity applicability and all source values; no formulas are evaluated,
no units are converted, and a passing comparison does not establish design
adequacy.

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

## Cost build-up

`calculate_cost_buildup` adds a project's own percentages, factors, tiers and fixed
amounts to direct costs. The order of `steps` and each `applies_to` decide the result,
so take both from the governing document. This example is synthetic:

```yaml
currency: USD
evidence: "Example estimating instructions, section 4"
round_each_step_to: 2          # omit to keep full precision
items:
  - {id: "Pump room", amounts: {labor: 12000, material: 30000}, evidence: "Takeoff A"}
  - {id: "Yard", amounts: {labor: 5000, equipment: 2500}, evidence: "Takeoff B"}
steps:
  - {name: "site overhead", rate: 0.08, applies_to: [labor], evidence: "4.1"}
  - {name: "office overhead", rate: 0.05, applies_to: [direct, "site overhead"], evidence: "4.2"}
  - {name: "escalation", factor: 1.03, applies_to: [subtotal], evidence: "4.3"}
  - name: "bond"
    applies_to: [subtotal]
    tier_method: progressive   # or whole_amount
    tiers: [{up_to: 25000, rate: 0.02}, {up_to: null, rate: 0.01}]
    evidence: "4.4"
  - {name: "permit", amount: 750, evidence: "4.5"}
stated_totals: {project: 58000}
```

`direct` is an item's amounts together, and `subtotal` everything before the step.
`rate: 0.08` is 8 percent; `factor: 1.03` adds 3 percent. Tiers and fixed amounts are
worked out for the whole project and shared in proportion to each item's base.
`stated_totals` compares figures already written for the project, an item or a step.
The report gives every step's base, addition and running subtotal. It is arithmetic
only: it does not check quantities, rates, order or whether a cost is included twice.

## Project document inventory and cross-format search

`search_project_documents` inventories or searches across an entire project folder
(or explicit `paths`), covering PDFs (text plus `/Annots` markups), DOCX (body,
tables, headers, footers, footnotes, endnotes, comments and tracked deletions),
XLSX/XLSM (all sheets including hidden sheets plus cell comments), CSV, EML, DXF,
JSON, XML, YAML, IDF, LOG, TXT and MD.

- `mode: "inventory"` (default) lists every indexed file with page/sheet counts,
  hidden Excel sheets, comment/annotation counts, tracked deletions and detected
  status flags (`SUPERSEDED`, `VOID`, `CANCELLED`, `DRAFT`, `ADDENDUM`, `RFI`,
  `BULLETIN`, `HOLD`, `REVISION`).
- `mode: "query"` runs keyword or regex search across all formats simultaneously
  and returns exact `(path, locator, snippet)` hits.

## General 2D DXF inspection and spatial checks

`inspect_dxf_geometry` opens a DXF layout (default `"Model"`), reports `$INSUNITS`
and metre conversion, extents, every layer's on/off/frozen state, entity counts,
true lengths and areas (lines, arcs, circles, bulged polylines, splines, hatches
and exploded `INSERT` blocks via `virtual_entities`), block counts with `ATTRIB`
tags, and cleaned `TEXT`/`MTEXT`/`DIMENSION` strings with coordinates.

Optional `spatial_checks` run exact 2D Shapely comparisons between `layer_a` and
`layer_b` (single layer name or list of layer names):
- `mode: "overlap"`: interior crossings or area/line overlaps.
- `mode: "touch"`: 0-distance contacts and overlaps.
- `mode: "clearance"` with `min_clearance`: pairs separated by less than `min_clearance`.
- `mode: "containment"`: verifies whether every entity in `layer_a` lies inside
  the polygon union of `layer_b`.

## Visual and structural revision diff

`diff_engineering_files` compares `path_a` (baseline) against `path_b` (revised):
- **PDF**: renders `page_a` and `page_b` with `pypdfium2`, overlays changes
  (red = removed, blue = added, gray = unchanged) directly into the next turn
  like `view_image`, reports changed `crop_px` regions, and diffs stored text.
- **IFC**: compares elements by `GlobalId` for added/removed items, class/name/type
  changes, `Pset_*`/`Qto_*` diffs, and world bounding-box shifts exceeding
  `ifc_tolerance_mm`.
- **XLSX / DOCX / DXF / JSON / text**: reports sheet/cell value & formula diffs,
  paragraph diffs, layer/block/text/length deltas, or structural/unified diffs.

## 3D IFC routing connectivity, slope and property audit

`check_ifc_connectivity` audits selected IFC elements (default
`IfcDistributionElement`, optional `system_name` filter) by combining explicit
`IfcRelConnectsPorts` / `IfcRelConnectsElements` edges with 3D surface proximity
within `gap_tolerance_mm`. It reports connected components (exposing disconnected
islands), degree-0 isolated elements, degree-1 open ends, per-class world-Z
elevation bounds (`elevation_by_class` and optional clear-height intrusion
screening via `forbidden_z_band_m: [z_low_m, z_high_m]`), clear vertical
stacking access headroom between plan-overlapping horizontal runs
(`min_achieved_vertical_stack_gap_mm`, `tightest_stacked_pairs`, and optional
`min_vertical_stack_gap_mm` violation checks), principal-axis segment
lengths and slopes (`%` / `deg`, with optional `min_slope_pct` / `max_slope_pct`
outlier checks), 3D consumer/entry reach (`target_classes`, `target_points_m`,
`max_reach_mm`), and `Pset_*`/`Qto_*` coverage (including `required_psets` such
as `"Pset_PipeSegmentCommon.NominalDiameter"`).

## Coordinate-based PDF table, annotation and form extraction

`extract_pdf_tables` extracts 200-dpi character bounding boxes via `pypdfium2`
(matching `view_image` `crop_px` coordinates), clusters word spans into horizontal
rows and aligned multi-column tables (`header`, `rows`, `bbox_px`), and also
returns PDF `/Annots` markup comments and `/AcroForm` field values.

## Declarative 3D IFC4 authoring and routing

`build_ifc_model` creates a new IFC4 file or extends an existing `base_ifc_path`
on the serve side via `ifcopenshell` (even when the task container lacks
`ifcopenshell`), and optionally emits a standalone Python 3 generator script at
`output_script_path` (such as `output/solution.py` accepting `sys.argv[1]`).
Supply `output_ifc_path` plus either inline `spec` or `input_path` YAML/JSON:

```yaml
length_unit: METRE          # METRE or MILLIMETRE (for new models)
input_unit: auto            # auto (model unit), m, mm, ft, or in
project_name: CampusPhase1
elements:
  - ifc_class: IfcBuilding
    name: DataHall-1
    shape: polygon
    footprint_xy: [[0, 0], [60, 0], [60, 35], [0, 35]]
    elevation_z: 0.0
    height: 11.5
    psets:
      Pset_BuildingCommon: {NumberOfStoreys: 2}
  - ifc_class: IfcDiscreteAccessory
    name: Bollard-01
    object_type: BOLLARD
    shape: cylinder
    base_xyz: [5.0, -4.0, 0.0]
    diameter: 0.273
    height: 1.0
routes:
  - name: CHW-Supply
    system_name: CHW-S
    ifc_class: IfcPipeSegment
    fitting_class: IfcPipeFitting
    insert_fittings: true
    profile: {shape: circle, diameter: 0.15}
    psets:
      Pset_PipeSegmentCommon: {NominalDiameter: 150.0}
    auto_route:
      start_xyz: [0.3, 9.9, 3.3]
      via_xyz: [[0.3, 3.2, 3.3]]
      targets_xyz: [[8.0, 2.5, 2.2], [8.0, 7.5, 2.2]]
      z_range: [3.1, 3.6]
      trunk_z: 3.3
      grid_step: 0.25
      obstacle_clearance: 0.06
      add_drops: true
    supports:
      spacing: 2.5
      anchor_z: 4.2
      diameter: 0.02
```

For explicit centerlines, pass `waypoints_xyz: [[x, y, z], ...]` (and optional
`branches: [{waypoints_xyz: [...]}]`) instead of `auto_route`. When `validate`
is `true` (default), the report includes EXPRESS schema, spatial containment,
and whole-model solid-intersection clash counts. Always verify task-specific
constraints, clearances, reach, and layout visually with `render_ifc_views`,
`check_ifc_geometry_candidates`, and `check_ifc_connectivity`.

## Declarative 2D DXF authoring

`build_dxf_drawing` creates a new R2010+ DXF or edits an issued
`template_dxf_path` on the serve side via `ezdxf` (preserving template layers,
blocks, styles, `$INSUNITS`, and layouts) and verifies readback automatically.
Supply `output_dxf_path` plus either inline `spec` or `input_path` YAML/JSON:

```yaml
units: MM
layers:
  - {name: M-CTWR-SCHD, color: 3}
  - {name: E-CABL-PLAN, color: 1}
update_attribs:
  REV: "B"
  DRAWN_BY: "EOR"
schedule_tables:
  - mode: lines
    layer: M-CTWR-SCHD
    origin_xy: [10, 200]
    text_height: 2.5
    records:
      - tag: PLANT
        values: {CELLS: 4, TOTAL_KW: 180}
  - mode: grid
    layer: E-CABL-PLAN
    origin_xy: [10, 140]
    title: CABLE SCHEDULE
    headers: [CABLE_ID, CONDUCTOR, CONDUIT]
    rows:
      - [C-01, "3x500 kcmil Cu", "4 in EMT"]
polylines:
  - {layer: E-CABL-PLAN, points_xy: [[0, 0], [120, 0], [120, 80]], closed: false}
rectangles:
  - {layer: E-CABL-PLAN, min_xy: [140, 10], max_xy: [190, 50]}
dimensions:
  - {layer: E-CABL-PLAN, p1_xy: [140, 10], p2_xy: [190, 10], base_xy: [165, 0]}
```

Inspect finished drawings with `inspect_dxf_geometry` (including 2D Shapely
`spatial_checks`) and `view_image`.

## Global MILP and 2D site layout optimization

`solve_engineering_optimization` solves coupled discrete combinatorial (`mode:
"milp"`) or 2D parametric site/rooftop layout (`mode: "site_layout_2d"`)
problems globally on the serve side via `scipy.optimize` (HiGHS MILP and
multi-start differential evolution) and `shapely`.

### MILP mode (`mode: "milp"`)

Returns up to `num_solutions` (Top-K) distinct optimal feasible solutions with
per-constraint slack margins, or an automatic L1 elastic `infeasibility_diagnosis`
identifying conflicting constraints when infeasible:

```yaml
mode: milp
sense: minimize
num_solutions: 3
variables:
  - {name: opt_A, type: binary, cost: 120}
  - {name: opt_B, type: binary, cost: 145}
constraints:
  - id: MIN_KW
    terms: {opt_A: 500, opt_B: 750}
    op: ">="
    rhs: 600
```

### 2D site layout mode (`mode: "site_layout_2d"`)

Places movable and fixed pads inside `site_boundary_xy` (or `site_bounds_xy`)
under `default_boundary_setback`, `exclusion_zones`, pairwise `separations`,
`point_distances` (such as distance to a road polyline), 3D `los_screening`
(acoustic/visual barrier height above source-receiver sightline), and
obstacle-avoiding 2D `corridors` (utilities/roads avoiding excluded pads and
wetlands within `max_length`), returning `footprint_xy` polygons and
`waypoints_xy` polylines ready for `build_ifc_model` or `build_dxf_drawing`:

```yaml
mode: site_layout_2d
site_bounds_xy: [[0, 0], [160, 120]]
default_boundary_setback: 8.0
exclusion_zones:
  - {id: WETLAND, polygon_xy: [[60, 40], [95, 40], [95, 75], [60, 75]]}
pads:
  - {id: DC1, size_xy: [40, 25], height_z: 12.0, phase: 1}
  - {id: DC2, size_xy: [35, 22], height_z: 12.0, phase: 2}
  - {id: GEN, size_xy: [12, 8], height_z: 3.5, phase: 1}
  - {id: SUB, size_xy: [16, 14], height_z: 5.0, phase: 1}
separations:
  - {id: GEN_DC1, pad_a: GEN, pad_b: DC1, min_distance: 10.0}
point_distances:
  - {id: SUB_ROAD, pad: SUB, polyline_xy: [[0, 10], [160, 10]], max_distance: 18.0}
los_screening:
  - {id: GEN_NOISE, source_pad: GEN, source_z: 3.0, receiver_xy: [80, 120], receiver_z: 1.5, barrier_pads: [DC1]}
corridors:
  - {id: MV_P2, from_pad: SUB, to_pad: DC2, avoid_pads: [DC1, GEN], max_length: 170.0}
```

