"""Measure the current planner on fixed host routes and recorded screens."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from clew.model import ObservedState
    from clew.ranking import StepKey

from clew.config import RankingConfig
from clew.evaluation import load_cases, write_json
from clew.planning import Planner
from clew.run_scoring import grade_run
from clew.tracking import TrackingConfig

from .parallel import inputs


class Result(TypedDict):
    """One case's expected and actual steps and its score."""
    group: str
    name: str
    expected: tuple[str, ...]
    actual: list[str]
    score: float
    exact: bool
    match: float
    waits: int
    inputs: int


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("output", type=Path)

    return parser.parse_args()


def main() -> None:
    """Score the ranker on the replay cases and check requests, and save the rows."""
    args = _parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    cases, library, index = inputs(args.host / "scenarios", args.artifact)
    requests = load_cases(args.host / "checks/requests.feature")
    planner = Planner(library, index, RankingConfig().with_weights(judge=0))
    tasks: list[
        tuple[str, str, tuple[str, ...], ObservedState, StepKey | None, tuple[str, ...]]
    ] = []

    for case in cases + requests:
        group = "replay" if case in cases else "holdout" if case.holdout else "request"
        tasks.append((group, case.name, case.intents, case.state, None, case.expected))

    for case in cases:
        previous: StepKey | None = None

        for i, state in enumerate(case.observations):
            expected_step = case.expected[i]
            tasks.append(("step", case.name, (case.intents[i],), state, previous, (expected_step,)))
            scenario, _, step = expected_step.rpartition("/")
            previous = (scenario, step)

    terms = list(dict.fromkeys(t for _, _, intents, *_ in tasks for t in intents))
    vectors = index.embed_queries(terms)

    if vectors is None:
        raise RuntimeError("The search index returned no vectors for the task intents.")

    queries = [vectors[[terms.index(t) for t in task[2]]] for task in tasks]
    async_facts = TrackingConfig().async_facts
    rows: list[Result] = []

    for task, query in zip(tasks, queries, strict=True):
        group, name, intents, state, previous, expected = task
        plan = planner._plan(intents, state, previous=previous, query_vectors=query)
        rows.append(
            dict(
                group=group,
                name=name,
                expected=expected,
                actual=plan.path,
                score=plan.score,
                exact=list(expected) == plan.path,
                match=grade_run(expected, plan.path, None, threshold=0)["route_score"],
                waits=sum(any(f.name in async_facts for f in gap.facts) for gap in plan.gaps),
                inputs=sum(bool(s.step and s.step.user_input) for s in plan.steps),
            )
        )

    seconds = []

    for _ in range(9):
        start = perf_counter()

        for task, query in zip(tasks, queries, strict=True):
            _, _, intents, state, previous, _ = task
            planner._plan(intents, state, previous=previous, query_vectors=query)

        seconds.append(perf_counter() - start)

    for group in ("replay", "request", "holdout", "step"):
        part = [row for row in rows if row["group"] == group]
        print(group, sum(r["exact"] for r in part), len(part), mean(r["match"] for r in part))

    print("Median batch ms", round(median(seconds) * 1000, 2))
    write_json(args.output, dict(seconds=seconds, cases=rows))


if __name__ == "__main__":
    main()
