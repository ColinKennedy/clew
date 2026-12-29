"""Cross only the requested live evaluation axes. Never infer live scores from a cache."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
from time import perf_counter

from clew.agentic_report import write_agentic_html
from clew.config import RankingConfig
from clew.evaluation import (
    Agent,
    Case,
    Guidance,
    Result,
    RouteJudge,
    evaluate,
    review_routes,
    write_json,
)
from clew.planning import Planner
from clew.plotting import try_plot
from clew.run_tags import ordered_tags
from clew.telemetry import span

__all__ = ["Condition", "conditions", "run_matrix", "write_matrix_html"]

_NUMERIC = RankingConfig.numeric_settings()
_THRESHOLDS = {name for name in _NUMERIC if not name.startswith("weights.")}


@dataclass(frozen=True)
class Condition:
    """One labelled combination of prompt, ranking config and guidance."""
    label: dict[str, str]
    prompt: str
    config: RankingConfig
    guidance: Guidance


def _axis(data: Mapping[str, object], key: str) -> dict[str, object]:
    options = data.get(key, {"base": "" if key == "prompts" else {}})

    if not isinstance(options, dict) or not options:
        raise ValueError(f"{key} must contain named variants")

    if any(not isinstance(k, str) or not k.strip() for k in options):
        raise ValueError(f"{key} needs nonempty names")

    return options


def _numbers(value: object, allowed: set[str]) -> dict[str, float]:
    if not isinstance(value, dict) or set(value) - allowed:
        raise ValueError(f"expected a mapping with keys from {sorted(allowed)}")

    result: dict[str, float] = {}

    for key, number in value.items():
        if type(number) not in (float, int) or not math.isfinite(number) or number < 0:
            raise ValueError(f"invalid {key}: {number}")

        if key in {"min_coverage", "min_meaning"} and number > 1:
            raise ValueError(f"{key} must be at most 1")

        whole = _NUMERIC.get(key) is int

        if whole and number != int(number):
            raise ValueError(f"{key} must be a whole number")

        result[key] = int(number) if whole else float(number)

    return result


def _prompt_text(prompts: Mapping[str, object], name: str) -> str:
    """Return the named prompt, refusing anything but text."""
    text = prompts[name]

    if not isinstance(text, str):
        raise ValueError(f"prompt {name} must be text")

    return text


def conditions(
    spec: Mapping[str, object],
    base: RankingConfig,
    models: Sequence[tuple[str, str]],
    guidance: Sequence[str] = (Guidance.INTENT,),
) -> list[Condition]:
    """Expand named overrides independently from the base, never from a previous variant."""
    if not isinstance(spec, Mapping) or set(spec) - {"prompts", "weights", "thresholds"}:
        raise ValueError("matrix accepts prompts, weights and thresholds")

    modes = [Guidance(g) for g in guidance]

    for axis in (models, modes):
        if not axis or len(set(axis)) != len(axis):
            raise ValueError("models and guidance must be nonempty and distinct")

    prompts = _axis(spec, "prompts")
    weights = _axis(spec, "weights")
    thresholds = _axis(spec, "thresholds")
    result: list[Condition] = []

    for (agent, model), p, w, t, mode in product(models, prompts, weights, thresholds, modes):
        text = _prompt_text(prompts, p)

        params = base.to_dict()
        changes = _numbers(weights[w], {*base.categories, "judge"})
        config = RankingConfig.from_mapping({**params, **_numbers(thresholds[t], _THRESHOLDS)})
        label = dict(agent=agent, model=model, prompt=p, weights=w, thresholds=t)
        result.append(Condition(label, text, config.with_weights(**changes), mode))

    return result


def run_matrix(
    cases: Sequence[Case],
    planner: Planner,
    cells: Sequence[Condition],
    make_agent: Callable[[Condition], Agent],
    output: Path,
    *,
    repeats: int = 1,
    min_route_score: float = 1.0,
    preview: bool = False,
    jobs: int = 1,
    route_judge: RouteJudge | None = None,
    tag: str | None = None,
) -> list[Result]:
    """Parallel runs require a picklable planner and callbacks.

    The host starts a fresh session per attempt using the condition's config and prompt.
    """
    if not cases or not cells or min(repeats, jobs) < 1 or not 0 <= min_route_score <= 1:
        raise ValueError("invalid cases, matrix, repeats or route score")

    if len({case.name for case in cases}) != len(cases):
        raise ValueError("matrix cases require unique names")

    if tag is not None:  # colint: ignore[API-006] - "" is not None
        if not tag.strip():
            raise ValueError("run tag cannot be blank")

        cells = [replace(cell, label={**cell.label, "tag": tag}) for cell in cells]

    manifest = {
        "jobs": jobs,
        "cases": [case.name for case in cases],
        "repeats": repeats,
        "attempts": len(cells) * len(cases) * repeats,
        "min_route_score": min_route_score,
        "conditions": [
            dict(label=c.label, guidance=c.guidance, prompt=c.prompt, config=c.config.to_dict())
            for c in cells
        ],
    }
    write_json(output / ("matrix-preview.json" if preview else "matrix-plan.json"), manifest)

    if preview:
        return []

    attempts = (
        (case, planner, cell, make_agent(cell), attempt, min_route_score)
        for cell in cells
        for case in cases
        for attempt in range(1, repeats + 1)
    )
    started = perf_counter()

    rows = _run_attempts(attempts, jobs)

    manifest["batch_wall_s"] = perf_counter() - started
    write_json(output / "matrix-plan.json", manifest)
    write_json(output / "matrix.json", rows)

    if route_judge:
        review_routes(rows, route_judge)
        write_json(output / "matrix.json", rows)

    write_matrix_html(output / "matrix.html", rows, manifest)
    write_agentic_html(output / "views.html", rows, manifest)
    try_plot(output / "matrix.json", output / "matrix.png")

    return rows


def write_matrix_html(
    output: Path, rows: Sequence[Result], manifest: Mapping[str, object] | None = None
) -> None:
    """Write an HTML report of the matrix results to ``output``."""
    tags = ordered_tags(row.get("label", {}).get("tag") for row in rows)
    payload = json.dumps({"plan": manifest or {"attempts": len(rows)}, "rows": rows, "tags": tags})
    payload = payload.replace("<", "\\u003c")

    with span("clew.write.matrix_html", clew_path=output.as_posix()):
        template = Path(__file__).with_name("matrix.html").read_text(encoding="utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(template.replace("__MATRIX_DATA__", payload), encoding="utf-8")


def _run_attempts(
    attempts: Iterable[tuple[Case, Planner, Condition, Agent, int, float]], jobs: int
) -> list[Result]:
    """Run the attempts in order, or in worker processes when ``jobs`` is above one."""
    if jobs == 1:
        return [_run_attempt(*args) for args in attempts]

    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(_run_attempt, *args) for args in attempts]

        return [future.result() for future in futures]


def _run_attempt(
    case: Case,
    planner: Planner,
    cell: Condition,
    agent: Agent,
    attempt: int,
    min_route_score: float,
) -> Result:
    started = perf_counter()

    try:
        [row] = evaluate(
            [case],
            planner,
            agent=agent,
            guidance=[cell.guidance],
            min_route_score=min_route_score,
            label=cell.label,
            cache_steps=False,
        )
    except (RuntimeError, TimeoutError, ValueError) as exc:
        row = Result(
            case=case.name,
            holdout=case.holdout,
            repeat=attempt,
            level=list(Guidance).index(cell.guidance) + 1,
            guidance=cell.guidance,
            label=cell.label,
            error=str(exc),
            expected=list(case.expected),
            actual=[],
            distance=len(case.expected),
            cache=[],
            gap_scores=[],
        )

    row["repeat"] = attempt
    row["duration_seconds"] = perf_counter() - started

    return row
