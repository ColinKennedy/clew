"""C2: bind data slots to real values and replay a scenario through a driver."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.replay import ReplayReport

import pytest
from benchmarks.host_fixture import HOST_ROOT

from clew import Fact, ObservedState, Scenario, Step, Target, load_scenario
from clew.binding import UnboundSlots, bind_scenario, bind_step, slots_of
from clew.plugins import DriverError
from clew.replay import OnProblem, StepStatus, replay
from fakes import FakeDriver, FakeGapFiller

HOST_SCENARIOS = HOST_ROOT / "scenarios"

pytestmark = pytest.mark.skipif(
    not (HOST_SCENARIOS / "open_shot.feature").is_file(),
    reason="host/scenarios not checked out",
)

LOGGED_IN = Fact.of("logged_in")
REAL = {"project": "ORBIT", "shot": "sh0040"}


class LazyDriver(FakeDriver):
    """Applies widget changes but never makes the listed facts true."""

    def __init__(self, state: ObservedState, withheld: set[str]) -> None:
        """Drop facts whose names are in ``withheld`` from every step's results."""
        super().__init__(state)
        self.withheld = withheld

    def execute(self, step: Step) -> None:
        """Run the step without producing its withheld facts."""
        kept = frozenset(f for f in step.results_in if f.name not in self.withheld)
        super().execute(Step(step.id, results_in=kept, changes=step.changes))


@pytest.fixture
def open_shot() -> Scenario:
    """Load the host's ``open_shot`` scenario."""
    return load_scenario(HOST_SCENARIOS / "open_shot.feature")


def _start_driver(scenario: Scenario, *facts: Fact) -> FakeDriver:
    return FakeDriver(ObservedState(visible=scenario.start, facts=frozenset(facts)))


# --------------------------------------------------------------------------- binding


def test_bind_substitutes_everything(open_shot: Scenario) -> None:
    """Substitute bound values throughout the executable step."""
    assert {"project", "shot"} == slots_of(open_shot.steps)
    bound = bind_scenario(open_shot, REAL)
    pick_project, pick_shot = bound.step("pick-project"), bound.step("pick-shot")

    assert {Fact.of("selected", project="ORBIT")} == pick_project.results_in
    assert 'the user picks "ORBIT" in the project picker' == pick_project.action
    assert pick_project.action_target == Target("project_picker", "item[ORBIT]")
    assert {Fact.of("selected", project="ORBIT")} == pick_shot.requires
    assert pick_shot.action_target == Target("shot_list", "row[sh0040]")
    # Wildcards and slot-free steps are left alone.
    assert {Fact.of("selected", version="*")} == bound.step("check-status").requires
    assert not slots_of(bound.steps) and all(not s.slots for s in bound.steps)
    # The original stays a template.
    assert open_shot.step("pick-shot").action_target == Target("shot_list", "row[<shot>]")


def test_bind_from_examples_resolver_and_precedence(open_shot: Scenario) -> None:
    """Apply the correct precedence to explicit, resolved and example values."""
    by_row = bind_scenario(open_shot, example=0)
    assert by_row.step("pick-shot").action_target == Target("shot_list", "row[sh0040]")

    seen: list[frozenset[str]] = []

    def resolver(slots: frozenset[str], scenario: Scenario) -> Mapping[str, str]:
        seen.append(slots)

        return {"shot": "sh0100", "unused": "x"}

    # Explicit values win; the resolver is only asked for what's still unbound.
    bound = bind_scenario(open_shot, {"project": "APOLLO"}, resolver=resolver, example=0)
    assert [frozenset({"shot"})] == seen
    assert bound.step("pick-project").action_target == Target("project_picker", "item[APOLLO]")
    assert bound.step("pick-shot").action_target == Target("shot_list", "row[sh0100]")

    with pytest.raises(IndexError):
        bind_scenario(open_shot, example=5)


def test_unbound_slots_error_lists_them(open_shot: Scenario) -> None:
    """List every missing binding so the host can request them together."""
    with pytest.raises(UnboundSlots) as info:
        bind_scenario(open_shot)

    assert ("project", "shot") == info.value.slots
    assert "<project>, <shot>" in str(info.value)

    with pytest.raises(UnboundSlots) as info:
        bind_scenario(open_shot, {"project": "ORBIT"}, resolver=lambda slots, scenario: {})

    assert ("shot",) == info.value.slots

    with pytest.raises(UnboundSlots):
        bind_step(open_shot.step("pick-shot"), {"project": "ORBIT"})

    driver = _start_driver(open_shot, LOGGED_IN)

    with pytest.raises(UnboundSlots):
        replay(open_shot, driver, {"shot": "sh0040"})

    assert [] == driver.executed  # nothing ran


# --------------------------------------------------------------------------- replay


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_replay_open_shot_end_to_end(open_shot: Scenario) -> None:
    """Replay the entire shot-opening scenario against the simulated UI."""
    driver = _start_driver(open_shot, LOGGED_IN)
    report = replay(open_shot, driver, REAL)

    assert report.ok, str(report)
    assert [o.status for o in report.outcomes] == [StepStatus.OK] * 4
    assert [s.id for s in driver.executed] == [s.id for s in open_shot.steps]
    assert driver.executed[1].action_target == Target("shot_list", "row[sh0040]")
    assert dict(report.bindings) == REAL
    state = driver.observe()
    assert state.has(Fact.of("selected", shot="sh0040"))
    assert state.visible >= {"shot_list", "shot_detail", "version_list", "version_preview"}
    assert report.outcome("pick-shot").after == report.outcome("pick-version").before

    text = str(report)
    assert "project=ORBIT, shot=sh0040: ok (4/4 steps ok)" in text
    assert "pick-version" in text


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_requirement_missing_stops_by_default(open_shot: Scenario) -> None:
    """Stop at an unmet requirement before dispatching the action."""
    driver = _start_driver(open_shot)  # not logged in
    report = replay(open_shot, driver, example=0)

    assert not report.ok
    (first,) = report.outcomes
    assert first.status is StepStatus.REQUIREMENT_MISSING
    assert {LOGGED_IN} == first.missing
    assert ("pick-shot", "pick-version", "check-status") == report.not_run
    assert [] == driver.executed
    text = str(report)
    assert "FAILED (0/4 steps ok)" in text
    assert "missing logged_in()" in text and "not run" in text


def _replay_without_selection(scenario: Scenario) -> ReplayReport:
    """Replay `scenario` against a driver that never reports a selection."""
    state = ObservedState(visible=scenario.start, facts=frozenset({LOGGED_IN}))
    driver = LazyDriver(state, withheld={"selected"})

    return replay(scenario, driver, REAL)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_result_not_reached(open_shot: Scenario) -> None:
    """Report when a step runs without producing its promised result."""
    report = _replay_without_selection(open_shot)

    (first,) = report.outcomes
    assert first.status is StepStatus.RESULT_NOT_REACHED
    assert {Fact.of("selected", project="ORBIT")} == first.missing
    assert "not reached selected(project=ORBIT)" in str(report)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_continue_policy_reports_every_step(open_shot: Scenario) -> None:
    """Preserve per-step diagnostics when replay continues after a failure."""
    state = ObservedState(visible=open_shot.start, facts=frozenset({LOGGED_IN}))
    driver = LazyDriver(state, withheld={"selected"})
    report = replay(open_shot, driver, REAL, on_problem="continue")

    assert report.on_problem is OnProblem.CONTINUE and report.not_run == ()
    assert [
        StepStatus.RESULT_NOT_REACHED,
        StepStatus.REQUIREMENT_MISSING,
        StepStatus.REQUIREMENT_MISSING,
        StepStatus.REQUIREMENT_MISSING,
    ] == [o.status for o in report.outcomes]
    assert {Fact.of("selected", project="ORBIT")} == report.outcome("pick-shot").missing
    # Steps whose requirements were missing were not executed.
    assert ["pick-project"] == [s.id for s in driver.executed]
    assert 4 == len(report.problems)


def test_driver_error(open_shot: Scenario) -> None:
    """Surface driver failure through the replay report."""
    class Broken(FakeDriver):
        def execute(self, step: Step) -> None:
            if step.id == "pick-shot":
                raise DriverError("shot list not responding")

            super().execute(step)

    driver = Broken(ObservedState(visible=open_shot.start, facts=frozenset({LOGGED_IN})))
    report = replay(open_shot, driver, REAL)
    assert [StepStatus.OK, StepStatus.DRIVER_ERROR] == [o.status for o in report.outcomes]
    assert "shot list not responding" == report.outcomes[1].error
    assert "shot list not responding" in str(report)


def test_missing_requirement_hook_seam(open_shot: Scenario) -> None:
    """Let the host resolve a missing prerequisite during replay."""
    driver = _start_driver(open_shot)  # not logged in
    filler = FakeGapFiller(driver)
    calls: list[tuple[str, frozenset[Fact]]] = []

    def on_missing(step: Step, missing: frozenset[Fact], observed: ObservedState) -> bool:
        calls.append((step.id, missing))

        return filler.fill(missing, step.action or step.id, observed.pins).ok

    report = replay(open_shot, driver, REAL, on_missing=on_missing)
    assert report.ok, str(report)
    assert [("pick-project", frozenset({LOGGED_IN}))] == calls
