"""C3: plan tracking by facts, detours, async waits and pins (FakeDriver, ranking fixtures)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.model import Scenario
    from clew.tracking import TrackerEvent


import json
from collections.abc import Collection
from dataclasses import replace
from pathlib import Path

import pytest

from clew import Fact, ObservedState, Pin, PinScope, Step, Target, load_library
from clew.config import RankingConfig
from clew.index import SearchIndex
from clew.model import Placement, WidgetChange, WidgetChangeKind
from clew.planning import Plan, PlannedStep, Planner, StepKind, StepRole
from clew.plugins import DriverError, NoRoom
from clew.replay import replay
from clew.tracking import (
    EventKind,
    GapRequest,
    PlanStatus,
    PlanTracker,
    QuestionKind,
    StepProgress,
    TrackerState,
    TrackingConfig,
    _without_declined,
)
from fakes import FakeDriver, FakeGapFiller

SCENARIOS = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"

LOGGED_IN = Fact.of("logged_in")
START = ObservedState(
    visible=frozenset({"project_picker", "shot_list", "chat"}),
    facts=frozenset({LOGGED_IN}),
)
SHOT_OPEN = ObservedState(
    visible=frozenset({"shot_list", "shot_detail", "chat"}),
    facts=frozenset({LOGGED_IN, Fact.of("selected", project="ORBIT")}),
    selection={"shot": "sh0040"},
)
VERSION = Fact.of("selected", version="v003")
ANY_VERSION = Fact.of("selected", version="*")
RENDERED = Fact.of("finished", job="render")
BINDINGS = {"project": "ORBIT", "shot": "sh0040", "version": "v003"}

SHOW, HIDE, COLLAPSE = WidgetChangeKind.SHOW, WidgetChangeKind.HIDE, WidgetChangeKind.COLLAPSE


@pytest.fixture(scope="module")
def library() -> dict[str, Scenario]:
    return load_library(SCENARIOS)


@pytest.fixture(scope="module")
def planner(library: dict[str, Scenario]) -> Planner:
    return Planner(library, SearchIndex.build(library), RankingConfig(use_meaning=False))


def _kinds(events: list[TrackerEvent]) -> list[EventKind]:
    return [e.kind for e in events]


def _round_trip(state: TrackerState) -> TrackerState:
    restored = TrackerState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert restored == state

    return restored


def _open_shot_plan(planner: Planner) -> Plan:
    result = planner.plan(["pick the project", "open shot sh0040"], START)
    assert [
        "open_shot/pick-project",
        "open_shot/filter-shots",
        "open_shot/open-shot",
    ] == result.path

    return result


def _review_plan(planner: Planner) -> Plan:
    result = planner.plan(["pick version v003", "check its status", "play it"], SHOT_OPEN)
    assert [
        "review_version/pick-version",
        "review_version/read-status",
        "review_version/play-version",
    ] == result.path

    return result


# --------------------------------------------------------------------------- following along


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_following_the_plan_runs_steps_as_written(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Execute an uninterrupted plan in its authored order."""
    driver = FakeDriver(START)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)

    first = tracker.tick(state)
    assert [EventKind.RAN] == _kinds(first)  # one action per tick
    assert "ran: step 1 (open_shot/pick-project)" == str(first[0])

    events = tracker.run(state)
    assert [EventKind.RAN, EventKind.RAN, EventKind.DONE] == _kinds(events)
    assert state.status is PlanStatus.DONE
    assert ["pick-project", "filter-shots", "open-shot"] == [s.id for s in driver.executed]
    # No detour: the authored collapse runs as written. Slots were bound.
    assert (
        WidgetChange(SHOW, "shot_detail"),
        WidgetChange(COLLAPSE, "project_picker"),
    ) == events[1].changes
    assert (Placement("shot_detail", "shot_list"),) == driver.executed[2].placements
    assert "project_picker" in driver.state.collapsed
    assert Fact.of("selected", shot="sh0040") in driver.state.facts
    assert "done: plan done (3 ran)" == str(events[-1])
    assert [] == tracker.tick(state)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_detour_mid_plan_adapts_and_keeps_the_users_layout(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Adapt after a detour without resetting the user's layout."""
    driver = FakeDriver(START)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.tick(state)
    tracker.tick(state)

    # Between turns the user closes the shot list and opens their task list.
    driver.user(hide=["shot_list"], show=["task_list"])
    (event,) = tracker.tick(state)

    assert event.kind is EventKind.ADAPTED
    assert event.step == 2 and event.ref == "open_shot/open-shot"
    # Only what's missing: the action target's widget first (the hint's anchor), then the
    # step's own widget next to it. The authored collapse would undo the user's layout.
    assert (WidgetChange(SHOW, "shot_list"), WidgetChange(SHOW, "shot_detail")) == event.changes
    assert (Placement("shot_detail", "shot_list"),) == driver.executed[-1].placements
    assert (WidgetChange(COLLAPSE, "project_picker"),) == event.dropped
    assert event.executed is not None and event.executed.id == "open-shot"
    assert event.executed.action_target == Target("shot_list", "row[sh0040]")
    assert {"task_list", "project_picker", "shot_detail"} <= driver.state.visible
    assert "project_picker" not in driver.state.collapsed
    assert "adapted to your screen" in str(event) and "left out collapse" in str(event)
    assert state.steps[2].progress is StepProgress.ADAPTED
    assert [EventKind.DONE] == _kinds(tracker.tick(state))


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_restore_the_view_without_repeating_an_already_done_action(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Restore the visible workspace without repeating completed work."""
    driver = FakeDriver(SHOT_OPEN)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_review_plan(planner), BINDINGS)

    # Before the first turn the user picked v003 themselves (the preview isn't open).
    driver.user(show=["version_list"], add=[VERSION])
    (restored,) = tracker.tick(state)
    assert restored.kind is EventKind.RAN and restored.ref == "review_version/pick-version"
    assert (WidgetChange(SHOW, "version_preview"),) == restored.changes
    assert restored.executed is not None
    assert restored.executed.action_target is None and restored.executed.action is None
    assert not restored.executed.results_in
    assert restored.executed.explanation_target == Target("version_preview")
    assert VERSION in driver.state.facts

    assert [EventKind.RAN, EventKind.RAN, EventKind.DONE] == _kinds(tracker.run(state))
    assert ["pick-version", "read-status", "play-version"] == [s.id for s in driver.executed]
    assert [
        StepProgress.RAN,
        StepProgress.RAN,
        StepProgress.RAN,
    ] == [s.progress for s in state.steps]


def test_retry_restores_the_missing_view_after_a_partial_step(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Restore the missing view when retrying a partially completed step."""

    class LimitedRoom(FakeDriver):
        def execute(self, step: Step) -> None:
            if step.id == "pick-version" and not step.allow_moves:
                assert step.action_target is not None
                self.user(add=step.results_in)

                raise NoRoom("version_preview doesn't fit")

            super().execute(step)

    driver = LimitedRoom(SHOT_OPEN)
    driver.user(show=["version_list"])
    tracker = PlanTracker(driver, library=library, stepwise=True)
    review = _review_plan(planner)
    state = tracker.start(replace(review, steps=review.steps[:1]), BINDINGS)

    assert [EventKind.ASKED] == _kinds(tracker.tick(state))
    assert state.question is not None and state.question.kind is QuestionKind.NO_ROOM
    assert VERSION in driver.state.facts and "version_preview" not in driver.state.visible

    assert [EventKind.RAN, EventKind.DONE] == _kinds(tracker.answer(state, True))
    (executed,) = driver.executed
    assert executed.allow_moves and executed.action_target is None
    assert (WidgetChange(SHOW, "version_preview"),) == executed.changes
    assert "version_preview" in driver.state.visible


# API-002: pytest passes the fixture.
# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_navigation_step_skipped_when_a_later_result_already_holds(  # colint: ignore[API-002]
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Skip redundant navigation when the intended destination is already reached."""
    result = planner.plan(["set my task status to WIP"], SHOT_OPEN)
    assert "update_task/open-tasks" == result.path[0]
    driver = FakeDriver(SHOT_OPEN)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(result, {"task": "lighting", "status": "WIP", "shot": "sh0040"})

    # The user already opened the task list and picked their task by hand.
    driver.user(show=["task_list", "task_detail"], add=[Fact.of("selected", task="lighting")])
    events = tracker.tick(state)
    # open-tasks (no results) and the requirement gap for pick-task are passed: pick-task's
    # results already hold.
    assert [
        EventKind.SKIPPED,
        EventKind.SKIPPED,
        EventKind.SKIPPED,
        EventKind.RAN,
    ] == _kinds(events)
    assert "update_task/set-status" == events[-1].ref
    assert Fact.of("status", status="WIP", task="lighting") in driver.state.facts


# --------------------------------------------------------------------------- async waits


def _render_and_review_plan(planner: Planner) -> Plan:
    render = planner.plan(["render the shot", "wait for the render"], SHOT_OPEN)
    review = Step(
        "review-render",
        requires=frozenset({RENDERED}),
        action="the user opens the rendered frames in the player",
        action_target=Target("player", "controls"),
        changes=(WidgetChange(SHOW, "player", "job_monitor"),),
    )
    extra = PlannedStep(
        StepKind.GUIDED, StepRole.MATCH, "review the render", (2,), "custom", review
    )

    return Plan((*render.intents, "review the render"), (*render.steps, extra), render.score)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_async_wait_with_a_detour_then_resume_offer(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Offer to resume when external work finishes during a detour."""
    driver = FakeDriver(SHOT_OPEN, deferred={"finished"})
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_render_and_review_plan(planner))

    events = tracker.run(state)
    assert _kinds(events) == [EventKind.RAN] * 4 + [EventKind.WAITING]
    assert "waiting for finished(job=render)" in str(events[3])
    assert (
        "waiting: step 5 (custom/review-render) waits for finished(job=render)"
    ) == str(events[-1])
    assert state.status is PlanStatus.WAITING and state.waiting_for == {RENDERED}

    # While the render runs the user wanders off: closes the render panel and job monitor,
    # and the host pauses the plan for an unrelated chat request.
    driver.user(hide=["render_panel", "job_monitor"], show=["notes_panel"])
    assert [] == tracker.tick(state)
    tracker.pause(state, "chat detour")
    assert [] == tracker.tick(state)
    assert 4 == len(driver.executed)

    driver.finish()
    (offer,) = tracker.tick(state)
    assert offer.kind is EventKind.RESUME_OFFERED
    assert state.to_dict()["status"] == PlanStatus.OFFERED.value
    assert state.question is not None and state.question.kind is QuestionKind.RESUME_OFFER
    assert (
        "resume_offered: finished(job=render) is true now. Resume at step 5 (custom/review-render)?"
    ) == str(offer)
    state = _round_trip(state)

    # Accepting adapts the step into the current view: the hint's anchor is closed now.
    (resumed,) = tracker.answer(state, True)
    assert resumed.kind is EventKind.RAN  # a closed anchor is the host's placement concern
    assert (WidgetChange(SHOW, "player"),) == resumed.changes
    assert {"notes_panel", "player"} <= driver.state.visible
    assert "job_monitor" not in driver.state.visible  # never snapped back
    assert [EventKind.DONE] == _kinds(tracker.tick(state))


# API-002: pytest passes the fixture.
# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_plan_ending_on_an_async_result_waits_then_finishes(  # colint: ignore[API-002]
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Wait for the final external result before marking the plan complete."""
    driver = FakeDriver(SHOT_OPEN, deferred={"finished"})
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(planner.plan(["render the shot", "wait for the render"], SHOT_OPEN))
    events = tracker.run(state)
    assert _kinds(events)[-1] is EventKind.WAITING
    assert "waiting: all steps done; waiting for finished(job=render)" == str(events[-1])
    assert [] == tracker.tick(state)
    driver.finish()
    assert [EventKind.DONE] == _kinds(tracker.tick(state))


# --------------------------------------------------------------------------- re-satisfy


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_detour_breaking_a_requirement_is_resatisfied_with_a_curated_step(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Repair a lost prerequisite with a curated step after a detour."""
    driver = FakeDriver(SHOT_OPEN)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_review_plan(planner), BINDINGS)
    assert [EventKind.ADAPTED] == _kinds(tracker.tick(state))  # opens the list it needs
    assert VERSION in driver.state.facts

    driver.user(remove=[ANY_VERSION])  # the detour deselected the version
    fill, ran = tracker.tick(state)

    assert fill.kind is EventKind.RESATISFY
    assert (
        "resatisfy: re-satisfy selected(version=*) for step 3 (review_version/read-status) "
        "with curated review_version/pick-version"
    ) == str(fill)
    inserted = state.steps[1]
    assert inserted.planned.role is StepRole.FILL and inserted.fill_for == state.steps[2].key
    assert inserted.planned.step is not None
    assert inserted.planned.step.action_target == Target("version_list", "row[v003]")
    assert ran.kind is EventKind.RAN and ran.step == 1
    assert VERSION in driver.state.facts
    state = _round_trip(state)

    assert [EventKind.RAN, EventKind.RAN, EventKind.DONE] == _kinds(tracker.run(state))
    assert [
        "review_version/pick-version",
        "review_version/pick-version",
        "review_version/read-status",
        "review_version/play-version",
    ] == state.path


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_broken_requirement_without_curated_step_needs_gap_fill(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Request a gap fill when no curated step can repair the requirement."""
    driver = FakeDriver(SHOT_OPEN)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_review_plan(planner), BINDINGS)
    tracker.tick(state)

    # The detour deselects the version and pins the version list: picking it there is out.
    pin = Pin(Target("version_list"))
    driver.user(remove=[ANY_VERSION], pins=[pin])
    (event,) = tracker.tick(state)

    assert event.kind is EventKind.NEEDS_GAP_FILL
    assert state.status is PlanStatus.NEEDS_GAP
    assert event.gap == GapRequest(
        1,
        frozenset({ANY_VERSION}),
        "check its status",
        frozenset({pin}),
        frozenset({ANY_VERSION}),
    )
    assert (
        "needs_gap_fill: step 2 (review_version/read-status) needs a gap fill: "
        "make true selected(version=*) (pins: version_list)"
    ) == str(event)
    assert tracker.tick(state)[0].kind is EventKind.NEEDS_GAP_FILL  # still missing

    # The host's gap filler (C5) selects a version some other way; the tracker verifies.
    driver.user(add=[Fact.of("selected", version="v002")])
    assert [EventKind.RAN] == _kinds(tracker.gap_done(state))
    assert state.to_dict()["status"] == PlanStatus.ACTIVE.value


def _recording_hook_tracker(driver: FakeDriver) -> tuple[PlanTracker, list[GapRequest]]:
    """Build a tracker whose gap hook fills gaps and records every request."""
    filler = FakeGapFiller(driver)
    requests: list[GapRequest] = []

    def hook(request: GapRequest) -> bool:
        requests.append(request)

        return filler.fill(request.facts, request.intent, request.pins).ok

    return PlanTracker(driver, gap_hook=hook), requests  # no library: no curated fills


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_gap_hook_fills_and_verifies(planner: Planner) -> None:
    """Verify the observed state after the host fills a gap."""
    driver = FakeDriver(SHOT_OPEN)
    tracker, requests = _recording_hook_tracker(driver)
    state = tracker.start(_review_plan(planner), BINDINGS)
    tracker.tick(state)
    driver.user(remove=[ANY_VERSION])
    filled, ran = tracker.tick(state)
    assert filled.kind is EventKind.GAP_FILLED and "verified" in str(filled)
    assert ran.kind is EventKind.RAN and ran.ref == "review_version/read-status"
    assert {ANY_VERSION} == requests[0].broken

    failing = PlanTracker(FakeDriver(SHOT_OPEN), gap_hook=lambda request: False)
    other = failing.start(_review_plan(planner), BINDINGS)
    failing.tick(other)
    assert isinstance(failing.driver, FakeDriver)
    failing.driver.user(remove=[ANY_VERSION])
    assert [EventKind.NEEDS_GAP_FILL] == _kinds(failing.tick(other))


# API-002: pytest passes the fixture.
# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_plan_gap_steps(  # colint: ignore[API-002]
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Handle uncovered actions as explicit gaps in the plan."""
    result = planner.plan(["pick version v003", "order a pizza", "write a note"], SHOT_OPEN)
    assert ["review_version/pick-version", "GAP"] == result.path[:2]
    driver = FakeDriver(SHOT_OPEN)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(result, BINDINGS)
    events = tracker.run(state)
    assert [EventKind.ADAPTED, EventKind.NEEDS_GAP_FILL] == _kinds(events)
    assert events[-1].gap is not None and events[-1].gap.facts == frozenset()
    assert "order a pizza" == events[-1].gap.intent
    # Intent-only gaps can't be verified by facts: the host says when it's done.
    events = tracker.gap_done(state)
    assert [EventKind.GAP_FILLED, EventKind.ADAPTED] == _kinds(events)
    assert "gap_filled: step 2 (GAP) filled by the host" == str(events[0])
    # The plan has no open-notes step: write-note shows the notes panel itself, placed with
    # the library's hint for it.
    assert (WidgetChange(SHOW, "notes_panel"),) == events[1].changes
    assert (Placement("notes_panel", "version_preview"),) == driver.executed[-1].placements
    assert state.steps[1].progress is StepProgress.FILLED
    assert [EventKind.RAN, EventKind.DONE] == _kinds(tracker.run(state))


# --------------------------------------------------------------------------- pins


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_pinned_widget_blocking_a_step_asks_and_never_forces(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Ask before proceeding when a required control is pinned."""
    pin = Pin(Target("version_list"))
    driver = FakeDriver(
        replace(SHOT_OPEN, visible=SHOT_OPEN.visible | {"version_list"}, pins=frozenset({pin}))
    )
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_review_plan(planner), BINDINGS)

    (asked,) = tracker.tick(state)
    assert asked.kind is EventKind.ASKED and state.status is PlanStatus.ASKING
    question = state.question
    assert question is not None and question.kind is QuestionKind.UNPIN
    assert (pin,) == question.pins
    assert (
        "asked: step 1 (review_version/pick-version) needs pinned version_list changed "
        "(acts on version_list/row[v003] (pinned version_list); changes selected(version) "
        "shown in version_list (pinned)). Unpin it, or do this step yourself?"
    ) == str(asked)
    _round_trip(state)
    # "Yes" while the pin is still there just asks again: a pin is never overridden.
    assert [EventKind.ASKED] == _kinds(tracker.answer(state, True))
    assert [EventKind.PAUSED] == _kinds(tracker.answer(state, False))
    assert [] == tracker.tick(state)
    assert [] == driver.executed

    driver.user(pins=[])  # the user unpins
    assert [EventKind.RAN] == _kinds(tracker.resume(state))


# API-002: pytest passes the fixture.
def test_layout_pin_is_adapted_around(  # colint: ignore[API-002]
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Adapt the route while keeping a layout pin intact."""
    result = planner.plan(["compare two versions"], SHOT_OPEN)
    assert ["compare_versions/open-versions", "compare_versions/pick-pair"] == result.path
    pins = {Pin(Target("chat"), PinScope.LAYOUT), Pin(Target("shot_detail"), PinScope.LAYOUT)}
    driver = FakeDriver(replace(SHOT_OPEN, pins=frozenset(pins)))
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(result, {"shot": "sh0040", "first": "v002", "second": "v003"})

    opened, compared, done = tracker.run(state)
    # The hint (next to the pinned shot detail) never blocks the step: the host picks the spot.
    assert opened.kind is EventKind.RAN
    assert (WidgetChange(SHOW, "version_list"),) == opened.changes
    # The authored "hide chat" would touch the pinned chat: left out.
    assert compared.kind is EventKind.ADAPTED
    assert (WidgetChange(SHOW, "compare_view"),) == compared.changes
    assert (WidgetChange(HIDE, "chat"),) == compared.dropped
    assert done.kind is EventKind.DONE
    assert "chat" in driver.state.visible

    for step in driver.executed:
        assert all(c.widget not in {"chat", "shot_detail"} for c in step.changes)
        assert all(c.next_to is None for c in step.changes)


# wanna-split: ignore[WS213]  # the pin setup explains the expected question.
def test_collapsed_pinned_target_asks(library: dict[str, Scenario], planner: Planner) -> None:
    """Ask for help when a pin prevents expanding a target."""
    pin = Pin(Target("shot_list"), PinScope.LAYOUT)
    driver = FakeDriver(replace(START, collapsed=frozenset({"shot_list"}), pins=frozenset({pin})))
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.tick(state)  # pick-project
    (asked,) = tracker.tick(state)  # filter-shots acts in the collapsed, pinned shot list
    assert state.question is not None and state.question.kind is QuestionKind.UNPIN
    assert "expand shot_list" in str(asked)


# --------------------------------------------------------------------------- placement hints


def _without_hints(library: dict[str, Scenario]) -> dict[str, Scenario]:
    return {
        name: replace(
            scenario,
            steps=tuple(
                replace(step, changes=tuple(WidgetChange(c.kind, c.widget) for c in step.changes))
                for step in scenario.steps
            ),
        )
        for name, scenario in library.items()
    }


def _run_detour(
    library: dict[str, Scenario], planner: Planner, *, pins: Collection[Pin] = frozenset()
) -> tuple[FakeDriver, TrackerState, list[TrackerEvent]]:
    driver = FakeDriver(replace(START, pins=frozenset(pins)))
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.tick(state)
    tracker.tick(state)
    driver.user(hide=["shot_list"])
    events = tracker.run(state)

    return driver, state, events


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_hint_only_changes_nothing_the_tracker_decides(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Keep placement hints separate from the tracker's execution decisions."""
    hinted = _run_detour(library, planner)
    plain = _run_detour(_without_hints(library), planner)

    def summary(  # colint: ignore[API-002] - the helper hides this lookup from callers
        run: tuple[FakeDriver, TrackerState, list[TrackerEvent]],
    ) -> list[tuple[object, ...]]:
        return [(e.kind, e.message, e.changes, e.dropped) for e in run[2]]

    assert summary(hinted) == summary(plain)
    assert hinted[1].to_dict()["steps"] == plain[1].to_dict()["steps"]
    # Only the host-facing placements differ.
    assert (Placement("shot_detail", "shot_list"),) == hinted[0].executed[-1].placements
    assert () == plain[0].executed[-1].placements


def test_hint_reaches_the_host_even_when_the_widget_is_already_open(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Pass placement information even for a widget already on screen."""
    driver = FakeDriver(replace(START, visible=START.visible | {"shot_detail"}))
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.run(state)
    open_shot = next(s for s in driver.executed if s.id == "open-shot")
    assert (Placement("shot_detail", "shot_list"),) == open_shot.placements
    assert all(c.widget != "shot_detail" for c in open_shot.changes)  # nothing counted


@pytest.mark.parametrize("scope", [PinScope.LAYOUT, PinScope.ALL])
def test_a_hint_next_to_a_pinned_widget_never_blocks(
    library: dict[str, Scenario], planner: Planner, scope: PinScope
) -> None:
    """Allow a placement hint near a pinned widget without disturbing the pin."""
    pin = Pin(Target("shot_list"), scope)
    _, state, events = _run_detour(library, planner, pins={pin})
    # The user's closed, pinned list can't be reopened (a required change): that is the question.
    assert state.question is not None and state.question.kind is QuestionKind.UNPIN
    assert "next to" not in str(events[-1])
    driver2 = FakeDriver(replace(START, pins=frozenset({pin})))
    tracker = PlanTracker(driver2, library=library)
    state2 = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.run(state2)
    assert state2.question is None or "next to" not in state2.question.text

    if scope is PinScope.LAYOUT:
        assert (Placement("shot_detail", "shot_list"),) == driver2.executed[-1].placements


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_no_room_asks_then_a_yes_retries_with_moves_allowed(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Retry with permission to move widgets only after the user agrees."""
    driver = FakeDriver(START)
    refuse = {"on": True}
    real = driver.execute

    def execute(step: Step) -> None:
        if refuse["on"] and step.id == "open-shot" and not step.allow_moves:
            raise NoRoom("shot_detail doesn't fit", ("notes_panel",))

        real(step)

    driver.execute = execute  # type: ignore[method-assign]
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    events = tracker.run(state)
    assert events[-1].kind is EventKind.ASKED
    assert state.question is not None and state.question.kind is QuestionKind.NO_ROOM
    assert "notes_panel" in str(events[-1])
    state = _round_trip(state)
    assert _kinds(tracker.answer(state, True))[0] in (EventKind.RAN, EventKind.ADAPTED)
    assert driver.executed[-1].allow_moves is True
    assert state.approved is None  # the approval covers that one step only


def test_no_room_declined_pauses_without_moving(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Pause without moving controls when the user declines a layout change."""
    driver = FakeDriver(START)

    def execute(step: Step) -> None:
        if step.id == "open-shot":
            raise NoRoom("shot_detail doesn't fit")

        FakeDriver.execute(driver, step)

    driver.execute = execute  # type: ignore[method-assign]
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.run(state)
    assert [EventKind.PAUSED] == _kinds(tracker.answer(state, False))
    assert "shot_detail" not in driver.state.visible


# --------------------------------------------------------------------------- row addresses (F3)


def _run_open_shot(
    library: dict[str, Scenario], planner: Planner
) -> tuple[FakeDriver, TrackerState]:
    """Run the open-shot plan from the start screen."""
    driver = FakeDriver(START)
    tracker = PlanTracker(driver, library=library)
    tracker.run(state := tracker.start(_open_shot_plan(planner), BINDINGS))

    return driver, state


def _run_look_only_step(library: dict[str, Scenario], planner: Planner) -> Step:
    """Run a review plan and give back its step that only shows where to look."""
    result = planner.plan(["pick version v003", "read the status"], SHOT_OPEN)
    driver = FakeDriver(SHOT_OPEN)
    tracker = PlanTracker(driver, library=library)
    tracker.run(tracker.start(result, BINDINGS))

    return next(
        st
        for st in driver.executed
        if st.action_target is None and st.explanation_target is not None
    )


def test_driver_gets_exact_row_addresses_for_every_kind_of_step(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Send the exact row address for each kind of driver operation."""
    driver, state = _run_open_shot(library, planner)
    by_id = {step.id: step for step in driver.executed}
    # action only: the action row, slots filled in, no pixel or index information anywhere
    assert by_id["pick-project"].action_target == Target.parse("project_picker/item[ORBIT]")
    assert by_id["pick-project"].look_target == by_id["pick-project"].action_target
    # combined: action row plus a look target elsewhere
    assert by_id["open-shot"].action_target == Target.parse("shot_list/row[sh0040]")
    assert by_id["open-shot"].explanation_target == Target("shot_detail")
    assert all(
        "<" not in str(t)
        for st in driver.executed
        for t in (st.action_target, st.explanation_target)
        if t
    )
    # look only: no action target; the explanation row is where to scroll without selecting
    look_only = _run_look_only_step(library, planner)
    assert look_only.look_target == look_only.explanation_target
    assert state.to_dict()  # observations stay free of any scroll position
    assert not hasattr(ObservedState(), "scroll")


# --------------------------------------------------------------------------- kept open (F2)


def _before_open_shot(
    library: dict[str, Scenario], planner: Planner, *, kept: Collection[str] = ()
) -> tuple[FakeDriver, PlanTracker, TrackerState]:
    driver = FakeDriver(START)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.tick(state)
    tracker.tick(state)
    driver.state = replace(driver.state, kept_open=frozenset(kept))

    return driver, tracker, state


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_authored_collapse_runs_unless_the_user_keeps_the_widget_open(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Respect the user's decision to keep an authored collapse target open."""
    driver, tracker, state = _before_open_shot(library, planner)
    (event,) = tracker.tick(state)
    assert WidgetChange(COLLAPSE, "project_picker") in event.changes
    assert "project_picker" in driver.state.collapsed

    driver, tracker, state = _before_open_shot(library, planner, kept={"project_picker"})
    (event,) = tracker.tick(state)
    assert event.kind is EventKind.RAN
    assert (WidgetChange(SHOW, "shot_detail"),) == event.changes  # optional collapse declined
    assert "project_picker" not in driver.state.collapsed
    assert driver.executed[-1].changes == event.changes  # not even sent to the host


def test_declined_collapse_is_not_counted_or_asked_about(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Avoid counting or prompting again for a declined collapse."""
    driver = FakeDriver(START)
    tracker = PlanTracker(driver, TrackingConfig(ask_threshold=1), library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.tick(state)
    tracker.tick(state)
    driver.user(hide=["shot_detail"])
    driver.state = replace(driver.state, kept_open=frozenset({"project_picker"}))
    # 1 counted change (the declined collapse is not counted): within the threshold
    assert _kinds(tracker.tick(state)) in ([EventKind.RAN], [EventKind.ADAPTED])
    assert state.question is None


def test_declining_leaves_a_targets_own_changes_to_the_normal_rules(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Keep target-specific changes subject to normal safeguards after a refusal."""
    step = Step(
        id="s",
        action_target=Target("project_picker", "item"),
        changes=(WidgetChange(COLLAPSE, "project_picker"), WidgetChange(HIDE, "chat")),
    )
    observed = replace(START, kept_open=frozenset({"project_picker", "chat"}))
    kept = _without_declined(step, observed)
    # the target's own collapse is the author's explicit choice; only the chat hide is declined
    assert (WidgetChange(COLLAPSE, "project_picker"),) == kept.changes


# --------------------------------------------------------------------------- adapt vs ask


def test_adapt_versus_ask_threshold(library: dict[str, Scenario], planner: Planner) -> None:
    """Ask before a large layout change while adapting small changes automatically."""

    def detoured(threshold: int) -> tuple[FakeDriver, PlanTracker, TrackerState]:
        driver = FakeDriver(START)
        tracker = PlanTracker(driver, TrackingConfig(ask_threshold=threshold), library)
        state = tracker.start(_open_shot_plan(planner), BINDINGS)
        tracker.tick(state)
        tracker.tick(state)
        driver.user(hide=["shot_list"])

        return driver, tracker, state

    _, tracker, state = detoured(2)
    assert [EventKind.ADAPTED] == _kinds(tracker.tick(state))  # 2 changes: within threshold

    driver, tracker, state = detoured(1)
    (asked,) = tracker.tick(state)
    assert asked.kind is EventKind.ASKED
    assert state.question is not None and state.question.kind is QuestionKind.RESUME
    assert (
        "asked: Resume at step 3 (open_shot/open-shot)? It needs 2 widget change(s): "
        "show shot_list, show shot_detail."
    ) == str(asked)
    assert 2 == len(driver.executed)
    # Still asking on the next turn; "no" pauses; resuming asks again.
    assert [EventKind.ASKED] == _kinds(tracker.tick(state))
    assert [EventKind.PAUSED] == _kinds(tracker.answer(state, False))
    assert [EventKind.ASKED] == _kinds(tracker.resume(state))
    state = _round_trip(state)
    # "Yes" approves the change for that step.
    assert [EventKind.ADAPTED] == _kinds(tracker.answer(state, True))
    assert state.approved is None
    assert 3 == len(driver.executed)


# --------------------------------------------------------------------------- state and API


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_state_round_trip_mid_plan_continues_in_a_new_tracker(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Resume from serialized progress in a fresh tracker."""
    driver = FakeDriver(SHOT_OPEN, deferred={"finished"})
    state = PlanTracker(driver, library=library).start(_render_and_review_plan(planner))
    assert _round_trip(state).steps == state.steps
    PlanTracker(driver, library=library).run(state)
    assert state.status is PlanStatus.WAITING

    text = json.dumps(state.to_dict())
    restored = TrackerState.from_dict(json.loads(text))
    assert restored == state
    assert restored.steps[4].planned.step == state.steps[4].planned.step

    driver.finish()
    fresh = PlanTracker(driver, library=library)  # e.g. the next chat turn
    assert [EventKind.RESUME_OFFERED] == _kinds(fresh.tick(restored))
    assert [EventKind.RAN] == _kinds(fresh.answer(restored, True))
    assert [EventKind.DONE] == _kinds(fresh.tick(restored))

    with pytest.raises(ValueError, match="version"):
        TrackerState.from_dict({**state.to_dict(), "version": 99})


def test_state_str_shows_progress(library: dict[str, Scenario], planner: Planner) -> None:
    """Include current progress in the readable tracker state."""
    driver = FakeDriver(START)
    tracker = PlanTracker(driver, library=library)
    state = tracker.start(_open_shot_plan(planner), BINDINGS)
    tracker.tick(state)
    assert [
        "Plan: 1/3 steps done, active",
        "   1. ran      open_shot/pick-project",
        " > 2. pending  open_shot/filter-shots",
        "   3. pending  open_shot/open-shot",
    ] == str(state).splitlines()


def test_tracking_config() -> None:
    """Round-trip tracker settings and reject invalid configuration keys."""
    config = TrackingConfig.from_mapping({"ask_threshold": 5, "async_facts": ["finished", "x"]})
    assert ("finished", "x") == config.async_facts
    assert TrackingConfig.from_mapping(config.to_dict()) == config

    with pytest.raises(ValueError, match="unknown"):
        TrackingConfig.from_mapping({"ask_treshold": 2})

    with pytest.raises(ValueError):
        TrackingConfig(ask_threshold=-1)


def test_answer_without_question_and_driver_errors(planner: Planner) -> None:
    """Handle unsolicited answers and failed driver operations safely."""

    class Broken(FakeDriver):
        def execute(self, step: Step) -> None:
            raise DriverError("app crashed")

    tracker = PlanTracker(Broken(START))
    state = tracker.start(_open_shot_plan(planner), BINDINGS)

    with pytest.raises(ValueError, match="no open question"):
        tracker.answer(state, True)

    (error,) = tracker.tick(state)
    assert error.kind is EventKind.ERROR and state.status is PlanStatus.ERROR
    assert "error: step 1 (open_shot/pick-project) failed: app crashed" == str(error)
    assert state.steps[0].progress is StepProgress.PENDING


# --------------------------------------------------------------------------- shared helpers (F1/F4)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_with_placements_moves_hints_out_of_the_changes() -> None:
    """Separate placement advice from executable widget changes."""
    step = Step(
        id="s",
        changes=(
            WidgetChange(SHOW, "shot_detail", "shot_list"),
            WidgetChange(HIDE, "chat", "ignored"),
            WidgetChange(SHOW, "notes"),
        ),
    )
    plain = step.with_placements()
    assert (
        WidgetChange(SHOW, "shot_detail"),
        WidgetChange(HIDE, "chat"),
        WidgetChange(SHOW, "notes"),
    ) == plain.changes
    assert (Placement("shot_detail", "shot_list"),) == plain.placements  # only a show has one
    assert plain.with_placements() == plain  # idempotent


# API-002: pytest passes the fixture.
def test_replay_hands_the_driver_placements_not_hinted_changes(  # colint: ignore[API-002]
    library: dict[str, Scenario],
) -> None:
    """Deliver placement hints to replay drivers through the placement field."""
    driver = FakeDriver(START)
    replay(library["open_shot"], driver, example=0)
    shown = next(s for s in driver.executed if s.id == "open-shot")
    assert (Placement("shot_detail", "shot_list"),) == shown.placements
    assert all(c.next_to is None for s in driver.executed for c in s.changes)


def test_pin_conflicts_names_layout_and_content_pins_on_the_live_ui(
    library: dict[str, Scenario], planner: Planner
) -> None:
    """Identify live layout and content pins that block the requested change."""
    tracker = PlanTracker(FakeDriver(START), library=library)
    step = Step(
        id="s",
        action_target=Target.parse("shot_list/row[sh0040]"),
        changes=(WidgetChange(COLLAPSE, "project_picker"),),
    )
    assert [] == tracker.pin_conflicts(step, START)
    layout = replace(START, pins=frozenset({Pin(Target("project_picker"), PinScope.LAYOUT)}))
    assert any("project_picker" in reason for reason in tracker.pin_conflicts(step, layout))
    hint_only = Step(id="h", changes=(WidgetChange(SHOW, "shot_detail", "shot_list"),))
    pinned_anchor = replace(START, pins=frozenset({Pin(Target("shot_list"), PinScope.LAYOUT)}))
    assert [] == tracker.pin_conflicts(hint_only, pinned_anchor)  # a hint alone never conflicts


def test_old_observed_state_without_kept_open_still_works() -> None:
    """Accept older observations that omit the kept-open widget set."""
    assert ObservedState().kept_open == frozenset()
    assert {"a"} == replace(START, kept_open=frozenset({"a"})).kept_open
