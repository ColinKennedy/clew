"""Time local matching on 433 original screens and 56 rewrites without a model."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from .fixtures import Fixture
    from .production import ProductionResult
    from .report import Record

import clew
from clew.telemetry import span, state_change


class Trial(Protocol):
    """Runs one fixture and returns its result."""

    def __call__(
        self, f: Fixture, *, with_session: bool, include_start: bool
    ) -> ProductionResult:
        """Run the fixture."""


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--compare",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        type=Path,
        help="Verify two JSONL runs and write a paired TSV without starting QML.",
    )
    args = parser.parse_args()

    return args


def main() -> None:
    """Time the case sets, or compare two saved runs."""
    args = _parse_args()

    if args.compare:
        compare_runs(args.compare[0], args.compare[1], args.output)

        return

    # NOTE: `fixtures` needs the optional host checkout, so it is imported only when this runs.
    from .fixtures import archive_cases, paired_cases, reference_cases
    from .production import trial
    from .wording_checks import wording_checks

    sets = {
        "original": [*reference_cases(), *archive_cases(), *paired_cases()],
        "short": list(wording_checks()),
    }
    print("Testing", clew.__file__, flush=True)
    save_trials(args.output, sets.items(), trial)


def _check_pairs(pairs: Sequence[tuple[Record, Record]]) -> tuple[str, ...]:
    """Reject mismatched or lost results, and return the fields that identify a case."""
    identity = ("dataset", "group", "suite", "case")
    effects = ("planned", "executed", "skipped", "selection", "reply", "added")
    seen = set()

    for old, new in pairs:
        key = tuple(old[k] for k in identity)

        if key in seen or any(
            old[k] != new[k] for k in (*identity, "request", "supported", "initial")
        ):
            raise ValueError(f"Repeated case or different request or screen {key}")

        seen.add(key)

        for row in (old, new):
            if row["supported"]:
                if row["result"] not in {"automatic", "review", "deferred"}:
                    raise ValueError(f"Incorrect result {key}")
            elif row["result"] != "stopped" or row["suggested"] or row["executed"]:
                raise ValueError(f"Unsupported suggestion or action {key}")

        if old["result"] == "automatic" and (
            new["result"] != "automatic" or any(old.get(k) != new.get(k) for k in effects)
        ):
            raise ValueError(f"Lost or changed success {key}")

    return identity


def _print_totals(pairs: Sequence[tuple[Record, Record]]) -> None:
    """Print each dataset's results and the median times of the shared successes."""
    for name in dict.fromkeys(old["dataset"] for old, _ in pairs):
        rows = [(a, b) for a, b in pairs if a["dataset"] == name]
        shared = [(a, b) for a, b in rows if a["result"] == "automatic"]

        for i, label in enumerate(("before", "after")):
            print(name, label, dict(Counter(pair[i]["result"] for pair in rows)))

            if shared:
                print(
                    "same successes",
                    len(shared),
                    "median planning and total ms",
                    *(
                        round(median(pair[i][m] for pair in shared), 3)
                        for m in ("match_ms", "ms")
                    ),
                )


def compare_runs(before: Path, after: Path, output: Path) -> None:
    """Compare the same screens and actions. Report any loss, even with a net gain."""

    def load(path: Path) -> list[Record]:
        with span("clew.bench.read_outcomes", clew_path=str(path)):
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    with span("clew.bench.compare_outcomes", clew_path=str(output)):
        pairs = list(zip(load(before), load(after), strict=True))
        identity = _check_pairs(pairs)

        with output.open("x", encoding="utf-8", newline="") as stream:
            state_change("outcome comparison", None, str(output))
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(
                [
                    *identity,
                    "request",
                    "before",
                    "after",
                    "plan_before_ms",
                    "plan_after_ms",
                    "total_before_ms",
                    "total_after_ms",
                ]
            )

            for old, new in pairs:
                writer.writerow(
                    [
                        *(old[k] for k in (*identity, "request")),
                        old["result"],
                        new["result"],
                        *(round(row[m], 4) for m in ("match_ms", "ms") for row in (old, new)),
                    ]
                )

        _print_totals(pairs)


def save_trials(output: Path, sets: Iterable[tuple[str, list[Fixture]]], trial: Trial) -> None:
    """Run every case set and write one row per case."""
    with (
        span("clew.bench.outcomes", clew_path=str(output)),
        output.open("x", encoding="utf-8") as stream,
    ):
        state_change("outcome report", None, str(output))

        for name, cases in sets:
            counts: Counter[str] = Counter()
            elapsed: list[float] = []

            for i, case in enumerate(cases, 1):
                row = trial(case, with_session=True, include_start=True)
                outcome = row.get("outcome", row["grade"])

                if outcome in {"exact", "satisfied"}:
                    outcome = "review" if row["review"] else "automatic"

                row["dataset"] = name
                row["result"] = outcome
                print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
                counts[outcome] += 1
                elapsed.append(row["ms"])

                if i % 50 == 0:
                    print(name, i, dict(counts), flush=True)

            print(name, dict(counts), "median ms", round(median(elapsed), 3), flush=True)

            if set(counts) - {"automatic", "review", "deferred", "stopped"}:
                raise SystemExit(f"Unexpected result in {name}")


if __name__ == "__main__":
    main()
