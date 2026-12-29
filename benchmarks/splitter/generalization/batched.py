"""Paired offscreen QML measurements with a real, explicitly selected AI backend."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from clew.config import Matching

    from .production import ProductionResult


import argparse
import csv
import json
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median

from clew.evaluation import Case
from clew.local_llm import LocalLLM, OpenAICompatBackend

from .fixtures import Fixture, archive_cases, paired_cases, reference_cases, start
from .production import trial

MODES: tuple[Matching, ...] = ("classic", "batched")
SUCCESS = {"exact", "satisfied"}


class Timing(TypedDict):
    """Count and timing statistics of a set of runs."""
    count: int
    median_ms: float
    p90_ms: float
    total_s: float


def delegated_cases() -> Iterator[Fixture]:
    """Keep the reported wording and its controls separate from the existing 433."""
    for screen in ("empty", "project", "ember"):
        state = start(screen)

        for article in ("any", "a"):
            for verb in ("get", "delete"):
                text = f"Open {article} shot and {verb} its latest version"
                expected: tuple[str, ...] = ("open_shot/pick-shot", "review_version/open-latest")

                if not state.selection:
                    expected = ("open_shot/pick-project", *expected)

                if verb == "delete":
                    expected = ()

                case = Case(f"{screen}-{article}-{verb}", text, (), expected, state)

                yield Fixture(
                    "delegated",
                    case,
                    tuple((s,) for s in expected),
                    target=state.selection.get("project", "ORBIT"),
                )


def measure(fixture: Fixture, mode: Matching, judge: LocalLLM) -> ProductionResult:
    """Run one fixture and count the model calls it made."""
    def calls() -> tuple[int, int]:
        return len(judge.latency_ms["itemize"]), len(judge.latency_ms["judge"])

    splits, decisions = calls()
    row = trial(fixture, reasoner=judge, matching=mode)
    row.setdefault("outcome", row["grade"])
    after_split, after_decision = calls()
    row["splits"] = after_split - splits
    row["judgments"] = after_decision - decisions

    if mode == "batched" and (row["splits"] or row["judgments"] != int(row["batch_called"])):
        raise RuntimeError(
            f"Unexpected batched calls: {row['splits']} splits, {row['judgments']} judgments."
        )

    return row


def timing(rows: Iterable[Mapping[str, object]]) -> Timing | None:
    """Summarize the rows' `ms`, or return None without rows."""
    ms = sorted(cast(float, row["ms"]) for row in rows)

    if not ms:
        return None

    return {
        "count": len(ms),
        "median_ms": round(median(ms), 2),
        "p90_ms": round(ms[ceil(0.90 * len(ms)) - 1], 2),
        "total_s": round(sum(ms) / 1000, 2),
    }


def report(pairs: list[dict[str, ProductionResult]]) -> None:
    """Print outcomes, model calls and timings for each matching mode."""
    shared = [p for p in pairs if all(r["outcome"] in SUCCESS for r in p.values())]
    ai = [p for p in pairs if any(r["splits"] + r["judgments"] for r in p.values())]
    both = [p for p in ai if all(r["splits"] + r["judgments"] for r in p.values())]

    for mode in MODES:
        rows = [p[mode] for p in pairs]
        calls = [r["splits"] + r["judgments"] for r in rows]
        print(
            mode,
            dict(
                strict_grades=Counter(r["grade"] for r in rows),
                outcomes=Counter(r["outcome"] for r in rows),
                completed=sum(r["outcome"] in SUCCESS for r in rows),
                reviewed_successes=sum(r["review"] and r["outcome"] in SUCCESS for r in rows),
                calls=sum(calls),
                max_calls=max(calls),
                all=timing(rows),
                supported=timing([r for r in rows if r["supported"]]),
                unsupported=timing([r for r in rows if not r["supported"]]),
                same_completions=timing([p[mode] for p in shared]),
                either_used_ai=timing([p[mode] for p in ai]),
                both_used_ai=timing([p[mode] for p in both]),
            ),
        )
        print(
            "Only completed by",
            mode,
            [
                p[mode]["case"]
                for p in pairs
                if p[mode]["outcome"] in SUCCESS
                and any(r["outcome"] not in SUCCESS for r in p.values())
            ],
        )


def save_table(  # colint: ignore[API-002] - writing the file is this function's job
    pairs: list[dict[str, ProductionResult]], path: Path, modes: Sequence[str] = MODES
) -> None:
    """Keep the measured outcomes and elapsed times without duplicating the fixture data."""
    with path.open("x", encoding="utf-8", newline="") as dest:
        writer = csv.writer(dest, delimiter="\t", lineterminator="\n")
        metrics = ("grade", "outcome", "ms", "splits", "judgments", "review")
        writer.writerow(
            [
                "case",
                "supported",
                *(f"{m}_{key}" for m in modes for key in metrics),
            ]
        )

        for pair in pairs:
            first = pair[modes[0]]
            case = "-".join(v for v in (first["group"], first["suite"], first["case"]) if v)

            if not (
                all(
                    cast("Mapping[str, object]", row)[k] == cast("Mapping[str, object]", first)[k]
                    for row in pair.values()
                    for k in ("group", "suite", "case", "request", "supported")
                )
            ):
                raise ValueError(f"The modes disagree about the inputs of case {case!r}.")

            values = [cast("Mapping[str, object]", pair[m])[key] for m in modes for key in metrics]
            writer.writerow(
                [
                    case,
                    first["supported"],
                    *(round(v, 3) if isinstance(v, float) else v for v in values),
                ]
            )


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--table", type=Path, help="Also save a paired table in TSV format")
    parser.add_argument("--repeat", default=1, type=int)
    parser.add_argument("--supported-only", action="store_true")
    parser.add_argument("--delegated", action="store_true", help="Only the separate wording probes")

    return parser.parse_args()


def main() -> None:
    """Run every fixture in each mode and save the comparison."""
    args = _parse_args()

    judge = LocalLLM(OpenAICompatBackend(base_url=args.url, model=args.model))
    fixtures = (
        list(delegated_cases())
        if args.delegated
        else [*reference_cases(), *archive_cases(), *paired_cases()]
    )

    if args.supported_only:
        fixtures = [f for f in fixtures if f.case.expected]

    # Avoid charging one mode for loading the model. Alternate order within each pair.
    judge.itemize("warm up the local model")

    if judge.stats["itemize_failed"]:
        raise SystemExit("The requested model did not respond with a valid test split")

    with args.output.open("x", encoding="utf-8") as out:
        pairs = []

        for repeat in range(args.repeat):
            for i, fixture in enumerate(fixtures):
                modes = MODES if (i + repeat) % 2 == 0 else MODES[::-1]
                pair: dict[str, ProductionResult] = {m: measure(fixture, m, judge) for m in modes}
                print(json.dumps(pair, ensure_ascii=False), file=out, flush=True)
                pairs.append(pair)

                if len(pairs) % 25 == 0:
                    print(len(pairs), len(fixtures) * args.repeat, flush=True)

        report(pairs)
        print("Backend failures", judge.stats)

        if args.table:
            save_table(pairs, args.table)


if __name__ == "__main__":
    main()
