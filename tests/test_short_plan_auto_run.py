"""Tests for running short plans without asking first."""

from collections.abc import Sequence

import pytest

from checks import records
from clew import Fact, PlanTools
from clew.authoring import ToolFailure
from clew.index import SearchIndex
from clew.model import Scenario, Step
from clew.planning import Planner
from clew.session import Session, Turn
from clew.tracking import PlanTracker
from fakes import FakeDriver, FakeGapFiller

OPENED = Fact.of("opened")
CONFIRMED = Fact.of("confirmed")
OPEN = Step(
    "open",
    action="Open project",
    phrases=("open project",),
    results_in=frozenset({OPENED}),
)
CONFIRM = Step(
    "confirm",
    action="Confirm project",
    phrases=("confirm project",),
    requires=frozenset({OPENED}),
    results_in=frozenset({CONFIRMED}),
    user_input=True,
)


def setup(steps: Sequence[Step], *, stepwise: bool = True) -> tuple[PlanTools, FakeDriver]:
    """Build planning tools over one scenario made of ``steps``."""
    library = {"project": Scenario("Manage project", tuple(steps))}
    driver = FakeDriver()

    return PlanTools(
        Session(
            Planner(library, SearchIndex.build(library)),
            PlanTracker(driver, stepwise=stepwise),
            FakeGapFiller(driver),
        ),
        response_version=1,
    ), driver


def test_auto_run_default_and_session_override() -> None:
    """Distinguish the default automatic limit from a session override."""
    tools, driver = setup([OPEN, CONFIRM])
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "done" == tools.propose_plan("open project")["status"]
    assert ["open"] == [step.id for step in driver.executed]
    assert "proposal" == tools.propose_plan("open project then confirm project")["phase"]
    tools.configure_auto_run(0)
    assert tools.propose_plan("open project")["auto_started"] is False
    fresh, _ = setup([OPEN])
    assert fresh.propose_plan("open project")["auto_started"] is True

    with pytest.raises(ToolFailure, match="non-negative integer"):
        tools.configure_auto_run(-1)


@pytest.mark.parametrize("stepwise", [False, True])
def test_auto_run_stops_for_personal_action_and_resumes_after_pause(stepwise: bool) -> None:
    """Pause for user input and resume automatic execution after a pause."""
    tools, driver = setup([OPEN, CONFIRM], stepwise=stepwise)
    tools.configure_auto_run(2)
    result = tools.propose_plan("open project then confirm project")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert result["auto_started"] is True
    assert "active" == result["status"]
    assert "waiting" == [event["kind"] for event in records(result["events"])][-1]
    assert ["open"] == [step.id for step in driver.executed]
    tools.session.turn(Turn.PAUSE)
    driver.user(add=[CONFIRMED], show=["another-view"])
    tools.session.turn(Turn.RESUME)
    assert "done" == tools.show_plan()["status"]
    assert ["open"] == [step.id for step in driver.executed]


def test_auto_run_completes_multiple_steps_when_no_input_is_needed() -> None:
    """Finish consecutive automatic steps without unnecessary prompts."""
    tools, driver = setup(
        [
            OPEN,
            Step(
                "inspect",
                look="Inspect project",
                phrases=("inspect project",),
                requires=frozenset({OPENED}),
            ),
        ]
    )
    tools.configure_auto_run(2)
    result = tools.propose_plan("open project then inspect project")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert result["auto_started"] is True
    assert "done" == result["status"]
    assert ["open", "inspect"] == [step.id for step in driver.executed]


@pytest.mark.parametrize("configured", [False, True])
def test_run_through_on_approval_stops_at_input(configured: bool) -> None:
    """Stop approved continuous execution at the first required input."""
    tools, driver = setup([OPEN, CONFIRM])
    request = "open project then confirm project"
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "proposal" == tools.propose_plan(request)["phase"]
    assert [] == tools.approve_plan()["events"]
    assert not driver.executed

    tools.configure_run_on_approve(configured)
    assert "proposal" == tools.propose_plan(request)["phase"]
    result = tools.approve_plan(run_through=None if configured else True)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert result["requires_user_input"]
    assert 2 == result["current_step"]
    assert ["open"] == [step.id for step in driver.executed]

    assert "proposal" == tools.propose_plan(request)["phase"]
    assert [] == tools.approve_plan(run_through=False)["events"]


def test_run_through_approval_preserves_revised_progress() -> None:
    """Keep completed work when approving a revised continuous run."""
    inspect = Step("inspect", look="Inspect project", phrases=("inspect project",))
    tools, driver = setup([OPEN, inspect])
    assert "proposal" == tools.propose_plan("open project then inspect project")["phase"]
    tools.approve_plan()
    tools.advance_plan()
    tools.session.turn(Turn.PAUSE)
    tools.revise_plan([])
    assert "done" == tools.approve_plan(run_through=True)["status"]
    assert ["open", "inspect"] == [step.id for step in driver.executed]


def test_denied_plan_revision_is_new_and_reapproval_restores_progress_after_a_pause() -> None:
    """Restore prior progress when reapproving a denied plan after a pause."""
    # wanna-split: ignore[WS201]  # one scripted session, read in order
    inspect = Step("inspect", look="Inspect project", phrases=("inspect project",))
    tools, driver = setup([OPEN, inspect])
    request = "open project then inspect project"
    tools.propose_plan(request)
    tools.approve_plan()
    tools.advance_plan()
    denial = tools.deny_plan()
    denied_id = denial["denied_plan"]
    assert isinstance(denied_id, int)

    for result in (denial, tools.show_plan(), tools.plan_status()):
        issue = records(result["issues"])[0]
        assert issue["code"] == "plan_denied" and issue["next"] == "stop"
        assert issue["denied_plan"] == denied_id

    assert "none" == tools.show_plan()["phase"]

    with pytest.raises(ToolFailure, match="before advancing"):
        tools.advance_plan()

    assert ["open"] == [step.id for step in driver.executed]

    driver.user(show=["another-view"])
    result = tools.revise_plan([], revised_intents=["open project", "inspect project"])
    assert result["revision_applied"] and result["revision"] == 0
    assert all(step["progress"] == "pending" for step in records(tools.show_plan()["steps"]))
    assert ["open"] == [step.id for step in driver.executed]

    tools.reapprove_plan(denied_id)
    reopened = tools.show_plan()
    assert not any(i["code"] == "plan_denied" for i in records(reopened["issues"]))
    assert reopened["reapproved_plan"] == denied_id
    assert reopened["current_step"] == 2 and records(reopened["steps"])[0]["progress"] == "ran"
    revised = tools.revise_plan([], revised_intents=["open project", "inspect project"])
    assert revised["revision_applied"] and revised["revision"] == 1
    assert "ran" == records(tools.show_plan()["steps"])[0]["progress"]
    tools.approve_plan()
    assert "done" == tools.advance_plan()["status"]
    assert ["open", "inspect"] == [step.id for step in driver.executed]

    with pytest.raises(ToolFailure, match="No denied plan"):
        tools.reapprove_plan(denied_id)

    assert ["open", "inspect"] == [step.id for step in driver.executed]
