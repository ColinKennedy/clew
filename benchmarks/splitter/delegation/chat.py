"""Time the reported sentence from chat.send to turnFinished on a fresh QML screen."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Never, Protocol, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence

    from latency import Version
    from PySide6.QtWidgets import QApplication

    from clew.model import Fact, ObservedState, Pin
    from clew.plugins import GapFillResult
    from clew.tracking import TrackerState

from tempfile import TemporaryDirectory
from time import perf_counter

import latency
from benchmarks.host_fixture import package_name
from fast_path_fixtures import SCENARIOS
from PySide6.QtCore import QEvent

from clew import PlanStatus, SearchIndex, load_library
from clew.evaluation import Case

from ..generalization.fixtures import start
from .report import stats

REQUEST = "I want you to pick a shot, any shot, and open its latest version"


class InstrumentedFiller(Protocol):
    """A gap filler that both chooses values and fills facts."""
    choose: Callable[[str, str, ObservedState], dict[str, str] | None]
    fill: Callable[[Collection[Fact], str, Collection[Pin]], GapFillResult]


class ChatRow(TypedDict):
    """Timings and outcome of one chat trial."""
    driver: str
    selection: dict[str, str]
    choices: list[tuple[str, str]]
    model_calls: int
    plan_ms: float
    actions_ms: float
    wall_ms: float


def trial(app: QApplication, index: Path, kind: str) -> ChatRow:
    """Run the delegation request once in a real app and time it."""
    case = Case("delegated shot", REQUEST, (), (), start("empty"))
    agent = [sys.executable, "-m", f"{package_name()}.acp.fake_agent"]
    shell, _, runtime = latency._make(app, case, agent, None)

    try:
        runtime.enable_clew(agent, SCENARIOS, index, kind)

        if runtime.ui.selection:
            raise RuntimeError("Something was already selected before the trial started.")

        session = runtime.hybrid.session
        calls: list[str] = []
        choices: list[tuple[str, str]] = []
        done: list[tuple[str, float]] = []
        plans: list[float] = []
        actions: list[float] = []
        filler = cast(InstrumentedFiller, session.filler)
        choose = filler.choose

        def block(*args: object, **kwargs: object) -> Never:
            calls.append("unexpected model call")

            raise AssertionError(calls[-1])

        def select(slot: str, intent: str, state: ObservedState) -> dict[str, str] | None:
            choices.append((slot, intent))

            return choose(slot, intent, state)

        runtime.reasoner.itemize = runtime.reasoner.judge = runtime.reasoner.ask = block
        runtime.hybrid.delegate = filler.fill = block
        filler.choose = select
        latency._wrap_timing(session.planner, "plan_request", plans)
        latency._wrap_timing(session.tracker.driver, "execute", actions)
        runtime.chat.turnFinished.connect(lambda reason: done.append((reason, perf_counter())))
        t = perf_counter()
        runtime.chat.send(REQUEST)

        if not latency._pump(app, lambda: bool(done), 30):
            raise TimeoutError(kind)

        reason, end = done[0]
        selected = dict(runtime.ui.selection)
        state = cast("TrackerState", session.state)

        if not (reason == "end_turn" and state.status is PlanStatus.DONE):
            raise RuntimeError(
                f"The agent did not finish the plan: reason {reason!r}, status {state.status}."
            )

        if not (choices == [("shot", "pick a shot")] and not calls):
            raise RuntimeError(
                f"Expected only the shot choice, got choices {choices!r} and calls {calls!r}."
            )

        if not (len(plans) == 1 and len(actions) == 3):
            raise RuntimeError(
                f"Expected 1 plan and 3 actions, got {len(plans)} and {len(actions)}."
            )

        if state.path != ([
            "open_shot/pick-project",
            "open_shot/pick-shot",
            "review_version/open-latest",
        ]):
            raise RuntimeError(f"The plan took an unexpected path: {state.path!r}.")

        if runtime.ui.data.shot(selected["shot"]).project_id != selected["project"]:
            raise RuntimeError("The selected shot does not belong to the selected project.")

        latest = cast("Version", runtime.ui.data.latest_shot_version(selected["shot"]))

        if latest.id != selected["version"]:
            raise RuntimeError("The selected version is not the shot's latest one.")

        return dict(
            driver=kind,
            selection=selected,
            choices=choices,
            model_calls=len(calls),
            plan_ms=round(plans[0], 3),
            actions_ms=round(sum(actions), 3),
            wall_ms=round(1000 * (end - t), 3),
        )
    finally:
        latency._close(app, shell, runtime)
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _run_trials(args: argparse.Namespace) -> list[ChatRow]:
    """Time both drivers in alternating order and write each row as it finishes."""
    app = latency.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    results = []

    with TemporaryDirectory() as tmp, args.output.open("w", encoding="utf-8") as out:
        index = SearchIndex.build(load_library(SCENARIOS)).save(Path(tmp) / "index")

        for i in range(args.repeats):
            for kind in ("direct", "mcp") if i % 2 == 0 else ("mcp", "direct"):
                row = trial(app, index, kind)
                results.append(row)
                print(json.dumps(row), file=out, flush=True)

    return results


def _print_stats(results: Sequence[ChatRow]) -> None:
    """Print each driver's timing statistics."""
    for kind in ("direct", "mcp"):
        print(kind, stats([r["wall_ms"] for r in results if r["driver"] == kind]))


def _parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=11)
    args = parser.parse_args()

    if args.repeats < 2:
        parser.error("Use at least two repeats.")

    return args


def main() -> None:
    """Run the trials and print their statistics."""
    args = _parse_args()

    os.environ.pop("CLEW_LLM_URL", None)
    latency.configure_qt()
    results = _run_trials(args)

    _print_stats(results)


if __name__ == "__main__":
    main()
