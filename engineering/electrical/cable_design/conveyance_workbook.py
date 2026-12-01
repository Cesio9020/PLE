"""Populate a conveyance template with supplied records and live cost formulas."""

from __future__ import annotations

from io import BytesIO
import math

from openpyxl import load_workbook

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


HEADERS = {
    "Items": "item_id recommended_type cable_size sets overhead_conductor design_current_a ampacity_per_set_a route_length_ft total_project_cost_usd cost_per_lf_usd",
    "Segments": "item_id seg_no method route cover_in duct_rows duct_cols duct_size_in spare_ducts shared_with reinforced soil_type protective_system slope_h_per_v dewatering",
    "Structures": "item_id structure_id kind x_ft y_ft pole_height_ft guys dead_end protective_system slope_h_per_v",
    "Pulls": "item_id pull_id from_id to_id length_ft max_tension_lb max_sidewall_lb_per_ft jam_ratio fill_pct",
    "Alternatives": "item_id type admissible governing_clause length_ft labor_mh labor_usd equipment_usd material_usd subcontract_usd direct_cost_usd jooh_usd hooh_usd profit_usd bond_usd escalation_usd contract_cost_usd contingency_usd sioh_usd total_project_cost_usd cost_per_lf_usd recommended",
    "Takeoff": "item_id type code quantity unit labor_mh labor_usd equipment_usd material_usd subcontract_usd",
    "LaborRates": "class wd_group classification base_usd fringe_usd burden_pct loaded_rate_usd",
    "EquipmentRates": "equipment_id description source hourly_rate_usd",
    "Markups": "parameter value",
    "Register": "req_id document clause requirement value applies_to",
    "Findings": "finding_id document location defect correction",
}


def create_conveyance_workbook(data: object, template_bytes: bytes) -> bytes:
    data = mapping(data, "input")
    keys = {"template_path", "rows", "markups", "bond_duration_months"}
    check_keys(data, keys, keys | {"labor_allocations"}, "input")
    text(data["template_path"], "template_path")
    duration = number(data["bond_duration_months"], "bond_duration_months")
    if not duration.is_integer():
        raise InputError("bond_duration_months must be a whole number")
    rows = mapping(data["rows"], "rows")
    sheet_names = set(HEADERS) - {"Markups"}
    check_keys(rows, sheet_names, sheet_names, "rows")
    markup = mapping(data["markups"], "markups")
    markup_keys = {"jooh_pct", "hooh_pct", "profit_pct", "escalation_factor", "contingency_pct",
                   "sioh_pct", "area_cost_factor_applied", "wage_determination"}
    check_keys(markup, markup_keys, markup_keys, "markups")
    markup_values = {key: (text(markup[key], f"markups.{key}") if key == "wage_determination"
                           else number(markup[key], f"markups.{key}", allow_zero=key not in {
                               "escalation_factor", "area_cost_factor_applied"}))
                     for key in markup_keys}
    if markup_values["escalation_factor"] < 1:
        raise InputError("markups.escalation_factor must not be less than 1")
    workbook = load_workbook(BytesIO(template_bytes))
    if set(workbook.sheetnames) != set(HEADERS):
        raise InputError("template must have the issued conveyance sheet names")
    for name, header in HEADERS.items():
        sheet = workbook[name]
        expected = header.split()
        if [sheet.cell(1, col).value for col in range(1, len(expected) + 1)] != expected:
            raise InputError(f"template {name} has unexpected headers")
        if any(cell.value is not None for row in sheet.iter_rows(min_row=2) for cell in row):
            raise InputError(f"template {name} must not contain data rows")

    generated = {
        "Items": {"total_project_cost_usd", "cost_per_lf_usd"},
        "Alternatives": set(HEADERS["Alternatives"].split()[5:21]),
        "LaborRates": {"loaded_rate_usd"},
    }
    records: dict[str, list[dict[str, object]]] = {}
    for name in sorted(sheet_names):
        records[name] = []
        headers = HEADERS[name].split()
        allowed = set(headers) - generated.get(name, set())
        sheet = workbook[name]
        for index, raw in enumerate(sequence(rows[name], f"rows.{name}")):
            label = f"rows.{name}[{index}]"
            record = mapping(raw, label)
            check_keys(record, set(), allowed, label)
            clean: dict[str, object] = {}
            for key, value in record.items():
                if value is None:
                    continue
                if isinstance(value, str):
                    clean[key] = text(value, f"{label}.{key}")
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    # Most coordinates may be negative; check finiteness without imposing sign.
                    if not -1e15 <= value <= 1e15:
                        raise InputError(f"{label}.{key} is outside the supported numeric range")
                    clean[key] = value
                else:
                    raise InputError(f"{label}.{key} must be text, a number, or null")
            records[name].append(clean)
            sheet.append([clean.get(key) for key in headers])
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = "s"

    alternatives = records["Alternatives"]
    recommended: dict[str, str] = {}
    pairs: set[tuple[str, str]] = set()
    for i, record in enumerate(alternatives):
        label = f"rows.Alternatives[{i}]"
        item = text(record.get("item_id"), f"{label}.item_id")
        typ = text(record.get("type"), f"{label}.type")
        if item not in {f"C{n:02}" for n in range(1, 8)} or typ not in (
            {"RMC", "EMT", "TRAY-EN", "TRAY-LD"} if item == "C05" else {"CEDB", "UEDB", "DBC", "HDD", "OH"}
        ):
            raise InputError(f"{label} has an unsupported item or type")
        if (item, typ) in pairs:
            raise InputError(f"{label} duplicates an alternative")
        pairs.add((item, typ))
        if record.get("admissible") not in {"Y", "N"} or record.get("recommended") not in {"Y", "N"}:
            raise InputError(f"{label} requires Y or N for admissible and recommended")
        text(record.get("governing_clause"), f"{label}.governing_clause")
        number(record.get("length_ft"), f"{label}.length_ft")
        if record["recommended"] == "Y":
            if item in recommended or record["admissible"] != "Y":
                raise InputError(f"{label} must be the unique admissible recommendation for its item")
            recommended[item] = typ
    if set(recommended) != {f"C{n:02}" for n in range(1, 8)}:
        raise InputError("exactly one admissible recommendation is required for each of C01 through C07")
    rates: dict[str, tuple[int, float]] = {}
    for i, record in enumerate(records["LaborRates"]):
        label = f"rows.LaborRates[{i}]"
        name = text(record["class"], f"{label}.class") if "class" in record else None
        if name is not None and name in rates:
            raise InputError(f"{label}.class duplicates another labor rate")
        base = number(record.get("base_usd"), f"{label}.base_usd", allow_zero=True)
        fringe = number(record.get("fringe_usd"), f"{label}.fringe_usd", allow_zero=True)
        burden = number(record.get("burden_pct"), f"{label}.burden_pct", allow_zero=True)
        loaded = base * (1 + burden) + fringe
        if not math.isfinite(loaded):
            raise InputError(f"{label} loaded rate exceeds the supported numeric range")
        if name is not None:
            rates[name] = (i + 2, loaded)
        workbook["LaborRates"].cell(i + 2, 7, f"=D{i+2}*(1+F{i+2})+E{i+2}")

    allocations: dict[int, tuple[str, float]] = {}
    for index, raw in enumerate(sequence(data.get("labor_allocations", []), "labor_allocations")):
        label = f"labor_allocations[{index}]"
        allocation = mapping(raw, label)
        check_keys(allocation, {"takeoff_row", "crew"}, {"takeoff_row", "crew"}, label)
        row = number(allocation["takeoff_row"], f"{label}.takeoff_row")
        if not row.is_integer() or not 2 <= row <= len(records["Takeoff"]) + 1 or int(row) in allocations:
            raise InputError(f"{label}.takeoff_row must uniquely identify an existing Takeoff worksheet row")
        crew = sequence(allocation["crew"], f"{label}.crew")
        if not crew:
            raise InputError(f"{label}.crew must not be empty")
        shares = []
        terms = []
        weighted_rate = 0.0
        seen_classes: set[str] = set()
        for raw_member in crew:
            member = mapping(raw_member, f"{label}.crew member")
            check_keys(member, {"class", "share"}, {"class", "share"}, f"{label}.crew member")
            name = text(member["class"], f"{label}.crew class")
            if name not in rates or name in seen_classes:
                raise InputError(f"{label}.crew class must uniquely match a LaborRates class")
            seen_classes.add(name)
            share = number(member["share"], f"{label}.crew share")
            shares.append(share)
            rate_row, rate = rates[name]
            weighted_rate += share * rate
            terms.append(f"{share!r}*LaborRates!$G${rate_row}")
        if not math.isclose(math.fsum(shares), 1.0, rel_tol=0, abs_tol=1e-9):
            raise InputError(f"{label}.crew shares must total 1")
        if not math.isfinite(weighted_rate):
            raise InputError(f"{label} weighted rate exceeds the supported numeric range")
        allocations[int(row)] = (f"=F{int(row)}*(" + "+".join(terms) + ")", weighted_rate)

    takeoff_pairs: set[tuple[str, str]] = set()
    recommended_direct = 0.0
    for i, record in enumerate(records["Takeoff"]):
        label = f"rows.Takeoff[{i}]"
        pair = (text(record.get("item_id"), f"{label}.item_id"), text(record.get("type"), f"{label}.type"))
        if pair not in pairs:
            raise InputError(f"{label} must reference a supplied alternative")
        takeoff_pairs.add(pair)
        text(record.get("code"), f"{label}.code")
        text(record.get("unit"), f"{label}.unit")
        for key in ("quantity", "labor_mh", "equipment_usd", "material_usd", "subcontract_usd"):
            number(record.get(key), f"{label}.{key}", allow_zero=True)
        if i + 2 in allocations:
            if "labor_usd" in record:
                raise InputError(f"{label}.labor_usd must be omitted when labor allocation is supplied")
            formula, rate = allocations[i + 2]
            workbook["Takeoff"].cell(i + 2, 7, formula)
            labor = float(record["labor_mh"]) * rate
        else:
            labor = number(record.get("labor_usd"), f"{label}.labor_usd", allow_zero=True)
        if recommended.get(pair[0]) == pair[1]:
            recommended_direct += labor + sum(float(record[key]) for key in
                                              ("equipment_usd", "material_usd", "subcontract_usd"))
    if takeoff_pairs != pairs:
        raise InputError("each alternative must have at least one takeoff line")
    if recommended_direct <= 0:
        raise InputError("the sum of recommended direct costs must be positive")
    seen_items: set[str] = set()
    for i, record in enumerate(records["Items"]):
        label = f"rows.Items[{i}]"
        item = text(record.get("item_id"), f"{label}.item_id")
        if item in seen_items or item not in recommended or record.get("recommended_type") != recommended[item]:
            raise InputError(f"{label} must uniquely match its recommended alternative")
        seen_items.add(item)
    markups = workbook["Markups"]
    names = ["jooh_pct", "hooh_pct", "profit_pct", "bond_rate_pct", "escalation_factor",
             "contingency_pct", "sioh_pct", "area_cost_factor_applied", "wage_determination",
             "bond_duration_months", "bond_basis_usd"]
    for name in names:
        markups.append([name, markup_values.get(name)])
        if name == "wage_determination":
            markups.cell(markups.max_row, 2).data_type = "s"
    markups["B11"] = duration
    last_alt = len(alternatives) + 1
    last_takeoff = max(len(records["Takeoff"]) + 1, 2)
    markups["B12"] = "+".join(
        [f'=SUMIF(Alternatives!$V$2:$V${last_alt},"Y",Alternatives!${col}$2:${col}${last_alt})'
         if col == "K" else
         f'SUMIF(Alternatives!$V$2:$V${last_alt},"Y",Alternatives!${col}$2:${col}${last_alt})'
         for col in "KLMN"])
    markups["B5"] = (
        "=(MIN(B12,100000)*0.025+MIN(MAX(B12-100000,0),300000)*0.015"
        "+MIN(MAX(B12-400000,0),1600000)*0.01+MIN(MAX(B12-2000000,0),500000)*0.0075"
        "+MAX(B12-2500000,0)*0.0065)*(1+0.01*MAX(B11-12,0))/B12"
    )
    sheet = workbook["Alternatives"]
    for row in range(2, last_alt + 1):
        for col in range(6, 11):
            takeoff_col = chr(ord("F") + col - 6)
            sheet.cell(row, col, f'=SUMIFS(Takeoff!${takeoff_col}$2:${takeoff_col}${last_takeoff},'
                       f'Takeoff!$A$2:$A${last_takeoff},A{row},Takeoff!$B$2:$B${last_takeoff},B{row})')
        formulas = [
            f"=SUM(G{row}:J{row})", f"=K{row}*Markups!$B$2", f"=(K{row}+L{row})*Markups!$B$3",
            f"=SUM(K{row}:M{row})*Markups!$B$4", f"=SUM(K{row}:N{row})*Markups!$B$5",
            f"=SUM(K{row}:O{row})*(Markups!$B$6-1)", f"=SUM(K{row}:P{row})",
            f"=Q{row}*Markups!$B$7", f"=(Q{row}+R{row})*Markups!$B$8",
            f"=SUM(Q{row}:S{row})", f"=T{row}/E{row}",
        ]
        for col, formula in enumerate(formulas, start=11):
            sheet.cell(row, col, formula)
    for i, _record in enumerate(records["Items"], start=2):
        for col, source in ((9, "T"), (10, "U")):
            workbook["Items"].cell(i, col, f'=SUMIFS(Alternatives!${source}$2:${source}${last_alt},'
                                    f'Alternatives!$A$2:$A${last_alt},A{i},'
                                    f'Alternatives!$V$2:$V${last_alt},"Y")')
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
