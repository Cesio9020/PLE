# Structural engineering

**Status: limited steel-beam, flexible-diaphragm and semi-rigid membrane
calculators are integrated as optional harness tools.**

Beam calculations are in `steel_beams/`; diaphragm and associated mesh and
spring tools are in `diaphragms/`. Equipment wind calculations and shared
wind velocity pressure are in `wind/`; diaphragm wind transfer remains in
`diaphragms/`. Preliminary anchor and steel bolt screening is in `anchors/`;
equipment seismic force calculation is in `seismic/`.

## Steel beam

The checker supports prismatic, simply supported beams under downward
full-span constant UDLs and downward interior point loads. It calculates
first-order elastic actions, cross-section bending and shear resistance for
user-classified Class 1–3 sections, and elastic vertical deflection against an
explicit project SLS limit.

Inputs, load-combination factors, section properties, and project criteria must
come from verified evidence. The checker does not derive code load
combinations, perform section classification, or assess lateral-torsional
buckling, restraint design, shear buckling, connections, global stability,
fatigue, fire, vibration, or other omitted requirements. A passing supported
check is not proof of structural safety or design approval; see the report
limitations and tests.

## Connection evidence inventory

`assess_connection_readiness` records descriptions and source references for
common and support-specific connection information. Invoke with `input_path`
and `output_path`. For example, the following is synthetic:

```yaml
connection_id: example-support
support_type: steel
items:
  support_identification:
    details: Steel support at the illustrated location
    evidence: Synthetic drawing reference
  design_criteria:
    details: Criteria and editions specified by the project
    evidence: Synthetic specification reference
```

Set `support_type` explicitly to `steel`, `concrete`, or `unknown`; it is not
inferred from documents. Unknown reports both possible checklists. The `common`
and `support_checklists` sections list item IDs and descriptions; omitted items
are `missing`, while supplied items require nonempty `details` and `evidence`
and are `supplied_unverified`. Do not fill missing entries with guesses. For an
inapplicable item, supply the reason and supporting evidence rather than
omitting it. Entries for either support type may be retained in the input, but
only the selected branch is reported unless the support type is unknown.

The inventory cannot verify a reference, identify the adopted code, establish
whether any supplied item is adequate, or determine that all relevant
information has been collected. It does not calculate loads, capacities or
failure modes, establish code compliance, or replace engineering review.

## Panel connection and stability screen

`check_panel_connections` compares each supplied, signed ASD panel shear with
the aggregate embed and base shear capacities, and checks panel overturning
against gross self-weight and an optional tie-down pair. Invoke with
`input_path` and `output_path`. The following geometry, locations, load and
selection are **synthetic**, not Building A2 results:

```yaml
panel_id: example-panel
geometry:
  length_ft: 16
  thickness_in: 6
  top_ft: 20
  deck_ft: 18
  evidence: synthetic geometry
criteria:
  basis: ASD
  embed_capacity_kip: 4.2
  max_embed_spacing_ft: 8
  minimum_embeds: 2
  base_capacity_kip_per_ft: 1.4
  tie_down_capacity_kip: 88
  unit_weight_kip_per_ft3: 0.150
  dead_load_factor: 0.6
  evidence: example values from Building A2 Rev 2 sections 5.2 and 5.8 and KRS-CN sections 2-4
embeds:
  locations_ft: [0, 8, 16]
  evidence: synthetic layout measured from one panel end
tie_down:
  pair_provided: false
  evidence: synthetic design selection
load_cases:
  - {id: example, basis: ASD, panel_shear_kip: 8, evidence: synthetic coincident case}
```

For the A2 wind task, the source values shown above are from the issued
`EOR-NDDC-A2-S01` structural design criteria Rev 2 sections 3 and 5 and the
`KRS-CN` connection vendor data sections 2–4. They are **not defaults**:
confirm the applicable documents and enter their values and references for
each project. The tool does not read or authenticate those sources. A2 uses
2021 IBC and ASCE 7-16 for this wind package; no AISC edition or steel bolt
design is established by this screen. E1 is a cast-in weld plate with a
field-welded angle, not a bolt connection.

Enter heights relative to the panel foundation and actual positions measured
from one panel end. Supply every applicable coincident case separately; A2
panel shear is the signed sum of that panel's leg shears for the same case,
already on the `0.6W` ASD basis. Do not mix independent case extrema or
apply 0.6 again. Gross self-weight uses full panel length, thickness, top
height and unit weight without deducting openings. The tie-down flag means an
appropriate pair is provided at both ends; a single assembly capacity is
multiplied by panel length, not doubled. State whether selection is proposed
or installed in its evidence.

The spacing result checks **only consecutive supplied locations**; it does not
establish end coverage or minimum edge distances. It does not derive an
embed layout or choose an end-distance rule. Aggregate shear capacity assumes
the listed connections can develop the stated total; it does not check load
distribution, individual embeds, welds, concrete failure, foundation,
out-of-plane behavior or the complete load path. Input references are
unverified, all cases are not guaranteed to have been supplied, and passing
individual checks is not design approval.

When the layout or tie-down selection is unknown, set `locations_ft: null` or
`pair_provided: null` respectively and explain the missing information in its
`evidence` field. The relevant capacity, count and spacing results are
`not_evaluated`, not assumed absent. A separate `without_tie_down_status`
compares overturning with gross self-weight alone; it does not assert whether
tie-downs exist or are correctly detailed. The required tie-down uplift is the
positive excess overturning moment divided by panel length, and the
`hypothetical_pair_status` compares it with the supplied pair's single uplift
capacity. This is a conditional calculation even when provision is unknown;
it does not establish installation or check other failure modes. An empty
locations list means an explicitly known zero embeds and is different from
`null`.

### Batch screen and review workbook

`screen_panel_connection_batch` combines a saved
`solve_semirigid_diaphragm` report with a saved
`build_diaphragm_pier_springs` report. It sums each panel's **signed**
reactions separately for each expected case and applies the panel screen
above. `create_panel_connection_review_workbook` uses the same inputs and
produces a partial XLSX with panel details, case checks and the underlying
spring reactions. Both use `input_path` and `output_path`. Example input is
synthetic:

```yaml
evidence: synthetic model and mapping
analysis_path: /path/to/analysis.json
pier_report_path: /path/to/pier-report.json
case_basis: ASD
case_basis_evidence: synthetic 0.6W case basis
expected_cases: [W01, W02]
expected_cases_evidence: synthetic case list
criteria:
  basis: ASD
  embed_capacity_kip: 4.2
  max_embed_spacing_ft: 8
  minimum_embeds: 2
  base_capacity_kip_per_ft: 1.4
  tie_down_capacity_kip: 88
  unit_weight_kip_per_ft3: 0.150
  dead_load_factor: 0.6
  evidence: synthetic criteria
panels:
  - panel_id: P1
    wall_id: S
    geometry: {length_ft: 10, thickness_in: 8, top_ft: 22, deck_ft: 20, evidence: synthetic geometry}
    embeds: {locations_ft: null, evidence: layout unknown}
    tie_down: {pair_provided: null, evidence: selection unknown}
```

The analysis and pier files must be the individual JSON reports, not a
wrapper containing them. Supply every panel in the pier report, including
panels with neglected legs, and every expected case. A panel with no mapped
spring is rejected rather than assigned zero shear. The tool rejects
unresolved pier nodes, missing/extra or duplicated cases and reactions,
different mesh sizes, mismatched spring IDs, nodes or axes, and incompatible
panel thickness or deck height. It also rejects overlapping pier-leg extents
or a set of legs wider than the supplied panel. It records SHA-256 digests of
both reports and individual reaction components.

These comparisons cannot prove that the two reports belong to the same
model, that the supplied expected cases or panel inventory are complete, or
that case factors and source data are correct. Verify those independently.
The workbook is **not** the task's required complete lateral schedule. It does
not resolve station ties or design welds, concrete, foundations or other
omitted connection limit states.

#### Optional weld-detail review

The batch input may also include the following `weld_review` mapping. The
requirements shown are from Building A2 KRS-CN sections 2.2 and 5, not
universal defaults. Confirm the document and its applicability:

```yaml
weld_review:
  requirements:
    weld_type: fillet
    size_in: 0.25
    electrode: E70XX
    visual_inspection_scope: all field welds
    magnetic_particle_scope: E1 welds
    magnetic_particle_fraction: 0.10
    evidence: KRS-CN Connection Vendor Data sections 2.2 and 5
  proposed:
    weld_type: null
    size_in: null
    electrode: null
    visual_inspection_scope: null
    magnetic_particle_scope: null
    magnetic_particle_fraction: null
    evidence: Proposed details and inspection plan not established
```

Provide every field; use `null` for unknown proposed details. Fractions are
between 0 and 1, not percentages. The proposed fields describe a proposed
detail or inspection plan, not installed or inspected work. The JSON report
and optional workbook sheet compare each value or notation to the supplied
requirement; differences are **not** automatically noncompliance. In
particular, the tool does not interpret electrode classifications or
inspection equivalence, or round the sample to an inspection count. It does
not verify the citations, weld length, strength, load path, code edition,
installation, inspection or overall connection adequacy.

## Preliminary anchor-demand screening

`screen_anchor_demands` compares supplied **individual anchor** forces with
independently supplied tension and shear capacities. Invoke with `input_path`
and `output_path`. This example is synthetic:

```yaml
connection_id: base-1
evidence: synthetic connection and force distribution
capacity_basis: ASD
anchors:
  - {id: A, tension_capacity_lb: 1000, shear_capacity_lb: 500, evidence: synthetic anchor limits}
  - {id: B, tension_capacity_lb: 2000, shear_capacity_lb: 400, evidence: synthetic anchor limits}
combinations:
  - id: wind
    basis: ASD
    evidence: synthetic simultaneous wind and gravity combination
    demands:
      - {anchor_id: A, tension_lb: 1000, shear_x_lb: -300, shear_y_lb: 400, evidence: synthetic simultaneous forces}
      - {anchor_id: B, tension_lb: 0, shear_x_lb: 0, shear_y_lb: 0, evidence: synthetic simultaneous forces}
```

Provide a demand for every listed anchor in every combination, including
explicit zeros. Tension is a nonnegative per-anchor demand in lb; signed
orthogonal shear components are in lb. The resultant shear is
`hypot(shear_x_lb, shear_y_lb)`. The tool compares each separate demand with
the corresponding positive supplied capacity; equality passes. Combination
and capacity basis labels must match, but matching labels do not establish
that they are compatible or code-correct.

The wind tool returns **equipment-level resultants**, not per-anchor demands.
An independently justified connection analysis must distribute the
simultaneous forces and moments, including all applicable loads, to each
anchor before using this screen. Do not combine independent extrema from
different cases. Capacities must be appropriate for the actual anchor,
substrate, installation, geometry, shear direction, limit states and chosen
design basis. The tool does not verify their source or applicability.

Tension-shear interaction is explicitly `not_evaluated` even when both
independent comparisons pass. Anchor-group behavior, concrete breakout,
edge distances, pullout, pryout, steel failure, base plate, welds, supporting
structure and other applicable checks also remain unevaluated. This is not
anchor design, code compliance or structural approval.

## Concentric steel bolt-group screening

`screen_steel_bolt_group` compares equally distributed in-plane shear with a
caller-supplied per-bolt capacity. This is a synthetic example:

```yaml
connection_id: C1
evidence: synthetic steel connection
distribution_evidence: synthetic justification for concentric equal load sharing
capacity_basis: ASD
bolt_count: 4
bolt_shear_capacity_lb: 1000
capacity_evidence: synthetic per-bolt capacity including applicable shear planes
combinations:
  - {id: W, basis: ASD, shear_x_lb: 2400, shear_y_lb: 3200, evidence: synthetic simultaneous loads}
```

The resultant is divided equally among bolts; the tool does not verify that
the loading is concentric, that bolts share load equally, or that capacity is
appropriate. Basis labels must match but do not establish compatibility.
Bolt tension and interaction, eccentric moments, slip, bearing, tearout, block
shear, plates, welds and supporting members are not checked. This is not a
complete steel connection design. The applicable AISC edition and other
requirements must be established from the project; see the
[AISC 360 standards page](https://www.aisc.org/aisc/publications/current-standards/aisc-360/).

`screen_eccentric_steel_bolt_group` provides a separate first-order in-plane
elastic distribution for bolt coordinates and a **supplied moment about the
bolt-group centroid**. Example:

```yaml
connection_id: C2
evidence: synthetic steel connection
distribution_evidence: synthetic rigid-plate, equal-stiffness assumption
capacity_basis: ASD
bolts:
  - {id: A, x_in: -1, y_in: 0, shear_capacity_lb: 2000, evidence: synthetic capacity}
  - {id: B, x_in: 1, y_in: 0, shear_capacity_lb: 3000, evidence: synthetic capacity}
combinations:
  - {id: W, basis: ASD, shear_x_lb: 0, shear_y_lb: 4000, moment_lb_in: 2000, evidence: synthetic loads}
```

Coordinates use one Cartesian inch-based system; positive moment acts
counterclockwise. The method sums direct and rotational forces on each bolt
before comparing their resultant with its supplied capacity. It does not derive
the centroidal moment from an equipment-level load or check load-path
compatibility. Identical bolt shear stiffness, rigid-plate behavior and linear
elastic response must be justified. Other connection failure modes remain
unchecked; individual shear passes do not constitute a complete design.

## Seismic model envelope screen

`screen_seismic_envelopes` compares caller-supplied nonnegative demand
magnitudes from flexible, rigid and semi-rigid models against a supplied
capacity, separately for each case and check. Invoke with `input_path` and
`output_path`; the output cannot overwrite the input. This example is synthetic:

```yaml
project_id: example
basis: LRFD
evidence: synthetic basis
cases:
  - id: X-positive
    evidence: synthetic load case
    checks:
      - id: deck-zone-1
        unit: plf
        capacity: 100
        capacity_evidence: synthetic capacity
        models:
          flexible: {magnitude: 80, evidence: synthetic flexible result}
          rigid: {magnitude: 100, evidence: synthetic rigid result}
          semi_rigid: {magnitude: 90, evidence: synthetic semi-rigid result}
```

All three models and a positive capacity must be present for each supplied
check. The result reports the maximum magnitude, every tied governing model
and a numerical pass/fail for the individual comparison. It does not derive
models, verify matching geometry, units, ASD/LRFD basis, capacities or case
coverage, generate torsion or orthogonal combinations, or assess interaction
between simultaneous forces. A passing comparison is **not** design approval.

## Jointed precast wall segment

`analyze_jointed_wall_segment` condenses an ordered run of solid precast
panels, each fixed at its base and tied to the same horizontal roof
displacement, under one kip of lateral force. It uses gross axial area,
5/6 gross shear area, 0.5 gross flexural inertia, `Ec = 57000 sqrt(f'c)`
psi and `Gc = Ec / 2.4`, matching DAP-2 Rev 1 section 3. Invoke with
`input_path` and `output_path`; the output cannot overwrite the input.
This input is the published DAP-2 Appendix A VP-1 example, not Building B's
actual panel layout:

```yaml
segment_id: VP-1
evidence: DAP-2 Rev 1 Appendix A
height_ft: 28
concrete_strength_psi: 6000
panels:
  - {id: P1, length_ft: 10, thickness_in: 8, evidence: DAP-2 Appendix A}
  - {id: P2, length_ft: 10, thickness_in: 8, evidence: DAP-2 Appendix A}
  - {id: P3, length_ft: 10, thickness_in: 8, evidence: DAP-2 Appendix A}
  - {id: P4, length_ft: 10, thickness_in: 8, evidence: DAP-2 Appendix A}
joints:
  - {id: J1, stiffness_kip_per_in: 960, evidence: DAP-2 Appendix A}
  - {id: J2, stiffness_kip_per_in: 960, evidence: DAP-2 Appendix A}
  - {id: J3, stiffness_kip_per_in: 960, evidence: DAP-2 Appendix A}
```

Joints are ordered between adjacent panels and their input is the total
spring stiffness of each joint, including connector count; zero is allowed
for an unconnected joint. The result gives segment stiffness in kip/in,
panel shears, base moments and axial forces, and joint shears per kip of
segment force. Positive panel axial force denotes tension; joint shear uses
the signed relative edge displacement from left to right. The published
example gives 1,279.4 kip/in with joints and 769.2 kip/in without joints.

This is a **partial unit-response analysis**, not a capacity check. It does
not model openings, partial-height spandrels, foundation flexibility,
parapets, diaphragm distribution, load combinations, tie-downs, joints'
strength, stability, drift limits, or compliance. Supplied geometry, connector
stiffness, fixity, and the continuous-chord idealization require independent
verification.

## One-story seismic load terms

`calculate_one_story_seismic_loads` reports a weight ledger, `V = Cs W`,
directional roof-tributary weights and separate diaphragm force terms. Invoke
it with `input_path` and `output_path`; the output cannot overwrite the input.
This input reproduces the rounded FEMA P-2192-V1 section 7.6.1 example, not
the current task:

```yaml
project_id: FEMA one-story example
evidence: FEMA P-2192-V1 section 7.6.1 pages 285-287
coefficient_evidence: FEMA P-2192-V1 section 7.6.1 pages 286-287
cs: 0.25
sds: 1.0
ie: 1.0
weights:
  - {id: roof, role: roof, weight_kip: 4320, evidence: FEMA example}
  - {id: longitudinal, role: wall_x, weight_kip: 2526, evidence: FEMA example}
  - {id: transverse, role: wall_y, weight_kip: 1516, evidence: FEMA example}
```

Provide positive weights in kips, including at least one entry for each role
and distinct IDs. `roof` includes equipment and other roof-tributary mass;
`wall_x` and `wall_y` are roof-tributary wall weights parallel to each
global axis. These are not total wall weights: the caller must calculate and
document the wall-to-roof tributary reaction, including parapet lever effects
where applicable, and independently verify that assigning all effective
seismic weight to the roof level is appropriate. For X loading, the diaphragm weight is roof plus Y-wall
weight; for Y loading, roof plus X-wall weight. The parallel wall weight is
reported separately, not distributed to springs.

The report lists strength-level terms `Cs Wpx`, `0.2 SDS Ie Wpx` and `0.4 SDS Ie Wpx` separately
for review. It does **not** select a design force: FEMA P-2192-V1 section
7.3.1 describes an additional `Fx` lower bound, while its section 7.6.1
single-story example reports directional values below the total base shear.
The applicable interpretation and interaction of bounds require independent
verification. The caller must supply a final, independently verified `Cs`
and complete weight inventory for each phase and construction stage.
Hazard, period, code applicability, transfer forces, torsion, load
combinations, capacity and design compliance are not checked.

## Equipment seismic forces from supplied coefficients

`calculate_equipment_seismic` multiplies equipment weight by a caller-supplied
**final** horizontal coefficient for each direction, and calculates the
resulting moment about a supplied reference point. This example is synthetic:

```yaml
equipment_id: tower
evidence: synthetic equipment and load path
weight_lb: 10000
weight_evidence: synthetic operating weight
code_basis: synthetic project criteria
reference_point_ft: [0, 0, 0]
application_point_ft: [0, 0, 10]
cases:
  - {id: E-x, coefficient: 0.4, direction: [1, 0, 0], evidence: synthetic final coefficient}
  - {id: E-y, coefficient: 0.4, direction: [0, 1, 0], evidence: synthetic final coefficient}
```

Coefficients must already include all applicable effects and limits; the
calculator does not derive or validate them or combine cases. The project
location, adopted edition, hazard data, importance, component properties,
operating weight and force application point require independent verification.
Vertical seismic effects, anchor forces and connection capacities are not
calculated. [USGS building-code applications](https://www.usgs.gov/programs/earthquake-hazards/building-code-applications)
describes sources for edition-specific design parameters; the latest available
hazard data or standard is not necessarily the project-adopted basis.

### ASCE 7-16 equivalent-static component force

`calculate_asce716_equipment_seismic` is a separate, explicitly selected
ASCE/SEI 7-16 equivalent-static horizontal component-force calculation. It
calculates the coefficient and its minimum and maximum bounds from supplied
parameters. For example:

```yaml
equipment_id: fan
evidence: FEMA P-1051 section 18.4 worked example, not project data
weight_lb: 3000
weight_evidence: FEMA P-1051 section 18.4
code_basis: ASCE/SEI 7-16
reference_point_ft: [0, 0, 0]
application_point_ft: [0, 0, 2]
parameters:
  sds: 1.487
  ap: 2.5
  rp: 6
  ip: 1
  z_ft: 1
  h_ft: 1
  evidence: FEMA P-1051 section 18.4; z/h is 1
cases:
  - {id: X, direction: [1, 0, 0], evidence: illustrative force direction}
```

The method reproduces the 2,231 lb rounded horizontal force in the
[FEMA P-1051 worked example](https://www.fema.gov/emergency-managers/risk-management/building-science/publications?name=1051),
section 18.4. The example's unitless `z/h = 1` is represented by equal
illustrative heights, not a quoted actual roof height. The application point
above is illustrative and does not specify the example's anchor geometry.
Both point and reference use the same feet-based coordinate system.

The caller must verify adoption of ASCE 7-16, `sds`, `ap`, `rp`, `ip`, the
attachment elevation `z`, roof or highest seismic-force-resisting-system
elevation `h`, operating weight and all directions. It does not derive hazard,
select factors or determine applicability or exemptions. Vibration-isolator
impact, dynamic methods, vertical effects, combinations, attachment-specific
requirements, anchor forces and capacity are not evaluated. This is not a
complete design.

## Structural source-claim review

`review_structural_source_claims` inventories caller-transcribed numeric
claims; for example:

```yaml
project_id: example
required_parameters: [roof_height, seismic_coefficient]
claims:
  - {parameter: roof_height, value: 30, unit: ft, source_file: synthetic-drawing.pdf, locator: sheet S1, revision: A}
  - {parameter: roof_height, value: 32, unit: ft, source_file: synthetic-spec.pdf, locator: section 2, revision: B}
```

It flags missing parameters, different values and units that cannot be
compared, and records the reported file, locator and revision. Comparisons use
exact numbers and unit labels without conversions or tolerances. The tool does
not read files, verify transcriptions or revisions, identify true conflicts, or
select the governing source. The existing `extract_source_rows` tool can read
explicitly selected CSV/XLSX cells with a source hash, but neither tool
establishes that a document governs.

## Roof beam and support-force screening

`screen_roof_beam` calculates first-order vertical actions for one simply
supported span and compares them with **caller-supplied** moment, shear,
bearing and uplift capacities. It does not derive US code combinations,
capacities, wind or seismic forces. Invoke with `input_path` and
`output_path`. This example is synthetic:

```yaml
beam_id: B1
span_ft: 20
evidence: synthetic beam and support locations
capacity_basis: ASD
capacities:
  sagging_moment_kip_ft: 18.75
  hogging_moment_kip_ft: 11.25
  shear_kip: 4
  a_bearing_kip: 4
  a_uplift_kip: 1
  b_bearing_kip: 2
  b_uplift_kip: 3
  evidence: synthetic beam and support capacities
load_cases:
  - id: D
    evidence: synthetic existing and equipment gravity loads
    uniform_kip_per_ft: 0.1
    point_loads:
      - {id: tower, position_ft: 5, force_kip: 4, evidence: synthetic support reaction}
  - id: W
    evidence: synthetic vertical wind effect only
    uniform_kip_per_ft: -0.5
    point_loads: []
combinations:
  - {id: gravity, basis: ASD, factors: {D: 1, W: 0}, evidence: synthetic}
  - {id: uplift, basis: ASD, factors: {D: 1, W: 1}, evidence: synthetic}
```

Coordinates run from support A to support B; point loads must lie strictly
inside the span. Uniform loads act over the entire span. Downward loads are
positive; negative loads act upward. Reactions are positive upward, so a
negative reaction is compared with the applicable uplift capacity. Opposite
signed loads can produce both sagging and hogging. Each combination must
specify a nonnegative factor for every case, including zero for excluded
cases, and its basis string must match the supplied capacity basis. Use
separate runs for different resistance bases; matching strings do **not**
establish that a combination or capacity is code-correct.

The output includes per-combination signed reactions and maximum shear,
sagging and hogging moment, with separate support bearing and uplift checks.
Equality passes, including a zero demand against zero capacity. The tool does
not calculate how tower weight or lateral effects reach the beam, derive
capacities, or assess interaction of simultaneous actions. It assumes
verified beam geometry, ideal end restraints and a linear, prismatic member;
continuous beams, intermediate supports, partial-span distributed loads,
support settlement, deflection, stability, local bearing, torsion,
connections, anchorage, lateral loading and load paths need separate
assessment. The PLE roof plan's zone allowances do not by themselves supply
the member and connection capacities needed here. A qualified structural
engineer must verify the data and review the design; this is not approval.

## Flexible diaphragm strip

`check_flexible_diaphragm` calculates signed end reactions, allocated wall
loads and internal shear for one straight, simply supported flexible
diaphragm strip. Invoke the harness tool with `input_path` and `output_path`;
it reads YAML and writes a partial JSON report. This example is **synthetic**:

```yaml
diaphragm_id: D1
span_ft: 100
evidence: "synthetic geometry and flexible-strip idealization"
support_a_walls:
  - {wall_id: A1, fraction: 0.25, evidence: "synthetic allocation"}
  - {wall_id: A2, fraction: 0.75, evidence: "synthetic allocation"}
support_b_walls:
  - {wall_id: B1, fraction: 1, evidence: "synthetic allocation"}
load_cases:
  - name: wind-positive
    evidence: "synthetic load case, including any factors"
    loads:
      - id: wall-pressure
        type: uniform_pressure
        start_ft: 0
        end_ft: 100
        pressure_psf: 20
        tributary_height_ft: 10
        evidence: "synthetic net pressure and roof tributary height"
      - id: equipment
        type: point
        position_ft: 25
        force_lb: 1200
        evidence: "synthetic in-plane load"
  - name: wind-negative
    evidence: "synthetic opposite-direction load case"
    loads:
      - id: line-load
        type: uniform_line
        start_ft: 10
        end_ft: 80
        line_load_plf: -200
        evidence: "synthetic signed line load"
```

Coordinates run from support A at zero to support B at `span_ft`. All loads
in a case act along the same in-plane direction; signs indicate that
direction. `uniform_pressure` is converted to a line load by multiplying the
signed pressure in psf by the caller-supplied tributary height in feet.
`uniform_line` is already in lb/ft; `point` is in lb and must lie strictly
between supports. A uniform load can occupy all or part of the span.
Provide fully developed load cases and factors from the project basis; cases
are not automatically combined or enveloped.

Each support has one or more uniquely named walls with positive allocation
fractions summing to one. Fractions are caller-supplied, not calculated from
wall stiffness or geometry; they are normalized by their sum after verifying
it is within 1e-9 of one. Evidence strings for the idealization, each load
case, load and allocation must cite verified project sources, but the
calculator does not open or validate those sources.

The report includes the signed resultant of each load, support reactions,
loads applied to walls (opposite the support reactions), and internal shear
immediately to the left and right of each concentrated load and at
distributed-load boundaries. Peak absolute shear is a **total force in lb**,
not a per-foot deck shear. Because the supported load segments are uniform,
the shear is linear between these stations. For the single pressure load in
the first example, its contribution is 20,000 lb and each support takes
10,000 lb before adding the point load.

This is not a complete wind or diaphragm design. It does not derive wind
pressures or tributary areas, verify a flexible idealization, model rigid or
semi-rigid distribution, intermediate supports, torsion, openings,
collectors, chords, out-of-plane wall loads, or check any member capacity.
It does not establish seismic or wind code compliance or approve a design.
The same statics can be used with another type of load only if the
idealization and input forces are independently justified.

## Semi-rigid diaphragm membrane model

The public Building A2 wind task requires the semi-rigid DIAPH-MT procedure,
not the flexible-strip idealization above. `solve_semirigid_diaphragm` provides
a **partial analysis kernel** for explicit square cells, grid-edge axial bars,
point springs and nodal load cases. It uses bilinear membrane elements with
2-by-2 Gauss integration, `Ghat = 12 * G_prime`, and linear elastic bars and
springs. The separate Python 3.12 environment must have the dependencies from
`requirements.txt`, including NumPy and SciPy.

Invoke with `input_path` and `output_path`; the output is partial JSON. A
complete, deliberately small **synthetic** input:

```yaml
evidence: "synthetic geometry, material properties and restraint assumptions"
mesh_size_ft: 5
ea_x_kip_per_ft: 2900
ea_y_kip_per_ft: 13920
cells:
  - {grid: [0, 0], g_prime_kip_per_in: 30}
bars:
  - {id: south, start: [0, 0], end: [1, 0], area_in2: 3, elastic_modulus_ksi: 29000}
springs:
  - {id: s1-x, node: [0, 0], axis: x, k_kip_per_in: 500}
  - {id: s1-y, node: [0, 0], axis: y, k_kip_per_in: 500}
  - {id: s2-y, node: [1, 0], axis: y, k_kip_per_in: 500}
load_cases:
  - name: synthetic
    evidence: "synthetic nodal forces"
    nodal_loads:
      - {node: [0, 1], x_kips: 0, y_kips: 1}
      - {node: [1, 1], x_kips: 0, y_kips: 1}
```

`grid: [i, j]` identifies the lower-left corner of a cell at `(i * H, j * H)`
feet, with non-negative whole-number indices and `H = mesh_size_ft`. Every
cell is listed exactly once; omit cells outside the diaphragm or inside an
opening. Bars span one horizontal or vertical mesh interval. Springs connect
mesh nodes to ground in the specified global `x` or `y` direction; more than
one spring may act at a node. Load cases list signed nodal forces in kips,
including any load factors already applied. Force components at repeated
nodes are added. Geometry, cell stiffness, bar properties, pier placement,
spring stiffness and nodal forces must be independently sourced and checked.

The output contains signed nodal displacements in inches, element-centre
unit shears in plf, bar axial forces and spring reactions in kips, and the
maximum linear-equation residual. Bar tension is positive for increasing
distance between its ends. Spring reactions oppose the spring displacement.
The solver rejects duplicate cells and identifiers, invalid nodes, unsupported
rigid-body motion, singular factorization and factorization pivots at or below
1e-12 of the largest pivot; this pivot screen is not a full condition-number
assessment. It accepts at most 20,000 cells. No design acceptance is implied.

The tests reproduce the published EOR-NDDC-A2-S01 Rev 2 §9.8 VE-1 example:
240 elements, 273 nodes, 185.2 plf maximum unit shear, 2.57 kip maximum
bar force and 0.1669 in maximum Y displacement, within the reported
precision. This validates that example only. For that example the caller
places piers at selected nearest grid nodes and supplies consistent nodal
forces; the kernel does not select tie-breaking for equidistant nodes.

The kernel itself does not extract geometry, select nearest nodes, create
loads, aggregate wall lines, extract required report stations, compare mesh
results or design deck, walls, connections, chords or collectors. The
separate helpers below cover selected geometry, wind-load and convergence
steps; they do not supply a complete five-file wind submission or establish
code compliance. A suitably qualified engineer must verify the model, load
path, results and applicability independently.

## Rectangular pure-shear roof model

`solve_roof_shear_model` is a separate partial linear model for rectangular
shear panels, axial bars and point springs. It is not the bilinear membrane
model above. Invoke with `input_path` and `output_path`; the output cannot
overwrite the input. This small example is synthetic:

```yaml
evidence: Cite the framing, panel, spring and load bases
nx: 1
ny: 1
dx_ft: 6
dy_ft: 30
regularization_k_kip_per_in: 0.00000001
element_formulation: constant_shear
panels:
  - grid: [0, 0]
    strip_g_prime_kip_per_in: [30, 30, 30, 30, 30]
bars:
  - {id: bottom, start: [0, 0], end: [1, 0], ea_kip: 221850}
  - {id: left, start: [0, 0], end: [0, 1], ea_kip: 87580}
springs:
  - {id: x1, node: [0, 0], axis: x, k_kip_per_in: 20}
  - {id: y1, node: [0, 0], axis: y, k_kip_per_in: 20}
  - {id: x2, node: [0, 1], axis: x, k_kip_per_in: 20}
# Optional, independently sourced rectangular opening bounds in feet:
# openings:
#   - {id: O1, bounds_ft: [1, 10, 4, 20], evidence: "Opening plan"}
# opening_tolerance_ft: 0.000001
load_cases:
  - name: synthetic-x
    evidence: Illustrative force and torsion, not project data
    direction: x
    distribution: area
    force_kip: 12
    eccentricity_ft: 3
    point_loads:
      - {id: equipment, position_ft: [2, 10], force_kip: 1, evidence: Illustrative only}
```

Coordinates are `(i * dx_ft, j * dy_ft)` in feet, starting at zero.
Explicitly list every panel and all grid-edge axial bars and point springs.
`element_formulation` defaults to `constant_shear`, using one constant shear
strain per panel. The optional `integrated_shear` uses 2-by-2 quadrature of
the bilinear shear strain only, with no membrane normal stiffness. It can
reduce zero-energy modes but is a different model, with nonuniform panel
shear; it does not reproduce a prescribed constant-shear panel method.
Panel strips have equal depth along y and act in series: their effective G′
is their harmonic mean. The model homogenizes those strips and does not
resolve their individual local shear fields. A zero strip makes the whole series panel inactive;
its shear is reported as null, not zero demand. This is not a detailed
opening model. Bar `ea_kip` is EA, spring stiffness and regularization are in
kip/in, and the optional simultaneous axial members on a grid edge must be
supplied explicitly or combined by the caller.

For framing inside disabled panels, optional `framing_nodes` introduce
independent nodes at sourced positions in feet, and `framing_bars` connect
them to each other or to grid nodes using axis-aligned axial members:

```yaml
framing_nodes:
  - {id: header-node, position_ft: [0, 15], evidence: "Opening framing plan"}
framing_bars:
  - id: joist-part
    start: {grid: [0, 0]}
    end: {framing_node: header-node}
    ea_kip: 87580
    evidence: "Joist stiffness and termination detail"
```

Both lists must be nonempty when used, all extra nodes must connect to a
framing bar, and an extra node cannot coincide with a grid node. These
independent nodes have no automatic connection to panel edges and therefore
are rejected if they touch an active panel. Existing grid bars must be split
or removed explicitly; the tool does not infer a frame or transfer forces
through an opening. Extra node displacements are reported separately.

When supplied, `openings` screens each rectangle for active shear panels with
positive-area overlap, bars crossing its interior, and springs inside it.
Boundary contact alone is not flagged; this geometric screen does not apply
the task's conservative deck-cell contact rule. `opening_tolerance_ft`,
default zero, treats intersections no wider than that value and bars or
springs within that distance of an edge as boundary contact; it must be small
relative to each opening. A crossing bar may represent
an intentionally designed spanning member, so conflicts require review rather
than automatic deletion. `opening_review.status` distinguishes conflicts,
no detected conflicts, and `not_checked` when bounds were omitted. The screen
does not check opening headers, connections, load transfer or input geometry.
The numerical `load_path_status` does not incorporate this opening review;
check both before interpreting a case.

For `area`, a positive resultant is distributed by nodal tributary area; for
`opposite_edges`, half is distributed on each edge perpendicular to the
force. Area loading defaults to `area_basis: whole_roof`. As a separate
sensitivity, `area_basis: active_panels` distributes the same total force
over only the nonzero-stiffness panels; an asymmetric active area shifts
the resultant and its inherent moment. This redistributes load and is not
proof that the project actually transfers missing-area loads that way.
Optional positive `point_loads` are **additional** forces in the same
direction; they are bilinearly distributed to the surrounding nodes. Their
locations create an inherent moment about the roof centre. The signed moment
`(distributed force + point forces) * eccentricity_ft` is applied as a
force couple on the two opposite transverse edges; positive is
counterclockwise. This is one particular couple distribution, not the only
possible local torsional load distribution. Inspect whether it matches the
project's required loading, and ensure the added forces are not already
included in the distributed force.

The report contains signed centre panel shear and maximum absolute panel
shear (plf). For integrated shear, the maximum is evaluated at all four
panel corners; for constant shear it equals the absolute centre value. It
also reports bar axial force, spring
reactions, nodal displacements, equilibrium residuals and the sum of
regularization reaction magnitudes divided by the applied resultant.
The 2% screen uses that conservative magnitude sum, not net cancellation.
Any directly loaded degree of freedom with no physical stiffness is also
listed and flagged for review, even when it carries less than 2% of the
overall force. This test does not identify every coupled mechanism.
Inspect its value and run regularization sensitivity checks; a low value
does not validate the geometry or load path. Constant-shear panels have
zero-energy modes, and regularization can conceal a mechanism. Integrated
shear does not eliminate every possible mechanism or model idealization.
Neither
equilibrium nor a small residual verifies physical applicability. The tool
does not derive input properties or cases, provide detailed opening framing,
evaluate capacities or classification, or establish compliance.

## Selected roof-member force review

`review_roof_member_forces` compares bar forces from a
`solve_roof_shear_model` JSON report against supplied member and splice
capacities. Invoke with `input_path` and `output_path`; the output cannot
overwrite the YAML input or model report. Example values are synthetic:

```yaml
evidence: Cite the selection and design basis
model_path: /filesystem/roof-model.json
groups:
  - id: selected-collector
    bar_ids: [bottom, top]
    force_mode: tension
    member_capacity_kip: 100
    splice_capacity_kip: 60
    capacity_evidence: Cite applicable member and splice capacities
    case_factors:
      - {case_name: synthetic-x, factor: 2, evidence: Cite the selected case factor}
```

List each selected case and its positive factor explicitly, including cases
whose factor is 1. Positive bar force is tension; `compression` compares
negative forces by magnitude, and `absolute` compares both signs. The caller
must choose capacities appropriate to the force direction, limit state,
connections, and design basis. For `absolute`, both capacities must be valid
for either sign; otherwise use separate tension and compression groups.
Selected bars and cases must exist; missing or duplicate selections are errors.

The report provides the maximum selected demand per case, its governing bars,
and separate member and splice arithmetic comparisons. If a selected case has
a load-path warning, unsupported loaded degrees of freedom, more than 2%
regularization reaction, or a reported opening conflict, the comparison is
inconclusive even if the arithmetic is below both limits. An opening status
of `not_checked` means opening geometry was not screened. A numerical
comparison is not model validation: independently check the source report,
opening geometry and framing, model stability and sensitivity, selected members,
load combinations, factors, capacities, and connections. This partial review
does not determine code compliance.

## Single-face roof snow drift

`calculate_roof_snow_drift` screens one explicitly selected face using the
DC-2 project's EOR-DC-RD-01 Rev 2 sections 5.3-5.5 method. Invoke with
`input_path` and `output_path`; the output cannot overwrite the input.
Example inputs are illustrative:

```yaml
obstruction_id: enclosure-west-face
evidence: Cite the issued geometry and project snow criteria
method: EOR-DC-RD-01 Rev 2 sections 5.3-5.5
face_type: windward
fetch_ft: 60
obstruction_height_ft: 12
ground_snow_psf: 63
flat_roof_snow_psf: 43.66
snow_density_pcf: 22.19
```

For `windward` use the roof fetch to the face; for `sheltered` use the
along-wind obstruction length; for `parapet` use the upwind roof dimension.
The fetch must be supplied and verified; values below 20 ft are evaluated at
20 ft. Windward and parapet drift heights use the specified 0.75 factor. The
result gives full-height or truncated triangular drift width, face surcharge
and balanced snow plus surcharge. A parapet follows its separate project rule;
for other obstructions with clear height at or below 2 ft, or for any
obstruction not above balanced snow, the result is `not_evaluated` with a
reason, not a zero-load design result.

The method and all values must be independently sourced and applicable.
This tool does not determine fetch from IFC, locate or clip bands, compare
all four wind directions, combine loads, screen roof zones or check capacity.
It is a partial calculation, not compliance or design approval.

## Rectangular roof snow-cell envelope

`screen_roof_snow` screens IFC roof cells against caller-supplied rectangular
obstructions and straight, full-span parapets, using the same explicitly
selected project method. Invoke with `input_path` and `output_path`; the output
cannot overwrite the input or IFC. Example:

```yaml
roof_cells:
  evidence: Cite the issued model, grid and opening requirement
  ifc_path: /filesystem/project/roof.ifc
  slab_global_id: REPLACE_WITH_SELECTED_SLAB_GLOBAL_ID
  origin_ft: [0, 0]
  cell_width_ft: 6
  cell_depth_ft: 6
  contact_tolerance_ft: 0.000001
method: EOR-DC-RD-01 Rev 2 sections 5.3-5.5
ground_snow_psf: 63
flat_roof_snow_psf: 43.66
snow_density_pcf: 22.19
obstructions:
  - id: enclosure
    evidence: Cite geometry and height
    group: S02
    bounds_ft: [60, 60, 180, 120]
    height_ft: 12
parapets:
  - id: north-parapet
    evidence: Cite inside face and height
    group: S03
    side: N
    inside_face_ft: 179.3333333333
    height_ft: 3.5
```

Coordinates, dimensions, and parapet inside-face coordinates are world feet.
`bounds_ft` is `[x0, y0, x1, y1]`; sides W/E/S/N correspond to -X/+X/-Y/+Y.
`group` labels a caller-selected scenario or category and is not validated
against the project. Either source list may be empty, but not both. The caller
must establish that supplied bounds represent rectangular faces and all
applicable sources; the IFC is used for the slab and openings, not to verify
obstructions. The tool rejects nonrectangular roof outlines beyond the supplied
geometric tolerance.

Each rectangular obstruction generates windward and sheltered calculations on
each face, using roof-edge fetch and obstruction length respectively. Each
parapet receives its full roof dimension as fetch and a drift directed inward.
The report includes clipped band bounds, individual calculations and face/wind
provenance. For each non-excluded cell it reports the highest triangular
surcharge anywhere in the closed cell, by group and overall; these are maxima,
not sums. Closed boundary contact may assign a peak to an adjacent cell.
Opening contact is conservatively excluded, as described below, and partial
perimeter cells remain review items. Unevaluated faces are explicitly listed;
their omission is not proof of zero load. A zero from evaluated bands is not a
verified design load.

Bands terminate at the supplied face ends, are clipped to the roof bounding
rectangle, and may overlap other objects. Openings and intervening obstructions
do not modify fetch. The screen does not verify IFC schema or source
completeness, make a zone layout, check deck or connections, perform load
combinations, or establish compliance. Independently review all geometry,
the adopted criteria and assumptions.

## NORDECK B-36 candidate screen

`review_roof_deck_zones` reads the final `Zones` sheet directly from an XLSX
or from a root-level XLSX inside the final ZIP. It screens every literal row
against the selected NORDECK/DC-2 gage, sidelap and boundary attachment rules:

```yaml
source_path: /filesystem/output/submission.zip
archive_member: deck_design.xlsx
method: EOR-DC-RD-01 Rev 2 and NORDECK B-36 2026
evidence: "Reviewed roof bounds and opening-edge zone assignments"
roof_bounds: {x0: 0, y0: 0, x1: 60, y1: 30}
opening_edge_zone_ids: [example-opening-zone]
```

Coordinates here are synthetic. Omit `archive_member` for a standalone XLSX.
Perimeter contact is determined from the supplied bounds; supply every zone
touching an opening edge explicitly, or `[]` only after confirming none does.
Bounds, opening assignments and method applicability are unverified. Unknown
zone IDs, invalid cells or formulas, conflicting zone configurations and
attachment problems are reported for review. The output cannot overwrite the
input or source. It does not infer openings or check zone coverage, overlaps,
loads, capacities, model physics or engineering compliance.

`screen_roof_deck` compares candidate 6 ft, three-span-continuous NORDECK B-36
panels at one location using EOR-DC-RD-01 Rev 2 and the 2026 NORDECK B-36
manual. Invoke with `input_path` and `output_path`; the output cannot overwrite
the input. Example:

```yaml
method: EOR-DC-RD-01 Rev 2 and NORDECK B-36 2026
evidence: Cite loads, their location, geometry and applicable source documents
snow_psf: 147.94              # balanced snow plus surcharge
roof_live_psf: 20
collateral_dead_psf: 10.5    # excludes deck self-weight
roofing_dead_psf: 4.5        # included in collateral dead; excludes suspended MEP
net_uplift_psf: 101.2        # pressure before 0.9 dead-load resistance
bearing_in: 1.5              # must be verified, not assumed as an actual detail
support_thickness_in: 0.125  # must be verified, not assumed as an actual detail
edge_or_opening: true
candidates:
  - id: example-18
    gage: 18
    support_fasteners: 9
    sidelap_type: SCREW-10
    sidelaps_per_span: 3
    # Optional: supply both fields from a matching candidate-specific model:
    # shear_demand_plf: 500
    # shear_evidence: Cite matching stiffness, load cases and analysis
```

The method embeds the cited manual's section properties, pull-over strengths,
end-reaction capacities and diaphragm buckling limits for gages 22, 20, 18
and 16. Support fastener counts are 4, 5, 7 or 9 per 36 in cover; sidelap
types are `SCREW-10` or `BP`, with 2–5 connectors per span. BP is rejected
on gages 18 and 16. Minimum bearing and support thickness are enforced.
The code reproduces catalogue sections 3.1, 3.3, 5.2–5.3 and 6.3 and criteria
sections 8–10. It applies the 36/7 and three-sidelap minimum when
`edge_or_opening` is true. Its uniform end reaction is 0.4 wL for three equal
uniformly loaded continuous spans. Snow or roof live load, whichever is
larger, is used for variable-load deflection; collateral dead plus deck
self-weight is included in the ASD total gravity load. For uplift, only
roofing and deck self-weight contribute to the 0.9 dead-load resistance.

Each comparison is a conditional screen, not an overall pass. The shear
capacity and stiffness are calculated, but shear demand remains
`not_evaluated` unless the caller supplies both a demand and evidence from a
model for that candidate. The tool does not generate that model or verify
its load cases. Equal uniform loads on all three spans are assumed; variable
and partial-span patterns, interior bearing, erection, concentrated loads,
pull-out, other connection details, diaphragm deflection and classification,
chords, collectors, load paths, and zoning are not checked. Validate source
applicability, the load distribution, bearing and support details independently.

## Roof-cell opening review

`review_roof_cells` screens a caller-selected flat IFC slab using a rectangular
grid. Invoke it with `input_path` and `output_path`; the output cannot overwrite
the input or IFC. Example:

```yaml
evidence: Cite the issued model, grid and opening requirement
ifc_path: /filesystem/project/roof.ifc
slab_global_id: REPLACE_WITH_SELECTED_SLAB_GLOBAL_ID
origin_ft: [0, 0]
cell_width_ft: 6
cell_depth_ft: 6
contact_tolerance_ft: 0.000001
```

Coordinates are world feet; the caller must verify the model's units and
coordinate system. Cells are indexed from the supplied grid origin, which
must be at or below and left of the slab bounding minimum. For each cell with
positive area inside the outer roof outline, the report lists bounds and:

- `opening_excluded`: the closed cell intersects or lies within the specified
  tolerance of any projected opening, including edge or corner contact.
- `perimeter_review`: the cell has no opening contact but extends outside the
  roof outline.
- `candidate`: the cell is fully within the outer outline and has no reported
  opening contact.

The tolerance is a caller-selected geometric tolerance, not a required
clearance. Treating boundary-only contact as excluded is deliberately
conservative and may exclude cells that a different boundary convention
would allow. `opening_contacts` lists zero-based indices into
`opening_outlines_ft`, intersection area and distance; it does not identify
the IFC opening entities. The tool uses the existing flat-slab tessellation
projection, not the old centre-point cell selection. It does not validate IFC
schema, establish the completeness or authority of openings, assess other
obstructions, place deck, check roof coverage, or verify engineering design.

## Flat IFC slab mesh

`mesh_ifc_diaphragm` reads this YAML and the identified IFC file, then writes
a partial JSON report:

```yaml
evidence: "Identify the issued IFC slab and the selected deck stiffness"
ifc_path: "/filesystem/project/model.ifc"
slab_global_id: "replace-with-the-selected-IfcSlab-GlobalId"
mesh_size_ft: 5
g_prime_kip_per_in: 30
```

The tool tessellates one explicitly selected horizontal IfcSlab in IFC world
coordinates, projects its horizontal faces to feet and selects cells whose
centres lie strictly inside the resulting polygon and outside its holes.
The grid origin is `(0, 0)`. It returns `cells` in the input format of
`solve_semirigid_diaphragm` and records the IFC SHA-256. It accepts a single
valid flat footprint with non-negative coordinates and at most 20,000
bounding-grid cells. Cells are an approximation of the boundary. The caller
must verify IFC units and placement, slab selection and opening geometry,
reconcile the point-cloud scan, and replace the single supplied stiffness
with independently selected per-zone values when necessary. It does not
create bars, springs or loads.

## Panel pier springs

`build_diaphragm_pier_springs` converts **caller-supplied** panel and opening
extents into candidate cantilever-pier springs for a saved
`mesh_ifc_diaphragm` JSON report. Example values are **synthetic**:

```yaml
evidence: "synthetic criteria and geometry"
mesh_path: "/filesystem/project/mesh.json"
deck_height_ft: 28
elastic_modulus_ksi: 4030
shear_modulus_ksi: 1612
min_leg_width_ft: 2
walls:
  - {id: S, axis: x, fixed_ft: 0, start_ft: 0, end_ft: 20, evidence: "synthetic wall"}
panels:
  - id: P1
    wall_id: S
    start_ft: 0
    end_ft: 20
    thickness_in: 8
    openings: [{start_ft: 5, end_ft: 10}]
    evidence: "synthetic panel and opening"
```

Coordinates are global feet along the wall axis; `fixed_ft` is the other
coordinate. Opening intervals are excluded as full-height strips regardless
of their actual height, matching the leg idealization only if the caller has
verified that interpretation for the applicable criteria. Supply all panel
and opening geometry, stiffness parameters, minimum width and evidence from
the governing documents. The tool does not read or reconcile those documents
or establish inventory completeness. Overlapping opening intervals and
overlapping panels on the same wall are rejected.

Each remaining interval is a leg. Those narrower than the supplied minimum
are reported as neglected; an interval exactly equal to the minimum is
included. Each included leg's bending-plus-shear cantilever stiffness is
calculated using the supplied deck height, concrete moduli and panel thickness.
The closest mesh node to the leg midpoint is selected over all mesh nodes,
with the spring acting along the wall axis. Stiffnesses of distinct legs at
the same node are retained as separate springs; the solver adds them.

An equidistant tie is reported with candidate nodes and `springs: null` for
the entire set. A caller may resolve it with, for example,
`node_choices: {"P1/leg-1": [0, 0]}`, after checking the project procedure.
Only nearest candidate nodes are accepted; unused choices are rejected.
When all legs are mapped, `springs` can be supplied to
`solve_semirigid_diaphragm`. The mesh report's SHA-256 is recorded.

This is not a panel design: it does not check panel shear, overturning,
tie-downs, embeds, drift, connections or foundations, nor does it establish
model adequacy or approval. Independently verify all inputs and node choices.

## Equipment wind forces

`calculate_equipment_wind` calculates component forces and moments for
explicitly supplied wind parameters and equipment geometry; invoke it with
`input_path` and `output_path`. The following values and load arrangement are
**synthetic**, not a project design:

```yaml
equipment_id: tower
evidence: synthetic equipment and wind basis
reference_point_ft: [0, 0, 0]
velocity:
  wind_speed_mph: 100
  kzt: 1
  kd: 1
  ground_elevation_ft: 0
  pressure_constant: 0.00256
  kz_coefficient: 1
  kz_reference_height_ft: 10
  kz_exponent: 1
  minimum_height_ft: 10
  elevation_coefficient: 0
  evidence: synthetic velocity-pressure parameters
cases:
  - id: wind-x
    evidence: synthetic simultaneous wind effects
    components:
      - id: lateral
        evidence: synthetic net coefficient and projected area
        height_ft: 10
        area_sqft: 10
        force_coefficient: 1
        gust_factor: 1
        direction: [1, 0, 0]
        application_point_ft: [0, 0, 10]
      - id: uplift
        evidence: synthetic net coefficient and projected area
        height_ft: 10
        area_sqft: 20
        force_coefficient: 0.5
        gust_factor: 1
        direction: [0, 0, 1]
        application_point_ft: [2, 0, 0]
```

For each component, the tool uses the existing wind helper's supplied
power-law velocity-pressure formulation:
`Kz = kz_coefficient * (max(height_ft, minimum_height_ft) / kz_reference_height_ft) ** kz_exponent`,
`Ke = exp(-elevation_coefficient * ground_elevation_ft)`, and
`q = pressure_constant * Kz * kzt * kd * Ke * wind_speed_mph ** 2`.
It then calculates `q * gust_factor * force_coefficient * area_sqft` in lb.
Force coefficients must be nonnegative; use a unit direction vector to specify
sign. The application and reference points use one right-handed Cartesian
coordinate system in feet; the reported moment is `(application - reference)
cross force` in lb-ft. Component height is the velocity-pressure evaluation
height above ground, not necessarily its application-point coordinate.
Reported vectors are sums within each case; separate cases are not summed.
`case_summary` reports signed minimum and maximum force and moment components,
plus the largest horizontal force magnitude and horizontal moment magnitude
(`sqrt(x² + y²)`), each with its originating case IDs. The horizontal moment
is about the supplied reference point and assumes the z-axis is vertical.
Exactly tied values list all tied cases in input order. Component extrema can
come from different cases and must **not** be combined into a simultaneous
vector. Use the complete originating case for interaction and connection
checks. The summary considers only supplied cases; it cannot establish that
all required directions or load conditions have been considered. No
load-combination factor is applied.

Select and verify the wind speed, code edition, risk category, exposure,
topography, directionality, elevation, heights, force coefficients, gust
factors, areas, application points and applicable minimum loads from the
governing criteria and actual project data. The [ASCE Hazard Tool](https://ascehazardtool.org/)
is a possible source for mapped hazards, not a substitute for project-specific
design inputs. P100 references ASCE 7, but this tool does not determine which
provisions or edition apply. Net coefficients must represent the intended
simultaneous forces without double-counting pressure or gust factors.
The tower submittal's plan dimensions and weight alone do not establish its
projected wind areas or force coefficients.

The calculator does not validate code applicability, generate wind-direction
cases, handle shielding or dynamic response, determine anchor forces, apply
load combinations, or check beam, connection or structural capacities.
Its results are partial calculations, not a structural design or approval.

## Wind patch and nodal loads

`generate_wind_nodal_loads` reads an explicit YAML model and a UTF-8 CSV with
columns `patch_id,azimuth_deg,cp`, and writes a partial JSON report. Example
values below are **synthetic**, not project criteria:

```yaml
evidence: "synthetic input"
coefficient_path: "/filesystem/project/cp.csv"
velocity:
  wind_speed_mph: 1
  kzt: 1
  kd: 1
  ground_elevation_ft: 0
  mean_roof_height_ft: 20
  pressure_constant: 1
  kz_coefficient: 1
  kz_reference_height_ft: 100
  kz_exponent: 1
  minimum_height_ft: 100
  elevation_coefficient: 0
  evidence: "synthetic velocity pressure basis"
deck_height_ft: 20
bands:
  - {id: B1, bottom_ft: 0, top_ft: 10}
  - {id: B2, bottom_ft: 10, top_ft: 20}
walls:
  - {id: S, axis: x, fixed_ft: 0, start_ft: 0, end_ft: 10, inward_sign: 1, evidence: "synthetic wall"}
panels:
  - {id: S1, wall_id: S, start_ft: 0, end_ft: 10, top_ft: 30, evidence: "synthetic panel"}
cases:
  - name: W
    azimuth_deg: 0
    wind_factor: 0.6
    case_factor: 0.75
    evidence: "synthetic case and factors"
    torsion:
      wind_axis: y
      eccentricity_fraction: 0.15
      perpendicular_width_ft: 10
      evidence: "synthetic torsion basis"
mesh:
  mesh_size_ft: 5
  cells: [[0, 0], [1, 0]]
```

For this example the CSV needs `S1-B1`, `S1-B2` and `S1-P` rows at azimuth 0.
Supply all project values and evidence from the governing documents. Wall
bands must cover zero through the roof deck without gaps. A panel spans its
declared wall coordinates; panels on one wall must not overlap. The `axis`
is the direction *along* the wall, and `inward_sign` is +1 or -1 on the
perpendicular global axis. The mesh can contain grid pairs as above or the
`cells` returned by `mesh_ifc_diaphragm`. Every declared panel must be
covered by aligned mesh boundary edges.

The tool uses the supplied power-law `Kz`, exponential ground-elevation
factor and velocity-pressure constants. It applies the roof-height pressure
to wall bands, pressure at each panel top to the parapet, and `z / deck`
lever action to the roof reaction. It multiplies **both** `wind_factor` and
`case_factor` once, and integrates the resulting panel line loads against
linear nodal shape functions. Both factors must therefore be entered on the
basis intended for the analysis; don't apply them a second time. Positive
coefficients act inward; negative coefficients act outward.

Optional `torsion` uses the factored resultant component on `wind_axis` and
computes `eccentricity_fraction * perpendicular_width_ft * abs(resultant)`.
It distributes that signed moment by cell-derived nodal tributary areas and
radius about the mesh area centroid. Omitting `torsion` adds no torsional
load. Each report case's `nodal_loads` can be passed directly to
`solve_semirigid_diaphragm`; copy the case name and evidence separately.
The report includes the CSV hash and individual patch reactions. Missing
coefficients, overlapping panels or unsupported mesh boundaries are errors.

Only listed panels are included; the helper does not establish that the panel
inventory, facade pressures, wind parameters or torsional cases are complete
or applicable. It doesn't model internal pressure, out-of-plane wall design,
panel connections or structural adequacy. A partial result is not approval.

## Repeatable mesh study

`run_diaphragm_mesh_study` reruns two to five explicitly supplied solver
models and compares one selected spring-group reaction. It reads a YAML
configuration such as:

```yaml
evidence: "Identify the design, source documents and model versions"
levels:
  - {id: L2, model_path: "/filesystem/project/model-L2.json"}
  - {id: L3, model_path: "/filesystem/project/model-L3.json"}
comparison:
  evidence: "Identify the applicable comparison criterion"
  coarse_level: L2
  fine_level: L3
  case_name: W01
  spring_ids: [pier-1, pier-2]
  relative_limit: 0.05
  reference_mesh: fine
```

Each model uses the `solve_semirigid_diaphragm` input schema. JSON or YAML
models must have the same case names; the selected spring IDs and axis must
be present and consistent, and the coarse mesh size must exceed the fine
mesh size. The output contains each full analysis report, a SHA-256 hash of
each input model, and the selected comparison. Zero reference reaction is
inconclusive. Identical names and IDs do **not** prove that the models
represent the same design, load basis or support geometry. Independently
verify their sources and applicability; this tool does not generate a
design or package, check all quantities, or establish safety.

## Selected reaction convergence

`compare_diaphragm_mesh_reactions` reads two saved semi-rigid reports using:

```yaml
evidence: "Identify the comparable mesh studies and criterion"
coarse_path: "/filesystem/project/L2.json"
fine_path: "/filesystem/project/L3.json"
case_name: W01
spring_ids: [pier-1, pier-2]
relative_limit: 0.05
reference_mesh: fine
```

The named spring IDs must be present in both reports and act along the same
axis. The helper sums their **signed** reactions at each level, divides the
absolute difference by the absolute reaction of the explicitly selected
`reference_mesh` (`coarse` or `fine`), and compares it with the supplied
limit. A zero denominator is inconclusive. The caller must verify that the
two reports represent the same physical design, loads, support identities
and sign convention, and that the denominator and limit match the applicable
criteria. The comparison covers only the selected reaction, not convergence
of all quantities or overall design adequacy.

Select the convergence quantity prescribed by the project criteria, not a
different reported output. Reconcile the selected reaction against other
schedules for the same case, wall and mesh level; also check every required
scenario, wall and station combination in the final workbook.

## Selected schedule values

`summarize_diaphragm_results` extracts selected values from a saved
semi-rigid report:

```yaml
evidence: "Identify the model, wall geometry and item mappings"
report_path: "/filesystem/project/L2.json"
station_fractions: [0.25, 0.5, 0.75]
walls:
  - id: S
    axis: x
    fixed_ft: 0
    start_ft: 0
    end_ft: 100
    spring_ids: [S01-leg-1, S02-leg-1]
    evidence: "Identify wall extent and every participating pier"
bar_groups:
  - id: chord-S
    bar_ids: [chord-S-1, chord-S-2]
    evidence: "Identify all bars on this chord line"
```

For each load case it sums the declared wall springs and reports the
reaction magnitude, finds adjacent cell centres nearest each declared
station, and reports the maximum absolute bar force in each group. A station
with equally near cells whose shear magnitudes differ is **inconclusive**
and lists the candidates; it does not invent a tie-breaking rule. The wall
axis is both the direction along the wall and the spring axis. All named
springs and bars must be present in the report. An empty `bar_groups` list
is allowed when bar results are not requested.

If the applicable station policy has been independently established, individual
ambiguous ties can be resolved explicitly:

```yaml
station_cell_choices:
  - case: W01
    line: S
    station_frac: 0.5
    grid: [10, 0]
    evidence: "Identify the reviewed station policy and selection"
```

Each choice must match a case, wall and requested station with differing tied
values, and its grid must be one of the nearest candidates. Duplicate,
noncandidate and unused choices are rejected. The result retains all candidate
values and labels the selection `user_selected_unverified`; a choice does not
prove that the station policy is correct. Without a choice, an ambiguous value
remains null and inconclusive.

When a reviewed selection applies across cases, `station_cell_policies`
accepts the same fields except `case` and applies the selected grid to every
ambiguous case for that wall and station. The grid must be a nearest candidate
in every affected case. An overlapping case-specific choice, duplicate policy,
or policy that resolves no ambiguity is an error. The tool does not invent or
approve a policy.

`create_diaphragm_review_workbook` accepts the same input and analysis report
and writes a partial XLSX containing wall reactions, station shears, candidate
cells, chord forces and a review sheet with the report hash and limitations.
The workbook counts unresolved stations and reports the range and spread of
candidate magnitudes to help prioritize review; spread is not an acceptance
check. Unresolved station values remain blank with an explicit status. This review
workbook is **not** the project's completed schedule or a substitute for its
required template. Neither tool calculates wall line loads, drift, capacity,
cost or drawings, or verifies mappings, station policy or the original model.
Review all values and unresolved ties before using them.

### Wall-load and relative-drift review

`review_diaphragm_response` and `create_diaphragm_response_workbook` accept
`input_path` and `output_path` and add partial case-wise wall line loads and
support-relative drift to the preceding extraction. This illustrative schema
does not describe a real project:

```yaml
evidence: "Identify the candidate and source mappings"
model_path: /filesystem/project/model.json
wind_report_path: /filesystem/project/wind.json
case_basis: ASD
case_basis_evidence: "Cite the applicable load basis and factors"
expected_cases: [W01, W02]
expected_cases_evidence: "Cite the required case inventory"
extraction:
  evidence: "Identify the model and wall and bar mappings"
  report_path: /filesystem/project/analysis.json
  station_fractions: [0.25, 0.5, 0.75]
  walls:
    - id: S
      axis: x
      fixed_ft: 0
      start_ft: 0
      end_ft: 100
      spring_ids: [S01-leg-1, S02-leg-1]
      evidence: "Identify the wall and participating springs"
  bar_groups: []
wall_panels:
  - line: S
    evidence: "Identify the source of the wall and panel mapping"
    panels:
      - {id: S01, start_ft: 0, end_ft: 50, evidence: "Panel geometry source"}
      - {id: S02, start_ft: 50, end_ft: 100, evidence: "Panel geometry source"}
```

The analysis, model and wind JSON files are, respectively, saved output from
`solve_semirigid_diaphragm`, its input model, and saved output from
`calculate_wind_nodal_loads`. Use the same extraction schema and optional
station choices described above. All model springs must be assigned exactly
once to extraction walls, and supplied panels must cover each wall without
gaps or overlaps. The declared cases must match all three sources. The tool
checks mesh sizes, cell and bar inventories, case-wise model and wind nodal
loads, analysis nodes, spring identities, and reactions against spring
stiffness and displacement.
It checks panel patch sums against panel line load times supplied panel length.

For each wall and case, signed roof patch forces are summed, divided by wall
length, and reported as a magnitude. Forces already include the wind and case
factors: do not apply them again. For each axis, drift is the maximum absolute
nodal displacement relative to the stiffness-weighted mean displacement of
same-axis springs. Units are pounds, feet and inches as labeled. The workbook
retains unresolved station cells and records the three source hashes.

These are consistency checks, not independent validation: matching reports
cannot establish source authenticity, correct geometry, complete case or
panel inventories, load basis, model correctness or code compliance. The
workbook is not the project's required finished package, and does not check
capacity, welds, drawings or cost.
