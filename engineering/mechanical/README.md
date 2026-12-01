# Mechanical engineering

Tower simulation and cost tools are in `cooling_towers/`; the EIR chiller
point calculator is in `hvac/`. Federal present-value factor utilities are
shared in `../common/economics/`. The retained EnergyPlus license covers the
relevant reference-based modules in both mechanical subfolders.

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
reference, not independently verified. All listed lines and components must be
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
0.000001 hours. For the public project, use bins and 8760-hour scaling from
DC-02 section 5.3, rather than treating this example as a weather record.
That section also requires replacing a bin's dry-bulb midpoint with its
wet-bulb midpoint when the dry-bulb midpoint would otherwise be lower.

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
  cycles_of_concentration: 3
  drift_percent_of_design_flow: 0.1
  evidence: selected eliminator and water-treatment criteria
```

The inputs above are illustrative. Evaporation is 0.001 times the operating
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
**Do not use these LOSS-FACTOR quantities for the public project's economics**:
EC-01 section 6 requires SATURATED-EXIT quantities instead.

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

Run the calculator separately with each method if the workbook uses
LOSS-FACTOR but EC-01 economics uses SATURATED-EXIT. The output supplies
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
and obstructions; an empty obstruction list is permitted, but does not prove
there are none. Each support must lie entirely within one non-overlapping
framing zone. Its operating weight divided by its plan area is compared with
that zone's supplied allowable superimposed load. The structural margin is the
minimum per-cell margin, and is `not_evaluated` if any cell has no single
containing zone. This implements the bounded S-401 zone/average-load check,
not a beam analysis.

The tool checks the rectangular clearance envelope of each cell against the
equipment zone, minimum plan distance between cell footprints, plan distance
from each cell to each supplied obstruction and intake point, and the supplied
basin height. Pairwise cell clearance is the larger of the two supplied
clearances; shared clearance space is allowed. Touching or overlapping cell
and obstruction footprints fail. A roof-area margin is reported only when
zone, cell and obstruction clearance checks pass; it uses the union of the
rectangular clearance envelopes, counting shared space once. This is a
geometric interpretation to verify against project reporting requirements.
Intake and basin checks remain separately reported.

For the public project, use M-401 **Revision C**, S-401 Revision C, the
selected VD-01 cell dimensions, weight and clearance, and the applicable
P100 criteria; P100 2024 section 5.3.2.3 specifies a 4 ft basin clearance,
and table 5.2 lists 25 ft to cooling towers. The tool does not read or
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

Give one unique support record per installed cell. Use the actual project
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
method as the annual report. For the public project, PW-LTR-014 sections 2-3
specify the design wet bulb, design block load and, where needed, the
highest dry bulb on the load schedule; use the plant's scheduled control
settings. Although the simulation report labels its water totals `annual`,
the separate 24-hour report's totals are 24-hour volumes, not annual values.
Do not add this sizing scenario to the annual bins or annual peak demand.

The checker requires consistent water method, cycles, drift, model source and
where applicable pressure, air flow and chiller source. It checks the
design-day totals against the scenario rates and compares annual makeup,
peak-day makeup, peak-day blowdown and annual peak coincident demand with
their explicit limits. Equality passes; the output retains source paths,
design-day evidence, water warnings and unrounded relative margins. Verify
the current source limits, including project amendments (PW-LTR-019 amends
the ANNEX annual allocation), rather than using the example values.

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
clamping and negative-modifier warnings. The optional `small_load_w` is
required when false loading is positive, because the supplied chiller source
references `HVAC::SmallLoad` but does not define it. Loads beyond maximum PLR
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

The public cooling-tower project's EC-01 sections 2-4 and 6-7 adopt the 2025
DOE/FEMP tables, specify a deferred operating period, and price the water
stream with inflation-adjusted escalation. The applicable workbook, rows,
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
Optional `wastewater_m3` and `wastewater_usd_per_m3` must be supplied together;
they can differ from water use because not all supplied water is discharged.
When they are omitted, wastewater is excluded unless included in `other_usd`,
and the report explicitly lists the affected years.
Optional `peak_demand_kw`, `demand_usd_per_kw_month`, and `billing_months`
must be supplied together. The annual demand charge is their product, with
`billing_months` an integer from 0 to 12. This represents a single demand
value repeated for those months, not arbitrary monthly peaks or a tariff
calculation; derive the applicable billed demand and months from the tariff.
Omitted demand charges are excluded unless included in `other_usd`, and the
report lists affected years. Avoid counting a charge in both places.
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
`basic_alternative_id` names an input alternative, each alternative includes
`net_savings_usd` equal to the basic alternative's cost less its own; negative
values indicate extra cost. This does not identify a compliant or optimal
design. Component sums omit any separately unspecified demand or wastewater,
as flagged in the report.

The public cooling-tower project's DC-02 paragraphs 4 and 6.10 and EC-01
paragraphs 3, 5-7 call for a base-design comparison, a construction period
before operating costs, a peak demand billed monthly, and replacement and
salvage. Its EC-01 paragraph 6 prices water using saturated-exit quantities
even if the separately reported water balance uses the loss-factor method.
These are project-specific requirements, not defaults here. In particular,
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

For each alternative, the tool checks the annual hours and requires a
SATURATED-EXIT water report, even when a separate LOSS-FACTOR report is used
for the workbook's water balance. It calculates annual electricity energy
and demand charges, makeup and blowdown charges, and treatment cost from
makeup. It applies the electricity factor to the sum of electricity charges,
the water escalation factor to makeup plus blowdown, and the nonfuel factor
to treatment plus annual maintenance. Enter billing months explicitly; the
public project's EC-01 section 6 specifies twelve months at the annual
coincident peak due to its tariff ratchet. The basic service charge is
excluded by that criterion.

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
