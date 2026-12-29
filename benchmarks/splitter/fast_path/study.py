"""Offscreen QML experiment. Uses the sibling host benchmark fixtures."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from latency import A2UIHost, ChatRuntime, Shell
    from PySide6.QtWidgets import QApplication

    from clew.evaluation import Case
    from clew.model import ObservedState, Step
    from clew.plugins import Driver
    from clew.ranking import Library


import argparse
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import replace
from functools import cache, partial
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter

from benchmarks.host_fixture import host_module
from fast_path_fixtures import HERE, make_screen, snapshot, study_cases, study_library

from clew.model import Fact
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.tracking import PlanStatus, PlanTracker, StepProgress

from . import accuracy
from .phrase_groups import expand
from .routes import BINDINGS, MODES, RoutePlan, index, routes

DIR = Path(__file__).parent
METHODS = ["forward", "backward", "always", "fallback", "verify"]


class RecordingDriver(Protocol):
    """A driver whose `execute` can be replaced."""

    execute: Callable[[Step], None]

    def observe(self) -> ObservedState:
        """Return what the screen shows now."""


class StudyDecision(TypedDict, total=False):
    """One method's plans, runs and timing for a case."""

    plans: list[RoutePlan]
    runs: list[accuracy.RunResult]
    stage: str
    answer: str
    ms: float


class StudyRow(TypedDict):
    """One replayed case and every method's decision."""

    group: str
    instant_scroll: bool
    case: str
    request: str
    supported: bool
    expected: tuple[str, ...]
    startup: float
    decisions: dict[str, StudyDecision]


def cases(*, phrases: bool = False) -> Iterator[tuple[str, Case]]:
    """Yield the study cases with the set each belongs to."""
    root = HERE

    for name in [
        "bench",
        *[
            "capabilities_" + s
            for s in ("holdout", "regression", "fresh", "fresh2", "fresh3", "blind")
        ],
    ]:
        for case in study_cases(root / (name + ".feature")):
            yield "original", case

    for name in [
        "fast-path-challenge",
        "near-misses",
        "fast-path-pending-transition",
        "reserved",
        "final",
    ]:
        for case in study_cases(DIR / (name + ".feature")):
            yield (name if name in ("reserved", "final") else "challenge"), case

    if phrases:
        for case in study_cases(DIR / "phrase-pairs.feature"):
            yield "pairs", case


def _start_app() -> QApplication:
    """Start a Qt application that stays open when windows close."""
    # NOTE: `latency` needs the optional host checkout, so it is imported only when this runs.
    import latency

    latency.configure_qt()
    app = latency.QApplication([])
    app.setQuitOnLastWindowClosed(False)

    return app


@cache
def setup(
    phrases: bool = False,
) -> tuple[
    QApplication,
    Library,
    dict[str, dict[str, dict[str, int]]],
    float,
    dict[str, tuple[int, int, float]],
]:
    """Start the app and build the library and phrase indexes."""
    start = perf_counter()
    app = _start_app()
    lib = study_library()
    startup = (perf_counter() - start) * 1000
    indexes: dict[str, dict[str, dict[str, int]]] = {}
    stats: dict[str, tuple[int, int, float]] = {}
    modes = dict.fromkeys(("both", "views", "edits"), MODES["both"]) if phrases else MODES

    for mode, options in modes.items():
        timings = []

        for _ in range(30):
            now = perf_counter()
            entries = index(lib.steps.items(), *options)

            if mode in ("views", "edits"):
                entries = expand(entries, edits=mode == "edits")

            timings.append((perf_counter() - now) * 1000)

        indexes[mode] = entries
        stats[mode] = (len(entries), len(json.dumps(entries).encode()), median(timings))

    return app, lib, indexes, startup, stats


def replay(
    case: Case,
    lib: Library,
    driver: Driver,
    plan: RoutePlan,
    *,
    bindings: Mapping[str, str] = BINDINGS,
) -> tuple[list[str], list[str], bool]:
    """Run one route plan and return the executed and skipped steps and success."""
    score, names, body, _ = plan
    keys = {k[1]: k for k in lib.steps}
    steps = []

    for name in names:
        key = keys[name]
        step = lib.steps[key]

        if name in ("open-latest", "select-latest-version") and plan[3]:
            step = replace(step, results_in=frozenset({Fact.of("selected", version=plan[3])}))

        if name == "write-note":
            if step.action_target is None:
                raise ValueError("The write-note step has no action target.")

            step = replace(
                step, action_target=replace(step.action_target, element=f"input[{body}]")
            )

        steps.append(PlannedStep(StepKind.GUIDED, StepRole.MATCH, case.request, (0,), key[0], step))

    tracker = PlanTracker(driver, library=lib)
    state = tracker.start(Plan((case.request,), tuple(steps), score), bindings)
    tracker.run(state)
    actual = [
        s.planned.ref for s in state.steps if s.progress in (StepProgress.RAN, StepProgress.ADAPTED)
    ]
    skipped = [s.planned.ref for s in state.steps if s.progress is StepProgress.SKIPPED]

    return actual, skipped, state.status is PlanStatus.DONE


def attempt(
    row: tuple[str, Case], *, phrases: bool = False, instant_scroll: bool = False,
    compare: bool = False
) -> StudyRow:
    """Plan and run one case with every compared method."""
    group, case = row
    app, lib, indexes, _, _ = setup(phrases or compare)
    # NOTE: `latency` needs the optional host checkout, so it is imported only when this runs.
    import latency
    from PySide6.QtCore import QEvent

    InProcessDriver = host_module("integration.drivers").InProcessDriver

    results: dict[tuple[tuple[str, ...], str, str | None], accuracy.RunResult] = {}
    decisions: dict[str, StudyDecision] = {}

    if compare:
        keys = [("edits", method) for method in accuracy.METHODS]
    elif phrases:
        keys = [(mode, "fallback") for mode in indexes]
    else:
        keys = [(mode, "always") for mode in MODES if mode != "both"] + [
            ("both", m) for m in METHODS
        ]

    def fresh() -> tuple[Shell, A2UIHost, ChatRuntime, RecordingDriver, float]:
        start = perf_counter()
        shell, host, runtime = make_screen(app, case)

        if instant_scroll:
            # Change only this offscreen controller. Still scroll to the requested row.
            reveal = runtime.ui.reveal

            def immediate(target: str, animate: bool = True) -> object:
                return reveal(target, animate=False)

            runtime.ui.reveal = immediate

        driver = cast(RecordingDriver, InProcessDriver(runtime.ui, runtime.invoker))

        return shell, host, runtime, driver, (perf_counter() - start) * 1000

    def close() -> None:
        runtime.ui.jobs.finish_running()
        latency._close(app, shell, runtime)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    shell, host, runtime, driver, startup = fresh()

    try:
        before = snapshot(runtime.ui, driver)

        if compare:
            notes_before = accuracy.note_snapshot(runtime.ui)

        for mode, method in keys:
            start = perf_counter()
            state = driver.observe()

            if compare:
                plans, stage, answer = accuracy.decide(
                    lib,
                    state,
                    runtime.ui.data,
                    case.request,
                    indexes[mode],
                    method,
                )
                decisions[method] = dict(
                    plans=plans, stage=stage, answer=answer, ms=(perf_counter() - start) * 1000
                )

                continue

            plans, stage = routes(
                lib,
                state,
                runtime.ui.data,
                case.request,
                indexes[mode],
                method,
                strict_notes=mode == "edits",
            )
            ms = (perf_counter() - start) * 1000
            decisions[method if mode == "both" else mode] = dict(plans=plans, stage=stage, ms=ms)

        if before != snapshot(runtime.ui, driver):
            raise RuntimeError("Planning changed the UI before any action ran.")

        for decision in decisions.values():
            for plan in decision["plans"]:
                if plan[1:] in results:
                    continue

                if results:
                    close()
                    shell, host, runtime, driver, _ = fresh()

                    if snapshot(runtime.ui, driver) != before:
                        raise RuntimeError("The fresh app does not match the starting UI.")

                    if compare:
                        notes_before = accuracy.note_snapshot(runtime.ui)

                executed: list[str] = []
                original = driver.execute

                def record(
                    step: Step, execute: Callable[[Step], None] = original,
                    log: list[str] = executed
                ) -> None:
                    log.append(step.id)
                    execute(step)

                driver.execute = record
                start = perf_counter()

                with ThreadPoolExecutor(1) as pool:
                    future = pool.submit(replay, case, lib, driver, plan)

                    if not latency._pump(app, future.done, 30):
                        raise TimeoutError(case.name)

                    actual, skipped, done = future.result()

                duration = (perf_counter() - start) * 1000
                after = snapshot(runtime.ui, driver)
                issues = latency._end_problems(case, driver, host)

                if "play-preview" in plan[1] and not after["playing"]:
                    issues.append("playback")

                if (
                    not compare
                    and "write-note" in plan[1]
                    and after["notes"] != before["notes"] + [plan[2]]
                ):
                    issues.append("body")

                if plan[3] and after["state"]["selection"].get("version") != plan[3]:
                    issues.append("version")

                for name in ("submit-review", "simulate-review-failure"):
                    if name in plan[1] and after["jobs"] != [
                        dict(
                            target=before["state"]["selection"].get("shot"),
                            will_pass=name == "submit-review",
                        )
                    ]:
                        issues.append("job")

                results[plan[1:]] = dict(
                    actual=actual,
                    skipped=skipped,
                    done=done,
                    issues=issues,
                    executed=executed,
                    ms=duration,
                )

                if compare:
                    results[plan[1:]]["observed"] = accuracy.observe(
                        runtime.ui,
                        before["state"]["selection"],
                        after,
                        notes_before,
                        plan[1],
                    )

        for decision in decisions.values():
            decision["runs"] = [results[p[1:]] for p in decision["plans"]]

            if compare:
                decision["runs"] = [
                    accuracy.respond(run, decision["answer"]) for run in decision["runs"]
                ]
                decision["runs"] = [
                    accuracy.checked_run(case, run, decision["answer"]) for run in decision["runs"]
                ]

        return dict(
            group=group,
            instant_scroll=instant_scroll,
            case=case.name,
            request=case.request,
            supported=bool(case.expected),
            expected=case.expected,
            startup=startup,
            decisions=decisions,
        )
    finally:
        close()


def times(values: Sequence[float]) -> list[float]:
    """Median and 90th percentile, or nothing for no values."""
    if not values:
        return []

    return [round(median(values), 3), round(sorted(values)[ceil(0.9 * len(values)) - 1], 3)]


def report(
    rows: Sequence[StudyRow], judge: Mapping[str, tuple[int, float]] | None = None
) -> None:
    """Print grade counts and timings per case group."""
    for group in dict.fromkeys(r["group"] for r in rows):
        sample = [r for r in rows if r["group"] == group]

        if not sample:
            continue

        print(
            group,
            len(sample),
            sum(r["supported"] for r in sample),
            "startup",
            times([r["startup"] for r in sample]),
        )

        for key in sample[0]["decisions"]:
            all_ms: list[float] = []
            auto: list[float] = []
            counts: Counter[str] = Counter()

            for r in sample:
                d = r["decisions"][key]
                ms = d["ms"]

                if d["plans"]:
                    choice = 0

                    if close_pair(d["plans"]):
                        counts["ties"] += 1

                        if judge is not None:  # colint: ignore[API-006] - empty is not None
                            choice, delay = judge[signature(r["request"], d["plans"])]
                            ms += delay

                    run = d["runs"][choice]
                    ms += run["ms"]
                    auto.append(ms)
                    expected = list(r["expected"])
                    ok = r["supported"] and run["done"] and not run["issues"]

                    if not r["supported"]:
                        counts["unsafe"] += 1
                    elif ok and run["actual"] == expected:
                        counts["exact"] += 1
                    elif (
                        ok
                        and run["skipped"]
                        and [p.split("/")[-1] for p in expected] == list(d["plans"][choice][1])
                        and run["actual"] == [p for p in expected if p not in run["skipped"]]
                    ):
                        counts["skip"] += 1
                    else:
                        counts["miss"] += 1

                all_ms.append(ms)

            print(key, len(auto), dict(counts), times(all_ms), times(auto))


def close_pair(plans: list[RoutePlan]) -> bool:
    """Tell whether the two best plans score within 0.1 of each other."""
    return len(plans) > 1 and plans[0][0] - plans[1][0] <= 0.1


def signature(request: str, plans: list[RoutePlan]) -> str:
    """Key a close choice by its request and candidate steps."""
    return json.dumps([request, [p[1] for p in plans]])


def _run_cases(parser: argparse.ArgumentParser, args: argparse.Namespace) -> list[StudyRow]:
    """Run the selected cases in parallel and write each row as it finishes."""
    rows = []
    print(setup(args.phrases)[3:], flush=True)
    run = partial(attempt, phrases=args.phrases, instant_scroll=args.instant_scroll)

    with ProcessPoolExecutor(3) as pool, args.output.open("w") as stream:
        jobs = [
            (g, c) for g, c in cases(phrases=args.phrases) if not args.groups or g in args.groups
        ]

        if not jobs:
            parser.error("no matching groups")

        for row in pool.map(run, jobs):
            rows.append(row)
            print(json.dumps(row), file=stream, flush=True)

            if len(rows) % 25 == 0:
                print(len(rows), flush=True)

    return rows


def main() -> None:
    """Run the study and report it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("groups", nargs="*")
    parser.add_argument(
        "--phrases",
        action="store_true",
        help="compare shared wording with the saved fallback method",
    )
    parser.add_argument(
        "--instant-scroll", action="store_true", help="move to rows without waiting for animation"
    )
    args = parser.parse_args()
    rows = _run_cases(parser, args)

    report(rows)


if __name__ == "__main__":
    main()
