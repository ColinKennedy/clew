"""Tests for scoring an agent run turn by turn."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from clew import Fact, ObservedState, Planner, SearchIndex, Step, Target
from clew.evaluation import AgentRun, Case, evaluate
from clew.model import Scenario
from clew.run_scoring import ExpectedEnd, RunEvent, RunRecord, RunState, record_state
from clew.turn_scoring import assess, reference_steps

ROUTE = ("shots/pick",)


def _shot(value: str) -> Fact:
    return Fact.of("selected", shot=value)


# Stays here because it needs shot at import.
STEP = Step(  # colint: ignore[STY-004]
    "pick", action_target=Target.parse("shots/row[sh0010]"), results_in=frozenset({_shot("sh0010")})
)

# Stays here because it needs STEP at import.
END = ExpectedEnd(facts=STEP.results_in)  # colint: ignore[STY-004]


def _recorded(selected: Sequence[str]) -> RunRecord:
    def state(value: str) -> RunState:
        return record_state(
            ObservedState(visible=frozenset({"shots"}), facts=frozenset({_shot(value)}))
        )

    events = [
        RunEvent(
            id=str(i),
            action="select",
            target=f"shots/row[{value}]",
            ok=True,
            after=state(value),
            turn="first" if i < 3 else "second",
        )
        for i, value in enumerate(selected)
    ]

    return RunRecord(
        version=1,
        start=state("unset"),
        events=events,
        end=state(selected[-1]),
        turns=[
            {"id": key, "role": "traversal", "reply": "", "stop": "end_turn", "tools": []}
            for key in ("first", "second", "text-only")
        ],
    )


@pytest.mark.parametrize("spams", [1, 10, 100])
def test_duplicate_and_undo_cannot_earn_credit(spams: int) -> None:
    """Prevent duplicate and reversed actions from inflating scores."""

    def score(*selected: str) -> dict[str, object]:
        return assess(_recorded(selected), reference_steps([STEP]), ROUTE, ROUTE, END, ["shots"])

    clean = score("sh0010")
    spam = score("sh0010", *["sh0010"] * spams)
    struggle = score("sh0020", "sh0030", "sh0010")
    cycles = score("sh0010", *["sh0020", "sh0010"] * spams)
    assert 10 == clean["points"]
    assert spam["points"] == 10 - spams
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert 4 == struggle["points"]
    assert cycles["points"] == 10 - spams * 8
    assert struggle["outcome_score"] == cycles["outcome_score"] == 1


def _assess_retried_failure() -> dict[str, object]:
    """Score a run whose failed action was delivered twice and also failed its tool call."""
    record = _recorded(["sh0010"])
    failed = RunEvent(
        id="failed",
        action="select",
        target="shots/row[bad]",
        ok=False,
        after=record["start"],
        turn="first",
        tool="tool-1",
    )
    record["events"][:0] = [failed, failed]
    record["turns"][0]["tools"] = [{"id": "tool-1", "name": "select", "status": "failed"}]
    report = assess(record, reference_steps([STEP]), ROUTE, ROUTE, END, ["shots"])

    return report


def test_transport_replay_and_linked_failure_count_once() -> None:
    """Count retries and linked failures once per original action."""
    report = _assess_retried_failure()
    assert 7 == report["points"]
    counts = report["counts"]
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert isinstance(counts, dict)
    assert 1 == counts["failed"]
    assert 1 == counts["milestone"]


def _assess_repeated_cue_click() -> dict[str, object]:
    """Score the same cue-only click made twice on an unchanged screen."""
    step = Step("play", action_target=Target.parse("preview/play_button"))
    # wanna-split: ignore[WS201]  # this helper is already one setup step
    state = record_state(ObservedState(visible=frozenset({"preview"})))
    click = RunEvent(action="select", target="preview/play_button", ok=True, after=state)
    record = RunRecord(start=state, end=state, events=[click, click])
    route = ("preview/play",)
    report = assess(record, reference_steps([step]), route, route, None, ["preview"])

    return report


def test_cue_only_click_can_be_valid_without_an_observed_change() -> None:
    """Accept a cue-only click even when the observed state stays unchanged."""
    report = _assess_repeated_cue_click()
    assert -1 == report["points"]
    assert {"action": 1, "redundant": 1} == report["counts"]


def test_review_after_attempts_and_only_receives_frozen_evidence() -> None:
    """Give reviewers frozen evidence only after attempts finish."""
    library = {"shots": Scenario("Pick", (STEP,))}
    planner = Planner(library, SearchIndex.build(library))
    case = Case("pick", "Pick a shot", ("Pick a shot",), ROUTE, steps=(STEP,), end=END)
    calls = []

    def agent(_case: Case, hints: object) -> AgentRun:
        assert [] == hints
        calls.append("agent")

        return AgentRun(ROUTE, record=_recorded(["sh0010"]))

    def judge(evidence: dict[str, object]) -> dict[str, object]:
        assert ["agent", "agent"] == calls[:2]
        calls.append("judge")
        assert {"record", "reference", "actual", "expected"} == set(evidence)
        reference = evidence["reference"]
        assert isinstance(reference, dict)
        reference["request"] = "changed"

        return {"fulfillment": 1, "efficiency": 0.8, "reason": "Reached target", "events": [0]}

    rows = evaluate([case], planner, agent=agent, repeats=2, cache_steps=False, route_judge=judge)
    assert ["agent", "agent", "judge", "judge"] == calls
    assert all(row["reference"]["request"] == case.request for row in rows)
    assert all(row["review"]["efficiency"] == 0.8 for row in rows)


def test_structured_route_review_keeps_summary_and_explanation() -> None:
    """Retain the summary and reasoning from a structured route review."""
    library = {"shots": Scenario("Pick", (STEP,))}
    planner = Planner(library, SearchIndex.build(library))
    case = Case("pick", "Pick a shot", ("Pick a shot",), ROUTE, steps=(STEP,), end=END)

    def agent(_case: Case, _hints: object) -> AgentRun:
        return AgentRun(ROUTE, record=_recorded(["sh0010"]))

    summary = "The agent selected the requested shot."
    explanation = "The selection is visible in the final state.\n\nOnly one action was needed."
    responses = iter(
        [
            {
                "fulfillment": 1,
                "efficiency": 0.8,
                "summary": summary,
                "explanation": explanation,
                "events": [0],
            },
            {
                "abstain": True,
                "summary": "The final state is unavailable.",
                "explanation": explanation,
            },
            {
                "fulfillment": 1,
                "efficiency": 1,
                "summary": "First\nSecond",
                "explanation": explanation,
            },
        ]
    )
    reviewed, abstained, invalid = evaluate(
        [case],
        planner,
        agent=agent,
        repeats=3,
        cache_steps=False,
        route_judge=lambda _evidence: next(responses),
    )
    assert {
        "fulfillment": 1,
        "efficiency": 0.8,
        "summary": summary,
        "explanation": explanation,
        "reason": f"{summary}\n\n{explanation}",
        "events": [0],
    } == reviewed["review"]
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert abstained["review"]["abstain"] is True
    assert "expected a single-line review summary" == invalid["review_error"]
    assert invalid["assessment"]
