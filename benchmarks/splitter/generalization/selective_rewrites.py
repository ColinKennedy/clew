"""Compare action names on the archived rewrites. This is not a timing test."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from benchmarks.host_fixture import host_module
from fast_path_fixtures import SCENARIOS

from clew import Planner, SearchIndex, load_library
from clew.local_llm import ChatBackend, LocalLLM, OpenAICompatBackend
from request_suite import REQUESTS, initial

from ..fast_path.accuracy import text_grade
from .matching_trials import TRIALS
from .reserved import cases
from .selective_run import VARIANTS

DataService = host_module("data").DataService
ResolvePhrase = host_module("integration.phrases").ResolvePhrase


class SharedReplies:
    """Give each planner the same model answer for identical prompts within a request."""

    def __init__(self, backend: ChatBackend) -> None:
        """Wrap the backend with an empty reply cache."""
        self.backend = backend
        self.replies: dict[tuple[str, str, str, int], str] = {}

    def complete(
        self, system: str, user: str, schema: Mapping[str, object], max_tokens: int
    ) -> str:
        """Return the cached reply for identical prompts, asking the backend once."""
        key = system, user, json.dumps(schema, sort_keys=True), max_tokens

        if key not in self.replies:
            self.replies[key] = self.backend.complete(system, user, schema, max_tokens)

        return self.replies[key]


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--trials", action="store_true", help="Hybrid and the new experiments")
    parser.add_argument("--screens", action="store_true", help="Plan the 433 saved requests")

    return parser.parse_args()


def _build_planners(args: argparse.Namespace, model: LocalLLM) -> dict[str, Planner]:
    """Create the planners to compare, all sharing one library, index and model."""
    library = load_library(SCENARIOS)
    # wanna-split: ignore[WS201]  # the helper is already this construction
    index = SearchIndex.build(library)
    resolve = ResolvePhrase(DataService())
    variants = (
        {"hybrid": VARIANTS["hybrid"], **TRIALS}
        if args.trials
        else {
            k: v
            for k, v in {"classic": Planner, **VARIANTS}.items()
            if k not in TRIALS and k != "delegated"
        }
    )
    planners = {
        name: cls(
            library,
            index,
            itemizer=model,
            judge=model,
            resolve_phrase=resolve,
            text_slots=("body",),
        )
        for name, cls in variants.items()
    }

    return planners


def main() -> None:
    """Compare the planners' action names on the rewrites or screens."""
    args = _parse_args()

    cache = SharedReplies(OpenAICompatBackend(base_url=args.url, model=args.model))
    model = LocalLLM(cache)
    planners = _build_planners(args, model)
    inputs: list[tuple[str, str, dict[str, str], tuple[tuple[str, ...], ...] | None]]

    if args.screens:
        inputs = [
            (case["case"], case["request"], case, None)
            for case in REQUESTS
            if case["suite"] == "replay"
        ]
    else:
        inputs = [(c.id, c.text, {"screen": "screen-35"}, c.accept) for c in cases()]

    totals: dict[str, Counter[str]] = {key: Counter() for key in planners}

    with args.output.open("x", encoding="utf-8") as stream:
        for key, text, screen, expected in inputs:
            cache.replies.clear()
            supported = screen["outcome"] != "refuse" if expected is None else all(expected)
            row: dict[str, object] = {"case": key, "supported": supported}

            for name, planner in planners.items():
                start = sum(map(len, model.latency_ms.values()))
                plan = planner.plan_request(text, initial(screen["screen"]))
                calls = sum(map(len, model.latency_ms.values())) - start
                actions = [s.ref for s in plan.steps if s.step and s.role.value == "match"]

                if expected is not None:
                    grade = text_grade(actions, expected)
                elif not supported:
                    grade = "unsafe" if actions else "stopped"
                else:
                    grade = "deferred" if plan.gaps else "proposed"

                row[name] = dict(
                    grade=grade,
                    path=plan.path,
                    calls=calls,
                    review=plan.requires_review,
                    bindings=plan.bindings,
                    targets=[
                        (str(s.step.action_target or s.step.explanation_target), s.answer, s.guard)
                        for s in plan.steps
                        if s.step
                    ],
                )
                totals[name][grade] += 1
                totals[name]["calls"] += calls

            print(json.dumps(row), file=stream, flush=True)

    for name, counts in totals.items():
        print(name, counts)

    print("Backend failures", model.stats)


if __name__ == "__main__":
    main()
