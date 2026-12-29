"""Delegated record choices through the planner, session and planning tools."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from checks import record, records
from clew import (
    Fact,
    ObservedState,
    PhraseResolution,
    Pin,
    Planner,
    PlanTools,
    PlanTracker,
    RankingConfig,
    Scenario,
    SearchIndex,
    SlotFillResult,
    Step,
    Target,
    ToolFailure,
)
from clew.forms import PlanForms
from clew.session import Session
from fakes import FakeDriver, FakeReasoner

REQUEST = "I want you to pick a shot, any shot, and open its latest version"
# The complete requests authored for open_shot/pick-version in host b3d753b.
CHOICE_REQUESTS = (
    REQUEST,
    "pick a shot, any shot, and open its latest version",
    "pick any shot and open its latest version",
    "choose any shot and open its latest version",
    "pick any shot, then open its latest version",
    "open the latest version of any shot",
)
PROJECT = Fact.of("selected", project="active")
LIST_READY = Fact.of("shots_loaded", project="active")
SHOT = Fact.of("selected", shot="<shot>")
LATEST = Fact.of("latest_open", shot="<shot>")


@pytest.fixture
def workflow() -> tuple[PlanTools, FakeDriver, SimpleNamespace, FakeReasoner]:
    """Build tools for a two-step plan whose song slot is chosen later."""
    project = Step(
        "project",
        action_target=Target.parse("projects/row[active]"),
        results_in=frozenset({PROJECT}),
    )
    pick = Step(
        "pick",
        action="Select <shot>",
        action_target=Target.parse("shots/row[<shot>]"),
        requires=frozenset({PROJECT}),
        results_in=frozenset({SHOT}),
    )
    latest = Step(
        "latest",
        action="Open the latest version of <shot>",
        action_target=Target.parse("versions/latest"),
        requires=frozenset({SHOT}),
        results_in=frozenset({LATEST}),
        phrases=CHOICE_REQUESTS,
    )
    visible = frozenset({"projects", "shots", "versions"})
    library = {
        "shots": Scenario(
            "Shots", (project, pick, latest), start=visible, examples=({"shot": "example-shot"},)
        ),
    }
    reasoner = FakeReasoner()
    planner = Planner(
        library,
        SearchIndex.build(library),
        RankingConfig(use_meaning=False),
        itemizer=reasoner,
        judge=reasoner,
        resolve_phrase=lambda _match, _state: PhraseResolution(
            before=("shots/project", "shots/pick"), deferred_slots=frozenset({"shot"})
        ),
    )
    driver = FakeDriver(ObservedState(visible=visible))
    filler = SimpleNamespace(resolve_slots=Mock(), fill=Mock())
    session = Session(
        planner,
        PlanTracker(driver, library=planner.lib, stepwise=True),
        filler,
        use_example_defaults=True,
    )

    return PlanTools(session, response_version=1), driver, filler, reasoner


@pytest.mark.parametrize("wording", CHOICE_REQUESTS)
def test_authored_choice_uses_the_live_shot_once(
    workflow: tuple[PlanTools, FakeDriver, SimpleNamespace, FakeReasoner], wording: str
) -> None:
    """Make a delegated choice once using live shot data."""
    tools, driver, filler, reasoner = workflow
    filler.resolve_slots.return_value = SlotFillResult({"shot": "live-shot"})
    proposal = tools.propose_plan(wording)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert {"shot": 2} == proposal["unbound"]
    assert [] == proposal["example_defaults"]
    assert not driver.executed
    tools.approve_plan()
    tools.advance_plan()
    filler.resolve_slots.assert_not_called()
    tools.advance_plan()
    assert "done" == tools.advance_plan()["status"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["project", "pick", "latest"] == [step.id for step in driver.executed]
    assert driver.executed[1].action_target == Target.parse("shots/row[live-shot]")
    assert {Fact.of("latest_open", shot="live-shot")} == driver.executed[2].results_in
    filler.resolve_slots.assert_called_once()
    assert PROJECT in filler.resolve_slots.call_args.args[0].observed.facts
    filler.fill.assert_not_called()
    assert not reasoner.calls


def test_eager_binding_skips_the_runtime_lookup(
    workflow: tuple[PlanTools, FakeDriver, SimpleNamespace, FakeReasoner],
) -> None:
    """Skip runtime resolution when the host has already bound the record."""
    tools, driver, filler, reasoner = workflow
    proposed = tools.propose_plan(REQUEST, {"shot": "chosen-in-advance"})
    assert proposed["unbound"] == {} and proposed["deferred_slots"] == []
    assert not driver.executed
    tools.approve_plan()

    for _ in range(3):
        status = tools.advance_plan()

    assert "done" == status["status"]
    assert driver.executed[1].action_target == Target.parse("shots/row[chosen-in-advance]")
    assert {Fact.of("latest_open", shot="chosen-in-advance")} == driver.executed[2].results_in
    filler.resolve_slots.assert_not_called()
    filler.fill.assert_not_called()
    assert not reasoner.calls


def test_delayed_lookup_after_detour_recovers_scope_and_keeps_the_chosen_shot(
    workflow: tuple[PlanTools, FakeDriver, SimpleNamespace, FakeReasoner],
) -> None:
    """Restore lookup scope after a detour and retain the chosen shot."""
    tools, driver, filler, reasoner = workflow
    filler.resolve_slots.side_effect = [
        SlotFillResult(defer_until=frozenset({LIST_READY})),
        SlotFillResult({"shot": "live-shot"}),
    ]
    proposal = tools.propose_plan(REQUEST)
    assert {"shot": 2} == proposal["unbound"]
    assert ["shot"] == proposal["deferred_slots"]
    assert [] == proposal["example_defaults"]
    [gap] = records(proposal["gaps"])
    assert gap["step"] == 2 and gap["deferred_slots"] == ["shot"] and gap["slots"] == []
    assert not driver.executed
    tools.approve_plan()
    tools.advance_plan()
    filler.resolve_slots.assert_not_called()
    assert "gap_deferred" == records(tools.advance_plan()["events"])[0]["kind"]
    [gap] = records(tools.show_plan()["gaps"])
    assert gap["step"] == 2 and gap["waiting_for"] == [str(LIST_READY)]

    driver.user(remove=[PROJECT])
    assert "resatisfy" == records(tools.advance_plan()["events"])[0]["kind"]
    tools.advance_plan()
    assert ["project", "project"] == [step.id for step in driver.executed]
    assert "waiting" == tools.advance_plan()["status"]
    assert 1 == filler.resolve_slots.call_count
    driver.user(add=[LIST_READY])
    assert {"shot": "live-shot"} == tools.advance_plan()["bindings"]
    assert [] == tools.show_plan()["gaps"]
    assert driver.executed[-1].action_target == Target.parse("shots/row[live-shot]")
    assert LIST_READY in filler.resolve_slots.call_args.args[0].observed.facts

    driver.user(
        remove=[Fact.of("selected", shot="live-shot")],
        add=[Fact.of("selected", shot="detour-shot")],
    )
    last_step = max(s["number"] for s in records(tools.show_plan()["steps"]))
    tools.continue_at_step(last_step)
    tools.advance_plan()
    assert "done" == tools.advance_plan()["status"]
    assert driver.executed[-2].action_target == Target.parse("shots/row[live-shot]")
    assert {Fact.of("latest_open", shot="live-shot")} == driver.executed[-1].results_in
    assert 2 == filler.resolve_slots.call_count
    filler.fill.assert_not_called()
    assert not reasoner.calls

    with pytest.raises(ToolFailure, match="change a resolved slot"):
        tools.set_slots([("shot", "new-shot")])


@pytest.mark.parametrize("bindings", [{}, {"shot": "<shot>"}, {"shot": "*"}, {"other": "value"}])
def test_failed_lookups_can_be_recovered_with_a_manual_binding(
    workflow: tuple[PlanTools, FakeDriver, SimpleNamespace, FakeReasoner], bindings: dict[str, str]
) -> None:
    """Recover from an unsuccessful lookup with an explicit user binding."""
    tools, driver, filler, _ = workflow
    filler.resolve_slots.return_value = SlotFillResult(bindings)
    tools.propose_plan(REQUEST)
    tools.approve_plan()
    tools.advance_plan()
    blocked = tools.advance_plan()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert blocked["status"] == "asking" and blocked["bindings"] == {}
    assert ["shot"] == records(blocked["issues"])[0]["slots"]
    assert "missing_requirement" == records(blocked["issues"])[0]["code"]
    [gap] = records(tools.show_plan()["gaps"])
    assert gap["step"] == 2 and gap["slots"] == ["shot"] and gap["awaiting_reply"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["project"] == [s.id for s in driver.executed]
    assert {"shot": "manual-shot"} == tools.set_slots([("shot", "manual-shot")])["bindings"]
    assert "done" == tools.advance_plan()["status"]
    assert {Fact.of("latest_open", shot="manual-shot")} == driver.executed[-1].results_in
    filler.fill.assert_not_called()


def test_the_resolved_target_is_checked_against_live_pins(
    workflow: tuple[PlanTools, FakeDriver, SimpleNamespace, FakeReasoner],
) -> None:
    """Check live locks again after resolving the target."""
    tools, driver, filler, _ = workflow
    filler.resolve_slots.return_value = SlotFillResult({"shot": "locked"})
    tools.propose_plan(REQUEST)
    tools.approve_plan()
    tools.advance_plan()
    pin = Pin(Target.parse("shots/row[locked]"))
    driver.user(pins=[pin])
    blocked = tools.advance_plan()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "asking" == blocked["status"]
    assert {"shot": "locked"} == blocked["bindings"]
    assert ["project"] == [s.id for s in driver.executed]
    assert {pin} == filler.resolve_slots.call_args.args[0].observed.pins
    driver.user(pins=[])
    tools.continue_at_step(2)
    assert "done" == tools.advance_plan()["status"]
    filler.resolve_slots.assert_called_once()


def test_auto_run_stops_at_the_first_unresolved_slot(
    workflow: tuple[PlanTools, FakeDriver, SimpleNamespace, FakeReasoner],
) -> None:
    """Stop automatic execution before the first unresolved choice."""
    tools, driver, filler, reasoner = workflow
    tools.configure_auto_run(3)
    filler.resolve_slots.return_value = SlotFillResult()
    result = tools.propose_plan(REQUEST)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert result["auto_started"] is True
    assert "asking" == result["status"]
    assert 2 == result["current_step"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["project"] == [step.id for step in driver.executed]
    assert "shot" in str(result["question"])
    assert "shot" not in record(result["bindings"])
    filler.resolve_slots.assert_called_once()
    assert not reasoner.calls


def test_gap_input_form(
    workflow: tuple[PlanTools, FakeDriver, SimpleNamespace, FakeReasoner],
) -> None:
    """Require host opt-in before a form can resolve a running gap."""
    tools, driver, filler, _ = workflow
    filler.resolve_slots.return_value = SlotFillResult({})
    tools.propose_plan(REQUEST)
    tools.approve_plan()
    tools.advance_plan()
    tools.advance_plan()

    with pytest.raises(ToolFailure):
        PlanForms(tools, lambda _: []).begin("gap", "mcp")

    forms = PlanForms(tools, lambda _: ["manual-id"], allow_running=True)
    pending = forms.begin("gap", "mcp")
    forms.finish("gap", "mcp", pending.token, {"value": "manual-id"})
    assert "done" == tools.advance_plan()["status"]
    (result,) = driver.executed[-1].results_in
    assert result.name == LATEST.name
    assert ((LATEST.args[0][0], "manual-id"),) == result.args
