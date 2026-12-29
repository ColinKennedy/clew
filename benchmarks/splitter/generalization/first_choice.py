"""Measure the contribution of the judge with the same choices and screen checks.

This is an offline control. Never dispatch an unsupported action to the driver.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from collections.abc import Iterator

    from clew.plugins import JudgeBatch

    from .report import Record


import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from clew import ObservedState, phrases

from ..delegation.display import display
from ..delegation.display import rows as display_rows
from .batched import timing
from .fixtures import archive_cases, paired_cases, reference_cases
from .production import trial
from .transfer import test_partition


class First:
    """Always choose index zero, without consulting a model or any expected answer."""

    def __init__(self) -> None:
        """Start with no recorded batches."""
        self.sizes: list[tuple[int, ...]] = []
        self.offered: set[str] = set()

    def judge_batch(self, batch: JudgeBatch) -> list[int]:
        """Record the batch's size and candidates and take each first choice."""
        self.sizes.append(tuple(len(q.candidates) for q in batch.questions))
        self.offered = {
            s.id
            for question in batch.questions
            for candidate in question.candidates
            for s in candidate
        }

        return [0] * len(batch.questions)


class Comparison(TypedDict):
    """One case compared with and without the judge."""

    case: str
    supported: bool
    choices: tuple[int, ...]
    differences: list[str]
    model_ms: float
    ms: float
    outcome: str


def _read(path: Path) -> list[Record]:
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source]


def compare(pairs: list[Record]) -> Iterator[Comparison]:
    """Only replay cases where the judge can affect the result."""
    fixtures = [*reference_cases(), *archive_cases(), *paired_cases()]
    judge = First()
    keys = (
        "grade",
        "proposed",
        "executed",
        "skipped",
        "issues",
        "selection",
        "reply",
        "review",
        "done",
        "added",
    )

    for f, pair in zip(fixtures, pairs, strict=True):
        original = pair["batched"]

        if original["matching"] != "batched":
            raise ValueError(f"Expected a batched result, got {original['matching']!r}.")

        if (f.group, f.suite, f.case.name, f.case.request) != (tuple(
            original[k] for k in ("group", "suite", "case", "request")
        )):
            raise ValueError(f"The saved result does not belong to fixture {f.case.name!r}.")

        if not original["batch_called"]:
            continue

        judge.sizes.clear()
        result = trial(f, reasoner=judge, matching="batched")
        (sizes,) = judge.sizes

        yield dict(
            case=f.case.name,
            supported=original["supported"],
            choices=sizes,
            differences=[k for k in keys if original.get(k) != result.get(k)],
            model_ms=original["ms"],
            ms=result["ms"],
            outcome=result.get("outcome", result["grade"]),
        )


def coverage(archive: Path) -> None:
    """Measure choices before judging. Restrict changes to one offline run."""
    judge = First()
    planner, supported = display(judge=judge)
    screen = ObservedState(visible=frozenset({"display"}))
    cases = test_partition(archive)

    for cutoff in (0.7, 0.6, 0.5, 0.4, 0.3):
        counts: Counter[str] = Counter()

        with patch.object(phrases, "_MIN_SIMILARITY", cutoff):
            for case in cases:
                plan = planner.plan_request(case["utt"], screen, matching="batched")

                if not plan.batch_called:
                    continue

                label = case["intent"]

                if label not in supported:
                    counts["unsupported"] += 1
                elif label in judge.offered:
                    counts["correct action offered"] += 1
                else:
                    counts["correct action missing"] += 1

        print("Cutoff", cutoff, counts)


def _write_comparisons(args: argparse.Namespace) -> list[Comparison]:
    """Write each paired comparison as it finishes and return them all."""
    with args.output.open("x", encoding="utf-8") as out:
        rows = []

        for row in compare(_read(args.pairs)):
            print(json.dumps(row), file=out, flush=True)
            rows.append(row)

    return rows


def _check_display_choices(args: argparse.Namespace) -> None:
    """Rerun the display rows with the first choice and count the changed results."""
    judge = First()
    # wanna-split: ignore[WS201] # the helper is already just this comparison
    changes = 0

    for actual, original in zip(
        display_rows(args.massive, judge=judge), _read(args.display), strict=True
    ):
        if actual["case"] != original["case"]:
            raise ValueError(f"Display rows are out of order at case {actual['case']!r}.")

        changes += actual != original

    print("Display choices", Counter(judge.sizes), "changed results", changes)


def _parse_args() -> argparse.Namespace:
    """Read the command line and check that the options fit together."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=Path, help="One complete paired run, without repeats")
    parser.add_argument("output", type=Path)
    parser.add_argument("--massive", type=Path, help="Original MASSIVE 1.0 archive")
    parser.add_argument("--display", type=Path, help="Saved display results with a batch judge")
    parser.add_argument("--coverage", action="store_true", help="Also test five search cutoffs")
    args = parser.parse_args()

    if bool(args.massive) != bool(args.display):
        parser.error("Use --massive and --display together")

    if args.coverage and not args.massive:
        parser.error("--coverage requires --massive and --display")

    return args


def main() -> None:
    """Compare first choice with the judge and report coverage."""
    args = _parse_args()

    rows = _write_comparisons(args)

    print("Number of choices per question", Counter(r["choices"] for r in rows))
    print("Changed results", [r["case"] for r in rows if r["differences"]])
    print("With judge", timing([dict(ms=r["model_ms"]) for r in rows]))
    print("First choice", timing(rows))

    if args.massive:
        _check_display_choices(args)

        if args.coverage:
            coverage(args.massive)


if __name__ == "__main__":
    main()
