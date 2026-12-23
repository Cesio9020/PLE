# Mechanical engineering

Tower simulation and cost tools are in `cooling_towers/`; the EIR chiller
point calculator is in `hvac/`. Federal present-value factor utilities are
shared in `../common/economics/`. The retained EnergyPlus license covers the
relevant reference-based modules in both mechanical subfolders.

# MEP route screening

`review_mep_routes` screens caller-transcribed, axis-aligned route centerlines
in millimetres. It takes `input_path` (YAML) and `output_path` (JSON); the
paths must differ. This is a synthetic example, not a coordinated design:

```yaml
evidence: reviewed plan, section and chosen route geometry
connection_tolerance_mm: 0
overlap_tolerance_mm: 2
row_reach_mm: 2500
minimum_row_fraction: 0.8
finished_floor_mm: 0
clear_height_mm: 2600
rows:
  - id: row-a
    start_mm: [0, 0]
    end_mm: [10000, 0]
    evidence: equipment plan and schedule
obstacles:
  - id: column
    min_mm: [5000, 1000, 0]
    max_mm: [5400, 1400, 3050]
    evidence: structural plan and section
services:
  - id: tray
    entry_mm: [0, 1000, 2900]
    evidence: entry and route plan
    drawing_entry:
      point_mm: [0, 1000]
      tolerance_mm: 100
      evidence: drawing sheet, revision, marked entry and coordinate basis
    segments:
      - id: main
        start_mm: [0, 1000, 2900]
        end_mm: [10000, 1000, 2900]
        half_extents_mm: [0, 150, 50]
```

Provide every service, route segment, row and obstacle needed for the
intended review; the tool cannot infer omitted geometry. Each row is a
nonzero horizontal or vertical plan line. Each segment is a nonzero 3D
axis-aligned line. `half_extents_mm` supplies the positive transverse
half-widths of its bounding box, and must be zero along its length. Include
pipe insulation, real cross-sectional sizes and all relevant clearances in
the supplied geometry. Straight segments terminate at the supplied endpoints;
end-cap shapes and fitting geometry are not modeled.

The tool connects same-service segments whose 3D **centerlines** are within
the supplied Euclidean connection tolerance, starting at the service entry.
It lists connected and disconnected segments. A tolerance can bridge a
physical gap, so this is not proof of an actual fitting or joint. Row
coverage uses the union of plan locations within `row_reach_mm` Euclidean
distance of the centerline projections, including around their ends. It
reports coverage from all segments and separately from the entry-connected
network; the supplied fraction is checked against the latter. This is a
geometric screen, not proof of the task's service-coverage rule: elevation,
obstacles, drops and actual service are not considered.

Candidate overlaps are found by comparing segment bounding boxes with
supplied obstacle boxes and boxes of other services. An overlap is reported
only when it exceeds `overlap_tolerance_mm` on **all three axes**. Boxes may
overlap when actual solids do not; empty results do not prove a clash-free
model. Same-service overlaps are intentionally excluded. Candidate counts
cover all pairs, but each returned list is capped at 10,000 and
`candidates_truncated` flags truncation.

The band lengths split each segment **centerline** below finished floor,
between floor and the supplied clear height, and at or above that height;
vertical segments are divided at the boundaries. They are sums of supplied
segment lengths, so duplicate routes count twice. They do not measure actual
occupied volume or establish headroom.

An optional `drawing_entry` compares a separately transcribed source point
against the supplied `entry_mm` and route centerlines. Supply a 2D plan point
when elevation is not established, or a 3D point when it is, plus a tolerance
and evidence. The report gives distances to the supplied entry, nearest
centerline and nearest endpoint. A 2D match ignores elevation; a centerline
can pass a point without terminating there. Transcribe the route from the
final model separately, and verify drawing interpretation, coordinate
transforms, actual entry geometry and source applicability. The tool does not
read the drawing or IFC, and an omitted source point is reported as null.

### IFC route candidates and drawing registration

The same `review_mep_routes` tool also accepts an IFC-mode YAML input:

```yaml
ifc_path: /filesystem/output/model.ifc
ifc_class: IfcCableCarrierSegment
evidence: selected cable-tray model and service identification
connection_tolerance_mm: 1
drawing_entry:
  point: [5, 5]
  evidence: M-101 revision A, entry callout and coordinate basis
  tolerance_mm: 10
  max_control_residual_mm: 1
  controls:
    - {drawing_point: [0, 0], model_point_mm: [-5, 55], evidence: grid A1}
    - {drawing_point: [1000, 0], model_point_mm: [-5, -945], evidence: grid A2}
    - {drawing_point: [0, 1000], model_point_mm: [995, 55], evidence: grid B1}
```

This example is synthetic; tolerances and control-point correspondences must
come from the actual review. Instead of `ifc_class`, provide `product_ids` to
select specific IFC GlobalIds. `object_type` optionally filters a class; select
one service, because the tool does not verify system assignments. The IFC
must declare its length unit. The tool reads up to 300 selected
`IfcFlowSegment` products and 500 resulting line segments. It transforms
explicit 3D `IfcPolyline` Axis representations through local placements, or
infers a candidate axis from the longest dimension of a single rectangular
extrusion or along a single solid or hollow circular extrusion longer than its diameter.
Hollow profiles require a positive wall thickness smaller than the outer radius;
their bounds use the outer radius and do not include separate insulation.
These are heuristics, not modeled flow axes. Unsupported extrusion directions remain unverified. Ambiguous
dimensions, unsupported representations and unsupported placements are listed
instead of guessed.

The report contains separate 3D proximity graphs for axes and for
world-aligned bounding boxes of supported rectangular and circular bodies. Bounding boxes
can flag touching bodies whose centerlines do not meet, but can include empty
space, particularly after rotation. Neither graph proves a physical joint or
system connectivity; absent candidates do not prove disconnection. Bounding
boxes are unavailable for Axis-only polylines. Unsupported products, fittings,
ports, terminals and omitted elements are not traced. Candidate pair lists
are limited to 2,000, with total counts and truncation flags. Run
`review_ifc_schema` separately; this route screen does not validate IFC schema.

For a caller-established vertical interval, optionally add:

```yaml
vertical_envelope:
  lower_z_mm: -600
  upper_z_mm: -55
  tolerance_mm: 0
  evidence: reviewed section and model elevation datum
```

The report compares each selected product's available world-aligned body
bounds with that interval. Products with explicit Axis representations
(even if they also have a Body) and unsupported products are inconclusive.
The interval, datum, selection, insulation and
other constraints require independent verification; this is not a general
plenum, clash or compliance check.

Optionally add the following to IFC-mode input to check the **whole** supplied
row line against the union of selected route-axis projections:

```yaml
row_coverage:
  reach_mm: 2500
  minimum_fraction: 0.8
  rows:
    - {id: A, start_mm: [0, 0], end_mm: [10000, 0], evidence: reviewed plan and schedule}
```

Rows must be nonzero axis-aligned plan lines in model-world millimetres. The
analytical 2D screen reports the covered fraction of each full line, not point
samples. Non-orthogonal plan axes and unsupported products are listed and
make the threshold result inconclusive. The `extracted_axes` result includes
all selected supported axes, including disconnected axes. If `port_topology`
supplies an entry and gap limit, `gap_screened_axes` includes only products
whose ports are all reachable under the supplied internal-path assertions.
This is not proof of physical connections or actual service. These checks do
not verify row extents, source interpretation, elevations, obstructions, IFC
completeness or code compliance.

The optional entry uses at least three non-collinear caller-transcribed
control-point pairs to fit a 2D affine drawing-to-model transform. Drawing
points must share one coordinate basis; model points are in IFC world
millimetres. Control residuals must meet the caller's supplied limit.
Three points can fit exactly without independently validating the
registration. For a known elevation, supply both `model_elevation_mm` and
`elevation_evidence`; otherwise entry matching is explicitly 2D and ignores
height. The report separately lists entry proximity to axes and body bounds
and their candidate reachable segments. A route passing near an entry is not
proof that it terminates or connects there. Drawing interpretation, source
revision, controls, tolerances, coordinate basis and service identity remain
unverified; inspect the drawing and final model independently. Use the
existing drawing-observation tool to record image hashes and observations.
The output path must not normalize to the YAML or IFC path; aliases are not
detected. IFC transfer is subject to the task bridge's 10 MB read limit.

### Source-linked drawing entry workflow

The vision-capable agent can use `view_image` to inspect the full image and
detailed crops, then record observations in the YAML format in
[Drawing observation review](../common/README.md#drawing-observation-review).
Use the returned source SHA-256, original-image pixel boxes and sheet/revision
identities. Record relevant dimensions, grid markers, entry symbols, notes and
conflicting views; use `missing` or `unreadable` instead of guessing. For
observations that should be compared, use the same entity, property and
location identifiers. The agent's readings are unverified.

For IFC mode, replace `drawing_entry` with `drawing_observations` to link a
draft entry and control points to those records. The following **synthetic**
excerpt assumes `observations.yaml` contains observations named `entry`,
`grid-a`, `grid-b`, and `grid-c` on the same image:

```yaml
ifc_path: /filesystem/output/model.ifc
ifc_class: IfcCableCarrierSegment
evidence: selected cable-tray model and service identification
connection_tolerance_mm: 1
drawing_observations:
  path: /filesystem/observations.yaml
  tolerance_mm: 10
  max_control_residual_mm: 1
  allow_reflection: false
  entry:
    observation_id: entry
    point_px: [10, 10]
    drawing_point_mm: [0, 50]
    coordinate_evidence: dimension chain to entry on plan
  controls:
    - observation_id: grid-a
      point_px: [20, 20]
      drawing_point_mm: [0, 0]
      coordinate_evidence: dimensioned drawing grid A
      model_point_mm: [0, 0]
      model_evidence: IFC grid A coordinate
    - observation_id: grid-b
      point_px: [100, 20]
      drawing_point_mm: [1000, 0]
      coordinate_evidence: dimensioned drawing grid B
      model_point_mm: [1000, 0]
      model_evidence: IFC grid B coordinate
    - observation_id: grid-c
      point_px: [20, 100]
      drawing_point_mm: [0, 1000]
      coordinate_evidence: dimensioned drawing grid C
      model_point_mm: [0, 1000]
      model_evidence: IFC grid C coordinate
```

`point_px` identifies the observed marker and must lie within its original
image box; it is **not** used to measure drawing distances. Derive
`drawing_point_mm` independently from cited dimensions and a stated coordinate
basis, not from pixel scaling; respect drawing instructions such as “do not
scale.” Supply model control coordinates and evidence separately, and choose
tolerances from the review basis rather than treating this example's values as
requirements. Entry and controls must use the same image, with at least three
non-collinear dimensioned controls. Registration is a rigid 2D fit in
millimetres; it does not silently scale or shear coordinates. Set
`allow_reflection` only if a reflected coordinate basis is justified.

Optionally add `elevation: {observation_id, model_elevation_mm,
model_evidence}` referring to an observed elevation and a documented
conversion to the model datum. Otherwise the report flags missing elevation
and uses only 2D. Unreadable observations, missing points, conflicting
matched observations and failed registration are reported; when plan
evidence is incomplete or conflicting, no entry comparison is made. Use
`null` for unknown points or evidence, and resolve the flagged issues
instead of filling them by assumption. The tool reads and hashes the
observation YAML and checks image hashes and marker bounds; these checks do
not verify what the drawing says, the dimension chain, the model datum or
the chosen tolerances. Up to 10 source images and 30 MB combined are accepted.
Output-path protection includes the observation YAML and source images, but
does not detect filesystem aliases.

Instead of supplying a `model_point_mm` in a drawing control, the control can
reference an intersection in the IFC:

```yaml
    - observation_id: grid-a
      point_px: [20, 20]
      drawing_point_mm: [0, 0]
      coordinate_evidence: dimensioned drawing grid A-1
      ifc_grid: {grid_id: IFC_GRID_GLOBAL_ID, u_axis: A, v_axis: "1"}
      model_evidence: drawing grid A-1 corresponds to the selected IFC grid
```

The grid ID and tags are exact, caller-selected identifiers. The tool resolves
the intersection only when both axes are uniquely named two-point 2D
`IfcPolyline` curves on a horizontal `IfcLocalPlacement`, and intersect
within their represented extents. It uses IFC length units and placement
coordinates. Missing, duplicate, curved, parallel or unsupported axes block
the entry comparison; they are not extrapolated. A grid intersection in the
IFC does not establish that the agent matched it to the correct drawing grid,
that the drawing point was derived correctly, or that the IFC itself is
correct.

### Explicit IFC port topology

Add `port_topology: {}` to IFC-mode input to inventory ports on the selected
route segments. To include selected fittings, terminals or other distribution
elements and trace a particular model path, supply their IFC GlobalIds and
explicit internal-path evidence:

```yaml
port_topology:
  additional_product_ids: [IFC_FITTING_GLOBAL_ID, IFC_TERMINAL_GLOBAL_ID]
  entry_port_id: IFC_ENTRY_PORT_GLOBAL_ID
  target_port_ids: [IFC_TERMINAL_PORT_GLOBAL_ID]
  max_port_gap_mm: 2
  internal_connections:
    - port_ids: [IFC_PORT_A_GLOBAL_ID, IFC_PORT_B_GLOBAL_ID]
      evidence: reviewed connection inside the selected component
```

Each internal pair must belong to one unambiguously owned selected element.
The tool **never assumes** that every port on an element connects internally;
include only pairs supported by reviewed evidence, including pairs on ordinary
segments when needed for a path. Explicit `IfcRelConnectsPorts` relationships
are read in either direction and reciprocal records are grouped. Ports and
relationships at the selection boundary are reported. Missing ports,
ambiguous ownership, multiple peers, inconsistent realizing elements and
unselected realizing elements are flagged; ambiguous edges are not traversed.
Port coordinates use IFC local placements and units. When
`max_port_gap_mm` is supplied, a separate path screen requires every
**external** traversed port pair to have positions within that tolerance;
internal pairs remain caller assertions. Without a threshold or positions,
external gaps are unverified. A path is limited to selected products and
does not check flow direction or trace other IFC connection relationship
types. Failure to find a path is not proof of a real
disconnection, and an IFC relationship or small gap is not proof of a real
joint, engineering adequacy or drawing compliance. Validate IFC schema
separately. The screen accepts at most 300 selected and additional elements,
2,000 selected ports, 2,000 internal assertions, 10,000 relevant port pairs
and 50,000 total port/nesting relationships.

For selected modeled port pairs, an optional `contact_review` can additionally
measure local projected overlap of tessellated faces:

```yaml
port_topology:
  additional_product_ids: [IFC_FITTING_GLOBAL_ID]
  contact_review:
    plane_tolerance_mm: 0.1
    max_port_gap_mm: 0.1
    joints:
      - port_ids: [IFC_PIPE_PORT_GLOBAL_ID, IFC_FITTING_PORT_GLOBAL_ID]
        plane_axis: x
        window_radius_mm: 100
        minimum_area_mm2: 10000
        evidence: reviewed joint axis and assumed screening threshold
```

The example values are illustrative, not acceptance criteria. For each
selected relationship, the tool intersects mesh triangles lying within the
supplied tolerance of the port-centered, axis-aligned plane, clipped to a
square window. It reports the projected intersection area; unresolved port
ownership, excessive gap or unavailable geometry gives an inconclusive result.
Up to 100 selected joints and 20,000 triangles per product are supported.
Oblique joints are not assessed. The test does not prove actual contact,
continuity of hollow pipe, pressure rating, sealing or constructibility; a
threshold pass is only a geometry candidate and does not change path status.

When both a drawing entry and an entry port are supplied, the report also
compares their positions using the drawing-entry tolerance. A plan-only
observation checks only two coordinates; missing evidence or a missing port
placement is unverified. Even a match is only a candidate, not confirmation
that the selected port or drawing interpretation is correct.

For selected flow segments, `port_axis_review` can additionally compare
their modeled port positions to the two endpoints of the extracted axis:

```yaml
port_axis_review:
  tolerance_mm: 2
  evidence: reviewed segment geometry and port placement tolerance
```

This requires `port_topology`. Each selected product reports endpoint-to-port
candidates, each port's distance to the axis and endpoints, and an
`aligned_candidates`, `review_required` or `inconclusive` status. Both axis
endpoints must have exactly one distinct matching port and every owned port
must match exactly one endpoint for `aligned_candidates`. Missing placements,
ambiguous ownership and closed or very short axes are inconclusive; missing,
duplicate, off-axis and midspan ports require review. The report includes
unsupported selected products rather than treating them as aligned.
Midspan taps or intentionally unported segments may be valid but must be
reviewed separately. Inferred axes are not necessarily actual flow axes;
alignment does not establish a physical connection, contact, flow direction,
operating suitability or compliance.

Optional `coordination` checks can be added to the same input:

```yaml
coordination:
  headroom_services: [tray, bus, chw]
  crah:
    service: chw
    max_plan_distance_mm: 2500
    units:
      - {id: crah-1, point_mm: [1000, 1000], evidence: equipment plan}
  separation:
    first_service: tray
    second_service: bus
    minimum_mm: 300
    evidence: applicable separation rule
  pdus:
    service: chw
    dedicated_height_mm: 1800
    units:
      - id: pdu-1
        min_mm: [1000, 1000, 0]
        max_mm: [1762, 1813, 1959]
        evidence: plan and schedule
  sprinklers:
    services: [tray, bus, chw]
    clearance_mm: 460
    heads:
      - {id: head-1, point_mm: [3000, 1000, 3025], evidence: plan and section}
```

These illustrative service IDs must exist in the full input. `crah` measures
2D Euclidean distance from each supplied point to the nearest
entry-connected centerline projection. With no connected network, distance
is null. `separation` reports the smallest maximum axis gap between
different-service bounding boxes and counts pairs below the supplied
minimum; it is not Euclidean clearance. `pdus` checks positive-volume
bounding-box overlap with the zone directly above each supplied footprint.
`sprinklers` reports the worst vertical distance between a supplied
deflector point and a route box top directly below it; no projection match
returns null, not a passing result. It does not evaluate nearby obstructions,
head coverage or the NFPA obstruction rules. `headroom_services` flags boxes
intersecting the open elevation band from finished floor to minimum clear
height, even where an intentional penetration might exist.

These optional checks are conservative geometric screens of supplied
approximations, not verified clearances or proof of service. The tool does
not generate or inspect IFC, verify model coordinates, source accuracy or
inventory, or establish code compliance. Use `check_ifc_geometry_candidates`
for separate IFC screening; enable its `solid_intersections: true` option on a
reviewed selection containing routes and relevant obstacles, and inspect every
geometry-engine hit. Zero hits on a partial selection do not prove a
clash-free model. Independently review solid geometry and the project-specific
modelling contract.

# CFD solver, configuration, mesh and runtime review

These are partial reviews, not evidence that a CFD case is converged,
verified, validated or approved. Each harness tool takes `input_path` (YAML)
and `output_path` (JSON); the output must not overwrite the input or an
associated source file. Examples are synthetic. Supply and independently
review the applicable project rules, sources and units.

`analyze_cfd_log` reads and hashes a UTF-8 OpenFOAM-style log. It summarizes
printed initial residuals for selected fields after the supplied window
start, retains first/last samples and the last printed `ClockTime`, and
compares an optional **caller-supplied** observed period to a supplied
plume correlation, `f = coefficient / sqrt(diameter_m)`:

```yaml
log_path: /work/log.solve
fields: [Ux, p]
window_start: 400
time_basis: iteration
diameter_m: 3
frequency_coefficient: 1.5
correlation_source: project modeling standard
observed_period_s: 1.15
period_source: identified monitor record
```

`time_basis` must be `iteration` or `physical_s` and explicitly describes the
log's `Time` labels. `window_start` uses that basis. The coefficient is in
Hz sqrt(m); the output includes predicted frequency in Hz, period in seconds,
and signed observed-period difference as a percentage of predicted period.
Omitted or null window, diameter, or coefficient values appear in
`missing_inputs`; the clock and independent residual or period results
remain available. Without a window the residual summaries are not evaluated.
If an observed period is supplied, its `period_source` is required. An
explicitly incomplete observed-period entry is flagged without inventing a
value or a comparison. The
tool does not extract a period from sparse residual samples, interpret
pseudo-time as physical seconds, or prove a plateau, convergence or its
cause. It reports missing selected fields rather than assuming success.
Residuals are as printed, including repeated solves; elided log intervals,
restarts and the representativeness of the last clock value require review.

`review_cfd_configuration` compares selected scalar entries in a UTF-8,
OpenFOAM-style dictionary against explicit rules:

```yaml
dictionary_path: /work/system/controlDict
rules:
  - {key: application, operator: equals, expected: fireFoam, source: project standard}
  - {key: adjustTimeStep, operator: equals, expected: 'yes', source: project standard}
  - {key: maxCo, operator: at_most, expected: 0.9, source: project standard}
  - {key: maxDeltaT, operator: at_most, expected: 0.01, source: reference case}
```

`equals` compares exact strings; quote YAML values such as `'yes'` and
numeric strings. `at_most` and `at_least` compare finite numeric scalars
against nonnegative numeric limits. Missing entries and nonnumeric values
are reported separately. A rule with an omitted or null operator or expected
value is flagged in `missing_inputs`, retains the dictionary value if present,
and is not evaluated; complete rules still run. Only top-level scalar entries and caller-listed
rules are checked. Nested blocks are skipped; includes, macros, quotes and
complex top-level entries are rejected instead of being silently expanded.
It does not check other dictionaries, runtime overrides, time-series
sampling, solver selection beyond supplied rules, or all project requirements.

`review_cfd_mesh` computes the supplied LES plume-resolution index and
optionally checks a transcribed resolved-TKE fraction and averaging window:

```yaml
run_mesh_id: fine
run_mesh_source: run log and mesh identification
study_mesh_id: fine
study_mesh_source: mesh study
run_treatment: LES
study_treatment: LES
heat_release_w: 30000000
density_kg_m3: 1.2
specific_heat_j_kg_k: 1005
temperature_k: 293
gravity_m_s2: 9.81
cell_size_m: 0.5
index_min: 5
index_max: 10
criteria_source: project verification standard
resolved_tke:
  fraction: 0.84
  minimum_fraction: 0.8
  averaging_periods: 20
  minimum_periods: 10
  source: probe and sampling record
```

Heat release is in W; density in kg/m³; specific heat in J/(kg K);
temperature in K; gravity in m/s²; and cell size in m. The tool computes
`D* = (Q / (rho * cp * T * sqrt(g)))**0.4` and `D*/cell_size`.
`run_mesh_id` or `study_mesh_id` may be null; treatment is `LES`, `RANS` or
`unknown`. Matching IDs are caller assertions, not proof the same mesh was
used. LES evidence is never treated as applicable to a RANS run. The optional
TKE fraction and its window are checked separately; probe location, statistical
convergence and source reliability remain unverified. The tool does not
calculate a RANS grid convergence index, verify geometry, or validate physics.
`index_within_supplied_band` is only an arithmetic comparison with the
caller-supplied band, not an overall mesh acceptance.
If `index_min` or `index_max` is omitted or null, the tool retains computed
indices but leaves all band comparisons null. Within a supplied `resolved_tke`
mapping, omitted or null numeric inputs are flagged in `missing_inputs`; the
fraction and sampling-window comparisons remain independent and are null
when their own inputs are incomplete.

The following optional fields can be added to the same mesh-review input:

```yaml
refinement:
  background_cell_m: 0.5
  additional_levels: 2
  linear_factor_per_level: 2
  source: mesh-study refinement description
probe_region:
  height_fraction_dstar: 0.75
  radial_distance_m: 0
  region_radius_m: null
  region_height_m: null
  source: probe description; region extents not yet established
ambient_scenarios:
  - id: warm_fixed_density
    temperature_k: 308.15
    density_kg_m3: 1.204
    source: site temperature; fixed density assumed for sensitivity only
  - id: hot_fixed_density
    temperature_k: 315.15
    density_kg_m3: 1.204
    source: site temperature; fixed density assumed for sensitivity only
reported_basis:
  diameter_m: 3.76
  source: reported plume scale
```

`refinement` calculates a **nominal** local cell size as background size
divided by the supplied linear factor raised to the additional levels; it
reports both background and nominal local indices and flags the representative
scale for review when they differ. The caller must establish
whether that factor, level and cell size actually describe the relevant
region. A local index outside the specified band is not automatically a
failed physical model or a decision about which cell size is representative.

`probe_region` compares a probe's radial offset and height, expressed as a
fraction of the calculated `D*`, with caller-supplied cylindrical-region
radius and height measured from the source top. If a known bound excludes the
probe, the result is `outside`; if neither excludes it but either bound is
null, it is `unknown`. A boundary point is `inside`. This does not establish
the actual geometry, flow regime, probe location or TKE sampling quality.

Each `ambient_scenarios` entry must supply **both** temperature and density,
with a source or assumption; no site pressure or density is invented. The
tool holds heat release, specific heat, gravity and supplied cell sizes
fixed, and reports changes to D* and the main/nominal local indices.
For example, holding density fixed while increasing temperature is a
sensitivity assumption, not necessarily a site-air model. With an ideal gas
at fixed pressure and fixed specific heat, density changes inversely with
absolute temperature, so `rho * T` and D* remain unchanged. Humidity,
pressure and temperature-dependent properties must be supplied or assessed
separately. `reported_basis` records the unrounded difference between the
calculated D* and a caller-transcribed reported value; it does not decide
whether any discrepancy is material.

`estimate_cfd_runtime` scales a benchmark by simulated **duration** and
returns seconds of wall time for one case and for a serial matrix:

```yaml
benchmark_wall_s: 9000
benchmark_simulated_s: 40
target_simulated_s: 60
case_count: 4
benchmark_source: recorded benchmark and hardware
conditions:
  - {name: same hardware and solver, status: met, evidence: benchmark record}
  - {name: comparable time step and I/O, status: unknown, evidence: pending transient test}
time_step: {observed: 0.003, limit: 0.01, source: benchmark log}
courant: {observed: 0.89, limit: 0.9, source: benchmark log}
```

Missing or null benchmark durations, target duration or case count are
reported in `missing_inputs`; the per-case or matrix estimate is null when its
own inputs are incomplete. A supplied time-step or Courant check can likewise
omit an observation or limit, leaving that comparison unevaluated. An
incomplete supplied check makes the applicability basis unknown unless
another supplied condition or check is already not met.

Conditions are caller-assessed as `met`, `not_met` or `unknown`, with
evidence. Optional `time_step` (s) and dimensionless `courant` compare an
observed value with its supplied upper limit. Any condition marked `not_met`
or a supplied limit exceeded makes the basis `not_met`; unknown conditions
make it `unknown` otherwise. `met_by_caller` means only that the supplied
assertions and limits are met, not that they have been independently
verified or that all relevant conditions were supplied. A constant benchmark
rate may not hold with adaptive time steps, changing Courant number, hardware,
parallel efficiency or I/O. Estimates exclude queueing and unprovided costs;
the matrix sum is not elapsed wall time for parallel jobs.

For source-hashed, unsigned Word drafts, use `create_review_document` as
described below. Reviewers must verify the case, calculations, source
applicability and any required stamp language themselves.

# Fire simulation validation and evidence review

These are partial, caller-directed tools, not fire-resistance certification.
The harness tools each take `input_path` (YAML) and `output_path` (JSON).
Output must differ from the input and, for the time-series tool, the CSV.
The examples below are synthetic; use reviewed project-specific criteria,
units, evidence and uncertainties instead.

`analyze_fire_timeseries` reads a UTF-8 CSV with a header, optionally preceded
by `#` comment lines, hashes it and interpolates the first observed crossing
of each supplied rise criterion. Temperatures and baselines must use the
same `C` or `F` scale; time must be `min` or `s`. For example:

```yaml
series_path: /work/run.csv
time_column: time_min
time_unit: min
temperature_unit: C
criteria:
  - id: mean
    column: mean_C
    baseline: 20
    limit_rise: 100
    evidence: test report section 5.1
  - id: point
    column: max_C
    baseline: 20
    limit_rise: 150
    evidence: test report section 5.2
```

Times must be strictly increasing and all requested values finite. Each
threshold is baseline plus rise. Crossings and values in all requested
columns at each crossing use linear interpolation; sample brackets are
reported. At an exact sample the crossing time is that sample's time. A
first sample already at or above the threshold is left-censored, with no
invented crossing time or governing criterion. An unreached limit has a null
crossing; it is not extrapolated. A missing or null criterion column, baseline,
or limit is listed in `missing_inputs` and leaves that crossing unevaluated;
other complete criteria still run. A named but absent CSV column is an error.
`governing_criteria` lists all tied earliest observed crossings only when no
criterion is incomplete or left-censored; `governing_criteria_status` explains
when governance cannot be established. Interpolation can
miss unobserved between-sample excursions. Review sampling, baseline,
threshold definitions and column crosswalks before interpreting a result.

`compare_fire_validation` evaluates an explicitly supplied prediction and
test value with the caller-supplied fractional acceptance limit, and computes
root-sum-square uncertainty from independent components:

```yaml
prediction: 112
prediction_source: simulation crossing report
test_value: 100
test_source: laboratory report section 5
unit: min
acceptance_fraction: 0.1
criterion_source: project validation procedure section 5
uncertainty_components:
  - {id: numerical, value: 4, source: procedure section 4}
  - {id: input, value: 6, source: procedure section 4}
  - {id: experimental, value: 5, source: procedure section 4}
amendment:
  value: 110
  source: client transmittal
  reissued_report: null
  calibration_certificate: null
  supersession_statement: null
use_amendment: false
```

The amendment and `use_amendment` fields are optional. A revised value is
never adopted merely because it was submitted: opting in requires nonempty
caller-supplied references for the reissued lab report, calibration
certificate and supersession statement. These references and the authority
of the amended value are **not authenticated** by the tool. A different
project's amendment policy requires independent review.

The report keeps signed error `prediction - adopted_test_value`, the
unrounded absolute-error limit, inclusive primary comparison, RSS
uncertainty, separate inclusive uncertainty comparison, and the maximum
prediction meeting the primary criterion. It does not round before
comparison, establish component independence or substitute for professional
judgment. Both comparisons matter; passing one alone is not an unqualified
validation claim.
Omitted or null prediction, test value, acceptance fraction, uncertainty list,
or component values are listed in `missing_inputs`. Independent calculations
remain available; dependent comparisons are `null`, not passes. An explicitly
empty uncertainty list remains invalid. `known_component_rss_subtotal` reports
the RSS of supplied uncertainty components; if any component is missing, it is
not the complete validation uncertainty, which remains null.

`review_fire_assembly` compares an explicit list of required assembly
attributes across test, model and certification evidence:

```yaml
assembly_id: synthetic-wall
model_scope: companion run
required_attributes: [leaf_thickness, cavity_contents, ties]
attributes:
  - name: leaf_thickness
    test: {value: 50, unit: mm, source: test report section 2}
    model: {value: 50, unit: mm, source: run geometry}
    certification: {value: 50, unit: mm, source: certification section 1}
  - name: cavity_contents
    test: {value: open air, unit: description, source: test report section 2}
    model: null
    certification: {value: open air, unit: description, source: certification section 1}
```

`model_scope` identifies the model being compared; do not conflate a companion
run with another project model. `required_attributes` is a caller-supplied list
of names to review. Its coverage report identifies names missing from the
`attributes` list; a present attribute may still have missing or conflicting
evidence. If omitted, coverage is `not_declared`. Neither the list nor model
scope is verified, and listing every supplied name does not prove completeness.

Use `null` for missing evidence. Distinct names and a source for each supplied
value are required. The report flags differences, unit incompatibility and
missing entries, including conflicts in incomplete comparisons. Numeric and
text values are compared exactly; there is no unit conversion, tolerance,
semantic equivalence or source verification. Include every material,
geometry, installation and test-condition attribute relevant to the specific
certification; the tool cannot know whether the inventory is complete.
Agreement is unverified and is not proof of certification or conformance.

For memo support, use the existing `create_review_document` tool with
caller-authored sections and the actual source files, including these JSON
reports when appropriate. For example:

```yaml
title: Fire validation review
sources:
  - {id: run, path: /work/run.csv, locator: selected temperature columns}
  - {id: calc, path: /work/validation.json, locator: comparison results}
  - {id: lab, path: /work/test-report.pdf, locator: section 5}
sections:
  - heading: Findings
    paragraphs:
      - text: "Insert independently reviewed S, D, signed error, uncertainty and criteria here, with units."
        source_ids: [run, calc, lab]
  - heading: Limitations and next actions
    paragraphs:
      - text: "Describe the exposure, unresolved evidence and limits of the claim."
        source_ids: [lab]
```

`create_review_document` hashes the source files and produces an unsigned
draft; it does not generate or verify conclusions, create external actions,
or sign and approve the memo. Explicitly address project-required scope,
uncertainty, rating authority, wildfire exposure, and review checklist items
when applicable. See `../common/README.md` for the document tool.

# Process cooling-water flushing hydraulic screen

`check_pcw_flush_hydraulics` screens **one caller-reconstructed circuit**. The
harness tool takes `input_path` (YAML) and `output_path` (JSON); the paths must
be different. This example is synthetic, not a selection or project design:

```yaml
circuit_id: example
circuit_evidence: reviewed P-and-ID boundary and line list
flow_gpm: 1000
minimum_velocity_fps: 2
criteria_evidence: adopted velocity criterion and applicable project class
viscosity_ft2_s: 0.0000108
static_lift_ft: 25
static_lift_evidence: reviewed isometric elevations
lines:
  - id: main
    inside_diameter_in: 10
    length_per_leg_ft: 100
    parallel_legs: 1
    equivalent_ld: 20
    roughness_ft: 0.00015
    evidence: line schedule and adopted material roughness
  - id: branches
    inside_diameter_in: 4
    length_per_leg_ft: 100
    parallel_legs: 4
    equivalent_ld: 30
    roughness_ft: 0.00015
    evidence: line schedule and adopted material roughness
components:
  - id: tank
    volume_gal: 300
    bypassed: false
    rated_flow_gpm: 500
    rated_head_ft: 5
    max_head_ft: 30
    evidence: equipment schedule and bypass review
  - id: heat-exchanger
    volume_gal: 200
    bypassed: true
    evidence: equipment schedule and bypass review
skids:
  - id: skid-1
    evidence: vendor pump curve
    curve:
      - {flow_gpm: 0, head_ft: 200}
      - {flow_gpm: 1000, head_ft: 100}
    hose:
      inside_diameter_in: 8
      length_ft: 300
      equivalent_ld: 0
      roughness_ft: 0.0008
      evidence: vendor hose data and adopted roughness
    strainer:
      rated_flow_gpm: 600
      rated_head_ft: 11
      evidence: vendor strainer data
```

Inputs are US gallons per minute and gallons, feet, inches, and seconds; head
values are feet of water. Each evidence field is a caller-provided source
reference, not independently verified. Missing or null evidence references are
listed in `missing_inputs`; the corresponding calculations remain available,
but `hydraulic_screen` is inconclusive unless a known calculation failure
already makes it fail. `calculation_screen` reports the hydraulic result
without that evidence qualification. All listed lines and components must be
within the reviewed circuit boundary. `equivalent_ld` is the dimensionless
sum of fitting equivalent lengths divided by diameter, per leg. Temporary
bypass piping must be entered as lines if it belongs in the flush volume.
All components in system volume must be listed, including bypassed equipment.
An in-path component requires rated flow, rated head and maximum allowable head;
a bypassed component requires none of these. An empty `components` list is
allowed only when the reviewed circuit truly has none.

The method divides total flow equally among parallel legs, calculates Darcy
friction using 64/Re below 2000 and Colebrook-White at or above 2000, and
computes each line's velocity and volume. Common head sums **only single-leg
lines**, static lift and in-path equipment losses; parallel-leg losses are
reported but excluded from common head, matching the source task method.
Each in-path component receives total circuit flow and its head is scaled
quadratically from the supplied rated point. The caller must establish that
these simplifications apply. Skids share flow equally; each skid adds its own
supply-plus-return hose and clean-strainer losses to common head. Pump head is
linearly interpolated from increasing-flow curve points, never extrapolated.
Supply all additional skids as separate entries.

The output includes the velocity-governing line, minimum total flow meeting the
input velocity on all lines, each skid duty, and flush and system volumes.
`hydraulic_screen` is `fail` if a checked velocity, component head or skid
head fails; otherwise it is `inconclusive` if a skid duty falls outside its
curve, and `pass` only if all these limited checks pass. `status` remains
`partial` in every case. The tool does not trace drawing connectivity, confirm
source revisions, choose the velocity criterion, size temporary bypasses, or
check pressure ratings, pump power, filtration, chemistry, discharge,
scheduling or safety. A pass is neither a complete flushing plan nor approval.

# Equipment rental by calendar day

`review_equipment_rental` allocates caller-supplied daily unit rates across
circuit activities. Times are hours from the supplied mobilisation origin;
calendar day `k` is `[24*k, 24*(k+1))`. Provide every activity during which
the unit is held, including idle holding periods if applicable. Supply one
activity per unit when several units serve a circuit.

```yaml
basis_evidence: "synthetic calendar-day rental terms"
units:
  - {id: S1, daily_rate: 100, evidence: "synthetic vendor rate"}
activities:
  - {id: a, unit_id: S1, circuit_id: C1, start_h: 23, finish_h: 25, evidence: "synthetic schedule"}
  - {id: b, unit_id: S1, circuit_id: C2, start_h: 25, finish_h: 28, evidence: "synthetic schedule"}
```

Each used unit is charged once per occupied calendar day. Within each day,
overlapping intervals for the same unit and circuit are merged, then the
daily rate is divided between circuits in proportion to their merged hours.
Simultaneous use by different circuits is flagged; any apportionment for a
conflicted day is provisional, not a feasible schedule. Conflicts are counted
per overlapping interval per day; at most 50 examples are returned, with a
truncation flag. Monetary amounts and hours are decimal strings, calculated
with 28-digit precision and no currency rounding.
Omitted or null daily rates are listed in `missing_inputs`. Unit-day and
conflict analysis continues; affected costs and totals are unknown, while
known-cost subtotals are separately identified. Missing activity start or
finish times are also listed; complete intervals on other units still run,
but allocations for the affected unit and the total cost are withheld.
`known_rental_cost` counts priced days from complete intervals only.
`conflicts_complete` is false when activity times are missing; reported
conflicts cover only complete supplied intervals.

This is a partial ledger of supplied activity periods and rates. It does not
infer missing holding periods, check fleet availability or other resources,
validate inputs against sources, calculate other project costs, or approve
the schedule. If the contract charges continuously between delivery and
return instead of by supplied activity days, this method is not sufficient.

# Fixed-load cooling-tower point

`calculate_york_tower_point` evaluates one steady operating point using a
caller-supplied `CoolingTowerPerformance:YorkCalc` IDF object and the project's
heat-balance convention. It reads the object's nine bounds and 27 coefficients;
no model coefficients or project inputs are embedded in the tool. For example:

```yaml
coefficient_path: /path/to/PerfCurves.idf
object_name: YorkCalc Default Tower Model
evidence: equipment submittal and adopted performance object
wet_bulb_f: 78
heat_rejection_btuh: 4500000
water_flow_gpm: 900
nominal_cell_flow_gpm: 900
cells_in_service: 1
air_flow_ratio: 1
```

These are illustrative inputs, not an equipment selection. The specified heat
rejection includes any chiller compressor heat; the tool does not calculate it.
The model evaluates range as `heat_rejection_btuh / (500 * water_flow_gpm)`,
the water-flow ratio per cell, and the YorkCalc approach correlation. It
calculates the equilibrium supply and return temperatures for that heat load
and air-flow ratio. The model wet bulb is clamped to the object limits and
reported separately from the actual outdoor wet bulb; both the correlation's
model approach and the physical approach to the actual outdoor wet bulb are
reported. Invalid flow, range, approach or liquid-to-gas limits are errors,
not extrapolated operating points.
Omitted or null operating inputs and evidence are listed in `missing_inputs`.
Available flow ratios, wet-bulb values and range remain visible; dependent
approach and temperatures are null until their inputs are known. Any
calculable envelope violation is still rejected.

The correlation and wet-bulb convention follow the adopted project sources
`CondenserLoopTowers.cc` and `PerfCurves.idf`, with the project DC-02 sections
5.5 and 6.8 governing heat balance and validity. The reference software's
copyright and license are retained in `EnergyPlus_LICENSE.txt`. This is not a
complete tower simulation: it does not calculate chiller performance, fan
power or controls, free convection, water balance, staging, annual energy,
selection or compliance. Equipment flow limits and applicability of the
coefficient object must be checked independently.

# Annual tower scenarios

`calculate_york_tower_annual` evaluates caller-supplied annual operating bins
with the same YorkCalc model. It stages the maximum number of installed cells
that can maintain the larger of the equipment minimum flow and model minimum
water-flow ratio. It checks the per-cell maximum and the point-model envelope.
Each running chiller uses one constant-speed pump at the design per-chiller
flow. Pump head follows DC-02 section 6.4; fan shaft power follows the
cube-of-airflow relation in VD-02. Motor and drive efficiencies are entered
as fractions and assumed constant at all loads. Annual component energies are
the sum of bin hours times their coincident powers; peak demand is the largest
bin total, excluding separate sizing points.

Illustrative YAML, not project data:

```yaml
coefficient_path: /path/to/PerfCurves.idf
object_name: YorkCalc Default Tower Model
evidence: equipment data and scenario source
expected_hours: 8760
chillers_installed: 2
cells_installed: 4
design_water_flow_gpm: 400
nominal_cell_flow_gpm: 100
minimum_cell_flow_gpm: 80
maximum_cell_flow_gpm: 200
fan_shaft_hp_per_cell: 10
minimum_fan_air_flow_ratio: 0.3
fan_motor_efficiency: 0.9
fan_drive_efficiency: 0.97
pump:
  reference_flow_gpm: 200
  static_head_ft: 10
  pipe_head_ft: 20
  condenser_head_ft: 10
  pump_efficiency: 0.8
  motor_efficiency: 0.9
scenarios:
  - id: bin-1
    evidence: weather bin and chiller operating estimate
    hours: 4000
    wet_bulb_f: 60
    dry_bulb_f: 70
    chillers_on: 1
    heat_rejection_btuh: 360000
    chiller_kw: 50
    fan_air_flow_ratio: 0.5
  - id: bin-2
    evidence: weather bin and chiller operating estimate
    hours: 4760
    wet_bulb_f: 78
    dry_bulb_f: 90
    chillers_on: 2
    heat_rejection_btuh: 720000
    chiller_kw: 120
    fan_air_flow_ratio: 1
```

In the basic mode shown, `heat_rejection_btuh` is total tower load including
chiller compressor heat, and `chiller_kw` is the coincident total for all
running chillers. Both, as well as running chillers and fan speed, must be
supplied for every bin. The fan ratio must be within the specified
continuous-speed limits. Off bins require zero chillers, heat, chiller power
and airflow; the report assumes no standby or heater power in those bins.
The total hours must match `expected_hours` within
0.000001 hours. Select and verify weather bins, scaling and any midpoint
adjustments from applicable source records; the example is not a weather record.

For an independently sourced cooling-load basis, optionally add:

```yaml
heat_balance_review:
  evidence: reviewed electric-chiller energy-balance assumption
  tolerance_btuh: 1000
  loads:
    - {scenario_id: bin-1, cooling_load_tons: 25, evidence: reviewed coincident cooling load}
    - {scenario_id: bin-2, cooling_load_tons: 50, evidence: reviewed coincident cooling load}
```

For each supplied load, this compares the scenario's modeled tower heat
rejection against `12000 * cooling_load_tons + 3412.141633 * chiller_kw`.
It assumes all compressor electrical power enters the condenser and excludes
pump heat, heat recovery and other loads. Verify this assumption for the
plant. Omit `loads`, provide an empty list, or omit/set a scenario's
`cooling_load_tons` to `null` when the independent load is unknown. The
annual calculation still runs; the review lists missing scenario loads as
unverified. Unknown or duplicate
scenario IDs are rejected, and a mismatch is reported explicitly. This is a
review only: it does not alter operating inputs, energy totals, equipment
selection or establish plant compliance.

For automatic fan control, add the following and omit
`fan_air_flow_ratio` from every scenario:

```yaml
reset_control:
  floor_f: 70
  wet_bulb_offset_f: 8
  chiller_minimum_f: 60
  free_convection_fraction: 0.125
```

The setpoint is the maximum of the floor, wet bulb plus offset, and the
chiller minimum. The variable-speed calculation follows the project's
reference control sequence: full fan speed when needed, free convection,
cycling at minimum speed, or modulation. Free convection assumes the
supplied capacity fraction also represents its air-flow ratio, as in the
reference; a bypass holds the setpoint when free convection would overcool.
Cycling fan power uses minimum-speed power times runtime, not the cube of
the reported blended airflow. Unbracketed roots and operation outside the
model's validity envelope are errors, not estimated successes.

To additionally calculate chiller staging, power and tower heat rejection,
provide a water-cooled Electric:EIR IDF object:

```yaml
chiller_model:
  idf_path: /path/to/Chillers.idf
  object_name: selected chiller object name
  leaving_chilled_water_f: 44
  maximum_entering_f: 95
  small_load_w: 0.1
```

With `chiller_model`, `reset_control` is required. Replace each scenario's
`chillers_on`, `heat_rejection_btuh` and `chiller_kw` with `block_load_tons`;
do not include `fan_air_flow_ratio`. These sample values are illustrative,
not a selection or an authoritative `HVAC::SmallLoad` value. The latter must
be verified independently. The model selects the smallest number of identical
machines whose available capacity meets the load, then separately checks each
machine's maximum part-load ratio. It iterates the chiller condenser
temperature and tower result to a 0.00001 deg F residual. Nonconvergent cases,
including possible staging oscillations, are reported as errors. Per-bin
chiller curve-clamping warnings are retained in the report.

An optional water balance can be added to either scenario mode:

```yaml
water_balance:
  method: LOSS-FACTOR
  cycles_of_concentration: 3
  drift_percent_of_design_flow: 0.1
  evidence: selected method, eliminator and water-treatment criteria
```

The method and its source must be explicit; there is no default. The inputs
above are illustrative. Evaporation is 0.001 times the operating
flow in gpm times the water temperature drop in deg F, per UFM 3-230-13
section 5-2.1.3 and DC-02 section 7. Drift is the EnergyPlus water-use
routine's design flow times active-cell fraction, airflow ratio and the
specified drift percent divided by 100. Blowdown is the greater of zero and
evaporation divided by (cycles minus one) less drift. The report shows each
rate and annual gallons, and flags scenarios where drift alone prevents
achieving the target cycles. Off-bin achieved cycles are undefined.
This assumes no leaks or fluid-bypass correction to drift or blowdown; verify
that assumption for the system. It does not calculate a separate 24-hour
design-day balance or check water chemistry and limits.
Determine which method applies to each use from the applicable project criteria.

For SATURATED-EXIT, use the same fields and add:

```yaml
water_balance:
  method: SATURATED-EXIT
  cycles_of_concentration: 3
  drift_percent_of_design_flow: 0.1
  barometric_pressure_pa: 90000
  design_air_cfm_per_cell: 117000
  evidence: station pressure, equipment data and water-treatment criteria
```

These are illustrative values. Use the actual POR mean station pressure and
the selected cell's full-speed air flow. The water-use routine calculates
inlet humidity from the bin dry and wet bulbs, air density at that state,
air mass flow from active cells and airflow ratio, and inlet enthalpy at
saturated wet bulb. Outlet saturation temperature is solved from inlet
enthalpy plus water-side heat transfer per unit air mass flow. Evaporation
uses the change in specific humidity and the DC-02 section 7 water-density
correlation. The report includes the intermediate properties and flags
EnergyPlus's low-humidity fallback and negative-evaporation clamp when used.
The saturation temperature is solved directly rather than using EnergyPlus's
sea-level polynomial approximation. The liquid-water saturation-pressure
equation follows DC-02's stated over-water basis even below freezing; those
bins are flagged because the reference's subfreezing branch uses ice.

Run the calculator separately with each method when different uses require
different methods. The output supplies
annual makeup and blowdown in gallons and cubic metres; it does not apply the tariff or
present-value factors. Blowdown uses the manual's concentration mass balance
for all cycles above one; EnergyPlus instead substitutes its COC=2 expression
when the input is at or below two. Verify the selected concentration and
its governing basis. The target concentration is unattainable when the
reported drift alone exceeds the required total liquid loss.

This is still not a complete plant simulation. It does not derive weather
bins or load profiles, calculate peak-day water use, check redundancy or prove
compliance. It assumes adequate chiller flow, no heat recovery or
thermosiphon, identical machines and constant motor/drive efficiencies.
Dry bulb must not be below wet bulb. It affects saturated-exit water use but
not the tower and chiller energy calculations. Off bins assume no standby load.

# Cooling roof layout checks

`check_cooling_roof_layout` checks a caller-transcribed plan for one plant.
The source drawings use feet. This example is synthetic:

```yaml
evidence: current mechanical and structural plan revisions and equipment submittal
equipment_zone_ft: [4, 4, 42, 26]
framing_zones:
  - {id: west, rectangle_ft: [0, 0, 23, 30], allowable_psf: 100, evidence: framing plan zone}
  - {id: east, rectangle_ft: [23, 0, 50, 30], allowable_psf: 120, evidence: framing plan zone}
intakes:
  - {id: air, point_ft: [61, 15], evidence: mechanical plan intake}
obstructions:
  - {id: wall, rectangle_ft: [42, 10, 43, 20], evidence: mechanical plan obstruction}
cells:
  - {id: A, rectangle_ft: [10, 10, 20, 20], operating_weight_lb: 10000, air_clearance_ft: 6, evidence: selected cell and layout}
  - {id: B, rectangle_ft: [26, 10, 36, 20], operating_weight_lb: 12000, air_clearance_ft: 6, evidence: selected cell and layout}
intake_clearance_ft: 25
basin_clearance_ft: 4
minimum_basin_clearance_ft: 4
```

Rectangles are axis-aligned `[xmin, ymin, xmax, ymax]` in the same plan
coordinates; points are `[x, y]`. Supply all relevant framing zones, intakes
and obstructions. Omitted or null inventories are listed in `missing_inputs`
and their checks are `not_evaluated`; other checks still run. An explicitly
empty obstruction list is permitted, but does not prove there are none. Empty
framing and intake lists remain invalid. Each support must lie entirely within one non-overlapping
framing zone. Its operating weight divided by its plan area is compared with
that zone's supplied allowable superimposed load. The structural margin is the
minimum per-cell margin, and is `not_evaluated` if any cell has no single
containing zone or a missing operating weight or zone allowable. Omitted or
null weights and allowables are listed in `missing_inputs`; support pressure
is still calculated when the operating weight is supplied. This implements the bounded S-401 zone/average-load check,
not a beam analysis.

The tool checks the rectangular clearance envelope of each cell against the
equipment zone, minimum plan distance between cell footprints, plan distance
from each cell to each supplied obstruction and intake point, and the supplied
basin height. Pairwise cell clearance is the larger of the two supplied
clearances; shared clearance space is allowed. Touching or overlapping cell
and obstruction footprints fail. A roof-area margin is reported only when
zone, cell and supplied obstruction clearance checks pass; an unknown
obstruction inventory prevents its evaluation. It uses the union of the
rectangular clearance envelopes, counting shared space once. This is a
geometric interpretation to verify against project reporting requirements.
Intake and basin checks remain separately reported.
The intake, basin and per-cell air clearances may be omitted or null; missing
inputs are listed and dependent checks remain `not_evaluated` while distances,
support pressures and independent checks remain available. A known footprint
collision or a separation below a known cell clearance still reports a failure.
Missing cell clearance prevents a roof-area margin.

Use applicable current drawings, equipment properties and clearance criteria.
The tool does not read or
authenticate drawings or code: transcription, revision, completeness and
applicability must be verified. Intake distances are 2D distances from
caller-supplied points to cell rectangles, not 3D separations or actual
intake/source boundaries. Check elevations and actual dimensions independently.
Clearance rectangles assume all four faces require the supplied clearance.
Results do not verify individual beams, concentrated reactions, dunnage,
connections, wind, seismic forces, load combinations, serviceability, access
or other requirements, and are not structural approval.

# Cooling design and support checks

`check_cooling_design` evaluates a design-load point and a one-cell-out point
with all chillers running and the remaining tower fans at full speed. Example
request (all values are illustrative, not project data):

```yaml
coefficient_path: /path/to/tower.idf
object_name: selected tower object
chiller_path: /path/to/chiller.idf
chiller_name: selected chiller object
evidence: equipment, weather, load and roof sources
chillers_installed: 2
cells_installed: 4
design_flow_gpm: 400
nominal_cell_flow_gpm: 100
minimum_cell_flow_gpm: 80
maximum_cell_flow_gpm: 150
minimum_chiller_flow_gpm: 180
maximum_chiller_flow_gpm: 220
design_load_tons: 400
leaving_chilled_water_f: 41
scheduled_supply_f: 60
minimum_entering_f: 40
maximum_entering_f: 90
design_wet_bulb_f: 35.6
failure_wet_bulb_f: 39.2
small_load_w: 0.001
supports:
  - {id: cell-1, operating_weight_lb: 1000, support_area_sqft: 20, allowable_psf: 50, evidence: roof and equipment sources}
  - {id: cell-2, operating_weight_lb: 1000, support_area_sqft: 20, allowable_psf: 50, evidence: roof and equipment sources}
  - {id: cell-3, operating_weight_lb: 1000, support_area_sqft: 20, allowable_psf: 50, evidence: roof and equipment sources}
  - {id: cell-4, operating_weight_lb: 1000, support_area_sqft: 20, allowable_psf: 50, evidence: roof and equipment sources}
```

When supplied, give one unique support record per installed cell. An omitted or
null `supports` inventory or an omitted or null support weight, area or allowable
is listed in `missing_inputs`; affected support checks and the aggregate
structural margin are `not_evaluated`, while cooling checks still run. Available
support pressures and independent support comparisons are retained. Use the actual project
sources for each operating weight, support area, allowable superimposed load,
flow limits, temperatures and load. The tool checks the cell/chiller count,
per-chiller flow, scheduled chiller temperature and capacity, and per-cell
equipment and YorkCalc flow limits. The design point stages cells only if
necessary to meet the effective minimum cell flow; the failure case uses
exactly one fewer cell and retains total design flow. The chiller and tower
are iterated together at equal design load per chiller. Full-speed tower
supply is checked against the schedule for design and the chiller entering
temperature limits for both points. Available capacity and the separate
maximum-PLR load limit are checked independently; capacity in the one-cell-out
result is evaluated at the actual coupled **design-load** temperature, without
the maximum-PLR multiplier. It is not a search for a different maximum-load
equilibrium. The report retains curve-clamping warnings and iteration residual.

An out-of-limit cell flow, invalid model operating point, inability to carry
the load during iteration, or nonconvergence yields `not_evaluated` with a
reason, never a pass. In particular, intermediate iteration failure does not
prove that no feasible equilibrium exists. Other model/input errors are
reported as errors. A failed independent check does not prevent other
calculations; inspect every status, not just the report's `partial` status.
Per-cell roof results are operating weight divided by supplied support area;
the reported structural margin is the minimum of
`(allowable_psf - pressure_psf) / allowable_psf`. Equality passes.
This average-pressure comparison is not a roof structural analysis: framing,
load distribution, concentrated loads, connections, geometry, clearances,
wind/seismic loads and other requirements remain unverified. Verify the
input evidence, model applicability, operating assumptions and all other
requirements; this tool does not approve a design or generate deliverables.

# Cooling-plant water and electrical limits

`check_cooling_plant_limits` compares the output of two
`calculate_york_tower_annual` runs: an annual scenario report and a separate
24-hour design-day report. Example request (values are illustrative):

```yaml
annual_report_path: /path/to/annual.json
design_day_report_path: /path/to/design-day.json
expected_annual_hours: 8760
evidence: annual and design-day weather, load and control basis
limits:
  annual_makeup_gal: 9000000
  peak_day_makeup_gal: 50000
  daily_blowdown_gal: 12000
  peak_coincident_kw: 400
  evidence: current water allocation, discharge limit and electrical capacity
```

Produce the design-day report with `expected_hours: 24` and exactly one
24-hour operating scenario using the same equipment, controls and water
method as the annual report. Select the design condition and controls from
the applicable project sources. Although the simulation report labels its water totals `annual`,
the separate 24-hour report's totals are 24-hour volumes, not annual values.
Do not add this sizing scenario to the annual bins or annual peak demand.

The checker requires consistent water method, cycles, drift, model source and
where applicable pressure, air flow and chiller source. It checks the
design-day totals against the scenario rates and compares annual makeup,
peak-day makeup, peak-day blowdown and annual peak coincident demand with
their explicit limits. Equality passes; the output retains source paths,
design-day evidence, water warnings and unrounded relative margins. Verify
the current source limits and amendments rather than using the example values.
Omitted or null individual limits are listed in `missing_inputs` and their
comparisons are `not_evaluated`; other supplied-limit comparisons continue.

The tool cannot prove that the two reports use identical complete equipment
and controls, that the annual bins or design-day condition are correct, or
that a cited limit is current. Resolve flagged water-model warnings and check
water chemistry, capacity and redundancy, equipment flow, structural and
roof constraints, noise and all other requirements independently. The
checker does not choose the governing constraint from DC-02's six candidates
and is not a compliance determination or design approval.

# Electric EIR chiller point

`calculate_chiller_eir` reads a supplied IDF dataset and calculates available
capacity, compressor power and condenser heat rejection at one point. Example
input, in deg C and W:

```yaml
idf_path: /path/to/Chillers.idf
object_name: selected chiller object name
leaving_chilled_water_c: 6.7
entering_condenser_water_c: 25
load_w: 500000
small_load_w: 0.1
```

The model applies the referenced performance curves' bounds and reports
clamping and negative-modifier warnings. If potential false loading is
positive and `small_load_w` is omitted or null, the report lists it in
`missing_inputs`, retains independent compressor power and the pre-threshold
`potential_false_load_w`, and leaves false load and condenser heat rejection
null. The supplied chiller source references `HVAC::SmallLoad` but does not
define it. Loads beyond maximum PLR
are rejected because determining the resulting leaving temperature requires
plant flow. The calculation does not establish equipment temperature or
flow-limit compliance, verify sources, or model auxiliary power.

# Federal present-value factors

`calculate_federal_factors` reads a supplied NIST annual-supplement workbook
and returns DOE energy, nonfuel and water factors for an inclusive range of
years counted from the base date, plus optional single-cost factors. The
water factor converts a supplied nominal annual price escalation to a real
rate using the workbook's implied inflation rate. Inputs are decimal fractions.

```yaml
workbook_path: /path/to/annual-supplement.xlsx
evidence: applicable supplement, tariff forecast and economic criteria
start_year: 2
end_year: 3
energy_selectors:
  release_year: 2099
  case: example-case
  region: example-region
  division: example-division
  sector: example-sector
  fuel_type: example-fuel
water_nominal_escalation_rate: 0.04
single_cost_years: [2, 3]
```

The selectors must exactly match a row in the workbook's
`UPV - DOE (new Ba)` sheet; the example values above are illustrative and
not a valid row. Annual factors use end-of-year conventions, and the interval
factor is the difference of cumulative factors from the base date. Thus a
construction year without operating costs is excluded by choosing the first
operating cost's year as `start_year`; do not shift the table's price base.
For off-grid water escalation, the corresponding discounted geometric series
is calculated directly. Single-cost factors cover replacement or salvage
years, not the initial investment at year zero.

The applicable workbook, rows,
nominal water escalation, years and base-year costs must be selected and
verified from the project records. The factor report does not determine the
study period, perform a complete federal analysis, calculate annual demand
or water use, or validate compliance. It does not automatically feed factors
into the separate cash-flow ledger; when published factors govern, apply them
to the correctly defined annual base costs rather than treating the ledger's
annual discounting as an exact substitute.

# Cooling-system life-cycle cost

`calculate_cooling_tower_lcc` discounts explicitly supplied cash flows for
listed alternatives. It is an arithmetic ledger, not a tower sizing tool or a
complete federal life-cycle cost analysis. It does not derive energy or water
use, establish project requirements, check thermal performance, verify cited
sources, or decide which system is acceptable.

Provide a common study period and discount rate, with all costs and the rate on
the same real or nominal dollar basis. Each period's energy and water quantities
and unit prices are annual values repeated for every year in that interval.
Optional `wastewater_m3` and `wastewater_usd_per_m3` can differ from water use
because not all supplied water is discharged. Omitting both intentionally
excludes wastewater unless included in `other_usd`, and the report lists the
affected years. Supplying only one, or explicitly setting either to null,
records the missing field and makes the full present value unknown.
Optional `peak_demand_kw`, `demand_usd_per_kw_month`, and `billing_months`
are calculated together. Omitting all three intentionally excludes demand
unless included in `other_usd`; supplying only some or setting any to null
records missing fields and makes the full present value unknown. The annual
demand charge is their product, with
`billing_months` an integer from 0 to 12. This represents a single demand
value repeated for those months, not arbitrary monthly peaks or a tariff
calculation; derive the applicable billed demand and months from the tariff.
The report lists years where demand is not separately provided. Avoid counting
a charge in both places. For incomplete optional groups, known operating
components remain available as `known_net_cost_usd`,
`known_present_value_usd`, and `known_present_value_components_usd`; the
corresponding complete total/component and net savings are null, not zero.
Supply separate intervals when the values change; the tool does not calculate
inflation or escalation. Every study year must be covered exactly once. Initial
cost is paid at year 0; annual costs, replacements, and salvage are end-of-year
cash flows. Salvage is entered as a positive amount and subtracted from cost.
Discount rates are decimal fractions (for example 0.03 for 3%) and must exceed
-1. Values and evidence must come from the project and applicable economic
rules, not this example.

Input YAML shape (illustrative values, not project data):

```yaml
study_years: 2
discount_rate: 0.03
dollar_basis: real
evidence: economic basis and discount-rate source
basic_alternative_id: option-a
alternatives:
  - id: option-a
    evidence: equipment and installation estimate
    initial_cost_usd: 100000
    periods:
      - start_year: 1
        end_year: 2
        electricity_kwh: 10000
        electricity_usd_per_kwh: 0.15
        peak_demand_kw: 20
        demand_usd_per_kw_month: 8
        billing_months: 12
        water_m3: 200
        water_usd_per_m3: 3
        wastewater_m3: 80
        wastewater_usd_per_m3: 2
        maintenance_usd: 1000
        other_usd: 0
        evidence: operating assumptions and rates
    events:
      - year: 2
        kind: salvage
        amount_usd: 1000
        evidence: residual-value estimate
```

Events can also use `kind: investment`, `replacement`, or `disposal`; these
are positive costs. Use `events: []` if there are none. For investment after
the base year, use an investment event; for a later service date, explicitly
enter zero or applicable pre-service annual costs in those years. This tool
cannot represent cash flows within a year or automatically align service dates.
Include all applicable costs, replacements, residual values, energy and water
charges, and any project-specific assumptions. Every evidence string should
identify the source and location; the tool does not open or validate it. Its
JSON report retains event and period evidence and returns unrounded decimal
strings for annual and total present values. It also reports discounted
components, including positive salvage before subtraction. If
`basic_alternative_id` names an input alternative. When both costs are complete,
each alternative includes `net_savings_usd` equal to the basic alternative's
cost less its own; negative values indicate extra cost. If either comparison
cost is incomplete, savings are null. This does not identify a compliant or
optimal design. Components omit charges intentionally left unspecified, as
flagged in the report.

The applicable criteria may require a base-design comparison, a construction
period before operating costs, demand charges, replacement and salvage.
Verify them against the project sources. In particular,
this ledger does not derive saturated-exit quantities, automatically apply
the separately calculated UPV/UPV* factors, apply tariff ratchets, or
construct the required workbook. Where published rounded factors govern,
annual discounting of independently supplied escalation inputs may not
exactly reproduce them.

# Federal cooling-system cost comparison

`calculate_federal_cooling_lcc` reads annual scenario reports from
`calculate_york_tower_annual` and a NIST workbook, prices the annual results,
applies DOE factors and compares each listed alternative with the supplied
basic design. Example input (all figures and selectors are illustrative):

```yaml
evidence: economic and project criteria
annual_hours: 8760
water_method: LOSS-FACTOR
water_method_evidence: applicable water-use calculation criteria
factor_request:
  workbook_path: /path/to/annual-supplement.xlsx
  evidence: applicable supplement and water forecast
  start_year: 2
  end_year: 3
  energy_selectors:
    release_year: 2099
    case: example-case
    region: example-region
    division: example-division
    sector: example-sector
    fuel_type: example-fuel
  water_nominal_escalation_rate: 0.04
tariff:
  evidence: electricity tariff, water letter and treatment agreement
  electricity_usd_per_kwh: 0.1
  demand_usd_per_kw_month: 8
  billing_months: 12
  makeup_usd_per_1000_gal: 2
  blowdown_usd_per_1000_gal: 3
  treatment_usd_per_1000_gal: 0.4
basic_alternative_id: basic
alternatives:
  - id: basic
    evidence: basic design investment and annual maintenance estimate
    annual_report_path: /path/to/basic-annual.json
    initial_cost_usd: 100000
    annual_maintenance_usd: 1000
    events:
      - year: 2
        kind: replacement
        amount_usd: 20000
        evidence: replacement estimate and timing
      - year: 3
        kind: salvage
        amount_usd: 5000
        evidence: remaining service life calculation
  - id: option-a
    evidence: alternative investment and annual maintenance estimate
    annual_report_path: /path/to/option-annual.json
    initial_cost_usd: 110000
    annual_maintenance_usd: 800
    events: []
```

For each alternative, the tool checks annual hours and requires a report
using the selected, evidenced water method. It calculates annual electricity energy
and demand charges, makeup and blowdown charges, and treatment cost from
makeup. It applies the electricity factor to the sum of electricity charges,
the water escalation factor to makeup plus blowdown, and the nonfuel factor
to treatment plus annual maintenance. Enter billing months explicitly and
verify that the tariff treatment and any excluded charges are appropriate.
If an annual report is unavailable, omit its `annual_report_path` or set it
to `null`; optionally add `annual_report_missing_reason`. That alternative's
cost is `not_evaluated`, but complete alternatives are still priced. Net
savings remain `not_evaluated` without both the alternative and basic-design
costs. A named report that cannot be read is an error, not a missing-data
fallback. The output path must differ from the input, workbook and annual
report paths.

The factor request uses the same schema and end-of-year conventions as
`calculate_federal_factors`, except that `single_cost_years` is derived from
the events. Every event has an integer year from the base date, no later than
`end_year`, and `kind` of `investment`, `replacement`, `disposal`, or
`salvage`; all amounts are positive and salvage is subtracted. Initial cost
is at the base date. The tool does not generate replacement schedules or
salvage estimates. It assumes the same annual consumption and base-date prices
over the entire operating interval, one electricity escalation factor for
both electricity charges, and one water escalation rate for makeup and
blowdown. It cannot represent varying annual usage, separate water escalation
rates, intrayear events or other recurring costs. The report retains the
factors, tariffs, event evidence and upstream water warnings. Verify the
annual simulations use the same appropriate basis, that any flagged
conditions are resolved, and that inputs cover every relevant cost. Net
savings do not establish feasibility, compliance or the optimal design.

For federal studies, consult [NIST Handbook 135 (2025)](https://doi.org/10.6028/NIST.HB.135e2025),
sections 3.3, 4.3.1 and 4.6, and the applicable annual supplement. The
handbook describes end-of-year discounting as an allowed convention, while
recommending actual timing for individual costs in software analyses; it also
distinguishes water supply from disposal costs. The appropriate discount rate,
energy indices, service dates, disposal rates and timing must be established
from the applicable rules and project records. This tool does not establish
federal LCCA compliance or reproduce the full BLCC methodology.

HVAC sizing, simulation review, and spatial coordination are different problem
types. This calculator does not cover them.
