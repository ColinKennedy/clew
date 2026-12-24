"""Offscreen QML experiment. Uses the sibling host benchmark fixtures."""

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
from .routes import BINDINGS, MODES, index, routes

DIR = Path(__file__).parent
METHODS = ["forward", "backward", "always", "fallback", "verify"]


def cases(*, phrases=False):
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


@cache
def setup(phrases=False):
    start = perf_counter()
    import latency

    latency.configure_qt()
    app = latency.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    lib = study_library()
    startup = (perf_counter() - start) * 1000
    indexes = {}
    stats = {}
    modes = dict.fromkeys(("both", "views", "edits"), MODES["both"]) if phrases else MODES
    for mode, options in modes.items():
        timings = []
        for _ in range(30):
            now = perf_counter()
            entries = index(lib, *options)
            if mode in ("views", "edits"):
                entries = expand(entries, edits=mode == "edits")
            timings.append((perf_counter() - now) * 1000)
        indexes[mode] = entries
        stats[mode] = (len(entries), len(json.dumps(entries).encode()), median(timings))
    return app, lib, indexes, startup, stats


def replay(case, lib, driver, plan, *, bindings=BINDINGS):
    score, names, body, _ = plan
    keys = {k[1]: k for k in lib.steps}
    steps = []
    for name in names:
        key = keys[name]
        step = lib.steps[key]
        if name in ("open-latest", "select-latest-version") and plan[3]:
            step = replace(step, results_in=frozenset({Fact.of("selected", version=plan[3])}))
        if name == "write-note":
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


def attempt(row, *, phrases=False, instant_scroll=False, compare=False):
    group, case = row
    app, lib, indexes, _, _ = setup(phrases or compare)
    import latency
    from PySide6.QtCore import QEvent
    InProcessDriver = host_module("integration.drivers").InProcessDriver

    results = {}
    decisions = {}
    if compare:
        keys = [("edits", method) for method in accuracy.METHODS]
    elif phrases:
        keys = [(mode, "fallback") for mode in indexes]
    else:
        keys = [(mode, "always") for mode in MODES if mode != "both"] + [
            ("both", m) for m in METHODS
        ]

    def fresh():
        start = perf_counter()
        shell, host, runtime = make_screen(app, case)
        if instant_scroll:
            # Change only this offscreen controller. Still scroll to the requested row.
            reveal = runtime.ui.reveal

            def immediate(target, animate=True):
                return reveal(target, animate=False)

            runtime.ui.reveal = immediate
        driver = InProcessDriver(runtime.ui, runtime.invoker)
        return shell, host, runtime, driver, (perf_counter() - start) * 1000

    def close():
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
        assert before == snapshot(runtime.ui, driver)
        for decision in decisions.values():
            for plan in decision["plans"]:
                if plan[1:] in results:
                    continue
                if results:
                    close()
                    shell, host, runtime, driver, _ = fresh()
                    assert snapshot(runtime.ui, driver) == before
                    if compare:
                        notes_before = accuracy.note_snapshot(runtime.ui)
                executed = []
                original = driver.execute

                def record(step, execute=original, log=executed):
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
                        before,
                        after,
                        notes_before,
                        plan,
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


def times(values):
    if not values:
        return []
    return [round(median(values), 3), round(sorted(values)[ceil(0.9 * len(values)) - 1], 3)]


def report(rows, judge=None):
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
            all_ms = []
            auto = []
            counts = Counter()
            for r in sample:
                d = r["decisions"][key]
                ms = d["ms"]
                if d["plans"]:
                    choice = 0
                    if close_pair(d):
                        counts["ties"] += 1
                        if judge is not None:
                            choice, delay = judge[signature(r, d)]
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


def close_pair(d):
    p = d["plans"]
    return len(p) > 1 and p[0][0] - p[1][0] <= 0.1


def signature(row, d):
    return json.dumps([row["request"], [p[1] for p in d["plans"]]])


def main():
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
    report(rows)


if __name__ == "__main__":
    main()
