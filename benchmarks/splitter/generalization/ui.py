"""Offline QML validation and serial wall-clock comparison from the ClewKit repo."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import cache, partial
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Protocol, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from fast_path_fixtures import Snapshot
    from latency import A2UIHost, ChatRuntime, Shell
    from PySide6.QtWidgets import QApplication

    from clew.model import ObservedState, Step
    from clew.ranking import Library

    from ..fast_path.accuracy import RunResult
    from ..fast_path.routes import RoutePlan
    from .fixtures import Fixture

from benchmarks.host_fixture import host_module
from fast_path_fixtures import make_screen, snapshot

from ..fast_path import accuracy, study
from .engine import METHODS, Matcher, sources
from .fixtures import archive_cases, paired_cases, reference_cases
from .observe import prior_verdict, verify
from .runtime import Route, reply, route


class RecordingDriver(Protocol):
    """A driver whose `execute` can be replaced."""
    execute: Callable[[Step], None]

    def observe(self) -> ObservedState:
        """Return what the screen shows now."""
        ...


class TrialResult(TypedDict):
    """One fixture's result under each method."""
    group: str
    suite: str
    case: str
    request: str
    supported: bool
    methods: dict[str, RunResult]


@cache
def setup() -> tuple[QApplication, Library, dict[str, Matcher]]:
    """Start the app and build a matcher per method."""
    app, lib, indexes, _, _ = study.setup(True)
    materials = sources()
    models = {k: Matcher(lib, indexes["edits"], flags, materials) for k, flags in METHODS.items()}

    return app, lib, models


def trial(f: Fixture, methods: Sequence[str], *, timed: bool = False) -> TrialResult:
    """Run one fixture with each method in the real app."""
    # NOTE: `latency` needs the optional host checkout, so it is imported only when this runs.
    import latency
    from PySide6.QtCore import QEvent

    InProcessDriver = host_module("integration.drivers").InProcessDriver

    app, lib, models = setup()
    case = f.case
    outcomes: dict[str, RunResult] = {}
    results: dict[tuple[object, ...], RunResult] = {}
    baseline = None

    def fresh() -> tuple[Shell, A2UIHost, ChatRuntime, RecordingDriver]:
        shell, host, runtime = make_screen(app, case)

        if f.job:
            runtime.ui.submit_job(f.job == "pass")
            runtime.ui.jobs.finish_running()
            app.processEvents()

        driver = InProcessDriver(runtime.ui, runtime.invoker)

        return shell, host, runtime, driver

    def close() -> None:
        runtime.ui.jobs.finish_running()
        latency._close(app, shell, runtime)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def read_start() -> tuple[Snapshot, dict[str, tuple[str, str]], dict[str, str]]:
        before = snapshot(runtime.ui, driver)
        notes = accuracy.note_snapshot(runtime.ui)
        tasks = {t.id: str(t.status) for t in runtime.ui.data.tasks()}

        return before, notes, tasks

    shell, host, runtime, driver = fresh()

    try:
        baseline = read_start()
        before, notes, tasks = baseline
        pending: dict[str, Route | None] = {}

        if not timed:
            for method in methods:
                pending[method] = route(
                    models[method], case.request, lib, driver.observe(), runtime.ui.data
                )

            if read_start() != baseline:
                raise RuntimeError("The app did not return to its starting state.")

        for method in methods:
            if not timed:
                choice = pending[method]

                if choice is None:
                    grade = "deferred" if case.expected else "stopped"
                    outcomes[method] = dict(grade=grade)

                    continue

                key = (choice.plan[1:], choice.bindings, choice.field)

                if key in results:
                    outcomes[method] = results[key]

                    continue

            if (timed and outcomes) or results:
                close()
                shell, host, runtime, driver = fresh()

                if read_start() != baseline:
                    raise RuntimeError("The app did not return to its starting state.")

            executed: list[str] = []
            original = driver.execute

            def record(
                step: Step, call: Callable[[Step], None] = original, log: list[str] = executed
            ) -> None:
                log.append(step.id)
                call(step)

            driver.execute = record
            start = perf_counter()
            state = driver.observe()
            choice = route(models[method], case.request, lib, state, runtime.ui.data)
            plan_ms = (perf_counter() - start) * 1000

            if choice is None:
                if not (not executed and read_start() == baseline):
                    raise RuntimeError("Planning ran actions or changed the starting state.")

                grade = "deferred" if case.expected else "stopped"
                outcomes[method] = dict(grade=grade, ms=plan_ms, match_ms=plan_ms)
                driver.execute = original

                continue

            key = (choice.plan[1:], choice.bindings, choice.field)

            if not timed and choice != pending[method]:
                raise RuntimeError(f"Untimed and timed runs chose differently for {method!r}.")

            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(
                    study.replay,
                    case,
                    lib,
                    driver,
                    cast("RoutePlan", choice.plan),
                    bindings=dict(choice.bindings),
                )

                if not latency._pump(app, future.done, 30):
                    raise TimeoutError(case.name)

                actual, skipped, done = future.result()

            value = reply(runtime.ui, choice.field) if choice.field else None
            elapsed = (perf_counter() - start) * 1000
            after = snapshot(runtime.ui, driver)
            run: RunResult = dict(
                actual=actual,
                skipped=skipped,
                executed=executed,
                done=done,
                issues=latency._end_problems(case, driver, host),
                reply=value,
                selection=after["state"]["selection"],
                ms=elapsed,
                match_ms=plan_ms,
            )

            if f.group == "prior":
                verdict = prior_verdict(
                    f, runtime.ui, choice, before["state"]["selection"], after, notes, run
                )
                run.pop("observed")
            else:
                verdict = verify(f, runtime.ui, choice, before, after, notes, run, tasks)

            run["grade"] = verdict
            run["planned"] = list(choice.plan[1])
            outcomes[method] = results[key] = run

        return dict(
            group=f.group,
            suite=f.suite,
            case=case.name,
            request=case.request,
            supported=bool(case.expected),
            methods=outcomes,
        )
    finally:
        close()


def cases() -> Iterable[Fixture]:
    """Return the reference, archived and paired fixtures."""
    return [*reference_cases(), *archive_cases(), *paired_cases()]


def main() -> None:
    """Run the UI trials and report errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--groups", nargs="+")
    parser.add_argument(
        "--generated", action="store_true", help="Check the generated phrases separately"
    )
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--timing", type=int, default=0, help="Number of alternating serial passes")
    parser.add_argument(
        "--baseline", choices=("previous", "without_questions"), default="without_questions"
    )
    args = parser.parse_args()
    run_cases = cases

    if args.generated:
        # NOTE: the generated cases exist only after they have been written.
        from .generated import cases as run_cases

    jobs = [
        f
        for f in run_cases()
        if (not args.groups or f.group in args.groups)
        and (not args.cases or f.case.name in args.cases)
        and (
            not args.timing or (f.case.expected and (f.suite == "original" or f.group == "archive"))
        )
    ]

    if not jobs:
        parser.error("No matching requests")

    args.output.parent.mkdir(parents=True, exist_ok=True)

    with args.output.open("w", encoding="utf-8") as stream:
        if args.timing:
            # Fresh UI for each method. Do not share any time or execution.
            pair = [args.baseline, "all"]
            trial(jobs[0], pair, timed=True)

            for repeat in range(args.timing):
                for i, f in enumerate(jobs):
                    order = pair if (repeat + i) % 2 == 0 else pair[::-1]
                    row = trial(f, order, timed=True)
                    print(json.dumps(dict(row, repeat=repeat)), file=stream, flush=True)

                    if (i + 1) % 25 == 0:
                        print(repeat + 1, i + 1, len(jobs), flush=True)

            return

        with ProcessPoolExecutor(args.workers) as pool:
            play = partial(trial, methods=list(METHODS))

            for i, row in enumerate(pool.map(play, jobs), 1):
                print(json.dumps(row), file=stream, flush=True)

                if i % 25 == 0 or i == len(jobs):
                    print(i, len(jobs), flush=True)

                errors = {
                    name: d["grade"]
                    for name, d in row["methods"].items()
                    if d["grade"] in ("unsafe", "wrong")
                }

                if errors:
                    print("Check", row["case"], errors, flush=True)


if __name__ == "__main__":
    main()
