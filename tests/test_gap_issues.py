"""Keep the unresolved portion of a mixed request readable at each host boundary."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from checks import record, records
from clew import Fact, GapFillResult, PlanTools, PlanTracker, Step, Target
from clew.planning import Plan, PlannedStep, Planner, StepKind, StepRole
from clew.session import Session
from fakes import FakeDriver


def mixed_tools() -> tuple[PlanTools, FakeDriver]:
    """Build tools for a plan that mixes a guided step and a gap."""
    driver = FakeDriver()
    guided = PlannedStep(
        StepKind.GUIDED,
        StepRole.MATCH,
        "open",
        (0,),
        "demo",
        Step("open", action="open"),
    )
    gaps = tuple(PlannedStep(StepKind.GAP, StepRole.INTENT, "export", (i,)) for i in (1, 2))
    plan = Plan(("open", "export", "export"), (guided, *gaps), 1.0)
    planner = Mock(
        spec=Planner,
        plan_request=lambda *a, **kw: plan,
        lib=SimpleNamespace(scenarios={"demo": None}),
    )
    filler = SimpleNamespace(fill=lambda *a: GapFillResult(False, "Choose a destination"))

    return PlanTools(Session(planner, PlanTracker(driver), filler)), driver


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_uncovered_occurrences_survive_approval_and_clear_individually() -> None:
    """Retain separate uncovered actions until each is resolved."""
    tools, driver = mixed_tools()
    proposal = tools.propose_plan("open and export twice")
    assert [2, 3] == [p["details"]["intent_index"] for p in records(proposal["issues"])]
    assert tools.plan_status()["issues"] == proposal["issues"]
    first = tools.approve_plan()
    assert ["export", "export"] == record(first["plan"])["matching"]["uncovered_intents"]
    assert first["issues"] == tools.show_plan()["issues"] == tools.plan_status()["issues"]
    gap, later = records(first["issues"])
    assert gap["code"] == "gap_unverified" and gap["details"]["detail"] == "Choose a destination"
    assert "skip_if_still_unverified" == gap["details"]["yes_effect"]
    assert 3 == later["details"]["step"]
    assert record(tools.show_plan()["plan"])["gaps"][0]["detail"] == gap["details"]["detail"]
    assert ["export"] == record(tools.answer_plan(True)["plan"])["matching"]["uncovered_intents"]
    assert [] == tools.answer_plan(True)["issues"]
    assert [] == record(tools.show_plan()["plan"])["matching"]["uncovered_intents"]
    assert 1 == len(driver.executed)


def _start_blocked_plan(driver: FakeDriver, required: Fact) -> PlanTools:
    """Start a one-step plan whose step needs `required`, with a filler that fails."""
    step = Step(
        "play",
        action="play",
        requires=frozenset({required}),
        action_target=Target("monitor", "play", "app.Monitor"),
        user_input=True,
    )
    plan = Plan(
        ("play",), (PlannedStep(StepKind.GUIDED, StepRole.MATCH, "play", (0,), "demo", step),), 1.0
    )
    filler = SimpleNamespace(fill=lambda *a: GapFillResult(False))
    session = Session(Mock(spec=Planner), PlanTracker(driver, stepwise=True), filler)
    session.start_plan(plan)

    return PlanTools(session)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_missing_fact_after_detour_identifies_the_action_and_can_recover() -> None:
    """Identify the blocked action and recover its lost prerequisite after a detour."""
    driver = FakeDriver()
    required = Fact.of("selected", version="42")
    tools = _start_blocked_plan(driver, required)
    result = tools.advance_plan()
    (issue,) = records(result["issues"])
    assert "missing_requirement" == issue["code"]
    assert [str(required)] == issue["details"]["missing_facts"]
    assert "app.Monitor" == issue["details"]["target"]["source"]
    assert "recheck_only" == issue["details"]["yes_effect"]
    assert "Skip" not in record(result["plan"])["question"]["text"]
    driver.user(show=["other"], add=[required])
    assert [] == tools.answer_plan(True)["issues"]
    assert not driver.executed
