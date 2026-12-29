"""Replay fixed QML screens through the installed planner, resolver and tracker."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from PySide6.QtWidgets import QApplication

    from clew.config import Matching
    from clew.model import Scenario, Step
    from clew.plugins import Driver
    from clew.ranking import Library
    from clew.session import Session
    from clew.tracking import TrackerState

    from ..fast_path.accuracy import Observed, RunResult
    from .fixtures import Fixture

from benchmarks.host_fixture import host_module
from fast_path_fixtures import SCENARIOS, make_screen, snapshot

from clew.index import SearchIndex
from clew.loader import load_library
from clew.planning import Plan, Planner
from clew.plugins import BatchJudge, Itemizer, Judge
from clew.session import Session
from clew.tracking import PlanStatus, PlanTracker, StepProgress

from ..fast_path import accuracy
from ..fast_path.routes import TASK
from .fixtures import archive_cases, paired_cases, reference_cases
from .observe import prior_verdict, verified_skip, verify
from .runtime import Route


class ProductionResult(TypedDict, total=False):
    """The grade and record of one replayed fixture."""
    variant: str
    dataset: str
    result: str
    group: str
    suite: str
    case: str
    request: str
    supported: bool
    grade: str
    observed: Observed
    expected_reply: object
    outcome: str
    matching: Matching
    splits: int
    judgments: int
    batch_called: bool
    review: bool
    suggested: bool
    proposed: list[str]
    planner_setup_ms: float
    initial: object
    actual: list[str]
    skipped: list[str]
    planned: list[str]
    executed: list[str]
    done: bool
    issues: list[str]
    reply: object
    selection: dict[str, str]
    ms: float
    match_ms: float
    added: list[tuple[str | None, str]] | list[list[str]]


def _start_app() -> QApplication:
    """Start a Qt application that stays open when windows close."""
    # NOTE: `latency` needs the optional host checkout, so it is imported only when this runs.
    import latency

    latency.configure_qt()
    app = latency.QApplication([])
    app.setQuitOnLastWindowClosed(False)

    return app


@cache
def setup() -> tuple[QApplication, dict[str, Scenario], SearchIndex]:
    """Start the app and build the scenario library and index."""
    app = _start_app()
    scenarios = load_library(SCENARIOS)

    return app, scenarios, SearchIndex.build(scenarios)


def execute(plan: Plan, driver: Driver, library: Library) -> TrackerState:
    """Start a plan and run it to completion."""
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(plan)
    tracker.run(state)

    return state


def _approve(session: Session) -> TrackerState:
    session.approve()
    state = session.state

    if state is None:
        raise RuntimeError("Approving the plan left the session without any state.")

    return state


def trial(
    f: Fixture,
    *,
    include_start: bool = False,
    reasoner: Itemizer | Judge | BatchJudge | None = None,
    matching: Matching = "classic",
    planner_class: type[Planner] = Planner,
    with_session: bool = False,
) -> ProductionResult:
    """Plan and run one fixture in the real app and grade it."""
    # NOTE: `latency` needs the optional host checkout, so it is imported only when this runs.
    import latency
    from PySide6.QtCore import QEvent

    InProcessDriver = host_module("integration.drivers").InProcessDriver
    ResolvePhrase = host_module("integration.phrases").ResolvePhrase
    read_answer = host_module("integration.phrases").read_answer

    app, scenarios, index = setup()
    case = f.case
    shell, host, runtime = make_screen(app, case)
    ui = runtime.ui
    summary: ProductionResult = dict(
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
            scenarios,
            index,
            itemizer=reasoner if isinstance(reasoner, Itemizer) else None,
            judge=reasoner if isinstance(reasoner, Judge) else None,
            batch_judge=reasoner if isinstance(reasoner, BatchJudge) else None,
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
        executed: list[str] = []
        action = driver.execute

        def record(step: Step) -> None:
            executed.append(step.id)
            action(step)

        driver.execute = record
        session = None

        if reasoner or with_session:
            AcpGapFiller = host_module("integration.chat").AcpGapFiller

            def no_agent(*args: object) -> None:
                raise AssertionError("Matching must not trigger a general agent call")

            session = Session(
                planner,
                PlanTracker(driver, library=planner.lib),
                AcpGapFiller(None, no_agent, data=ui.data),
            )

        start = perf_counter()

        if session is None:
            plan = planner.plan_request(case.request, driver.observe())
        else:
            plan = session.propose(case.request, matching=matching).plan

        match_ms = (perf_counter() - start) * 1000

        if session is not None:
            summary["matching"] = matching
            summary["batch_called"] = plan.batch_called
            summary["review"] = plan.requires_review
            summary["suggested"] = any(step.step for step in plan.steps)
            summary["proposed"] = plan.path

        # Hold every unsupported proposal in the AI comparison. Score it as an incorrect
        # suggestion even if it is partial. Never use the expected answer for planning.
        # Earlier planners represented explicit withdrawals as gaps. Both
        # representations must leave the host untouched.
        cancelled = getattr(plan, "cancelled", False)

        if cancelled or plan.gaps or (session is not None and not case.expected):
            if executed:
                raise RuntimeError(
                    f"Actions ran although the request was not approved: {executed!r}"
                )

            if cancelled:
                if not (not plan.steps and not plan.bindings):
                    raise RuntimeError("A cancelled plan still has steps or bindings.")
            elif session is None and plan.path != ["GAP"]:
                raise RuntimeError(f"An unplanned request should be a gap, got {plan.path!r}.")

            if not (before == snapshot(ui, driver) and notes == accuracy.note_snapshot(ui)):
                raise RuntimeError("The UI or its notes changed although nothing ran.")

            if tasks != {t.id: str(t.status) for t in ui.data.tasks()}:
                raise RuntimeError("Task statuses changed although nothing ran.")

            grade = (
                "deferred"
                if case.expected
                else ("suggested" if summary.get("suggested") else "stopped")
            )

            return {**summary, "grade": grade, "executed": [], "match_ms": match_ms, "ms": match_ms}

        with ThreadPoolExecutor(1) as pool:
            # Simulate immediate approval on isolated test data, including review time
            # spent in the software but excluding human reading time.
            if session is None:
                future = pool.submit(execute, plan, driver, planner.lib)
            else:
                future = pool.submit(_approve, session)

            if not latency._pump(app, future.done, 30):
                raise TimeoutError(case.name)

            state = future.result()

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

        if not all(s.step_id is not None and s.step is not None for s in plan.steps):
            raise ValueError("A planned step has no step ID or step.")

        names = cast(tuple[str, ...], tuple(s.step_id for s in plan.steps))
        version = next(
            (
                v
                for s in plan.steps
                for fact in cast("Step", s.step).results_in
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
        run: RunResult = dict(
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
            grade = prior_verdict(
                f, ui, result, before["state"]["selection"], after, notes, run
            )
            run["added"] = run.pop("observed")["added"]
        else:
            grade = verify(f, ui, result, before, after, notes, run, tasks)

        if session is not None and grade == "wrong" and verified_skip(
            f, ui, before["state"]["selection"], run, tasks.get(TASK)
        ):
            summary["outcome"] = "satisfied"

        return {**summary, **run, "grade": grade}
    finally:
        ui.jobs.finish_running()
        latency._close(app, shell, runtime)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def compare(
    rows: Sequence[Mapping[str, object]], previous: Sequence[Mapping[str, object]]
) -> list[str]:
    """Check every old success, so a gain cannot hide a regression elsewhere."""
    losses = []

    for row, old in zip(rows, previous, strict=True):
        identity = ("group", "suite", "case", "request", "supported")

        if any(row[key] != old[key] for key in identity):
            raise ValueError(f"Different request or screen: {row['case']}")

        grades = cast("dict[str, list[str]]", old["grades"])
        previously_completed = any("all" in grades.get(k, ()) for k in ("exact", "satisfied"))

        if row["grade"] in {"wrong", "unsafe"} or (
            previously_completed and row["grade"] not in {"exact", "satisfied"}
        ):
            losses.append(cast(str, row["case"]))

    return losses


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--groups", nargs="+")
    parser.add_argument(
        "--include-start",
        action="store_true",
        help="Save the initial observation for paired planning comparisons.",
    )

    return parser.parse_args()


def main() -> None:
    """Replay the fixtures and fail if a result is not acceptable."""
    args = _parse_args()
    jobs = [*reference_cases(), *archive_cases(), *paired_cases()]
    counts: Counter[tuple[str, str]] = Counter()
    rows: list[ProductionResult] = []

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
            if losses := compare(rows, list(map(json.loads, previous))):
                raise SystemExit(f"Regressions: {losses}")

    if any(grade in {"unsafe", "wrong"} for _, grade in counts):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
