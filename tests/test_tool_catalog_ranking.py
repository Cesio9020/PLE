"""Tests for the grouped specialist catalog, token-aware ranking, and 1-turn auto-expansion."""

from __future__ import annotations

import asyncio
import json
import unittest

import yaml

from harness import Agent
from harness_tools import SPECIALIST_TOOLS, common
from harness_tools.catalog import CATALOG_BLURBS, format_specialist_catalog, rank_tools_scored
from harness_tools.guides import tool_guide


class FakeSession:
    workdir = "/project"

    def __init__(self, files: dict[str, bytes] | None = None):
        self.files = files or {}
        self.writes: dict[str, bytes | str] = {}

    async def log(self, _message: str) -> None:
        pass

    async def read_file(self, path: str) -> bytes:
        for key in (path, path.removeprefix("/project/"), "/project/" + path.lstrip("/")):
            if key in self.files:
                return self.files[key]
        raise FileNotFoundError(path)

    async def write_file(self, path: str, content: bytes | str) -> int:
        self.writes[path] = content
        return len(content)


class ToolCatalogAndRankingTests(unittest.TestCase):
    def test_catalog_covers_every_specialist_tool_with_no_extras(self):
        registered = {
            t["function"]["name"]
            for tools in SPECIALIST_TOOLS.values()
            for t in tools
        }
        self.assertEqual(set(CATALOG_BLURBS), registered)
        rendered = format_specialist_catalog(SPECIALIST_TOOLS)
        for name, blurb in CATALOG_BLURBS.items():
            self.assertIn(name, rendered)
            self.assertIn(blurb, rendered)
        # Keep the grouped catalog compact (< 8,800 chars)
        self.assertLess(len(rendered), 8800)

    def test_no_substring_collisions_and_accurate_top1_ranking(self):
        offered = [*common.TOOLS, *(t for g in SPECIALIST_TOOLS.values() for t in g)]
        tmap = {t["function"]["name"]: t["function"]["description"] for t in offered}

        expectations = {
            "transformer fault": "calculate_short_circuit",
            "lighting illuminance": "calculate_photometric_project",
            "weir freeboard": "review_spillway",
            "proctor compaction": "check_fill_compaction_acceptance",
            "hydraulic heave uplift": "review_excavation_uplift",
            "retaining wall sliding": "review_wall_footing_stability",
            "conduit pull tension": "check_cable_pull",
            "grounding conductor": "check_cable_constraints",
            "snow drift": "calculate_roof_snow_drift",
            "steel beam deflection": "check_steel_beam",
            "chiller eir": "calculate_chiller_eir",
            "specsintact": "inspect_ufgs",
            "pdf schedule": "extract_pdf_tables",
            "dxf setback": "inspect_dxf_geometry",
            "ifc clash": "check_ifc_geometry_candidates",
            "ifc touching clearance": "check_ifc_geometry_candidates",
            "pipe slope connectivity": "check_ifc_connectivity",
            "revision pdf diff": "diff_engineering_files",
            "hidden excel sheet comment": "search_project_documents",
            "composite beam shear studs": "check_steel_member_and_composite",
            "steel column buckling interaction": "check_steel_member_and_composite",
            "gusset plate whitmore block shear": "check_steel_connection_and_baseplate",
            "column base plate prying": "check_steel_connection_and_baseplate",
            "concrete anchor breakout aci 318": "check_concrete_anchors_aci318",
            "slab on grade forklift westergaard": "check_slab_on_grade",
            "tilt up slender wall p delta": "check_concrete_wall_and_section",
            "shear wall penetration jamb opening": "check_concrete_wall_and_section",
            "mat foundation vibration resonance": "check_mat_foundation",
            "generator step load voltage dip": "check_generator_steps",
            "spread footing punching shear uplift": "check_spread_footing_aci318",
            "drilled pier broms lateral embedment": "check_drilled_pier_lateral",
            "busway trapeze hanger seismic sway brace": "check_suspended_hanger_and_brace",
            "monorail hoist beam fatigue web crippling": "check_steel_member_and_composite",
            "shear wall boundary element confinement": "check_concrete_wall_and_section",
            "fire water loop network residual pressure": "solve_pipe_network_hydraulics",
            "stormwater detention pond routing riprap culvert": "analyze_stormwater_and_hydraulics",
            "spcc oil containment dewatering drawdown": "check_containment_and_dewatering",
            "mass grading cut fill balance ffe haul": "calculate_earthwork_grading",
            "aashto rigid pavement cbr crane outrigger bearing": "check_pavement_and_crane_bearing",
            "mse retaining wall geogrid pullout seismic": "check_mse_wall",
            "cpt seismic liquefaction lateral spread karst frost": "check_geohazards_and_ground_movement",
            "heavy haul swept path breakover railroad casing": "check_route_clearance_and_crossing",
            "gas turbine thermal radiation blast overpressure setback": "check_process_hazard_setbacks",
            "arc flash incident energy ieee 1584 ppe boundary": "calculate_arc_flash_ieee1584",
            "ieee 519 harmonic tdd relay tcc coordination spd": "check_harmonics_and_protection",
            "ups vrla lithium battery dc feeder drups tco": "size_ups_battery_and_dc_feeder",
            "busway phase unbalance pue metering copper aluminum loss": "check_phase_balance_and_pue",
            "diesel fuel tank heel ullage 48 hour runtime": "check_backup_fuel_runtime",
            "substation ground grid ieee 80 step touch gpr": "calculate_substation_ground_grid_ieee80",
            "lightning protection iec 62305 rolling sphere separation": "check_lightning_protection_iec62305",
            "800vdc ai rack sidecar orv3 bbu holdup": "analyze_dc_rack_power_and_bbu",
            "triplen neutral heating k factor biot savart emi neta megger": "check_neutral_emi_and_insulation",
            "crah coil psychrometrics floor tile iec bin exhaust backpressure": "analyze_airside_psychrometrics_and_duct",
            "cdu plate heat exchanger lmtd buffer tank valve cv npsha": "size_heat_exchanger_and_hydronic_loop",
            "riser water hammer joukowsky surge vessel lsi cooling chemistry": "analyze_water_hammer_and_chemistry",
            "property line octave band acoustics maekawa barrier silencer dba": "analyze_acoustics_and_attenuation",
            "nfpa 2001 clean agent hold time vesda transport lfl ventilation": "check_fire_suppression_and_smoke",
            "pipe thermal expansion loop spring vibration isolator": "check_pipe_expansion_and_vibration",
            "gpu cold plate junction condensation dewpoint sidestream filtration": "analyze_thermal_stackup_and_condensation",
            "doas room pressure cascade waterside economizer ashrae 15 refrigerant": "analyze_economizer_cascade_and_ashrae15",
        }
        for query, expected_top in expectations.items():
            with self.subTest(query=query):
                hits = rank_tools_scored(query, tmap)
                self.assertTrue(hits, f"expected hits for {query!r}")
                self.assertEqual(hits[0][0], expected_top, f"got {hits[:3]} for {query!r}")

        # Verify 'fault' does not collide with 'default' in render_ifc_views / calculate_cost_buildup
        fault_names = [n for n, _ in rank_tools_scored("transformer fault", tmap)]
        self.assertNotIn("render_ifc_views", fault_names)
        self.assertNotIn("calculate_cost_buildup", fault_names)

        # Verify 'lighting' does not collide with 'highlighting' in render_ifc_views
        light_names = [n for n, _ in rank_tools_scored("lighting illuminance", tmap)]
        self.assertNotIn("render_ifc_views", light_names)

        # Irrelevant query returns nothing
        self.assertEqual(rank_tools_scored("quantum teleportation widget", tmap), [])

    def test_auto_expansion_and_comma_separated_multi_lookup(self):
        agent = Agent(FakeSession())

        # Single / clear winner auto-expands full parameters immediately in 1 call
        expanded = agent.find_engineering_tools("proctor compaction")
        self.assertIn("check_fill_compaction_acceptance", expanded)
        self.assertIn("parameters:", expanded)

        clear_winner = agent.find_engineering_tools("steel beam deflection")
        self.assertIn("check_steel_beam:", clear_winner)
        self.assertIn("parameters:", clear_winner)
        self.assertIn("Other possible matches:", clear_winner)

        # Comma-separated exact names expand all requested tools in 1 turn
        multi = agent.find_engineering_tools("check_duct_bank, check_cable_tray")
        self.assertIn("check_duct_bank:", multi)
        self.assertIn("check_cable_tray:", multi)
        self.assertEqual(multi.count("parameters:"), 2)

        # No match suggests Python via bash
        miss = agent.find_engineering_tools("quantum teleportation widget")
        self.assertIn("no specialist tool matches", miss)
        self.assertIn("Python", miss)

    def test_six_structural_and_mat_tools_guides_and_dispatch(self):
        samples = {
            "check_steel_member_and_composite": {
                "evidence": "test",
                "compression": {
                    "Ag_in2": 14.4, "Fy_ksi": 50.0, "rx_in": 4.35, "ry_in": 2.54,
                    "Lx_ft": 14.0, "Ly_ft": 14.0,
                },
            },
            "check_steel_connection_and_baseplate": {
                "evidence": "test",
                "plate_gusset": {
                    "Fy_ksi": 50.0, "Fu_ksi": 65.0, "thickness_in": 0.5,
                    "fillet_weld": {"weld_size_in": 0.25, "total_length_in": 10.0, "demand_kip": 50.0},
                },
            },
            "check_concrete_anchors_aci318": {
                "evidence": "test", "anchor_type": "post_installed",
                "fc_psi": 4000.0, "hef_in": 4.0, "da_in": 0.5,
                "Ase_in2": 0.1419, "futa_psi": 65000.0, "ha_in": 8.0,
                "Nua_group_lb": 2000.0, "Vua_group_lb": 1500.0,
            },
            "check_slab_on_grade": {
                "evidence": "test", "thickness_in": 8.0, "fc_psi": 4000.0, "subgrade_k_pci": 150.0,
                "load_cases": [{"id": "rack", "load_lb": 5000.0, "contact_area_in2": 36.0}],
            },
            "check_concrete_wall_and_section": {
                "evidence": "test",
                "rc_section": {
                    "b_in": 12.0, "h_in": 18.0, "d_in": 15.5,
                    "fc_psi": 4000.0, "fy_psi": 60000.0, "As_in2": 1.24, "Mu_kip_ft": 60.0,
                },
            },
            "check_mat_foundation": {
                "evidence": "test", "length_x_ft": 30.0, "width_y_ft": 12.0,
                "thickness_ft": 3.0, "q_allow_ksf": 3.0,
                "equip_operating_weight_kip": 60.0, "min_mass_ratio": 2.0,
            },
            "check_spread_footing_aci318": {
                "evidence": "test", "B_ft": 10.0, "L_ft": 10.0, "h_in": 24.0,
                "fc_psi": 4000.0, "fy_psi": 60000.0, "col_cx_in": 18.0, "col_cy_in": 18.0,
                "Pu_kip": 280.0,
            },
            "check_drilled_pier_lateral": {
                "evidence": "test",
                "ibc_embedment": {
                    "diameter_ft": 2.5, "lateral_load_lb": 3000.0, "load_height_ft": 8.0,
                    "S_rate_psf_per_ft": 150.0,
                },
            },
            "check_suspended_hanger_and_brace": {
                "evidence": "test",
                "sway_brace": {"Fp_lateral_lb": 500.0, "brace_angle_from_vertical_deg": 45.0},
            },
            "solve_pipe_network_hydraulics": {
                "evidence": "test",
                "nodes": [
                    {"id": "S", "elevation_ft": 0.0, "fixed_pressure_psi": 70.0},
                    {"id": "N", "elevation_ft": 0.0, "demand_gpm": 500.0},
                ],
                "pipes": [{"id": "P1", "from_node": "S", "to_node": "N", "length_ft": 400.0, "diameter_in": 8.0}],
            },
            "analyze_stormwater_and_hydraulics": {
                "evidence": "test",
                "runoff": {"area_acres": 5.0, "C_rational": 0.8, "intensity_in_per_hr": 3.0},
            },
            "check_containment_and_dewatering": {
                "evidence": "test",
                "secondary_containment": {
                    "basin_area_ft2": 400.0, "wall_height_ft": 3.0, "largest_unit_oil_gal": 2000.0,
                },
            },
            "calculate_earthwork_grading": {
                "evidence": "test",
                "zones": [{"id": "Z1", "area_ft2": 10000.0, "existing_elev_ft": 101.0, "proposed_elev_ft": 100.0}],
            },
            "check_pavement_and_crane_bearing": {
                "evidence": "test",
                "crane_pad": {
                    "crane_type": "outrigger", "q_allow_psf": 3000.0,
                    "outrigger_load_kip": 60.0, "mat_length_ft": 6.0, "mat_width_ft": 6.0,
                },
            },
            "check_mse_wall": {
                "evidence": "test",
                "wall_height_ft": 14.0, "reinforcement_length_ft": 10.0,
                "reinforced_gamma_pcf": 125.0, "reinforced_phi_deg": 34.0,
                "retained_gamma_pcf": 120.0, "retained_phi_deg": 30.0,
            },
            "check_geohazards_and_ground_movement": {
                "evidence": "test",
                "ground_movement": {
                    "slab_curling": {"joint_spacing_ft": 15.0, "slab_thickness_in": 8.0, "differential_shrinkage_strain": 0.0002},
                },
            },
            "check_route_clearance_and_crossing": {
                "evidence": "test",
                "buried_casing_crossing": {
                    "outer_diameter_in": 36.0, "wall_thickness_in": 0.5,
                    "cover_depth_ft": 8.0, "soil_unit_weight_pcf": 125.0,
                },
            },
            "check_process_hazard_setbacks": {
                "evidence": "test",
                "thermal_radiation": {"heat_release_MW": 25.0, "thresholds_kw_m2": [4.7]},
            },
            "calculate_arc_flash_ieee1584": {
                "evidence": "test",
                "buses": [{"id": "B1", "voltage_kv": 0.48, "bolted_fault_ka": 20.0, "clearing_time_s": 0.2}],
            },
            "check_harmonics_and_protection": {
                "evidence": "test",
                "spd_cascade": {
                    "stages": [{"id": "S1", "nominal_v_ln": 277, "mcov_v": 320, "vpr_v": 1200, "in_ka": 20, "sccr_ka": 200, "available_fault_ka": 50}],
                },
            },
            "size_ups_battery_and_dc_feeder": {
                "evidence": "test",
                "battery_dc_sizing": {
                    "it_load_kw": 500, "inverter_efficiency": 0.96, "runtime_min": 10,
                    "v_eod_string_v": 400.0, "string_kw_rating": 300.0,
                },
            },
            "check_phase_balance_and_pue": {
                "evidence": "test",
                "pue_energy_audit": {
                    "pue_meters": {"total_facility_energy_kwh": 1300, "it_equipment_energy_kwh": 1000},
                },
            },
            "check_backup_fuel_runtime": {
                "evidence": "test",
                "tanks": [{"id": "T1", "shape": "nominal", "nominal_capacity_gal": 20000}],
                "generators": {"total_burn_gph": 200},
            },
            "calculate_substation_ground_grid_ieee80": {
                "evidence": "test", "soil_resistivity_ohm_m": 200.0, "surface_resistivity_ohm_m": 2500.0,
                "surface_thickness_m": 0.1, "grid_Lx_m": 40.0, "grid_Ly_m": 40.0,
                "conductor_spacing_D_m": 5.0, "burial_depth_h_m": 0.5, "conductor_diameter_m": 0.01,
                "fault_current_amps": 1500.0, "fault_duration_s": 0.5,
            },
            "check_lightning_protection_iec62305": {
                "evidence": "test", "lpl_class": "II", "perimeter_m": 120.0, "down_conductor_count": 12,
            },
            "analyze_dc_rack_power_and_bbu": {
                "evidence": "test",
                "dc_architecture_compare": {
                    "rack_power_kw": 500.0,
                    "architectures": [{"id": "800V", "system_type": "dc_2wire", "voltage_v": 800.0}],
                },
            },
            "check_neutral_emi_and_insulation": {
                "evidence": "test",
                "neta_insulation_resistance": {
                    "tests": [{"id": "B1", "measured_mohm": 100.0, "min_mohm_fixed": 50.0}],
                },
            },
            "analyze_airside_psychrometrics_and_duct": {
                "evidence": "test",
                "floor_tile_schedule": {
                    "underfloor_static_inwg": 0.08,
                    "tiles": [{"id": "R1", "open_area_pct": 56.0, "rack_kw": 10.0}],
                },
            },
            "size_heat_exchanger_and_hydronic_loop": {
                "evidence": "test",
                "plate_hx": {"duty_kw": 500, "hot_in_F": 100, "hot_out_F": 85, "cold_in_F": 75, "cold_out_F": 90},
            },
            "analyze_water_hammer_and_chemistry": {
                "evidence": "test",
                "water_hammer_surge": {
                    "pipe_length_m": 60, "inner_diameter_mm": 300, "wall_thickness_mm": 9.5,
                    "velocity_m_s": 2.0, "static_pressure_bar": 6.0,
                },
            },
            "analyze_acoustics_and_attenuation": {
                "evidence": "test",
                "sources": [{"id": "S1", "x_m": 0, "y_m": 0, "lw_octave_db": [90, 90, 90, 90, 90, 90, 90, 90]}],
                "receivers": [{"id": "R1", "x_m": 0, "y_m": 50, "limit_dba": 65}],
            },
            "check_fire_suppression_and_smoke": {
                "evidence": "test",
                "gas_dilution_ventilation": {
                    "room_volume_ft3": 20000, "gas_release_cfm": 10, "gas_lfl_vol_pct": 4.0, "exhaust_cfm": 2000,
                },
            },
            "check_pipe_expansion_and_vibration": {
                "evidence": "test",
                "vibration_isolation": {"operating_rpm": 1780, "static_deflection_in": 1.5},
            },
            "analyze_thermal_stackup_and_condensation": {
                "evidence": "test",
                "sidestream_filtration": {"system_volume_gal": 10000, "sidestream_flow_gpm": 100},
            },
            "analyze_economizer_cascade_and_ashrae15": {
                "evidence": "test",
                "ashrae15_refrigerant_safety": {
                    "refrigerant": "R-513A", "largest_circuit_charge_lb": 500, "room_volume_ft3": 50000,
                },
            },
        }
        files = {
            f"/project/in_{name}.yaml": yaml.safe_dump(payload).encode("utf-8")
            for name, payload in samples.items()
        }
        session = FakeSession(files)
        agent = Agent(session)
        for name in samples:
            with self.subTest(tool=name):
                guide = tool_guide(name)
                self.assertIn(name, guide)
                self.assertIn("```yaml", guide)

                out = asyncio.run(agent.run_tool(
                    name, {"input_path": f"in_{name}.yaml", "output_path": f"out_{name}.json"}
                ))
                self.assertIn("Checker status: partial", out)
                saved = json.loads(session.writes[f"out_{name}.json"])
                self.assertEqual(saved["status"], "partial")

                err = asyncio.run(agent.run_tool(
                    name, {"input_path": f"in_{name}.yaml", "output_path": f"in_{name}.yaml"}
                ))
                self.assertIn("output_path must differ from input_path", err)


if __name__ == "__main__":
    unittest.main()
