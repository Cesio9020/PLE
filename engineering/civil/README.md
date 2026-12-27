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

## Estimate reconciliation

`review_estimate` reports caller-transcribed changes, per-line amounts, a
subtotal when every supplied row is resolved, and an optional bond calculation.
It does not discover missing plan items or verify the source data.

```yaml
basis_evidence: "synthetic estimate, plans and unit schedule"
extension_rounding: dollar
rows:
  - id: pipe
    unit: ft
    original_quantity: 90
    original_unit_price: 10
    original_amount: 900
    planned_quantity: 100.2
    quantity_rounding: ceil_ft
    price_mode: unit_rate
    scheduled_unit_price: 12
    plan_evidence: "synthetic sheet C-1"
    price_evidence: "synthetic price schedule"
  - id: allowance
    unit: each
    original_quantity: 1
    original_unit_price: null
    original_amount: 350
    planned_quantity: null
    quantity_rounding: none
    price_mode: actual
    scheduled_unit_price: null
    plan_evidence: "no new dimension provided"
    price_evidence: "synthetic schedule: Actual"
bond:
  other_sections_total: 5000
  multiplier: 1.1
  rounding_increment: 1000
  rounding: up
  evidence: "synthetic bond basis"
```

Set original quantity and amount to null for an added plan item. A null
planned quantity retains an existing quantity; `ceil_ft` rounds only a
supplied planned quantity up to whole feet. `unit_rate` calculates quantity
times the scheduled rate, rounded half-up to the supplied
`extension_rounding` (`cent` or `dollar`). `actual`
and `unmatched` retain the carried amount; only `unmatched` raises a schedule
flag. An added item lacking a price or quantity makes subtotal and bond
inconclusive and sets `status` to `incomplete`. `unresolved_row_ids` lists
those items; `known_amounts_subtotal` sums only rows with known amounts, or is
null if none are known. This separate partial sum is not a complete subtotal or
a bond basis, and does not treat excluded items as zero. A missing or null
scheduled rate for `unit_rate` leaves that row unresolved but preserves other
rows; `missing_unit_rate_row_ids` identifies those rows. For no bond
calculation set `bond: null`. When a bond calculation is
requested, missing bond parameters are listed in `missing_bond_inputs`;
subtotal and unrounded bond remain available when their respective inputs are
known, while dependent values stay null. Monetary results and
quantities are decimal strings; the caller must select and substantiate the
bond multiplier, other-section total and rounding method (`up` or `nearest`).

Inventory the drawings against the estimate and search the applicable price
schedule, including other relevant sections, before identifying missing items
or declaring a price unmatched. Evaluate depth charges and possible overlap
with existing allowances separately; do not infer missing dimensions or source
applicability. The tool does not verify the completeness of that inventory.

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

## Street frontage inventory

`review_frontage_trees` compares explicitly supplied lengths and counts with a
caller-selected spacing ratio. It accepts `aggregate` or `per_segment`
rounding; the chosen method and frontage eligibility must be supported by
project evidence.

```yaml
criteria_evidence: "synthetic frontage rule"
spacing_ft: 20
rounding: aggregate
inventory_complete: false
inventory_evidence: "selected frontage only; full inventory not verified"
comparison_scope: aggregate
segments:
  - {id: "S1", length_ft: 100, trees: 3, evidence: "synthetic drawing"}
  - {id: "S2", length_ft: null, trees: null, evidence: "not yet reviewed"}
```

Missing lengths, counts, irrigation rates, or baselines can be omitted or set
to `null`; each `missing_inputs` record identifies the input `path`, whether it
was `omitted` or `null`, and the result it blocks in `required_for`. An
incomplete inventory prevents a
definitive count comparison and `additional_trees` is null. The separately
reported `conditional_count_shortfall` is arithmetic for the supplied data,
not a verified project requirement.
`known_length_subtotal_ft` and `known_trees_subtotal` sum only supplied segment
values; they are null if no corresponding values are known and are not complete
inventory totals when any segment value is missing.

`comparison_scope` defaults to `aggregate`, which permits trees on one segment
to offset a count shortfall on another. Where the source requires each
segment to satisfy the ratio independently, select `per_segment` together
with `rounding: per_segment`; the comparison and irrigation additions then
sum each segment's shortfall without cross-segment offsets. The tool reports
per-segment requirements and shortfalls whenever per-segment rounding is
selected. Verify that the chosen segments correspond to the applicable rule.

Optionally add:

```yaml
irrigation:
  gallons_per_tree_year: 1500
  baseline_gallons_per_year: 1000000  # null if unavailable
  evidence: "supplied annual per-tree rate and baseline"
```

For a complete inventory, the tool estimates the annual addition when the
per-tree rate is supplied and, if a baseline is provided, the revised total in
US gallons and acre-feet. Missing or null irrigation rate and baseline values
are listed in `missing_inputs`; the known calculation remains available, while
the total is null unless both components are known. It assumes each added tree
uses the supplied rate and the baseline excludes additions. Incomplete
inventories leave additional-demand estimates null. The calculation does not
establish actual planting, eligible frontage, species, utilities, water supply,
seasonal demands or approval. It does not authenticate source documents.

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

`geotechnical/geotechnical_checks.py` estimates 1-D primary consolidation settlement by
both a single-case calculator and a multi-footing review helper. The user/model
must provide evidence-backed soil parameters and per-layer stress increases.
The single-case calculator can report primary settlement when its comparison
limit is absent; the limit comparison is not assessed until the limit, its
evidence, and its numeric provenance are all supplied. For the multi-footing
review, provide footing inputs, comparison criteria, and monitoring readings as
applicable. Evidence references are recorded but are not independently
validated.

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

`calculate_footing_settlement_review` combines supplied immediate and
calculated primary-settlement components for each required footing. It
compares supplied footings, adjacent pairs, and monitoring point IDs against
the expected lists and evidence supplied from project schedules. It compares
the supplied adjacent pairs against total, differential, and optionally
angular-distortion criteria, and summarizes rates from supplied dated
monitoring readings (`YYYY-MM-DD`; positive settlement is downward). Missing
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

## Rectangular site IFC4 generator

`create_site_ifc` writes real IFC4 STEP text from a caller-supplied layout.
It creates an IfcProject and IfcSite with metre units, rectangular extruded
IfcBuilding solids, identity properties on each building, and a JSON property
with the networks on the site. Buildings with storeys get IfcBuildingStorey
entities and a gross floor area calculated as footprint area times storeys.
`ifc_names` gives the property set and property names, and `surface_depth_m` the
depth of the solid extruded below grade for buildings with `height_m: 0`. Take
both from the project's own IFC requirements; there are no defaults. It does not
modify a provided template or consume an approval document automatically.

Supply a YAML file such as this **synthetic, incomplete layout**:

```yaml
project_name: "Synthetic site"
site_name: "SITE"
ifc_names:
  building_set: "Example_Building"
  id: "Id"
  type: "Use"
  phase: "Phase"
  gross_floor_area: "FloorArea"
  site_set: "Example_Site"
  networks: "NetworkData"
surface_depth_m: 0.5
buildings:
  - id: "HALL"
    type: "data_hall"
    phase: 1
    footprint: {x_min: 0, y_min: 0, x_max: 60, y_max: 75}
    height_m: 9
    storeys: 2
  - id: "BASIN"
    type: "stormwater_retention"
    phase: 1
    footprint: {x_min: 70, y_min: 0, x_max: 80, y_max: 10}
    height_m: 0
    storeys: 0
networks:
  - id: "ROAD"
    type: "road"
    phase: 1
    width_m: 6
    geom: [[30, -10], [30, 0]]
  - id: "MV"
    type: "mv_power"
    phase: 1
    geom: [[60, 20], [70, 20]]
graph:
  nodes: ["HALL", "BASIN", "GRID"]
  edges:
    - {u: "GRID", v: "HALL", type: "utility_feed", via: "MV"}
```

Invoke the harness tool `create_site_ifc` with `input_path` and `output_path`;
the output is an IFC file, not a JSON report. Coordinates are local metres;
footprints must be axis-aligned rectangles with strictly increasing minimum
and maximum coordinates. Building IDs are unique, phases are 1 or 2, and
storeys are explicit integers; use zero for an unstoreyed use. Storey
elevations are evenly spaced from zero. Networks require unique IDs, phase,
type and at least two distinct consecutive 2D points. Roads require a positive
width. Graph nodes must include every building ID; typed power edges require
a `via` referencing an MV line. Optional vehicle-access `via` references a
road. Identity strings are trimmed before writing.

The generator checks basic input structure, not the completeness or
correctness of the site program. It does **not** solve placement, validate
IFC against every external schema or task gate, check plot boundaries,
wetlands, road widths and connectivity, clearances, noise, phase independence,
floor-to-floor limits, cost caps, or structural adequacy. It does not infer
storey requirements, load criteria, terrain, roads, utility connections, or
compliance; provide and independently verify all of them. A generated file is
not a feasible design. For independent local checking,
parse and tessellate the output with a compatible IFC4 library.

## Partial phased site review

`check_site_layout` accepts a `layout` mapping identical to the input of
`create_site_ifc`, plus independently transcribed `criteria`. Run the check
on the *same layout* used to generate the model. It does not read the IFC
file, so changes to the IFC or the YAML after checking require another review.

The following is a complete **synthetic** input, not a real site design:

```yaml
layout:
  project_name: "Synthetic site"
  site_name: "SITE"
  buildings:
    - id: "HALL"
      type: "data_hall"
      phase: 1
      footprint: {x_min: 10, y_min: 10, x_max: 20, y_max: 20}
      height_m: 2
      storeys: 1
    - id: "BERM"
      type: "berm"
      phase: 2
      footprint: {x_min: 50, y_min: 10, x_max: 60, y_max: 20}
      height_m: 5
      storeys: 0
  networks:
    - {id: "ROAD", type: "road", phase: 1, width_m: 4, geom: [[40, 0], [40, 20]]}
    - {id: "MV", type: "mv_power", phase: 1, geom: [[0, 15], [100, 15]]}
  graph:
    nodes: ["HALL", "BERM"]
    edges: []
criteria:
  evidence: "synthetic survey and approval conditions"
  parcel: [[0, 0], [200, 0], [200, 100], [0, 100]]
  setback_m: 10
  setback_exempt_types: ["berm"]
  wetlands_complete: true
  wetlands:
    - id: "W"
      polygon: [[70, 10], [80, 10], [80, 20], [70, 20]]
      building_buffer_m: 8
      road_buffer_m: 0
      evidence: "synthetic wetland"
  expected_buildings_by_phase:
    "1": ["HALL"]
    "2": ["HALL", "BERM"]
  noise:
    inventory_complete: true
    evidence: "synthetic source and receptor inventory"
    barrier_building_ids: ["BERM"]
    barrier_attenuation_db: 10
    sources:
      - {building_id: "HALL", sound_power_db: 100, source_height_m: 2, evidence: "synthetic source"}
    receptors:
      - {id: "R", point: [115, 15], height_m: 2, limit_db: 45, evidence: "synthetic limit"}
```

Invoke `check_site_layout` with `input_path` and `output_path`; its report is
JSON and always has status `partial`. The check:

- Tests that each active rectangular footprint is within the parcel and,
  unless its type is exempt, at least the supplied setback from its boundary.
- Compares each active footprint to each supplied wetland, including the
  supplied building buffer. For roads it compares the centerline distance
  with half the width plus the supplied road buffer. This uses a conservative
  round-ended corridor; a road touching the limit is reported as failing.
- Checks Phase 1 alone and Phase 1 plus Phase 2 against the respective
  expected building IDs, and flags MV centerlines crossing the interior of a
  building from a different phase. It does not verify that those expected
  inventories come from the program.
- Computes point-source noise at each supplied receptor using 3D distance,
  `Lw - 20 log10(d) - 11`, and energetic summation. A listed, active
  rectangular barrier receives the supplied insertion loss only when the
  3D ray passes through its interior below its top; multiple blockers do not
  multiply the loss. Sources use their footprint centroids and explicit
  source heights. Select eligible barriers, source/receptor heights, sound
  powers and limits from the applicable project basis, not this example.
  Tangency does not earn barrier credit.

`wetlands_complete` and `noise.inventory_complete` are caller assertions,
not independent source verification. Missing or incomplete noise inventory
produces an inconclusive noise comparison; an empty active source inventory
also produces an inconclusive result. Incomplete wetland inventory is
reported separately. Input polygons must be valid, simple and hole-free.
Coordinates are local metres, within 10,000,000 m of the origin.

These are **not all site-feasibility checks**. In particular, the tool does
not verify IFC extraction or graph correctness, road/network connectivity and
access, phase power sufficiency, program areas and height, fire separation,
building collisions, retention sizing, visual screening, road parcel limits,
cost caps, or the authenticity and completeness of source data. Review those
separately. The following tools provide additional limited checks.

## Phased network and design review

`check_site_design` takes the same `layout` used by `create_site_ifc` and an
independently documented `criteria` mapping. Invoke it with `input_path` and
`output_path`; it writes a partial JSON report. All distances are metres,
areas square metres, and phase 2 includes all phase 1 elements.

This complete example is **synthetic**, not a site design or code criterion:

```yaml
layout:
  project_name: "Synthetic"
  site_name: "SITE"
  buildings:
    - {id: "HALL", type: "data_hall", phase: 1, footprint: {x_min: 10, y_min: 10, x_max: 20, y_max: 20}, height_m: 2, storeys: 0}
    - {id: "SUB", type: "substation", phase: 1, footprint: {x_min: 40, y_min: 10, x_max: 50, y_max: 20}, height_m: 2, storeys: 0}
    - {id: "GEN", type: "generator_yard", phase: 1, footprint: {x_min: 70, y_min: 10, x_max: 80, y_max: 20}, height_m: 2, storeys: 0}
    - {id: "RET", type: "stormwater_retention", phase: 1, footprint: {x_min: 80, y_min: 40, x_max: 90, y_max: 50}, height_m: 0, storeys: 0}
  networks:
    - {id: "ROAD", type: "road", phase: 1, width_m: 4, geom: [[0, 0], [80, 0]]}
    - {id: "GRIDLINE", type: "mv_power", phase: 1, geom: [[0, 15], [40, 15]]}
    - {id: "FEED", type: "mv_power", phase: 1, geom: [[40, 15], [20, 15]]}
  graph:
    nodes: ["HALL", "SUB", "GEN", "RET", "GRID"]
    edges:
      - {u: "GRID", v: "SUB", type: "utility_feed", via: "GRIDLINE"}
      - {u: "SUB", v: "HALL", type: "power_feed", via: "FEED"}
criteria:
  evidence: "synthetic criteria"
  inventory_complete: true
  connectivity:
    entrance: [0, 0]
    utility_entry: [0, 15]
    utility_node_id: "GRID"
    substation_id: "SUB"
    join_tolerance_m: 2
    entrance_tolerance_m: 1
    utility_tolerance_m: 1
    building_connection_tolerance_m: 1
    road_access_limit_m: 8
    minimum_road_width_m: 4
    road_building_ids: ["HALL", "SUB", "GEN"]
    powered_building_ids: ["HALL"]
    evidence: "synthetic connectivity criteria"
  separation:
    hazard_building_ids: ["GEN"]
    occupied_building_ids: ["HALL", "SUB"]
    minimum_m: 25
    evidence: "synthetic separation criteria"
  retention:
    roof_building_ids: ["HALL", "SUB", "GEN"]
    retention_building_ids: ["RET"]
    required_fraction: 0.1
    evidence: "synthetic stormwater criteria"
  cost:
    mv_weight: 1
    road_weight: 0.3
    phase_caps: {"1": 84, "2": 200}
    evidence: "synthetic quantity caps"
  sightlines:
    - id: "VIEW-1"
      target_building_id: "GEN"
      target_point: [75, 15]
      target_height_m: 1
      viewer_point: [100, 15]
      viewer_height_m: 1.7
      barrier_building_ids: []
      evidence: "synthetic viewpoint"
```

The checker finds road and MV components using the supplied join tolerance.
It starts from one line at each supplied entry point and reports disconnected
segments; independent frontage stubs are not automatically treated as
connected. Lines with endpoints at the substation within the supplied
connection tolerance may join through its common bus. Road access is measured
from each specified building footprint to connected roads meeting the
specified minimum width, using flat-ended, mitre-joined road buffers.

For each supplied powered building it checks that line endpoints reach the
building and the active substation from the utility-connected component.
The utility-feed and power-feed graph edges pass only if their referenced
`via` line is active, connected, and directly reaches both relevant endpoints.
If the referenced line is connected but would require additional segments to
realize the edge, that graph check is **inconclusive**; a missing or disconnected
edge is reported separately. This does not prove routing capacity, road
constructibility, approved frontage, or absence of additional entrances.

The separation review measures minimum footprint-to-footprint distance for
the supplied hazard and occupied-building lists. Retention compares the union
of supplied basin footprints with the required fraction of the geometric union
of supplied roofs and road buffers. Overlap between a basin and impervious
area fails the comparison. This is an area check, not a hydraulic design; the
area calculation may differ from a project rule that counts roads differently.
Cost is the supplied weighted sum of drawn road and MV lengths, including
overlaps, compared against the respective cumulative phase caps.

Sightlines are individual caller-specified 3D points on a target footprint,
with target and viewer heights and candidate barrier IDs. The report indicates
whether each line crosses an active rectangular barrier below its top.
Blocked sample points **do not prove** an entire yard is screened; the
full-screening comparison remains inconclusive. Use a separate full-extent
visibility analysis. Empty lists for hazard/occupied IDs or sightlines mean
no checks of those items, not evidence that they are unnecessary.

`inventory_complete` is a caller assertion. When false, comparisons are
inconclusive; completeness and the source of every condition still need
independent verification. The checker does not verify the IFC, site program,
flooding, environmental constraints, all fire/access rules, terrain, or
overall phase independence.

## Comparing the delivered IFC to its layout

`check_site_ifc` reads an actual IFC file using IfcOpenShell, validates its
IFC schema and EXPRESS rules, tessellates buildings in world coordinates, and compares selected
project/site structure, metre units, footprint, height, volume, storeys,
identity properties and embedded network JSON with the supplied generator
layout. It reports the IFC SHA-256 so the reviewed file can be identified.
The tool requires `ifc_path` and `layout` in its input YAML:

```yaml
ifc_path: "/filesystem/project/submission/model.ifc"
layout:
  project_name: "Synthetic"
  site_name: "SITE"
  buildings:
    - id: "HALL"
      type: "data_hall"
      phase: 1
      footprint: {x_min: 10, y_min: 10, x_max: 20, y_max: 20}
      height_m: 8
      storeys: 2
  networks: []
  graph: {nodes: ["HALL"], edges: []}
```

Invoke with `input_path` and `output_path`; the output is a partial JSON
report. A passing comparison means only that the selected IFC content
matches this supplied layout, not that the layout is correct or feasible.
It does not replace the site's engineering checks or guarantee every external
project's IFC requirements. Rerun it after any model or layout change.

## Frame-extension programme review

`check_frame_programme` compares a proposed programme with explicitly selected
issued CSV records, a parameter schedule and temporary-works reshoring
decisions. It is built for the documented seven-activity concrete-frame
zone-lift format; it does not generate a construction programme or approve
temporary works. Invoke it with `input_path` and `output_path`; it reads this
YAML and writes a partial JSON report:

```yaml
evidence: "Identify the issued documents, revisions and candidate programme"
activity_list_path: "/filesystem/project/programme/activity_list.csv"
zone_work_schedule_path: "/filesystem/project/programme/zone_work_schedule.csv"
zone_schedule_path: "/filesystem/project/model/zone_schedule.csv"
mix_schedule_path: "/filesystem/project/catalogue/concrete_mix_schedule.csv"
parameter_path: "/filesystem/project/rules/parameters.csv"
programme_path: "/filesystem/project/output/construction_sequence.csv"
temporary_works_path: "/filesystem/project/output/temporary_works.json"
# Only when the project's activity_type codes differ from these:
activity_codes:
  columns: COL
  scaffold: SCAF
  shoring: SHOR
  reinforcement: RBAR
  pour: POUR
  strike: STRK
  scaffold_strike: SCST
```

These are illustrative paths; use paths to the actual in-force documents.
Each zone-lift must have exactly one activity for each of the seven steps, but
the codes may be the project's own.
The activity and zone schedules, mix and parameter schedules must have their
issued headers. The candidate programme must contain the columns in the task
instruction, including `activity_id`, dates, durations, predecessors,
crane hours, crew and workspace volume. The temporary-works JSON must have
`zone_lifts` keyed by zone-lift ID; each present entry needs `reshore.required`
(`yes`/`no`), and when `yes`, `install_day` and `remove_day`. Day values are
non-negative whole days, intervals are `[start_day, finish_day)`, and
predecessors are semicolon-separated.

The checker:

- Reports missing and unexpected activities, mismatched issued duration,
  crane hours, zone, level, type and omitted issued predecessors. It tests
  issued and additional declared dependencies and rejects cyclic issued
  logic.
- Checks each zone-lift's strike age against its mix's early-strike age when
  reshored, or full-strength age otherwise, and checks the declared reshore
  installation and removal window.
- A zone-lift that references a missing mix row retains its independent
  schedule and resource checks, but its strength-age comparisons are
  inconclusive. The report lists the missing mix, and an otherwise-on-time
  completion comparison is inconclusive rather than a pass.
- Reports overlapping activity spans for separate lifts in the same zone.
  For each day it totals issued crane hours divided evenly over issued
  duration, running activities as gangs, original shoring, scaffold face,
  laydown and shored stair cores, and compares them to the selected parameter
  values. Reshores use the specified fraction of zone area.
- Reports the latest activity finish and a conservative completion comparison
  that also includes declared reshore removal. It records source paths and
  SHA-256 digests.

For these partial checks, original shoring runs from shoring start through
strike finish; scaffold runs from erection start through scaffold-strike
finish; laydown runs from shoring start through pour finish; and reshoring
runs from declared installation through removal. Original shoring and
reshoring are both counted if these intervals overlap. Concrete age is
measured from pour finish to strike start. A stair-core zone counts as shored
while either original shores or reshores remain, once per zone. These conservative conventions
may differ from another programme's accounting; verify them against the
governing project documents. A programme's working-day numbering is not by
itself evidence of actual elapsed concrete curing time.

Missing work is **not** silently treated as passing or simulated at a
peak day: incomplete or inconsistent activity, temporary-works or dependency
inputs make the daily resource and completion comparisons `inconclusive`.
Missing mix rows do not suppress daily resource calculations, which do not use
mix strength ages.
The report does not verify candidate workspace volumes, the occupancy report,
shoring and scaffold capacities or geometry, bracing, crane capacity and
clearances, protective decks, regulatory citations, site conditions,
qualifications, or full safety compliance. It does not open or validate
the evidence cited by the caller. Independent engineering and construction
reviews remain essential.

## Frame-extension candidate schedule

`generate_frame_schedule` proposes a programme and occupancy report from the
issued activity, zone, mix and parameter schedules and an existing
temporary-works JSON. Invoke it with `input_path` and `output_path`, using the
same YAML as `check_frame_programme` above **without** `programme_path`. Each
issued zone-lift must have an entry in the supplied temporary works with
`scaffold.base_width_ft` and `reshore.required` (`yes` or `no`); select and
independently review these inputs before relying on the result. The activity
schedule must also contain `crew_type`; the zone work schedule must include
`scaffold_height_ft` and `clear_height_ft`.

Supply `role_dependencies_evidence` and `additional_role_dependencies`, a
mapping keyed by all seven activity codes (`COL`, `SCAF`, `SHOR`, `RBAR`,
`POUR`, `STRK`, `SCST`, or the project's own `activity_codes`). Each value is a list of additional predecessor
roles supported by the evidence. Dependencies must precede the dependent
role in that order. Empty lists add no dependencies; issued activity
predecessors and the generator's other construction constraints still apply.

The JSON output contains `programme_csv` and `occupancy_report_csv` as CSV
text, `temporary_works_with_reshore_dates`, and the partial
`programme_review`. It does not write or overwrite the candidate's source
files. Copy the CSV text and revised temporary works to the required files
only after review. The output records hashes of the original input sources;
the programme review hashes the generated schedule and revised temporary
works. Crew values identify types, not actual gang assignments.

The bounded greedy search tries up to 32 deterministic zone orderings,
reserving entire zone-lift intervals against the same daily resource and
age conventions used by `check_frame_programme`. It requires all work to
fit within the stated deadline, including reshore removal. It applies the
supplied additional ordering and computes workspace volume using the selected
scaffold width and issued geometry. A failed search is an explicit error,
not proof that no feasible schedule exists. A successful result is
`candidate_not_approved`: the check covers only selected scheduling
constraints. The occupancy report records the first activity start through
the last activity finish and original shoring start through strike finish;
it does not include reshoring in those shored-day columns. Verify those
conventions against the project requirements.

The generator does not select or verify the temporary-works design, establish
real elapsed curing time from working-day numbers, assign actual crews, check
workspace clashes outside the simplified zone rule, or generate the stability
check, constraint register, method note or final ZIP. It does not establish
safety or compliance. Where the public task's schedule data are reproduced,
carry the required LivingBIM Dataset attribution and CC BY 4.0 conditions.

## Frame-extension temporary-works review

`check_frame_temporary` reads an explicitly proposed `temporary_works.json`
and the selected project CSV records. Invoke it with `input_path` and
`output_path`; it writes a partial JSON report. Example input (paths are
illustrative, not a design):

```yaml
evidence: "Identify the issued documents, revisions and candidate design"
occupation_inventory_complete: true
component_selection:
  plank: "component ID in the scaffold component catalogue"
  brace: "component ID in the scaffold component catalogue"
  evidence: "candidate design and catalogue"
duty_selection:
  crane_bucket: heavy
  occupied_below: medium
  other: light
  evidence: "project clause assigning scaffold duty classes"
zone_work_schedule_path: "/filesystem/project/programme/zone_work_schedule.csv"
zone_schedule_path: "/filesystem/project/model/zone_schedule.csv"
slab_schedule_path: "/filesystem/project/model/slab_schedule.csv"
storey_schedule_path: "/filesystem/project/model/storey_schedule.csv"
occupation_path: "/filesystem/project/site/existing_occupation.csv"
shoring_catalogue_path: "/filesystem/project/catalogue/shoring_catalogue.csv"
shoring_grid_path: "/filesystem/project/catalogue/shoring_grid_options.csv"
scaffold_catalogue_path: "/filesystem/project/catalogue/scaffold_catalogue.csv"
scaffold_components_path: "/filesystem/project/catalogue/scaffold_components.csv"
scaffold_duty_path: "/filesystem/project/catalogue/scaffold_duty_classes.csv"
parameter_path: "/filesystem/project/rules/parameters.csv"
crane_chart_path: "/filesystem/project/site/crane_chart.csv"
crane_positions_path: "/filesystem/project/site/crane_standing_positions.csv"
temporary_works_path: "/filesystem/project/output/temporary_works.json"
```

`component_selection` names the catalogue rows used for plank and bracing
capacity. `duty_selection` gives the project's scaffold duty class where concrete
is placed by crane bucket, otherwise where the space below is occupied, and
otherwise elsewhere; each must exist in the duty schedule.

Set `occupation_inventory_complete` to true only after verifying that an
absent entry means the space is not occupied. Otherwise, load and duty
comparisons for absent entries are inconclusive. The JSON uses the exact
lowercase field names in the task's temporary-works schema, with `zone_lifts`
keyed by ID. Every proposed zone needs the shoring, scaffold, bracing and crane
fields used in the task schema; `front_edge_guardrail` and `mudsill` must be
`yes` or `no`. Missing zone-lifts are reported as inconclusive. The checker
also marks a zone inconclusive when its geometry, storey or slab schedule row
is missing, lists those rows in `missing_inputs`, and continues checking other
zones.
does not validate the designer, drawing reference, reshoring, access or fall
protection fields. Source schedules must use their issued headers; numeric
inputs must be finite and non-negative, and selected geometry coordinates
must also be non-negative.

For each supplied zone-lift the report compares the calculated shore load,
post rating, required extension and grid; a post count based only on plan
area; and lateral demand against the sum of the selected brace capacities.
It compares selected scaffold dimensions, component counts, per-bay plank
capacity and duty load, a simplified tie arrangement, front gap, guardrail
height, and the **caller-declared** bearing pressure. The guardrail count
assumes a continuous outside run, two ends and, when declared, a front run;
actual coverage must be verified separately. It interpolates the supplied
crane chart at the distance from the position to the zone centroid and
compares the declared Option 3 distances to the supplied parameter. A radius
outside the chart, another encroachment option, or an adjacent diaphragm
produces an inconclusive relevant comparison. Source paths and SHA-256
digests are recorded.

These are arithmetic comparisons, not a temporary-works design, code
compliance review or approval to construct. They do not verify source
authenticity or applicability, actual shore arrangement, supporting structure,
brace load paths and connections, scaffold self-weight and leg capacity, tie
anchorage or real tie placement, plank span and end bearing, guardrail
coverage, access, fall protection, actual bearing pressure, crane load
envelope, line voltage or actual clearance. Verify all of these and the
complete design independently with qualified professionals. When reproducing
the public task's design-schedule data, carry its required LivingBIM Dataset
attribution, DOI 10.5281/zenodo.17934615, CC BY 4.0.
