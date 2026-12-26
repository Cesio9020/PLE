# Electrical engineering

Tools are grouped in `interconnection/` (interval-load and equipment-list
checks), `cable_design/` (cable, raceway, thermal and cost checks), and
`device_takeoff/` (reviewed device observations and priced assemblies).
`source_rows.py` remains a shared electrical source-data utility.

## Power and data dependency screening

`review_power_data_dependencies` screens one caller-specified scenario. It
models a directed acyclic graph where every listed dependency is required.
It does not discover alternative feeds, verify evidence or authorize an
operation. The YAML input is passed as `input_path` and a JSON report is
written to `output_path`; the output cannot replace the input.

```yaml
scenario: "POI open after witness test"
scenario_evidence: "signed agreement and test record, with time basis"
horizon_hours: 6
inventory_complete: false
inventory_evidence: "source paths reviewed; alternatives not fully verified"
nodes:
  - id: poi_supply
    kind: source
    state: unavailable
    evidence: "POI open under the chosen scenario"
  - id: rtu_power
    kind: dependent
    evidence: "station power path"
    dependencies:
      - {node: poi_supply, kind: power, evidence: "reviewed one-line"}
    backup_hours: 5.5
    backup_evidence: "UPS runtime at load, assumed initially charged"
  - id: inverter_data
    kind: dependent
    evidence: "inverter controller and point source"
    dependencies:
      - {node: poi_supply, kind: power, evidence: "controller source"}
    backup_hours: null
    backup_evidence: "alternative controller supply not established"
  - id: live_telemetry
    kind: dependent
    evidence: "RTU and inverter point chain"
    dependencies:
      - {node: rtu_power, kind: power, evidence: "RTU supply"}
      - {node: inverter_data, kind: data, evidence: "inverter point source"}
    backup_hours: 0
    backup_evidence: "no modeled fresh data alternative"
required_nodes: [live_telemetry]
```

All values are scenario inputs, not inferred facts. A source is `available`,
`unavailable` or `unknown` **from scenario start through the horizon**;
there is no timed restoration. A dependent node has at least one prerequisite;
each edge is `power`, `data` or `other` and has its own evidence. The graph
must be acyclic, with unique node IDs and no repeated prerequisite. The
`backup_hours` value must be a nonnegative number or `null` for unknown.
Unknown `state` and `backup_hours` can also be omitted or set to `null`; the
report lists them by node in `missing_inputs` and uses uncertainty bounds,
not zero or a presumed available source. A known dependency may still govern
a calculable modeled loss while another input is unknown.
It is the time the **entire node** can remain functional after its first
dependency is lost, with backup initially ready and no recharge. Thus a UPS
can back up the RTU power node, but must not be assigned to a telemetry
node as a substitute for missing fresh inverter data.

Loss bounds are hours after scenario start. Unknown inputs use a lower and
upper bound; `null` with the corresponding `*_loss_unbounded: true` denotes
an infinite bound, not zero. The first dependency loss governs each node;
known node backup delays that loss. A loss exactly at the horizon is
`modeled_loss_by_horizon`, because the node cannot support an observation
at that instant. An unknown range crossing the horizon is `inconclusive`.
An incomplete or unknown inventory, or missing inventory evidence, prevents
an overall modeled-available result; node bounds still run and modeled loss
still describes the supplied graph, not the actual site. Missing inventory
fields appear in `missing_inputs` with `node_id: null`.

The checker does not simulate switching, alternative paths, restoration,
load sharing, recharging, transfer time, battery state, data freshness or
stale/forced values. Separate scenarios and engineering review are needed
for those. A node reported modeled available is not proof of valid telemetry,
code compliance or permission to operate.

## Supplemental Screen D and energization readiness

These two tools produce **partial reviews**, not interconnection approvals.
Both take `input_path` YAML (JSON is also accepted) and `output_path` JSON.
Outputs cannot replace the configuration; the solar tool also protects its
AMI workbook.

### `review_solar_minimum`

This applies caller-supplied criteria, not a universal DER rule. It reuses
`check_interval_load`'s XLSX parser, cadence, completeness, endpoint and
evidenced-exclusion checks, and adds complete-calendar-month validation plus
a prior-memo comparison. This example's values are illustrative:

```yaml
method: "selected example procedure"
review_date: "2025-07-14"
review_criteria:
  evidence: "reviewed procedure and disposition criteria"
  months: 12
  cadence_minutes: 15
  window_start: "10:00"
  window_end: "16:00"
  end_at_review_month: true
  study_on_failure: [E]
  study_on_inconclusive: true
interval_review:
  xlsx_path: /filesystem/ami.xlsx
  sheet_name: "AMI Interval Load"
  timestamp_column: A
  load_column: B
  first_data_row: 5
  last_data_row: 35044
  source_evidence: "source workbook and verified cells/units"
  criteria_evidence: "reviewed interval selection criteria"
  period_start: "2024-07-01T00:00:00"
  period_end_exclusive: "2025-07-01T00:00:00"
  cadence_minutes: 15
  window_start: "10:00"
  window_end: "16:00"
  window_end_inclusive: true
  capacity_kw: 1800
  capacity_evidence: "filed application or source memo"
  exclusions: []
  exclusions_confirmed: false
  exclusions_review_evidence: "event-record completeness not established"
prior_memo:
  id: "earlier memo identifier"
  minimum_load_kw: 1100
  cadence_minutes: 60
  countersigned: true
  evidence: "earlier memo analysis and review block"
```

Illustrative configuration only. Confirm the workbook, capacity, complete
record range, local-clock basis and endpoint interpretation independently.
The period must begin and end at midnight on the first of a month and match
the supplied number of months; `end_at_review_month` specifies whether its
end must coincide with the review month. Longest-continuous-period fallback
is not implemented and requires separate review. The
fixed-clock parser does not handle DST.

The output embeds the interval report and workbook SHA-256. If the
comparison is conclusive and the minimum differs from the supplied prior
value, `prior_memo_action` is `supersede_prior_screen_d`. Countersignature
does not suppress that recommendation. Missing intervals or unconfirmed
exclusions instead yield `recompute_review_required`. The tool does not
authenticate earlier signatures, flag or cross-reference source documents,
or file/sign the new memo.
If the prior memo or its minimum is unavailable, omit it or set it to `null`;
the interval screen still runs and `missing_inputs` identifies the missing
comparison basis. `minimum_differs` is `null`, and the prior-memo comparison
is `not_evaluated_missing_prior_minimum`; inspect the interval report separately.

To compare the memo's disposition with Screen D and caller-reviewed results
for the other supported screens, optionally add:

```yaml
supplemental_review:
  other_screens:
    - {screen: A, result: inconclusive, evidence: "reviewed feeder DER records"}
    - {screen: B, result: pass, evidence: "reviewed voltage study"}
  reported_disposition:
    value: advance_without_study
    evidence: "draft memo recommendation"
```

Other screen results are `pass`, `fail`, `inconclusive` or `not_applicable`;
each needs evidence. Omitted screens are `not_reviewed`, not passes. Screen D
comes from the interval calculation, not caller transcription. The supplied
criteria determine which failed screens and whether inconclusive screens
indicate a study; other failures are study candidates. An inconclusive screen
never counts as passed. A claimed
`advance_without_study` is flagged if any screen fails, is inconclusive, or
was not reviewed. Other supported reported values are `advance_to_study`,
`return_for_deficiency` and `undetermined`. Other screen outcomes,
applicability, the memo, and evidence are not independently verified. Even
when all applicable screens pass, other requirements and overall
interconnection approval remain unchecked.

### `review_interconnection_readiness`

Use an **operation-specific** inventory for `supplemental_review`, `pto`
or `backfeed`; there are no automatically inferred PTO/backfeed conditions.
Required input:

```yaml
project_id: "application identifier"
operation: backfeed
review_date: "2025-07-14"
target_date: "2025-07-29"
inventory_complete: false
inventory_evidence: "partial source review; remaining conditions unresolved"
requirements:
  - id: customer-inspection
    topic: "Customer inspection acceptance"
    scope: in_scope
    scope_evidence: "operation-specific requirement or unresolved applicability"
    state: unresolved
    criterion_evidence: "applicable clause and acceptance criterion"
    record_date: "2025-07-14"
    record_evidence: "source record and locator"
    owner: "responsible organization or 'assignment required'"
    action: "Resolve applicability and obtain required acceptance"
    forecast_date: null
    forecast_evidence: null
```

Each row requires the displayed fields except that `owner`, `action` and
forecast fields may
be omitted or null when unknown. A missing owner, or a missing action for a
pending item, is reported in `missing_inputs` and retained as null in the
handoff. IDs must be unique ignoring case. Scope is `in_scope` or
`separate_review`; state is `satisfied`, `blocked`, `unresolved` or
`not_applicable`. Cite the authority for any separate review or
nonapplicability; the tool does not validate that choice. It requires at
least one in-scope row and rejects record dates after the review cutoff.
Owners are caller-transcribed assignments or explicitly proposed owners,
not inferred from source authorship.

For pending in-scope rows, `forecast_date` and `forecast_evidence` are
independently retained when available; missing fields are listed and the
deadline comparison stays unknown until both are supplied. These mean a recorded
**completion forecast**, not an inspection booking or supplier lead time
alone. Forecasts never clear a blocker or establish actual completion.
Unknown forecasts remain unknown; dates equal to the target are included.
The tool does not compute dependencies, business-day leads or contingencies.

For a satisfied in-scope requirement whose verification is time-sensitive,
optionally add:

```yaml
    verification:
      basis: at_operation
      verified_through: "2025-07-08"
      evidence: "Historical observation; criterion requires confirmation at issuance"
    action: "Obtain required confirmation at issuance"
```

`at_operation` always requires reconfirmation: the tool has dates, not the
actual operation time or its evidence. For `date_bound`, the selected
`verified_through` date must cover the target date; `null` means coverage is
unknown. The supplied date describes evidence coverage, not an inferred expiry
or proof the condition failed. Reconfirmation keeps the result inconclusive,
requires an owner and action to be identified, and may have a separately evidenced forecast.
Omitting `verification` leaves timing unassessed; date-bound coverage is not
proof that a condition remains true or is valid at a particular time of day.

Known blockers return `blocked_on_record`. An omitted or null inventory
completeness determination or inventory evidence is recorded in
`missing_inputs`; it is not treated as a complete inventory. Unresolved
requirements, missing in-scope owner/action details, or an incomplete or
unsupported inventory return `inconclusive` when no blocker is recorded.
Only a complete, caller-confirmed inventory with evidence and no pending or
missing in-scope details
returns `documented_requirements_satisfied`, still with `status: partial`.
An incomplete or unsupported inventory always prevents a positive overall
deadline assessment; individual row forecasts remain visible, even if an
owner or action has yet to be identified.

To compare an explicitly transcribed memo conclusion with the ledger, add:

```yaml
reported_determination:
  decision: ready
  no_outstanding_items: true
  evidence: "memo recommendation and outstanding-matters section"
  addressed_requirements:
    - {id: customer-inspection, evidence: "memo inspection paragraph"}
```

`decision` is `ready`, `conditional`, `hold` or `uncertain`; `no_outstanding_items` is a
boolean or null when the memo makes no such assertion. A ready claim is
flagged when the selected ledger is blocked or inconclusive. A no-outstanding
claim is flagged when selected in-scope items remain pending, including
operation-time reconfirmation. Optionally list the ledger IDs explicitly
addressed in the memo, with document locators; the report lists selected
pending in-scope IDs not included. Omit `addressed_requirements` to skip this
comparison, or supply an empty list if no requirements are addressed.
This does not predict whether a future operation will fail. It does not read
the memo, judge whether its discussion is adequate, or verify the caller's
transcription; no flags do not prove the memo or readiness determination is correct.

For a letter and work-package handoff, set `prepare_handoff: true`. The report
then includes each selected pending in-scope item, its stated basis, owner,
action, verification and deadline information. Use this list to draft both
deliverables, preserving uncertainty and separating proposed from confirmed
owners. To compare each deliverable independently, transcribe its reviewed
coverage:

```yaml
deliverable_reviews:
  - id: letter
    evidence: "letter draft and reviewed paragraphs"
    addressed_requirements:
      - {id: customer-inspection, evidence: "letter inspection paragraph"}
  - id: work-package
    evidence: "work-package description as retrieved from service"
    addressed_requirements: []
```

An empty list means no selected items were transcribed as addressed. These
checks do not read either deliverable, assess the discussion, confirm creation,
or create an external work package. Check the actual service response and
identifier independently; a local draft is not a created work package.

This is a review ledger, not a source parser, engineering-compliance engine,
authorization, signature or OpenProject client. Retain the configuration
and original sources with the report. Do not report a work package as
created without executing and verifying the task's actual service.

## Division 26 specification support

These are partial preparation and review tools, not an automatic design,
complete specification editor, code-compliance check or submission generator.
Do not treat their output as approved engineering. All inputs, current source
revisions, guide tailoring, cross-references, project requirements, IFC
interpretations and calculations must be independently reviewed.

### Guide inspection and explicitly edited DOCX

`inspect_ufgs` reads a SpecsIntact XML `.SEC` using its declared encoding:

```yaml
source_path: /filesystem/guide.SEC
source_evidence: "current UFGS guide and revision"
```

The JSON report has the source SHA-256, tags and indexed text blocks with XML,
ancestor tags, and adjacent text. IDs are paths in the source XML and are only
valid for that exact file. This is an inspection index, not a fully flattened
guide: consult the original XML, including specifier notes, tables, adjacent
bracket text, tailoring tags, and English/metric alternatives. Inline
`MET`/`ENG` and `TAI` text is not automatically selected.
Omitted or null source evidence is listed in `missing_inputs`; the source
hash and inspection index remain available for independent review.

`review_ufgs_decisions` checks an explicit disposition for every indexed
non-note guide block, tied to the inspection hash:

```yaml
source_path: /filesystem/guide.SEC
source_evidence: "current UFGS guide and revision"
source_sha256: "<hash from inspect_ufgs>"
decisions:
  - {source_id: "14/3/2", action: retain, evidence: "reviewed project requirements"}
  - {source_id: "14/3/3", action: edit, text: "edited text", evidence: "project source and clause"}
  - {source_id: "14/3/4", action: omit, evidence: "reason and project source"}
```

IDs and choices are illustrative. This reports missing decisions, unresolved
brackets or blanks, and retained unit, tailoring or adjacent-choice markup.
It does not decide which options are correct, establish that a deletion is
appropriate, or account for all cross-block and table semantics. A complete
decision list is not proof of a complete or correct specification.
An omitted or null decision inventory, action, decision evidence, edit text
or source evidence is listed in `missing_inputs`. Blocks with incomplete
individual decisions remain in `undecided_source_ids`; missing source evidence
also prevents the comparison from reporting all blocks decided.
Other supplied decisions and detectable markup issues remain visible. A
matching source hash is still required.

`review_ufgs_flags` helps review a draft against the corresponding supplied
guide without editing either file:

```yaml
source_path: /filesystem/guide.SEC
source_evidence: "current guide and revision"
draft_path: /filesystem/section.docx
draft_evidence: "draft section"
```

It flags bracket, underscore-blank and `NOTE:` markers in the draft and
returns up to three similarity-ranked guide candidates per flagged paragraph,
including their source IDs, XML, adjacent text and neighboring indexed blocks.
It also reports hashes of both files. Only the first 200 flagged paragraphs are
returned; `flagged_count` and `truncated` disclose omitted flags. Candidates
are leads, not verified provenance, and neighboring blocks are not necessarily
alternatives. Inspect the original guide and project criteria before recording
explicit retain/edit/omit decisions. Missing markers do not prove a choice was
resolved correctly; deleted options, contradictory alternatives and damaged
wording may not be detected.
Missing guide or draft evidence is listed in `missing_inputs` without blocking
marker detection or similarity candidates; those candidates remain unverified.

`create_ufgs_docx` requires the original guide plus a manually authored,
ordered paragraph list. Each paragraph has the exact literal text, an
inspected `source_id` or `null` for a new paragraph, and evidence for the
decision. Set `source_sha256` to the inspection hash:

```yaml
source_path: /filesystem/guide.SEC
source_evidence: "current UFGS guide and revision"
source_sha256: "<hash from inspect_ufgs>"
paragraphs:
  - {text: "SECTION 26 20 00", source_id: null, evidence: "guide identity"}
  - {text: "INTERIOR DISTRIBUTION SYSTEM", source_id: null, evidence: "guide title"}
  - {text: "DATE LINE", source_id: null, evidence: "guide date"}
  - {text: "PART 1   GENERAL", source_id: null, evidence: "guide structure"}
  - {text: "1.1 GENERAL", source_id: null, evidence: "reviewed article heading"}
  - {text: "Retained and explicitly edited guide text", source_id: "14/3/2", evidence: "project source and clause"}
  - {text: "PART 2   PRODUCTS", source_id: null, evidence: "guide structure"}
  - {text: "Not used.", source_id: null, evidence: "reviewed project scope"}
  - {text: "PART 3   EXECUTION", source_id: null, evidence: "guide structure"}
  - {text: "Not used.", source_id: null, evidence: "reviewed project scope"}
  - {text: "-- End of Section --", source_id: null, evidence: "required format"}
```

This is a schema illustration, **not** a project specification; the ID, text,
evidence, title and choices must come from the actual source and project.
The tool requires a matching source hash, a matching section number, ordered
literal part headings, an end marker, and at least one substantive original
guide block retained verbatim. It rejects brackets and underscore blanks.
It does not prove that the edits correctly preserve all applicable guide
provisions, resolve every choice, use English units, maintain references, or
comply with the project. Numbering and headings are literal caller-authored
text, not automatic Word numbering. Keep the editing YAML as the audit trail;
the generated DOCX does not embed it. New text and deletions are explicit
editor decisions.

### IFC extraction

`extract_electrical_ifc` takes the same `source_path`/`source_evidence` fields
for an IFC4 model with one project and SI metre-based length units. It outputs
model SHA-256 and GUIDs, space geometry and projected areas in feet, fixture
positions/orientations and geometric space candidates, and explicit
`IfcPolyline` conduit axes with lengths, system membership and nominal
diameters. Unsupported geometry and ambiguous fixture candidates are reported,
not inferred. Fixture candidates use the horizontal projection and vertical
extent of a space and, when available, matching IFC storey relationships, not
explicit room containment; both geometric and filtered candidates are reported.
The fixture inventory groups uniquely assigned candidates by room GUID and
the fixture's `Pset_LightFixtureTypeCommon.Reference`, listing contributing
fixture GUIDs. Missing references, ambiguous spaces and unsupported placements
are listed separately in `unresolved_fixtures`; tags and object types are not
silently substituted. Grouped counts are model candidates, not verified room
assignments or proof that the model includes every luminaire. Reconcile the
references with the issued luminaire schedule and independently review the
model and design.
Projected area and vertical
extent do not establish floor plan or ceiling geometry. Nominal conduit
diameter is not necessarily usable internal diameter.

Optional caller-selected routes sum ordered segment GUIDs for **one** raceway:

```yaml
routes:
  - id: "F1 raceway 1"
    segment_guids: ["<first IFC GUID>", "<second IFC GUID>"]
    evidence: "reviewed IFC segments and feeder schedule"
```

Segments must be unique, supported and connected in the given order; either
axis direction is accepted with a 0.00001-ft endpoint tolerance. Route
selection, missing elements, branches, feeder assignment, parallel sets,
fittings, and model currency remain the user's responsibility.
Omitted or null source evidence, route evidence or segment selections are
listed in `missing_inputs` without blocking model extraction or other routes.
An unknown selection has no route length; when selected segments are known
but evidence is missing, `length_ft` is null and `conditional_length_ft`
shows their geometric sum. Omitted `routes` requests no route review;
explicitly null `routes` records an unknown route inventory.

### Generator step screen

`check_generator_steps` calculates voltage dip as
`100 * xd2 * S / (kVA + xd2 * (S + prior running kVA))`, where `S` is the
step's starting kVA, and recovery time as `base_s + seconds_per_pct_dip * dip`.
Take the recovery coefficients, limits and first-step rule from the project's
generator basis, and use another method if the project prescribes one. Nothing is
extracted from a schedule automatically.

```yaml
basis_evidence: "generator sizing basis, revision and clauses"
generator_evidence: "generator data sheet and revision"
limits_evidence: "applicable standard and clause"
alternator_kva: 100
xd2: 0.1
rated_power_factor: 0.8
standby_kw: 80
max_dip_pct: 5
max_recovery_s: 1
recovery_model: {base_s: 0.6, seconds_per_pct_dip: 0.08, evidence: "generator sizing basis, recovery clause"}
emergency_in_first_step: true
loads:
  - {tag: E, starting_kva: 20, running_kva: 10, emergency: true, evidence: "load schedule"}
  - {tag: M, starting_kva: 40, running_kva: 20, emergency: false, evidence: "load schedule"}
steps: [[E], [M]]
```

Each listed load must appear once. Set `emergency_in_first_step` to whether the
project requires every emergency load in step 1; later ones are always listed, but
are an issue only when it is true. Without a `recovery_model`, dip is still
calculated and recovery is unknown. The
report flags missing loads and exceeded supplied dip, recovery or total-running
limits. Omitted or null generator model values and numerical limits are listed
in `missing_inputs`, as are omitted load starting/running kVA or emergency
classification. Unaffected sequence and running-load calculations
continue, while dependent values and comparisons remain unknown. Missing
generator or limit evidence is also reported: numerical dip, recovery and
running-load results remain available, but affected limit comparisons are
withheld until the relevant evidence is supplied. Optional source-backed ordering constraints can require all loads in
one group to occur in an earlier step than all loads in another:

```yaml
step_order_constraints:
  - id: transfer-order
    before: [E]
    after: [M]
    evidence: "reviewed transfer-switch sequence requirement"
```

Missing constrained loads make the ordering comparison inconclusive. The
ordering check does not verify elapsed seconds or demonstrate that individual
loads can be staged after their transfer switch closes; separately substantiate
the transfer delay, starter controls and settings. The screen does not establish that the schedule is complete or that the
emergency classification, generator, limit or calculation method applies,
optimize step count, or check restoration timing.

### Package review

`review_spec_package` checks an explicitly listed nested package against a
caller-supplied workbook contract and selected DOCX structure:

```yaml
archive_path: /filesystem/submission.zip
source_evidence: "reviewed package and task scope"
sections:
  - {path: "specs/26 20 00.docx", number: "26 20 00"}
known_sections: ["26 20 00", "26 08 00"]
workbook_contract:
  path: design_basis.xlsx
  sheets:
    Summary: [id, value]
    Notes: [item, comment]
  require_rows: [Summary]
```

List **all** required delivered section paths and all known project section
numbers, including legitimate sections delivered separately. The tool reports
missing and unexpected files, missing sheets/headers, empty core sheets,
literal part/article/end headings, brackets/blanks, `NOTE:` heuristics and section
references not in the supplied known list. Extra workbook columns are allowed.
It counts rows but does not check their required contents, formulas, retained
guide text, completeness or calculation correctness. `structure_matches`
means only that these limited checks found no issue, not that the package is
ready for submission or compliant.

### Three-phase short-circuit calculation

`calculate_short_circuit` calculates a radial network from utility and
transformer complex impedances, cable R+jX divided by parallel sets and
voltage-squared transformer referral. Take the motor rule from the project's
study basis or governing standard: `motor_contribution` gives the multiple of
full-load amperes and the bus voltages at which motors contribute. Motor current
is added arithmetically at each such bus and at upstream buses of the same
voltage. Motors at other voltages are neglected and listed in `issues`; use an
empty `voltages_v` list to neglect them all. Without a rule, any bus with motor
load has no total fault current. `prefault_voltage_pu` is optional and defaults
to 1.0. The tool does not carry motor current through transformers, use motor
impedances or model generators as sources; if the project's method requires
these, use that method instead.

```yaml
basis_evidence: "study basis document and revision"
prefault_voltage_pu: 1.0
motor_contribution: {fla_multiplier: 4, voltages_v: [480], evidence: "study basis, motor clause"}
source: {voltage_v: 12470, fault_mva: 250, x_r: 12, evidence: "current utility letter"}
buses:
  - id: MSB
    upstream: null
    voltage_v: 480
    motor_fla_a: 0
    minimum_rating_ka: 14
    standard_ratings_ka: [14, 18, 22, 25, 35, 42, 50, 65, 85, 100]
    evidence: "reviewed one-line and motor inventory"
    elements:
      - {kind: transformer, primary_v: 12470, secondary_v: 480, kva: 1000, impedance_pct: 5.75, x_r: 6.5, evidence: "current utility letter"}
      - {kind: cable, length_ft: 100, sets: 2, r_ohm_per_1000ft: 0.05, x_ohm_per_1000ft: 0.05, evidence: "selected IFC route and conductor"}
```

Add a bus for each connection, pointing `upstream` to the supplying bus; use
`null` only for a branch connected directly to the utility source. List
transformers and cable sections **in source-to-load order**. A dry-type
transformer primary cable, transformer, and secondary cable can all be in one
bus's `elements`; `primary_v` must match the preceding voltage and the final
voltage must match the bus. Provide actual local motor FLA on each bus, not an
already-accumulated upstream total. The report lists contributing motor buses
and chooses the first caller-supplied standard rating at or above the computed
total and applicable minimum. Unavailable ratings are flagged. The example
values and topology are illustrative, not a project design.
Omitted or null motor FLA, minimum ratings or standard-rating lists are
reported in `missing_inputs`. Utility fault current remains available, but a
bus with an unknown relevant motor contribution has no total fault current or
selected rating. A missing rating input also prevents rating selection. Known
motor contributions are listed separately, not substituted for missing motors.

These are bolted three-phase symmetrical results for the supplied topology.
They do not determine cable sizes or topology, resolve conflicting motor data,
assess minimum faults, ground faults, asymmetrical duty, protective
coordination or arc flash, or approve equipment ratings.

### Indoor photometrics

`calculate_photometric_project` calculates rectangular rooms with one fixture type
and a common mounting height. The `method` mapping must come from the project's
calculation basis or governing standard: work-plane height, grid spacing, offset
of the first grid point from the wall, and `interreflection`. The
`average_reflectance` option computes
`rho / (1 - rho) * (flux * LLF - direct average * floor area) / room surface area`
with area-weighted reflectance; `none` reports direct illuminance only. If the
project states a different procedure, use that instead. `luminaire_axis_deg` is
the photometric zero axis measured from +X and defaults to 0.

LM-63-1995, 2002 and 2019 Type C `TILT=NONE` files are read, with increasing
vertical angles from 0 to 90 or 180 degrees and either one horizontal plane or
planes spanning 0 to 90, 180 or 360 degrees. The candela multiplier is applied,
rated lamp lumens are not substituted for integrated flux, and non-unit ballast
factors are rejected. The mapping for one room is:

```yaml
photometric_path: /filesystem/L1.ies
photometric_evidence: "E-501 and current luminaire photometric file"
basis_evidence: "calculation basis document and revision"
method:
  work_plane_height_ft: 2.5
  grid_spacing_ft: 1
  grid_offset_ft: 0.5
  interreflection: average_reflectance
  evidence: "calculation basis, grid and interreflection clauses"
room_id: "example"
room_evidence: "reviewed rectangular IFC space and fixture elevations"
origin_ft: [0, 0]
width_ft: 20
depth_ft: 12
ceiling_height_ft: 10
mounting_height_ft: 10
reflectances: {ceiling: 0.8, wall: 0.5, floor: 0.2, evidence: "A-601 room row"}
light_loss_factor: 0.81
input_watts: 30
watts_evidence: "E-501 type and row"
layout:
  mode: model
  positions_ft: [[5, 6], [15, 6]]
  evidence: "reviewed IFC fixture IDs and room assignment"
```

Positions and origin are absolute XY feet; heights are feet **above the
finished floor**. To evaluate an explicitly changed quantity, replace `layout`
with `{mode: revised, quantity: 4, evidence: "reviewed redesign"}`. Fixtures are
spaced uniformly, row by row, with the column count that best matches the room
proportions, or with the optional `columns`. Where the project prescribes another
layout, supply its positions with `mode: model`. A 1e-9 relative tolerance is used at the grid
count boundary to avoid losing grid points through IFC unit-conversion
roundoff. The report includes integrated luminaire flux, direct and
interreflected illuminance, average/minimum, uniformity and room LPD.
The report compares the supplied input watts with the LM-63 header watts using
a 1e-6 absolute and relative numerical tolerance. A difference or nonpositive
header wattage is flagged for review: it does not prove that the photometry is
wrong, but the listed candela distribution cannot be assumed to describe a
different luminaire merely because its input wattage was changed. A match also
does not establish that the photometry applies.
Omitted or null luminaire input watts are listed in `missing_inputs`.
Illuminance still runs, but power comparison and room LPD are not evaluated.
If watts are supplied without `watts_evidence`, illumination and the numerical
room LPD remain available, but the photometry-watts comparison is not evaluated.

`calculate_photometric_project` takes a list of these room calculations and
the relevant target and maximum uniformity for each. A project-level `method`
applies to rooms without their own. `target_margin` is the tolerance the project
allows on each target; use zeros when there is none. If it is missing, a room that
meets the target still passes, but one that misses it is `null`, not a failure.
Whole-building LPD uses total fixture watts and floor area:

```yaml
rooms:
  - calculation: {photometric_path: /filesystem/L1.ies, ...: "other room fields above"}
    minimum_average_fc: 30
    max_uniformity: 3
    criteria_evidence: "lighting criteria document and clause"
target_margin: {average_fraction: 0.1, uniformity_fraction: 0.1, evidence: "calculation basis, margin clause"}
inventory_complete: false
inventory_evidence: "IFC space and fixture inventory review"
additional_loads:
  - {id: "exit signs", quantity: 3, input_watts: 2, evidence: "verified schedule and count"}
building_lpd_limit_w_ft2: 0.285
building_limit_evidence: "lighting power limit document and clause"
```

The abbreviated `calculation` above must be replaced with a complete room
mapping. Include all additional connected interior lighting loads not already
counted in the room calculations, with verified counts, watts and evidence;
avoid double counting. Supply `additional_loads: []` only after confirming
there are none. Omitted or null room criteria, building limit, inventory
confirmation, additional loads or watts are listed in `missing_inputs`.
Independent illuminance and target comparisons continue. Missing room or
additional-load watts leaves total watts and building LPD unknown; known wattage
subtotals are separately reported. An unconfirmed inventory or a room whose
supplied watts lack evidence or do not match a positive LM-63 header wattage
makes the building LPD comparison inconclusive even when an LPD subtotal is
available. Missing room criteria evidence withholds only that room's target
comparisons; missing building-limit evidence withholds the building comparison.
Neither tool extracts IFC geometry or criteria automatically,
checks obstructions, selects a minimum fixture count, establishes whether a
re-layout is buildable, or approves the lighting design.

## Feeder queue and capacity screening

`review_feeder_capacity` records caller-reviewed queue observations and
subtracts explicitly selected post-baseline projects from a cited capacity
baseline. It does not select authoritative sources or apply a withdrawal
policy. Use `extract_source_rows` where appropriate to copy workbook cells;
independently examine the actual study, queue, case records and other evidence.

Pass YAML as `input_path` and a JSON destination as `output_path`. This is a
generic example, not a finding about any real feeder:

```yaml
feeder: "F-1"
review_date: "2025-07-14"
baseline:
  capacity_kw: 1800
  as_of: "2024-10-15"
  evidence: "planning study, section 4"
  scope_evidence: "planning study, section 3"
adjustment_cutoff:
  excluded_through: "2024-05-15"
  evidence: "applicable adjustment method and publication date"
queue:
  as_of: "2025-07-14"
  evidence: "active queue export, date and sheet"
  inventory_complete: false
  inventory_evidence: "on-hold and case records not yet reviewed"
requested_kw: 3000
request_evidence: "pre-application request, page 2"
projects:
  - id: "older"
    treatment: exclude_by_date
    treatment_evidence: "queue date is outside the adjustment period"
    selected_observation: queue
    differences_review_evidence: null
    observations:
      - id: queue
        as_of: "2025-07-14"
        queue_date: "2024-04-03"
        feeder: "F-1"
        capacity_kw: 690
        status: "construction"
        evidence: "active queue export, sheet and row"
  - id: "A"
    treatment: already_in_baseline
    treatment_evidence: "planning study, section 3"
    selected_observation: queue
    differences_review_evidence: null
    observations:
      - id: queue
        as_of: "2025-07-14"
        queue_date: "2024-09-18"
        feeder: "F-1"
        capacity_kw: 1200
        status: "system impact study"
        evidence: "active queue export, sheet and row"
  - id: "B"
    treatment: deduct
    treatment_evidence: "post-baseline queue entry; baseline scope reviewed"
    selected_observation: queue
    differences_review_evidence: null
    observations:
      - id: queue
        as_of: "2025-07-14"
        queue_date: "2025-02-06"
        feeder: "F-1"
        capacity_kw: 1000
        status: "technical screening"
        evidence: "active queue export, sheet and row"
```

Use kW throughout, and quote ISO dates. `as_of` is the record's effective or
snapshot date, not the date it was read; `queue_date` may be `null` if unknown.
Provide every relevant project once, with separate observations for conflicting
or changing records. Select an observation by its exact ID and cite the basis
for each treatment: `already_in_baseline`, `deduct`, `exclude`,
`exclude_by_date`, or `unresolved`. `exclude_by_date` requires a cited
`adjustment_cutoff` and a selected queue date on or before its
`excluded_through` date. This is a date-based exclusion from the selected
adjustment method, **not** a finding that the project is physically included
in the baseline. Omit the cutoff when not using this treatment. Set its
inclusive date only when supported by the applicable rule; day-level dates
cannot establish the order of events occurring on the same day. The tool does
not infer a treatment from a date or status. Do not
deduct a project already reflected in the baseline. If a baseline project has
changed, been withdrawn or moved and its effect on the baseline is uncertain,
use `unresolved` or obtain a revised authoritative baseline; this tool cannot
add capacity back. If a selected deduction's capacity is omitted or null, the report lists
the missing value and known deductions but leaves the total deduction, candidate
capacity and claim comparison unevaluated. It does not substitute zero.

The report includes all observations, differences in feeder, capacity, status
or queue date, treatment evidence and the arithmetic candidate. Different
observations may represent legitimate changes, but require a cited
`differences_review_evidence` before comparison. Mark inventory complete only
after reviewing all relevant sources, including held and withdrawn projects
and case records. An incomplete inventory, queue snapshot older than the review
date, unresolved treatment or unreviewed difference makes the comparison
`inconclusive`. Even otherwise, `within_candidate` or `above_candidate` is
only a comparison with **caller-supplied screening arithmetic**. The candidate
may be negative and is not clipped to zero.

Optionally add a manually transcribed `reported_claim` to compare a response
against the selected scenario:

```yaml
reported_claim:
  value_kw: 800
  kind: upper_bound # conditional_candidate, current_available, or upper_bound
  tolerance_kw: 0 # caller-chosen absolute tolerance, in kW
  evidence: "response, page 1"
  baseline_kw: 1800
  baseline_scope_evidence: "response and selected baseline use the same study and scope"
  deductions: # complete list of deductions explicitly reported in the response
    - id: "B"
      evidence: "response, page 1"
```

`baseline_kw`, `baseline_scope_evidence`, and `deductions` are optional.
Omit `deductions` when the response's deductions have not been fully reviewed;
an empty list asserts that none were reported. The tool compares deduction
treatments only if baseline values match within the chosen tolerance and the
caller cites evidence that their scopes match. Different baselines may yield
the same candidate through valid different deductions, so those treatments
are not compared. A match in numbers alone does not establish current capacity
or an upper bound; such claims are flagged as unverified by this screen. The
checker does not read or authenticate the response, sources, or scope evidence.

The tool cannot verify source evidence, completeness, dates, source precedence
or baseline scope; it cannot resolve policy, changes within the baseline,
network thermal, voltage or protection limitations, or capacity reservations.
It does not establish current hosting capacity, perform a feeder study, or
approve an interconnection. Candidate values remain provisional even when a
comparison is produced.

## Interval load comparison

`check_interval_load` compares requested capacity in kW with the lowest
eligible kW load in a caller-specified daily window. It does not choose the
applicable rule, period, window or capacity, independently verify evidence,
perform other interconnection screens, or approve interconnection.

Supply either a CSV or an `.xlsx` workbook. For CSV, prepare exactly
`timestamp,load_kw` columns and one row per interval.
The timestamp is the **interval start**, in local fixed-clock
`YYYY-MM-DDTHH:MM:SS` format; load must be finite numeric kW. Preserve the
original workbook and independently check the selected data and units.
The tool only supports a regular local clock; it does not resolve
daylight-saving gaps, repeated hours or time zones. Do not use it as a final
check on data with ambiguous or discontinuous local timestamps.

Pass YAML as `input_path` and a JSON destination as `output_path`. The
destination must not be the same file as the configuration or source, including
through symbolic or hard links. The check runs before writing and does not
protect against concurrent filesystem changes between check and write.

Example configuration:
```yaml
csv_path: "/filesystem/readings.csv"
source_evidence: "meter workbook, sheet and cells"
criteria_evidence: "applicable procedure and section"
capacity_kw: 500
capacity_evidence: "application, page"
period_start: "2025-01-01T00:00:00"
period_end_exclusive: "2025-01-02T00:00:00"
cadence_minutes: 15
window_start: "09:00"
window_end: "17:00"
window_end_inclusive: false
exclusions_confirmed: false
exclusions_review_evidence: "event logs not yet reviewed"
exclusions: []
```

Set the period from the actual governing requirement, not this example.
To read a workbook instead, replace `csv_path` with the following fields:

```yaml
xlsx_path: "/filesystem/readings.xlsx"
sheet_name: "Interval readings"
timestamp_column: "B"
load_column: "D"
first_data_row: 3
last_data_row: 98
```

Select the exact worksheet, columns and **inclusive** row range from the
source; the tool does not discover them. Each selected row must contain a
literal Excel date-time or ISO timestamp text and a numeric kW value; blank
cells and formulas are errors. Formula cells must be independently verified
and replaced with documented literal values before use. The report records the
workbook selection and the worksheet cells containing the minimum. The
selected range must cover the required period: the tool checks timestamps
against the specified period, but cannot prove a user-selected range captures
all relevant records in the source workbook.

Period endpoints must be midnight, and the cadence must be a positive integer
divisor of 1,440 minutes. Select endpoint inclusion explicitly based on the
procedure. For each documented exclusion add `start`, `end_exclusive`, `reason`
and `evidence`; endpoints are quoted local timestamps aligned with the cadence.
Set `exclusions_confirmed` true only after reviewing the relevant event records
and entering all applicable exclusions. Cite that review even when no events
are excluded.

The report includes the observed minimum, its timestamp, interval counts, exclusions,
missing timestamps and cited evidence. Missing capacity or capacity evidence,
source or criteria evidence, exclusion confirmation or exclusion-review evidence is listed in
`missing_inputs` and leaves the comparison inconclusive without blocking the
observed minimum. `minimum_complete` requires all nonexcluded intervals in the
configured period, source and criteria evidence, evidenced exclusion
confirmation and a selected reading.
A missing interval prevents a pass, but a confirmed eligible reading below the
requested capacity establishes a failure even if other intervals are missing.
Unconfirmed exclusions or no selected readings make the comparison inconclusive.
The solar review will not supersede a prior minimum using an incomplete minimum.
Malformed, duplicate, nonfinite, off-grid
or out-of-period readings are errors. An excluded reading need not be present.
The tool does not check whether the project data, exclusions or assumptions
are correct; its status remains partial even when the comparison passes.

## Installed equipment-list comparison

`check_equipment_list` compares caller-documented installed manufacturer/model
identities with explicitly selected body rows of an `.xlsx` equipment list.
It flags a change from an optional previously documented model and reports
matching worksheet cells. It does not discover substitutions, inspect the
source evidence, infer which list is current, check firmware or certification
conditions, determine whether the inventory covers every protective device,
or grant a waiver or permission to operate.

Pass YAML as `input_path` and a JSON destination as `output_path`:

```yaml
xlsx_path: "/filesystem/equipment-list.xlsx"
edition: "2025-Q2"
edition_effective_date: "2025-04-30"
review_date: "2025-07-14"
current_edition_confirmed: false
edition_evidence: "edition cover; later editions not yet checked"
catalog_complete: false
catalog_evidence: "selected inverter rows; other categories not yet checked"
ranges:
  - sheet_name: "Inverters"
    manufacturer_column: "A"
    model_column: "B"
    first_data_row: 2
    last_data_row: 20
components:
  - site: "Site A"
    component: "inverter"
    manufacturer: "Example Manufacturer"
    model: "INV-200"
    evidence: "as-built equipment inventory, page 2"
    previous:
      manufacturer: "Example Manufacturer"
      model: "INV-100"
      evidence: "original checklist, page 1"
```

Select every applicable body range from the correct edition; include separate
ranges for relevant equipment categories. Every selected manufacturer/model
cell must contain literal nonempty text, not a formula. Matches ignore leading
and trailing whitespace and case only; punctuation and internal spacing must
match exactly. The report lists all matching cells, including duplicates.

Set `current_edition_confirmed` true only after checking for a later edition
effective on the review date. Set `catalog_complete` true only after verifying
that the selected ranges include all relevant listings for an absence check.
Omitted or null confirmation flags are listed in `missing_inputs`; the report
still records matching rows, without treating unknown confirmation as true.
An unconfirmed current edition makes every comparison inconclusive; an
incomplete catalog makes an unmatched model inconclusive. A model found in a
confirmed current edition is only a model match, even if other rows are missing:
it is never a finding of device or facility eligibility. Provide each installed
component separately and verify firmware, certification scope, all required
devices, signed dispositions and other project-specific conditions separately.

## Device observations and priced assemblies

`find_symbol_candidates` searches one PNG plan region for a caller-selected
symbol crop from a PNG legend. For example:

```yaml
template_path: "/filesystem/project/drawings/legend.png"
plan_path: "/filesystem/project/drawings/plan.png"
template_evidence: "reviewed legend, symbol R1"
plan_evidence: "issued device plan"
symbol_label: R1
template_box_px: [476, 456, 514, 487]
search_box_px: [1000, 550, 2000, 1100]
minimum_score: 0.8
minimum_spacing_px: 20
max_candidates: 100
```

Coordinates are `[left, top, right, bottom]` in original image pixels, with
right and bottom exclusive. Choose and verify both rectangles against the
actual images; the values above are only an example. Templates must be
4–200 pixels per dimension; search regions are limited to 4 million pixels.
The tool returns candidate boxes, normalized grayscale correlation scores,
source hashes and whether results were truncated. The minimum spacing is a
Chebyshev distance between match origins; nearby matches may be suppressed.
`suppressed_nearby_peaks` exposes threshold-passing local peaks near returned
candidates, up to `max_candidates`; its separate truncation flag reports when
more such peaks exist. These peaks can represent distinct nearby devices or
duplicate responses, and do not enumerate all missed symbols. Review them
individually; reducing spacing can help expose close symbols but also increases
duplicate responses. Never deduplicate different sheets by raw pixel distance:
use the issued match-line ownership and verified drawing registration.
It searches at **one scale and orientation**. Scores are not probabilities,
and results are **not counts**: backgrounds or similar symbols can match, and
small, rotated, obscured or low-scoring symbols can be missed. Review every
candidate and inspect the whole relevant drawing independently, including
match lines, addenda, keyed notes and enlarged plans.
Omitted or null symbol labels and template or plan evidence are listed in
`missing_inputs`; the returned boxes remain unverified image matches, not
identified device counts.

`aggregate_device_observations` aggregates explicitly reviewed observations
into takeoff, location and condition totals. The following is synthetic:

```yaml
evidence: "reviewed legend, plans and addendum"
legend:
  - type_mark: R1
    description: "duplex receptacle"
    evidence: "legend entry"
observations:
  - id: plan-A1
    sheet: E-201
    grid_bay: A1
    type_mark: R1
    condition: DRY-STUD
    count: 2
    disposition: counted
    evidence: "reviewed plan symbols"
  - id: unknown-A1
    sheet: E-201
    grid_bay: A1
    type_mark: null
    condition: null
    count: 1
    disposition: unresolved
    symbol_description: "unrecognized symbol"
    evidence: "reviewed plan"
```

Each observation has a unique ID and a `counted`, `reference`, `deleted` or
`unresolved` disposition. The caller must determine those dispositions,
including match lines, addenda and keyed notes. Non-counted observations
are reported separately; unresolved symbols have no type mark and are never
counted. Legend marks without counted observations appear with zero quantity.
`takeoff_rows` and `location_rows` have the requested column names;
`condition_totals` can be used to prepare assembly inputs. The tool does
**not** read drawings, identify symbols, verify conditions or establish that
the observations are complete.
An omitted or null observation count is listed in `missing_inputs`. Affected
totals are null, with `known_quantity` or `known_count` retaining the sum of
known counted observations; unrelated marks and groups remain calculable.
Missing counts on excluded observations do not affect counted totals.

After producing the final ZIP, optionally compare selected marks with its
root-level `takeoff.csv` by adding:

```yaml
takeoff_reconciliation:
  archive_path: "/filesystem/project/output/submission.zip"
  checks:
    - {type_mark: R1, mode: minimum}
  location_checks:
    - {type_mark: R1, sheet: E-201, mode: minimum}
    - {type_mark: R1, condition: DRY-STUD, mode: exact}
```

`minimum` flags a reported quantity below the caller-reviewed counted
observations; use it only when those observations are distinct devices.
`exact` requires a complete review of the selected type or group. If an
unresolved symbol could belong to that scope, an exact check is inconclusive,
unless the reported count is already below the known reviewed count. The
same rule applies to missing counted quantities for both minimum and exact
checks; `known_reviewed_count` records the lower bound. A missing unresolved
count also makes an exact check inconclusive within its scope, but does not
block a minimum check based on complete counted observations. The report gives
`unresolved_count_in_scope`: all unresolved symbols for type and
condition checks, or those on the selected sheet for sheet checks, and counts
inconclusive checks separately from issues. Location checks compare `locations.csv`
totals for the selected (sheet, type mark), across bays and conditions, or
(type mark, condition), across sheets and bays. Specify exactly one of `sheet`
and `condition` per check; `checks` may be empty when location checks are
present. Sheet, mark and condition values must match after surrounding
whitespace is stripped; filenames and sheet IDs are not treated as aliases.
An absent group is compared as zero and separately reported as absent. The
report hashes the ZIP and each CSV read, and rejects duplicate type marks,
duplicate full location keys or malformed quantities. A matching result does
not verify the observations, bay distribution, other device types, BOM, or
overall package completeness.

`calculate_device_bom` prices supplied assemblies by each item's combined
required quantity, then calculates the whole-carton purchase including the
specified spare fraction. For example, with synthetic counts:

```yaml
evidence: "reviewed counts and assemblies"
spare_fraction: 0.05
spare_evidence: "owner stock requirement"
items:
  - line_item: ACC-IG-CONDUCTOR
    description: "insulated grounding conductor"
    unit: EA
    carton: 10
    price_evidence: "project price list, item ACC-IG-CONDUCTOR"
    bands:
      - {minimum: 1, maximum: 2, unit_price: 3.75}
      - {minimum: 3, maximum: 23, unit_price: 3.36}
      - {minimum: 24, maximum: null, unit_price: 3.10}
assemblies:
  - type_mark: R4
    condition: IG
    device_count: 3
    evidence: "reviewed count and assembly"
    items:
      - {line_item: ACC-IG-CONDUCTOR, per_device: 1}
```

Price bands must cover all positive quantities consecutively, beginning at 1
and ending with a null maximum. Prices must be in whole cents. Each
type-mark/condition pair appears once and names its selected items and
integer per-device multiplicities. `bom_rows` contains attribution rows and
one `(PURCHASE)`/`(STOCK)` row per used item. The basket total sums only
attribution rows; the separate purchase total is informational. Price
selection uses the combined **required** quantity, not the purchased
quantity. The supplied spare fraction applies to every item, including labour:
independently determine whether that rule is appropriate to the task.
Omitted or null spare fractions, spare evidence, carton sizes and band prices
are listed in `missing_inputs`. Missing spares, their evidence or an item's
carton size leaves affected purchase quantities unknown without blocking
installed attribution. Missing prices leave affected extended prices unknown.
Complete totals are withheld when a row is unknown; `known_basket_total_usd`
and `known_purchase_total_usd` sum only calculable rows.

For an optional assembly screen, add `capabilities` and `capability_evidence`
to every item in the assembly, and add `review` to the assembly. It uses the
same requirement and forbidden-token format as `review_device_assembly`:

```yaml
review:
  requirements:
    - id: damp-box
      all_of: [BOX, DAMP]
      minimum_per_device: 1
      evidence: "reviewed box requirement"
  forbidden: []
```

The report includes each selected review and a summary of reviewed pairs and
missing or forbidden capabilities. Unreviewed pairs stay unreviewed, and a
match only reflects caller-supplied tags and requirements. Missing tags mean
not demonstrated, not proof of failure; verify product listings and the
applicable requirements. Pricing is unchanged, even if an assembly has issues.
If selected review inputs or product capability evidence are missing, pricing
can still proceed, but the assembly review summary records the missing inputs
and cannot claim that all selected requirements matched.
For example, a dry-only box must not be assumed suitable for a damp location,
and an unavailable required hood must be identified rather than invented.

The tool accepts supplied bands and does not resolve source conflicts.
It does not choose compliant assemblies,
verify counts, determine whether the catalogue contains required accessories,
or prove completeness, safety or cost optimality. Exporting the returned
rows and writing the full submission remain separate work.

`review_device_assembly` compares caller-supplied product capabilities and
requirements for one type-mark/condition pair:

```yaml
type_mark: R5
condition: DAMP
evidence: "reviewed assembly for damp receptacle"
items:
  - line_item: DEV-GFCI-20
    per_device: 1
    capabilities: [WET, GFCI, WEATHER-RESISTANT]
    evidence: "project catalogue, DEV-GFCI-20"
requirements:
  - id: wet-receptacle
    all_of: [WET, GFCI]
    minimum_per_device: 1
    evidence: "project wiring-device specification"
  - id: extra-duty-hood
    all_of: [WHILE-IN-USE, EXTRA-DUTY]
    minimum_per_device: 1
    evidence: "project wiring-device specification"
forbidden: []
```

Each requirement's tags and minimum must be satisfied by the **same item**.
`forbidden` can list objects with `token` and `evidence` to flag selected
items with a documented prohibited property. Missing tags are
`not_demonstrated`, not proof of failure; an evidenced item with a forbidden
tag and known quantity is reported as present. All requirements, item
properties and quantities are caller-supplied and require independent
verification. This comparison does not
establish catalogue completeness, suitability or code compliance. Document
unavailable required items rather than inventing a priced item.
Omitted or null inventories, item quantities, capability tags, product
evidence, review evidence or requirement fields are listed in `missing_inputs`.
Unevidenced item capabilities cannot establish forbidden presence or absence.
Known matches remain visible; checks that could change with missing data
are inconclusive or not evaluated. An explicitly empty forbidden list remains
different from an unknown list.

## Raceway circuit comparison

`check_raceway_circuit` checks one **already selected** candidate's ampacity
and voltage drop in an interior raceway. It is suitable only when the project
specifies the same methods: ambient factor
`sqrt((insulation_rating_c - ambient_c) / (insulation_rating_c - reference_ambient_c))`
and, for more than three current-carrying conductors per raceway, grouping
factor `sqrt(3 / N)`. It caps the corrected per-set ampacity at the supplied
termination limit. It does not choose conductor sizes or determine which
codes, loads, correction factors or limits apply.

Pass YAML as `input_path` and a JSON destination as `output_path`:

```yaml
circuit: "F1"
candidate_evidence: "cable engineering data and termination schedule"
criteria_evidence: "design standard, ampacity and voltage-drop sections"
load_evidence: "connected-load schedule and applicable load rules"
design_current_a: 200
vd_load_a: 160
sets: 2
phases: 3
system_voltage_v: 480
one_way_length_ft: 200
power_factor: 0.8
r_ohm_per_kft: 0.10
x_ohm_per_kft: 0.08
reference_ampacity_a_per_set: 200
reference_ambient_c: 30
insulation_rating_c: 90
ambient_c: 45
current_carrying_conductors_per_raceway: 6
termination_limit_a_per_set: 110
upstream_drop_pct: 1.4
upstream_evidence: "upstream circuit calculation and voltage base"
circuit_vd_limit_pct: 1.0
cumulative_vd_limit_pct: 2.0
```

The voltage-drop calculation uses
`k * I * (length_ft / 1000) * (R * pf + X * sqrt(1 - pf**2)) / sets`,
where `k` is 2 for single-phase and `sqrt(3)` for balanced three-phase.
Resistance and reactance are per 1,000 feet for the chosen installation;
length is one-way. Only lagging power factor and equal sharing among
parallel sets are supported. The upstream percentage must already be on the
appropriate voltage base and reflect any project-specific transformer reset;
the tool adds it without converting or verifying it. Supply separate ampacity
design and voltage-drop currents, limits, and evidence from the project.
The tool compares unrounded values, without automatically applying any
tolerance.

Missing numerical inputs and supporting evidence are listed in `missing_inputs`.
Available ampacity and voltage-drop calculations run independently and remain
conditional when evidence is missing. An evidenced ampacity bound below design
current or an evidenced nonnegative drop contribution above the cumulative limit
remains a failure; otherwise a comparison requiring missing inputs is not
evaluated. Upstream evidence is required for a cumulative pass or for relying
on the supplied upstream value.

This is a partial comparison, not a cable sizing, code compliance or safety
approval. It does not model duct-bank mutual heating or cable tray, select
cable or equipment, verify terminal compatibility, assess overcurrent
protection, grounding or raceway fill, validate the cited sources, or establish
complete circuit-path compliance. Check all of those independently.

## Shared duct-bank thermal comparison

`check_duct_bank` implements the simplified image-method equations in the
project design standard; use only if they apply to the installation. Input and
output paths work as for `check_raceway_circuit`:

```yaml
evidence: "standard, duct section, loads, thermal report, and vendor data"
earth_ambient_c: 25
conductor_rating_c: 90
earth_resistivity_k_m_w: 0.60
encasement_resistivity_k_m_w: 0.55
insulation_resistivity_k_m_w: 3.5
duct_resistivity_k_m_w: 6.0
air_resistance_k_m_w: 0.40
load_factor: 1.0
bank_center_depth_m: 1.0
envelope_width_m: 0.6
envelope_height_m: 0.4
ducts:
  - id: "D1"
    x_m: -0.1
    depth_m: 1.0
    inside_diameter_m: 0.08
    outside_diameter_m: 0.09
    occupied: true
    reserved: false
    conductor:
      circuit: "F1"
      current_carrying_conductors: 3
      operating_current_a: 100
      design_current_a: 120
      rac_ohm_per_m: 0.0003
      bare_diameter_m: 0.015
      insulated_diameter_m: 0.025
      termination_limit_a: 200
  - id: "D2"
    x_m: 0.1
    depth_m: 1.0
    inside_diameter_m: 0.08
    outside_diameter_m: 0.09
    occupied: false
    reserved: true
reported_ampacities:
  - circuit: "F1"
    ampacity_per_set_a: 180
    tolerance_a: 0.01
    evidence: "synthetic schedule; value represents this bank"
```

Coordinates are metres, with `x_m` measured from the encasement centreline and
`depth_m` positive downward from the ground surface. Width and height describe
the rectangular concrete envelope centred at `x=0` and `bank_center_depth_m`.
All ducts, including unused and reserved ducts, must be listed; one occupied
entry represents one set in one duct. Geometry is checked for overlapping ducts
and fit inside the envelope, but not required construction cover or spacing.
The image of a duct reflects its centre across ground level. Mutual heating
includes every *other* occupied duct, using each duct's **per-set operating
current**, not its ampacity or the total parallel-circuit current. Each
`design_current_a` is likewise the current to check per set.

`rac_ohm_per_m` is AC resistance at `conductor_rating_c`, already converted to
ohms per metre. Do not supply ohms per 1,000 feet or uncorrected 75°C values.
Where the governing vendor data specifies the resistance-temperature relation,
`Rac(T) = Rac(75) * (1 + alpha*(T-20)) / (1 + alpha*(75-20))`;
convert ohms per 1,000 feet to ohms per metre by dividing by 304.8. Obtain
`alpha` from verified data for the actual conductor material.
Supply the termination ampacity from the applicable raceway table at its
reference ambient and appropriate termination temperature, with no ambient
correction. Different conductor temperature ratings require separate analysis;
this tool assumes a common rating for all ducts. It reports thermal headroom,
mutual rise, and per-set ampacity, including termination cap. A nonpositive
headroom fails the comparison. Optionally, `reported_ampacities` compares a
reported per-set value with the lowest corrected ampacity among that circuit's
supplied ducts in this bank; omit it if the reported value represents the
minimum across other route sections rather than this bank. Differences are
comparisons, not proof of an error: inputs, set coverage and value scope
must be independently verified. The model does not verify operating currents,
inventory completeness, thermal-model validity, fill, protection, grounding,
voltage drop, or overall compliance.
Set `thermal_inventory_complete: true` only after all occupied ducts and
thermal sources in the bank are represented. Without that confirmation,
calculated ampacities remain available, but a known failure is the only
conclusive comparison; a pass is withheld. A reported comparison with missing
ampacity, tolerance or reported evidence is inconclusive. Missing bank evidence
retains conditional numerical results but withholds thermal and reported
comparisons. An incomplete or unevidenced bank is not reported as having a
definitive limiting ampacity.

## Shared roof-tray thermal and width comparison

`check_cable_tray` applies a solar/convection equation and the group-heating factor
`k_t = 1 + increment_per_conductor * (N - base_conductors)`, where `N` is the
number of current-carrying conductors and must be at least `base_conductors`.
Take `grouping_factor` from the project's design standard; if that standard uses
another form of derating, use its method instead. The temperature, resistance and termination inputs must be derived from the
applicable sources, with the termination cap from the **free-air** table.

```yaml
evidence: "standard, weather, tray circuit inventory, and vendor data"
ambient_c: 46
conductor_rating_c: 90
convection_w_m2_k: 14
solar_absorptivity: 0.6
solar_irradiance_w_m2: 1030
grouping_factor: {base_conductors: 3, increment_per_conductor: 0.06, evidence: "design standard, grouping clause"}
tray_width_m: 0.45
maximum_fill_fraction: 0.9
fill_inventory_complete: false
fill_evidence: "phase data only; grounds not yet inventoried"
additional_cables: []
circuits:
  - id: "F1"
    sets: 2
    current_carrying_conductors_per_set: 3
    diameter_m: 0.03
    rac_ohm_per_m: 0.0001
    design_current_a: 300
    termination_limit_a_per_set: 400
```

List **all** current-carrying single conductors in `circuits` so they count in
the shared thermal factor; each circuit entry assumes equal-size,
equal-resistance current-carrying conductors in every set and equal sharing.
The design current is for the whole circuit. List every *other*, non-current-
carrying single conductor, including grounds, in `additional_cables` as
`{description, count, diameter_m, evidence}`. Diameters are metres. The tray
width test sums diameters, not cross-sectional areas. Set
`fill_inventory_complete` true only after verifying the entire tray inventory.
A known width exceedance fails even with an incomplete inventory; otherwise an
incomplete inventory is inconclusive. Missing fill limits or fill evidence leave
that check unevaluated without blocking thermal calculations. Missing shared
model evidence also withholds both comparisons while retaining conditional
numeric results. Set
`thermal_inventory_complete: true` only after all current-carrying circuits are
represented. Without it, calculated ampacities remain available, but a known
failure is the only conclusive comparison; a pass is withheld.
Neither diameter-sum fill nor the heat model verifies actual physical spacing
or single-layer installation. Other electrical checks remain necessary.

## Candidate geometry, terminals, and grounding

`check_cable_constraints` checks a selected candidate with caller-supplied
code and vendor values. It **does not contain NFPA tables**.

```yaml
circuit: "F1"
evidence: "project rules and conductor/termination evidence"
sets: 2
maximum_sets: 6
phase_area_cmil: 250000
minimum_parallel_phase_area_cmil: 105534
ampacity_only_phase_area_cmil: 125000
base_egc_area_cmil: 10000
selected_egc_area_cmil: 20000
egc_material: "copper"
terminals:
  - name: "source"
    maximum_conductor_area_cmil: 300000
    terminals_per_phase: 2
    evidence: "source equipment schedule"
  - name: "load"
    maximum_conductor_area_cmil: 250000
    terminals_per_phase: 2
    evidence: "load equipment schedule"
raceway:
  evidence: "vendor and design criteria"
  inside_diameter_in: 4.0
  inside_area_sq_in: 12.5
  fill_limit_fraction: 0.4
  installed_trade_rank: 4
  reference_trade_rank: 3
  inventory_complete: false
  jam_lower_ratio: 2.8
  jam_upper_ratio: 3.2
  conductors:
    - description: "phases"
      count: 3
      diameter_in: 1.0
      area_sq_in: 0.8
      evidence: "vendor data"
```

Areas for phase and EGC are circular mils; raceway/conductor fill areas are
square inches. `base_egc_area_cmil` must come from the applicable verified code
table for the protective device; `ampacity_only_phase_area_cmil` must be the
documented smallest admissible phase conductor for the relevant ampacity and
parallel arrangement. The tool compares the supplied EGC area against
`base_egc_area_cmil * max(1, phase_area_cmil / ampacity_only_phase_area_cmil)`.
Choose an actual permitted copper conductor at least that large independently.
Do not treat the example numbers as code-table values. Both ends must be
included in `terminals`.

Raceway inputs describe **one** raceway/duct. Include every installed
conductor, including grounding and neutrals. Trade ranks must be positions in
the same independently verified, strictly increasing trade-size ordering, not
diameters or nominal sizes. Choose the correct fill limit for the actual
conductor count. The jam comparison is inclusive at the supplied endpoints,
only applies to exactly three conductors, and is inconclusive for differing
diameters or incomplete inventories. An incomplete inventory cannot pass fill.
Missing conductor, terminal, grounding and raceway inputs or evidence are listed
in `missing_inputs`; independent comparisons remain available. Numeric
grounding, fill and jam results remain conditional when their evidence is
missing. A known fill
subtotal is reported as `known_raceway_fill_fraction` and is not a complete
fill when inventory, counts or areas are missing. An evidenced oversize conductor
or evidenced fill subtotal over the limit still fails when raceway evidence is
present; unverified conductor values cannot establish a pass or failure.
An explicitly empty terminal or
conductor list remains invalid.
The tool does not verify lug material compatibility, reduced termination tails,
protective-device coordination, source evidence or overall compliance.

`check_common_cable_constraints` accepts the same inputs except `raceway`,
for installations where a raceway geometry comparison is not applicable.
It performs the same grounding, parallel-set and terminal comparisons and
has the same source-data and compliance limitations.

## Drawing route lengths

`measure_dxf_routes` measures one explicitly selected route layer per circuit
from a UTF-8 text DXF. Use `input_path` for the YAML and `output_path` for the
JSON report:

```yaml
source_path: "/filesystem/project/drawings/plan.dxf"
source_evidence: "issued plan and routing notes"
termination_allowance_each_ft: 8
allowance_evidence: "applicable owner standard, section 4.2.4"
routes:
  - circuit: "F1"
    layer: "E-RTE-F1"
    vertical_ft: 12
    vertical_evidence: "riser diagram, F1 callout"
```

The drawing must declare feet in `$INSUNITS`. Each selected layer must contain
exactly one open, unrotated modelspace LWPOLYLINE with straight segments only.
The tool measures each segment as drawn, including diagonals, adds the
caller-supplied total rise/drop and two termination allowances, then rounds
up to whole feet. It reports vertices, entity handles and the source SHA-256.
Read the applicable standard and drawing notes to determine whether these
rules apply. The tool does not verify the selected route, drawing scale,
vertical lengths, completeness across sheets, evidence, or compliance.
Do not add another allowance when using its total in voltage-drop or cost
calculations.
Omitted or null termination allowances, vertical lengths or their evidence are
listed in `missing_inputs`. Measured horizontal segments and available
allowances remain visible, while the affected complete and rounded route
lengths are null. Missing inputs for one route do not block other routes.

`check_route_coverage` reads riser callouts and checks the selected schedule
rows against selected plans before measuring supported routes:

```yaml
schedule:
  source_path: "/filesystem/project/schedules/loads.xlsx"
  source_evidence: "issued connected load schedule"
  sheet_name: "Connected loads"
  header_row: 1
  first_data_row: 2
  last_data_row: 33
  circuit_column: "A"
  sheet_column: "L"
riser:
  source_path: "/filesystem/project/drawings/E-618.dxf"
  source_evidence: "issued E-618 vertical run schedule"
  text_layer: "E-TEXT"
plans:
  - sheet: "E-611"
    source_path: "/filesystem/project/drawings/E-611.dxf"
    source_evidence: "issued E-611 plan"
  # Include every other plan referenced by the selected schedule rows.
route_layer_prefix: "E-RTE-"
termination_allowance_each_ft: 8
allowance_evidence: "applicable owner standard, section 4.2.4"
```

The selected schedule headers must be exactly `circuit` and `routed on
sheet`, and the selected cells must be literal, nonblank text. The riser
parser supports modelspace TEXT in the form `B-01 RISE 12'` on the selected
layer, including decimal feet. It reports unrecognized RISE text and
unsupported text-bearing block entities; it does not interpret other riser
formats. A horizontal route is measured when the schedule entry and plan layer
are unique, the layer is on the scheduled supplied sheet, and the geometry
meets the `measure_dxf_routes` requirements. A missing or ambiguous riser
callout leaves the full route length unknown without blocking that horizontal
measurement. Missing termination allowances or their evidence likewise leave
full lengths unknown but do not change the source-coverage comparison.
Duplicates, missing
or unexpected items and unsupported route geometry are reported rather than
guessed. The result includes schedule cell coordinates, riser and route
entity handles, source hashes and each measured segment.

`complete_within_selected_sources` applies **only** to the chosen row range,
plans, layer prefix and riser layer. It does not prove that the selected
sources cover the whole project, the drawing scale or route is correct, the
callout is applicable, or that the resulting design is safe or compliant.
Review the actual drawing notes and governing standard before using the
lengths. The eight-foot allowance above is an example, not a universal rule.

## Cable-pulling screen

`check_cable_pull` evaluates three identical single-conductor cables pulled
together through one constant-inside-diameter conduit. It implements the
horizontal straight, bend and sidewall equations in Cordillera TD-15AL-133
Rev 3 sections 4.4–4.8, in both directions. Example geometry is synthetic:

```yaml
evidence: "vendor model, approved installation data and reviewed pull geometry"
cable_diameter_in: 1.50
conduit_inside_diameter_in: 5.0
weight_per_cable_lb_per_ft: 1.17
conductor_area_cmil: 350000
load_bearing_conductors: 2
tension_coefficient_lb_per_cmil: 0.006
tension_cap_lb: 10000
initial_tension_lb: 100
max_sidewall_lb_per_ft: 600
minimum_bend_radius_in: 18
fill_limit_pct: 40
jam_ratio_min: 2.8
jam_ratio_max: 3.2
sections:
  - {id: long, kind: straight, length_ft: 200, friction: 0.35, evidence: "synthetic route"}
  - {id: bend, kind: bend, angle_deg: 90, radius_in: 36, friction: 0.35, evidence: "synthetic route"}
  - {id: short, kind: straight, length_ft: 50, friction: 0.35, evidence: "synthetic route"}
```

List sections in forward pulling order; the reverse calculation reverses that
list, assuming the same friction and bend in either direction. Straight
lengths must be between bend tangencies. Friction must match the actual
raceway, cable and lubrication. The weight factor uses the vendor's
triangular configuration below a diameter ratio of 2.8, cradled otherwise.
The report includes the tension at each section, bend sidewall pressures,
minimum-radius comparisons, inclusive jam-ratio check and three-cable fill.
The lower-tension direction is not an approval: review **both** tension and
sidewall limits, radius, fill and jamming.

The tension-limit inputs, sidewall limit, minimum bend radius, fill limit and
jam bounds may be omitted or null; the report lists them in `missing_inputs`
while retaining calculations that do not depend on them. A tension exceeding
either known tension limit is a failure even if the other limit is missing;
a pass requires both. Other comparisons with missing limits are not evaluated.
Approximate vertical-bend results remain qualified.

The issued MV task's approved installation letter sets a 600 lb/ft sidewall
limit for its tape-shielded cable; the general data sheet's 1,000 lb/ft value
is superseded for that project. Verify all inputs and governing sources for
each pull. It cannot calculate inclined straights, exact vertical-bend
equations, changing conduit diameters, pulling hardware, splices or reel
length, or determine route geometry and bend tangency. It cannot by itself
approve a complete pull containing the task's vertical risers.

For a straight vertical section, specify `kind: vertical_straight`, `length_ft`
and `forward_direction: up` or `down`. Its straight length is between bend
tangencies. The tool multiplies total three-cable weight per foot by that
length, adding it for an upward pull or subtracting it for a downward pull;
reverse direction reverses the sign.
Negative calculated tension is rejected because the taut-cable model does not
describe slack or a controlled descent.

For an explicitly approximate vertical elbow, use
`kind: vertical_bend_approx` with `angle_deg`, `radius_in`, `friction` and
`evidence`, as for a horizontal `bend`. It uses the exponential bend
approximation; both tension and sidewall comparisons are marked
`inconclusive_approximate_model` when below their limits, or
`fail_approximate_model` when above. It does not evaluate the exact
gravity-dependent vertical-bend equations. These models are based on
[Southwire Power Cable Installation Guide (2005)](https://www.southwire.com/medias/sys_master/installation-manuals/installation-manuals/h29/hb6/8887676141598/PowerCableInstallGuidepdf.pdf),
page 13 equations E-8/E-9, page 14 E-15, and page 16 sidewall equations.
That is an **external** manufacturer's guide, not the issued cable submittal:
its applicability and approximation for the project require independent
review. The original `straight` and `bend` types remain horizontal.

For a riser or another section computed independently, an `external` section
can splice in the independently calculated results for **both** directions:

```yaml
- id: riser
  kind: external
  evidence: "independent calculation, method, geometry, limits and revision"
  forward: {entering_tension_lb: 100, leaving_tension_lb: 120, max_tension_lb: 130, max_sidewall_lb_per_ft: 20}
  reverse: {entering_tension_lb: 100, leaving_tension_lb: 80, max_tension_lb: 100, max_sidewall_lb_per_ft: 15}
```

These are synthetic values, **not** a vertical equation. Each supplied entering
tension must match the calculated tension at that section for its direction
(relative tolerance 1e-9, absolute tolerance 1e-6 lb); recalculate the
external results when upstream inputs change. The supplied maximum must include
the section interior and both ends, and sidewall must include all bends within
the section. The overall maximum includes these values even if tension falls
later. The tool does not verify the external calculation or its bend radii.

## MV conveyance route screen

`check_conveyance_route` checks lengths and endpoint continuity of caller-selected
site segments and screens selected retained-tree zones using explicitly
supplied criteria. These inputs are illustrative, not design criteria:

```yaml
evidence: "reviewed plan and tree survey"
route_criteria:
  evidence: "reviewed tree protection criteria"
  tree_radius_ft_per_dbh_in: 1
  excavation_tree_zone: prohibited
  methods:
    CE:
      location: underground
      excavation_width_required: true
      tree_zone: prohibited
      evidence: "reviewed trench requirement"
    HDD:
      location: underground
      excavation_width_required: false
      tree_zone: minimum_cover
      minimum_cover_in: 48
      evidence: "reviewed bore requirement"
segments:
  - id: S1
    method: CE
    points_ft: [[0, 0], [100, 0]]
    excavation_width_ft: 4
    cover_in: 36
    evidence: "route plan"
trees:
  - {id: T1, point_ft: [40, 10], dbh_in: 12, status: retained, evidence: "arborist survey"}
excavations:
  - {id: MH1, point_ft: [100, 0], radius_ft: 5, evidence: "excavation limits"}
utility_checks:
  - id: U1-crossing
    segment_id: S1
    relation: crossing
    points_ft: [[50, -20], [50, 20]]
    route_width_in: 36
    route_height_in: 24
    route_top_depth_in: 36
    utility_diameter_in: 12
    utility_top_depth_in: 72
    minimum_clearance_in: 12
    criteria_evidence: "reviewed crossing requirement"
    evidence: "reviewed utility trace and crossing profile"
```

Coordinates are site feet. Each segment supplies its full polyline, a method
declared in `route_criteria.methods`, symmetric excavation width and minimum
cover in inches; use null cover for overhead. Method names are caller-defined.
The protection radius is supplied as feet per inch of tree diameter. A method
declares whether it is overhead or underground, whether positive excavation
width is required, and its tree-zone rule: `prohibited`, `minimum_cover`,
`inconclusive`, or `not_evaluated`. Only `minimum_cover` takes a positive
`minimum_cover_in`; it compares the supplied minimum cover through the zone.
Overhead interactions must be `not_evaluated`. Unchecked interactions do not
become passes. `excavation_tree_zone` is `prohibited` or `inconclusive`.
Only `retained` and `removed` are accepted tree statuses. Include bore pits, manholes and pole
excavations separately as conservative circular footprints. These examples do
not represent an actual route. Inventory completeness, utility crossings,
other clearances, construction limits, cover profiles, route feasibility and
approvals remain unchecked.

Optionally supply explicitly selected `utility_checks`, with a reviewed utility
polyline, relation (`parallel` or `crossing`), outside dimensions and top
depths in inches from the same grade datum. Supply `minimum_clearance_ft`
for a parallel check or `minimum_clearance_in` for a crossing, plus
`criteria_evidence`. Each minimum must be positive. Parallel checks compare
plan centerline distance minus half the two widths with the supplied minimum.
Crossing checks require point intersections and compare the vertical edges at
the crossing with the supplied minimum. Depths and dimensions must apply at the relevant location; the
tool does not infer a utility alignment from isolated survey points, classify
the relationship, verify changing grades or check unlisted utilities.
Omitted or null underground cover or a `minimum_cover` criterion is listed
in `missing_inputs`; the affected tree comparison is inconclusive while route
lengths and independent interactions remain available. For utility checks,
only dimensions needed for the selected relation are required to calculate
clearance. Missing dimensions, minimum clearance or criteria evidence withhold
the affected comparison; calculable clearance remains visible.

## Selected DXF bend geometry

`analyze_conveyance_geometry` reads one caller-selected open, unbulged DXF
LWPOLYLINE in site feet. Every interior vertex must be classified in order:

```yaml
source_path: "/filesystem/project/selected-routes.dxf"
source_evidence: "reviewed plan and coordinate system"
layer: "C01-ROUTE"
vertices:
  - {kind: bend, radius_ft: 25, evidence: "field bend and installation standard"}
  - {kind: structure, evidence: "manhole location"}
  - {kind: straight, evidence: "collinear intermediate vertex"}
riser_elbows:
  - {end: start, radius_ft: 3, vertical_straight_ft: 4, evidence: "reviewed terminal section"}
  - {end: end, radius_ft: 3, vertical_straight_ft: 4, evidence: "reviewed terminal section"}
```

For bends, it calculates deflection, tangent points, straight lengths and arc
length, rejecting adjacent bends whose tangencies do not fit. Structures are
sharp breaks, not bends; straight vertices must actually be collinear. Each
optional terminal elbow is 90 degrees: its horizontal tangent is removed
from the adjacent plan straight, its arc is added, and its separately supplied
vertical straight length must be measured **beyond** the vertical tangent.
The output includes the total centerline length, not termination allowances.
Omitted or null bend radii and riser vertical straight lengths appear in
`missing_inputs`. Independent angles, elbows and unaffected straights remain
available, but affected tangencies and the total length are null. A known
tangency that already exceeds an adjacent segment is still rejected.
Plan vertices must be theoretical intersections, not already drawn tangent
points. The tool does not verify the selected route, actual arc clearances,
risers, structures, criteria or constructability. In particular, the separate
tree and utility screen uses the supplied polyline, not these rounded arcs.

## MV conveyance workbook

`create_conveyance_workbook` takes YAML with `template_path`, `rows`, `markups`
and `bond_duration_months`, and writes an XLSX. Use the issued empty
`conveyance_study_TEMPLATE.xlsx`. `rows` must contain a list for each template
sheet except `Markups`, including empty lists for sheets not yet populated.
Each list contains mappings keyed by the exact row-1 header names. Do not
supply computed `Items` cost columns, `Alternatives` labor and cost columns
(`labor_mh` through `cost_per_lf_usd`), or `LaborRates.loaded_rate_usd`.
For every entered alternative supply at least one `Takeoff` row with numeric
quantity, hours and cost fields; linked labor costs are the exception below.
Exactly one admissible recommended
alternative for each supplied item is required to establish the bond
basis. The tool does not invent routes, quantities, rates or recommendations.

Supply source-backed requirements and bond terms; these values are illustrative:

```yaml
requirements:
  evidence: reviewed project requirements
  alternatives: {route-a: [type-a, type-b]}
bond_schedule:
  evidence: reviewed surety terms
  tiers:
    - {upper_bound_usd: 100000, rate: 0.02}
    - {upper_bound_usd: null, rate: 0.01}
  included_months: 12
  additional_monthly_rate: 0.001
```

`markups` requires `jooh_pct`, `hooh_pct`, `profit_pct`, `escalation_factor`,
`contingency_pct`, `sioh_pct`, `area_cost_factor_applied`, and
`wage_determination`. Percentages are decimal fractions, e.g. 0.095 for 9.5%.
The cost inputs must already include any permitted location factor: the area
factor is recorded, not applied a second time. Verify whether one applies.
By default, takeoff labor dollars remain caller-supplied. To link selected
takeoff rows to rates, omit `labor_usd` on those rows and add:

```yaml
labor_allocations:
  - takeoff_row: 2  # actual Takeoff worksheet row, including header
    crew:
      - {class: wireman, share: 0.6}
      - {class: foreman, share: 0.4}
```

Classes must match unique `LaborRates.class` values; shares are fractions of
the row's total person-hours and must sum to 1. The generated `labor_usd`
formula multiplies editable `labor_mh` by the weighted loaded rates. Shares
are fixed constants in the formula; changing the crew allocation requires
updating the formula or regenerating the workbook. Formulas refer directly
to the selected rate rows; review or regenerate them if rate rows are
reordered or repurposed. Other rows retain their supplied labor dollars. The
tool does not derive hours or crew composition.

The generated formulas sum takeoff costs by item and alternative, calculate
loaded labor as base × (1 + burden) + fringe, and roll up JOOH, HOOH, profit,
bond, escalation, contingency and SIOH. Bond uses the supplied graduated rates
and sum of recommended pre-bond amounts; the additional monthly premium
applies after the supplied included duration. SIOH includes
contingency. Bond duration and all markups are editable. A zero bond basis
produces a spreadsheet error rather than a fabricated zero rate. The workbook
does not calculate formula caches; recalculate with a spreadsheet or evaluator.
It is a partial cost framework, not the complete required workbook or report:
takeoffs, rates, admissibility, routes, pulls, findings, and source
applicability require independent engineering and estimating review.

`review_conveyance_coverage` reads an existing workbook using YAML
`workbook_path`, `evidence` and the `requirements` mapping shown above.
It checks the supplied item/type alternatives, a recommendation, route
segments, pulls and takeoff rows, and Register citations explicitly assigned
to an item or `ALL`. It compares numeric Items and recommended-alternative route lengths
(differences over 0.1 ft are flagged for reconciliation), parses supplied
plan-route polylines, and flags endpoint gaps or structures over 0.15 ft
from the supplied plan route. These tolerances accommodate coordinate rounding,
not construction tolerances; the plan check does not account for elevations,
risers or swept bends and cannot verify that the route itself is correct.
Optionally supply `protection_requirements` with `structure_kinds`,
`allowed_systems` and `evidence` to screen listed structures against those
criteria. Without it, protection is reported as not evaluated. Soil,
groundwater and excavation limits still require independent review.
For non-overhead routes it checks that all listed pull endpoints form
a connected simple chain including listed manholes and pull boxes; duplicate
connections and pulls with the same endpoint at both ends are flagged. Other
`applies_to` wording is not inferred; overhead chains are not checked.
It also checks that the required cost and loaded-rate cells contain formulas,
and flags direct multiplication or division by nonnumeric text in a Markups
value. This is a limited static screen: it does not calculate the workbook or
check other bad references or arithmetic. Even `selected_coverage_present`
does not verify row values, formula results, source applicability, omitted
structures or engineering correctness. Optionally supply `report_path` for a
UTF-8 Markdown report (up to 1 MB). The screen looks for supplied item Markdown
headings, standalone placeholders, and textual signals for each required
alternative, labor hours, rates, and cost per linear foot within each section.
Other report formats are unsupported. Shared tables or other layouts may not
be recognized; text signals do not verify tables, values, recommendations, or
consistency with the workbook. Review the complete report independently.

## Segmented voltage-drop cases

`check_voltage_drop_circuit` calculates balanced single- or three-phase AC
voltage drop for one selected conductor across multiple supplied circuit
sections. It can evaluate separate running and locked-rotor cases:

```yaml
circuit: "F1"
evidence: "synthetic example only"
sets: 1
phases: 3
system_voltage_v: 480
segments:
  - id: "interior steel"
    one_way_length_ft: 100
    r_ohm_per_kft: 0.1
    x_ohm_per_kft: 0.08
    evidence: "synthetic length and impedance"
  - id: "duct bank"
    one_way_length_ft: 50
    r_ohm_per_kft: 0.1
    x_ohm_per_kft: 0.04
    evidence: "synthetic length and impedance"
cases:
  - id: "running"
    vd_load_a: 100
    power_factor: 0.9
    circuit_limit_pct: 5
    evidence: "synthetic running current and limit"
  - id: "locked"
    vd_load_a: 600
    power_factor: 0.5
    circuit_limit_pct: 15
    evidence: "synthetic locked-rotor current and limit"
```

For each case, the tool sums the segment drops using
`k * I * (length_ft / 1000) * (R * pf + X * sqrt(1 - pf**2)) / sets`
with `k=2` for single-phase and `sqrt(3)` for three-phase. Lengths are one-way
feet, R and X are ohms per 1,000 feet, and all parallel sets are assumed equal.
Each case has its own current, lagging power factor and limit. For the project
described above, use AC resistance at 75°C and installation-specific reactance
from the documented cable data; these are **not** the thermal model's
temperature-corrected ohms-per-metre input. Include every routed segment and
termination allowance exactly once. This tool does not calculate the upstream
drop, establish which loads or limits apply, model leading power factor or
verify source values.

Omitted or null segment, circuit or case inputs are listed in `missing_inputs`.
Available segment drops and independent cases remain visible; incomplete totals
and dependent comparisons are not evaluated. Missing circuit, segment or case
evidence preserves numerical drops as conditional results but withholds affected
comparisons; one case's missing evidence does not block other cases.
The shared-thermal optimizer
requires complete voltage-drop inputs and explicitly rejects incomplete ones.

## Cost ledger and candidate screening

`calculate_cable_cost` totals explicitly supplied quantities and prices:

```yaml
evidence: "price book, cable price list, and complete circuit takeoff"
inventory_complete: false
quantity_break_ft: 38000
conductor_discount_fraction: 0.06
lines:
  - id: "F1 phase"
    category: "conductor"
    quantity: 600
    material_usd_per_unit: 1.258
    labor_usd_per_unit: 0.377
    evidence: "schedule and price list"
  - id: "F1 termination sets"
    category: "termination"
    quantity: 4
    material_usd_per_unit: 27.11
    labor_usd_per_unit: 27.83
    evidence: "two sets, two ends, price per set per end"
  - id: "F1 conduit"
    category: "raceway"
    quantity: 200
    material_usd_per_unit: 4
    labor_usd_per_unit: 3
    evidence: "two 100-ft runs and price book"
```

Conductor and raceway quantities are feet; terminations use the source's
pricing unit. Include all phase, neutral and EGC conductor feet. The configured
discount applies to both material and labor for conductor lines only; it does
not discount termination or raceway lines. A complete inventory is required
for a project total. If the inventory is incomplete and below the break, the
break is inconclusive and the listed subtotal is provisional and undiscounted.
Existing duct banks and trays should only be costed where the scope requires it.
Dollar amounts are decimal strings, without rounding.
Omitted or null inventory status, break, discount, quantities or prices are
listed in `missing_inputs`. Independent line costs remain available; incomplete
listed totals are null. Available subtotals exclude uncalculated amounts and
may be provisional; `listed_cost_status` distinguishes incomplete and
provisional totals. The selectors require complete cost inputs before ranking.

`screen_raceway_candidates` accepts the following wrapper. Each
`raceway_check` uses `check_raceway_circuit` inputs, and `constraints` uses
`check_cable_constraints` inputs. Supply complete inputs for a final ranking:

```yaml
evidence: "documented candidate list and costs"
candidates:
  - id: "option-A"
    raceway_check: { ... }
    constraints: { ... }
    installed_cost_usd: 1000
    cost_evidence: "documented, comparable candidate cost"
```

Replace the placeholder mappings with the full inputs above. Circuit and set
count must match within each option, and circuit, load, path and voltage-drop
criteria must match across options. Candidates with a failed **or
inconclusive** implemented check are not ranked. Missing cost or cost evidence
is listed in `missing_inputs` without blocking the engineering checks. If any
candidate has inconclusive checks, or a passing candidate lacks cost or cost
evidence, the ranking is inconclusive and `lowest_cost_passing_candidate` is
null. `lowest_priced_confirmed_passing_candidate` remains available as a
provisional result among the known passing and priced options. The cheapest
passing option is only the cheapest among the supplied options under supplied
costs; it is not a finding of compliance or a whole-project cost minimum. Manually account for
shared duct/tray heating, project-wide size standardization, voltage-drop path
budgets, quantity-break coupling, protective coordination and all other
requirements not included in this screen.

## Project size count and voltage-drop paths

Before using the cable tools, verify code editions and the adopting document
against the issued project records and reconcile superseded criteria. Cite
actual source filenames and revisions. For duct banks, independently identify
the specified materials for native soil, surrounding backfill and encasement;
their thermal resistivities are not interchangeable. `review_source_claims`
can compare selected values from the final workbook (including one in a ZIP)
against caller-transcribed source criteria. It does not read or authenticate
the criteria, resolve their authority, or prove that the calculation used the
values. Reconcile the schedule, basis and register independently.

`check_cable_project` compares a supplied circuit inventory with a supplied
size-count threshold and set limit, and accumulates explicit ordered paths:

```yaml
evidence: "project standard, full circuit inventory, and riser"
inventory_complete: true
count_above_cmil: 83692
maximum_distinct_sizes: 5
maximum_sets: 6
circuits:
  - id: "F1"
    phase_size: "1/0 AWG"
    phase_area_cmil: 105534
    sets: 1
    evidence: "wire schedule"
  - id: "F2"
    phase_size: "1/0 AWG"
    phase_area_cmil: 105534
    sets: 1
    evidence: "wire schedule"
paths:
  - id: "load running"
    evidence: "riser and running-current voltage-drop calculations"
    initial_voltage_v: 480
    initial_upstream_pct: 0.4
    segments:
      - circuit: "F1"
        voltage_v: 480
        drop_pct: 1
        circuit_limit_pct: 3
        cumulative_limit_pct: 5
        reset_before: false
        evidence: "feeder calculation"
      - circuit: "F2"
        voltage_v: 208
        drop_pct: 2
        circuit_limit_pct: 3
        cumulative_limit_pct: 5
        reset_before: true
        evidence: "branch calculation and documented permitted reset"
```

Only sizes **strictly larger** than `count_above_cmil` count; use one canonical
size label per area, independent of material. Incomplete inventories cannot
pass the size limit, although an already excessive count fails. Each path is
an ordered, independently verified source-to-load chain. Each percent must
refer to the segment's nominal voltage, with the initial upstream percent
already on `initial_voltage_v`. A change of voltage base requires an explicit
`reset_before: true`; only use a reset where the governing rules and source
justify it. The tool cannot convert a voltage drop across a transformer
without a reset. Supply separate paths and relevant loads/limits for different
operating conditions, such as fire-pump running and locked-rotor cases. Path
connectivity, complete inventory, source evidence, conductor sizing and the
appropriateness of each reset are not verified.

Missing inventory confirmation, size or set limits, per-circuit sets, paths,
initial upstream drop, segment drops and comparison limits are listed in
`missing_inputs`. Independent checks still run. A missing drop makes the
cumulative drop unknown until a documented reset; the reported
`cumulative_drop_lower_bound_pct` sums only known nonnegative contributions
and is not a complete drop. A lower bound above a known limit fails; otherwise
an incomplete cumulative comparison is inconclusive. An explicitly empty
path list remains invalid.

## Joint interior-raceway selection

`optimize_raceway_project` exhaustively evaluates combinations of supplied
interior-raceway options. For each combination it applies the individual
raceway and geometry checks, the supplied project size and set limits, the
listed voltage-drop paths, and the project-wide conductor quantity break.
It returns the least-cost passing combination **among the supplied options**,
with the selected individual reports, path review and cost ledger.

Supply YAML using this structure. The two placeholder mappings must be
replaced with the complete inputs from the Raceway circuit comparison and
Candidate geometry sections above:

```yaml
evidence: "reviewed circuit inventory, paths, prices, and candidate data"
circuit_inventory_complete: true
cost_inventory_complete: true
paths_complete: true
count_above_cmil: 83692
maximum_distinct_sizes: 5
maximum_sets: 6
quantity_break_ft: 38000
conductor_discount_fraction: 0.06
fixed_cost_lines: []
circuits:
  - id: "F1"
    options:
      - id: "option-A"
        phase_size: "250 kcmil"
        raceway_check: { ... }
        constraints: { ... }
        cost_lines:
          - id: "phase and ground conductor"
            category: "conductor"
            quantity: 800
            material_usd_per_unit: 1
            labor_usd_per_unit: 0.5
            evidence: "verified lengths and unit prices"
paths:
  - id: "load running"
    evidence: "source-to-load path and applicable limits"
    initial_voltage_v: 480
    initial_upstream_pct: 0
    segments:
      - circuit: "F1"
        cumulative_limit_pct: 5
        reset_before: false
        evidence: "feeder path and limit"
```

List every circuit and its options; every circuit must occur on at least one
listed path. Use the same canonical size label and area throughout, independent
of material. Each option's circuit and set count must match in its two checks;
its phase size area is read from `constraints.phase_area_cmil`. All options
for one circuit must describe the same load, voltage, route, ambient and
individual voltage-drop limit. Include separate cost lines for each distinct
conductor price, terminations and raceways; the abbreviated line above is
illustrative, not a complete cost takeoff. `fixed_cost_lines` uses the same
schema and includes only costs common to all options, without double counting.
Include all phase, neutral and grounding conductor feet so the quantity break
is computed correctly. The tool cannot verify cost quantities against a
candidate's physical configuration.

The three completeness fields must be explicitly true: confirm that the
circuits and costs cover the scope being compared and that the listed paths
cover the modeled load condition. The tool cannot independently verify those
assertions. Each segment's drop is taken from its selected option's calculated
circuit drop. The `upstream_drop_pct` and `cumulative_vd_limit_pct` in the
individual `raceway_check` inputs are **not used** for the joint path
comparison; instead, the path's initial upstream drop, cumulative limits and
explicitly documented resets govern. The selected individual report still
shows its original individual cumulative comparison, which may therefore
differ from the joint path result. A voltage-base change without an explicit
reset is rejected; the tool cannot determine whether a reset is permitted.

Options with failed or inconclusive individual checks are excluded, and the
report identifies excluded inconclusive options. If any exist, even a found
candidate does not prove a minimum among all supplied options. If no candidate
passes while options are inconclusive, the outcome is inconclusive rather than
a finding of infeasibility. The search stops with an explicit error if the
remaining Cartesian product exceeds 10,000 combinations; it never silently
truncates the search.

This tool covers only interior raceways and one voltage-drop load condition per
circuit. It does not evaluate shared duct-bank or tray heating, protection
coordination, different fire-pump load cases, full equipment compatibility,
unlisted candidates or other missing requirements. A passing result is not
an approved or fully compliant design, nor proof of a global project minimum.

## Joint duct-bank and tray selection

`optimize_shared_thermal_project` enumerates supplied alternatives and
recalculates the shared duct-bank and tray models for each combination. It
also checks duct occupancy, tray diameter-sum fill, the supplied project size
and set limits, supplied voltage-drop paths, and the project cost ledger. The
following **synthetic** example illustrates the complete structure; its
values and review statement are not project evidence:

```yaml
evidence: "synthetic example only"
circuit_inventory_complete: true
cost_inventory_complete: true
paths_complete: true
thermal_inventory_complete: true
require_calculated_checks: true
conductor_rating_c: 90
count_above_cmil: 83692
maximum_distinct_sizes: 5
maximum_sets: 6
quantity_break_ft: 38000
conductor_discount_fraction: 0.06
fixed_cost_lines: []
duct_banks:
  - id: "DB"
    config:
      evidence: "synthetic bank"
      earth_ambient_c: 25
      conductor_rating_c: 90
      earth_resistivity_k_m_w: 0.60
      encasement_resistivity_k_m_w: 0.55
      insulation_resistivity_k_m_w: 3.5
      duct_resistivity_k_m_w: 6.0
      air_resistance_k_m_w: 0.40
      load_factor: 1.0
      bank_center_depth_m: 1.0
      envelope_width_m: 0.6
      envelope_height_m: 0.4
      ducts:
        - id: "D1"
          x_m: -0.1
          depth_m: 1.0
          inside_diameter_m: 0.08
          outside_diameter_m: 0.09
          occupied: false
          reserved: false
trays:
  - id: "T"
    config:
      evidence: "synthetic tray"
      ambient_c: 46
      conductor_rating_c: 90
      convection_w_m2_k: 14
      solar_absorptivity: 0.6
      solar_irradiance_w_m2: 1030
      tray_width_m: 0.45
      maximum_fill_fraction: 0.9
      fill_inventory_complete: true
      fill_evidence: "synthetic inventory"
      circuits: []
      additional_cables: []
circuits:
  - id: "F1"
    evidence: "synthetic load"
    operating_current_a: 100
    design_current_a: 120
    voltage_v: 480
    phases: 3
    voltage_drop_cases:
      - id: "running"
        vd_load_a: 100
        power_factor: 0.9
        circuit_limit_pct: 5
        evidence: "synthetic running case"
      - id: "locked"
        vd_load_a: 600
        power_factor: 0.5
        circuit_limit_pct: 15
        evidence: "synthetic locked-rotor case"
    options:
      - id: "option-A"
        evidence: "synthetic conductor data and drop calculation"
        phase_size: "250 kcmil"
        phase_area_cmil: 250000
        sets: 1
        current_carrying_conductors_per_set: 3
        bare_diameter_m: 0.015
        insulated_diameter_m: 0.025
        rac_ohm_per_m: 0.0003
        voltage_segments:
          - id: "route"
            one_way_length_ft: 100
            r_ohm_per_kft: 0.1
            x_ohm_per_kft: 0.08
            evidence: "synthetic route and impedance"
        common_constraints:
          circuit: "F1"
          evidence: "synthetic grounding and terminal data"
          sets: 1
          maximum_sets: 6
          phase_area_cmil: 250000
          minimum_parallel_phase_area_cmil: 105534
          ampacity_only_phase_area_cmil: 125000
          base_egc_area_cmil: 10000
          selected_egc_area_cmil: 20000
          egc_material: "copper"
          terminals:
            - name: "source"
              maximum_conductor_area_cmil: 300000
              terminals_per_phase: 1
              evidence: "synthetic source"
            - name: "load"
              maximum_conductor_area_cmil: 300000
              terminals_per_phase: 1
              evidence: "synthetic load"
        independent_review:
          comparison: "pass"
          evidence: "synthetic review; not a real engineering check"
        duct_assignments:
          - bank_id: "DB"
            duct_ids: ["D1"]
            termination_limit_a_per_set: 200
        tray_assignments:
          - tray_id: "T"
            termination_limit_a_per_set: 200
            additional_cables:
              - description: "ground"
                count: 1
                diameter_m: 0.01
                evidence: "synthetic ground"
        cost_lines:
          - id: "phase conductor"
            category: "conductor"
            quantity: 300
            material_usd_per_unit: 1
            labor_usd_per_unit: 0.5
            evidence: "synthetic pricing"
          - id: "ground conductor"
            category: "conductor"
            quantity: 100
            material_usd_per_unit: 0.2
            labor_usd_per_unit: 0.1
            evidence: "synthetic pricing"
          - id: "terminations"
            category: "termination"
            quantity: 2
            material_usd_per_unit: 10
            labor_usd_per_unit: 5
            evidence: "synthetic pricing"
paths:
  - id: "load running"
    evidence: "synthetic path"
    initial_voltage_v: 480
    initial_upstream_pct: 0
    segments:
      - circuit: "F1"
        case_id: "running"
        cumulative_limit_pct: 5
        reset_before: false
        evidence: "synthetic limit"
  - id: "load locked"
    evidence: "synthetic locked-rotor path"
    initial_voltage_v: 480
    initial_upstream_pct: 0
    segments:
      - circuit: "F1"
        case_id: "locked"
        cumulative_limit_pct: 15
        reset_before: false
        evidence: "synthetic limit"
```

Provide every relevant bank and tray, including existing fixed loads and
reserved ducts, in the same format as `check_duct_bank` and `check_cable_tray`.
An empty tray can use `circuits: []`. Fixed loads are thermal neighbours, not
candidate circuits; do not list a selectable circuit as a fixed load. Include
their costs or sizes only if they belong in the project scope, and do not
double count them. Every tray's fill inventory and all four project
completeness confirmations must be explicitly true; these are caller
assertions and are not independently verified.

Each option must name one distinct duct per parallel set for each bank it uses.
The selector divides the circuit's total operating and design currents by its
set count for the duct model. Conflicting, occupied, or reserved duct
assignments are excluded, and the report counts those conflicts. A conductor
larger than its selected duct's inside diameter is excluded; this individual
fit check is **not** a duct-fill check. Each tray assignment lists
non-current-carrying cables for that option, with the actual total count across
its sets; the selected current-carrying conductors are added automatically.
All options for a circuit must use the same banks and trays, though the duct
assignments may differ. All installations use the same conductor rating, AC
resistance at that rating, insulated diameter and current-carrying conductor
count per set for the selected cable. The supplied termination limit may
differ between bank and tray; use the applicable raceway and free-air table
values respectively. Group geometry, thermal properties and limitations are
the same as the individual shared-thermal tools described above. Missing group
evidence is listed in `missing_inputs`; unevidenced duct fit or thermal
comparisons keep the search inconclusive instead of proving infeasibility.
The report counts `thermal_inconclusive_combinations`.

With `require_calculated_checks: true`, supply each circuit's `phases` and
`voltage_drop_cases`, each option's `voltage_segments`, and its complete
`common_constraints` input. The selector calculates every option's
voltage-drop cases with `check_voltage_drop_circuit`, and screens its
grounding, parallel-set and terminal inputs with
`check_common_cable_constraints`. Circuit, sets and phase area must match the
option, and voltage segments must describe the same route across options.
Incomplete common constraints are rejected before selection; any failed
common comparison excludes that option. Each path segment must
name its circuit's `case_id`, and every supplied case must occur in a path.
Different circuits can use different case IDs in the same path, but the
currents must represent the **same simultaneous operating condition**.
Supply separate upstream load cases for locked rotor when that condition
changes upstream currents; the selector does not infer them.

The grounding baseline and code-table values remain caller-supplied unless
the optional baseline audit described below is provided. Confirm the baseline
and selected EGC for each evaluated design. Terminal temperature ampacity, conductor material
compatibility, duct fill and other requirements also need independent checks.
`independent_review` remains a caller-supplied `pass`, `fail`, or
`inconclusive` for those remaining requirements; the selector does not verify
that review. Inconclusive options are excluded and explicitly reported.
The output is not an engineering approval. Cost quantities and prices must be
checked against each option, including all phase, neutral, grounding and
termination costs.

For compatibility, the previous `drop_pct` plus circuit-level
`circuit_limit_pct` input still works when `require_calculated_checks` is
false or omitted, and `common_constraints` can be omitted. In that mode the
tool labels the drop as supplied and common comparisons as not calculated;
it cannot verify the supplied drop or prove an omitted grounding/terminal
check. Do not mix `drop_pct` with calculated voltage cases for a circuit.

Every listed circuit must appear in an explicit path; voltage-base changes
require an explicitly justified reset. More than 10,000 eligible combinations produces
an error rather than a truncated search. This selector does not jointly
optimize alternatives that use only interior raceways; use
`optimize_raceway_project` separately and review any shared project constraints
across both scopes. Neither tool proves a global minimum or code compliance.

## Extracting selected source rows

`extract_source_rows` reads explicitly selected literal values from a CSV or
XLSX file, with a SHA-256 digest and cell coordinates. The input specifies the
source, exact headers, selected rows and columns; it does not search for
engineering values or determine their applicability. For example:

```yaml
source_path: "/filesystem/project/schedule.xlsx"
source_format: xlsx
source_evidence: "reviewed schedule revision and location"
sheet_name: "Connected loads"
header_row: 1
first_data_row: 2
last_data_row: 3
columns:
  - name: circuit
    column: A
    expected_header: circuit
    unit: identifier
    allow_blank: false
  - name: load
    column: I
    expected_header: "connected load (A)"
    unit: A
    allow_blank: false
```

For CSV use `source_format: csv` and omit `sheet_name`. CSV values remain
text, and row numbers are CSV record indices, not necessarily physical line
numbers. XLSX formulas are rejected rather than relying on cached results.
Unit labels are supplied by the caller and do not convert or validate units.
Omitted or null source evidence or column unit labels are listed in
`missing_inputs`; literal values and source coordinates remain available,
with an unknown unit shown as null.
Review the source, selected rows and meaning of each value before use.

## Device-rating ampacity floor

`check_ampacity_floor` compares a supplied corrected ampacity to design
current and, only when `device_floor_applies` is true, the supplied device
rating. Both `design_current_a` and `corrected_ampacity_a` are **circuit
totals**, not per-set values. Multiply an independently checked per-set
ampacity by the number of equal sets before supplying it. For example:

```yaml
circuit: F1
design_current_a: 125
corrected_ampacity_a: 140
device_rating_a: 200
device_floor_applies: true
load_evidence: "synthetic load"
device_evidence: "synthetic device"
applicability_evidence: "synthetic rule"
reported_design_current:
  value_a: 62.5
  sets: 2
  tolerance_a: 0.01
  evidence: "synthetic schedule"
```

These are synthetic values, not project evidence. The caller must determine
and cite whether the device floor applies; a device rating is not automatically
the correct floor for every load. The optional reported-current review compares
the reported value separately with the supplied load-based design current and
the applicable combined floor; it also notes whether it matches the load-based
current per set. A match does not establish why a value was reported or which
basis the deliverable requires. Omit the mapping to preserve the original
ampacity-only review. This is not a protective coordination,
interrupting-rating, fault-duty or overall code-compliance check. A service
bus requirement, if applicable, must be separately established.
Omitted or null current, ampacity, device rating, applicability, supporting
evidence, or optional reported-current fields are flagged in `missing_inputs`.
The numerical required floor remains conditional on the supplied values;
comparisons depending on missing evidence are not evaluated. Independent
comparisons remain available. The overall result is `not_evaluated` unless
all applicable checks pass, or a known applicable check already fails. If the
device floor is explicitly inapplicable, its rating is not needed for the
load comparison.

The shared-thermal selector can check this floor by adding a `protection_basis`
mapping to each circuit, with `device_rating_a`, `device_floor_applies`,
`device_evidence`, and `applicability_evidence`. The circuit's design current
and evidence and each selected group's calculated ampacity are used. Missing
bases are reported in `device_floor_not_checked_circuits`; they are not
silently treated as verified. An explicitly supplied but incomplete
`protection_basis` is rejected rather than used to select an option.

## Full-fault cable review

`review_cable_full_fault` compares a draft's stated design current with a
caller-supplied required current, then compares total corrected ampacity and
the selected cable's full fault withstand per set. Use only where the
documented criteria require the full fault on each set and the equal-or-next-
longer tabulated duration. For example:

```yaml
circuit: "synthetic feeder"
sets: 3
reported_design_current_a: 560
reported_evidence: "synthetic draft"
required_current_a: 640
protection_evidence: "synthetic current schedule"
corrected_ampacity_per_set_a: 198.645
ampacity_evidence: "synthetic corrected table"
fault_current_ka: 16.5
clearing_time_s: 0.5
fault_evidence: "synthetic fault and clearing time"
full_fault_per_set_evidence: "synthetic full-duty and duration criteria"
withstand_ratings:
  - {duration_s: 0.25, withstand_ka: 19.9, evidence: "synthetic table"}
  - {duration_s: 0.5, withstand_ka: 14.1, evidence: "synthetic table"}
```

An empty list or a table with no duration at least as long as the clearing
time makes the fault result inconclusive. The tool does not verify source
revision, table completeness or applicability, cable identity, thermal
corrections, termination ratings, fault assumptions or coordination. It
does not select or approve a cable. Extract and check current source rows
before supplying them; don't rely on an older draft's setting.
Omitted or null current, set count, clearing-time, rating-list, rating-row or
supporting evidence inputs are listed in `missing_inputs`. Numerical total
ampacity and rating selection remain conditional on supplied values; the
fault comparison requires evidence for every listed rating used in selection.
Independent current and ampacity
comparisons remain available. A missing rating duration prevents selection;
a selected rating without a withstand value cannot establish a fault pass.

## Shared-thermal grounding baseline audit

`check_grounding_baseline` tests a proposed ampacity-only baseline against
explicitly supplied alternatives for one circuit in one thermal configuration.
Its input has `circuit`, `material`, `sets`, `selected_phase_area_cmil`,
`proposed_baseline_area_cmil`, boolean `candidate_inventory_complete`,
`evidence`, `duct_banks`, `trays`, and `candidates`. Each bank or tray entry
has an `id` and the complete `config` used by its corresponding thermal
checker; the selected circuit and all its thermal neighbours must be present.
Each candidate has this structure:

```yaml
id: synthetic-small
phase_area_cmil: 150000
bare_diameter_m: 0.015
insulated_diameter_m: 0.025
rac_ohm_per_m: 0.0003
admissibility: pass
evidence: "synthetic nonthermal review"
termination_limits:
  - kind: bank
    group_id: DB
    limit_a_per_set: 1000
```

Supply one termination limit for every listed bank and tray (`kind: tray` for
trays). The tool recalculates the target circuit's shared thermal ampacity
with each candidate, and combines it with the caller's `pass`, `fail`, or
`inconclusive` nonthermal admissibility. A smaller passing candidate or
failed proposed baseline gives `fail`; incomplete inventory or a potentially
smaller inconclusive candidate gives `inconclusive`. A proposed baseline
with only failed candidates gives `fail` only if the inventory is complete.
Otherwise an explicitly passing proposed baseline gives `pass` only when the
inventory is complete. Missing thermal evidence is listed in `missing_inputs`;
dependent candidate checks remain inconclusive, rather than being treated as
failures. This only searches the supplied
candidates of the stated material, set count and route. Other materials, set
counts, routes, termination and material admissibility, and completeness
remain independent review responsibilities.

For `optimize_shared_thermal_project`, each option can contain
`baseline_audit` with `material`, `candidate_inventory_complete`, `evidence`
and the same `candidates` structure. It also needs `common_constraints`,
whose `ampacity_only_phase_area_cmil` is the proposed baseline. Set
`require_baseline_audit: true` to require this for every option. For each
otherwise viable combination, the selector uses its actual neighbouring loads
and recomputes project size-count admissibility for each alternate, then
checks the selected EGC against the supplied baseline. Failed baselines are
excluded; unresolved baselines prevent a minimum from being claimed. The
selector reports the audits, failures, inconclusive combinations and circuits
without audits. The audit is capped at 100,000 candidate evaluations.

The audit does not verify candidate completeness or nonthermal
admissibility, determine the code-table EGC, check other circuits after an
alternate substitution, or establish engineering approval. Review source
tables and all other installation and protection constraints independently.
