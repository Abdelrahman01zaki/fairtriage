"""The workbench routes as pure functions: a request target in, a reply out.

A reply is a status and a JSON-ready dict. Nothing here opens a socket, so every
route is tested by calling it. Every value in a reply is read from the engine,
from a saved benchmark summary, or hashed from them; the routes add no numbers
of their own. The data is illustrative simulation data, not a real incident.
"""

import hashlib
import json
from collections.abc import Collection
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.benchmark import grid, grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.workbench.serialize import (
    result_to_dict,
    scenario_to_dict,
    trace_to_list,
)

SUMMARY_PATH = Path(__file__).parent / "data" / "grid_summary.json"
GRIDS = ("plain", "specialty")
# The bed stays the workbench offers, in minutes: the ones measured in ADR 0008
# and ADR 0009. A request names one of them or none.
STAYS = {"30": 30.0, "60": 60.0, "120": 120.0, "240": 240.0}

Reply = tuple[int, dict[str, Any]]


class BadRequest(ValueError):
    """The request names something the workbench does not offer."""


def _error(status: int, message: str) -> Reply:
    return status, {"error": message}


def _grid(name: str) -> tuple[dict[str, ScenarioSpec], dict[str, Policy]]:
    if name == "plain":
        return grid.grid_specs(), grid.grid_policies()
    return grid_specialty.grid_specs(), grid_specialty.grid_policies()


def _choice(params: dict[str, str], key: str, allowed: Collection[str]) -> str:
    value = params.get(key)
    if value is None or value not in allowed:
        raise BadRequest(f"{key} must be one of {sorted(allowed)}")
    return value


def _seed(params: dict[str, str]) -> int:
    text = params.get("seed", "")
    if not (text.isascii() and text.isdecimal() and len(text) <= 6):
        raise BadRequest("seed must be a whole number from 0 to 999999")
    return int(text)


def _stay(params: dict[str, str]) -> float | None:
    if "stay_minutes" not in params:
        return None
    return STAYS[_choice(params, "stay_minutes", STAYS)]


def _chosen(
    params: dict[str, str],
) -> tuple[str, str, int, ScenarioSpec, dict[str, Policy]]:
    grid_name = _choice(params, "grid", GRIDS)
    specs, policies = _grid(grid_name)
    cell = _choice(params, "cell", specs)
    seed = _seed(params)
    spec = specs[cell]
    stay = _stay(params)
    if stay is not None:
        spec = replace(spec, stay_minutes=stay)
    return grid_name, cell, seed, spec, policies


def _digest(data: dict[str, Any]) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _scenario(params: dict[str, str]) -> Reply:
    grid_name, cell, seed, spec, _ = _chosen(params)
    return 200, {
        "grid": grid_name,
        "cell": cell,
        "seed": seed,
        "spec_hash": spec_hash(spec),
        "stay_minutes": spec.stay_minutes,
        "scenario": scenario_to_dict(generate_scenario(spec, seed=seed)),
    }


def _simulate(params: dict[str, str]) -> Reply:
    grid_name, cell, seed, spec, policies = _chosen(params)
    policy_name = _choice(params, "policy", policies)
    policy = policies[policy_name]
    scenario = generate_scenario(spec, seed=seed)
    result = result_to_dict(
        simulate(
            scenario,
            allocator=policy.allocator,
            repositioning=policy.repositioning,
            priority=policy.priority,
            stay_minutes=spec.stay_minutes,
        )
    )
    return 200, {
        "grid": grid_name,
        "cell": cell,
        "seed": seed,
        "policy": policy_name,
        "spec_hash": spec_hash(spec),
        "stay_minutes": spec.stay_minutes,
        "sha256": _digest(result),
        "result": result,
    }


def _trace(params: dict[str, str]) -> Reply:
    grid_name, cell, seed, spec, policies = _chosen(params)
    policy_name = _choice(params, "policy", policies)
    policy = policies[policy_name]
    result = simulate(
        generate_scenario(spec, seed=seed),
        allocator=policy.allocator,
        repositioning=policy.repositioning,
        priority=policy.priority,
        stay_minutes=spec.stay_minutes,
        trace=True,
    )
    return 200, {
        "grid": grid_name,
        "cell": cell,
        "seed": seed,
        "policy": policy_name,
        "stay_minutes": spec.stay_minutes,
        "steps": trace_to_list(result),
    }


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-standard JSON constant {token!r}")


def _parse_finite_json_float(token: str) -> float:
    value = float(token)
    if not is_finite_number(value):
        raise ValueError("grid summary contains a non-finite number")
    return value


def _grid_summary() -> Reply:
    try:
        text = SUMMARY_PATH.read_text(encoding="utf-8")
    except OSError:
        return _error(503, "the grid summary file is missing; build it first")
    data: dict[str, Any] = json.loads(
        text,
        parse_constant=_reject_json_constant,
        parse_float=_parse_finite_json_float,
    )
    return 200, data


_ROUTES = {"/api/scenario": _scenario, "/api/simulate": _simulate, "/api/trace": _trace}


def _dispatch(target: str) -> Reply:
    """Send a request target to its handler. Errors are left to ``route``."""
    try:
        parts = urlsplit(target)
    except ValueError:
        return _error(400, "the request target is not valid")
    if parts.path == "/api/grid":
        return _grid_summary()
    handler = _ROUTES.get(parts.path)
    if handler is None:
        return _error(404, "unknown path")
    parsed = parse_qs(parts.query, keep_blank_values=True)
    if any(len(values) != 1 for values in parsed.values()):
        return _error(400, "each parameter may appear only once")
    params = {key: values[0] for key, values in parsed.items()}
    return handler(params)


def route(target: str) -> Reply:
    """Answer one request target such as ``/api/scenario?grid=plain&seed=3``."""
    try:
        return _dispatch(target)
    except BadRequest as error:
        return _error(400, str(error))
    except Exception as error:
        return _error(500, f"internal error ({type(error).__name__})")
