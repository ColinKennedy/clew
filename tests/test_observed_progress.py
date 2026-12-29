"""Ordinary app changes can verify work without a plan control or an agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present, records

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator


from dataclasses import replace
from itertools import permutations, product

import pytest

from clew import Fact, PlanTools, Scenario, Step, ranking, tracking
from clew.forms import PlanForms
from clew.index import SearchIndex
from clew.model import WidgetChange, WidgetChangeKind
from clew.phrases import PhraseMatch
from clew.planning import Plan, PlannedStep, Planner, StepKind, StepRole
from clew.plugins import DriverError
from clew.session import Session, Turn
from clew.tracking import EventKind, PlanStatus, PlanTracker, TrackerState
from fakes import FakeDriver, FakeGapFiller, FakeReasoner

SHOT = Fact.of("selected", shot="sh01")
NOTES = Fact.of("saved", note="lighting")
READY = Fact.of("ready")
RESULTS = (SHOT, NOTES, READY)


def action(name: str, *results: Fact, requires: Iterable[Fact] = ()) -> Step:
    """Build a step with the given required and resulting facts."""
    return Step(name, action=name, requires=frozenset(requires), results_in=frozenset(results))


def plan_for(*steps: Step) -> Plan:
    """Build a guided plan that runs ``steps`` in order."""
    return Plan(
        tuple(step.id for step in steps),
        tuple(
            PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.id, (i,), "review", step)
            for i, step in enumerate(steps)
        ),
        1.0,
    )


@pytest.fixture
def host() -> tuple[PlanTools, FakeDriver]:
    """Build stepwise planning tools over a one-step review scenario."""
    library = {"review": Scenario("Review", (action("select", SHOT),))}
    planner = Planner(library, SearchIndex.build(library), itemizer=FakeReasoner())
    driver = FakeDriver()
    session = Session(planner, PlanTracker(driver, stepwise=True), FakeGapFiller(driver))

    return PlanTools(session, response_version=1), driver


def _filler(tools: PlanTools) -> FakeGapFiller:
    """Inspect the fake gap filler installed by the fixture."""
    result = tools.session.filler
    assert isinstance(result, FakeGapFiller)

    return result


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_manual_progress_in_every_order(
    host: tuple[PlanTools, FakeDriver], order: tuple[int, int, int]
) -> None:
    """Recognize independently completed steps in every possible order."""
    tools, driver = host
    tools.configure_auto_continue(True)
    tools.session.start_plan(
        plan_for(
            replace(action("select", SHOT), user_input=True),
            action("save", NOTES),
            action("ready", READY),
        )
    )
    remaining = {0, 1, 2}

    for index in order:
        remaining.remove(index)
        driver.user(add=[RESULTS[index]])
        events = tools.external_update()
        assert events[0].step == index and events[0].facts == {RESULTS[index]}
        assert [event.kind for event in events] == (
            [EventKind.SKIPPED] if remaining else [EventKind.SKIPPED, EventKind.DONE]
        )
        assert [] == tools.external_update()

        for read in (tools.plan_status, tools.show_plan):
            status = read()
            # wanna-split: ignore[WS204]  # the assertions are the test
            assert status["current_step"] == (min(remaining) + 1 if remaining else None)
            assert status["status"] == ("active" if remaining else "done")
            assert [s["progress"] for s in records(status["steps"])] == [
                "pending" if i in remaining else "verified" for i in range(3)
            ]

        assert not driver.executed and not _filler(tools).calls


def test_one_snapshot_requires_all_results_and_live_prerequisites(
    host: tuple[PlanTools, FakeDriver],
) -> None:
    """Require all results and current prerequisites in the same observation."""
    tools, driver = host
    tools.session.start_plan(
        plan_for(
            action("select", SHOT),
            action("publish", NOTES, READY, requires=[SHOT]),
            action("other", Fact.of("other")),
        )
    )
    driver.user(add=[NOTES, READY])
    assert [] == tools.external_update()
    driver.user(add=[SHOT], remove=[READY])
    assert [0] == [e.step for e in tools.external_update()]
    driver.user(remove=[SHOT], add=[READY])
    assert [] == tools.external_update()
    driver.user(add=[SHOT, Fact.of("other")])
    assert [1, 2, None] == [e.step for e in tools.external_update()]
    assert not driver.executed


def _arrival_batches() -> Iterator[tuple[tuple[int, ...], ...]]:
    """All ordered partitions of four results, including simultaneous arrivals."""
    for times in product(range(4), repeat=4):
        if set(times) == set(range(max(times) + 1)):
            yield tuple(
                tuple(i for i, arrival in enumerate(times) if arrival == t)
                for t in range(max(times) + 1)
            )


@pytest.mark.parametrize(
    "batches",
    [
        pytest.param(b, id="-".join("".join(map(str, group)) for group in b))
        for b in _arrival_batches()
    ],
)
@pytest.mark.parametrize("shape", ["independent", "chain", "diamond", "protected"])
def test_every_batch_order_and_dependency_shape(
    host: tuple[PlanTools, FakeDriver], batches: tuple[tuple[int, ...], ...], shape: str
) -> None:
    """Check every intermediate card, including results seen before their prerequisites."""
    tools, driver = host
    results = (*RESULTS, Fact.of("reviewed"))
    steps = [
        action(name, result)
        for name, result in zip(
            ("select", "save", "prepare", "review"),
            results,
            strict=True,
        )
    ]

    if shape == "chain":
        for i in range(1, 4):
            steps[i] = replace(steps[i], requires=frozenset({results[i - 1]}))

    if shape in ("diamond", "protected"):
        steps[1] = replace(steps[1], requires=frozenset({SHOT}), repeatable=shape != "protected")
        steps[2] = replace(steps[2], requires=frozenset({SHOT}), user_input=True)
        steps[3] = replace(steps[3], requires=frozenset({NOTES, READY}))

    tools.session.start_plan(plan_for(*steps))
    seen: set[int] = set()
    verified: set[int] = set()

    for group in batches:
        seen.update(group)
        driver.user(add=[results[i] for i in group])

        if shape == "chain":
            expected = set(range(next((i for i in range(4) if i not in seen), 4)))
        elif shape == "diamond":
            expected = seen & {0, 1, 2} if 0 in seen else set()

            if len(seen) == 4:
                expected.add(3)
        elif shape == "protected":
            expected = seen & {0, 2} if 0 in seen else set()
        else:
            expected = seen.copy()

        events = tools.external_update()
        newly_verified = [e.step for e in events if e.kind == EventKind.SKIPPED]
        assert newly_verified == sorted(expected - verified)
        assert [e.kind for e in events if e.kind != EventKind.SKIPPED] == (
            [EventKind.DONE] if len(expected) == 4 else []
        )
        verified = expected
        card = tools.show_plan()
        assert card["current_step"] == min({1, 2, 3, 4} - {i + 1 for i in verified}, default=None)
        assert [row["progress"] for row in records(card["steps"])] == [
            "verified" if i in verified else "pending" for i in range(4)
        ]
        assert [] == tools.external_update()
        assert not driver.executed and not _filler(tools).calls


@pytest.mark.parametrize("order", list(permutations(range(3))))
@pytest.mark.parametrize("pause_after", [1, 2])
def test_pause_at_each_boundary_of_every_order(
    host: tuple[PlanTools, FakeDriver], order: tuple[int, int, int], pause_after: int
) -> None:
    """Preserve manual progress when interrupted at any point in the sequence."""
    tools, driver = host
    session = tools.session
    session.start_plan(
        plan_for(*(replace(action(result.name, result), user_input=True) for result in RESULTS))
    )

    for position, i in enumerate(order):
        if position == pause_after:
            session.turn(Turn.PAUSE)
            paused = tools.show_plan()
            driver.user(add=[RESULTS[i]])
            assert [] == tools.external_update()
            assert tools.show_plan() == paused
            session.turn(Turn.RESUME)
        else:
            driver.user(add=[RESULTS[i]])

        tools.external_update()
        assert [s["progress"] for s in records(tools.show_plan()["steps"])] == [
            "verified" if j in order[: position + 1] else "pending" for j in range(3)
        ]
        assert not driver.executed

    assert "done" == tools.plan_status()["status"]


def test_layout_requires_all_changes_and_no_inference_from_later_steps(
    host: tuple[PlanTools, FakeDriver],
) -> None:
    """Require every layout change without inferring completion from later steps."""
    tools, driver = host
    tools.session.start_plan(
        plan_for(
            action("send"),
            Step(
                "open",
                changes=(
                    WidgetChange(WidgetChangeKind.SHOW, "notes"),
                    WidgetChange(WidgetChangeKind.EXPAND, "tasks"),
                ),
            ),
            action("save", NOTES),
        )
    )
    driver.user(show=["notes", "tasks"], collapse=["tasks"], add=[NOTES])
    assert [2] == [e.step for e in tools.external_update()]
    driver.user(expand=["tasks"])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [1] == [e.step for e in tools.external_update()]
    assert 1 == tools.plan_status()["current_step"]
    assert not driver.executed


def test_pause_restore_and_normal_advance_preserve_sparse_progress(
    host: tuple[PlanTools, FakeDriver],
) -> None:
    """Keep out-of-order completions when restoring and continuing normally."""
    tools, driver = host
    session = tools.session
    session.start_plan(
        plan_for(
            action("select", SHOT),
            action("ready", READY),
            action("save", NOTES),
        )
    )
    driver.user(add=[NOTES])
    tools.external_update()
    session.state = TrackerState.from_dict(present(session.state).to_dict())
    session.turn(Turn.PAUSE)
    driver.user(add=[SHOT], remove=[NOTES])
    assert [] == tools.external_update()
    assert session.state.status is PlanStatus.PAUSED
    session.turn(Turn.RESUME)
    assert 2 == tools.plan_status()["current_step"]
    session.advance()
    assert ["ready"] == [step.id for step in driver.executed]
    assert "done" == tools.plan_status()["status"]


def test_no_receipt_no_completion_even_when_all_results_match(
    host: tuple[PlanTools, FakeDriver],
) -> None:
    """Require a receipt for protected work even when all visible results match."""
    tools, driver = host
    tools.session.start_plan(
        plan_for(
            action("select", SHOT),
            replace(action("submit", READY), repeatable=False),
            replace(action("create", NOTES), output_slots=frozenset({"id"})),
        )
    )
    driver.user(add=[READY, NOTES])
    assert [] == tools.external_update()
    tools.session.state = TrackerState.from_dict(present(tools.session.state).to_dict())
    driver.user(add=[SHOT])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [0] == [event.step for event in tools.external_update()]
    assert [] == tools.external_update()
    assert 2 == tools.plan_status()["current_step"]
    assert not driver.executed


def test_protected_submission_blocks_only_its_dependency_chain(
    host: tuple[PlanTools, FakeDriver],
) -> None:
    """Block only steps that depend on an unverified submission."""
    tools, driver = host
    submitted = Fact.of("submitted", job="42")
    tools.session.start_plan(
        plan_for(
            replace(action("submit", submitted), repeatable=False),
            action("collect", READY, requires=[Fact.of("submitted", job="*")]),
            action("save", NOTES, requires=[READY]),
            action("select", SHOT),
        )
    )
    driver.user(add=[submitted, READY, NOTES, SHOT])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [3] == [e.step for e in tools.external_update()]
    assert [] == tools.external_update()
    assert not driver.executed


def test_review_and_delegated_choice_protect_the_route(host: tuple[PlanTools, FakeDriver]) -> None:
    """Keep manual observations from bypassing review or a pending choice."""
    tools, driver = host
    tools.session.propose("select")
    driver.user(add=[SHOT, NOTES])
    assert [] == tools.external_update()
    assert tools.session.proposal is not None
    plan = plan_for(action("select", SHOT), action("save", NOTES))
    choice = PhraseMatch("review/select", "any shot", "any shot", {}, choice="shot")
    first, later = plan.steps
    tools.session.start_plan(replace(plan, steps=(replace(first, pending=choice), later)))
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [] == tools.external_update()
    assert 1 == tools.plan_status()["current_step"]
    assert not driver.executed


def test_bound_result_only_matches_the_intended_record(host: tuple[PlanTools, FakeDriver]) -> None:
    """Credit the result only to the record bound to that step."""
    tools, driver = host
    select = action("select", Fact.of("selected", shot="<shot>"))
    tools.session.start_plan(plan_for(select), {"shot": "sh01"})
    driver.state = replace(driver.state, selection={"shot": "sh02"})
    assert [] == tools.external_update()
    driver.state = replace(driver.state, selection={"shot": "sh01"})
    assert {SHOT} == tools.external_update()[0].facts
    assert not driver.executed


def test_failed_observation_does_not_verify_or_retry(
    host: tuple[PlanTools, FakeDriver], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Avoid marking work complete or retrying after an observation failure."""
    tools, driver = host
    tools.session.start_plan(plan_for(action("save", NOTES)))

    def unavailable() -> None:
        raise DriverError("offline")

    monkeypatch.setattr(driver, "observe", unavailable)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [EventKind.ERROR] == [e.kind for e in tools.external_update()]
    assert [] == tools.external_update()
    assert 1 == tools.plan_status()["current_step"]
    assert not driver.executed


def test_unbound_slot_guard_answer_and_gap_cannot_be_bypassed(
    host: tuple[PlanTools, FakeDriver],
) -> None:
    """Prevent observations from bypassing unresolved inputs, decisions or gaps."""
    tools, driver = host
    plan = plan_for(
        action("save <note>", NOTES),
        action("guarded", READY),
        action("read", READY),
        action("missing"),
        action("independent", NOTES),
    )
    slot, guarded, read, gap, independent = plan.steps
    tools.session.start_plan(
        replace(
            plan,
            steps=(
                slot,
                replace(guarded, guard={"shot": "sh01"}),
                replace(read, answer="status"),
                replace(gap, kind=StepKind.GAP, step=None, facts=frozenset({READY})),
                independent,
            ),
        )
    )
    driver.user(add=[READY, NOTES])
    assert [4] == [e.step for e in tools.external_update()]
    driver.state = replace(driver.state, selection={"shot": "sh01"})
    assert [1] == [e.step for e in tools.external_update()]
    assert not _filler(tools).calls and not driver.executed


def test_wait_offers_resume_and_does_not_answer_itself(host: tuple[PlanTools, FakeDriver]) -> None:
    """Offer continuation without answering the user's question automatically."""
    tools, driver = host
    tools.session.start_plan(
        plan_for(
            Step("wait", wait_for_result=True, results_in=frozenset({READY})),
            action("save", NOTES),
        )
    )
    tools.session.advance()
    driver.user(add=[NOTES])
    assert [1] == [e.step for e in tools.external_update()]
    assert present(tools.session.state).status is PlanStatus.WAITING
    driver.user(add=[READY])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [EventKind.RESUME_OFFERED] == [e.kind for e in tools.external_update()]
    assert [] == tools.external_update()
    assert present(tools.session.state).status is PlanStatus.OFFERED
    assert not driver.executed


def test_result_arriving_before_a_wait_starts_can_be_verified(
    host: tuple[PlanTools, FakeDriver],
) -> None:
    """Recognize an external result that arrived before the wait began."""
    tools, driver = host
    tools.session.start_plan(
        plan_for(
            action("select", SHOT),
            Step("wait", wait_for_result=True, results_in=frozenset({READY})),
        )
    )
    driver.user(add=[READY])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [1] == [e.step for e in tools.external_update()]
    assert 1 == tools.plan_status()["current_step"]
    assert not driver.executed


@pytest.mark.parametrize("pause", [True, False])
def test_automatic_continuation_only_runs_after_an_active_wait(
    host: tuple[PlanTools, FakeDriver], pause: bool
) -> None:
    """Limit automatic continuation to active waits that actually became ready."""
    tools, driver = host
    tools.configure_auto_continue(True)
    tools.session.start_plan(
        plan_for(
            Step("wait", wait_for_result=True, results_in=frozenset({READY})),
            action("save", NOTES),
        )
    )
    tools.session.advance()

    if pause:
        tools.session.turn(Turn.PAUSE)

    driver.user(add=[READY])
    tools.external_update()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert tools.plan_status()["status"] == ("offered" if pause else "done")
    assert [s.id for s in driver.executed] == ([] if pause else ["save"])
    assert [] == tools.external_update()


@pytest.mark.parametrize("version", ["v004", "*"])
def test_long_plan_refresh_bounds_fact_comparisons(
    host: tuple[PlanTools, FakeDriver], monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    """Verify the last of 5,000 shots twice without rescanning every shot for each step."""
    tools, driver = host
    count = 5000
    steps = [
        action(
            str(i), Fact.of("reviewed", shot=str(i)),
            requires=[Fact.of("ready", shot=str(i), version=version)],
        )
        for i in range(count)
    ]
    tools.session.start_plan(plan_for(*steps))
    driver.user(add=[Fact.of("ready", shot=str(i), version="v004") for i in range(count)])
    driver.user(add=steps[-1].results_in)
    original = ranking.fact_satisfied
    comparisons = 0

    def counted(required: Fact, known: Fact) -> bool:
        nonlocal comparisons
        comparisons += 1

        if comparisons > 8 * count:
            pytest.fail("Progress verification is scanning unrelated shots.")

        return original(required, known)

    monkeypatch.setattr(ranking, "fact_satisfied", counted)
    monkeypatch.setattr(tracking, "fact_satisfied", counted)
    assert [count - 1] == [event.step for event in tools.external_update()]
    assert [] == tools.external_update()
    assert not driver.executed


@pytest.mark.parametrize("known", ["*", "<version>", "v004", "v003"])
@pytest.mark.parametrize("required", ["*", "v004"])
def test_manual_progress_preserves_fact_matching(
    host: tuple[PlanTools, FakeDriver], known: str, required: str
) -> None:
    """Match wildcards and host placeholders only for the requested shot and argument keys."""
    tools, driver = host
    requirement = Fact.of("ready", shot="30", version=required)
    evidence = Fact.of("ready", shot="30", version=known)
    tools.session.start_plan(plan_for(action("save", NOTES, requires=[requirement])))
    driver.user(add=[
        NOTES, evidence, Fact.of("ready", shot="31", version="v004"),
        Fact.of("ready", shot="30", variant="v004"),
    ])
    assert bool(tools.external_update()) == ranking.fact_satisfied(requirement, evidence)


def test_resume_form_after_wait(host: tuple[PlanTools, FakeDriver]) -> None:
    """A declined resume form leaves the waiting plan under user control."""
    tools, driver = host
    tools.session.start_plan(plan_for(
        Step("wait", wait_for_result=True, results_in=frozenset({READY})), action("save", NOTES),
    ))
    tools.session.advance()
    driver.user(add=[READY])
    tools.external_update()
    forms = PlanForms(tools, lambda _: [], allow_running=True)
    pending = forms.begin("resume", "acp")
    forms.finish("resume", "acp", pending.token, None)
    assert not driver.executed
    pending = forms.begin("resume", "acp")
    forms.finish("resume", "acp", pending.token, {"value": True})
    assert present(tools.session.state).status is not PlanStatus.OFFERED
