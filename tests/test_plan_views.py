"""UI history belongs to the live host. The agent uses only planning tools."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from clew.planning import Planner

if TYPE_CHECKING:
    from clew.model import Step
    from clew.planning import Plan


import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest

from clew import Fact, ObservedState, Pin, PlanTools, Target, WidgetChangeKind
from clew.authoring import AuthoringTools, ToolFailure
from clew.model import Scenario, WidgetChange
from clew.plugins import GapFillResult
from clew.session import Session, Turn
from clew.tracking import PlanTracker
from test_plan_review import chain_plan, facts_driver


class Views:
    """Fake view provider that saves and restores named views."""

    def __init__(self) -> None:
        """Start on the ``start`` view with nothing saved."""
        self.current = "start"
        self.saved: dict[str, str] = {}
        self.pinned = False
        self.offline = False
        self.count = 0

    def capture_view(self) -> str:
        """Save the current view and return a private handle for it."""
        if self.offline:
            raise ConnectionError

        self.count += 1
        handle = f"private-{self.count}"
        self.saved[handle] = self.current

        return handle

    def restore_view(self, handle: str) -> None:
        """Return to a saved view, failing if pinned, offline or expired."""
        # wanna-split: ignore[WS204]  # these failure modes are the fake
        if self.pinned:
            raise ValueError("View is pinned")

        if self.offline:
            raise ConnectionError

        if handle not in self.saved:
            raise ValueError("Expired view")

        self.current = self.saved[handle]

    def release_view(self, handle: str) -> None:
        """Forget a saved view."""
        del self.saved[handle]


def setup_plan(
    views: Views | None,
    *,
    stepwise: bool = True,
    plan: Plan | None = None,
    preview: Callable[[Step], None] | None = None,
    explain: Callable[[bool], None] | None = None,
) -> tuple[PlanTools, set[Fact], list[str], list[set[Fact]]]:
    """Build stepwise tools over a chain plan, logging runs and gap fills."""
    plan = plan or chain_plan()
    scenario = Scenario("chain", tuple(s.step for s in plan.steps if s.step))
    planner = SimpleNamespace(
        plan_request=lambda *_, **_kwargs: plan, lib=SimpleNamespace(scenarios={"chain": scenario})
    )
    facts: set[Fact] = set()
    driver, ran = facts_driver(facts)
    execute = driver.execute

    def run(step: Step) -> None:
        execute(step)

        if views:
            views.current = step.id

    driver.execute = run
    requests = []

    def fill(wanted: frozenset[Fact], intent: str, pins: object) -> GapFillResult:
        requests.append(set(wanted))
        facts.update(wanted)

        return GapFillResult(True)

    session = Session(
        cast(Planner, planner),
        PlanTracker(driver, stepwise=stepwise),
        SimpleNamespace(fill=fill),
        views=views,
        preview=preview,
        explain=explain,
    )

    return PlanTools(session, response_version=1), facts, ran, requests


@pytest.mark.parametrize("enabled", [False, True])
def test_mcp_only_adapts_after_wandering_without_a_detour_command(enabled: bool) -> None:
    """Adapt to observed UI changes even without an explicit detour command."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from clew.mcp_server import build_server

    views = Views() if enabled else None
    tools, facts, ran, requests = setup_plan(views)
    server = build_server(AuthoringTools(), plan=tools)
    name = "restore_plan_view"
    assert (name in {t.name for t in tools.definitions()}) == enabled
    assert (name in {t.name for t in asyncio.run(server.list_tools())}) == enabled

    def call(tool: str, **args: object) -> dict[str, object]:
        response = asyncio.run(server.call_tool(tool, args))
        assert hasattr(response, "structured_content")
        result = response.structured_content
        assert isinstance(result, dict)
        assert "private-" not in str(result)

        return cast("dict[str, object]", result)

    call("propose_plan", request="walk")
    call("approve_plan")

    for _ in range(3):
        call("advance_plan")

    if views:
        views.current = "elsewhere"

    shown = call("show_plan")
    assert 4 == shown["current_step"]

    if views:
        assert [0, 1, 2, 3] == shown["saved_views"]
        assert 4 == call(name, step=0)["current_step"]
        assert "start" == views.current
        assert call(name, step=3)["steps"] == shown["steps"]
        assert "sc" == views.current
        views.current = "elsewhere again"
    else:
        assert "saved_views" not in shown

    facts.clear()
    call("advance_plan")
    assert [{Fact.of("c")}] == requests
    assert ["sa", "sb", "sc"] == ran
    call("advance_plan")
    assert ["sa", "sb", "sc", "sd"] == ran


def test_capture_between_automatic_steps_and_release() -> None:
    """Capture each automatic step's view and release obsolete snapshots."""
    views = Views()
    tools, _, ran, _ = setup_plan(views, stepwise=False)
    tools.session.start_plan(chain_plan())
    assert ["start", *ran] == list(views.saved.values())
    assert 4 == len(ran)
    tools.call("restore_plan_view", {"step": 2})
    assert "sb" == views.current
    tools.session.start_plan(chain_plan())
    assert "private-1" not in views.saved
    tools.session.turn(Turn.ABANDON)
    assert not views.saved


def test_jump_failures_and_session_isolation() -> None:
    """Reject inaccessible views and isolate saved handles by session."""
    views = Views()
    tools, facts, _, _ = setup_plan(views)
    other, _, _, _ = setup_plan(Views())
    facts.add(Fact.of("b"))
    tools.session.start_plan(chain_plan())
    tools.continue_at_step(3)
    assert [0, 3] == tools.show_plan()["saved_views"]

    for target, number in [(other, 3), (tools, 2), (tools, -1), (tools, 5)]:
        with pytest.raises(ToolFailure, match="No saved view"):
            target.restore_plan_view(number)

    before = tools.show_plan()
    views.pinned = True

    with pytest.raises(ToolFailure, match="pinned"):
        tools.restore_plan_view(0)

    views.pinned = False
    views.offline = True

    with pytest.raises(ToolFailure, match="could not restore"):
        tools.restore_plan_view(0)

    assert tools.show_plan() == before
    tools.advance_plan()
    assert [0, 3] == tools.show_plan()["saved_views"]
    assert Fact.of("d") in facts
    tools.session.views.clear()
    assert not views.saved


def test_capture_failure_and_expired_handle_do_not_block_execution() -> None:
    """Let execution continue when view capture or restoration is unavailable."""
    views = Views()
    tools, _, ran, _ = setup_plan(views)
    views.offline = True
    tools.session.start_plan(chain_plan())
    views.offline = False
    tools.advance_plan()
    assert [1] == tools.show_plan()["saved_views"]
    views.saved.clear()

    with pytest.raises(ToolFailure, match="Expired view"):
        tools.restore_plan_view(1)

    tools.advance_plan()
    tools.session.views.clear()
    assert ["sa", "sb"] == ran
    assert not views.saved


def _walked_chain(views: Views) -> tuple[PlanTools, set[Fact]]:
    """Start the chain plan and advance through three of its steps."""
    tools, facts, _, _ = setup_plan(views)
    tools.session.start_plan(chain_plan())

    for _ in range(3):
        tools.advance_plan()

    return tools, facts


def test_backwards_jump_invalidates_later_views() -> None:
    """Discard stale future snapshots after navigating back."""
    views = Views()
    tools, facts = _walked_chain(views)

    facts.clear()
    tools.continue_at_step(1)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [0, 1] == tools.show_plan()["saved_views"]
    assert ["start", "sa"] == list(views.saved.values())
    assert "private-2" not in views.saved


def test_sessions_with_identical_handle_names_are_independent() -> None:
    """Isolate sessions even when their providers reuse handle names."""
    left, right = Views(), Views()
    left.current, right.current = "left", "right"
    a, b = (setup_plan(v)[0] for v in (left, right))

    for tools in (a, b):
        tools.session.start_plan(chain_plan())
        tools.advance_plan()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda t: t.restore_plan_view(0), [a, b]))

    assert [2, 2] == [result["current_step"] for result in results]
    assert (left.current, right.current) == ("left", "right")


def _chain_plan_with_detour_step() -> Plan:
    """Make the first chain step show details and hide the detour widget."""
    plan = chain_plan()
    first, *rest = plan.steps
    assert first.step
    step = replace(
        first.step,
        action_target=Target("details"),
        changes=(WidgetChange(WidgetChangeKind.HIDE, "detour"),),
    )
    plan = replace(plan, steps=(replace(first, step=step), *rest))

    return plan


def test_step_preview_adapts_after_a_detour_and_restores_the_first_view() -> None:
    """Adapt a new preview to the live UI while retaining the original view."""
    views = Views()
    previews = []
    plan = _chain_plan_with_detour_step()

    def preview(step: Step) -> None:
        previews.append(step)
        views.current += "/details"

    tools, facts, ran, _ = setup_plan(views, plan=plan, preview=preview)
    observed = ObservedState(visible=frozenset({"detour"}))
    object.__setattr__(tools.session.tracker.driver, "observe", lambda: observed)
    tools.propose_plan("walk")

    with pytest.raises(ToolFailure, match="View this step"):
        tools.restore_step_view(1)

    views.current = "wandered"
    shown = tools.view_plan_step(1)
    assert shown["viewed_steps"] == [1] and shown["phase"] == "proposal"
    assert (WidgetChange(WidgetChangeKind.SHOW, "details"),) == previews[-1].changes
    assert not previews[-1].results_in and not ran and not facts

    tools.approve_plan()
    views.current = "elsewhere"
    observed = ObservedState(visible=frozenset({"details", "elsewhere"}))
    assert [0] == tools.view_plan_step(1)["saved_views"]
    assert not previews[-1].changes and views.current == "elsewhere/details"
    assert 1 == tools.restore_step_view(1)["current_step"]
    assert "wandered/details" == views.current
    assert not ran and not facts

    observed = ObservedState(pins=frozenset({Pin(Target("details"))}))

    with pytest.raises(ToolFailure, match="details"):
        tools.view_plan_step(1)

    tools.session.turn(Turn.ABANDON)
    assert not views.saved


@pytest.mark.parametrize("detour", ["same shot", "different shot", "pinned row", "record update"])
def test_viewing_a_completed_step_only_reapplies_a_compatible_selection(detour: str) -> None:
    """Reapply a completed selection only when the current context allows it."""
    plan = chain_plan()
    planned = plan.steps[0]
    assert planned.step is not None
    shot = Fact.of("selected", shot="sh0060")
    result = Fact.of("selected", version="v002")
    results = {result}

    if detour == "record update":
        results.add(Fact.of("status", version="v002", status="approved"))

    row = Target("version_list", "row[v002]")
    step = replace(
        planned.step,
        action_target=row,
        explanation_target=Target("version_preview"),
        requires=frozenset({Fact.of("selected", shot="*")}),
        results_in=frozenset(results),
    )
    plan = replace(plan, steps=(replace(planned, step=step, guard={"shot": "sh0060"}),))
    previews: list[Step] = []
    tools, facts, ran, _ = setup_plan(Views(), plan=plan, preview=previews.append)
    pins: set[Pin] = set()
    object.__setattr__(
        tools.session.tracker.driver,
        "observe",
        lambda: ObservedState(
            visible=frozenset({"version_list", "version_preview"}),
            facts=frozenset(facts),
            pins=frozenset(pins),
        ),
    )
    facts.add(shot)
    tools.propose_plan("walk")
    tools.view_plan_step(1)
    assert not ran
    tools.approve_plan()
    tools.advance_plan()
    completed = tools.show_plan()
    assert completed["status"] == "done" and result in facts

    facts.difference_update(results)

    if detour == "different shot":
        facts.remove(shot)
        facts.add(Fact.of("selected", shot="sh0040"))

    if detour == "pinned row":
        pins.add(Pin(row))

    for _ in range(2):
        shown = tools.view_plan_step(1)
        assert shown["steps"] == completed["steps"]
        assert shown["status"] == "done" and not previews[-1].results_in

    assert len(ran) == (2 if detour == "same shot" else 1)
    assert (result in facts) == (detour == "same shot")
