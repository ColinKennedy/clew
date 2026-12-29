"""Check the package on the frozen display vocabulary and MASSIVE English test set.

Only check the chosen step. There is no actual home display or validated argument.
Never print or export dataset text, train on the examples or run any actions.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from clew.model import Scenario, Step


import argparse
import json
from collections import Counter
from pathlib import Path

from clew import ObservedState, Planner, RankingConfig, SearchIndex
from clew.loader import parse_scenario
from clew.local_llm import LocalLLM, OpenAICompatBackend
from clew.plugins import BatchJudge, Itemizer, Judge

from ..generalization import transfer
from ..generalization.phrases import examples
from ..generalization.selective import CautiousPlanner, HybridPlanner


class DisplayRow(TypedDict):
    """The expected and found steps of one display case and its grade."""
    case: str
    expected: str
    found: list[str | None]
    grade: str
    batch_called: NotRequired[bool]
    review: NotRequired[bool]


def _display_layout(group: str, name: str) -> list[str]:
    """Write layout lines that point each step at a dummy display target."""
    readings = dict(transfer.read_only(group))
    # wanna-split: ignore[WS201] # the helper is already just this work
    keys = dict(examples(group))
    layout = ["version: 1", f"scenario: {name}", "start: [display]", "steps:"]

    for key in keys:
        role = "explanation" if key in readings else "action"
        layout.extend((f"  {key}:", f"    {role}: display/{key}"))

    return layout


def _load_display_library() -> dict[str, Scenario]:
    """Parse the transfer scenarios with a dummy display target on every step."""
    source = Path(transfer.__file__).with_name("transfer.feature").read_text(encoding="utf-8")
    # The original language experiment had no widgets. Give each step a dummy
    # target on the same display, keeping its name, action, look and examples.
    # wanna-split: ignore[WS201] # the helper is already just this work
    heading, *groups = source.split("  Scenario: ")
    library = {}

    for group in groups:
        name = group.splitlines()[0]
        layout = _display_layout(group, name)

        library[name] = parse_scenario(
            heading + "  Scenario: " + group, "\n".join(layout), name=name
        )

    return library


def _checked_steps(library: Mapping[str, Scenario]) -> list[Step]:
    """List every step, checking the size of the display experiment."""
    steps = [step for scenario in library.values() for step in scenario.steps]

    if not (len(steps) == 11 and sum(len(s.phrases) for s in steps) == 51):
        raise ValueError("The display scenarios must have 11 steps and 51 phrases.")

    return steps


def display(
    *, judge: Itemizer | Judge | BatchJudge | None=None
) -> tuple[Planner, set[str]]:
    """Build the display planner and return it with the IDs of its steps."""
    library = _load_display_library()

    steps = _checked_steps(library)

    planner = Planner(
        library, SearchIndex.build(library), RankingConfig(use_meaning=False),
        judge=judge if isinstance(judge, Judge) else None,
        batch_judge=judge if isinstance(judge, BatchJudge) else None
    )

    return planner, {s.id for s in steps}


def rows(
    archive: Path, *, judge: Itemizer | Judge | BatchJudge | None=None,
    variant: Literal["guarded", "hybrid"] | None=None
) -> Iterator[DisplayRow]:
    """The two original configurations have no splitter. Experiments explicitly opt in."""
    planner, supported = display(judge=judge)

    if variant:
        experiment = {"guarded": CautiousPlanner, "hybrid": HybridPlanner}[variant]
        planner = experiment(
            planner.lib.scenarios, planner.index, planner.config,
            itemizer=judge if isinstance(judge, Itemizer) else None,
            judge=judge if isinstance(judge, Judge) else None,
            batch_judge=judge if isinstance(judge, BatchJudge) else None
        )

    screen = ObservedState(visible=frozenset({"display"}))
    test = transfer.test_partition(archive)

    if len(test) != 2974:
        raise ValueError(f"Expected 2974 test cases, got {len(test)}.")

    for case in test:
        expected = case["intent"]

        if not judge or variant:
            # This harness also measures older checkouts that predate the matching option.
            plan = planner.plan_request(case["utt"], screen)
        else:
            plan = planner.plan_request(case["utt"], screen, matching="batched")

        found = [s.step_id for s in plan.steps if s.step]

        if not found:
            grade = "deferred" if expected in supported else "stopped"
        elif found == [expected] and not plan.gaps:
            grade = "exact"
        else:
            grade = "wrong" if expected in supported else "unsafe"

        row: DisplayRow = dict(case=case["id"], expected=expected, found=found, grade=grade)

        if judge:
            row["batch_called"] = plan.batch_called
            row["review"] = plan.requires_review

        yield row


def _report_calls(
    judge: LocalLLM, results: Sequence[DisplayRow], variant: str | None
) -> None:
    """Check and print how often the local model was called."""
    calls = len(judge.latency_ms["judge"])
    splits = len(judge.latency_ms["itemize"])

    if not variant:
        if calls != sum(r["batch_called"] for r in results):
            raise RuntimeError(
                f"The judge was called {calls} times, which does not match the results."
            )

        if splits:
            raise RuntimeError(f"Expected no itemize calls, got {splits}.")

    print("Calls", calls + splits, "splits", splits, "failures", judge.stats)
    print("Held for review", Counter(r["grade"] for r in results if r["review"]))


def _parse_args() -> argparse.Namespace:
    """Read the command line and require a complete model configuration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", help="Opt in to judging candidates with a local model")
    parser.add_argument("--url", help="Local OpenAI-compatible server for the batch judge")
    parser.add_argument("--variant", choices=("guarded", "hybrid"))
    args = parser.parse_args()

    if bool(args.model) != bool(args.url) or (args.variant and not args.model):
        parser.error("Supply both --model and --url to test a model")

    return args


def main() -> None:
    """Grade the display cases, write them and report the model calls."""
    args = _parse_args()

    judge = (
        LocalLLM(OpenAICompatBackend(base_url=args.url, model=args.model)) if args.model else None
    )
    results = list(rows(args.archive, judge=judge, variant=args.variant))

    with args.output.open("w", encoding="utf-8") as out:
        for result in results:
            print(json.dumps(result), file=out)

    print(Counter(r["grade"] for r in results))

    if judge is not None:
        _report_calls(judge, results, args.variant)


if __name__ == "__main__":
    main()
