"""Hide each authored phrase before asking for it. No UI effects or model calls."""
from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from clew.model import Scenario, Step
    from clew.planning import Plan


import argparse
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

from benchmarks.host_fixture import host_module
from fast_path_fixtures import SCENARIOS

from clew import Fact, SearchIndex, load_library

from .check import make_planner, screen

DataService = host_module("data").DataService

Label = tuple[
    list[tuple[str, str | None, dict[str, str | None], list[str], str]], dict[str, str]
]


class WithheldRow(TypedDict, total=False):
    """One withheld phrase with the expected and actual plan labels."""

    ref: str
    request: str
    expected: Label
    actual: Label
    grade: str
    example: str


def without(scenarios: Iterable[tuple[str, Scenario]], phrase: str) -> dict[str, Scenario]:
    """Return the library without one alternative phrase."""
    def keep(step: Step) -> Step:
        return replace(step, phrases=tuple(p for p in step.phrases if p != phrase))

    return {k: replace(s, steps=tuple(keep(step) for step in s.steps)) for k, s in scenarios}


def label(plan: Plan) -> Label:
    """List what a plan chose for each step, for comparing two plans."""
    return [
        (s.ref, s.answer, dict(s.guard), sorted(map(str, s.facts)), str(s.step.action_target))
        for s in plan.steps
        if s.step
    ], dict(plan.bindings)


def run() -> Iterator[WithheldRow]:
    """Withhold each phrase in turn and grade the plan made without it."""
    data = DataService()
    library = load_library(SCENARIOS)
    # Index documents do not include examples. Check this again for each hidden phrase.
    index = SearchIndex.build(library)
    full = make_planner(library, index, data)
    current = screen("version")
    state = replace(
        current,
        selection={**current.selection, "job": "finished-job", "task": "ORBIT_sh0040_anim"},
        facts=current.facts | {Fact.of("finished", job="current")},
    )

    for name, scenario in library.items():
        for step in scenario.steps:
            for phrase in step.phrases:
                text = (
                    phrase.replace("<body>", '"Light and shade"')
                    .replace("<task>", "ORBIT_sh0040_anim")
                    .replace("<shot>", "sh0020")
                    .replace("<project>", "EMBER")
                )
                initial = (
                    screen("shot")
                    if step.id in ("submit-review", "simulate-review-failure")
                    else state
                )
                known = full.plan_request(text, initial)

                if known.gaps:
                    yield dict(request=text, grade="unknown", example=phrase)

                    continue

                reduced = without(library.items(), phrase)

                if index.verify(reduced):
                    raise ValueError(f"The library without {phrase!r} failed index verification.")

                p = make_planner(reduced, index, data)
                found = p.plan_request(text, initial)
                correct = label(found) == label(known)
                same_target = (
                    len(found.steps) == len(known.steps) == 1
                    and not found.gaps
                    and cast("Step", found.steps[0].step).action_target is not None
                    and label(found)[0][0][1:] == label(known)[0][0][1:]
                )

                yield dict(
                    ref=f"{name}/{step.id}",
                    request=text,
                    expected=label(known),
                    actual=label(found),
                    grade=(
                        "same"
                        if correct
                        else "missed"
                        if found.gaps
                        else "alternate"
                        if same_target
                        else "wrong"
                    ),
                )


def main() -> None:
    """Write one JSON row per withheld phrase and print the grade counts."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    with args.output.open("w", encoding="utf-8") as out:
        counts: Counter[str] = Counter()

        for row in run():
            print(json.dumps(row, ensure_ascii=False), file=out)
            counts[row["grade"]] += 1

    print(counts)


if __name__ == "__main__":
    main()
