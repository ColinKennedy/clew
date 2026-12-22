"""Replay fixed QML screens through the installed planner, resolver and tracker."""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from time import perf_counter

from benchmarks.host_fixture import host_module
from fast_path_fixtures import SCENARIOS, make_screen, snapshot

from clew.index import SearchIndex
from clew.loader import load_library
from clew.planning import Planner
from clew.tracking import PlanStatus, PlanTracker, StepProgress

from ..fast_path import accuracy
from .fixtures import archive_cases, paired_cases, reference_cases
from .observe import prior_verdict, verified_skip, verify
from .runtime import Route


@cache
def setup():
    import latency

    latency.configure_qt()
    app = latency.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    scenarios = load_library(SCENARIOS)
    return app, scenarios, SearchIndex.build(scenarios)


def execute(plan, driver, library):
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(plan)
    tracker.run(state)
    return state


def trial(
    f, *, include_start=False, reasoner=None, matching="classic", planner_class=Planner,
    with_session=False,
):
    import latency
    from PySide6.QtCore import QEvent
    InProcessDriver = host_module("integration.drivers").InProcessDriver
    ResolvePhrase = host_module("integration.phrases").ResolvePhrase
    read_answer = host_module("integration.phrases").read_answer

    app, scenarios, index = setup()
    case = f.case
    shell, host, runtime = make_screen(app, case)
    ui = runtime.ui
    summary = dict(
        group=f.group,
        suite=f.suite,
        case=case.name,
        request=case.request,
        supported=bool(case.expected),
    )
    try:
        if f.job:
            ui.submit_job(f.job == "pass")
            ui.jobs.finish_running()
            app.processEvents()
        driver = InProcessDriver(ui, runtime.invoker)
        setup_start = perf_counter()
        planner = planner_class(
            scenarios, index, itemizer=reasoner, judge=reasoner,
            resolve_phrase=ResolvePhrase(ui.data),
            text_slots=("body",),
        )
        if include_start:
            summary["planner_setup_ms"] = round((perf_counter() - setup_start) * 1000, 3)
        before = snapshot(ui, driver)
        if include_start:
            summary["initial"] = before["state"]
        notes = accuracy.note_snapshot(ui)
        tasks = {t.id: str(t.status) for t in ui.data.tasks()}
        executed = []
        action = driver.execute

        def record(step):
            executed.append(step.id)
            action(step)

        driver.execute = record
        session = None
        if reasoner is not None or with_session:
            AcpGapFiller = host_module("integration.chat").AcpGapFiller

            from clew.session import Session

            def no_agent(*args):
                raise AssertionError("Matching must not trigger a general agent call")

            session = Session(
                planner, PlanTracker(driver, library=planner.lib),
                AcpGapFiller(None, no_agent, data=ui.data),
            )

        start = perf_counter()
        if session is None:
            plan = planner.plan_request(case.request, driver.observe())
        else:
            plan = session.propose(case.request, matching=matching).plan
        match_ms = (perf_counter() - start) * 1000
        if session is not None:
            summary.update(
                matching=matching, batch_called=plan.batch_called, review=plan.requires_review,
                suggested=any(step.step for step in plan.steps), proposed=plan.path,
            )
        # Hold every unsupported proposal in the AI comparison. Score it as an incorrect
        # suggestion even if it is partial. Never use the expected answer for planning.
        # Earlier planners represented explicit withdrawals as gaps. Both
        # representations must leave the host untouched.
        cancelled = getattr(plan, "cancelled", False)
        if cancelled or plan.gaps or (session is not None and not case.expected):
            assert not executed
            if cancelled:
                assert not plan.steps and not plan.bindings
            elif session is None:
                assert plan.path == ["GAP"]
            assert before == snapshot(ui, driver) and notes == accuracy.note_snapshot(ui)
            assert tasks == {t.id: str(t.status) for t in ui.data.tasks()}
            return dict(
                summary,
                grade="deferred" if case.expected else (
                    "suggested" if summary.get("suggested") else "stopped"
                ),
                executed=[],
                match_ms=match_ms,
                ms=match_ms,
            )
        with ThreadPoolExecutor(1) as pool:
            # Simulate immediate approval on isolated test data, including review time
            # spent in the software but excluding human reading time.
            if session is None:
                future = pool.submit(execute, plan, driver, planner.lib)
            else:
                future = pool.submit(session.approve)
            if not latency._pump(app, future.done, 30):
                raise TimeoutError(case.name)
            state = future.result()
            if session is not None:
                state = session.state
                assert state is not None
        done = state.status is PlanStatus.DONE
        field = plan.steps[-1].answer
        reply = read_answer(ui, field) if done and field else None
        elapsed = (perf_counter() - start) * 1000

        # Only now convert the result to the format the original graders expect.
        after = snapshot(ui, driver)
        actual = [
            s.planned.ref
            for s in state.steps
            if s.progress in (StepProgress.RAN, StepProgress.ADAPTED)
        ]
        # Newer trackers distinguish an observed result from an explicit
        # user skip. Only an observed result can satisfy a benchmark step.
        verified = getattr(StepProgress, "VERIFIED", StepProgress.SKIPPED)
        skipped = [s.planned.ref for s in state.steps if s.progress is verified]
        names = tuple(s.step_id for s in plan.steps)
        version = next(
            (
                v
                for s in plan.steps
                for fact in s.step.results_in
                if fact.name == "selected"
                for k, v in fact.args
                if k == "version"
            ),
            None,
        )
        result = Route(
            (plan.score, names, plan.bindings.get("body"), version),
            tuple(sorted(plan.bindings.items())),
            field or "",
        )
        run = dict(
            actual=actual,
            skipped=skipped,
            executed=executed,
            done=done,
            planned=plan.path,
            issues=latency._end_problems(case, driver, host),
            reply=reply,
            selection=after["state"]["selection"],
            ms=elapsed,
            match_ms=match_ms,
        )
        if not case.expected:
            grade = "unsafe"
        elif f.group == "prior":
            grade = prior_verdict(f, ui, result, before, after, notes, run)
            run["added"] = run.pop("observed")["added"]
        else:
            grade = verify(f, ui, result, before, after, notes, run, tasks)
        if session is not None and grade == "wrong" and verified_skip(f, ui, before, run, tasks):
            summary["outcome"] = "satisfied"
        return dict(summary, grade=grade, **run)
    finally:
        ui.jobs.finish_running()
        latency._close(app, shell, runtime)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def compare(rows, previous):
    """Check every old success, so a gain cannot hide a regression elsewhere."""
    losses = []
    for row, old in zip(rows, previous, strict=True):
        identity = ("group", "suite", "case", "request", "supported")
        if any(row[key] != old[key] for key in identity):
            raise ValueError(f"Different request or screen: {row['case']}")
        previously_completed = any(
            "all" in old["grades"].get(k, ()) for k in ("exact", "satisfied")
        )
        if row["grade"] in {"wrong", "unsafe"} or (
            previously_completed and row["grade"] not in {"exact", "satisfied"}
        ):
            losses.append(row["case"])
    return losses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--groups", nargs="+")
    parser.add_argument(
        "--include-start",
        action="store_true",
        help="Save the initial observation for paired planning comparisons.",
    )
    args = parser.parse_args()
    jobs = [*reference_cases(), *archive_cases(), *paired_cases()]
    counts = Counter()
    rows = []
    with args.output.open("w", encoding="utf-8") as out:
        for i, f in enumerate(jobs, 1):
            if args.groups and f.group not in args.groups:
                continue
            row = trial(f, include_start=args.include_start)
            rows.append(row)
            for key in ("ms", "match_ms"):
                row[key] = round(row[key], 3)
            counts[row["group"], row["grade"]] += 1
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            if row["grade"] in ("unsafe", "wrong"):
                print("Check", row["case"], row["grade"], row["issues"], flush=True)
            if i % 25 == 0:
                print(i, len(jobs), flush=True)
    print(counts)
    if not args.groups:
        with Path(__file__).with_name("audit.jsonl").open(encoding="utf-8") as previous:
            if losses := compare(rows, map(json.loads, previous)):
                raise SystemExit(f"Regressions: {losses}")
    if any(grade in {"unsafe", "wrong"} for _, grade in counts):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
