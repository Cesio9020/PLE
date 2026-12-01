"""Recognize the issued A2 wind task's explicit package-format contract."""

SCHEDULE_SHEETS = {
    "DeckZones": ["zone_id", "deck_code", "G_prime_used_kip_per_in", "capacity_asd_plf", "area_sf", "cost_usd"],
    "ChordSchedule": ["chord_id", "section_code", "length_ft", "cost_usd"],
    "Piers": ["pier_id", "panel", "line", "s0_ft", "s1_ft", "width_ft", "thickness_in",
              "top_z_ft", "k_kip_per_in", "embeds", "tiedown"],
    "ShearWalls": ["scenario", "line", "line_load_plf", "reaction_kips"],
    "Diaphragm": ["scenario", "line", "station_frac", "unit_shear_plf"],
    "Chords": ["scenario", "chord_id", "force_kips"],
    "Drift": ["scenario", "direction", "deflection_in"],
    "Convergence": ["level", "mesh_size_ft", "elements", "max_unit_shear_plf", "key_reaction_kips"],
    "Cost": ["item", "quantity", "unit_cost_usd", "total_usd"],
}
REGISTER_HEADERS = ["document", "clause", "requirement", "value", "units", "items"]


def a2_package_contract(instruction: str, deliverables: list[str]) -> dict | None:
    """Return a contract only when the issued title and complete schema are present."""
    normalized = " ".join(instruction.replace("`", "").replace("**", "").split())
    names = ("lateral_schedule.xlsx", "diaphragm_plan.dxf", "constraint_register.xlsx",
             "calculations.pdf", "design_basis.md")
    if ("Building A2 — roof diaphragm shears and shear wall loads for wind" not in normalized
            or "containing exactly these five files" not in normalized
            or any(name not in normalized for name in names)
            or any(sheet not in normalized or ", ".join(headers) not in normalized
                   for sheet, headers in SCHEDULE_SHEETS.items())
            or "Register" not in normalized or ", ".join(REGISTER_HEADERS) not in normalized):
        return None
    paths = [name for name in deliverables if name.endswith("/output/submission.zip")
             or name == "output/submission.zip"]
    if len(paths) != 1:
        return None
    return {
        "archive_path": paths[0],
        "evidence": "Building A2 wind task instruction, What you must deliver",
        "files": [
            {"name": names[0], "format": "xlsx", "sheets": SCHEDULE_SHEETS},
            {"name": names[1], "format": "dxf"},
            {"name": names[2], "format": "xlsx", "sheets": {"Register": REGISTER_HEADERS}},
            {"name": names[3], "format": "pdf"},
            {"name": names[4], "format": "markdown"},
        ],
    }
