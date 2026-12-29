"""Tests for sessions, plan tracking and detours."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from checks import present
from clew import SearchIndex
from clew.model import Fact, ObservedState, Pin, Scenario, Step, Target
from clew.planning import Plan, PlannedStep, Planner, StepKind, StepRole
from clew.plugins import GapFillResult
from clew.session import Session, Turn
from clew.tracking import EventKind, PlanStatus, PlanTracker, QuestionKind, TrackerState
from fakes import FakeDriver


def _unused_planner() -> Planner:
    """Provide a planner for sessions started from an existing plan."""
    library = {"example": Scenario("example", (Step("open", action="Open it"),))}

    return Planner(library, SearchIndex.build(library))


def test_hybrid_session_observes_gap_facts_and_resumes() -> None:
    """Continue a hybrid workflow once the missing facts are observed."""
    first, gap, last = (Fact.of(name) for name in ("first", "gap", "last"))
    facts: set[Fact] = set()
    calls = []

    def execute(step: Step) -> None:
        calls.append(step.id)
        facts.update(step.results_in)

    def fill(wanted: frozenset[Fact], intent: str, pins: object) -> GapFillResult:
        calls.append(intent)
        facts.update(wanted)

        return GapFillResult(True)

    driver = SimpleNamespace(execute=execute, observe=lambda: ObservedState(facts=frozenset(facts)))
    a = Step("first", results_in=frozenset({first}))
    b = Step("last", requires=frozenset({gap}), results_in=frozenset({last}))
    plan = Plan(
        (),
        (
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, "first", (), "example", a),
            PlannedStep(StepKind.GAP, StepRole.INTENT, "fill", (), facts=frozenset({gap})),
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, "last", (), "example", b),
        ),
        0,
    )
    session = Session(_unused_planner(), PlanTracker(driver), SimpleNamespace(fill=fill))
    events = session.start_plan(plan)
    assert present(session.state).status is PlanStatus.DONE
    assert ["first", "fill", "last"] == calls
    assert any(event.kind is EventKind.GAP_FILLED for event in events)


def test_unverified_gap_requires_answer() -> None:
    """Ask the user when a gap fill cannot be verified."""
    driver = SimpleNamespace(observe=ObservedState)
    plan = Plan(
        (),
        (
            PlannedStep(
                StepKind.GAP,
                StepRole.REQUIREMENT,
                "fill",
                (),
                facts=frozenset({Fact.of("missing")}),
            ),
        ),
        0,
    )
    filler = SimpleNamespace(fill=lambda *args: GapFillResult(True))
    session = Session(_unused_planner(), PlanTracker(driver), filler)
    session.start_plan(plan)
    assert present(present(session.state).question).kind is QuestionKind.GAP_UNVERIFIED
    assert not session.advance()
    session.answer(False)
    assert present(session.state).status is PlanStatus.PAUSED
    session.turn(Turn.RESUME)
    session.answer(True)
    assert present(session.state).status is PlanStatus.DONE


def test_gap_verifies_the_bound_fact_even_when_the_agent_reports_failure() -> None:
    """Trust the bound result when observation contradicts a failed fill report."""
    wanted = Fact.of("selected", shot="sh0040")
    facts = {Fact.of("selected", shot="sh0030")}

    def fill(required: frozenset[Fact], _intent: str, _pins: object) -> GapFillResult:
        assert {wanted} == required
        facts.add(wanted)

        return GapFillResult(False, "the agent disconnected after making the selection")

    plan = Plan(
        (),
        (
            PlannedStep(
                StepKind.GAP,
                StepRole.REQUIREMENT,
                "select a shot",
                (),
                facts=frozenset({Fact.of("selected", shot="<shot>")}),
            ),
        ),
        0,
    )
    driver = SimpleNamespace(observe=lambda: ObservedState(facts=frozenset(facts)))
    session = Session(_unused_planner(), PlanTracker(driver), SimpleNamespace(fill=fill))
    events = session.start_plan(plan, {"shot": "sh0040"})
    assert present(session.state).status is PlanStatus.DONE
    assert any(event.kind is EventKind.GAP_FILLED and event.facts == {wanted} for event in events)


def _stitched_shot_plan() -> tuple[Plan, dict[str, Scenario]]:
    """Build a plan across two scenarios that share the ``shot`` slot.

    Returns:
        The stitched plan and the scenarios it was taken from, whose example
        shots differ.

    """
    first = Step("open", action_target=Target("shots", "row[<shot>]"))
    second = Step("review", action_target=Target("versions", "row[<shot>]"))
    scenarios = {
        "open_shot": Scenario("Open", (first,), examples=({"shot": "test0010"},)),
        "review_shot": Scenario("Review", (second,), examples=({"shot": "test0020"},)),
    }
    plan = Plan(
        (),
        (
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, "open", (), "open_shot", first),
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, "review", (), "review_shot", second),
        ),
        0,
    )

    return plan, scenarios


@pytest.mark.parametrize(
    ("bindings", "expected"),
    [({}, "test0010"), ({"shot": "sh0040"}, "sh0040")],
    ids=["first-example", "host-value"],
)
def test_slot_value_stays_consistent_across_scenarios(
    bindings: dict[str, str], expected: str
) -> None:
    """Keep one binding consistent across stitched scenarios."""
    plan, scenarios = _stitched_shot_plan()
    driver = FakeDriver(ObservedState(visible=frozenset({"shots", "versions"})))
    planner = Planner(scenarios, SearchIndex.build(scenarios))
    session = Session(planner, PlanTracker(driver), SimpleNamespace(), use_example_defaults=True)
    session.start_plan(plan, bindings)

    assert [
        f"shots/row[{expected}]",
        f"versions/row[{expected}]",
    ] == [str(step.action_target) for step in driver.executed]


@pytest.mark.parametrize("explicit_gap", [False, True], ids=["runtime-gap", "planned-gap"])
@pytest.mark.parametrize("stepwise", [False, True], ids=["automatic", "stepwise"])
def test_deferred_gap_runs_its_producer_before_retry(explicit_gap: bool, stepwise: bool) -> None:
    """Run the producer before retrying a deferred requirement."""
    ready = Fact.of("exists", ref="<item>")
    indexed = Fact.of("indexed", ref="<item>")
    prepared = Fact.of("prepared", ref="<item>")
    actual_ready = Fact.of("exists", ref="live-item")
    actual_indexed = Fact.of("indexed", ref="live-item")
    actual_prepared = Fact.of("prepared", ref="live-item")
    actual_approved = Fact.of("approved", ref="live-item")
    facts = {Fact.of("exists", ref="older-item")}
    calls = []

    def execute(step: Step) -> None:
        calls.append(step.id)

        if step.id == "approve":
            assert {actual_ready, actual_indexed} <= facts
            facts.add(actual_approved)
        elif step.id == "prepare":
            facts.add(actual_prepared)
        elif step.id == "create":
            assert actual_prepared in facts
            facts.add(actual_ready)
        else:
            pytest.fail(f"Unexpected step: {step.id}")

    def fill(wanted: frozenset[Fact], _intent: str, _pins: object) -> GapFillResult:
        assert {actual_indexed} == wanted
        calls.append("fill")

        if actual_ready not in facts:
            return GapFillResult(False, defer_until=frozenset({actual_ready}))

        facts.add(actual_indexed)

        return GapFillResult(True)

    approve = Step(
        "approve",
        requires=frozenset({indexed}),
        results_in=frozenset({Fact.of("approved", ref="<item>")}),
    )
    prepare = Step("prepare", results_in=frozenset({prepared}))
    create = Step("create", requires=frozenset({prepared}), results_in=frozenset({ready}))
    steps = tuple(
        PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.id, (), "example", step)
        for step in (approve, prepare, create)
    )

    if explicit_gap:
        steps = (
            PlannedStep(
                StepKind.GAP,
                StepRole.REQUIREMENT,
                "index the item",
                (),
                facts=frozenset({indexed}),
            ),
            *steps,
        )

    plan = Plan((), steps, 0, bindings={"item": "live-item"})
    driver = SimpleNamespace(execute=execute, observe=lambda: ObservedState(facts=frozenset(facts)))
    session = Session(
        _unused_planner(), PlanTracker(driver, stepwise=stepwise), SimpleNamespace(fill=fill)
    )
    events = session.start_plan(plan)

    if stepwise:
        for _ in range(5):
            events += session.advance()

    # wanna-split: ignore[WS204]  # the assertions are the test
    assert present(session.state).status is PlanStatus.DONE
    assert present(session.state).path == plan.path
    assert not present(session.state).deferred
    assert ["fill", "prepare", "create", "fill", "approve"] == calls
    assert [EventKind.GAP_DEFERRED, EventKind.GAP_FILLED] == [
        event.kind
        for event in events
        if event.kind in {EventKind.GAP_DEFERRED, EventKind.GAP_FILLED}
    ]


@pytest.mark.parametrize("fill_succeeds", [True, False], ids=["observed-fill", "unverified-fill"])
@pytest.mark.parametrize("explicit_gap", [False, True], ids=["runtime-gap", "planned-gap"])
def test_deferred_gap_waits_for_exact_external_data_across_pause(
    fill_succeeds: bool, explicit_gap: bool
) -> None:
    """Wait for the exact external record even after a pause."""
    ready = Fact.of("exists", ref="future-version")
    wanted = Fact.of("indexed", ref="future-version")
    facts = {Fact.of("exists", ref="older-version")}
    calls = []
    executed = []
    pins: frozenset[Pin] = frozenset()

    def fill(required: frozenset[Fact], intent: str, current_pins: frozenset[Pin]) -> GapFillResult:
        assert {wanted} == required
        calls.append(current_pins)

        if ready not in facts:
            return GapFillResult(False, defer_until=frozenset({ready}))

        if fill_succeeds:
            facts.add(wanted)

        return GapFillResult(True)

    blocked = (
        PlannedStep(StepKind.GAP, StepRole.REQUIREMENT, "index", (), facts=frozenset({wanted}))
        if explicit_gap
        else PlannedStep(
            StepKind.GUIDED,
            StepRole.MATCH,
            "approve",
            (),
            "example",
            Step("approve", requires=frozenset({wanted})),
        )
    )
    cycle = PlannedStep(
        StepKind.GUIDED,
        StepRole.MATCH,
        "create",
        (),
        "example",
        Step("create", requires=frozenset({wanted}), results_in=frozenset({ready})),
    )
    plan = Plan((), (blocked, cycle), 0)
    driver = SimpleNamespace(
        observe=lambda: ObservedState(facts=frozenset(facts), pins=pins),
        execute=lambda step: executed.append(step.id),
    )
    session = Session(_unused_planner(), PlanTracker(driver), SimpleNamespace(fill=fill))
    session.start_plan(plan)
    assert present(session.state).status is PlanStatus.WAITING
    assert present(session.state).question is None
    session.state = TrackerState.from_dict(present(session.state).to_dict())
    session.advance()
    assert [frozenset()] == calls

    if fill_succeeds:
        session.turn(Turn.PAUSE)
        assert session.state.status is PlanStatus.PAUSED

    facts.add(ready)
    pins = frozenset({Pin(Target("dashboard"))})

    if fill_succeeds:
        session.turn(Turn.RESUME)
    else:
        session.advance()

    assert [frozenset(), pins] == calls
    assert not session.state.deferred

    if fill_succeeds:
        assert session.state.status is PlanStatus.DONE
        assert executed == ([] if explicit_gap else ["approve"])
    else:
        # wanna-split: ignore[WS204]  # the assertions are the test
        assert session.state.status is PlanStatus.ASKING
        assert present(present(session.state).question).kind is QuestionKind.GAP_UNVERIFIED
        assert not session.state.steps[1].done
        assert not executed


@pytest.mark.parametrize("refresh_source", ["poll", "sse", "button"])
@pytest.mark.parametrize("auto_continue", [False, True], ids=["manual", "automatic"])
def test_external_save_refresh_and_continuation(refresh_source: str, auto_continue: bool) -> None:
    """Refresh after an external save and continue the waiting workflow."""
    asset = "chair"
    ready = Fact.of("exists", ref="chair-v2")
    indexed = Fact.of("indexed", ref="chair-v2")
    versions = {asset: {"chair-v1"}, "table": set()}
    facts = {Fact.of("exists", ref="chair-v1")}
    executed = []

    def fill(required: frozenset[Fact], intent: str, pins: object) -> GapFillResult:
        assert {indexed} == required

        if ready not in facts:
            return GapFillResult(False, defer_until=frozenset({ready}))

        facts.add(indexed)

        return GapFillResult(True)

    launch = Step("open-blender")
    texture = Step("open-photoshop", requires=frozenset({indexed}))
    plan = Plan(
        (),
        tuple(
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.id, (), "example", step)
            for step in (launch, texture)
        ),
        0,
    )
    driver = SimpleNamespace(
        observe=lambda: ObservedState(facts=frozenset(facts)),
        execute=lambda step: executed.append(step.id),
    )
    session = Session(_unused_planner(), PlanTracker(driver), SimpleNamespace(fill=fill))

    def refresh(changed_asset: str | None) -> None:
        if refresh_source == "sse" and changed_asset != asset:
            return

        facts.update(Fact.of("exists", ref=version) for version in versions[asset])

        if auto_continue and ready in facts:
            session.advance()

    session.start_plan(plan)
    assert present(session.state).status is PlanStatus.WAITING
    versions["table"].add("table-v2")
    refresh(None if refresh_source == "button" else "table")
    session.advance()
    assert present(session.state).status is PlanStatus.WAITING
    assert ["open-blender"] == executed

    versions[asset].add("chair-v2")
    assert ready not in facts
    changed_asset = None if refresh_source == "button" else asset
    refresh(changed_asset)
    assert ready in facts

    if not auto_continue:
        assert present(session.state).status is PlanStatus.WAITING
        assert ["open-blender"] == executed
        session.advance()

    refresh(changed_asset)
    assert present(session.state).status is PlanStatus.DONE
    assert ["open-blender", "open-photoshop"] == executed


def test_deferred_gap_retries_if_data_arrives_during_the_first_attempt() -> None:
    """Retry when the required data appears during the first fill attempt."""
    ready = Fact.of("exists", ref="future-version")
    wanted = Fact.of("indexed", ref="future-version")
    facts = set()

    def fill(*_args: object) -> GapFillResult:
        if ready not in facts:
            facts.add(ready)

            return GapFillResult(False, defer_until=frozenset({ready}))

        facts.add(wanted)

        return GapFillResult(True)

    gap = PlannedStep(StepKind.GAP, StepRole.REQUIREMENT, "index", (), facts=frozenset({wanted}))
    driver = SimpleNamespace(observe=lambda: ObservedState(facts=frozenset(facts)))
    session = Session(_unused_planner(), PlanTracker(driver), SimpleNamespace(fill=fill))
    events = session.start_plan(Plan((), (gap,), 0))
    assert present(session.state).status is PlanStatus.DONE
    assert [
        EventKind.GAP_DEFERRED,
        EventKind.GAP_FILLED,
        EventKind.DONE,
    ] == [event.kind for event in events]
