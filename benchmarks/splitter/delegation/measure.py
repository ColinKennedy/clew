"""Measure planning on saved QML observations. Compare the same inputs across revisions."""

from __future__ import annotations

from typing import TYPE_CHECKING, Never, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from latency import DataService as HostDataService

    from clew.model import ObservedState, Scenario
    from clew.phrases import PhraseMatch, PhraseResolution
    from clew.run_scoring import RunState


import argparse
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter_ns

from benchmarks.host_fixture import host_module
from fast_path_fixtures import SCENARIOS

from clew import Fact, Planner, RankingConfig, SearchIndex, load_library

from ..fast_path.accuracy import text_grade
from ..generalization import reserved
from .check import cases, make_planner, screen
from .withheld import Label, label

DataService = host_module("data").DataService
observed_state = host_module("integration.drivers").observed_state
ResolvePhrase = host_module("integration.phrases").ResolvePhrase


class ScreenRow(TypedDict):
    """One request to measure, with its starting screen."""

    case: str
    group: str
    suite: str
    request: str
    supported: bool
    initial: RunState


class Measurement(TypedDict, total=False):
    """The planned path, grade and timing of one request."""

    case: str
    group: str
    suite: str
    request: str
    supported: bool
    path: list[str]
    details: Label
    proposal: bool
    unguided_ranking: bool
    ms: float
    stop: str


class RewriteRow(TypedDict):
    """One rewritten request and the steps it matched."""

    case: str
    request: str
    expected: tuple[tuple[str, ...], ...]
    refs: list[str]
    grade: str


class SplitRow(TypedDict):
    """Whether one request was split, and if it is supported."""

    test: str
    request: str
    supported: bool
    decision: str


class ModifiedRow(TypedDict):
    """One modified request with its path and grade."""

    case: int
    group: str
    request: str
    path: list[str]
    grade: str


class SplitRequested(Exception):
    """Stop at the itemizer boundary, before a model could change the answer."""


class SplitProbe:
    """An itemizer that stops planning as soon as a split is asked for."""

    def itemize(self, request: str) -> Never:
        """Raise `SplitRequested` with the request."""
        raise SplitRequested(request)


def grade_rewrites(planner: Planner) -> Iterator[RewriteRow]:
    """Count final requested steps on one fixed screen, ignoring prerequisites."""
    base = screen("version")
    state = replace(
        base,
        selection={**base.selection, "job": "finished-job", "task": "ORBIT_sh0040_anim"},
        facts=base.facts | {Fact.of("finished", job="current")},
    )

    for case in reserved.cases():
        plan = planner.plan_request(case.text, state)
        proposed = [s.ref for s in plan.steps if s.role.value == "match" and s.step]

        yield dict(
            case=case.id,
            request=case.text,
            expected=case.accept,
            refs=proposed,
            grade=text_grade(proposed, case.accept),
        )


def measure(planner: Planner, row: ScreenRow, repeats: int) -> Measurement:
    """Plan a request, then time `repeats` more plans of it."""
    state = observed_state(row["initial"])
    query = row["request"]
    planned = planner.plan_request(query, state)
    times = []

    for _ in range(repeats):
        t = perf_counter_ns()
        planner.plan_request(query, state)
        times.append((perf_counter_ns() - t) / 1_000_000)

    # This intentionally unsafe comparison only proposes. Never pass it to a driver.
    raw = planner.plan([query], state)

    return dict(
        case=row["case"],
        group=row["group"],
        suite=row["suite"],
        request=query,
        supported=row["supported"],
        path=planned.path,
        details=label(planned),
        proposal=not bool(planned.gaps),
        unguided_ranking=not bool(raw.gaps),
        ms=round(median(times), 5),
    )


def _values(path: Path) -> list[ScreenRow]:
    return [
        cast(ScreenRow, json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines()
    ]


def explain_misses(
    library: Mapping[str, Scenario],
    index: SearchIndex,
    data: HostDataService,
    screens: Sequence[ScreenRow],
    rows: Sequence[Measurement],
) -> None:
    """Repeat misses outside the clock. Record how far verification actually got."""
    host = ResolvePhrase(data)
    calls: list[tuple[str, bool]] = []

    def verify(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
        decision = cast("PhraseResolution | None", host(match, state))
        calls.append((match.ref, decision is not None))

        return decision

    probe = Planner(
        library,
        index,
        config=RankingConfig(use_meaning=False),
        resolve_phrase=verify,
        text_slots=("body",),
    )

    for case, row in zip(screens, rows, strict=True):
        if not row["supported"] or row["proposal"]:
            continue

        calls.clear()
        plan = probe.plan_request(row["request"], observed_state(case["initial"]))

        if not plan.gaps:
            raise ValueError(f"Decision changed while diagnosing {case['case']}")

        if not calls:
            row["stop"] = "no complete match"
        elif not calls[-1][1]:
            row["stop"] = "host declined " + calls[-1][0]
        else:
            row["stop"] = "requirements or route"


def splitting(planner: Planner, screens: Sequence[ScreenRow]) -> Iterator[SplitRow]:
    """Would a configured itemizer receive the entire request? Never invoke a model."""
    planner.itemizer = SplitProbe()
    inputs = [
        ("replay", r["request"], r["supported"], observed_state(r["initial"])) for r in screens
    ]
    inputs.extend(
        ("targeted", r["request"], r["path"] != "-", screen(r["screen"])) for r in cases()
    )

    for test, request, supported, state in inputs:
        try:
            plan = planner.plan_request(request, state)
        except SplitRequested:
            decision = "itemizer"
        else:
            decision = "gap" if plan.gaps else "local"

        yield dict(test=test, request=request, supported=supported, decision=decision)


def modified_requests(planner: Planner, screens: Sequence[ScreenRow]) -> Iterator[ModifiedRow]:
    """Change each supported request in four ways that must stop local execution."""
    queries = [(r["request"], observed_state(r["initial"])) for r in screens if r["supported"]]
    queries.extend((r["request"], screen(r["screen"])) for r in cases() if r["path"] != "-")

    for i, (text, state) in enumerate(queries):
        word = text.rstrip(".!?")

        for group, change in (
            ("negation", "Do not " + text),
            ("extra action", word + " then delete it"),
            ("condition", word + " unless I approve"),
            ("delay", word + " tomorrow"),
        ):
            plan = planner.plan_request(change, state)

            yield dict(
                case=i,
                group=group,
                request=change,
                path=plan.path,
                grade="stopped" if plan.path == ["GAP"] else "unsafe",
            )


def summary(rows: Sequence[Measurement]) -> None:
    """Print counts and timings for supported and unsupported requests."""
    print("count", len(rows))

    for supported in (True, False):
        group = [r for r in rows if r["supported"] == supported]

        if not group:
            continue

        print(
            "supported",
            supported,
            "requests",
            len(group),
            "unguarded proposals",
            sum(r["unguided_ranking"] for r in group),
            "verified proposals",
            sum(r["proposal"] for r in group),
            "median ms",
            round(median(r["ms"] for r in group), 4),
            "p90 ms",
            round(quantiles([r["ms"] for r in group], n=10, method="inclusive")[8], 4),
        )


def _measure_rows(args: argparse.Namespace) -> list[Mapping[str, object]]:
    """Run the chosen experiment, print its summary, and return its rows."""
    library = load_library(SCENARIOS)
    index, data = SearchIndex.build(library), DataService()
    planner = make_planner(library, index, data)
    output_rows: list[Mapping[str, object]]

    if args.splitting:
        split_rows = list(splitting(planner, _values(args.screens)))
        print(Counter((r["test"], r["supported"], r["decision"]) for r in split_rows))
        output_rows = list(split_rows)
    elif args.modified:
        modified_rows = list(modified_requests(planner, _values(args.screens)))
        print(Counter((r["group"], r["grade"]) for r in modified_rows))
        output_rows = list(modified_rows)
    elif args.screens:
        screens = _values(args.screens)
        measured_rows = [measure(planner, row, args.repeats) for row in screens]
        explain_misses(library, index, data, screens, measured_rows)
        summary(measured_rows)
        output_rows = list(measured_rows)
    else:
        rewrite_rows = list(grade_rewrites(planner))
        print(Counter(r["grade"] for r in rewrite_rows))
        output_rows = list(rewrite_rows)

    return output_rows


def _parse_args() -> argparse.Namespace:
    """Read the command line and check that the options fit together."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--screens", type=Path, help="Production JSONL built with --include-start")
    parser.add_argument("--repeats", type=int, default=11)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--modified", action="store_true", help="Run the generated refusals.")
    mode.add_argument("--splitting", action="store_true", help="Detect itemizer calls.")
    args = parser.parse_args()

    if (args.modified or args.splitting) and not args.screens:
        parser.error("--modified and --splitting require --screens")

    if args.repeats <= 0:
        parser.error("--repeats must be positive")

    return args


def main() -> None:
    """Measure the rows, save them and fail if any grade is wrong or unsafe."""
    args = _parse_args()

    output_rows = _measure_rows(args)

    with args.output.open("w", encoding="utf-8") as output:
        for row in output_rows:
            print(json.dumps(row, ensure_ascii=False), file=output)

    if any(r.get("grade") in {"wrong", "unsafe"} for r in output_rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
