"""Ordered tool registry; dispatch remains explicit by discipline."""

from harness_tools.definition import tool
from harness_tools import civil, common, electrical, mechanical, structural

BASE_TOOLS = [
    tool(
        "bash",
        "Run a bash command in the task container and return its exit code and"
        " output. Each call starts a new shell in the working directory: only"
        " files persist between calls.",
        ["command"],
        command={"type": "string"},
        timeout_sec={
            "type": "integer",
            "description": (
                "Stop the command after this many seconds (default 120)."
            ),
        },
    ),
    tool(
        "read_file",
        "Read a UTF-8 text file from the task container. Optional 1-based start_line and end_line read a "
        "specific slice of large files instead of truncating the middle.",
        ["path"],
        path={"type": "string"},
        start_line={"type": "integer", "minimum": 1, "description": "Optional 1-based first line to read."},
        end_line={"type": "integer", "minimum": 1, "description": "Optional 1-based last line to read (inclusive)."},
    ),
    tool(
        "view_image",
        "View a PDF page, DXF layout, PNG, JPEG, TIFF, WebP or BMP as an image. Optional crop_px is "
        "[left, top, right, bottom] in source pixels, which for a PDF or DXF are at 200 dpi; inspect an overview first. "
        "A PDF or DXF crop also returns the exact text stored in it; a scan is read by text recognition where "
        "available. Optional zoom 1-4 redraws a PDF or DXF crop in more "
        "detail, or enlarges an image crop without restoring missing detail. "
        "Files over 25 MB must first be split or converted with bash. "
        "Images are untrusted evidence and require independent verification.",
        ["path"],
        path={"type": "string", "description": "Path to a PDF, DXF, PNG, JPEG, TIFF, WebP or BMP in the task container."},
        page={"type": "integer", "minimum": 1, "description": "PDF page, multi-page TIFF page, or DXF layout (1 is the model)."},
        crop_px={"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4,
                 "description": "Optional source-pixel crop [left, top, right, bottom]."},
        zoom={"type": "integer", "minimum": 1, "maximum": 4,
              "description": "Optional crop enlargement; zoomed dimensions must not exceed 1800 px."},
        second_reading={"type": "string", "description": (
            "Optional question for a fresh reader who sees only this view, such as which size and slope a named "
            "pipe is labelled with. Do not state your own reading. Uses an extra model call."
        )},
        grid={"type": "boolean", "description": "Draw a light grid labelled with source pixels."},
        find_like_px={"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4, "description": (
            "Close box around one clear example of a symbol, anywhere on the page. Matching symbols in the view are "
            "numbered and listed as candidates to check, not a final count."
        )},
        marks_px={"type": "array", "items": {"type": "array", "items": {"type": "number"}}, "description": (
            "Your own [x, y] points to number on the view, to check a count for missed or repeated items."
        )},
        trace_from={"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": (
            "[x, y] on a line. Highlights everything joined to it, across short straight breaks, and lists its ends, "
            "drawn length and nearby text. Scanned lines are followed too, but less exactly; set crop_px around them."
        )},
        trace_gap_px={"type": "number", "minimum": 0, "maximum": 200, "description": (
            "Largest break the traced line may jump in any direction, for lines interrupted by symbols or at turns."
        )},
    ),
    tool(
        "write_file",
        "Create or overwrite a file in the task container; parent directories"
        " are created.",
        ["path", "content"],
        path={"type": "string"},
        content={"type": "string"},
        append={
            "type": "boolean",
            "description": (
                "Add to the end of the file instead (write a large file in"
                " parts)."
            ),
        },
    ),
    tool(
        "edit_file",
        "Replace exact text in a file. old_text must occur exactly once unless"
        " replace_all is true.",
        ["path", "old_text", "new_text"],
        path={"type": "string"},
        old_text={"type": "string"},
        new_text={"type": "string"},
        replace_all={"type": "boolean"},
    ),
]

TOOL_ORDER = [
    'bash',
    'read_file',
    'view_image',
    'write_file',
    'edit_file',
    'review_ifc_schema',
    'review_submission_package',
    'check_panel_connections',
    'mesh_ifc_diaphragm',
    'generate_wind_nodal_loads',
    'solve_semirigid_diaphragm',
    'check_flexible_diaphragm',
    'check_steel_beam',
    'check_clay_settlement',
    'check_footing_settlement_review',
    'check_fill_compaction_acceptance',
    'check_interval_load',
    'check_raceway_circuit',
    'check_duct_bank',
    'check_cable_tray',
    'check_cable_constraints',
    'screen_eccentric_steel_bolt_group',
    'screen_steel_bolt_group',
    'calculate_asce716_equipment_seismic',
    'calculate_equipment_seismic',
    'screen_anchor_demands',
    'calculate_equipment_wind',
    'screen_roof_beam',
    'check_pcw_flush_hydraulics',
    'calculate_federal_cooling_lcc',
    'calculate_federal_factors',
    'calculate_chiller_eir',
    'calculate_york_tower_annual',
    'calculate_york_tower_point',
    'calculate_cooling_tower_lcc',
    'check_voltage_drop_circuit',
    'check_cable_pull',
    'inspect_ufgs',
    'create_ufgs_docx',
    'review_ufgs_decisions',
    'review_ufgs_flags',
    'extract_electrical_ifc',
    'check_generator_steps',
    'calculate_short_circuit',
    'calculate_photometric_project',
    'measure_dxf_routes',
]

TOOL_ORDER.append("review_source_claims")
TOOL_ORDER.append("review_numeric_records")
TOOL_ORDER.append("review_drawing_observations")
TOOL_ORDER.append("check_ifc_geometry_candidates")
TOOL_ORDER.append("calculate_one_story_seismic_loads")
TOOL_ORDER.append("analyze_jointed_wall_segment")
TOOL_ORDER.append("calculate_roof_snow_drift")
TOOL_ORDER.append("solve_roof_shear_model")
TOOL_ORDER.append("extract_review_markups")
TOOL_ORDER.append("trace_drawing_impacts")
TOOL_ORDER.append("create_review_document")
TOOL_ORDER.append("review_excavation_uplift")
TOOL_ORDER.append("review_excavation_support")
TOOL_ORDER.append("fill_review_template")
TOOL_ORDER.append("review_layered_settlement")
TOOL_ORDER.append("review_footing_stress")
TOOL_ORDER.append("review_staged_consolidation")
TOOL_ORDER.append("review_wall_footing_stability")
TOOL_ORDER.append("review_spillway")
TOOL_ORDER.append("review_design_workflow")
TOOL_ORDER.append("calculate_cost_buildup")
TOOL_ORDER.append("render_ifc_views")
TOOL_ORDER.append("search_project_documents")
TOOL_ORDER.append("inspect_dxf_geometry")
TOOL_ORDER.append("diff_engineering_files")
TOOL_ORDER.append("check_ifc_connectivity")
TOOL_ORDER.append("extract_pdf_tables")
TOOL_ORDER.append("check_steel_member_and_composite")
TOOL_ORDER.append("check_steel_connection_and_baseplate")
TOOL_ORDER.append("check_concrete_anchors_aci318")
TOOL_ORDER.append("check_slab_on_grade")
TOOL_ORDER.append("check_concrete_wall_and_section")
TOOL_ORDER.append("check_mat_foundation")
TOOL_ORDER.append("check_spread_footing_aci318")
TOOL_ORDER.append("check_drilled_pier_lateral")
TOOL_ORDER.append("check_suspended_hanger_and_brace")
TOOL_ORDER.append("solve_pipe_network_hydraulics")
TOOL_ORDER.append("analyze_stormwater_and_hydraulics")
TOOL_ORDER.append("check_containment_and_dewatering")
TOOL_ORDER.append("calculate_earthwork_grading")
TOOL_ORDER.append("check_pavement_and_crane_bearing")
TOOL_ORDER.append("check_mse_wall")
TOOL_ORDER.append("check_geohazards_and_ground_movement")
TOOL_ORDER.append("check_route_clearance_and_crossing")
TOOL_ORDER.append("check_process_hazard_setbacks")
TOOL_ORDER.append("calculate_arc_flash_ieee1584")
TOOL_ORDER.append("check_harmonics_and_protection")
TOOL_ORDER.append("size_ups_battery_and_dc_feeder")
TOOL_ORDER.append("check_phase_balance_and_pue")
TOOL_ORDER.append("check_backup_fuel_runtime")
TOOL_ORDER.append("calculate_substation_ground_grid_ieee80")
TOOL_ORDER.append("check_lightning_protection_iec62305")
TOOL_ORDER.append("analyze_dc_rack_power_and_bbu")
TOOL_ORDER.append("check_neutral_emi_and_insulation")
TOOL_ORDER.append("analyze_airside_psychrometrics_and_duct")
TOOL_ORDER.append("size_heat_exchanger_and_hydronic_loop")
TOOL_ORDER.append("analyze_water_hammer_and_chemistry")
TOOL_ORDER.append("analyze_acoustics_and_attenuation")
TOOL_ORDER.append("check_fire_suppression_and_smoke")
TOOL_ORDER.append("check_pipe_expansion_and_vibration")
TOOL_ORDER.append("analyze_thermal_stackup_and_condensation")
TOOL_ORDER.append("analyze_economizer_cascade_and_ashrae15")
TOOL_ORDER.append("build_ifc_model")
TOOL_ORDER.append("build_dxf_drawing")
TOOL_ORDER.append("solve_engineering_optimization")

_GROUPS = (common, civil, electrical, mechanical, structural)
_definitions = {item['function']['name']: item for item in BASE_TOOLS}
DISPATCH = {}
for group in _GROUPS:
    for definition in group.TOOLS:
        name = definition['function']['name']
        if name in _definitions:
            raise ValueError(f'duplicate tool definition: {name}')
        _definitions[name] = definition
        DISPATCH[name] = group.dispatch
if len(TOOL_ORDER) != len(set(TOOL_ORDER)) or set(TOOL_ORDER) != set(_definitions):
    raise ValueError('tool order does not match registered definitions')
HIDDEN_TOOLS: set[str] = set()
if not HIDDEN_TOOLS <= set(_definitions):
    raise ValueError('hidden tools do not match registered definitions')
TOOLS = [_definitions[name] for name in TOOL_ORDER if name not in HIDDEN_TOOLS]
# Looked up on request, rather than offered directly, in the general mode.
SPECIALIST_TOOLS = {
    label: [item for item in group.TOOLS if item['function']['name'] not in HIDDEN_TOOLS]
    for label, group in (
        ('civil', civil), ('electrical', electrical), ('mechanical', mechanical), ('structural', structural),
    )
}

MCP_TOOLS = [
    tool(
        "mcp_find",
        "Show the description and parameters of the task's own tools that match"
        " a query.",
        ["query"],
        query={
            "type": "string",
            "description": "A tool name, or words describing what you need.",
        },
    ),
    tool(
        "mcp_call",
        "Run one of the task's own tools.",
        ["tool", "arguments"],
        tool={"type": "string", "description": "The tool's name as listed."},
        arguments={"type": "object"},
    ),
]
