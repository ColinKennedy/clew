"""Isolate the cost of one to six independent ties on already split requests."""

from __future__ import annotations

import argparse
import json
from functools import partial
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import TYPE_CHECKING, TypedDict

from clew import ObservedState, Planner, RankingConfig, Scenario, SearchIndex, Step, Target
from clew.config import Matching
from clew.local_llm import LocalLLM, OpenAICompatBackend

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from clew.planning import Plan

ITEMS = ("album", "folder", "calendar", "mailbox", "journal", "document")
MODES: tuple[Matching, ...] = ("classic", "batched")
COUNTS = (1, 2, 3, 6)


class TrialResult(TypedDict):
    """The result of planning some tied requests in one mode."""

    n: int
    mode: Matching
    correct: bool
    calls: int
    ms: float
    path: list[str]


class Row(TrialResult):
    """A trial result with its repeat number."""

    repeat: int


def _tied_library() -> dict[str, Scenario]:
    """Give every item two identically worded steps so that only a judge can choose."""
    library = {}

    for item in ITEMS:
        for kind in ("local", "remote"):
            name = f"{kind}-{item}"
            step = Step(name, action=f"open the {item}", action_target=Target(name))
            library[name] = Scenario(name, (step,))

    return library


def build(judge: LocalLLM) -> Planner:
    """Build a planner over the library of tied steps."""
    library = _tied_library()

    return Planner(
        library, SearchIndex.build(library), RankingConfig(use_meaning=False), judge=judge
    )


def trial(
    plan_with: Callable[[list[str], ObservedState], Plan],
    latencies: list[float],
    count: int,
    mode: Matching,
) -> TrialResult:
    """Time one plan of `count` tied intents and count judge calls."""
    intents = [f"open the {item}" for item in ITEMS[:count]]
    state = ObservedState()
    before = len(latencies)
    start = perf_counter()
    plan = plan_with(intents, state)
    elapsed = (perf_counter() - start) * 1000
    calls = len(latencies) - before
    # Both targets are valid for every step. This measures the cost of resolving
    # the ties, not a model's ability to tell which target the user preferred.
    correct = (
        len(plan.steps) == count
        and not plan.gaps
        and all(
            s.step_id is not None and s.step_id.endswith("-" + ITEMS[i])
            for i, s in enumerate(plan.steps)
        )
    )

    return TrialResult(
        n=count, mode=mode, correct=correct, calls=calls, ms=round(elapsed, 3), path=plan.path
    )


def _print_totals(rows: Sequence[Row]) -> None:
    """Print correctness, call counts and median time for each count and mode."""
    for count in COUNTS:
        for mode in MODES:
            group = [r for r in rows if r["n"] == count and r["mode"] == mode]
            print(
                count,
                mode,
                "correct",
                sum(r["correct"] for r in group),
                "calls",
                sorted({r["calls"] for r in group}),
                "median ms",
                round(median(r["ms"] for r in group), 1),
            )


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--repeat", type=int, default=7)

    return parser.parse_args()


def main() -> None:
    """Run the tie trials against a live model."""
    args = _parse_args()
    judge = LocalLLM(OpenAICompatBackend(base_url=args.url, model=args.model))
    planner = build(judge)
    judge.itemize("wake up the local backend")

    if judge.stats["itemize_failed"]:
        raise SystemExit("The requested model did not respond with a valid test split")

    rows: list[Row] = []

    with args.output.open("x", encoding="utf-8") as out:
        for repeat in range(args.repeat):
            for count in COUNTS:
                for mode in MODES if repeat % 2 == 0 else MODES[::-1]:
                    row: Row = {
                        **trial(
                            partial(planner.plan, matching=mode, trace=True),
                            judge.latency_ms["judge"],
                            count,
                            mode,
                        ),
                        "repeat": repeat,
                    }
                    rows.append(row)
                    print(json.dumps(row), file=out, flush=True)

    _print_totals(rows)

    print("Backend failures", judge.stats)


if __name__ == "__main__":
    main()
