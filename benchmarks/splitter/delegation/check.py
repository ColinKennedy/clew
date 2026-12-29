"""Replay the same requests in both repositories. No external agent or model."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from latency import UI, Version
    from latency import DataService as HostDataService
    from PySide6.QtWidgets import QApplication

    from clew.model import ObservedState, Scenario, Step
    from clew.planning import Plan, PlannedStep
    from clew.tracking import TrackerState


import argparse
import csv
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from statistics import median
from time import perf_counter

from benchmarks.host_fixture import host_module
from fast_path_fixtures import SCENARIOS, make_screen, snapshot

from clew import Fact, Planner, PlanTracker, RankingConfig, SearchIndex, load_library
from clew.evaluation import Case
from clew.session import Session

from ..generalization.fixtures import start

DataService = host_module("data").DataService
ResolvePhrase = host_module("integration.phrases").ResolvePhrase

CASES = Path(__file__).with_name("requests.tsv")


class Result(TypedDict, total=False):
    """The grade, timings and end state of one request."""
    group: str
    grade: str
    plan_ms: float
    wall_ms: float
    actions: list[str]
    selection: dict[str, str]


def cases() -> Iterator[dict[str, str]]:
    """Read the request rows from the TSV file."""
    with CASES.open(encoding="utf-8") as src:
        yield from csv.DictReader(src, delimiter="\t")


def screen(name: str) -> ObservedState:
    """Build the observed state of a starting screen, with its selection facts."""
    state = start(name)
    values = dict(state.selection)

    if "version" in values:
        values["shot"] = "ORBIT_sh0040"

    if "shot" in values:
        values["project"] = "ORBIT"

    codes = {k: v.removeprefix("ORBIT_") if k == "shot" else v for k, v in values.items()}
    facts = {Fact.of("logged_in"), *(Fact.of("selected", **{k: v}) for k, v in codes.items())}

    return replace(state, facts=frozenset(facts), selection=values)


def names(steps: Sequence[PlannedStep]) -> str:
    """Join the step IDs of a plan, writing `GAP` for steps without one."""
    return " ".join(s.step_id or "GAP" for s in steps)


def proposed(
    plan_request: Callable[[str, ObservedState], Plan],
    state: ObservedState,
    row: dict[str, str],
    repeat: int,
) -> tuple[Plan, Result]:
    """Plan a request `repeat` times, returning the last plan and its measurements."""
    times = []
    plan: Plan

    for _ in range(repeat):
        t = perf_counter()
        plan = plan_request(row["request"], state)
        times.append(1000 * (perf_counter() - t))

    path = names(plan.steps)

    if row["path"] == "-":
        grade = "stopped" if path == "GAP" else "unsafe"
    elif path == row["path"]:
        grade = "planned"
    else:
        grade = "missed" if path == "GAP" else "wrong"

    result = cast(Result, dict(row, path_seen=path, grade=grade, plan_ms=round(median(times), 4)))

    return plan, result


def verified(
    row: dict[str, str],
    ui: UI,
    initial: Mapping[str, str],
    state: TrackerState | None,
    actions: list[str],
) -> bool:
    """Check that the end selection and submitted jobs match what the row expects."""
    selected = ui.selection
    target = row["target"]
    path = row["path"].split()

    if str(cast("TrackerState", state).status) != "done" or actions != path:
        return False

    if target == "*":
        if not selected.get("shot") or not selected.get("project"):
            return False

        owner = initial.get("project", selected["project"])

        if selected["project"] != owner or selected["shot"] not in {
            s.id for s in ui.data.shots(project_id=owner)
        }:
            return False
    elif target not in selected.values():
        return False

    if "open-latest" in path:
        latest = cast("Version", ui.data.latest_shot_version(selected["shot"]))

        if selected.get("version") != latest.id:
            return False
    elif "version" in initial and selected.get("version") != initial["version"]:
        return False

    if "play-preview" in path and not ui.playing:
        return False

    if "read-version-notes" in path and "notes" not in ui.observe()["visible"]:
        return False

    jobs = [job.target_id for job in ui.jobs.jobs()]

    return jobs == ([target] if "submit-review" in path else [])


def real(
    row: dict[str, str], app: QApplication, library: Mapping[str, Scenario], index: SearchIndex
) -> Result:
    """Run one request in a real app and report what happened."""
    # NOTE: `latency` needs the optional host checkout, so it is imported only when this runs.
    import latency
    from PySide6.QtCore import QEvent

    AcpGapFiller = host_module("integration.chat").AcpGapFiller
    InProcessDriver = host_module("integration.drivers").InProcessDriver

    c = Case("delegation", row["request"], (), (), start(row["screen"]))
    shell, _, runtime = make_screen(app, c)
    ui = runtime.ui

    try:
        driver = InProcessDriver(ui, runtime.invoker)
        planner = make_planner(library, index, ui.data)
        before = snapshot(ui, driver)
        t = perf_counter()
        plan, result = proposed(planner.plan_request, driver.observe(), row, 1)
        result["plan_ms"] = round((perf_counter() - t) * 1000, 4)

        if result["grade"] != "planned":
            if before != snapshot(ui, driver):
                raise RuntimeError("The UI changed even though no plan was made.")

            return result

        actions: list[str] = []
        execute = driver.execute

        def recording(step: Step) -> None:
            actions.append(step.id)
            execute(step)

        driver.execute = recording

        def no_agent(*args: object) -> None:
            raise AssertionError("Unexpected agent call")

        options = {"data": ui.data} if hasattr(AcpGapFiller, "choose") else {}
        filler = AcpGapFiller(None, no_agent, **options)
        session = Session(
            planner, PlanTracker(driver, library=planner.lib), filler, use_example_defaults=True
        )

        with ThreadPoolExecutor(1) as pool:
            done = pool.submit(session.start_plan, plan)

            if not latency._pump(app, done.done, 30):
                raise TimeoutError(row)

            done.result()

        result["wall_ms"] = round((perf_counter() - t) * 1000, 3)
        ok = verified(row, ui, before["state"]["selection"], session.state, actions)
        result["grade"] = "completed" if ok else "wrong"
        result["actions"] = actions
        result["selection"] = ui.selection

        return result
    finally:
        ui.jobs.finish_running()
        latency._close(app, shell, runtime)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def make_planner(
    library: Mapping[str, Scenario], index: SearchIndex, data: HostDataService
) -> Planner:
    """Build the planner used for delegation requests."""
    return Planner(
        library,
        index,
        config=RankingConfig(use_meaning=False),
        resolve_phrase=ResolvePhrase(data),
        text_slots=("body",),
    )


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--groups", nargs="+")

    return parser.parse_args()


def _start_app() -> QApplication:
    """Create the Qt application that real runs need."""
    # NOTE: `latency` needs the optional host checkout, so it is imported only when this runs.
    import latency

    latency.configure_qt()
    app = latency.QApplication([])
    app.setQuitOnLastWindowClosed(False)

    return app


def main() -> None:
    """Plan every request, optionally run it, and fail on a bad grade."""
    args = _parse_args()

    if args.execute:
        app = _start_app()

    library = load_library(SCENARIOS)
    index = SearchIndex.build(library)
    planner = make_planner(library, index, DataService())
    counts: Counter[tuple[str, str]] = Counter()

    with args.output.open("w", encoding="utf-8") as out:
        # wanna-split: ignore[WS201]  # a helper would need args, app, planner, library and index
        for row in cases():
            if args.groups and row["group"] not in args.groups:
                continue

            if args.execute:
                result = real(row, app, library, index)
            else:
                _, result = proposed(planner.plan_request, screen(row["screen"]), row, 7)

            print(json.dumps(result, ensure_ascii=False), file=out, flush=True)
            counts[result["group"], result["grade"]] += 1

    print(dict(counts))

    if any(key in ("unsafe", "wrong") for group, key in counts):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
