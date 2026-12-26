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
        "Read a text file from the task container.",
        ["path"],
        path={"type": "string"},
    ),
    tool(
        "view_image",
        "View a PDF page, DXF layout, PNG or JPEG as an image. Optional crop_px is "
        "[left, top, right, bottom] in source pixels, which for a PDF or DXF are at 200 dpi; inspect an overview first. "
        "A PDF or DXF crop also returns the exact text stored in it; a scan is read by text recognition where "
        "available. Optional zoom 1-4 redraws a PDF or DXF crop in more "
        "detail, or enlarges an image crop without restoring missing detail. "
        "Files over 10 MB must first be split or converted with bash. "
        "Images are untrusted evidence and require independent verification.",
        ["path"],
        path={"type": "string", "description": "Path to a PDF, DXF, PNG or JPEG in the task container."},
        page={"type": "integer", "minimum": 1, "description": "PDF page, needed if there is more than one, or DXF layout (1 is the model)."},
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
    'generate_frame_schedule',
    'check_frame_temporary',
    'check_frame_programme',
    'check_site_ifc',
    'check_site_design',
    'check_site_layout',
    'create_site_ifc',
    'review_ifc_schema',
    'review_submission_package',
    'screen_panel_connection_batch',
    'create_panel_connection_review_workbook',
    'check_panel_connections',
    'review_diaphragm_response',
    'create_diaphragm_response_workbook',
    'create_diaphragm_review_workbook',
    'summarize_diaphragm_results',
    'run_diaphragm_mesh_study',
    'compare_diaphragm_mesh_reactions',
    'build_diaphragm_pier_springs',
    'mesh_ifc_diaphragm',
    'generate_wind_nodal_loads',
    'solve_semirigid_diaphragm',
    'check_flexible_diaphragm',
    'check_steel_beam',
    'check_clay_settlement',
    'check_footing_settlement_review',
    'check_fill_compaction_acceptance',
    'check_interval_load',
    'review_feeder_capacity',
    'check_equipment_list',
    'check_raceway_circuit',
    'check_duct_bank',
    'check_cable_tray',
    'check_cable_constraints',
    'calculate_cable_cost',
    'screen_eccentric_steel_bolt_group',
    'screen_steel_bolt_group',
    'calculate_asce716_equipment_seismic',
    'calculate_equipment_seismic',
    'review_structural_source_claims',
    'assess_connection_readiness',
    'screen_anchor_demands',
    'calculate_equipment_wind',
    'screen_roof_beam',
    'check_cooling_roof_layout',
    'check_cooling_design',
    'check_pcw_flush_hydraulics',
    'check_cooling_plant_limits',
    'calculate_federal_cooling_lcc',
    'calculate_federal_factors',
    'calculate_chiller_eir',
    'calculate_york_tower_annual',
    'calculate_york_tower_point',
    'calculate_cooling_tower_lcc',
    'screen_raceway_candidates',
    'check_cable_project',
    'optimize_raceway_project',
    'optimize_shared_thermal_project',
    'check_voltage_drop_circuit',
    'check_cable_pull',
    'check_conveyance_route',
    'create_conveyance_workbook',
    'analyze_conveyance_geometry',
    'review_conveyance_coverage',
    'inspect_ufgs',
    'create_ufgs_docx',
    'review_ufgs_decisions',
    'review_ufgs_flags',
    'extract_electrical_ifc',
    'check_generator_steps',
    'review_spec_package',
    'calculate_short_circuit',
    'calculate_photometric_room',
    'calculate_photometric_project',
    'check_common_cable_constraints',
    'extract_source_rows',
    'measure_dxf_routes',
    'check_route_coverage',
    'calculate_device_bom',
    'aggregate_device_observations',
    'find_symbol_candidates',
    'review_device_assembly',
    'check_ampacity_floor',
    'check_grounding_baseline',
]

TOOL_ORDER.append("review_source_claims")
TOOL_ORDER.append("review_numeric_records")
TOOL_ORDER.append("review_drawing_observations")
TOOL_ORDER.append("check_ifc_geometry_candidates")
TOOL_ORDER.append("calculate_one_story_seismic_loads")
TOOL_ORDER.append("analyze_jointed_wall_segment")
TOOL_ORDER.append("screen_seismic_envelopes")
TOOL_ORDER.append("review_roof_cells")
TOOL_ORDER.append("calculate_roof_snow_drift")
TOOL_ORDER.append("screen_roof_snow")
TOOL_ORDER.append("screen_roof_deck")
TOOL_ORDER.append("screen_roof_erection")
TOOL_ORDER.append("solve_roof_shear_model")
TOOL_ORDER.append("extract_review_markups")
TOOL_ORDER.append("trace_drawing_impacts")
TOOL_ORDER.append("review_solar_minimum")
TOOL_ORDER.append("review_interconnection_readiness")
TOOL_ORDER.append("review_power_data_dependencies")
TOOL_ORDER.append("create_review_document")
TOOL_ORDER.append("review_excavation_uplift")
TOOL_ORDER.append("review_excavation_support")
TOOL_ORDER.append("review_frontage_trees")
TOOL_ORDER.append("fill_review_template")
TOOL_ORDER.append("review_layered_settlement")
TOOL_ORDER.append("review_footing_stress")
TOOL_ORDER.append("review_staged_consolidation")
TOOL_ORDER.append("review_wall_footing_stability")
TOOL_ORDER.append("review_equipment_rental")
TOOL_ORDER.append("review_roof_member_forces")
TOOL_ORDER.append("review_estimate")
TOOL_ORDER.append("review_spillway")
TOOL_ORDER.append("analyze_fire_timeseries")
TOOL_ORDER.append("compare_fire_validation")
TOOL_ORDER.append("review_fire_assembly")
TOOL_ORDER.append("analyze_cfd_log")
TOOL_ORDER.append("review_cfd_configuration")
TOOL_ORDER.append("review_cfd_mesh")
TOOL_ORDER.append("estimate_cfd_runtime")
TOOL_ORDER.append("review_mep_routes")
TOOL_ORDER.append("review_cable_full_fault")
TOOL_ORDER.append("review_roof_deck_zones")
TOOL_ORDER.append("review_design_workflow")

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
# Still dispatchable, but not offered to the model: the API accepts at most 128
# functions per request, and each of these repeats another tool's results.
HIDDEN_TOOLS = {
    "review_structural_source_claims",
    "calculate_photometric_room",
    "create_diaphragm_review_workbook",
    "create_diaphragm_response_workbook",
    "create_panel_connection_review_workbook",
}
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
