# Civil engineering

Implemented partial tools are grouped in `geotechnical/` (settlement),
`earthworks/` (fill compaction), `site_layout/` (site and IFC reviews),
and `construction_planning/` (frame programme and temporary works).

## Layered elastic footing settlement

`review_layered_settlement` integrates the caller-supplied rectangular 2:1
stress distribution `Q / ((B + z)(L + z))` with `strain = stress / Es`. Depths
are measured below the footing bearing surface in ft, loads are net service
loads in kip, and moduli are ksf. Specify the project integration depth as
the greater of `minimum_depth_ft` and `width_depth_factor * width_ft`; each
layer's bottom is cumulative. A profile that does not reach that depth leaves
the complete settlement null, but the contribution through the known profile
depth is reported as `settlement_lower_bound_in`. This lower bound can establish
a limit exceedance, never a pass; adjacent-pair comparisons remain inconclusive.
Layers are integrated using
uniform depth increments of `step_ft` (the last may be shorter). Each
increment uses the modulus at its midpoint; a midpoint exactly on an
interface uses the lower layer.
If one footing's `net_service_load_kip` is omitted or null, other footing
settlements and complete adjacent pairs are still calculated. That footing's
settlement and integrated layer contributions remain null; geometry-only
checks such as pier area replacement can still run, but its load-dependent
checks are not evaluated. Its missing load is listed in `missing_inputs`.

```yaml
basis_evidence: "synthetic method and criteria"
minimum_depth_ft: 10
width_depth_factor: 4
step_ft: 0.25
settlement_limit_in: 1
angular_distortion_limit: 0.002
footings:
  - id: F1
    width_ft: 4
    length_ft: 4
    net_service_load_kip: 80
    evidence: "synthetic footing geometry and net load"
    layers:
      - {bottom_depth_ft: 8, modulus_ksf: 200, evidence: "synthetic soil layer"}
      - {bottom_depth_ft: 20, modulus_ksf: 1000, evidence: "synthetic soil layer"}
    improvement:  # Optional, caller-selected aggregate-pier assumptions and criteria
      pier_count: 4
      pier_diameter_in: 12
      treatment_depth_ft: 8
      stress_concentration_ratio: 10
      stiffness_pci: 100
      minimum_area_ratio: 0.2
      maximum_pier_stress_psf: 18000
      evidence: "synthetic pier assumptions and criteria"
pairs: []
```

For optional aggregate-pier treatment, the tool uses the FHWA GEC 13,
chapter 5, section 4.2.3 two-zone approach. The footing's supplied net
service load divided by its area is the assumed applied bearing pressure.
The area ratio is total pier cross-sectional area divided by footing area.
Equation 5-12 gives pier stress `qg = q * ns / (1 + Ra * (ns - 1))`;
Eq. 5-13 gives upper-zone settlement `qg / kg`, or
`qg_psf / 144 / stiffness_pci` inches. The lower zone uses the same
2:1 elastic integration, beginning at treatment depth and ending at the
specified integration depth; increments crossing treatment depth are split.
All integration increments are also split at supplied soil-layer boundaries
before applying each layer's modulus.
The two components are summed and compared to the supplied settlement limit.
For an incomplete profile, the lower-zone result is retained as a known lower
bound while the complete lower-zone value remains null.
Area and pier-stress comparisons use only the supplied criteria. Full soil
profile coverage is still required; an incomplete profile is inconclusive.
Select and substantiate all assumptions and criteria for the actual project.

For adjacent footing reviews, supply `pairs` entries with `first`, `second`,
`spacing_ft`, and `evidence`. Settlement, angular distortion and pier
calculations remain available if their corresponding limits are omitted or
null; missing limit paths are listed in `missing_inputs`, and comparisons
requiring them are `not_evaluated_missing_limit`. An incomplete profile still
prevents a complete settlement or pair distortion result.
The tool does not verify that all footings and
adjacent pairs are supplied, nor account for overlapping pressure bulbs.
It assumes all piers lie wholly within the footing without overlap; it does not
verify pier layout, spacing or treatment depth, bearing, groundwater,
consolidation, reinforcement, wall stability, frost, costs or other design
requirements. Settlement beyond the supplied integration depth is omitted.

## Wall-footing stability

`review_wall_footing_stability` screens three separately supplied load cases.
Use nonnegative force and moment magnitudes in kip and kip-ft, and the footing
width in ft in the direction of the moment. For sliding, supply the effective
compressive normal force for that combination, the interface friction angle,
and the available passive resistance and fraction that may be credited.
For uplift, provide the unfactored dead load, footing and overlying soil
weights separately, the factor applied to their sum, and the upward demand;
do not include the resisting weights in the upward demand. For eccentricity,
the net moment must include all relevant moments about the footing centroid,
and the vertical force must be the corresponding net compression.

```yaml
basis_evidence: "synthetic combinations and criteria"
width_ft: 12
sliding:
  normal_force_kip: 100
  horizontal_force_kip: 50
  friction_angle_deg: 45
  available_passive_force_kip: 100
  passive_fraction: 0.5
  minimum_fs: 2
  evidence: "synthetic sliding case"
uplift:
  dead_load_kip: 100
  footing_weight_kip: 40
  soil_weight_kip: 60
  resistance_factor: 0.6
  upward_force_kip: 40
  minimum_fs: 2
  evidence: "synthetic uplift case"
eccentricity:
  vertical_force_kip: 120
  net_moment_kip_ft: 240
  maximum_width_fraction: 0.1666666667
  evidence: "synthetic service case"
```

The tool calculates sliding resistance as `N tan(delta) + fraction * passive`,
uplift resistance as `factor * (dead + footing + soil)`, and eccentricity as
`net moment / vertical force`. It compares each result with the supplied
criterion. A zero sliding or uplift demand gives a null factor of safety,
not an infinite number or a full design pass.
Omitted or null cases and numerical inputs are listed in `missing_inputs`
records with their `path`, omitted/null `state`, and dependent result in
`required_for`. Available resistance components and other independent cases
still run. The sliding and uplift results include `known_resistance_subtotal_kip`
for resistance contributions computable from available inputs. This subtotal is
not a complete resistance: missing inputs keep the full resistance, factor of
safety and dependent comparison unavailable (`not_evaluated`).

Choose and substantiate all combinations, criteria, force directions and soil
parameters from the governing project documents. This partial screen does not
derive the loads, weights, moments or soil resistance; it does not check
bearing, overturning equilibrium, settlement, concrete strength, reinforcement,
drainage, seismic effects or other failure modes, and is not design approval.

## Spillway freeboard and weir screen

`review_spillway` compares a supplied routed stage to the caller's freeboard
and, conditionally, uses `Q = C L H^1.5` in US customary units. It also checks
whether any positive-flow head can fit between crest and berm while retaining
the supplied freeboard. It does not derive the design flood or route it.

```yaml
basis_evidence: "synthetic drawing, flood model and criteria"
crest_elevation_ft: 100
berm_elevation_ft: 102
crest_length_ft: 20
weir_coefficient: 3
required_freeboard_ft: 1
routed_wsel_ft: null
design_flow_cfs: null
flow_basis: unknown
flow_basis_evidence: "synthetic scenario without established discharge"
```

Omitted or null crest length, weir coefficient, freeboard requirement, routed
water surface or design discharge are listed in `missing_inputs` records with
their `path`, omitted/null `state`, and `required_for` result. Available
independent geometry remains reported; dependent comparisons are inconclusive.
Verify
coefficient applicability and datum. This does not assess tailwater,
submergence, approach velocity, apron protection, downstream conveyance,
adopted criteria or approvals. A stage/capacity comparison is not a design.
The optional `flow_basis` and `flow_basis_evidence` may both be omitted to
leave the basis unknown. If either is supplied or null, a missing counterpart
is listed in `missing_inputs`. Use `spillway_discharge` only for an explicitly
supported spillway discharge at the supplied stage, `basin_inflow` for incoming
flow, or `unknown`. A comparison requires both a `spillway_discharge` basis and
its evidence; otherwise the conditional capacity remains available but the
flow comparison is inconclusive. This intentionally changes legacy inputs: a
flow without a declared and evidenced basis no longer receives a capacity
comparison. Do not equate inflow, controlled outlet release and emergency
spillway flow or infer overtopping without routing. The positive-flow
freeboard check assumes the supplied criterion applies at the spillway flow
stage; verify the event and criterion independently.

## Excavation plug uplift

`review_excavation_uplift` compares a uniform soil plug's factored weight with
confined-water pressure at the aquifer top. The YAML input and JSON output paths
must differ. All elevations are feet on one verified vertical datum; weights
are pounds per cubic foot. Enter the project-specified resistance and safety
factors, not assumed universal values.

```yaml
basis_evidence: "synthetic project criteria and source locations"
excavation_elevation_ft: 106
aquifer_top_elevation_ft: 100
plug_unit_weight_pcf: 120
water_unit_weight_pcf: 62.4
resistance_factor: 0.9
required_factor_of_safety: 1.5
scenarios:
  - {id: design, head_elevation_ft: 106.5, evidence: "synthetic design head"}
  - {id: trigger, head_elevation_ft: 107, evidence: "synthetic trigger"}
  - {id: unknown, head_elevation_ft: null, evidence: "head not established"}
```

For each supplied head the tool computes uplift as water unit weight times the
positive height of head above the aquifer top. It compares factored plug
weight to uplift and reports the limiting head for the supplied safety factor.
At or below aquifer top, the output reports zero pressure **in this simplified
model**, rather than an infinite numeric factor of safety. Omitted or null
scenario heads and global numeric inputs are listed in `missing_inputs` records
with their path, omitted/null state, and dependent result. Missing scenario
heads remain inconclusive while other scenarios run. The calculated limit is
not an operating trigger. Scenario pressure can still be calculated from known
head, aquifer elevation and water unit weight when plug-resistance inputs are
incomplete; dependent factors, limits and comparisons remain inconclusive.

This assumes a uniform intact plug and a drained excavation; it does not verify
source evidence, pumping, monitoring, seepage, piping, wall and anchor
capacity, adjacent structures, stability by other mechanisms, or excavation
safety. A comparison is not approval.

## Excavation support arithmetic

`review_excavation_support` screens a caller-selected anchor reaction and bond
calculation and reports whether the toe extends below the assumed resistance
layer. Input is YAML and output is JSON; they must be different paths.

```yaml
basis_evidence: "synthetic drawing, load and anchor calculations"
excavation_elevation_ft: 106
toe_elevation_ft: 99.5
assumed_resistance_layer_bottom_ft: 100
anchor_elevation_ft: 125.5
anchor_angle_deg: 20
free_length_ft: 25
bond_length_ft: 24
anchor_spacing_ft: 6
hole_diameter_in: 6
bond_stress_psi: 20
required_bond_factor_of_safety: 1.5
driving_load_lb_per_ft: 19610
unfactored_passive_load_lb_per_ft: 16211
passive_factor_of_safety: 1.5
undrained_strength_reference:
  adopted_psf: 1400
  reference_min_psf: 900
  reference_max_psf: 1100
  evidence: "synthetic comparable clay strength records"
undrained_clay_toe_model:
  shear_strength_psf: 1400
  vertical_overburden_psf: 3106
  driving_moment_ft_lb_per_ft: 237293
  required_factor_of_safety: 1.5
  evidence: "synthetic uniform undrained clay analysis"
```

The assumed horizontal anchor reaction is the positive part of driving load
minus unfactored passive load divided by its safety factor; the axial anchor
load uses the supplied spacing and angle below horizontal. Bond capacity uses
the cylindrical hole perimeter, bond length and supplied bond stress. The tool
also reports bond start/end elevations and depth below the assumed soil layer.
If driving load, passive load or its safety factor is unavailable, omit that
field or set it to `null`. The report lists the missing inputs, retains
independently calculable geometry and bond capacity, and leaves dependent
reaction and bond comparisons inconclusive. Each record identifies its `path`,
whether the value was `omitted` or explicitly `null`, and the result it blocks
in `required_for`.
Bond stress and required bond factor may also be omitted or set to `null`.
Missing bond stress leaves capacity unavailable but preserves the anchor-load
calculation; missing required factor preserves capacity and factor of safety,
but leaves the bond comparison inconclusive.
If the toe extends below that layer, bond comparison is inconclusive because
the supplied passive reaction may be inappropriate. The optional
`undrained_strength_reference` compares an adopted strength with a
caller-supplied range for the same soil and strength basis. A value outside
that range makes the bond comparison inconclusive pending review; it does not
by itself prove the adopted value invalid. The tool does not verify the range,
its comparability, or how the strength relates to the supplied passive load.
Omitting it preserves the prior conditional comparison.

The optional `undrained_clay_toe_model` independently screens a specified
uniform net clay pressure `4su - vertical_overburden` over the embedment in
the assumed layer. It reports the clay contribution and moment about the
anchor, divided by the caller-supplied driving moment about that same anchor.
Omitted or null toe-model inputs are listed in `missing_inputs`; available
pressure, resistance and moment are retained, and dependent comparisons
remain inconclusive without blocking the separate anchor/bond check. These
records use the same `path`, `state`, and `required_for` fields.
It is a sensitivity calculation, not a recalculation of the passive load used
for the separate anchor/bond check. If the toe crosses the layer bottom, the
reported clay contribution excludes the other stratum and the toe comparison
is inconclusive. A nonpositive net pressure or no clay embedment is also
inconclusive. A declared strength range is checked against the toe-model
strength. Verify formula applicability, inputs, loading and the passive
reaction used in each check; this is not a full wall equilibrium analysis.
The tool does not verify mobilization, soil, anchors, seepage, nearby
structures or approve excavation.

## Footing stress and staged consolidation

`review_footing_stress` calculates vertical stresses at caller-selected
locations by superposing uniformly loaded, axis-aligned rectangular
footings on a common base. The model assumes a homogeneous, isotropic,
linear-elastic half-space. Coordinates, dimensions and depths are in feet;
net bearing pressures and resulting stresses are in psf. The calculation
integrates the Boussinesq point-load solution over each rectangle (see
[Newmark, University of Illinois, 1935](https://vulcanhammer.net/wp-content/uploads/2022/05/newmark-1935-circ24.pdf)).
The caller must substantiate the geometry, common bearing elevation, net
pressure distribution, load basis and method applicability; no source is
opened or verified. Other footings and loads not in the supplied schedule are
not included. It is not a foundation design or approval.

```yaml
basis_evidence: "synthetic uniform-pressure half-space assumption"
footing_schedule_evidence: "synthetic plan"
load_basis: "design service net"
load_basis_evidence: "synthetic load schedule"
required_footing_ids: ["F1", "F2"]
footings:
  - id: "F1"
    center_x_ft: 0
    center_y_ft: 0
    width_ft: 10
    length_ft: 8
    net_pressure_psf: 3000
    evidence: "synthetic dimensions and pressure"
  - id: "F2"
    center_x_ft: 20
    center_y_ft: 0
    width_ft: 8
    length_ft: 10
    net_pressure_psf: 2500
    evidence: "synthetic dimensions and pressure"
points:
  - id: "beneath F1"
    x_ft: 0
    y_ft: 0
    depth_below_base_ft: 12
    evidence: "synthetic point and depth"
```

The report lists each calculable footing contribution and, only when every
declared footing has complete geometry and net pressure, their total. Missing
footings, pressures and geometry are listed separately and do not become zero;
`known_contribution_subtotal_psf` sums only listed contributions and is null
when no contribution can be calculated. It is not a complete total when any
declared footing input is missing.
`missing_geometry_fields` identifies the unavailable dimensions or coordinates
for each affected footing. Overlap is checked between footings with complete
geometry; an incomplete footing's overlap cannot be checked. Detected overlaps,
unsupported numerical ranges and zero depth are rejected. The declared schedule
may itself omit important loads; a calculated total does not prove completeness.

`review_staged_consolidation` is a conditional one-dimensional linear
time-response model. It assumes instantaneous positive stress increments,
uniform initial excess pore pressure, constant compressibility and `cv`, and
unchanged single- or double-drainage boundaries across all stages. It linearly
superposes caller-supplied **ultimate primary settlement increments**, not
raw stress increments. The positive stage stress increases must represent a
uniform initial excess pore-pressure increase through the layer. The helper
requires the known settlement-to-stress ratios of supplied stages to agree
within 0.1%, consistent with its constant-compressibility assumption, but does
not independently derive or verify those values. An independently justified linear model and dated,
quantified stages are required; do not apply this superposition as a general
solution for nonlinear or stress-dependent consolidation. The caller must
verify that each increment corresponds to its stress, loading history and
footing. For the 1-D assumptions and drainage path, see
[University of the West of England, Consolidation](https://environment.uwe.ac.uk/geocal/SoilMech/consol/soilcons.htm).

```yaml
model_evidence: "synthetic constant linear model"
layer_thickness_m: 2
coefficient_of_consolidation_m2_per_day: 0.00848
soil_evidence: "synthetic soil values"
drainage: double
drainage_evidence: "synthetic boundary"
history_basis: design_scenario
history_evidence: "synthetic schedule"
history_complete: true
required_stage_ids: ["S1"]
stages:
  - id: "S1"
    date: "2025-01-01"
    stress_increase_kpa: 10
    stress_evidence: "synthetic stress increment"
    ultimate_primary_increment_mm: 10
    increment_evidence: "synthetic linear settlement increment"
assessment_dates: ["2025-04-11"]
```

`history_basis` is `actual`, `design_scenario`, or `unknown`. A complete
history cannot have an unknown basis; when the history is declared incomplete
or a declared stage is missing, `primary_settlement_mm` remains null. Any
supplied stages are still calculated individually and summed as
`supplied_stage_subtotal_mm`; this is only a subtotal for those stages, not an
estimate of the complete history. Stage dates, increments and their evidence
may also be omitted or null; `missing_stage_inputs` lists the missing paths.
The report also provides structured `missing_inputs` records with each path,
whether the value was omitted or null, and the calculation or completeness
decision that depends on it. A required stage with no supplied record appears
there as well as in `missing_stage_ids`. The legacy `missing_stage_inputs`
path list remains for compatibility.
Available dates still produce time factors and degrees of consolidation, and
available dated settlement increments produce conditional contributions.
Their subtotal excludes unavailable contributions and is null if none can be
calculated. The complete-history result remains null until every declared stage
and its inputs and evidence are supplied. A complete declaration is not
independently checked. The model uses `Hdr = H` for
single drainage and `H/2` for double drainage, with `Tv = cv * elapsed_days /
Hdr²`. Use consistent units: `1 cm²/s = 8.64 m²/day`. It does not derive staged
loads, infer time-to-limit or stabilization, handle unloading, gradual loading,
variable properties, secondary compression, or align predictions with an
observed monitoring baseline.

## 1-D primary clay consolidation settlement

`check_clay_settlement` (`geotechnical/geotechnical_checks.py`) estimates 1-D
primary consolidation settlement for a single footing or point. The caller
must provide evidence-backed soil parameters and per-layer stress increases.
It can report primary settlement when its comparison limit is absent; the limit
comparison is not assessed until the limit, its evidence, and its numeric
provenance are all supplied. Evidence references are recorded but are not
independently validated.

```yaml
basis_evidence: "synthetic geotechnical report and settlement basis"
settlement_limit_mm: 25.0
settlement_limit_evidence: "synthetic project settlement criterion"
numeric_provenance:
  settlement_limit_mm:
    source_file: "geotechnical_report.pdf"
    locator: "section 4.2"
    reported_value: 1.0
    reported_unit: "in"
    used_value: 25.4
    used_unit: "mm"
    conversion: "1.0 in * 25.4 = 25.4 mm"
layers:
  - name: "Clay Layer 1"
    thickness_m: 3.0
    initial_void_ratio: 0.92
    compression_index: 0.30
    recompression_index: 0.05
    initial_effective_stress_kpa: 90.0
    preconsolidation_stress_kpa: 120.0
    stress_increase_kpa: 43.0923
    compression_method: "piecewise"
    compression_method_evidence: "synthetic geotechnical basis"
    numeric_provenance: { ... }
```

For these partial-input reports, each `missing_inputs` record identifies a
`path`, whether the value was `omitted` or explicitly `null`, and the
`required_for` result. Explicit zero remains a supplied value where the
calculation permits it; invalid present values are rejected.

Every numeric input requires a `numeric_provenance` record. It identifies the
source file and page/sheet/cell locator, the value and unit as reported, the
value and unit used by the calculation, and either `none` or a description of
the conversion. When units are unchanged, the reported and used values must
match. The tool also checks that the recorded used value matches the actual
calculation input and preserves these records in its report. For differing
units, it checks the reported-to-used conversion against supported factors with
a 0.1% relative tolerance; unsupported or incompatible units are rejected.
Supported units include m/mm/cm/ft/in for lengths, Pa/kPa/MPa/psf/psi/ksf/ksi,
kgf/cm^2 and bar for pressures, and dimensionless values. The conversion note
is not parsed, and the tool does not open or verify source documents, so
reviewers must still check the cited material and conversion note.

For example, a layer's `numeric_provenance` can include:

```yaml
numeric_provenance:
  stress_increase_kpa:
    source_file: "geotechnical report.pdf"
    locator: "page 31, table 5"
    reported_value: 900
    reported_unit: "psf"
    used_value: 43.0923
    used_unit: "kPa"
    conversion: "900 psf * 0.0478803 = 43.0923 kPa"
```

For values already in the calculation units, set `reported_value` and
`used_value` to the same value and `conversion` to `"none"`, except for a
documented monitoring sign conversion described below.

Each layer must state a `compression_method` and cite why that method applies:

- `piecewise` uses logarithmic recompression with `Cr` up to preconsolidation
  stress, then virgin compression with `Cc`.
- `project_virgin_after_preconsolidation` uses `Cc` from the initial stress
  when the final stress exceeds preconsolidation stress. Use it only when the
  cited project basis explicitly calls for that treatment.

Both use the one-dimensional void-ratio/effective-stress relationship and
report end-of-primary settlement; neither estimates when that settlement
occurs. The output comparison is for the primary-consolidation component
against the supplied total-settlement limit, not a check of total settlement.

## Multi-footing settlement and monitoring review

`check_footing_settlement_review` combines supplied immediate and
calculated primary-settlement components for each required footing (see the
`numeric_provenance` and `compression_method` conventions in
`check_clay_settlement` above). It
compares supplied footings, adjacent pairs, and monitoring point IDs against
the expected lists and evidence supplied from project schedules. It compares
the supplied adjacent pairs against total, differential, and optionally
angular-distortion criteria, and summarizes rates from supplied dated
monitoring readings (`YYYY-MM-DD`; positive settlement is downward).

```yaml
basis_evidence: "synthetic footing schedule, geotech report and monitoring log"
required_footings: ["F-1", "F-2"]
required_footings_evidence: "synthetic footing schedule"
required_pairs: [["F-1", "F-2"]]
required_pairs_evidence: "synthetic structural plan"
required_monitoring_points: ["MP-1"]
required_monitoring_points_evidence: "synthetic monitoring schedule"
total_settlement_limit_mm: 25.0
differential_settlement_limit_mm: 12.5
criteria_evidence: "synthetic settlement limits"
numeric_provenance: { ... }
footings: []
adjacent_pairs: []
monitoring_points: []
```

Missing
or unexpected schedule entries and missing footing calculations are reported
as `incomplete`, never treated as zero. Monitoring summaries do not determine
whether settlement has stabilized.
Combining immediate and primary components assumes they are distinct and use
compatible footing and load bases; the helper cannot verify that assumption.
Numeric provenance is required for supplied criteria, immediate-settlement
values, pair spacings, monitoring readings, and layer inputs.
Total and differential settlement limits and their evidence can be omitted
independently. Provenance may be omitted for a supplied criterion; provenance
without a corresponding criterion value is rejected. The report still
calculates available footing components, combined settlements, pair
differences, and monitoring rates; it marks only comparisons that depend on
the missing criterion or provenance as not assessed. A supplied invalid limit
still raises an input error.

For each footing with layer calculations, declare `stress_scope` with `kind`, `evidence`,
`load_basis`, and `load_basis_evidence`. With `kind: footing`, include the
matching `footing_id`; with `kind: point`, include a `location`. A value scoped
to a separate point is not used to calculate that footing's primary or total
settlement. An omitted scope makes that footing's primary, combined and
differential calculations incomplete; this intentionally changes legacy
behavior, which accepted an unscoped stress. The helper does not establish that the cited scope applies, that neighboring
footing effects are included, or that stress and immediate settlement use the
same load basis. Distinguish design service loads from actual construction loads.

Optionally supply `required_monitoring_mappings` as entries with `point_id`,
`footing_id`, and `evidence` from the mapping schedule. The tool flags missing
or mismatched mappings against the supplied monitoring points. It compares
caller declarations; it does not open or authenticate the source schedule.

Optionally describe `staged_load_history` with `availability`
(`qualitative_only`, `dated_quantitative`, or `unknown`) and `evidence`.
This is a caller declaration, not a verification of load records. The review
does not accept load increments or calculate staged/time-dependent settlement,
even when quantitative records exist; it explicitly reports that limitation.

For a source using negative values for downward movement, keep the original
signed value in the reading's `numeric_provenance`, set
`reported_sign_convention: negative_downward`, and cite the source's sign
convention in `sign_convention_evidence`. Describe both sign reversal and any
unit conversion in `conversion`; `cumulative_downward_settlement_mm` and
`used_value` remain nonnegative millimetres. For example, a source value of
-0.61 in is used as 15.494 mm, with conversion `-1 * in * 25.4 mm/in`.
Both sign fields are optional together for existing positive-downward inputs.
They may also explicitly specify `positive_downward` with its evidence. A
positive source value under `negative_downward` represents upward movement and
is rejected, not converted to downward settlement. The tool does not verify
the cited sign convention or interpret uplift.

Optionally, provide `monitoring_comparisons` entries with `point_a`,
`point_b`, `date` (`YYYY-MM-DD`), `pair_evidence`, and
`common_baseline_evidence`. The points must be in the required monitoring
schedule, and the helper compares only readings on the specified date; missing
readings are reported rather than assumed. It reports the absolute observed
difference, not a limit check or prediction. The cited point relationship and
compatible baseline must be verified independently. Quote the date in YAML,
for example `date: "2025-01-11"`.

Neither helper derives footing stress distribution or adjacency, checks the
completeness of the source schedules or source records, assesses secondary
compression or remaining settlement, or establishes foundation adequacy. The
multi-footing helper only checks list completeness against the expected lists
it receives. Even with complete inputs, the review result is `partial`, not a
design approval or compliance clearance.

For settlement deliverables, show the applicable equations, numerical
substitutions, units, results, and source locations for inputs and methods.
Address each requested criterion, including differential settlement where
required; identify missing evidence when a criterion cannot be assessed.
Distinguish measured settlement and interval rates from predicted settlement
and future behavior. Do not infer a cause, stabilization, or time to a limit
without supporting evidence.

## Fill compaction acceptance

`check_fill_compaction_acceptance` compares supplied field density and
moisture readings with criteria entered from cited project records. For each
fill lot, provide its reference material source and Proctor method, maximum dry
density, minimum relative compaction, explicit absolute moisture limits or the
Proctor optimum and specified moisture offsets (in percentage points), and
field test methods allowed by the project. Provide the areas of
each scheduled lot/lift. When the specification states sampling frequency,
supply its maximum area per test, minimum tests per lift, or both, with
evidence for each; the tool calculates the required count and checks it
against distinct locations matching the scheduled lot and lift. Repeated
records at one location do not increase the sampling count. The tool does
not assume a standard, threshold, moisture tolerance, or sampling frequency.
Field and reference dry densities must use the same stated unit; the tool does
not convert density units.

Relative compaction is calculated as field dry density divided by the lot's
maximum dry density, times 100. A field test is not compared to that lot's
density criterion when its material source differs from the lot reference,
when density units differ, or when its reported Proctor method differs without
the explicit reassessment evidence described below. Expected
test IDs, lot IDs, lift IDs, and each scheduled test's lot/lift/location are
entered from cited schedules; missing, unexpected, or mismatched entries are
reported and are not inferred. If no independent test schedule is available,
an empty `required_tests` list reports coverage as not assessed rather than
treating report entries as scheduled locations. A lot outcome remains
unassessed when its lift schedule is empty or a supplied test references a
lift outside that schedule.

When a field report used a different Proctor method, a test may include
`reassessment_evidence` citing independent support for comparing its raw
reading against the lot's selected reference. With matching material source
and density units, the tool then reports that recalculation with
`comparison_basis: reassessed_against_lot_reference`. The original method
mismatch remains flagged and the overall review incomplete; the evidence is
not authenticated. The moisture criterion is not assessed when the material
source is missing or differs from the lot reference.

The review checks only these recorded criteria. It does not assess test
frequency if its criteria or lift areas are unavailable, lift thickness,
required test-strip approval, acceptance of each lift before the next, subgrade
preparation, proof-rolling, other construction hold points, authenticity of
source records, whether testing preceded completion of the work it represents,
or overall specification compliance. These prerequisites are
not treated as passed. Even complete results do not constitute formal material
acceptance or engineering approval.

Civil site grading, drainage, and comprehensive construction-method checks
remain unimplemented. Limited frame programme and temporary-works reviews are
described below.

## Rigid mat and equipment pad foundation

`check_mat_foundation` checks a rigid rectangular mat or equipment pad
foundation on an elastic Winkler soil bed for:
- biaxial bearing pressure (exact full-contact inside the kern, closed-form
  uniaxial uplift, and 40×40 numerical cracked-base equilibrium for biaxial
  partial contact) and minimum contact area,
- overturning, sliding, and optional groundwater buoyancy (`submerged_depth_ft`,
  `min_buoyancy_fs`, and `load_height_above_base_ft`) factors of safety per load case,
- concrete-to-equipment mass ratio (`W_mat / W_equip_operating`), and
- uncoupled vertical and rocking rigid-body natural frequencies vs. operating
  RPM/Hz resonance avoidance bands (`dynamic_kz_pci` + `operating_rpm` or
  `operating_hz`).

Input is YAML and output is JSON (`input_path` and `output_path` must differ).

```yaml
foundation_id: GEN-MAT-1
evidence: "synthetic mat geometry, geotech bearing and equipment loads"
length_x_ft: 40.0
width_y_ft: 14.0
thickness_ft: 3.5
q_allow_ksf: 3.0
equip_operating_weight_kip: 110.0
equip_dry_weight_kip: 85.0
min_mass_ratio: 2.5
friction_mu: 0.45
min_overturning_fs: 1.5
min_sliding_fs: 1.5
min_contact_pct: 75.0
dynamic_kz_pci: 200.0
operating_rpm: 1800
resonance_avoidance_band: [0.7, 1.3]
load_cases:
  - {id: operating_gravity, include_mat_weight: true, P_additional_kip: 110.0}
  - {id: seismic_dry, include_mat_weight: true, P_additional_kip: 85.0, Mx_kip_ft: 450.0, My_kip_ft: 300.0, Vx_kip: 45.0, Vy_kip: 30.0, q_allow_factor: 1.33}
```

Flexible mat bending/punching shear, differential settlement, coupled dynamic
damping, frost depth, and reinforcement design require independent verification.

## Drilled pier / shaft lateral embedment (IBC & Broms)

`check_drilled_pier_lateral` provides three foundation blocks (supply at
least one): `ibc_embedment` (IBC §1807.3.2.1 nonconstrained Eq. 18-1 and
§1807.3.2.2 constrained Eq. 18-2/18-3 embedment depth with automatic depth
iteration for $S_1$ at $d/3$ or $S_3$ at $d$), `broms_lateral` (Broms 1964
ultimate lateral capacity and max moment for short/long cohesive clay or
cohesionless sand piers, free- or fixed-head), and `axial_capacity` (FHWA
GEC-10 $\alpha$- and $\beta$-method layered axial skin friction, end bearing,
and buoyant uplift capacity).

```yaml
pier_id: SCR-P1
evidence: "synthetic pier geometry and soil lateral bearing parameters"
ibc_embedment:
  diameter_ft: 2.5
  lateral_load_lb: 3500.0
  load_height_ft: 8.0
  S_rate_psf_per_ft: 150.0
  constrained: false
  provided_depth_ft: 12.0
broms_lateral:
  soil_type: cohesionless  # or cohesive (with cu_ksf)
  head_condition: free     # or fixed
  diameter_ft: 2.5
  embedment_ft: 12.0
  load_height_ft: 8.0
  gamma_eff_kcf: 0.120
  phi_deg: 32.0
  My_pier_kip_ft: 180.0
  P_demand_kip: 3.5
  safety_factor: 2.0
```

Layered soils, group shadowing, lateral deflection ($p$-$y$ curves), axial skin
friction/end bearing, and RC shaft reinforcement require separate verification.

## Looped and branched pipe-network hydraulics

`solve_pipe_network_hydraulics` solves steady-state Hazen-Williams or
Darcy-Weisbach pipe networks for node HGL, residual pressures, pipe flows, and
velocities, and optionally runs an automatic **N-1 single-pipe break**
(closed sectional valve) contingency sweep (`run_n_minus_1_breaks: true`).
Optional `fluid_sg` scales gauge pressures for brine/glycol, and pipes accept
optional `check_valve: true` and 3-point booster/fire-pump curves
(`pump_shutoff_head_ft`, `pump_design_flow_gpm`, `pump_design_head_ft`).

```yaml
network_id: FIRE-LOOP-1
evidence: "synthetic pipe layout and fire demand"
method: hazen_williams  # or darcy_weisbach
default_C_hw: 120.0
min_residual_pressure_psi: 20.0
max_velocity_fps: 15.0
run_n_minus_1_breaks: true
nodes:
  - {id: SRC, elevation_ft: 100.0, fixed_pressure_psi: 80.0}
  - {id: N1, elevation_ft: 102.0, demand_gpm: 0.0}
  - {id: N2, elevation_ft: 105.0, demand_gpm: 1500.0}
  - {id: N3, elevation_ft: 101.0, demand_gpm: 0.0}
pipes:
  - {id: P1, from_node: SRC, to_node: N1, length_ft: 600, diameter_in: 10}
  - {id: P2, from_node: N1, to_node: N2, length_ft: 500, diameter_in: 10}
  - {id: P3, from_node: SRC, to_node: N3, length_ft: 650, diameter_in: 10}
  - {id: P4, from_node: N3, to_node: N2, length_ft: 550, diameter_in: 10}
```

Transient surge, dynamic fire-pump head curves, and PRVs require separate review.

## Stormwater runoff, detention/thermal routing, swales & culverts

`analyze_stormwater_and_hydraulics` provides four blocks (supply at least one):
`runoff` (Rational $Q = C i A$ with optional NRCS TR-55/Kirpich
`time_of_concentration` + `idf_curve`, and SCS/NRCS Curve Number), `detention_routing`
(Modified Puls level-pool routing through a stage-storage table with orifice,
weir and V-notch outlets plus optional thermal mixing/cooling), `open_channel`
(Manning's trapezoidal/swale or partially-full `circular` gravity sewer normal
depth, velocity, Froude, shear stress and Isbash/Shields riprap $D_{50}$), and
`culvert` (FHWA HDS-5 circular or rectangular `box` culvert inlet vs. outlet control).

```yaml
site_id: POND-SWALE-1
evidence: "synthetic basin, swale and culvert geometry"
runoff: {area_acres: 12.0, C_rational: 0.85, intensity_in_per_hr: 4.2, CN: 90, rainfall_P_in: 5.5}
detention_routing:
  dt_min: 5.0
  initial_wsel_ft: 100.0
  top_of_berm_ft: 106.0
  min_freeboard_ft: 1.0
  max_outflow_cfs: 25.0
  stage_storage:
    - {elevation_ft: 100.0, storage_ft3: 0}
    - {elevation_ft: 104.0, storage_ft3: 60000}
    - {elevation_ft: 106.0, storage_ft3: 105000}
  outlets:
    - {type: orifice, invert_ft: 100.0, diameter_in: 15.0, Cd: 0.62}
    - {type: weir, crest_ft: 103.5, length_ft: 10.0, Cw: 3.1}
  inflow_hydrograph_cfs: [0, 12, 30, 42, 32, 18, 8, 2, 0]
  thermal:
    streams: [{id: blowdown, flow_cfs: 0.4, temp_F: 96.0}, {id: storm, flow_cfs: 2.0, temp_F: 72.0}]
    equilibrium_temp_F: 70.0
    surface_area_ft2: 20000.0
    max_discharge_temp_F: 80.0
open_channel: {flow_cfs: 18.0, slope_ft_per_ft: 0.015, manning_n: 0.035, bottom_width_ft: 4.0, side_slope_z: 3.0, channel_depth_ft: 2.0}
culvert: {flow_cfs: 18.0, diameter_in: 24.0, length_ft: 60.0, slope_ft_per_ft: 0.01, max_headwater_ft: 3.5}
```

## Secondary oil/glycol containment, OWS, dewatering & vault buoyancy

`check_containment_and_dewatering` provides `secondary_containment` (SPCC
40 CFR 112 gross/sump/pad/gravel-void capacity vs. largest-unit oil/glycol +
storm rainfall + fire deluge + freeboard, plus optional API 421 oil-water
separator Stokes rise check), `dewatering` (Dupuit-Thiem / Sichardt unconfined
or confined trench inflow, drawdown & settlement screening at offset
observation points, plus sedimentation tank overflow rate, detention time, and
Stokes cutoff particle diameter), and `buoyancy_flotation` (buried detention
vault / wet-well / tank Archimedes uplift FS and ballast/anchor deficit).

```yaml
facility_id: SITE-ENV-1
evidence: "synthetic containment, dewatering and vault buoyancy parameters"
secondary_containment:
  basin_area_ft2: 600.0
  wall_height_ft: 4.0
  sump_volume_ft3: 250.0
  pad_area_ft2: 120.0
  gravel_depth_ft: 0.5
  gravel_void_ratio: 0.35
  largest_unit_oil_gal: 4500.0
  rainfall_in: 6.0
  deluge_gpm: 250.0
  deluge_duration_min: 20.0
  min_freeboard_in: 6.0
  ows: {design_flow_gpm: 50.0, surface_area_ft2: 120.0, volume_gal: 1500.0, oil_sg: 0.88, min_detention_min: 20.0}
dewatering:
  aquifer_type: unconfined
  hydraulic_conductivity_ft_per_day: 25.0
  aquifer_thickness_ft: 30.0
  required_drawdown_ft: 10.0
  excavation_length_ft: 80.0
  excavation_width_ft: 20.0
  observation_points:
    - {id: DUCT-1, distance_from_edge_ft: 25.0, max_drawdown_ft: 8.0, compressible_thickness_ft: 12.0, modulus_Es_ksf: 180.0, max_settlement_in: 0.5}
  sedimentation_tank: {surface_area_ft2: 220.0, volume_gal: 18000.0, min_detention_min: 30.0, target_particle_um: 50.0}
buoyancy_flotation:
  plan_area_ft2: 1200.0
  submerged_height_ft: 8.0
  structure_dead_weight_kip: 420.0
  soil_overburden_depth_ft: 3.0
  soil_submerged_depth_ft: 1.0
  min_buoyancy_fs: 1.25
```

## Mass-grading earthwork balance, ramp slopes & berm stability

`calculate_earthwork_grading` computes cut/fill earthwork balances from `zones`,
2-D `grid` arrays, and/or average-end-area `cross_sections` with shrinkage
(CCY/BCY) and swell (LCY/BCY) factors, haul-off caps, an optional
`solve_balanced_ffe_shift: true` solver for adjustable pads, `slope_checks`
(dock ramps, swales, perimeter tie-ins), and `berm_slope_stability`
(infinite-slope factor of safety).

```yaml
project_id: GRADING-2
evidence: "synthetic topo and FFE zones"
shrinkage_factor: 0.85
swell_factor: 1.25
max_haul_off_bcy: 5000.0
solve_balanced_ffe_shift: true
zones:
  - {id: HALL-A, area_ft2: 100000, existing_elev_ft: 104.0, proposed_elev_ft: 102.0, subgrade_offset_ft: 1.0}
  - {id: YARD, area_ft2: 80000, existing_elev_ft: 100.0, proposed_elev_ft: 101.0, subgrade_offset_ft: 0.5}
slope_checks:
  - {id: DOCK-RAMP, start_elev_ft: 102.0, end_elev_ft: 98.0, horizontal_length_ft: 60.0, max_slope_pct: 8.0}
berm_slope_stability: {slope_ratio_h_to_v: 2.5, phi_deg: 32.0, cohesion_psf: 100.0, min_fs: 1.5}
```

## Heavy-duty pavement subgrade (AASHTO 1993) & crane-pad bearing

`check_pavement_and_crane_bearing` provides `pavement_subgrade` (CBR log
undercut screening, PCA/MEPDG $M_R$ and $k$ correlations, Traffic Index ↔ ESAL
conversion, and AASHTO 1993 rigid slab thickness or flexible Structural Number)
and `crane_pad` (outrigger-mat or eccentric crawler-track ground-bearing
pressure, 2:1 surcharge at buried utilities, excavation exclusion setback, and
2-D boom-to-obstacle clearance).

```yaml
site_id: APRON-LIFT-1
evidence: "synthetic CBR logs, traffic and crane chart parameters"
pavement_subgrade:
  pavement_type: rigid  # or flexible
  cbr_tests: [{id: S1, cbr: 8.0}, {id: S2, cbr: 3.5}]
  min_cbr_required: 5.0
  design_cbr: 6.0
  esals_W18: 5000000
  reliability_pct: 90
  Sc_modulus_of_rupture_psi: 650
  J_load_transfer: 3.2
  provided_slab_thickness_in: 9.5
crane_pad:
  crane_type: crawler_track  # or outrigger
  q_allow_psf: 3500
  total_vertical_load_kip: 320
  overturning_moment_kip_ft: 900
  track_count: 2
  track_length_ft: 24.0
  track_width_ft: 3.5
  mat_thickness_ft: 1.0
  buried_utility_depth_ft: 6.0
  max_utility_surcharge_psf: 1200.0
  excavation_depth_ft: 8.0
  edge_distance_ft: 10.0
  boom_clearance: {boom_length_ft: 120, pick_radius_ft: 64, obstacle_distance_ft: 34, obstacle_height_ft: 32, min_clearance_ft: 10}
```

## MSE retaining wall stability (FHWA GEC-11 / Mononobe-Okabe)

`check_mse_wall` checks external static and Mononobe-Okabe seismic
stability (sliding, overturning, eccentricity, Meyerhof uniform bearing) plus
layer-by-layer internal geogrid/steel-strip rupture and pullout resistance,
including optional clogged-drain hydrostatic water height (`water_height_ft`),
FHWA GEC-11 2:1 strip surcharges (`strip_surcharges`), and obstruction splay
coverage ratios (`coverage_ratio` or per-layer `obstruction_width_ft` +
`panel_width_ft`).

```yaml
wall_id: MSE-1
evidence: "synthetic MSE geometry, soils and geogrid layers"
wall_height_ft: 16.0
reinforcement_length_ft: 12.0
reinforced_gamma_pcf: 125.0
reinforced_phi_deg: 34.0
retained_gamma_pcf: 120.0
retained_phi_deg: 30.0
surcharge_psf: 250.0
q_allow_ksf: 4.0
pga_g: 0.25
reinforcement_type: geogrid  # or steel_strip
layers:
  - {id: G1, depth_z_ft: 2.0, spacing_sv_ft: 2.0, T_al_lb_per_ft: 1800}
  - {id: G2, depth_z_ft: 8.0, spacing_sv_ft: 2.0, T_al_lb_per_ft: 1800}
```

## Geohazards: liquefaction, heave/curling/frost & spatial anomaly zoning

`check_geohazards_and_ground_movement` provides `liquefaction` (Boulanger &
Idriss 2014 CPT/SPT triggering, Idriss-Boulanger settlement & Zhang 2004 LDI
lateral spreading), `ground_movement` (expansive-clay swell heave, slab edge
curling, Stefan frost penetration/insulation), and `spatial_anomaly_zoning`
(karst/geophysical anomaly buffers vs. pad polygons + GeoJSON FeatureCollection).

```yaml
site_id: GEO-1
evidence: "synthetic CPT/heave/frost/karst inputs"
liquefaction:
  method: cpt  # or spt
  pga_g: 0.35
  Mw: 7.5
  groundwater_depth_ft: 8.0
  ground_slope_pct: 1.5
  layers:
    - {id: SAND1, depth_ft: 14.0, thickness_ft: 8.0, qc1ncs: 70.0, Ic: 1.9}
ground_movement:
  swell_layers: [{id: CH1, thickness_ft: 4.0, free_swell_pct: 3.0, swell_pressure_ksf: 4.0, overburden_ksf: 0.8}]
  slab_curling: {joint_spacing_ft: 15.0, slab_thickness_in: 8.0, differential_shrinkage_strain: 0.0002, max_curl_in: 0.125}
  frost_depth: {freezing_index_F_days: 1000.0, k_frozen_btu_hr_ft_F: 1.2, dry_unit_weight_pcf: 110.0, moisture_fraction: 0.15, insulation_R_value: 2.0, embedment_depth_ft: 3.0}
spatial_anomaly_zoning:
  no_build_threshold: 500.0
  pin_grout_threshold: 250.0
  anomalies: [{id: A1, x: 50, y: 50, value: 600, buffer_ft: 20}]
  pads: [{id: PAD1, polygon: [[0, 0], [100, 0], [100, 100], [0, 100]]}]
```

## Heavy-haul / fire-lane route clearance & AREMA buried crossings

`check_route_clearance_and_crossing` provides `vehicle_route` (Ackermann
swept-path turning envelope, vertical-curve breakover clearance, overhead-line
sag clearance, grades, hose-reach, and box-culvert multi-axle live-load sweep)
and `buried_casing_crossing` (AREMA Cooper E80 / AASHTO HS20 external loads,
Spangler Iowa flexible deflection, AWWA M11 buckling, wall crushing and Barlow
hoop stress).

```yaml
route_id: ROUTE-XING-1
evidence: "synthetic route geometry and rail casing parameters"
vehicle_route:
  turning_envelope: {vehicle_width_ft: 8.5, wheelbase_ft: 20.0, front_overhang_ft: 6.0, outer_turning_radius_ft: 45.0, available_lane_width_ft: 20.0}
  vertical_curves: [{id: VC1, g1_pct: 4.0, g2_pct: -4.0, curve_length_ft: 100.0, wheelbase_ft: 40.0, ground_clearance_in: 18.0}]
  overhead_crossings: [{id: HV1, attach_height_ft: 36.0, span_ft: 200.0, unit_weight_lb_per_ft: 1.2, tension_lb: 2000.0, vehicle_height_ft: 18.0, min_clearance_ft: 10.0}]
  culvert_axle_check: {clear_span_ft: 12.0, earth_cover_ft: 4.0, axles: [{offset_ft: 0, load_kip: 50}, {offset_ft: 5, load_kip: 50}], moment_capacity_kip_ft_per_ft: 35.0}
buried_casing_crossing:
  outer_diameter_in: 42.0
  wall_thickness_in: 0.625
  cover_depth_ft: 8.0
  soil_unit_weight_pcf: 125.0
  live_load_type: arema_e80  # or aashto_hs20, custom, none
  internal_pressure_psi: 150.0
```

## Process thermal radiation & blast overpressure setbacks

`check_process_hazard_setbacks` provides `thermal_radiation` (API 521 / SFPE
point-source incident flux and minimum standoff radius) and `blast_overpressure`
(Hopkinson-Cranz / UFC 3-340-02 hemispherical TNT-equivalent side-on
overpressure and standoff distance).

```yaml
facility_id: MICROGRID-1
evidence: "synthetic thermal and fuel-mass hazard parameters"
thermal_radiation:
  heat_release_MW: 50.0
  radiative_fraction: 0.30
  transmissivity: 0.85
  thresholds_kw_m2: [1.6, 4.7]
  targets: [{id: HALL-A, distance_ft: 180.0, max_flux_kw_m2: 4.7}]
blast_overpressure:
  fuel_mass_kg: 400.0
  heat_of_combustion_MJ_per_kg: 50.0
  yield_efficiency: 0.10
  thresholds_psi: [1.0, 3.0]
  targets: [{id: HALL-A, distance_ft: 350.0, max_overpressure_psi: 1.0}]
```





