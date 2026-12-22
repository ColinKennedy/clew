"""Offline QML validation and serial wall-clock comparison from the ClewKit repo."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import cache, partial
from pathlib import Path
from time import perf_counter

from benchmarks.host_fixture import host_module
from fast_path_fixtures import make_screen, snapshot

from ..fast_path import accuracy, study
from .engine import METHODS, Matcher, sources
from .fixtures import archive_cases, paired_cases, reference_cases
from .observe import prior_verdict, verify
from .runtime import reply, route


@cache
def setup():
    app, lib, indexes, _, _ = study.setup(True)
    materials = sources()
    models = {k: Matcher(lib, indexes["edits"], flags, materials) for k, flags in METHODS.items()}
    return app, lib, models


def trial(f, methods, *, timed=False):
    import latency
    from PySide6.QtCore import QEvent
    InProcessDriver = host_module("integration.drivers").InProcessDriver

    app, lib, models = setup()
    case = f.case
    outcomes = {}
    results = {}
    baseline = None

    def fresh():
        shell, host, runtime = make_screen(app, case)
        if f.job:
            runtime.ui.submit_job(f.job == "pass")
            runtime.ui.jobs.finish_running()
            app.processEvents()
        driver = InProcessDriver(runtime.ui, runtime.invoker)
        return shell, host, runtime, driver

    def close():
        runtime.ui.jobs.finish_running()
        latency._close(app, shell, runtime)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def read_start():
        before = snapshot(runtime.ui, driver)
        notes = accuracy.note_snapshot(runtime.ui)
        tasks = {t.id: str(t.status) for t in runtime.ui.data.tasks()}
        return before, notes, tasks

    shell, host, runtime, driver = fresh()
    try:
        baseline = read_start()
        before, notes, tasks = baseline
        pending = {}
        if not timed:
            for method in methods:
                pending[method] = route(
                    models[method], case.request, lib, driver.observe(), runtime.ui.data
                )
            assert read_start() == baseline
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
                assert read_start() == baseline
            executed = []
            original = driver.execute

            def record(step, call=original, log=executed):
                log.append(step.id)
                call(step)

            driver.execute = record
            start = perf_counter()
            state = driver.observe()
            choice = route(models[method], case.request, lib, state, runtime.ui.data)
            plan_ms = (perf_counter() - start) * 1000
            if choice is None:
                assert not executed and read_start() == baseline
                grade = "deferred" if case.expected else "stopped"
                outcomes[method] = dict(grade=grade, ms=plan_ms, match_ms=plan_ms)
                driver.execute = original
                continue
            key = (choice.plan[1:], choice.bindings, choice.field)
            if not timed:
                assert choice == pending[method]
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(
                    study.replay, case, lib, driver, choice.plan, bindings=dict(choice.bindings)
                )
                if not latency._pump(app, future.done, 30):
                    raise TimeoutError(case.name)
                actual, skipped, done = future.result()
            value = reply(runtime.ui, choice.field)
            elapsed = (perf_counter() - start) * 1000
            after = snapshot(runtime.ui, driver)
            run = dict(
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
                verdict = prior_verdict(f, runtime.ui, choice, before, after, notes, run)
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


def cases():
    return [*reference_cases(), *archive_cases(), *paired_cases()]


def main():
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
