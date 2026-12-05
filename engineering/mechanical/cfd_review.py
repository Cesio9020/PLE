"""Limited CFD log, configuration, mesh and runtime reviews."""

from __future__ import annotations

from hashlib import sha256
import math
import re
from typing import Any

from engineering.common.validation import InputError, check_keys, mapping, number, sequence, text


_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"


def _decode(source: bytes, label: str) -> str:
    try:
        return source.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{label} must be UTF-8") from exc


def _finite(value: float, label: str) -> float:
    if not math.isfinite(value):
        raise InputError(f"{label} is outside the supported numeric range")
    return value


def analyze_cfd_log(data: object, source: bytes) -> dict[str, Any]:
    """Summarize selected OpenFOAM initial residuals and a supplied period."""
    data = mapping(data, "input")
    required = {"log_path", "fields", "window_start", "time_basis", "diameter_m",
                "frequency_coefficient", "correlation_source"}
    check_keys(data, required, required | {"observed_period_s", "period_source"}, "input")
    path = text(data["log_path"], "log_path")
    time_basis = text(data["time_basis"], "time_basis")
    if time_basis not in {"iteration", "physical_s"}:
        raise InputError("time_basis must be iteration or physical_s")
    window = number(data["window_start"], "window_start", allow_zero=True)
    fields = [text(x, "fields item") for x in sequence(data["fields"], "fields")]
    if not fields or len(fields) > 100 or len(set(fields)) != len(fields):
        raise InputError("fields must contain 1 to 100 distinct field names")
    if ("observed_period_s" in data) != ("period_source" in data):
        raise InputError("observed_period_s and period_source must be supplied together")
    diameter = number(data["diameter_m"], "diameter_m")
    coefficient = number(data["frequency_coefficient"], "frequency_coefficient")
    frequency = _finite(coefficient / math.sqrt(diameter), "expected frequency")
    if frequency <= 0:
        raise InputError("expected frequency is outside the supported numeric range")
    period = _finite(1 / frequency, "expected period")
    observed = None
    if "observed_period_s" in data:
        value = number(data["observed_period_s"], "observed_period_s")
        observed = {"period_s": value, "frequency_hz": _finite(1 / value, "observed frequency"),
                    "period_difference_percent": _finite(100 * (value - period) / period, "period difference"),
                    "source": text(data["period_source"], "period_source")}
    time_pattern = re.compile(rf"^\s*Time\s*=\s*({_NUMBER})\s*$")
    residual_pattern = re.compile(
        rf"^\s*[^:]+:\s*Solving for\s+(\S+),\s*Initial residual\s*=\s*({_NUMBER}),"
        rf"\s*Final residual\s*=\s*({_NUMBER})")
    residual_prefix = re.compile(r"^\s*[^:]+:\s*Solving for\s+(\S+),")
    clock_pattern = re.compile(rf"^\s*ExecutionTime\s*=\s*({_NUMBER})\s*s\s+ClockTime\s*=\s*({_NUMBER})\s*s")
    summaries: dict[str, list[dict[str, float]]] = {field: [] for field in fields}
    current_time = None
    clock = None
    for line in _decode(source, "log").splitlines():
        match = time_pattern.match(line)
        if match:
            current_time = _finite(float(match.group(1)), "log time")
            continue
        if re.match(r"^\s*Time\s*=", line):
            raise InputError("invalid log Time entry")
        match = clock_pattern.match(line)
        if match:
            clock = _finite(float(match.group(2)), "log clock time")
            continue
        prefix = residual_prefix.match(line)
        if prefix and prefix.group(1) in summaries:
            match = residual_pattern.match(line)
            if match is None or current_time is None:
                raise InputError(f"invalid or unlocated residual for {prefix.group(1)}")
            initial = _finite(float(match.group(2)), "initial residual")
            final = _finite(float(match.group(3)), "final residual")
            if initial < 0 or final < 0:
                raise InputError("log residuals must be non-negative")
            if current_time >= window:
                summaries[match.group(1)].append({"time": current_time, "initial": initial, "final": final})
    result = []
    for field, samples in summaries.items():
        if not samples:
            result.append({"field": field, "status": "no_samples_in_window", "sample_count": 0})
        else:
            result.append({"field": field, "status": "observed", "sample_count": len(samples),
                           "initial_min": min(x["initial"] for x in samples),
                           "initial_max": max(x["initial"] for x in samples),
                           "first": samples[0], "last": samples[-1]})
    return {"status": "partial", "log_path": path, "log_sha256": sha256(source).hexdigest(),
            "time_basis": time_basis, "window_start": window, "residuals": result,
            "last_clock_time_s": clock, "diameter_m": diameter,
            "frequency_coefficient": coefficient, "correlation_source": text(data["correlation_source"], "correlation_source"),
            "expected_frequency_hz": frequency, "expected_period_s": period, "observed": observed,
            "limitations": "Residual summaries describe printed samples only, not a proven plateau, "
            "oscillation, physical time or convergence. Observed period and correlation applicability are "
            "caller-supplied. Similar periods alone do not prove the cause of residual behaviour."}


def _foam_scalars(source: bytes) -> dict[str, str]:
    raw = _decode(source, "dictionary")
    raw = re.sub(r"/\*.*?\*/|//[^\n]*", "", raw, flags=re.DOTALL)
    if any(char in raw for char in ('"', "'", "#", "$")):
        raise InputError("dictionary contains unsupported quoted, include or expansion syntax")
    depth = 0
    token = ""
    result = {}
    for char in raw:
        if char == "{":
            if depth == 0 and not re.fullmatch(r"\s*[A-Za-z_][\w.-]*\s*", token):
                raise InputError("unsupported dictionary block syntax")
            depth += 1
            token = ""
        elif char == "}":
            if depth == 0:
                raise InputError("unbalanced dictionary braces")
            depth -= 1
            token = ""
        elif depth == 0 and char == ";":
            match = re.fullmatch(r"\s*([A-Za-z_][\w.-]*)\s+([^\s;{}]+)\s*", token)
            if not match:
                raise InputError("unsupported top-level dictionary entry")
            key, value = match.groups()
            if any(char in value for char in "()[]"):
                raise InputError(f"unsupported non-scalar dictionary value: {key}")
            if key in result:
                raise InputError(f"duplicate dictionary key: {key}")
            result[key] = value
            token = ""
        elif depth == 0:
            token += char
    if depth or token.strip():
        raise InputError("incomplete or unbalanced dictionary")
    return result


def review_cfd_configuration(data: object, source: bytes) -> dict[str, Any]:
    """Compare top-level scalar OpenFOAM entries with explicit rules."""
    data = mapping(data, "input")
    keys = {"dictionary_path", "rules"}
    check_keys(data, keys, keys, "input")
    path = text(data["dictionary_path"], "dictionary_path")
    dictionary = _foam_scalars(source)
    rules = sequence(data["rules"], "rules")
    if not 1 <= len(rules) <= 100:
        raise InputError("rules must contain 1 to 100 entries")
    results = []
    seen = set()
    for index, raw in enumerate(rules):
        label = f"rules[{index}]"
        item = mapping(raw, label)
        keys = {"key", "operator", "expected", "source"}
        check_keys(item, keys, keys, label)
        key = text(item["key"], f"{label}.key")
        operator = text(item["operator"], f"{label}.operator")
        if (key, operator) in seen:
            raise InputError(f"{label} duplicates a rule")
        seen.add((key, operator))
        if operator not in {"equals", "at_most", "at_least"}:
            raise InputError(f"{label}.operator must be equals, at_most or at_least")
        expected: str | float
        if operator == "equals":
            expected = text(item["expected"], f"{label}.expected")
            actual = dictionary.get(key)
            status = "missing" if actual is None else ("matches" if actual == expected else "differs")
        else:
            expected_number = number(item["expected"], f"{label}.expected", allow_zero=True)
            expected = expected_number
            actual = dictionary.get(key)
            if actual is None:
                status = "missing"
            elif not re.fullmatch(_NUMBER, actual):
                status = "not_numeric"
            else:
                value = _finite(float(actual), f"dictionary {key}")
                matches = value <= expected_number if operator == "at_most" else value >= expected_number
                status = "matches" if matches else "differs"
        results.append({"key": key, "operator": operator, "expected": expected,
                        "actual": actual, "comparison": status,
                        "source": text(item["source"], f"{label}.source")})
    return {"status": "partial", "dictionary_path": path, "dictionary_sha256": sha256(source).hexdigest(),
            "rules": results,
            "limitations": "Only listed caller-supplied rules and top-level scalar entries are checked. "
            "Nested dictionaries, other case files, solver behaviour, source applicability and full compliance "
            "are not evaluated. Includes, macros, quotes and complex top-level entries are rejected."}


def _plume_diameter(heat_release: float, density: float, specific_heat: float,
                    temperature: float, gravity: float) -> float:
    denominator = _finite(density * specific_heat * temperature * math.sqrt(gravity), "D* denominator")
    if denominator <= 0:
        raise InputError("D* denominator is outside the supported numeric range")
    ratio = _finite(heat_release / denominator, "D* ratio")
    if ratio <= 0:
        raise InputError("D* ratio is outside the supported numeric range")
    diameter = _finite(ratio ** 0.4, "D*")
    if diameter <= 0:
        raise InputError("D* is outside the supported numeric range")
    return diameter


def _resolution_index(diameter: float, cell_size: float) -> float:
    index = _finite(diameter / cell_size, "resolution index")
    if index <= 0:
        raise InputError("resolution index is outside the supported numeric range")
    return index


def review_cfd_mesh(data: object) -> dict[str, Any]:
    """Screen caller-transcribed LES resolution and mesh identity evidence."""
    data = mapping(data, "input")
    required = {"run_mesh_id", "run_mesh_source", "study_mesh_id", "study_mesh_source",
                "run_treatment", "study_treatment", "heat_release_w", "density_kg_m3",
                "specific_heat_j_kg_k", "temperature_k", "gravity_m_s2", "cell_size_m",
                "index_min", "index_max", "criteria_source"}
    check_keys(data, required, required | {
        "resolved_tke", "refinement", "probe_region", "ambient_scenarios", "reported_basis",
    }, "input")
    run_mesh = None if data["run_mesh_id"] is None else text(data["run_mesh_id"], "run_mesh_id")
    study_mesh = None if data["study_mesh_id"] is None else text(data["study_mesh_id"], "study_mesh_id")
    treatments = {}
    for key in ("run_treatment", "study_treatment"):
        treatments[key] = text(data[key], key)
        if treatments[key] not in {"LES", "RANS", "unknown"}:
            raise InputError(f"{key} must be LES, RANS or unknown")
    values = {key: number(data[key], key) for key in (
        "heat_release_w", "density_kg_m3", "specific_heat_j_kg_k", "temperature_k",
        "gravity_m_s2", "cell_size_m", "index_min", "index_max")}
    if values["index_min"] > values["index_max"]:
        raise InputError("index_min must not exceed index_max")
    diameter = _plume_diameter(values["heat_release_w"], values["density_kg_m3"],
                               values["specific_heat_j_kg_k"], values["temperature_k"],
                               values["gravity_m_s2"])
    index = _resolution_index(diameter, values["cell_size_m"])
    refinement = None
    if "refinement" in data:
        raw = mapping(data["refinement"], "refinement")
        keys = {"background_cell_m", "additional_levels", "linear_factor_per_level", "source"}
        check_keys(raw, keys, keys, "refinement")
        background = number(raw["background_cell_m"], "refinement.background_cell_m")
        levels = raw["additional_levels"]
        if isinstance(levels, bool) or not isinstance(levels, int) or not 0 <= levels <= 30:
            raise InputError("refinement.additional_levels must be an integer from 0 to 30")
        factor = number(raw["linear_factor_per_level"], "refinement.linear_factor_per_level")
        if factor < 1:
            raise InputError("refinement.linear_factor_per_level must be at least 1")
        try:
            divisor = factor ** levels
        except OverflowError as exc:
            raise InputError("refinement factor is outside the supported numeric range") from exc
        divisor = _finite(divisor, "refinement factor")
        local_cell = _finite(background / divisor, "nominal local cell size")
        if local_cell <= 0:
            raise InputError("nominal local cell size is outside the supported numeric range")
        local_index = _resolution_index(diameter, local_cell)
        refinement = {"background_cell_m": background, "additional_levels": levels,
                      "linear_factor_per_level": factor, "nominal_local_cell_m": local_cell,
                      "background_resolution_index": _resolution_index(diameter, background),
                      "nominal_local_resolution_index": local_index,
                      "local_index_within_supplied_band": values["index_min"] <= local_index <= values["index_max"],
                      "representative_scale_review": (
                          "required" if local_cell != background else "no_scale_difference_reported"),
                      "source": text(raw["source"], "refinement.source")}
    probe_region = None
    if "probe_region" in data:
        raw = mapping(data["probe_region"], "probe_region")
        keys = {"height_fraction_dstar", "radial_distance_m", "region_radius_m", "region_height_m", "source"}
        check_keys(raw, keys, keys, "probe_region")
        height_fraction = number(raw["height_fraction_dstar"], "probe_region.height_fraction_dstar", allow_zero=True)
        radial = number(raw["radial_distance_m"], "probe_region.radial_distance_m", allow_zero=True)
        height = _finite(height_fraction * diameter, "probe height")
        radius = None if raw["region_radius_m"] is None else number(raw["region_radius_m"], "probe_region.region_radius_m")
        region_height = None if raw["region_height_m"] is None else number(raw["region_height_m"], "probe_region.region_height_m")
        if (radius is not None and radial > radius) or (region_height is not None and height > region_height):
            position = "outside"
        elif radius is None or region_height is None:
            position = "unknown"
        else:
            position = "inside"
        probe_region = {"height_fraction_dstar": height_fraction, "height_above_source_m": height,
                        "radial_distance_m": radial, "region_radius_m": radius,
                        "region_height_m": region_height, "position": position,
                        "source": text(raw["source"], "probe_region.source")}
    scenarios = []
    if "ambient_scenarios" in data:
        raw_scenarios = sequence(data["ambient_scenarios"], "ambient_scenarios")
        if not 1 <= len(raw_scenarios) <= 100:
            raise InputError("ambient_scenarios must contain 1 to 100 entries")
        names = set()
        for i, raw in enumerate(raw_scenarios):
            label = f"ambient_scenarios[{i}]"
            item = mapping(raw, label)
            keys = {"id", "temperature_k", "density_kg_m3", "source"}
            check_keys(item, keys, keys, label)
            ident = text(item["id"], f"{label}.id")
            if ident.casefold() in names:
                raise InputError(f"{label}.id duplicates another scenario")
            names.add(ident.casefold())
            temperature = number(item["temperature_k"], f"{label}.temperature_k")
            density = number(item["density_kg_m3"], f"{label}.density_kg_m3")
            new_diameter = _plume_diameter(values["heat_release_w"], density,
                                           values["specific_heat_j_kg_k"], temperature, values["gravity_m_s2"])
            new_index = _resolution_index(new_diameter, values["cell_size_m"])
            scenarios.append({"id": ident, "temperature_k": temperature, "density_kg_m3": density,
                              "source": text(item["source"], f"{label}.source"),
                              "characteristic_diameter_m": new_diameter, "resolution_index": new_index,
                              "diameter_change_percent": _finite(100 * (new_diameter / diameter - 1), "diameter change"),
                              "index_within_supplied_band": values["index_min"] <= new_index <= values["index_max"],
                              "nominal_local_resolution_index": (
                                  _resolution_index(new_diameter, refinement["nominal_local_cell_m"])
                                  if refinement is not None else None)})
    reported_basis = None
    if "reported_basis" in data:
        raw = mapping(data["reported_basis"], "reported_basis")
        keys = {"diameter_m", "source"}
        check_keys(raw, keys, keys, "reported_basis")
        reported = number(raw["diameter_m"], "reported_basis.diameter_m")
        reported_basis = {"diameter_m": reported, "source": text(raw["source"], "reported_basis.source"),
                          "calculated_minus_reported_m": _finite(diameter - reported, "reported diameter difference")}
    tke = None
    if "resolved_tke" in data:
        raw = mapping(data["resolved_tke"], "resolved_tke")
        keys = {"fraction", "minimum_fraction", "averaging_periods", "minimum_periods", "source"}
        check_keys(raw, keys, keys, "resolved_tke")
        fraction = number(raw["fraction"], "resolved_tke.fraction", allow_zero=True)
        minimum = number(raw["minimum_fraction"], "resolved_tke.minimum_fraction", allow_zero=True)
        periods = number(raw["averaging_periods"], "resolved_tke.averaging_periods", allow_zero=True)
        required_periods = number(raw["minimum_periods"], "resolved_tke.minimum_periods")
        if fraction > 1 or minimum > 1:
            raise InputError("resolved TKE fractions must be between 0 and 1")
        tke = {"fraction": fraction, "minimum_fraction": minimum, "averaging_periods": periods,
               "minimum_periods": required_periods, "fraction_meets_limit": fraction >= minimum,
               "window_meets_limit": periods >= required_periods,
               "source": text(raw["source"], "resolved_tke.source")}
    identity = "unknown" if run_mesh is None or study_mesh is None else (
        "matches_unverified" if run_mesh == study_mesh else "different")
    return {"status": "partial", "run_mesh_id": run_mesh, "study_mesh_id": study_mesh,
            "run_mesh_source": text(data["run_mesh_source"], "run_mesh_source"),
            "study_mesh_source": text(data["study_mesh_source"], "study_mesh_source"),
            "mesh_identity": identity, "run_treatment": treatments["run_treatment"],
            "study_treatment": treatments["study_treatment"], "inputs": values,
            "criteria_source": text(data["criteria_source"], "criteria_source"),
            "characteristic_diameter_m": diameter, "resolution_index": index,
            "index_within_supplied_band": values["index_min"] <= index <= values["index_max"],
            "resolved_tke": tke, "refinement": refinement, "probe_region": probe_region,
            "ambient_scenarios": scenarios, "reported_basis": reported_basis,
            "les_evidence_applicable_to_run": "possible_unverified" if (
                identity == "matches_unverified" and treatments["run_treatment"] == treatments["study_treatment"] == "LES"
            ) else "not_established",
            "limitations": "LES metrics are arithmetic only; caller-supplied mesh identity, local refinement, "
            "cylindrical region bounds, location, ambient assumptions, treatment, averaging, sources and applicability "
            "are unverified. Scenarios hold heat release, specific heat and gravity fixed. These metrics "
            "do not verify a RANS run, demonstrate convergence, establish physical validation or approve a mesh."}


def estimate_cfd_runtime(data: object) -> dict[str, Any]:
    """Scale a supplied benchmark wall clock and report its applicability conditions."""
    data = mapping(data, "input")
    required = {"benchmark_wall_s", "benchmark_simulated_s", "target_simulated_s",
                "case_count", "benchmark_source", "conditions"}
    check_keys(data, required, required | {"time_step", "courant"}, "input")
    wall = number(data["benchmark_wall_s"], "benchmark_wall_s")
    simulated = number(data["benchmark_simulated_s"], "benchmark_simulated_s")
    target = number(data["target_simulated_s"], "target_simulated_s")
    count = data["case_count"]
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 100000:
        raise InputError("case_count must be an integer from 1 to 100000")
    conditions = []
    for i, raw in enumerate(sequence(data["conditions"], "conditions")):
        label = f"conditions[{i}]"
        item = mapping(raw, label)
        keys = {"name", "status", "evidence"}
        check_keys(item, keys, keys, label)
        status = text(item["status"], f"{label}.status")
        if status not in {"met", "not_met", "unknown"}:
            raise InputError(f"{label}.status must be met, not_met or unknown")
        conditions.append({"name": text(item["name"], f"{label}.name"), "status": status,
                           "evidence": text(item["evidence"], f"{label}.evidence")})
    if not conditions or len({item["name"].casefold() for item in conditions}) != len(conditions):
        raise InputError("conditions must contain distinct entries")
    metrics = {}
    for key in ("time_step", "courant"):
        if key in data:
            entry = mapping(data[key], key)
            keys = {"observed", "limit", "source"}
            check_keys(entry, keys, keys, key)
            observed = number(entry["observed"], f"{key}.observed", allow_zero=True)
            limit = number(entry["limit"], f"{key}.limit")
            metrics[key] = {"observed": observed, "limit": limit,
                            "margin": _finite(limit - observed, f"{key} margin"),
                            "within_limit": observed <= limit,
                            "source": text(entry["source"], f"{key}.source")}
    per_case = _finite(wall / simulated * target, "projected case wall clock")
    total = _finite(per_case * count, "projected matrix wall clock")
    state = "not_met" if (any(item["status"] == "not_met" for item in conditions)
                          or any(not item["within_limit"] for item in metrics.values())) else (
        "unknown" if any(item["status"] == "unknown" for item in conditions) else "met_by_caller")
    return {"status": "partial", "benchmark_source": text(data["benchmark_source"], "benchmark_source"),
            "benchmark_wall_s": wall, "benchmark_simulated_s": simulated,
            "target_simulated_s": target, "case_count": count,
            "projected_case_wall_s": per_case, "projected_matrix_wall_s": total,
            "conditions": conditions, "basis_status": state, **metrics,
            "limitations": "Linear wall-clock scaling assumes the supplied benchmark conditions hold; "
            "condition statuses, time-step and Courant observations are caller-supplied. Adaptive-step "
            "cost, hardware, parallel efficiency, startup, queueing and I/O are not independently verified. "
            "Matrix wall time is the serial sum, not a parallel elapsed-time estimate."}
