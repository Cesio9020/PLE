"""Check selected completeness signals in a caller-specified conveyance workbook."""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import math
import re
from typing import Any

from openpyxl import load_workbook
from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils import get_column_letter
from shapely.geometry import LineString, Point

from engineering.common.validation import InputError, check_keys, mapping, text
from engineering.electrical.cable_design.conveyance_workbook import HEADERS, parse_requirements


def _route_line(value: object) -> LineString | None:
    if not isinstance(value, str):
        return None
    points = []
    try:
        for pair in value.split(";"):
            coords = pair.split(",")
            if len(coords) != 2:
                return None
            point = tuple(float(part.strip()) for part in coords)
            if not all(math.isfinite(coord) and abs(coord) <= 1e7 for coord in point):
                return None
            points.append(point)
    except ValueError:
        return None
    if not 2 <= len(points) <= 10000 or any(a == b for a, b in zip(points, points[1:])):
        return None
    return LineString(points)


def review_conveyance_coverage(
    data: object, workbook_bytes: bytes, report_bytes: bytes | None = None
) -> dict[str, Any]:
    data = mapping(data, "input")
    keys = {"workbook_path", "evidence", "requirements"}
    check_keys(data, keys, keys | {"report_path", "protection_requirements"}, "input")
    path = text(data["workbook_path"], "workbook_path")
    evidence = text(data["evidence"], "evidence")
    required_types, requirements_evidence = parse_requirements(data["requirements"])
    protection_kinds: set[str] = set()
    protection_systems: set[str] = set()
    protection_evidence = None
    if "protection_requirements" in data:
        raw = mapping(data["protection_requirements"], "protection_requirements")
        fields = {"structure_kinds", "allowed_systems", "evidence"}
        check_keys(raw, fields, fields, "protection_requirements")
        kinds = raw["structure_kinds"]
        systems = raw["allowed_systems"]
        if not isinstance(kinds, list) or not kinds or not isinstance(systems, list) or not systems:
            raise InputError("protection_requirements kinds and systems must be nonempty lists")
        protection_kinds = {text(value, "structure kind") for value in kinds}
        protection_systems = {text(value, "allowed protective system") for value in systems}
        protection_evidence = text(raw["evidence"], "protection_requirements.evidence")
    report_path = text(data["report_path"], "report_path") if "report_path" in data else None
    if report_path is None and report_bytes is not None:
        raise InputError("report_path is required when report bytes are supplied")
    if report_path is not None and not isinstance(report_bytes, bytes):
        raise InputError("report bytes are required when report_path is supplied")
    workbook = load_workbook(BytesIO(workbook_bytes), read_only=True, data_only=False)
    records: dict[str, list[dict[str, Any]]] = {}
    issues: list[str] = []
    formula_cells: list[tuple[str, str]] = []
    markup_values: dict[int, object] = {}
    try:
        for sheet_name, headers_string in HEADERS.items():
            headers = headers_string.split()
            if sheet_name not in workbook:
                raise InputError(f"workbook is missing sheet {sheet_name}")
            sheet = workbook[sheet_name]
            if sheet.max_row is None or sheet.max_row > 200000:
                raise InputError(f"{sheet_name} has unsupported row dimensions")
            rows = sheet.iter_rows(min_row=1, max_col=len(headers))
            if [cell.value for cell in next(rows, ())] != headers:
                raise InputError(f"{sheet_name} has unexpected headers")
            records[sheet_name] = []
            for row_number, cells in enumerate(rows, start=2):
                values = [cell.value for cell in cells]
                if not any(value is not None for value in values):
                    continue
                records[sheet_name].append(dict(zip(headers, values)))
                if sheet_name == "Markups":
                    markup_values[row_number] = values[1]
                columns = range(10, 21) if sheet_name == "Alternatives" else (
                    (6,) if sheet_name == "LaborRates" else ())
                for index in columns:
                    cell = cells[index]
                    location = f"{sheet_name}!{get_column_letter(index + 1)}{row_number}"
                    if cell.data_type != "f":
                        issues.append(f"{location}: required live formula is missing")
                    else:
                        formula_cells.append((location, cell.value))
    finally:
        workbook.close()

    markup_ref = re.compile(r"(?:\bMarkups|'Markups')!\$?B\$?([1-9]\d*)", re.IGNORECASE)
    for location, formula in formula_cells:
        try:
            tokens = [token for token in Tokenizer(formula).items if token.type != "WHITE-SPACE"]
        except TokenizerError as exc:
            issues.append(f"{location}: formula could not be tokenized: {exc}")
            continue
        for index, token in enumerate(tokens):
            if token.type != "OPERAND" or token.subtype != "RANGE":
                continue
            match = markup_ref.fullmatch(token.value)
            if match is None:
                continue
            before = tokens[index - 1].value if index else ""
            after = tokens[index + 1].value if index + 1 < len(tokens) else ""
            if before not in {"*", "/"} and after not in {"*", "/"}:
                continue
            row_number = int(match.group(1))
            value = markup_values.get(row_number)
            if isinstance(value, str) and not value.startswith("="):
                try:
                    float(value)
                except ValueError:
                    issues.append(f"{location}: multiplication or division uses nonnumeric "
                                  f"Markups!B{row_number}; review formula and any conditional branch")

    item_ids = list(required_types)

    def present(value: object) -> bool:
        return value is not None and (not isinstance(value, str) or bool(value.strip()))

    for name in ("Items", "Segments", "Structures", "Pulls", "Alternatives", "Takeoff"):
        for row in records[name]:
            if row["item_id"] not in item_ids:
                issues.append(f"{name}: unknown or missing item_id {row['item_id']!r}")

    for row in records["Structures"]:
        if (protection_evidence and row["kind"] in protection_kinds
                and row["protective_system"] not in protection_systems):
            issues.append(f"{row['item_id']}: structure {row['structure_id']!r} has no declared "
                          "protective system matching the supplied requirements")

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
        route_parts: list[tuple[int, LineString]] = []
        for row in segment_rows:
            if not all(present(row[key]) for key in ("seg_no", "method", "route")):
                issues.append(f"{item}: segment missing number, method or route")
            ident = row["seg_no"]
            if isinstance(ident, bool) or not isinstance(ident, (int, float)) or not math.isfinite(ident) \
                    or ident < 1 or ident != int(ident):
                issues.append(f"{item}: invalid segment number {ident!r}")
                continue
            line = _route_line(row["route"])
            if line is None:
                issues.append(f"{item}: segment {ident} has an invalid or unsupported route")
                continue
            route_parts.append((int(ident), line))
        if len(route_parts) == len(segment_rows) and route_parts:
            route_parts.sort(key=lambda part: part[0])
            if len({ident for ident, _ in route_parts}) != len(route_parts):
                issues.append(f"{item}: duplicate segment numbers prevent a reliable route sequence")
            else:
                for (first, left), (second, right) in zip(route_parts, route_parts[1:]):
                    gap = Point(left.coords[-1]).distance(Point(right.coords[0]))
                    if gap > 0.15:
                        issues.append(f"{item}: segments {first} and {second} have a {gap:.2f} ft endpoint gap")
            for structure in records["Structures"]:
                if structure["item_id"] != item:
                    continue
                x, y = structure["x_ft"], structure["y_ft"]
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                       for v in (x, y)):
                    issues.append(f"{item}: structure {structure['structure_id']!r} missing numeric coordinates")
                    continue
                distance = min(line.distance(Point(x, y)) for _, line in route_parts)
                if distance > 0.15:
                    issues.append(f"{item}: structure {structure['structure_id']!r} is {distance:.2f} ft "
                                  "from the supplied plan route")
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
            connections: set[frozenset[object]] = set()
            pull_nodes: set[object] = set()
            for row in pull_rows:
                left, right = row["from_id"], row["to_id"]
                if left in known_structures | {"START", "END"} and right in known_structures | {"START", "END"}:
                    pull_nodes.update((left, right))
                    if left == right:
                        issues.append(f"{item}: pull {row['pull_id']!r} has the same endpoint at both ends")
                        continue
                    connection = frozenset((left, right))
                    if connection in connections:
                        issues.append(f"{item}: duplicate pull connection between {left!r} and {right!r}")
                    connections.add(connection)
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
            if "END" not in reached or not required_nodes <= reached or not pull_nodes <= reached:
                issues.append(f"{item}: pulls do not connect START, END, all listed manholes/pull boxes "
                              "and all pull endpoints")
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
            else:
                alternative = alternatives[(item, recommendations[0])][0]
                item_length, alt_length = item_row["route_length_ft"], alternative["length_ft"]
                if all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                       for v in (item_length, alt_length)) and abs(item_length - alt_length) > 0.1:
                    issues.append(f"{item}: Items route length {item_length} ft differs from recommended "
                                  f"alternative length {alt_length} ft; reconcile measurement bases")
        cited = False
        for row in register:
            applies = row["applies_to"]
            if not isinstance(applies, str):
                continue
            targets = {part.strip().upper() for part in applies.split(",")}
            if (item.upper() in targets or "ALL" in targets) and all(
                present(row[key]) for key in ("document", "clause", "requirement")
            ):
                cited = True
                break
        if not cited:
            issues.append(f"{item}: no complete Register citation explicitly assigned to this item or ALL")
    for (item, typ) in alternatives:
        if item in required_types and typ not in required_types[item]:
            issues.append(f"{item}: unexpected alternative {typ!r}")
    report_review: dict[str, Any] = {"status": "not_reviewed"}
    if report_path is not None and report_bytes is not None:
        if not report_path.lower().endswith(".md") or len(report_bytes) > 1_000_000:
            raise InputError("report_path must identify a UTF-8 Markdown report no larger than 1 MB")
        try:
            report_text = report_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise InputError("report must be UTF-8 Markdown") from exc
        item_pattern = "|".join(re.escape(item) for item in sorted(item_ids, key=len, reverse=True))
        headings = list(re.finditer(
            rf"(?im)^[ \t]{{0,3}}#{{1,6}}[ \t]+({item_pattern})(?=$|[\s:])[^\n]*$", report_text,
        ))
        canonical = {item.casefold(): item for item in item_ids}
        sections: dict[str, list[str]] = defaultdict(list)
        for index, heading in enumerate(headings):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(report_text)
            sections[canonical[heading.group(1).casefold()]].append(report_text[heading.end():end])
        report_issues = []
        for item in item_ids:
            if item not in sections:
                report_issues.append(f"{item}: no Markdown item heading identified; review report manually")
                continue
            section = "\n".join(sections[item])
            if re.search(r"(?im)^\s*(?:\.\.\.|…|TBD|TODO|TBC)\s*$", section):
                report_issues.append(f"{item}: standalone placeholder found in report")
            for typ in sorted(required_types[item]):
                if not re.search(rf"(?<![A-Za-z0-9-]){re.escape(typ)}(?![A-Za-z0-9-])", section, re.IGNORECASE):
                    report_issues.append(f"{item}: {typ} not identified in its report section")
            if not (re.search(r"\blabou?r\b", section, re.IGNORECASE)
                    and re.search(r"\b(?:hours?|mh)\b", section, re.IGNORECASE)):
                report_issues.append(f"{item}: labor hours not identified in its report section")
            if not re.search(r"\brates?\b", section, re.IGNORECASE):
                report_issues.append(f"{item}: rates not identified in its report section")
            if not re.search(r"\bper\s+(?:linear\s+)?(?:foot|ft|lf)\b|/\s*(?:lf|ft)\b|\bcost_per_lf\b",
                             section, re.IGNORECASE):
                report_issues.append(f"{item}: cost per linear foot not identified in its report section")
        issues.extend(f"report: {issue}" for issue in report_issues)
        report_review = {
            "status": "issues_found" if report_issues else "selected_signals_present_unverified",
            "source": {"path": report_path, "sha256": sha256(report_bytes).hexdigest()},
            "issues": report_issues,
        }
    return {"status": "partial", "comparison": "issues_found" if issues else "selected_coverage_present",
            "source": {"path": path, "sha256": sha256(workbook_bytes).hexdigest()},
            "evidence": evidence, "requirements_evidence": requirements_evidence,
            "protection_review": ("supplied_requirements_unverified" if protection_evidence else "not_evaluated"),
            "protection_evidence": protection_evidence,
            "issues": issues, "report_review": report_review,
            "limitations": "Checks selected row and reference presence only. It cannot determine whether routes, "
            "structures, pulls, sources, quantities, calculations or findings are complete or correct; it does not "
            "evaluate formulas, verify all formula references or prove pull ordering matches the physical route. "
            "The plan-geometry screen uses a 0.15 ft tolerance and does not check risers, bends or route validity. "
            "Protection is checked only when requirements are supplied, and does not check "
            "slope suitability, shielding, soil or groundwater. "
            "Only direct multiplication/division by text-valued Markups cells is screened. Overhead pull chains are not checked. "
            "Optional Markdown report review uses item headings and textual signals, not table parsing; "
            "it can miss or misidentify content and does not verify its arithmetic or correspondence to the workbook. "
            "This is not engineering approval."}
