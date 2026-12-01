"""Check selected completeness signals in the issued MV conveyance workbook."""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
from typing import Any

from openpyxl import load_workbook

from engineering.common.validation import InputError, check_keys, mapping, text
from engineering.electrical.cable_design.conveyance_workbook import HEADERS


def review_conveyance_coverage(data: object, workbook_bytes: bytes) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"workbook_path", "evidence"}
    check_keys(data, keys, keys, "input")
    path = text(data["workbook_path"], "workbook_path")
    evidence = text(data["evidence"], "evidence")
    workbook = load_workbook(BytesIO(workbook_bytes), read_only=True, data_only=False)
    records: dict[str, list[dict[str, Any]]] = {}
    try:
        for sheet_name, headers_string in HEADERS.items():
            headers = headers_string.split()
            if sheet_name not in workbook:
                raise InputError(f"workbook is missing sheet {sheet_name}")
            sheet = workbook[sheet_name]
            if sheet.max_row is None or sheet.max_row > 200000:
                raise InputError(f"{sheet_name} has unsupported row dimensions")
            rows = sheet.iter_rows(min_row=1, max_col=len(headers), values_only=True)
            if list(next(rows, ())) != headers:
                raise InputError(f"{sheet_name} has unexpected headers")
            records[sheet_name] = [
                dict(zip(headers, values)) for values in rows if any(value is not None for value in values)
            ]
    finally:
        workbook.close()

    issues: list[str] = []
    item_ids = [f"C{n:02}" for n in range(1, 8)]
    required_types = {item: ({"RMC", "EMT", "TRAY-EN", "TRAY-LD"} if item == "C05"
                             else {"CEDB", "UEDB", "DBC", "HDD", "OH"}) for item in item_ids}

    def present(value: object) -> bool:
        return value is not None and (not isinstance(value, str) or bool(value.strip()))

    for name in ("Items", "Segments", "Structures", "Pulls", "Alternatives", "Takeoff"):
        for row in records[name]:
            if row["item_id"] not in item_ids:
                issues.append(f"{name}: unknown or missing item_id {row['item_id']!r}")

    item_counts = Counter(row["item_id"] for row in records["Items"])
    alternatives = defaultdict(list)
    for row in records["Alternatives"]:
        alternatives[(row["item_id"], row["type"])].append(row)
    takeoffs = Counter((row["item_id"], row["type"]) for row in records["Takeoff"])
    register = records["Register"]
    for item in item_ids:
        if item_counts[item] != 1:
            issues.append(f"{item}: expected one Items row, found {item_counts[item]}")
        else:
            row = next(row for row in records["Items"] if row["item_id"] == item)
            if not all(present(row[key]) for key in ("design_current_a", "ampacity_per_set_a",
                                                      "route_length_ft", "total_project_cost_usd", "cost_per_lf_usd")):
                issues.append(f"{item}: Items row missing design current, ampacity, length or cost")
            if not present(row["cable_size"]) and not present(row["overhead_conductor"]):
                issues.append(f"{item}: Items row missing cable and overhead conductor sizes")
            if present(row["cable_size"]) and not present(row["sets"]):
                issues.append(f"{item}: Items row missing cable set count")
        segment_rows = [row for row in records["Segments"] if row["item_id"] == item]
        if not segment_rows:
            issues.append(f"{item}: no recommended route segments")
        for row in segment_rows:
            if not all(present(row[key]) for key in ("seg_no", "method", "route")):
                issues.append(f"{item}: segment missing number, method or route")
        pull_rows = [row for row in records["Pulls"] if row["item_id"] == item]
        if not pull_rows:
            issues.append(f"{item}: no cable pulls")
        known_structures = {row["structure_id"] for row in records["Structures"] if row["item_id"] == item
                            and present(row["structure_id"])}
        seen_pulls: set[object] = set()
        for row in pull_rows:
            ident = row["pull_id"]
            if not present(ident) or ident in seen_pulls:
                issues.append(f"{item}: missing or duplicate pull_id {ident!r}")
            seen_pulls.add(ident)
            for key in ("from_id", "to_id"):
                if row[key] not in known_structures | {"START", "END"}:
                    issues.append(f"{item}: pull {ident!r} has unknown {key} {row[key]!r}")
            if not all(present(row[key]) for key in ("length_ft", "max_tension_lb", "max_sidewall_lb_per_ft",
                                                      "jam_ratio", "fill_pct")):
                issues.append(f"{item}: pull {ident!r} is missing calculation results")
        if segment_rows and pull_rows and all(row["method"] != "OH" for row in segment_rows):
            neighbors: dict[object, set[object]] = defaultdict(set)
            for row in pull_rows:
                left, right = row["from_id"], row["to_id"]
                if left in known_structures | {"START", "END"} and right in known_structures | {"START", "END"}:
                    neighbors[left].add(right)
                    neighbors[right].add(left)
            reached: set[object] = set()
            pending: list[object] = ["START"]
            while pending:
                node = pending.pop()
                if node not in reached:
                    reached.add(node)
                    pending.extend(neighbors[node] - reached)
            required_nodes = {row["structure_id"] for row in records["Structures"] if row["item_id"] == item
                              and row["kind"] in {"MH", "PULLBOX"} and present(row["structure_id"])}
            if "END" not in reached or not required_nodes <= reached:
                issues.append(f"{item}: pulls do not connect START, END and all listed manholes/pull boxes")
            if any(len(neighbors[node]) != (1 if node in {"START", "END"} else 2) for node in reached):
                issues.append(f"{item}: non-overhead pull connections do not form a simple chain")
        recommendations = []
        for typ in sorted(required_types[item]):
            rows = alternatives.get((item, typ), [])
            if len(rows) != 1:
                issues.append(f"{item}: expected one {typ} alternative, found {len(rows)}")
                continue
            row = rows[0]
            if row["admissible"] not in {"Y", "N"} or not present(row["governing_clause"]):
                issues.append(f"{item}/{typ}: missing admissibility or governing clause")
            if not all(present(row[key]) for key in HEADERS["Alternatives"].split()[4:21]):
                issues.append(f"{item}/{typ}: missing length, hours or cost inputs/results")
            if row["recommended"] == "Y":
                recommendations.append(typ)
                if row["admissible"] != "Y":
                    issues.append(f"{item}/{typ}: recommended alternative is not admissible")
            elif row["recommended"] != "N":
                issues.append(f"{item}/{typ}: recommended must be Y or N")
            if not takeoffs[(item, typ)]:
                issues.append(f"{item}/{typ}: no takeoff lines")
            else:
                for takeoff in records["Takeoff"]:
                    if (takeoff["item_id"], takeoff["type"]) == (item, typ) and not all(
                        present(takeoff[key]) for key in HEADERS["Takeoff"].split()[2:]
                    ):
                        issues.append(f"{item}/{typ}: takeoff row missing code, quantity, unit, hours or cost")
        if len(recommendations) != 1:
            issues.append(f"{item}: expected exactly one recommended alternative")
        elif item_counts[item] == 1:
            item_row = next(row for row in records["Items"] if row["item_id"] == item)
            if item_row["recommended_type"] != recommendations[0]:
                issues.append(f"{item}: Items recommendation differs from Alternatives")
        cited = False
        for row in register:
            applies = row["applies_to"]
            if not isinstance(applies, str):
                continue
            targets = {part.strip().upper() for part in applies.split(",")}
            if (item in targets or "ALL" in targets or "C01-C07" in targets) and all(
                present(row[key]) for key in ("document", "clause", "requirement")
            ):
                cited = True
                break
        if not cited:
            issues.append(f"{item}: no complete Register citation explicitly assigned to this item or ALL")
    for (item, typ) in alternatives:
        if item in required_types and typ not in required_types[item]:
            issues.append(f"{item}: unexpected alternative {typ!r}")
    return {"status": "partial", "comparison": "issues_found" if issues else "selected_coverage_present",
            "source": {"path": path, "sha256": sha256(workbook_bytes).hexdigest()},
            "evidence": evidence, "issues": issues,
            "limitations": "Checks selected row and reference presence only. It cannot determine whether routes, "
            "structures, pulls, sources, quantities, calculations or findings are complete or correct; it does not "
            "evaluate formulas or prove pull ordering matches the physical route. Overhead pull chains are not checked. "
            "This is not engineering approval."}
