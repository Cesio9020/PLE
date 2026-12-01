# Mechanical tests

`test_cooling_tower_lcc.py` tests the bounded cash-flow calculator and its
harness integration. `test_york_tower.py` tests the bounded fixed-load tower
point; `test_york_tower_annual.py` tests annual staging, energy calculations
and optional loss-factor and saturated-exit water estimates
and their harness integration. `test_york_tower_control.py` and
`test_chiller_eir.py` cover fan regimes and chiller performance.
`test_federal_present_value.py` and
`test_federal_factor_report.py` test factor calculation and tool dispatch.
`test_federal_cooling_lcc.py` tests the integration of annual water and energy
reports, tariffs, factors and capital events.
`test_plant_limits.py` tests annual and design-day water and electrical
limit comparisons and harness dispatch.
`test_cooling_design.py` tests coupled sizing conditions, flow limits,
average support loading, unevaluated cases and harness dispatch.
`test_cooling_roof_layout.py` tests framing zones, plan clearances,
roof-area accounting and harness dispatch.
