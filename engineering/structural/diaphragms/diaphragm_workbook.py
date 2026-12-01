"""Create a partial review workbook from selected diaphragm results."""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook

from engineering.structural.diaphragms.diaphragm import _finite
from engineering.structural.diaphragms.diaphragm_schedule import summarize_diaphragm


def create_diaphragm_review_workbook(data: object, report_bytes: bytes) -> bytes:
    summary = summarize_diaphragm(data, report_bytes)
    workbook = Workbook()
    metadata = workbook.active
    metadata.title = "Review"

    def append(sheet, values):
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"

    append(metadata, ["Status", "PARTIAL - NOT A COMPLETE DESIGN OR SUBMISSION"])
    append(metadata, ["Evidence", summary["evidence"]])
    append(metadata, ["Analysis report", summary["source"]["path"]])
    append(metadata, ["Analysis SHA-256", summary["source"]["sha256"]])
    append(metadata, ["Limitations", summary["limitations"]])
    all_stations = [station for case in summary["load_cases"] for station in case["stations"]]
    append(metadata, ["Unresolved stations", sum(
        station["comparison"] == "inconclusive_tied_cells" for station in all_stations
    )])
    walls = workbook.create_sheet("Wall reactions")
    stations = workbook.create_sheet("Station shears")
    candidates = workbook.create_sheet("Station candidates")
    chords = workbook.create_sheet("Chord forces")
    append(walls, ["Case", "Wall", "Reaction magnitude (kip)", "Mapping evidence"])
    append(stations, ["Case", "Wall", "Station fraction", "Unit shear magnitude (plf)",
                      "Status", "Selected grid", "Selection evidence",
                      "Candidate minimum (plf)", "Candidate maximum (plf)", "Candidate spread (plf)"])
    append(candidates, ["Case", "Wall", "Station fraction", "Grid i", "Grid j",
                        "Unit shear magnitude (plf)"])
    append(chords, ["Case", "Chord", "Maximum force magnitude (kip)", "Mapping evidence"])
    for case in summary["load_cases"]:
        for wall in case["walls"]:
            append(walls, [case["name"], wall["line"], wall["reaction_kips"], wall["evidence"]])
        for station in case["stations"]:
            selected = station.get("selected_grid")
            values = [candidate["unit_shear_plf"] for candidate in station["candidate_cells"]]
            lower, upper = min(values), max(values)
            spread = _finite(upper - lower, "candidate shear spread")
            append(stations, [case["name"], station["line"], station["station_frac"],
                              station["unit_shear_plf"], station["comparison"],
                              ", ".join(str(v) for v in selected) if selected is not None else None,
                              station.get("selection_evidence"), lower, upper, spread])
            for candidate in station["candidate_cells"]:
                append(candidates, [case["name"], station["line"], station["station_frac"],
                                    *candidate["grid"], candidate["unit_shear_plf"]])
        for chord in case["bar_groups"]:
            append(chords, [case["name"], chord["chord_id"], chord["force_kips"], chord["evidence"]])
    for sheet in workbook:
        sheet.freeze_panes = "A2"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
