"""A jump or failed write must not silently authorize a second submission."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from checks import present, record
from clew.model import (
    Fact,
    ObservedState,
    Pin,
    Scenario,
    Step,
    Target,
    WidgetChange,
    WidgetChangeKind,
)
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.plugins import DriverError, StepReceipt
from clew.tracking import (
    EventKind,
    PlanStatus,
    PlanTracker,
    QuestionKind,
    StepProgress,
    TrackerState,
)
from fakes import FakeDriver

TARGET = Target("render", "submit", "host.widgets.RenderPanel")
SUBMIT = Step(
    "submit",
    action="Submit <shot>",
    action_target=TARGET,
    repeatable=False,
    repeat_message="Already submitted <shot>.",
    repeat_confirm="Submit another",
    repeat_confirm_tip="Run again for <shot>.",
)
PANEL = ObservedState(visible=frozenset({"render"}))
JOB = Fact.of("created", job="42")
INSPECT = Step(
    "inspect", look="Inspect job <job>", explanation_target=Target("render", "row[<job>]")
)


class Jobs(FakeDriver):
    """Only the driver knows which job belongs to the original click."""

    def __init__(self, fault: str | None = None) -> None:
        """Fail once at ``fault``, if one is given."""
        super().__init__(PANEL)
        self.fault = fault
        self.receipt: StepReceipt | None = None

    def execute(self, step: Step) -> None:
        """Record the step, failing once if an execute fault is set."""
        self.executed.append(step)

        if self.fault == "execute":
            self.fault = None

            raise DriverError("application error")

    def observe(self) -> ObservedState:
        """Report the screen, failing once if a read fault is set."""
        if self.fault == "before" or (self.fault == "after" and self.executed):
            self.fault = None

            raise DriverError("read failed")

        return self.state

    def lookup_result(
        self, attempt_id: str, step: Step, bindings: dict[str, str]
    ) -> StepReceipt | None:
        """Return the preset receipt."""
        return self.receipt


def plan(*steps: Step) -> Plan:
    """Build a guided plan that runs ``steps`` in order."""
    return Plan(
        tuple(step.id for step in steps),
        tuple(
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.id, (i,), "jobs", step)
            for i, step in enumerate(steps)
        ),
        1.0,
    )


def _restore(state: TrackerState) -> TrackerState:
    return TrackerState.from_dict(json.loads(json.dumps(state.to_dict())))


@pytest.mark.parametrize("stepwise", [False, True])
def test_repeat_after_detour_restoration_and_rejection(stepwise: bool) -> None:
    """Protect a completed action through detours, restoration and rejection."""
    driver = Jobs()
    tracker = PlanTracker(driver, stepwise=stepwise)
    state = tracker.start(plan(SUBMIT), {"shot": "sh10"})
    tracker.run(state)
    assert 1 == len(driver.executed)
    tracker.pause(state)
    state = _restore(state)
    assert present(present(state.steps[0].planned.step).action_target).source == TARGET.source
    tracker.jump(state, 0)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert present(state.question).kind == QuestionKind.CONFIRM_REPEAT
    assert "Already submitted sh10." == present(state.question).text
    assert "Submit another" == state.confirm_label
    token = state.question_id
    state = _restore(state)
    tracker.tick(state)
    assert state.question and state.question.confirm_tip == "Run again for sh10."
    assert state.question_id == token

    with pytest.raises(ValueError, match="question_id"):
        tracker.answer(state, True)

    tracker.answer(state, False, question_id=token)
    assert state.status == PlanStatus.PAUSED
    tracker.resume(state)
    assert state.question_id != token

    with pytest.raises(ValueError, match="question_id"):
        tracker.answer(state, True, question_id=token)

    assert 1 == len(driver.executed)
    current = state.question_id
    tracker.answer(state, True, question_id=current)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 2 == len(driver.executed)
    assert driver.executed[0].attempt_id != driver.executed[1].attempt_id
    assert state.issue is None

    with pytest.raises(ValueError):
        tracker.answer(state, True, question_id=current)

    assert 2 == len(driver.executed)


def test_changed_bindings_and_pin_invalidate_consent() -> None:
    """Invalidate repeat permission when inputs or locks change."""
    driver = Jobs()
    tracker = PlanTracker(driver)
    state = tracker.start(plan(SUBMIT), {"shot": "sh10"})
    tracker.run(state)
    tracker.jump(state, 0)
    state.bindings["shot"] = "sh20"

    with pytest.raises(ValueError, match="changed"):
        tracker.answer(state, True, question_id=state.question_id)

    tracker.tick(state)
    assert present(state.question).confirm_tip is None
    assert state.confirm_label is None and "sh10" not in present(state.question).text
    driver.user(pins=[Pin(TARGET)])
    tracker.answer(state, True, question_id=state.question_id)
    assert present(state.question).kind == QuestionKind.UNPIN
    driver.user(pins=[])
    tracker.answer(state, True)
    assert present(state.question).kind == QuestionKind.CONFIRM_REPEAT
    assert 1 == len(driver.executed)


@pytest.mark.parametrize("fault", ["before", "execute", "after", "missing"])
def test_failed_attempt_survives_status_rechecks_without_redispatch(fault: str) -> None:
    """Keep a failed dispatch visible without retrying it during status polling."""
    driver = Jobs(fault)
    tracker = PlanTracker(driver)
    step = replace(SUBMIT, results_in=frozenset({JOB}), repeatable=True)
    state = tracker.start(plan(step), {"shot": "sh20"})
    tracker.tick(state)
    state = _restore(state)
    assert state.status == PlanStatus.ERROR
    assert "application error" not in str(state.issue)

    if fault == "before":
        assert "observation_failed" == present(state.issue)["code"]
        assert "not_attempted" == present(state.issue)["dispatch"]
        tracker.recheck(state)
        assert not driver.executed and state.issue is None

        return

    if fault == "missing":
        assert [str(JOB)] == present(state.issue)["missing_facts"]
        assert "result_unverified" == present(state.issue)["code"]
    else:
        assert present(state.issue)["failed_operation"] == (
            "execute" if fault == "execute" else "observe"
        )
        assert "outcome_unknown" == present(state.issue)["code"]

    tracker.recheck(state)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert present(state.question).kind == QuestionKind.CONFIRM_RETRY
    assert state.confirm_label is None
    assert present(state.question).confirm_tip is None
    tracker.jump(state, 0)
    tracker.resume(state)
    assert 1 == len(driver.executed)
    driver.user(add=[JOB])
    tracker.recheck(state)
    assert state.to_dict()["status"] == PlanStatus.DONE.value and state.issue is None
    assert 1 == len(driver.executed)


def test_protected_write_requires_attempt_proof_even_with_open_panel_and_old_job() -> None:
    """Require evidence for this write even when an older job is visible."""
    step = replace(
        SUBMIT,
        changes=(WidgetChange(WidgetChangeKind.SHOW, "render"),),
        results_in=frozenset({Fact.of("created", job="<job>")}),
        output_slots=frozenset({"job"}),
    )
    driver = Jobs()
    driver.user(add=[JOB])
    tracker = PlanTracker(driver)
    state = tracker.start(plan(step, INSPECT), {"shot": "sh20"})
    tracker.tick(state)
    assert len(driver.executed) == 1 and present(state.issue)["missing_outputs"] == ["job"]

    with pytest.raises(ValueError, match="uncertain"):
        tracker.jump(state, 1)

    original = present(driver.executed[0].attempt_id)

    for attempt, shot in (("other", "sh20"), (original, "sh30")):
        driver.receipt = StepReceipt(attempt, {"shot": shot}, frozenset({JOB}), {"job": "42"})
        tracker.recheck(state)
        assert (
            present(state.question).kind == QuestionKind.CONFIRM_RETRY
            and "job" not in state.bindings
        )

    driver.receipt = StepReceipt(original, {"shot": "sh20"}, frozenset({JOB}), {"job": "42"})
    (event,) = tracker.recheck(state)
    assert event.outputs == {"job": "42"} and event.reason == "result_reused"
    assert state.question is None and state.current == 1 and len(driver.executed) == 1
    tracker.run(state)
    assert "render/row[42]" == str(driver.executed[-1].explanation_target)
    state = _restore(state)
    tracker.jump(state, 0)
    assert 1 == sum(s.id == "submit" for s in driver.executed)


def test_late_receipt_wins_over_a_confirmed_repeat() -> None:
    """Use a late receipt to prevent an already authorized duplicate."""
    driver = Jobs()
    tracker = PlanTracker(driver)
    state = tracker.start(plan(SUBMIT), {"shot": "sh20"})
    tracker.run(state)
    tracker.jump(state, 0)
    driver.receipt = StepReceipt(
        present(driver.executed[0].attempt_id), {"shot": "sh20"}, frozenset()
    )
    events = tracker.answer(state, True, question_id=state.question_id)
    assert events[0].kind == EventKind.SKIPPED and len(driver.executed) == 1


def test_skips_and_separate_occurrences_do_not_count_as_previous_writes() -> None:
    """Distinguish skipped steps and separate occurrences from a repeat."""
    driver = Jobs()
    tracker = PlanTracker(driver)
    state = tracker.start(plan(SUBMIT, SUBMIT))
    tracker.jump(state, 1)
    assert state.steps[0].progress == StepProgress.SKIPPED
    tracker.jump(state, 0)
    assert 2 == len(driver.executed)
    tracker.run(state)
    assert present(state.question).kind == QuestionKind.CONFIRM_REPEAT


def test_repair_of_completed_action_keeps_its_repeat_guard() -> None:
    """Require permission before repairing a completed protected action."""
    driver = FakeDriver(PANEL)
    submit = replace(SUBMIT, results_in=frozenset({JOB}))
    inspect = replace(INSPECT, requires=frozenset({JOB}))
    tracker = PlanTracker(driver, library={"jobs": Scenario("jobs", (submit, inspect))})
    state = tracker.start(plan(submit, inspect), {"shot": "sh20", "job": "42"})
    tracker.tick(state)
    driver.user(remove=[JOB])
    tracker.run(state)
    assert present(state.question).kind == QuestionKind.CONFIRM_REPEAT
    assert 1 == len(driver.executed)


def test_revision_preserves_uncertainty_without_copying_question() -> None:
    """Carry uncertainty into a revision without reusing a stale prompt."""
    driver = Jobs("after")
    tracker = PlanTracker(driver)
    original = tracker.start(plan(SUBMIT))
    tracker.run(original)
    tracker.recheck(original)
    revised = tracker.start(plan(SUBMIT))
    revised.carry_attempts(original, {})
    tracker.tick(revised)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert revised.question_id and revised.question_id != original.question_id
    assert "outcome_unknown" == record(revised.issue)["code"]
    assert 1 == len(driver.executed)
