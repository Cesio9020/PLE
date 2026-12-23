"""Review a declared design-verification ledger without inferring engineering facts."""

from __future__ import annotations

import hashlib
import re

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, signed_number, text


def design_workflow_paths(data: object) -> list[str]:
    data = mapping(data, "input")
    sources = sequence(data.get("sources"), "sources")
    if not 1 <= len(sources) <= 50:
        raise InputError("sources must contain 1 to 50 entries")
    return sorted({text(mapping(source, "source").get("path"), "source.path") for source in sources})


def review_design_workflow(data: object, files: dict[str, bytes]) -> dict:
    data = mapping(data, "input")
    fields = {"evidence", "sources", "requirements", "candidates"}
    check_keys(data, fields, fields, "input")
    evidence = text(data["evidence"], "evidence")
    design_workflow_paths(data)
    if any(not isinstance(content, bytes) for content in files.values()):
        raise InputError("evidence files must contain bytes")
    if any(len(content) > 16 * 1024 * 1024 for content in files.values()) or sum(
        len(content) for content in files.values()
    ) > 64 * 1024 * 1024:
        raise InputError("evidence exceeds 16 MiB per file or 64 MiB total")
    sources = {}
    for raw in sequence(data["sources"], "sources"):
        row = mapping(raw, "source")
        fields = {"id", "path", "sha256", "role", "locator"}
        check_keys(row, fields, fields, "source")
        ident = text(row["id"], "source.id")
        path = text(row["path"], "source.path")
        digest = text(row["sha256"], "source.sha256")
        role = text(row["role"], "source.role")
        if ident in sources or role not in {"criteria", "analysis", "deliverable"}:
            raise InputError("source IDs must be unique and roles criteria/analysis/deliverable")
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise InputError("source.sha256 must be 64 lowercase hexadecimal characters")
        if path not in files:
            raise InputError(f"missing evidence file: {path}")
        actual = hashlib.sha256(files[path]).hexdigest()
        sources[ident] = {
            "id": ident, "path": path, "role": role, "locator": text(row["locator"], "source.locator"),
            "expected_sha256": digest, "actual_sha256": actual,
            "comparison": "matches" if actual == digest else "mismatch",
        }

    def references(value: object, label: str, role: str | None = None) -> list[str]:
        values = [text(item, label) for item in sequence(value, label)]
        if not values or len(values) != len(set(values)):
            raise InputError(f"{label} must be nonempty and unique")
        for ident in values:
            if ident not in sources or (role is not None and sources[ident]["role"] != role):
                raise InputError(f"{label} has an unknown source or incorrect role: {ident}")
        return values

    requirements = {}
    raw_requirements = sequence(data["requirements"], "requirements")
    if not 1 <= len(raw_requirements) <= 100:
        raise InputError("requirements must contain 1 to 100 entries")
    for raw in raw_requirements:
        row = mapping(raw, "requirement")
        fields = {"id", "description", "hard", "cases", "operator", "limit", "unit", "source_ids"}
        check_keys(row, fields, fields, "requirement")
        ident = text(row["id"], "requirement.id")
        cases = [text(case, "requirement.case") for case in sequence(row["cases"], "requirement.cases")]
        operator = text(row["operator"], "requirement.operator")
        unit = text(row["unit"], "requirement.unit")
        if ident in requirements or not isinstance(row["hard"], bool):
            raise InputError("requirement IDs must be unique and hard must be boolean")
        if not cases or len(cases) != len(set(cases)):
            raise InputError("requirement.cases must be nonempty and unique")
        if operator == "is_true":
            if row["limit"] is not True or unit != "boolean":
                raise InputError("is_true requires limit true and unit boolean")
            limit = True
        elif operator in {"le", "ge", "eq"}:
            limit = signed_number(row["limit"], "requirement.limit")
        else:
            raise InputError("requirement.operator must be le/ge/eq/is_true")
        requirements[ident] = {
            "id": ident, "description": text(row["description"], "requirement.description"),
            "hard": row["hard"], "cases": cases, "operator": operator, "limit": limit, "unit": unit,
            "source_ids": references(row["source_ids"], "requirement.source_ids", "criteria"),
        }
    expected = sum(len(row["cases"]) for row in requirements.values())
    if not 1 <= len(requirements) <= 100 or expected > 1000 or not any(
        row["hard"] for row in requirements.values()
    ):
        raise InputError("declare 1 to 100 requirements, at most 1000 case checks and at least one hard requirement")

    raw_candidates = sequence(data["candidates"], "candidates")
    if not 1 <= len(raw_candidates) <= 20:
        raise InputError("candidates must contain 1 to 20 entries")
    candidates, candidate_ids = [], set()
    for raw in raw_candidates:
        row = mapping(raw, "candidate")
        fields = {"id", "observations", "deliverables"}
        check_keys(row, fields, fields | {"cost"}, "candidate")
        ident = text(row["id"], "candidate.id")
        if ident in candidate_ids:
            raise InputError(f"duplicate candidate: {ident}")
        candidate_ids.add(ident)
        observations = {}
        raw_observations = sequence(row["observations"], "observations")
        if len(raw_observations) > expected:
            raise InputError("observations exceed the declared requirement/case combinations")
        for raw_observation in raw_observations:
            observation = mapping(raw_observation, "observation")
            fields = {"requirement_id", "case", "value", "unit", "verification", "evidence_ids", "evidence"}
            check_keys(observation, fields, fields, "observation")
            requirement_id = text(observation["requirement_id"], "observation.requirement_id")
            case = text(observation["case"], "observation.case")
            if requirement_id not in requirements or case not in requirements[requirement_id]["cases"]:
                raise InputError("observation refers to an undeclared requirement/case")
            key = (requirement_id, case)
            if key in observations:
                raise InputError("duplicate observation for requirement/case")
            requirement = requirements[requirement_id]
            if text(observation["unit"], "observation.unit") != requirement["unit"]:
                raise InputError("observation units must exactly match the requirement; no conversion is inferred")
            verification = text(observation["verification"], "observation.verification")
            if verification not in {"verified", "unverified"}:
                raise InputError("observation.verification must be verified/unverified")
            value = observation["value"]
            if value is None:
                if verification != "unverified":
                    raise InputError("a missing value cannot be verified")
            elif requirement["operator"] == "is_true":
                if not isinstance(value, bool):
                    raise InputError("is_true observation values must be boolean")
            else:
                value = signed_number(value, "observation.value")
            observations[key] = {
                "value": value, "verification": verification,
                "evidence_ids": references(observation["evidence_ids"], "observation.evidence_ids"),
                "evidence": text(observation["evidence"], "observation.evidence"),
            }
        checks = []
        for requirement in requirements.values():
            for case in requirement["cases"]:
                observation = observations.get((requirement["id"], case))
                arithmetic, status, reason = "not_evaluated", "unverified", "missing observation"
                if observation is not None:
                    value = observation["value"]
                    if value is not None:
                        operator, limit = requirement["operator"], requirement["limit"]
                        passed = (value is True if operator == "is_true" else value <= limit if operator == "le"
                                  else value >= limit if operator == "ge" else value == limit)
                        arithmetic = "within_declared_criterion" if passed else "exceeds_or_violates_declared_criterion"
                    refs = requirement["source_ids"] + observation["evidence_ids"]
                    hashes_match = all(sources[ref]["comparison"] == "matches" for ref in refs)
                    if observation["verification"] == "verified" and hashes_match:
                        status = "passed" if arithmetic == "within_declared_criterion" else "failed"
                        reason = "caller-verified observation and matching evidence hashes"
                    else:
                        reason = "unverified observation or mismatched evidence hash"
                checks.append({
                    "requirement_id": requirement["id"], "case": case, "hard": requirement["hard"],
                    "criterion": {key: requirement[key] for key in ("operator", "limit", "unit")},
                    "observation": observation, "arithmetic": arithmetic, "status": status, "reason": reason,
                })
        covered, deliverables, deliverable_ids = set(), [], set()
        raw_deliverables = sequence(row["deliverables"], "deliverables")
        if len(raw_deliverables) > 50:
            raise InputError("deliverables supports at most 50 entries")
        for raw_deliverable in raw_deliverables:
            deliverable = mapping(raw_deliverable, "deliverable")
            fields = {"evidence_id", "requirement_ids", "verification", "evidence"}
            check_keys(deliverable, fields, fields, "deliverable")
            source_id = references([deliverable["evidence_id"]], "deliverable.evidence_id", "deliverable")[0]
            if source_id in deliverable_ids:
                raise InputError("duplicate deliverable evidence ID")
            deliverable_ids.add(source_id)
            req_ids = [text(item, "deliverable.requirement_id") for item in sequence(
                deliverable["requirement_ids"], "deliverable.requirement_ids")]
            if not req_ids or len(req_ids) != len(set(req_ids)) or any(item not in requirements for item in req_ids):
                raise InputError("deliverable.requirement_ids must be known, nonempty and unique")
            verification = text(deliverable["verification"], "deliverable.verification")
            if verification not in {"verified", "unverified"}:
                raise InputError("deliverable.verification must be verified/unverified")
            status = "linked" if verification == "verified" and sources[source_id]["comparison"] == "matches" else "unverified"
            if status == "linked":
                covered.update(req_ids)
            deliverables.append({
                "evidence_id": source_id, "requirement_ids": req_ids, "status": status,
                "evidence": text(deliverable["evidence"], "deliverable.evidence"),
            })
        missing_deliverables = sorted(req["id"] for req in requirements.values() if req["hard"] and req["id"] not in covered)
        hard_checks = [check for check in checks if check["hard"]]
        status = ("not_feasible_within_declared_checks" if any(check["status"] == "failed" for check in hard_checks)
                  else "unverified" if missing_deliverables or any(check["status"] != "passed" for check in hard_checks)
                  or any(deliverable["status"] != "linked" for deliverable in deliverables)
                  else "within_declared_hard_checks")
        cost = None
        if "cost" in row:
            cost_row = mapping(row["cost"], "cost")
            fields = {"value", "unit", "verification", "evidence_ids", "evidence"}
            check_keys(cost_row, fields, fields, "cost")
            refs = references(cost_row["evidence_ids"], "cost.evidence_ids")
            verification = text(cost_row["verification"], "cost.verification")
            if verification not in {"verified", "unverified"}:
                raise InputError("cost.verification must be verified/unverified")
            cost = {
                "value": number(cost_row["value"], "cost.value", allow_zero=True),
                "unit": text(cost_row["unit"], "cost.unit"), "evidence_ids": refs,
                "evidence": text(cost_row["evidence"], "cost.evidence"),
                "status": "verified" if verification == "verified" and all(
                    sources[ref]["comparison"] == "matches" for ref in refs) else "unverified",
            }
        candidates.append({
            "id": ident, "status": status, "checks": checks, "deliverables": deliverables,
            "missing_hard_requirement_deliverables": missing_deliverables, "cost": cost,
        })
    eligible = [candidate for candidate in candidates if candidate["status"] == "within_declared_hard_checks"]
    selection = {"status": "no_eligible_candidates", "candidate_ids": []}
    if eligible:
        if any(candidate["cost"] is None or candidate["cost"]["status"] != "verified" for candidate in eligible):
            selection["status"] = "eligible_candidate_costs_unverified"
        else:
            units = {candidate["cost"]["unit"] for candidate in eligible}
            if len(units) != 1:
                raise InputError("eligible candidate cost units must match; no currency conversion is inferred")
            minimum = min(candidate["cost"]["value"] for candidate in eligible)
            selection = {
                "status": "lowest_supplied_cost_among_eligible_candidates",
                "candidate_ids": [candidate["id"] for candidate in eligible if candidate["cost"]["value"] == minimum],
                "cost": minimum, "unit": units.pop(),
            }
    return {
        "status": "partial", "evidence": evidence, "source_checks": list(sources.values()),
        "requirements": list(requirements.values()), "candidates": candidates, "selection": selection,
        "limitations": "Completeness and feasibility refer only to caller-declared requirements and cases. "
        "Hashes identify bytes, not authoritative revisions or correct source interpretation. Verification "
        "labels, measurement extraction, criteria applicability, model validity and deliverable consistency "
        "must be independently established. Use source-claim and package reviews for actual cell/format checks. "
        "This tool does not calculate a design, generate deliverables, prove global cost optimality or certify compliance.",
    }
