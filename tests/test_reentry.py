"""Planning must not re-enter itself while the session waits on a plugin or driver."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from functools import partial

import pytest

from checks import record
from clew import AuthoringTools, Fact, ObservedState, PlanTools, handoff
from clew.config import RankingConfig
from clew.handoff import PlanningBusy
from clew.index import SearchIndex
from clew.model import Scenario, Step, Target
from clew.planning import Plan, PlannedStep, Planner, StepKind, StepRole
from clew.plugins import GapFillResult
from clew.session import Session, Turn
from clew.tracking import PlanStatus, PlanTracker

SCENARIO = Scenario(
    name="Open",
    steps=(
        Step(
            "open",
            action="open the shot",
            action_target=Target("shots"),
            results_in=frozenset({Fact.of("opened")}),
        ),
    ),
)


class Host:
    """Every plugin in one object. ``during`` runs inside the one called ``where``."""

    def __init__(self, where: str = "", during: Callable[[], object] | None = None) -> None:
        """Run ``during`` while the plugin call named ``where`` is in progress."""
        self.where, self.during = where, during
        self.facts: set[Fact] = set()
        self.calls: list[str] = []

    def _hook(self, name: str) -> None:
        self.calls.append(name)

        if name == self.where and self.during is not None and self.calls.count(name) == 1:
            self.during()

    def observe(self) -> ObservedState:
        """Report the facts produced so far."""
        self._hook("observe")

        return ObservedState(visible=frozenset({"shots"}), facts=frozenset(self.facts))

    def execute(self, step: Step) -> None:
        """Add the step's results to the facts."""
        self._hook("execute")
        self.facts |= step.results_in

    def itemize(self, request: str) -> list[str]:
        """Split every request into opening the shot."""
        self._hook("itemize")

        return ["open the shot"]

    def classify(self, message: str, plan: str) -> Turn:
        """Label every message as a continuation."""
        self._hook("classify")

        return Turn.CONTINUE

    def fill(self, facts: object, intent: str, pins: object) -> GapFillResult:
        """Report the gap as filled."""
        self._hook("fill")

        return GapFillResult(True)


@pytest.fixture(autouse=True)
def short_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shorten the handoff grace period so tests do not wait."""
    monkeypatch.setattr(handoff, "_GRACE", 0.05)


def make_session(host: Host) -> Session:
    """Build a session that uses ``host`` for every plugin."""
    library = {"Open": SCENARIO}
    planner = Planner(
        library, SearchIndex.build(library), RankingConfig(use_meaning=False), itemizer=host
    )

    return Session(planner, PlanTracker(host, library=planner.lib), host, classifier=host)


def _gap_plan() -> Plan:
    return Plan(
        ("do a thing",),
        (PlannedStep(StepKind.GAP, StepRole.INTENT, "do a thing", (0,)),),
        0,
    )


def _in_thread(call: Callable[[], object]) -> object:
    """Call from another thread, as an MCP server does. Return the result or the exception."""
    out: list[object] = []

    def run() -> None:
        try:
            out.append(call())
        except Exception as error:
            out.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(5)
    assert out, "the call is still waiting for the session"

    return out[0]


def drive(session: Session, where: str) -> None:
    """Make the session call the plugin named ``where``."""
    if where == "classify":
        session.classify("next")
    elif where == "fill":
        session.start_plan(_gap_plan())
    elif where == "execute":
        step = PlannedStep(
            StepKind.GUIDED, StepRole.INTENT, "open the shot", (0,), "Open", SCENARIO.steps[0]
        )
        session.start_plan(Plan(("open the shot",), (step,), 0))
    else:
        session.turn(Turn.NEW, "open the shot")


@pytest.mark.parametrize("threaded", [False, True], ids=["same thread", "other thread"])
@pytest.mark.parametrize("where", ["fill", "itemize", "classify", "observe", "execute"])
def test_a_plugin_cannot_start_planning_again(where: str, threaded: bool) -> None:
    """Reject attempts to start another plan from inside a plugin callback."""
    host = Host(where)
    session = make_session(host)
    caught: list[object] = []

    def recurse() -> None:
        def call() -> object:
            return session.propose("open the shot")

        if threaded:
            caught.append(_in_thread(call))
        else:
            with pytest.raises(PlanningBusy) as error:
                call()

            caught.append(error.value)

    host.during = recurse
    drive(session, where)
    assert len(caught) == 1 and isinstance(caught[0], PlanningBusy)
    assert "Do not call a planning tool again" in str(caught[0])
    assert session.proposal is None  # the outer call was not disturbed
    assert session.propose("open the shot").plan.steps  # and planning works again afterwards


def test_pause_preserves_the_plan_without_calling_plugins() -> None:
    """Leave unrelated requests to the host, even when there is no plan."""
    host = Host()
    session = make_session(host)
    assert [] == session.turn(Turn.PAUSE, "something else")
    state = session.tracker.start(_gap_plan())
    session.state = state
    session.turn(Turn.PAUSE, "something else")
    assert session.state is state and state.status is PlanStatus.PAUSED
    assert [] == host.calls


def test_the_guard_clears_after_a_plugin_fails() -> None:
    """Release the session guard after a plugin exception."""

    def fail() -> None:
        raise RuntimeError("the agent stopped")

    host = Host("fill", fail)
    session = make_session(host)
    session.start_plan(_gap_plan())
    assert session.propose("open the shot").plan.steps


def test_mcp_refuses_a_nested_call_quickly_as_a_tool_error() -> None:
    """Return a prompt MCP tool error for a nested request."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from clew.mcp_server import build_server

    host = Host("fill")
    session = make_session(host)
    server = build_server(AuthoringTools(), plan=PlanTools(session))
    seen: list[object] = []

    def call(name: str, args: dict[str, str]) -> object:
        return asyncio.run(server.call_tool(name, args))

    host.during = lambda: seen.extend(
        _in_thread(partial(call, name, args))
        for name, args in (("propose_plan", {"request": "open the shot"}), ("show_plan", {}))
    )
    session.start_plan(_gap_plan())
    assert 2 == len(seen)
    assert all("Do not call a planning tool again" in str(result) for result in seen)


def test_an_unrelated_call_waits_for_a_quick_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    """A user's click during a short lookup gets its turn. It is not mistaken for recursion."""
    monkeypatch.setattr(handoff, "_GRACE", 5.0)
    host = Host("fill")
    session = make_session(host)
    out: list[object] = []
    click = threading.Thread(target=lambda: out.append(session.propose("open the shot")))

    def lookup() -> None:
        click.start()
        time.sleep(0.05)

    host.during = lookup
    session.start_plan(_gap_plan())
    click.join(5)
    assert out and out[0].plan.steps  # type: ignore[attr-defined]


def test_a_plugin_may_read_the_plan_and_use_another_session() -> None:
    """Allow read access and independent sessions during a plugin call."""
    host = Host("fill")
    session, other = make_session(host), make_session(Host())
    seen: list[object] = []

    def look() -> None:
        seen.append(record(PlanTools(session).show_plan()["plan"])["phase"])
        seen.append(other.propose("open the shot").plan.steps)

    host.during = look
    session.start_plan(_gap_plan())
    assert seen[0] == "running" and seen[1]


def test_no_guard_without_a_session() -> None:
    """Avoid imposing session guards on standalone plugin calls."""
    with handoff.outside("clew.plugin.judge"):
        assert make_session(Host()).propose("open the shot")
