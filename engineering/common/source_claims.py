"""Compare caller-transcribed numeric source claims across disciplines."""

from __future__ import annotations

import math
import hashlib
from io import BytesIO
import re
import zipfile
from typing import Any
from xml.etree import ElementTree
import zlib

from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string
from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def _labels_match(actual: object, expected: str) -> bool:
    if actual == expected:
        return True
    if isinstance(actual, str):
        return " ".join(actual.split()) == " ".join(expected.split())
    return False


def workbook_claim_paths(data: object) -> list[str]:
    data = mapping(data, "input")
    entries = sequence(data.get("workbook_claims", []), "workbook_claims")
    if len(entries) > 50:
        raise InputError("workbook_claims must contain at most 50 entries")
    paths = list(dict.fromkeys(
        text(mapping(entry, "workbook claim").get("path"), "workbook claim path") for entry in entries
    ))
    if len(paths) > 10:
        raise InputError("workbook_claims supports at most 10 workbooks")
    return paths


def review_source_claims(data: object, workbook_sources: dict[str, bytes] | None = None) -> dict[str, Any]:
    """Compare provided numeric claims without interpreting their authority."""
    data = mapping(data, "input")
    keys = {"project_id", "required_parameters", "claims"}
    check_keys(data, keys, keys | {"requirements", "workbook_claims", "relative_checks", "sum_checks", "product_checks"}, "input")
    project = text(data["project_id"], "project_id")
    required = [text(value, "required_parameters item")
                for value in sequence(data["required_parameters"], "required_parameters")]
    if not required or len(set(required)) != len(required):
        raise InputError("required_parameters must contain distinct names")
    claims: dict[str, list[dict[str, Any]]] = {name: [] for name in required}
    for index, raw in enumerate(sequence(data["claims"], "claims")):
        label = f"claims[{index}]"
        item = mapping(raw, label)
        fields = {"parameter", "value", "unit", "source_file", "locator", "revision"}
        check_keys(item, fields, fields, label)
        parameter = text(item["parameter"], f"{label}.parameter")
        if parameter not in claims:
            raise InputError(f"{label}.parameter is not listed in required_parameters")
        claims[parameter].append({
            "value": signed_number(item["value"], f"{label}.value"),
            **{key: text(item[key], f"{label}.{key}")
               for key in ("unit", "source_file", "locator", "revision")},
        })
    workbook_paths = workbook_claim_paths(data)
    workbook_results = []
    incomplete_parameters = set()
    sources = workbook_sources if workbook_sources is not None else {}
    selections = []
    for raw in sequence(data.get("workbook_claims", []), "workbook_claims"):
        item = mapping(raw, "workbook claim")
        path = text(item.get("path"), "workbook claim path")
        member = item.get("archive_member")
        if member is not None:
            member = text(member, "workbook claim archive_member")
            if (
                "\\" in member
                or member.startswith("/")
                or any(part in ("", ".", "..") for part in member.split("/"))
                or not member.lower().endswith((".xlsx", ".xlsm"))
            ):
                raise InputError("workbook claim archive_member must be a root-level or clean relative XLSX/XLSM filename")
        if (path, member) not in selections:
            selections.append((path, member))
    if len(selections) > 10:
        raise InputError("workbook_claims supports at most 10 workbooks")
    for path, member in selections:
        if path not in sources or not isinstance(sources[path], bytes):
            raise InputError(f"workbook bytes not supplied: {path}")
        source = sources[path]
        if len(source) > 25_000_000:
            raise InputError(f"{path}: workbook or archive exceeds 25 MB")
        try:
            workbook_source = source
            if member is not None:
                with zipfile.ZipFile(BytesIO(source)) as archive:
                    members = archive.infolist()
                    if (len(members) > 10000 or sum(item.file_size for item in members) > 512 * 1024 * 1024
                            or len({item.filename for item in members}) != len(members)):
                        raise ValueError("archive exceeds limits or contains duplicate members")
                    info = archive.getinfo(member)
                    if info.file_size > 25_000_000:
                        raise ValueError("workbook exceeds 25 MB")
                    workbook_source = archive.read(info)
            with zipfile.ZipFile(BytesIO(workbook_source)) as archive:
                members = archive.infolist()
                if (len(members) > 10000 or sum(item.file_size for item in members) > 512 * 1024 * 1024
                        or len({item.filename for item in members}) != len(members)):
                    raise ValueError("workbook archive exceeds limits or contains duplicate members")
            workbook = load_workbook(BytesIO(workbook_source), read_only=True, data_only=False)
            workbook_vals = load_workbook(BytesIO(workbook_source), read_only=True, data_only=True)
            try:
                for raw in sequence(data["workbook_claims"], "workbook_claims"):
                    item = mapping(raw, "workbook claim")
                    fields = {"parameter", "path", "sheet", "cell", "label_cell", "expected_label", "unit", "revision"}
                    check_keys(item, fields, fields | {"archive_member"}, "workbook claim")
                    item_member = item.get("archive_member")
                    if item_member is not None:
                        item_member = text(item_member, "workbook claim archive_member")
                    if text(item["path"], "workbook claim path") != path or item_member != member:
                        continue
                    parameter = text(item["parameter"], "workbook claim parameter")
                    if parameter not in claims:
                        raise InputError("workbook claim parameter is not listed in required_parameters")
                    sheet = text(item["sheet"], "workbook claim sheet")
                    cell = text(item["cell"], "workbook claim cell")
                    label_cell = text(item["label_cell"], "workbook claim label_cell")
                    expected_label = text(item["expected_label"], "workbook claim expected_label")
                    unit = text(item["unit"], "workbook claim unit")
                    revision = text(item["revision"], "workbook claim revision")
                    for address in (cell, label_cell):
                        match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]*)", address)
                        if not match or column_index_from_string(match[1]) > 256 or int(match[2]) > 10000:
                            raise InputError("workbook claim cells must be A1 addresses within IV10000")
                    record = {
                        "parameter": parameter, "path": path, "sha256": hashlib.sha256(workbook_source).hexdigest(),
                        "sheet": sheet, "cell": cell, "label_cell": label_cell,
                        "expected_label": expected_label, "unit": unit, "revision": revision,
                    }
                    if member is not None:
                        record.update(archive_member=member, archive_sha256=hashlib.sha256(source).hexdigest())
                    if sheet not in workbook.sheetnames:
                        record["status"] = "missing_sheet"
                    else:
                        ws = workbook[sheet]
                        ws_vals = workbook_vals[sheet]
                        label_value = ws[label_cell].value
                        if not _labels_match(label_value, expected_label) and _labels_match(ws_vals[label_cell].value, expected_label):
                            label_value = ws_vals[label_cell].value
                        value_cell = ws[cell]
                        if not _labels_match(label_value, expected_label):
                            record["status"] = "label_mismatch"
                        elif value_cell.data_type == "f":
                            cached_val = ws_vals[cell].value
                            if cached_val is None:
                                record["status"] = "formula_not_evaluated"
                            else:
                                try:
                                    value = signed_number(cached_val, "workbook claim cached value")
                                except InputError:
                                    record["status"] = "formula_not_evaluated"
                                else:
                                    record.update(status="read_unverified", value=value, from_formula_cache=True)
                                    claims[parameter].append({
                                        "value": value, "unit": unit, "source_file": path,
                                        "locator": f"{member}:{sheet}!{cell}" if member else f"{sheet}!{cell}",
                                        "revision": revision,
                                    })
                        else:
                            try:
                                value = signed_number(value_cell.value, "workbook claim value")
                            except InputError:
                                record["status"] = "missing_or_nonnumeric_value"
                            else:
                                record.update(status="read_unverified", value=value)
                                claims[parameter].append({
                                    "value": value, "unit": unit, "source_file": path,
                                    "locator": f"{member}:{sheet}!{cell}" if member else f"{sheet}!{cell}",
                                    "revision": revision,
                                })
                    if record["status"] != "read_unverified":
                        incomplete_parameters.add(parameter)
                    workbook_results.append(record)
            finally:
                workbook.close()
                workbook_vals.close()
        except InputError:
            raise
        except (ValueError, KeyError, OSError, EOFError, RuntimeError, NotImplementedError,
                zipfile.BadZipFile, ElementTree.ParseError, zlib.error) as exc:
            raise InputError(f"{path}: invalid XLSX workbook: {exc}") from exc
    requirements: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(sequence(data.get("requirements", []), "requirements")):
        label = f"requirements[{index}]"
        item = mapping(raw, label)
        fields = {"parameter", "value", "unit", "source_file", "locator", "revision"}
        check_keys(item, fields, fields | {"tolerance", "operator"}, label)
        parameter = text(item["parameter"], f"{label}.parameter")
        if parameter not in claims:
            raise InputError(f"{label}.parameter is not listed in required_parameters")
        if parameter in requirements:
            raise InputError(f"{label}.parameter duplicates another requirement")
        tolerance = item.get("tolerance", 0)
        if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
            raise InputError(f"{label}.tolerance must be a finite nonnegative number")
        try:
            valid_tolerance = math.isfinite(tolerance) and tolerance >= 0
        except OverflowError:
            valid_tolerance = False
        if not valid_tolerance:
            raise InputError(f"{label}.tolerance must be a finite nonnegative number")
        operator = text(item.get("operator", "equals"), f"{label}.operator")
        if operator not in ("equals", "at_most", "at_least"):
            raise InputError(f"{label}.operator must be equals, at_most or at_least")
        requirements[parameter] = {
            "value": signed_number(item["value"], f"{label}.value"),
            "unit": text(item["unit"], f"{label}.unit"),
            "tolerance": float(tolerance),
            "operator": operator,
            "source_file": text(item["source_file"], f"{label}.source_file"),
            "locator": text(item["locator"], f"{label}.locator"),
            "revision": text(item["revision"], f"{label}.revision"),
        }
    results = []
    for parameter, entries in claims.items():
        if not entries:
            status = "missing"
        elif len({entry["unit"] for entry in entries}) != 1:
            status = "incomparable_units"
        elif len({entry["value"] for entry in entries}) > 1:
            status = "different_values"
        elif len(entries) == 1:
            status = "single_source_unverified"
        else:
            status = "agree_unverified"
        result: dict[str, Any] = {"parameter": parameter, "comparison": status, "claims": entries}
        requirement = requirements.get(parameter)
        if requirement is not None:
            comparisons = []
            for claim in entries:
                if claim["unit"] != requirement["unit"]:
                    comparison = "incomparable_units"
                    difference = None
                else:
                    difference = claim["value"] - requirement["value"]
                    if not math.isfinite(difference):
                        raise InputError("claim difference is outside the supported numeric range")
                    if requirement["operator"] == "equals":
                        within_limit = abs(difference) <= requirement["tolerance"]
                    elif requirement["operator"] == "at_most":
                        within_limit = difference <= requirement["tolerance"]
                    else:
                        within_limit = difference >= -requirement["tolerance"]
                    comparison = "within_tolerance_unverified" if within_limit else "differs_from_requirement"
                comparisons.append({
                    "claim": claim,
                    "comparison": comparison,
                    "difference": difference,
                })
            statuses = [item["comparison"] for item in comparisons]
            requirement_status = (
                "mismatch" if "differs_from_requirement" in statuses else
                "incomplete" if parameter in incomplete_parameters else
                "missing_claims" if not comparisons else
                "incomparable_units" if "incomparable_units" in statuses else
                "matches_unverified"
            )
            result["requirement_check"] = {
                "requirement": requirement,
                "status": requirement_status,
                "claims": comparisons,
            }
        results.append(result)
    requirement_checks = [item["requirement_check"] for item in results if "requirement_check" in item]
    result = {
        "status": "partial", "project_id": project, "parameters": results,
        "requirement_summary": {
            "requirements_checked": len(requirement_checks),
            "mismatches": sum(item["status"] == "mismatch" for item in requirement_checks),
            "incomparable_units": sum(item["status"] == "incomparable_units" for item in requirement_checks),
            "missing_claims": sum(item["status"] == "missing_claims" for item in requirement_checks),
            "incomplete": sum(item["status"] == "incomplete" for item in requirement_checks),
        },
        "limitations": (
            "Compares caller-transcribed claims and explicitly selected numeric workbook cells; it does not read "
            "or authenticate cited requirement documents, interpret sources, calculate formulas, "
            "convert units, verify revisions, determine whether differences are genuine conflicts, choose "
            "the governing source, or verify engineering applicability. Requirement comparisons use only "
            "caller-supplied values, matching unit labels, and optional absolute tolerances."
        ),
    }
    if workbook_paths:
        result["workbook_claims"] = workbook_results
    if "relative_checks" in data:
        relative_checks = sequence(data["relative_checks"], "relative_checks")
        if not 1 <= len(relative_checks) <= 50:
            raise InputError("relative_checks must contain 1 to 50 entries")
        checks = []
        seen_names = set()
        for raw in relative_checks:
            item = mapping(raw, "relative check")
            fields = {"name", "coarse_parameter", "fine_parameter", "reference", "relative_limit", "evidence"}
            check_keys(item, fields, fields, "relative check")
            name = text(item["name"], "relative check name")
            coarse = text(item["coarse_parameter"], "relative check coarse_parameter")
            fine = text(item["fine_parameter"], "relative check fine_parameter")
            reference = text(item["reference"], "relative check reference")
            if name in seen_names:
                raise InputError("relative check names must be distinct")
            seen_names.add(name)
            if coarse == fine or coarse not in claims or fine not in claims:
                raise InputError("relative check parameters must identify two distinct required parameters")
            if reference not in ("coarse", "fine"):
                raise InputError("relative check reference must be coarse or fine")
            limit = number(item["relative_limit"], "relative check relative_limit", allow_zero=True)
            check = {
                "name": name, "coarse_parameter": coarse, "fine_parameter": fine, "reference": reference,
                "relative_limit": limit, "evidence": text(item["evidence"], "relative check evidence"),
                "coarse_claim": None, "fine_claim": None, "relative_change": None,
                "comparison": "inconclusive",
            }
            if (coarse in incomplete_parameters or fine in incomplete_parameters
                    or len(claims[coarse]) != 1 or len(claims[fine]) != 1):
                check["reason"] = "Each parameter requires exactly one complete claim."
            else:
                first, second = claims[coarse][0], claims[fine][0]
                check["coarse_claim"], check["fine_claim"] = first, second
                if first["unit"] != second["unit"]:
                    check["reason"] = "Claim units differ."
                else:
                    denominator = abs(first["value"] if reference == "coarse" else second["value"])
                    change = abs(second["value"] - first["value"]) / denominator if denominator else None
                    if change is None or not math.isfinite(change):
                        check["reason"] = "Reference is zero or relative change is not finite."
                    else:
                        check["relative_change"] = change
                        if first["value"] == second["value"]:
                            check["reason"] = (
                                "Values are identical; confirm each comes from its own analysis run "
                                "rather than a copied or placeholder value."
                            )
                        else:
                            check["comparison"] = ("within_supplied_limit_unverified" if change <= limit
                                                   else "exceeds_supplied_limit")
            checks.append(check)
        result["relative_checks"] = checks
        result["limitations"] += (
            " Relative checks compare only the explicitly selected claims; model equivalence, "
            "mesh ordering, source meaning and applicability remain unverified."
        )
    if "sum_checks" in data:
        sum_checks = sequence(data["sum_checks"], "sum_checks")
        if not 1 <= len(sum_checks) <= 50:
            raise InputError("sum_checks must contain 1 to 50 entries")
        checks = []
        seen_names = set()
        for raw in sum_checks:
            item = mapping(raw, "sum check")
            fields = {"name", "components", "total", "tolerance", "evidence"}
            check_keys(item, fields, fields, "sum check")
            name = text(item["name"], "sum check name")
            components = [text(value, "sum check component")
                          for value in sequence(item["components"], "sum check components")]
            total = text(item["total"], "sum check total")
            if name in seen_names:
                raise InputError("sum check names must be distinct")
            seen_names.add(name)
            parameters = [*components, total]
            if (not 1 <= len(components) <= 50 or len(set(parameters)) != len(parameters)
                    or any(parameter not in claims for parameter in parameters)):
                raise InputError("sum check must identify distinct required parameters for its components and total")
            tolerance = number(item["tolerance"], "sum check tolerance", allow_zero=True)
            check = {
                "name": name, "components": components, "total": total, "tolerance": tolerance,
                "evidence": text(item["evidence"], "sum check evidence"),
                "component_claims": [], "total_claim": None, "sum": None, "difference": None,
                "comparison": "inconclusive",
            }
            if any(parameter in incomplete_parameters or len(claims[parameter]) != 1 for parameter in parameters):
                check["reason"] = "Each parameter requires exactly one complete claim."
            else:
                selected = [claims[parameter][0] for parameter in parameters]
                check["component_claims"], check["total_claim"] = selected[:-1], selected[-1]
                if len({claim["unit"] for claim in selected}) != 1:
                    check["reason"] = "Claim units differ."
                else:
                    try:
                        component_sum = math.fsum(claim["value"] for claim in selected[:-1])
                        difference = selected[-1]["value"] - component_sum
                    except OverflowError:
                        component_sum, difference = math.inf, math.inf
                    if not math.isfinite(component_sum) or not math.isfinite(difference):
                        check["reason"] = "Sum or difference is not finite."
                    else:
                        check["sum"], check["difference"] = component_sum, difference
                        check["comparison"] = ("within_tolerance_unverified" if abs(difference) <= tolerance
                                               else "differs_from_sum")
            checks.append(check)
        result["sum_checks"] = checks
        result["limitations"] += (
            " Sum checks use only selected claims; their completeness, grouping, units, meaning, "
            "and engineering applicability remain unverified."
        )
    if "product_checks" in data:
        product_checks = sequence(data["product_checks"], "product_checks")
        if not 1 <= len(product_checks) <= 50:
            raise InputError("product_checks must contain 1 to 50 entries")
        checks = []
        seen_names = set()
        for raw in product_checks:
            item = mapping(raw, "product check")
            fields = {"name", "factors", "coefficient", "result_parameter", "result_unit",
                      "operator", "tolerance", "evidence"}
            check_keys(item, fields, fields, "product check")
            name = text(item["name"], "product check name")
            if name in seen_names:
                raise InputError("product check names must be distinct")
            seen_names.add(name)
            factors = []
            for raw_factor in sequence(item["factors"], "product check factors"):
                factor = mapping(raw_factor, "product check factor")
                check_keys(factor, {"parameter", "unit"}, {"parameter", "unit"}, "product check factor")
                factors.append({
                    "parameter": text(factor["parameter"], "product check factor parameter"),
                    "unit": text(factor["unit"], "product check factor unit"),
                })
            target = text(item["result_parameter"], "product check result_parameter")
            target_unit = text(item["result_unit"], "product check result_unit")
            parameters = [factor["parameter"] for factor in factors] + [target]
            if (not 1 <= len(factors) <= 10 or len(set(parameters)) != len(parameters)
                    or any(parameter not in claims for parameter in parameters)):
                raise InputError("product check must identify distinct required parameters for its factors and result")
            coefficient = signed_number(item["coefficient"], "product check coefficient")
            tolerance = number(item["tolerance"], "product check tolerance", allow_zero=True)
            operator = text(item["operator"], "product check operator")
            if operator not in ("equals", "at_least"):
                raise InputError("product check operator must be equals or at_least")
            check = {
                "name": name, "factors": factors, "coefficient": coefficient,
                "result_parameter": target, "result_unit": target_unit, "operator": operator,
                "tolerance": tolerance, "evidence": text(item["evidence"], "product check evidence"),
                "factor_claims": [], "result_claim": None, "product": None, "difference": None,
                "comparison": "inconclusive",
            }
            if any(parameter in incomplete_parameters or len(claims[parameter]) != 1 for parameter in parameters):
                check["reason"] = "Each parameter requires exactly one complete claim."
            else:
                selected = [claims[parameter][0] for parameter in parameters]
                check["factor_claims"], check["result_claim"] = selected[:-1], selected[-1]
                expected_units = [factor["unit"] for factor in factors] + [target_unit]
                if any(claim["unit"] != unit for claim, unit in zip(selected, expected_units)):
                    check["reason"] = "Claim units differ from supplied units."
                else:
                    product = coefficient
                    for claim in selected[:-1]:
                        product *= claim["value"]
                    difference = selected[-1]["value"] - product
                    if not math.isfinite(product) or not math.isfinite(difference):
                        check["reason"] = "Product or difference is not finite."
                    else:
                        check["product"], check["difference"] = product, difference
                        matches = abs(difference) <= tolerance if operator == "equals" else difference >= -tolerance
                        check["comparison"] = ("within_tolerance_unverified" if matches else
                                               "differs_from_product" if operator == "equals" else "below_product")
            checks.append(check)
        result["product_checks"] = checks
        result["limitations"] += (
            " Product checks use caller-supplied factors, units, coefficients and relationships; "
            "dimensional correctness and source applicability are not verified."
        )
    return result
