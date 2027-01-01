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
`CondenserLoopTowers.cc` and `PerfCurves.idf`, with the project's design
criteria governing heat balance and validity. The reference software's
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
flow. Pump head follows the supplied project relation; fan shaft power follows
the cube of airflow. Motor and drive efficiencies are entered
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
section 5-2.1.3. Drift is the EnergyPlus water-use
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
uses the change in specific humidity and a water-density
correlation. The report includes the intermediate properties and flags
EnergyPlus's low-humidity fallback and negative-evaporation clamp when used.
The saturation temperature is solved directly rather than using EnergyPlus's
sea-level polynomial approximation. The liquid-water saturation-pressure
equation uses an over-water basis even below freezing; those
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

## Air-side psychrometrics, CRAH coils, ducts/exhaust, floor tiles & IEC bins

`analyze_airside_psychrometrics_and_duct` provides `psychrometrics_and_coil`
(ASHRAE moist-air states, CRAH sensible/total capacity, dehumidification
condensate GPH, CHW GPM and N+1 fan-wall affinity power),
`duct_and_exhaust_pressure` (Huebscher/Darcy duct, plenum and hot diesel-exhaust
static loss), `floor_tile_schedule` (perforated tile orifice CFM vs. rack load),
`iec_weather_bin` (dry/wet/DX hours, fan/DX kWh and makeup water), and
`vault_and_spot_ventilation` (switchgear/transformer vault CFM & louver
free/gross area sizing plus portable spot-cooler heat balance).

```yaml
system_id: HALL-AIR-1
evidence: "synthetic ASHRAE coil, exhaust, tile and bin inputs"
psychrometrics_and_coil:
  airflow_cfm: 80000
  entering_Tdb_F: 95.0
  entering_RH_pct: 25.0
  leaving_Tdb_F: 75.0
  chw_delta_T_F: 12.0
  installed_units: 5
  redundant_units: 1
  unit_rated_cfm: 22000
  unit_rated_fan_kw: 12.0
duct_and_exhaust_pressure:
  airflow_cfm: 18000
  gas_temp_F: 900.0
  max_pressure_drop_inwg: 25.0
  segments: [{id: EXH, diameter_in: 20, length_ft: 40, loss_coeff_C: 1.8}, {id: SIL, fixed_dp_inwg: 6.5}]
floor_tile_schedule:
  underfloor_static_inwg: 0.08
  rack_delta_T_F: 22.0
  tiles: [{id: R1, open_area_pct: 56.0, rack_kw: 10.0}]
iec_weather_bin:
  it_load_kw: 5000
  supply_setpoint_F: 78.0
  return_temp_F: 100.0
  hx_effectiveness_dry: 0.72
  hx_effectiveness_wet: 0.80
  bins: [{hours: 4000, Tdb_F: 55, Twb_F: 48}, {hours: 3500, Tdb_F: 78, Twb_F: 62}]
```

## Plate heat exchangers, expansion/buffer tanks, valve Cv & pump TAB/NPSHa

`size_heat_exchanger_and_hydronic_loop` provides `plate_hx` (counterflow/parallel
LMTD & $\varepsilon$-NTU, PG25–PG50/EG30–EG50/PAO/ester/fluorocarbon dielectric
flows, area, optional booster heat pump),
`expansion_and_buffer_tank` (ASHRAE closed-loop bladder expansion tank &
chilled-water ride-through thermal buffer tank),
`valve_balancing_and_pump_tab` (RDHx/coil $C_v$ & authority, pump affinity-law
TAB reconciliation, and suction-lift/flooded $\text{NPSH}_a$), and
`parallel_manifold_balancing` (direct- or reverse-return multi-branch CDU /
immersion / RDHx header balancing $C_v$ and authority solver).

```yaml
system_id: CDU-POD-1
evidence: "synthetic HX, tank, valve and pump inputs"
plate_hx: {duty_kw: 1600, hot_fluid: pg25, cold_fluid: water, hot_in_F: 104, hot_out_F: 86, cold_in_F: 78, cold_out_F: 94, U_btu_hr_ft2_F: 950}
expansion_and_buffer_tank:
  expansion_tank: {system_volume_gal: 2500, t_min_F: 50, t_max_F: 110, p_min_psig: 30, p_max_psig: 90}
  buffer_tank: {it_load_kw: 2000, ride_through_min: 4.0, allowable_delta_T_F: 10.0, provided_volume_gal: 4000, tank_count: 2}
valve_balancing_and_pump_tab:
  valves: [{id: RDHX-1, flow_gpm: 25, valve_dp_psi: 5.0, coil_dp_psi: 4.0, selected_Cv: 12.0, min_authority: 0.5}]
  pump_tab: {rated_flow_gpm: 1000, rated_head_ft: 100, rated_rpm: 1800, measured_flow_gpm: 800, measured_head_ft: 64, measured_rpm: 1440}
  npsha: {sg: 0.85, static_suction_head_ft: -8.0, suction_friction_loss_ft: 4.0, vapor_pressure_psia: 0.2, npshr_ft: 12.0}
```

## Pipe water-hammer surge vessels & cooling-tower water chemistry

`analyze_water_hammer_and_chemistry` provides `water_hammer_surge` (Korteweg
wave speed, Joukowsky surge pressure, reflection time, and polytropic bladder
surge-vessel volume/pre-charge) and `cooling_water_chemistry` (APHA 2330 B
Langelier LSI, Ryznar RSI, and cooling-tower evaporation/blowdown/makeup mass
balance across cycles of concentration).

```yaml
system_id: RISER-CT-1
evidence: "synthetic riser and water chemistry inputs"
water_hammer_surge: {pipe_length_m: 60, inner_diameter_mm: 300, wall_thickness_mm: 9.5, pipe_material: steel, velocity_m_s: 2.5, static_pressure_bar: 6.0, pipe_rating_bar: 16.0}
cooling_water_chemistry: {makeup_pH: 7.4, makeup_calcium_hardness_ppm: 90, makeup_alkalinity_ppm: 85, makeup_tds_ppm: 250, water_temp_C: 32, cycles_of_concentration: 5.0, circulation_gpm: 10000, range_delta_T_F: 10}
```

## Property-line octave-band acoustics, barriers & silencers (ISO 9613-2)

`analyze_acoustics_and_attenuation` sums 8-octave-band (63–8000 Hz) sound-power
levels across multiple outdoor sources with geometric divergence, atmospheric
absorption, Maekawa single-edge barrier diffraction, silencer insertion loss,
and IEC 61672 A-weighting to verify property-line dBA limits.

```yaml
site_id: CHILLER-YARD
evidence: "synthetic octave-band sound power and receiver geometry"
sources:
  - id: CH-1to8
    x_m: 0
    y_m: 0
    z_m: 3.0
    count: 8
    lw_octave_db: [94, 96, 98, 97, 95, 92, 87, 80]
    silencer_il_db: [4, 7, 10, 14, 16, 15, 12, 8]
    barrier_height_m: 6.5
    barrier_distance_from_source_m: 8.0
receivers:
  - {id: PROP-NORTH, x_m: 0, y_m: 80.0, z_m: 1.5, limit_dba: 55.0}
```

## Clean-agent hold time (NFPA 2001), VESDA transport & LFL ventilation

`check_fire_suppression_and_smoke` provides `clean_agent_hold_time` (NFPA 2001
Annex C FK-5-1-12 / HFC-227ea / IG-55 / IG-541 enclosure hold time with optional
door-fan `leakage_exponent_n`, logarithmic inert-gas flooding mass/volume, and
enclosure pressure-relief vent sizing via `max_enclosure_pressure_pa` +
`discharge_time_s`), `aspirating_smoke_transport` (NFPA 72 VESDA pipe transit
time & hole-dilution sensitivity), and `gas_dilution_ventilation` (NFPA 855
battery-room off-gas LFL % and ACH exhaust check).

```yaml
zone_id: SUBFLOOR-BATT
evidence: "synthetic door-fan, VESDA and battery exhaust inputs"
clean_agent_hold_time: {agent: fk_5_1_12, enclosure_volume_m3: 500, enclosure_height_m: 3.5, protected_height_m: 2.6, design_conc_pct: 5.3, ela_m2: 0.04, min_hold_time_min: 10}
aspirating_smoke_transport:
  max_transport_time_s: 60.0
  detector_alarm_obs_pct_per_ft: 0.05
  total_detector_flow_lpm: 40.0
  worst_hole_flow_lpm: 2.0
  segments: [{id: B1, length_m: 15, inner_diameter_mm: 21, flow_lpm: 10}, {id: T1, length_m: 25, inner_diameter_mm: 21, flow_lpm: 40}]
gas_dilution_ventilation: {room_volume_ft3: 24000, gas_release_cfm: 25, gas_lfl_vol_pct: 4.0, exhaust_cfm: 3200, min_ach: 6.0}
```

## Pipe thermal expansion loops & spring vibration isolation

`check_pipe_expansion_and_vibration` provides `pipe_thermal_expansion` (ASME
B31.3 / Kellogg thermal growth, U-loop/L-bend leg sizing, guide spacing,
slide-shoe seating margin & brace-gusset clearance, and anchor
friction/bending/pressure thrust) and `vibration_isolation` (ASHRAE Ch. 49 SDOF
spring transmissibility, static deflection, floor-stiffness ratio, inertia-base
mass ratio, and braided flex-connector lateral offset).

```yaml
system_id: CHW-DN250-PUMP
evidence: "synthetic pipe run and spring isolator schedule"
pipe_thermal_expansion: {pipe_length_m: 120, outer_diameter_mm: 273, wall_thickness_mm: 9.27, material: carbon_steel, t_min_C: 6, t_max_C: 45, loop_type: u_loop, provided_leg_length_m: 4.5, pipe_plus_fluid_kg_per_m: 115}
vibration_isolation: {operating_rpm: 1780, static_deflection_in: 1.5, target_isolation_pct: 95, floor_static_deflection_in: 0.2, equipment_weight_lb: 2400, inertia_base_weight_lb: 4800}
```

## GPU cold-plate thermal stack-up, dew-point insulation & filtration

`analyze_thermal_stackup_and_condensation` provides `cold_plate_stackup`
(junction-to-coolant thermal resistance with TIM aging & parallel flow
maldistribution), `pipe_insulation_condensation` (exact cylindrical radial
conduction minimum insulation thickness against ambient dew point),
`sidestream_filtration` (closed-loop bypass turnover time & particulate decay),
`two_phase_immersion_relief` (NCG partial pressure, condenser-loss ride-through
time & API 520 rupture-disc/relief vapor orifice sizing), and
`liquid_leak_containment` (QD orifice leak rate, ballistic busbar spray reach &
drip-tray spill containment).

```yaml
system_id: AI-SLED-LOOP
evidence: "synthetic cold plate, ambient dew point and filtration inputs"
cold_plate_stackup: {chip_tdp_W: 1000, supply_coolant_C: 35, nominal_branch_flow_lpm: 3.0, R_jc_C_per_W: 0.015, R_tim_C_per_W: 0.010, tim_aging_multiplier: 1.3, R_coldplate_nom_C_per_W: 0.012, flow_maldistribution_factor: 0.85, max_junction_C: 85, min_margin_C: 5}
pipe_insulation_condensation: {ambient_Tdb_C: 26, ambient_RH_pct: 65, fluid_temp_C: 18, pipe_od_mm: 114.3, insulation_k_W_m_K: 0.036, provided_thickness_mm: 25}
sidestream_filtration: {system_volume_gal: 12000, main_loop_flow_gpm: 2000, bypass_pct: 7.5, filter_efficiency: 0.90, elapsed_hours: 6.0}
```

## DOAS pressure cascade, water-side economizer bins & ASHRAE 15/34

`analyze_economizer_cascade_and_ashrae15` provides `room_pressure_cascade`
(multi-zone orifice leakage balance and makeup CFM across +15/0/-10 Pa rooms),
`waterside_economizer_bins` (full/integrated/chiller free-cooling changeover
bins), and `ashrae15_refrigerant_safety` (ASHRAE 34 A1/A2L RCL charge limit &
ASHRAE 15 Eq. 8-1 emergency machinery-room exhaust).

```yaml
facility_id: PLANT-DOAS-1
evidence: "synthetic room leakage, wet-bulb bins and refrigerant charge"
room_pressure_cascade:
  rooms: [{id: WS, target_pressure_pa: 15, supply_cfm: 2500}, {id: CORR, target_pressure_pa: 0}]
  paths: [{from_room: WS, to_room: CORR, leakage_area_ft2: 1.2}]
waterside_economizer_bins:
  it_load_kw: 8000
  chws_temp_F: 54
  chwr_temp_F: 66
  tower_approach_F: 5
  hx_approach_F: 3
  bins: [{hours: 3500, Twb_F: 42}, {hours: 2800, Twb_F: 52}, {hours: 2460, Twb_F: 68}]
ashrae15_refrigerant_safety: {refrigerant: "R-1234ze(E)", largest_circuit_charge_lb: 1200, room_volume_ft3: 80000, provided_emergency_cfm: 4000}
```


