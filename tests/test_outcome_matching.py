"""A known result takes priority over a familiar succession of steps."""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

import pytest

from checks import present
from clew import (
    Fact,
    ObservedState,
    Pin,
    Planner,
    RankingConfig,
    Scenario,
    SearchIndex,
    Step,
    Target,
    load_library,
)
from request_suite import FIXTURES, REQUESTS, UnexpectedAI, initial
from test_batch_matching import Recorder
from test_request_regressions import resolve

START = ["submit_task/choose-animation-task", "update_task/start-task"]
LIST = ["browse_project/inspect-shot-list"]
TIES = [
    ("079", ["go to the animation task", "set it to in progress"], START),
    ("010", ["show all the shots for this project"], LIST),
]

PUMP = Step(
    "engage",
    action="the user engages the pump",
    action_target=Target("pumps", "engage"),
    requires=frozenset({Fact.of("selected", pump="P7")}),
    results_in=frozenset({Fact.of("mode", pump="P7", mode="active")}),
    phrases=("start the pump", "begin flow on the pump", "set the pump mode to active"),
)
SELECTED = ObservedState(selection={"pump": "P7"})


@pytest.fixture(scope="module")
def catalog() -> tuple[dict[str, Scenario], SearchIndex]:
    """Load the fixture library and build its index once."""
    library = load_library(FIXTURES / "scenarios")

    return library, SearchIndex.build(library)


def _build(
    catalog: tuple[dict[str, Scenario], SearchIndex], *, batch: Recorder | None = None
) -> Planner:
    return Planner(
        *catalog,
        config=RankingConfig(use_meaning=False),
        itemizer=UnexpectedAI(),
        judge=UnexpectedAI(),
        batch_judge=batch,
        resolve_phrase=resolve,
        text_slots=("body",),
    )


@pytest.mark.parametrize("number,clauses,expected", TIES)
@pytest.mark.parametrize("mode", ["classic", "batched", "ai", "intents"])
def test_explicit_result_breaks_false_tie(
    catalog: tuple[dict[str, Scenario], SearchIndex],
    number: str,
    clauses: list[str],
    expected: list[str],
    mode: Literal["classic", "batched", "ai", "intents"],
) -> None:
    """Use the requested result to distinguish otherwise similar actions."""
    case = next(c for c in REQUESTS if c["case"] == f"archive-ph0_{number}")
    state = initial(case["screen"])
    batch = Recorder()
    planner = _build(catalog, batch=batch)

    if mode == "intents":
        plan = planner.plan(clauses, state, trace=True)
    else:
        plan = planner.plan_request(case["request"], state, trace=True, matching=mode)

        if expected == START:
            task = "ORBIT_sh0040_anim"
            assert {"task": task} == plan.bindings
            assert plan.steps[-1].guard["task"] == task
            [change, *_] = present(plan.steps[-1].step).results_in
            assert "in_progress" == change.kwargs["status"]
        else:
            assert "shots" == plan.steps[-1].answer

    assert plan.path == expected
    assert not plan.requires_review
    assert present(plan.trace)["judge_calls"] == len(batch.batches) == int(mode == "ai")

    if mode == "ai":
        assert len(batch.batches[0].questions) == len(clauses)
        assert all(len(q.candidates) == 1 for q in batch.batches[0].questions)


@pytest.mark.parametrize("preferences", [(), ("sidebar",)])
def test_result_still_requires_the_correct_record_and_respects_pins(
    catalog: tuple[dict[str, Scenario], SearchIndex], preferences: tuple[str]
) -> None:
    """Keep record validation and pins in force when matching outcomes."""
    planner = _build(catalog)
    case = next(c for c in REQUESTS if c["case"] == "archive-ph0_079")
    state = initial(case["screen"])
    change = "set it to in progress"
    assert ["GAP"] == planner.plan_request(change, state, ui_preferences=preferences).path
    task = "ORBIT_sh0040_anim"
    state = replace(state, selection={**state.selection, "task": task})
    cmd = planner.plan_request(change, state, ui_preferences=preferences)
    assert cmd.path == START[1:]
    widget = present(present(cmd.steps[0].step).action_target).widget
    blocked = replace(state, pins=frozenset({Pin(Target(widget))}))
    assert ["GAP"] == planner.plan_request(change, blocked, ui_preferences=preferences).path

    for text in (
        "Set ORBIT_sh0040_an1m to in progress",
        "Set the shot status to in progress",
        "Is the task in progress?",
        "Set it to in progress unless it's pending review",
        "Set it to in progress after approval",
        "Set it to in progress and also send a message",
    ):
        assert ["GAP"] == planner.plan_request(text, state, ui_preferences=preferences).path


@pytest.mark.parametrize(
    "wording",
    [
        "Make the task in progress",
        "Start working on the task",
        "Move the task into work",
        "Mark the task as started",
    ],
)
def test_authored_operation_and_result_agree(
    catalog: tuple[dict[str, Scenario], SearchIndex], wording: str
) -> None:
    """Require the authored action to produce the promised result."""
    state = initial(next(c["screen"] for c in REQUESTS if c["case"] == "archive-ph0_059"))
    planner = _build(catalog)
    task = state.selection["task"]
    plan = planner.plan_request(wording, state)
    assert not plan.requires_review and plan.path == START[1:]
    assert plan.steps[0].guard["task"] == task
    assert {
        Fact.of("status", task=task, status="in_progress")
    } == present(plan.steps[0].step).results_in

    for changed in (
        "Don't " + wording,
        wording + " tomorrow",
        wording.replace("the task", "all tasks"),
        wording.replace("the task", "the shot"),
        wording + " and remove the shot",
    ):
        assert ["GAP"] == planner.plan_request(changed, state).path


def _workshop(*steps: Step) -> Planner:
    catalog = {"pumps": Scenario("workshop", steps)}

    return Planner(catalog, SearchIndex.build(catalog), judge=UnexpectedAI())


@pytest.mark.parametrize(
    "command,needed",
    [
        ("Start flowing on the pump", (0, 1, 2)),
        ("Move the pump into flow", (0, 1, 2)),
        ("Mark the pump as started", (0, 2)),
        ("Make the pump active", (2,)),
    ],
)
def test_equivalence_depends_on_examples_for_the_same_operation(
    command: str, needed: tuple[int, int, int] | tuple[int, int] | tuple[int]
) -> None:
    """Infer equivalent wording only from examples of the same operation."""
    plan = _workshop(PUMP).plan_request(command, SELECTED)
    assert plan.path == ["pumps/engage"] and not plan.requires_review

    for i in needed:
        fewer = replace(PUMP, phrases=PUMP.phrases[:i] + PUMP.phrases[i + 1 :])
        assert ["GAP"] == _workshop(fewer).plan_request(command, SELECTED).path

    other = replace(PUMP, id="alternate", action_target=Target("pumps", "other"))

    for steps in ((PUMP, other), (other, PUMP)):
        assert ["GAP"] == _workshop(*steps).plan_request(command, SELECTED).path


@pytest.mark.parametrize(
    "text",
    [
        "Stop the pump",
        "Stop flowing on the pump",
        "Start flowing on the motor",
        "Move the pump out of flow",
        "Move it into partial flow",
        "Set mode to inactive",
        "Mark both pumps as started",
        "Make the pump active so I can stop flow",
        "Set the pump mode to active if it is cold",
        "Set the pump P8 to active",
        "Is the pump active?",
        "Mark the pump as restarted",
        "Mark the pump as not started",
    ],
)
def test_incomplete_or_incompatible_evidence(text: str) -> None:
    """Withhold matches when the evidence is incomplete or contradictory."""
    assert ["GAP"] == _workshop(PUMP).plan_request(text, SELECTED).path


def test_reject_multiple_changes_and_mismatched_owners() -> None:
    """Reject combinations of incompatible changes or owners."""
    wrong = frozenset({Fact.of("mode", pump="P8", mode="active")})

    for changes in (wrong, PUMP.results_in | wrong):
        planner = _workshop(replace(PUMP, results_in=changes))
        assert ["GAP"] == planner.plan_request("make the pump active", SELECTED).path


@pytest.mark.parametrize(
    "example",
    [
        "Is the pump active?",
        "Change the valve if the pump is active",
        "Don't set the pump to active",
        "Do not set the pump to active",
        "Set the pump to not active",
        "Set the other pump to active",
        "Set the valve to active",
        "Set the pump P8 to active",
    ],
)
def test_mentioning_a_result_is_not_evidence_for_a_command(example: str) -> None:
    """Avoid treating a description of a result as permission to act."""
    altered = replace(PUMP, phrases=(*PUMP.phrases[:2], example))
    planner = _workshop(altered)

    for text in ("make the pump active", "move the pump into flow"):
        assert ["GAP"] == planner.plan_request(text, SELECTED).path
