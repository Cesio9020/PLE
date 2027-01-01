# Electrical engineering

Tools are grouped in `interconnection/` (interval-load and equipment-list
checks), `cable_design/` (cable, raceway, thermal and cost checks), and
`device_takeoff/` (reviewed device observations and priced assemblies).
`source_rows.py` remains a shared electrical source-data utility.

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

For an exact vertical circular elbow integrating tangential and radial gravity
forces (Southwire / Rifenburg ODE), use `kind: vertical_bend_exact` with
`forward_transition` in `horiz_to_up`, `down_to_horiz`, `up_to_horiz`, or
`horiz_to_down` (and optional top-level `cable_count` in `1..4`, default `3`).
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

## Arc-flash incident energy and NFPA 70E PPE (IEEE 1584)

`calculate_arc_flash_ieee1584` evaluates bus-by-bus arcing current (100% and
reduced), incident energy ($\text{cal/cm}^2$ and $\text{J/cm}^2$),
arc-flash boundary ($1.2\text{ cal/cm}^2$), and NFPA 70E PPE categories using
IEEE 1584-2002 (default `edition: "2002"`), IEEE 1584-2018 (`edition: "2018"`
with `electrode_config` in `VCB`, `VCBB`, `HCB`, `VOA`, `HOA`, optional
`enclosure_h_mm`/`enclosure_w_mm`/`enclosure_d_mm` Table 6–7 correction factor,
and `max_arc_duration_s`), and Ralph Lee (>15 kV).

```yaml
study_id: AF-HALL-1
evidence: "synthetic short-circuit and clearing-time inputs"
buses:
  - id: LV-SWBD-1
    voltage_kv: 0.48
    equipment_type: switchgear  # switchgear, mcc_panel, open_air, cable
    grounding: solidly_grounded # solidly_grounded, ungrounded, hrg
    bolted_fault_ka: 20.0
    clearing_time_s: 0.20
    clearing_time_85pct_s: 0.25
    working_distance_in: 24.0
    max_incident_energy_cal_cm2: 8.0
```

## Harmonics (IEEE 519), relay TCC / 87T coordination & SPD cascades

`check_harmonics_and_protection` provides `ieee519_harmonics` (PCC voltage &
current THD/TDD vs. IEEE 519-2022 Tables 1–2, transformer K-factor, passive
filter sizing & parallel resonance), `relay_coordination` (IEEE C37.112 / IEC
60255 50/50ST(LSIG)/51 TCC CTI sweep, 87T CT mismatch & inrush restraint, and
IEEE C57.13 `ct_saturation` AC & DC-offset burden checks), and
`spd_cascade` (UL 1449 MCOV, VPR, $I_n$ and SCCR verification).

```yaml
study_id: PQ-PROT-1
evidence: "synthetic harmonic spectrum, relay settings and SPD schedule"
ieee519_harmonics:
  voltage_ll_kv: 13.8
  I_sc_amps: 15000.0
  I_L_demand_amps: 600.0
  harmonics: [{order: 5, pct_of_IL: 5.5}, {order: 7, pct_of_IL: 3.5}]
  filter_kvar: 1200.0
  filter_tuning_order: 4.7
relay_coordination:
  pairs:
    - id: MAIN-FDR
      min_cti_s: 0.30
      downstream: {curve: ieee_very_inverse, pickup_amps: 600, tds: 1.0, inst_pickup_amps: 6000, inst_time_s: 0.05}
      upstream: {curve: ieee_very_inverse, pickup_amps: 1200, tds: 2.5}
      fault_currents_amps: [2000, 4000, 8000]
  transformer_87t: {mva_rating: 40, v_hv_kv: 115, v_lv_kv: 13.8, ct_hv_ratio: 60, ct_lv_ratio: 400, slope1_pct: 30}
spd_cascade:
  stages:
    - {id: MSB-SPD, location_type: type1, nominal_v_ln: 277, mcov_v: 320, vpr_v: 1200, max_vpr_v: 1500, in_ka: 20, sccr_ka: 200, available_fault_ka: 65}
```

## UPS battery string, DC feeder sizing & UPS/DRUPS TCO

`size_ups_battery_and_dc_feeder` provides `battery_dc_sizing` (IEEE 485/1184
VRLA/Li-ion string count for constant kW or stepped `duty_cycle_steps`,
`charger_recharge_hours` charger output sizing, `overcharge_amps_per_string`
hydrogen evolution, EOD current, and 2-way DC feeder voltage drop to inverter
cutoff) and `ups_tco_comparison` (part-load efficiency curve, heat rejection,
battery replacement schedule, and NPV TCO).

```yaml
system_id: UPS-A1
evidence: "synthetic UPS battery and TCO inputs"
battery_dc_sizing:
  chemistry: vrla  # or li_ion
  it_load_kw: 1000.0
  inverter_efficiency: 0.96
  runtime_min: 10.0
  v_eod_string_v: 400.8
  cells_per_string: 240
  watts_per_cell: 1850.0
  redundant_strings: 1
  v_inv_min_v: 392.0
  dc_feeder: {one_way_length_ft: 100, resistance_ohm_per_kft: 0.0258, parallel_sets: 4, conductor_ampacity_amps: 750}
ups_tco_comparison:
  it_load_kw: 10000
  study_years: 15
  discount_rate: 0.06
  electricity_usd_per_kwh: 0.10
  options:
    - {id: VRLA, capex_usd: 6000000, annual_om_usd: 180000, operating_efficiency: 0.965, replacements: [{year: 5, cost_usd: 1200000}]}
    - {id: LiIon, capex_usd: 7200000, annual_om_usd: 130000, operating_efficiency: 0.968}
```

## 3-phase busway/RPP balancing, ISO 30134-2 PUE & loss NPV

`check_phase_balance_and_pue` provides `phase_balancing` (normal 50/50 and N-1
failover A/B/C phase unbalance, fundamental neutral current, and optional
greedy rebalancing) and `pue_energy_audit` (ISO/IEC 30134-2 PUE/DCiE meter
closure and Al-vs-Cu feeder / transformer $I^2 R$ loss NPV comparison).

```yaml
facility_id: HALL-A
evidence: "synthetic rack allocations, meters and feeder costs"
phase_balancing:
  voltage_ll_v: 415.0
  max_unbalance_pct: 5.0
  optimize_rebalance: true
  loads:
    - {id: R1, kw: 20.0, bus_a_phase: A, bus_b_phase: A}
    - {id: R2, kw: 20.0, bus_a_phase: B, bus_b_phase: C}
pue_energy_audit:
  pue_meters: {total_facility_energy_kwh: 13500000, it_equipment_energy_kwh: 10000000, cooling_energy_kwh: 2400000, power_loss_energy_kwh: 850000, misc_energy_kwh: 200000, target_pue: 1.4}
  loss_comparison:
    study_years: 10
    discount_rate: 0.06
    electricity_usd_per_kwh: 0.10
    alternatives:
      - {id: Cu, initial_cost_usd: 180000, current_amps: 1200, resistance_ohm_per_kft: 0.029, length_ft: 300, parallel_sets: 4}
      - {id: Al, initial_cost_usd: 125000, current_amps: 1200, resistance_ohm_per_kft: 0.032, length_ft: 300, parallel_sets: 4}
```

## Backup diesel fuel-tank geometry & autonomous runtime

`check_backup_fuel_runtime` calculates exact horizontal/vertical cylindrical
(with flat, hemispherical, or 2:1 ellipsoidal heads) and rectangular bulk/day
tank usable gallons—deducting bottom heel, pump-cutout height, and top
ullage—and checks autonomous runtime hours against generator fuel consumption
curves.

```yaml
plant_id: GEN-FUEL-1
evidence: "synthetic tank dimensions and generator fuel curves"
required_runtime_hr: 48.0
fuel_margin_factor: 1.05
tanks:
  - {id: BULK-1, shape: horizontal_cylinder, count: 3, diameter_ft: 10.0, length_ft: 35.0, max_fill_pct: 90.0, pump_cutout_height_in: 10.0}
generators:
  running_count: 4
  load_pct: 90.0
  consumption_curve: [{load_pct: 50, gph: 105}, {load_pct: 75, gph: 145}, {load_pct: 100, gph: 195}]
```

## Substation earth-grid step & touch voltages (IEEE 80-2013)

`calculate_substation_ground_grid_ieee80` computes IEEE 80-2013 surface-layer
derating $C_s$, Sverak grid resistance $R_g$, GPR, mesh voltage $E_m$, step
voltage $E_s$, 50/70 kg tolerable touch/step limits, and Onderdonk minimum
conductor area.

```yaml
substation_id: SUB-NORTH
evidence: "synthetic soil resistivity, fault and grid geometry"
soil_resistivity_ohm_m: 400.0
surface_resistivity_ohm_m: 2500.0
surface_thickness_m: 0.102
grid_Lx_m: 70.0
grid_Ly_m: 70.0
conductor_spacing_D_m: 7.0
burial_depth_h_m: 0.5
conductor_diameter_m: 0.010
fault_current_amps: 1908.0
fault_duration_s: 0.5
body_weight_kg: 70
rod_count: 20
rod_length_Lr_m: 7.5
rods_on_perimeter: true
conductor_area_mm2: 53.5
```

## External lightning protection (IEC 62305-3)

`check_lightning_protection_iec62305` checks LPL I–IV rolling-sphere protection
between terminals or around masts, separation distance $s = (k_i k_c / k_m)\ell$,
roof mesh size, and down-conductor perimeter spacing.

```yaml
structure_id: DATA-HALL-ROOF
evidence: "synthetic LPL class and rooftop equipment geometry"
lpl_class: II
perimeter_m: 240.0
down_conductor_count: 24
mesh_size_m: 10.0
rolling_sphere_checks:
  - {id: CT-BAY, mode: between_terminals, terminal_height_m: 4.0, terminal_spacing_m: 16.0, object_height_m: 2.5}
separation_checks:
  - {id: CHILLER-PIPE, length_l_m: 18.0, kc: 0.44, material: air, provided_separation_m: 0.60}
```

## High-density AC/DC rack architectures & BBU ride-through

`analyze_dc_rack_power_and_bbu` provides `dc_architecture_compare` (54 VDC,
±400 V bipolar, 800 VDC, 415 VAC line current, conversion & $I^2 R$ loss, and
copper mass) and `rack_shelf_and_bbu` (power-shelf $N+M$ redundancy, rack DC
busbar ampacity, and BBU EOL hold-up duration vs. generator transfer time).

```yaml
system_id: AI-POD-1
evidence: "synthetic rack power and BBU specs"
dc_architecture_compare:
  rack_power_kw: 1000.0
  run_length_m: 15.0
  architectures:
    - {id: 54VDC, system_type: dc_2wire, voltage_v: 54.0}
    - {id: 800VDC, system_type: dc_2wire, voltage_v: 800.0}
rack_shelf_and_bbu:
  rack_load_kw: 132.0
  bus_voltage_v: 50.0
  shelf_rated_kw: 33.0
  installed_shelves: 5
  redundant_shelves: 1
  busbar_ampacity_amps: 1400.0
  busbar_count: 2
  bbu_module_usable_wh: 2500.0
  bbu_module_max_kw: 30.0
  bbu_installed_modules: 6
  bbu_redundant_modules: 1
  generator_transfer_time_s: 180.0
```

## Triplen neutral / K-factor derating, Biot-Savart EMI & NETA IR

`check_neutral_emi_and_insulation` provides `triplen_neutral_and_kfactor`
(3rd/9th/15th harmonic neutral current & IEEE C57.110 transformer derating),
`magnetic_field_emi` (2-D phasor Biot-Savart $\mu\text{T}$/mG flux density &
minimum clearance solver), and `neta_insulation_resistance` (ANSI/NETA ATS-2025
temperature- and run-length-corrected busway/cable Megger IR, PI and DAR).

```yaml
study_id: AISLE-EMI-NETA
evidence: "synthetic harmonic, conductor geometry and Megger test logs"
triplen_neutral_and_kfactor:
  phase_fundamental_amps: 400.0
  P_ec_r_pu: 0.15
  neutral_ampacity_amps: 600.0
  harmonics: [{order: 3, pct_of_I1: 40.0}, {order: 9, pct_of_I1: 10.0}]
magnetic_field_emi:
  max_flux_uT: 10.0
  conductors:
    - {x_m: -0.05, y_m: 0.0, current_amps: 1000, phase_deg: 0}
    - {x_m: 0.00, y_m: 0.0, current_amps: 1000, phase_deg: -120}
    - {x_m: 0.05, y_m: 0.0, current_amps: 1000, phase_deg: 120}
  targets: [{id: TRAY-1, x_m: 0.40, y_m: 0.0}]
neta_insulation_resistance:
  tests: [{id: BUS-LV1, measured_mohm: 45.0, temp_C: 30.0, run_length_ft: 250.0, min_mohm_per_100ft: 100.0, measured_10min_mohm: 110.0}]
```



