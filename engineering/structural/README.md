# Structural engineering

**Status: limited steel-beam, flexible-diaphragm and semi-rigid membrane
calculators are integrated as optional harness tools.**

Beam calculations are in `steel_beams/`; diaphragm and associated mesh and
spring tools are in `diaphragms/`. Equipment wind calculations and shared
wind velocity pressure are in `wind/`; diaphragm wind transfer remains in
`diaphragms/`. Preliminary anchor and steel bolt screening is in `anchors/`;
equipment seismic force calculation is in `seismic/`.

## Steel beam

`check_steel_beam` supports prismatic, simply supported beams under downward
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

Invoke with `input_path` and `output_path`. For example:

```yaml
# Illustrative inputs only. Factors, section properties, and project criteria
# must be replaced with verified values for the actual design.
member_id: B-01
span_m: 6.0
fy_mpa: 355
gamma_m0: 1.0
e_mpa: 210000
compression_flange_laterally_restrained: true

section:
  designation: Example-only section (not a catalogue section)
  section_class: 2
  i_y_mm4: 250000000
  a_v_mm2: 2500
  w_pl_y_mm3: 1000000

load_cases:
  - name: permanent
    udl_kN_per_m: 5.0
  - name: imposed
    udl_kN_per_m: 4.0
    point_loads:
      - magnitude_kN: 6.0
        position_m: 3.0

combinations:
  # Factors are deliberately illustrative and are NOT EN 1990 recommendations.
  - name: illustrative_uls
    limit_state: ULS
    factors:
      permanent: 1.0
      imposed: 1.0
  - name: illustrative_sls
    limit_state: SLS
    factors:
      permanent: 1.0
      imposed: 1.0
    deflection_limit_mm: 20.0
```

## Panel connection and stability screen

`check_panel_connections` compares each supplied, signed ASD panel shear with
the aggregate embed and base shear capacities, and checks panel overturning
against gross self-weight and an optional tie-down pair. Invoke with
`input_path` and `output_path`. The following inputs are **synthetic** and
are not design values:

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
  embed_capacity_kip: 4.0
  max_embed_spacing_ft: 8
  minimum_embeds: 2
  base_capacity_kip_per_ft: 1.5
  tie_down_capacity_kip: 80
  unit_weight_kip_per_ft3: 0.150
  dead_load_factor: 0.6
  evidence: synthetic criteria for illustrating the input schema
embeds:
  locations_ft: [0, 8, 16]
  evidence: synthetic layout measured from one panel end
tie_down:
  pair_provided: false
  evidence: synthetic design selection
load_cases:
  - {id: example, basis: ASD, panel_shear_kip: 8, evidence: synthetic coincident case}
```

Confirm the applicable documents and enter their values and references for
each project. The tool does not read or authenticate those sources.
Omitted or null numeric criteria, evidence, embed locations, tie-down provision, or case shear
are listed in `missing_inputs`. Independent checks still run; missing
dependencies leave their comparisons `not_evaluated`. Explicitly stating
that a tie-down pair is not provided is distinct from an unknown selection.
Missing embed evidence withholds embed checks, while missing tie-down evidence
withholds the as-supplied stability check but not the independent no-tie or
hypothetical-pair comparisons. Numerical demands and capacities remain conditional.

Enter heights relative to the panel foundation and actual positions measured
from one panel end. Supply every applicable coincident case separately and
verify that the shear is on the selected ASD basis. Do not mix independent
case extrema or apply a load factor twice. Gross self-weight uses full panel
length, thickness, top height and unit weight without deducting openings. The tie-down flag means an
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
explicit zeros. Missing anchor demands, individual force components, or
capacities are listed in `missing_inputs`; dependent comparisons are
`not_evaluated` while independent comparisons continue. Missing is not zero.
Missing anchor-capacity or individual-demand evidence likewise leaves the
affected comparisons `not_evaluated`; numerical forces and utilization remain
conditional on the supplied values and other anchors remain independently checked.
Missing connection evidence withholds all comparisons; missing combination
evidence withholds that combination's comparisons. A missing or null demand
inventory is reported as null, distinct from an explicitly empty list, and
every absent anchor demand is flagged.
Tension is a nonnegative per-anchor demand in lb; signed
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
Omitted or null bolt count, capacity, evidence, or shear components are flagged in
`missing_inputs`. Independent complete combinations and available resultants
are retained; dependent capacity comparisons remain `not_evaluated`.
Missing connection or distribution evidence withholds all comparisons;
missing combination evidence withholds that combination only.
Numerical utilization is conditional and is not a capacity comparison without evidence.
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
Missing or null shear components, centroidal moment and individual bolt
capacities are reported in `missing_inputs`. Available force components and
other bolts' comparisons remain available; incomplete resultants and
capacity comparisons are not evaluated. Bolt coordinates remain required.
If any bolt's evidence is missing, the numerical distribution remains
available, but all bolt comparisons are `not_evaluated` because that evidence
also describes geometry used by the group analysis. Missing connection or
distribution evidence similarly withholds all comparisons; missing combination
evidence affects only that combination. Available forces and utilization
remain conditional on the supplied inputs.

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

Omitted or null height, concrete strength, panel dimensions, joint stiffness,
or project, panel, or joint evidence are reported in `missing_inputs`. Available
panel section properties remain as conditional calculations from supplied
inputs. Segment stiffness and unit-force responses are null until all those
inputs and evidence are supplied; missing joint stiffness is not treated as zero.
Present but invalid inputs are rejected.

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

Provide positive weights in kips, with at least one entry for each role
and distinct IDs for a complete calculation. `roof` includes equipment and other roof-tributary mass;
`wall_x` and `wall_y` are roof-tributary wall weights parallel to each
global axis. These are not total wall weights: the caller must calculate and
document the wall-to-roof tributary reaction, including parapet lever effects
where applicable, and independently verify that assigning all effective
seismic weight to the roof level is appropriate. For X loading, the diaphragm weight is roof plus Y-wall
weight; for Y loading, roof plus X-wall weight. The parallel wall weight is
reported separately, not distributed to springs.
Omitted or null individual weights or coefficients and absent roles are listed
in `missing_inputs`. An absent role is unknown, not zero. Known weight subtotals are labeled separately from totals;
incomplete totals and dependent force terms remain null while independent
directions or terms are calculated. Evidence remains required, and completeness
of the inventory is not verified.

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
Missing or null weight, points, case coefficients or directions are listed
in `missing_inputs`. A known weight and coefficient yield a force magnitude;
the vector requires a direction, and the moment also requires both points.
Other complete cases still run.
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
Missing or null numeric parameters are reported explicitly. Available
coefficient bounds remain available, but the selected coefficient and its
dependent force are not calculated until all required parameters are supplied.
When weight and the coefficients for the lower and upper bounds are known,
`force_bounds_lb` also reports those bounds, even if other parameters are
missing. These conditional bounds are not the selected force or a design check.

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
signed loads can produce both sagging and hogging. For a complete calculation,
each combination must specify a nonnegative factor for every case, including
zero for excluded cases, and its basis must match the supplied capacity basis. Use
separate runs for different resistance bases; matching strings do **not**
establish that a combination or capacity is code-correct.

The output includes per-combination signed reactions and maximum shear,
sagging and hogging moment, with separate support bearing and uplift checks.
Omitted or null capacities are listed in `missing_inputs`; the corresponding
comparisons are `not_evaluated` while demands and other comparisons are retained.
If the shared capacity evidence is missing, all capacity comparisons are
`not_evaluated`, but load effects and reactions remain available.
Missing combination factors leave that combination's complete loads, reactions
and checks unknown; separately reported known contributions are not bounds
because loads may have opposing signs. Other combinations can still run.
Missing project or combination evidence, or load evidence for a case with a
nonzero factor, withholds affected comparisons while retaining numerical
actions. Evidence missing only from a zero-factor case does not block them.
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

`solve_semirigid_diaphragm` provides a **partial analysis kernel** for explicit
square cells, grid-edge axial bars, point springs and nodal load cases. It uses
bilinear membrane elements with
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

The tests reproduce a published verification example:
240 elements, 273 nodes, 185.2 plf maximum unit shear, 2.57 kip maximum
bar force and 0.1669 in maximum Y displacement, within the reported
precision. This validates that example only. For that example the caller
places piers at selected nearest grid nodes and supplies consistent nodal
forces; the kernel does not select tie-breaking for equidistant nodes.

The kernel itself does not extract geometry, select nearest nodes, create
loads, aggregate wall lines, extract required report stations, compare mesh
results or design deck, walls, connections, chords or collectors. The
separate helpers below cover selected geometry, wind-load and convergence
steps; they do not supply a complete submission or establish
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

For additional opening framing, optional `framing_nodes` introduce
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
independent nodes have no automatic connection to panel edges. Nodes touching
an active panel require an explicit, source-justified edge compatibility:

```yaml
framing_node_compatibility:
  - {framing_node: header-node, panel: [0, 0], evidence: "Justify bonded panel-edge connection"}
```

The referenced panel must be active, the node must lie on its edge, and each
node may have only one compatibility entry. Displacement in both directions
is interpolated from the panel's grid corners. The solver enforces this
relation by exact degree-of-freedom elimination (`u = T q`, reduced stiffness
`T^T K T`), not penalty springs. This assumes bonded compatibility without
connection slip; it does not establish weld capacity or automatically connect
nodes inside a disabled panel. Interior coupling, partial-panel meshing and
header bending remain unsupported.

Existing grid bars must be split or removed explicitly; the tool does not
infer opening framing. Extra node displacements are reported separately.
The report records interpolation weights and each case's
`compatibility_forces`, the forces applied to framing nodes by the ideal
constraints; equal and opposite weighted forces act at the associated grid
nodes. Equation residuals are measured in the independent degrees of freedom,
while global force/moment and regularization checks include all nodes.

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
includes `applied_nodal_loads` for every grid and extra framing node, with
positions in feet and signed x/y forces in kip, including the applied couple
and additional point loads. This is the assembled load vector before any
compatibility reduction, not an inferred physical load-transfer path.
Whole-roof tributary loading is retained at nodes adjacent to inactive
panels; panel exclusions do not delete or relocate those forces.
It also reports bar axial force, spring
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

Optional `directional_displacement_limit: {limit_in: 1.60, evidence: "Cite the
applicable absolute directional limit"}` compares absolute displacement in the
load direction, including grid and extra framing nodes. The limit must be
positive and its evidence nonempty. This is an explicitly selected reference,
not an inferred project convention; no support translation or rotation is
subtracted. Without a limit, comparisons are `not_evaluated`.

Each case's `absolute_displacement_review` reports the maximum, governing node
and position, applied-load absolute sum and external load work in kip-in.
`load_work_bound_in` is load work divided by the sum of absolute nodal loads,
including signed torsional loads. It is a lower bound on the maximum absolute
directional displacement for that regularized model. A passing bound does not
mean the actual maximum passes. A ceiling-stiffness model can additionally
bound all softer designs only when loads, panel exclusions, framing, springs,
formulation and regularization remain fixed and every active panel stiffness
is at least that of every candidate. Establish that comparison independently;
the tool does not certify a stiffness ceiling, procurement or physical
feasibility. These arithmetic checks do not override opening/load-path reviews
or authorize a displacement reference.

Separately, optional `support_line_displacement_limit: {limit_in: 1.60,
evidence: "Cite and justify the two-support-line reference"}` enables
`support_line_displacement_review`. It subtracts a linear reference between
the arithmetic mean directional spring-end displacements on each of the two
opposite transverse boundaries. All springs resisting that direction must
lie on those boundaries, with at least one on each. This is not a global
stiffness-weighted translation or fitted rigid rotation. It includes every
grid and framing node and retains the absolute report separately. The method
is an explicitly supplied idealization, not a general treatment of irregular
or multiple-support-line diaphragms; variation within a support line and
physical framing compatibility require review.

[2020 FEMA P-2082 commentary C12.3.1.3](https://www.fema.gov/sites/default/files/2020-10/fema_2020-nehrp-provisions_part-1-and-part-2.pdf)
describes classification using diaphragm deflection between supporting
vertical-element lines, separately from average story drift.
[NIST GCR 16-917-42 section 5.5](https://nvlpubs.nist.gov/nistpubs/gcr/2016/NIST.GCR.16-917-42.pdf)
likewise distinguishes diaphragm deformation from vertical-system drift.
These sources support that distinction; they do not prescribe this averaging
algorithm or automatically authorize it for a particular project's
serviceability limit. State and justify the reference rather than silently
switching definitions to pass a check. Neither review changes
`load_path_status` or establishes compliance.

## Single-face roof snow drift

`calculate_roof_snow_drift` screens one explicitly selected face with
caller-supplied coefficients. Invoke with `input_path` and `output_path`;
the output cannot overwrite the input. All values below are illustrative,
not design criteria:

```yaml
obstruction_id: enclosure-west-face
evidence: Cite the issued geometry and project snow criteria
method: selected power-law drift method
criteria:
  evidence: reviewed applicable drift method and coefficients
  minimum_fetch_ft: 15
  clear_height_thresholds_ft: {windward: 1, sheltered: 1, parapet: 0}
  height_coefficient: 0.4
  fetch_exponent: 0.3333333333333333
  ground_snow_offset_psf: 8
  ground_exponent: 0.25
  height_offset_ft: 1
  face_factors: {windward: 0.8, sheltered: 1, parapet: 0.8}
  full_width_factor: 4
  truncated_width_cap_factor: 8
face_type: windward
fetch_ft: 60
obstruction_height_ft: 12
ground_snow_psf: 40
flat_roof_snow_psf: 30
snow_density_pcf: 20
```

For `windward` use the roof fetch to the face; for `sheltered` use the
along-wind obstruction length; for `parapet` use the upwind roof dimension.
Missing geometry, snow inputs and formula coefficients are listed in
`missing_inputs`; independently calculable depth and fetch values remain
available. Only the selected face's threshold and factor are required for that
face. A missing truncated-width cap is recorded but does not prevent a
full-height result; for a truncated drift, the calculated height and peak remain
available while the width is unknown and the calculation is `not_evaluated`.
For each face the tool calculates
height as `max(0, height_coefficient * max(fetch, minimum_fetch)^fetch_exponent
* (ground_snow + ground_snow_offset)^ground_exponent - height_offset) *
face_factor`. Full-height width is `full_width_factor * height`; truncated
width is the lesser of `truncated_width_cap_factor * clear_height` and
`full_width_factor * height^2 / clear_height`. The method assumes a triangular
drift; it is not a general snow-code engine. The selected coefficients and
equations must match the applicable method. Clear height at or below the
supplied face threshold, or an obstruction not above balanced snow, yields
`not_evaluated`, not a zero-load design result.

The method and all values must be independently sourced and applicable.
This tool does not determine fetch from IFC, locate or clip bands, compare
all four wind directions, combine loads, screen roof zones or check capacity.
It is a partial calculation, not compliance or design approval.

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
Omitted or null reference point, velocity parameters, and component inputs are
listed in `missing_inputs`. A missing velocity parameter withholds pressure and
dependent forces; a missing reference point withholds moments but not forces.
The component force magnitude remains available without its direction; its
vector still requires that direction. A case resultant
or across-case envelope is `not_evaluated` when its contributing values are
missing. Known component subtotals are not complete resultants or bounds.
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

## Steel column, beam-column, composite beam, J10 web & monorail hoist

`check_steel_member_and_composite` evaluates AISC 360 Ch. E3/E4/E7 flexural and
torsional/slender column buckling (`compression`), Ch. F2 doubly-symmetric
I-beam Lateral-Torsional Buckling (`beam_flexure_ltb`), Ch. H1-1a/H1-1b combined
axial + biaxial flexure interaction (`load_cases`), Ch. I3.2 positive-moment
composite beam strength and lower-bound live-load deflection (`composite_beam`),
Ch. J10 concentrated load web local yielding, web crippling and optional flange
local bending (`web_concentrated_load`), ASCE 7 §4.9 / AISC DG 7 / Appendix 3
moving monorail/hoist beams (`monorail_hoist`), and ASCE 7 §12.8 multi-story
ELF vertical distribution, story shears, overturning, and §12.8.7 $P\text{-}\Delta$
stability (`multi_story_seismic`). Provide at least one block. Input is YAML and
output is JSON (`input_path` and `output_path` must differ).

```yaml
member_id: C1_or_B1
evidence: "synthetic section and load properties"
compression:
  Ag_in2: 14.4
  Fy_ksi: 50
  rx_in: 4.35
  ry_in: 2.54
  Lx_ft: 14.0
  Ly_ft: 14.0
  Kx: 1.0
  Ky: 1.0
  basis: LRFD  # or ASD
Mcx_kip_ft: 226.5
Mcy_kip_ft: 106.1
Vc_kip: 102.0
load_cases:
  - {id: LC1, Pr_kip: 200, axial_sense: compression, Mrx_kip_ft: 80, Mry_kip_ft: 15, Vr_kip: 25}
composite_beam:
  span_ft: 30.0
  beam_spacing_ft: 10.0
  d_in: 18.0
  bf_in: 7.5
  tf_in: 0.57
  tw_in: 0.355
  As_in2: 14.7
  Ix_in4: 800.0
  Fy_ksi: 50.0
  fc_ksi: 4.0
  slab_thickness_above_deck_in: 3.5
  deck_rib_height_in: 3.0
  stud_count_half_span: 16
  stud_qn_kip: 17.2
  Mu_kip_ft: 320.0
  w_live_klf: 1.5
  deflection_limit_ratio: 360
web_concentrated_load:
  Fy_ksi: 50.0
  d_in: 18.0
  tw_in: 0.355
  tf_in: 0.570
  k_in: 0.972
  lb_in: 6.0
  distance_from_end_in: 3.0
  Ru_kip: 85.0
monorail_hoist:
  span_ft: 24.0
  lifted_load_kip: 10.0
  hoist_trolley_weight_kip: 1.5
  wheel_spacing_ft: 4.0
  Sx_in3: 88.9
  Sy_in3: 10.1
  Ix_in4: 800.0
  Fy_ksi: 50.0
  bf_in: 7.5
  tf_in: 0.570
  tw_in: 0.355
  wheel_edge_dist_in: 0.75
  fatigue_cycles: 200000
  fatigue_category: A
```

Assumes non-slender compact elements (torsional/flexural-torsional buckling,
LTB, deck rib reduction factors $R_g$/$R_p$, construction-stage shoring, and
end connections require independent verification).

## Steel connections, gusset plates, base plates and prying

`check_steel_connection_and_baseplate` evaluates AISC 360 Ch. D/J plate/gusset
limit states (`plate_gusset`: tension yielding, tension rupture, Whitmore width
& Thornton compression buckling, block shear J4-5, and directional fillet welds
J2-4 with base-metal check), AISC Design Guide 1 rectangular column base plates
(`base_plate`: concentric, small-moment, and large-moment anchor tension), and
AISC Manual Part 9 prying action (`prying`). Provide at least one block.

```yaml
connection_id: CBF-BP-1
evidence: "synthetic connection geometry and loads"
plate_gusset:
  Fy_ksi: 50
  Fu_ksi: 65
  thickness_in: 0.75
  gross_area_in2: 12.0
  net_area_in2: 10.5
  shear_lag_U: 0.85
  demand_tension_kip: 250
  demand_compression_kip: 220
  whitmore:
    connection_length_in: 12.0
    outer_gage_in: 5.5
    unbraced_lengths_in: [8.0, 12.0, 10.0]
    K_factor: 0.5
  block_shear: {Agv_in2: 9.0, Anv_in2: 6.75, Ant_in2: 2.25, Ubs: 1.0}
  fillet_weld:
    weld_size_in: 0.375
    total_length_in: 24.0
    FEXX_ksi: 70
    load_angle_deg: 0
    weld_lines_per_plate: 2
base_plate:
  N_in: 20.0
  B_in: 18.0
  d_in: 12.2
  bf_in: 12.1
  Fy_ksi: 36
  fc_ksi: 4.0
  Pu_kip: 150
  Mu_kip_ft: 120
  A2_over_A1: 2.0
  anchor_edge_dist_in: 2.5
  plate_thickness_in: 1.25
prying:
  T_kip: 18.0
  B_bolt_available_kip: 29.8
  b_in: 1.75
  a_in: 1.50
  p_tributary_in: 4.0
  d_hole_in: 0.9375
  d_bolt_in: 0.875
  t_plate_in: 0.625
  Fu_ksi: 65.0
```

Verify weld size limits, bolt bearing/slip, UFM gusset interface forces,
seismic detailing, and concrete anchor breakout separately.

## ACI 318 concrete anchor group strength

`check_concrete_anchors_aci318` checks cast-in or post-installed concrete
anchor groups per ACI 318 Ch. 17: steel strength in tension and shear, concrete
breakout in tension (including 3-edge $h_{ef}$ reduction) and shear (including
`shear_parallel_to_ca1: true` $2\times$ breakout), §17.6.5 adhesive bond
strength (`tau_bond_psi` / `tau_cr_psi` / `tau_uncr_psi`), pullout, concrete
pryout, seismic 0.75 reduction factor, linear and 5/3 power-law tension-shear
interaction, and optional rigid-base equipment overturning demand computation
(`overturning`).

```yaml
anchor_id: UPS-ANC-1
evidence: "synthetic ACI 318 anchor parameters"
anchor_type: post_installed  # or cast_in
cracked_concrete: true
seismic_design: true
fc_psi: 4000
hef_in: 4.0
da_in: 0.5
Ase_in2: 0.1419
futa_psi: 65000
ha_in: 8.0
nx: 2
ny: 2
sx_in: 8.0
sy_in: 8.0
ca1_in: 12.0
ca2_neg_in: 12.0
ca2_pos_in: 12.0
Np_single_lb: 4500   # optional ESR pullout capacity
overturning:
  Fp_lb: 2400
  Wp_lb: 4000
  cg_height_in: 36.0
  bolt_span_in: 30.0
  tension_anchors_per_row: 2
  total_anchors: 4
  omega0: 2.0
```

Verify ESR-report product-specific limits (minimum spacing, edge distance,
member thickness, $k_c$, $\phi$, and cracked-concrete seismic qualification)
independently.

## Concrete slab-on-grade verification

`check_slab_on_grade` computes Westergaard/PCA/ACI 360 radius of relative
stiffness $\ell$, single-load and Kelvin-superposed adjacent-post/dual-wheel
(`adjacent_loads`) interior/edge/corner flexural stresses (with optional joint
load transfer `joint_load_transfer_fraction`, Friberg round-dowel concrete
bearing `dowel_joint`, and steel/synthetic fiber residual strength
`fiber_Re3_pct`), elastic subgrade deflection, and ACI 318 §22.6.5 interior
punching shear for each load case.

```yaml
slab_id: SOG-HALL
evidence: "synthetic slab and subgrade parameters"
thickness_in: 8.0
fc_psi: 4000
subgrade_k_pci: 150
fiber_Re3_pct: 0.0
safety_factor: 1.7
joint_load_transfer_fraction: 0.25
load_cases:
  - {id: rack_post, load_lb: 6000, location: interior, contact_width_in: 6, contact_length_in: 6}
  - {id: forklift_wheel, load_lb: 12000, location: edge, tire_pressure_psi: 100}
```

Superposition of adjacent posts or dual axles closer than $2\ell$, curling and
shrinkage stresses, PCA fatigue cycles, and dowel bearing require separate
verification.

## Concrete slender walls, RC sections, wall openings & in-plane shear walls

`check_concrete_wall_and_section` provides four ACI 318 blocks (supply at
least one): `slender_wall` (§11.8 out-of-plane pinned-pinned tilt-up/precast
wall P-delta magnification, $0.06 f'_c A_g$ check, $\phi M_n \ge M_{cr}$, and
optional §11.8.4 service deflection), `rc_section` (Ch. 22 rectangular RC
flexure and one-way shear), `wall_opening` (§11.7.5 interrupted-bar
replacement, opening jamb/header chord steel, and simplified $l_d$ extension),
and `shear_wall_inplane` (§18.10 in-plane shear capacity $V_n$, displacement-
and stress-based special boundary-element triggers, SBE dimensions, and
confinement hoop ratio $A_{sh}/(s b_c)$).

```yaml
element_id: WALL-1
evidence: "synthetic concrete wall properties"
slender_wall:
  height_ft: 30.0
  thickness_in: 9.25
  d_in: 4.625
  fc_psi: 5000
  fy_psi: 60000
  As_in2_per_ft: 0.44
  wu_psf: 42.0
  Pu_roof_klf: 2.5
  ledger_eccentricity_in: 8.0
  wa_service_psf: 24.0
  service_deflection_limit_ratio: 150
rc_section:
  b_in: 12.0
  h_in: 18.0
  d_in: 15.5
  fc_psi: 4000
  fy_psi: 60000
  As_in2: 1.24
  Mu_kip_ft: 75.0
  Vu_kip: 16.0
wall_opening:
  wall_thickness_in: 12.0
  fc_psi: 5000
  fy_psi: 60000
  As_vert_in2_per_ft: 0.62
  As_horiz_in2_per_ft: 0.62
  opening_diameter_in: 24.0
  Vu_across_opening_kip: 40.0
  jamb_bar_diameter_in: 0.625
  provided_jamb_As_each_side_in2: 1.24
shear_wall_inplane:
  lw_in: 192.0
  hw_in: 480.0
  tw_in: 14.0
  fc_psi: 5000
  fy_psi: 60000
  rho_t: 0.0045
  rho_l: 0.0035
  Vu_kip: 650.0
  Pu_kip: 900.0
  Mu_kip_ft: 12000.0
  c_na_in: 44.0
  delta_u_in: 4.8
  hu_story_in: 168.0
```

Verify shear-friction sliding at construction joints, flexural P-M interaction
for $c$, crosstie spacing $h_x$, diagonal corner bars, and epoxy/top-bar $l_d$
factors separately.

## Isolated RC spread footing structural design (ACI 318)

`check_spread_footing_aci318` checks ACI 318-19 structural strength of an
isolated reinforced-concrete spread footing: two-way punching shear (interior,
edge, or corner column with $\lambda_s$ size effect and interior eccentric
moment transfer $\gamma_v M_u c / J_c$), one-way beam shear at $d$ in both
directions, bottom flexural reinforcement at the column face, optional uplift
equilibrium/punching/top-mat flexural steel (`Pu_uplift_kip`), and
column-to-footing concrete bearing.

```yaml
footing_id: F-BF1
evidence: "synthetic footing geometry and factored column loads"
B_ft: 10.0
L_ft: 10.0
h_in: 24.0
fc_psi: 4000
fy_psi: 60000
col_cx_in: 18.0
col_cy_in: 18.0
col_location: interior  # interior, edge or corner
Pu_kip: 320.0
Mux_kip_ft: 80.0
Muy_kip_ft: 60.0
Pu_uplift_kip: 40.0
W_footing_and_soil_factored_kip: 55.0
As_bottom_x_in2_per_ft: 0.72
As_bottom_y_in2_per_ft: 0.72
As_top_x_in2_per_ft: 0.55
As_top_y_in2_per_ft: 0.55
```

Service-level soil bearing, overturning and sliding should be verified with
`check_mat_foundation`; verify bar development length $l_d$ and dowel anchorage
separately.

## Suspended trapeze hangers, threaded rods and seismic sway braces

`check_suspended_hanger_and_brace` checks suspended MEP trapeze and rooftop curb
assemblies (provide at least one block): `trapeze_strut` (simply supported
strut/channel reactions, factored bending + axial interaction, and exact service
deflection), `sway_brace` (ASCE 7 Ch. 13 / NFPA 13 diagonal seismic brace axial
force, vertical uplift component, and net rod uplift compression),
`threaded_rod` (AISC 360 Table J3.2 tension and Ch. E3 uplift buckling /
rod-stiffener trigger), and `rooftop_curb_anchorage` (ASCE 7 §29.4 roof-zone
wind uplift + §13.3 seismic $F_p$ across both unit-to-curb and curb-to-deck
load-path interfaces).

```yaml
assembly_id: TRAP-1
evidence: "synthetic trapeze strut, rod and seismic brace inputs"
trapeze_strut:
  span_in: 48.0
  Sx_in3: 0.45
  Ix_in4: 0.85
  Fy_ksi: 33.0
  point_loads:
    - {load_lb: 350.0, position_in: 16.0}
    - {load_lb: 350.0, position_in: 32.0}
  deflection_limit_ratio: 240
sway_brace:
  Fp_plf: 30.0
  brace_spacing_ft: 20.0
  brace_angle_from_vertical_deg: 45.0
  dead_load_at_brace_lb: 350.0
  brace_capacity_lb: 1200.0
threaded_rod:
  rod_diameter_in: 0.500
  Fu_ksi: 58.0
  Fy_ksi: 36.0
  unbraced_length_in: 36.0
```

Verify deck/concrete attachment anchors separately with
`check_concrete_anchors_aci318`, plus manufacturer fitting ratings and
longitudinal bracing.



