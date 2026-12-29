"""Propose, reject steps, re-plan, approve, and continue at a step after a pause."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from checks import present, record, records

if TYPE_CHECKING:
    from clew.plugins import Itemizer, Judge
    from clew.ranking import Library


import asyncio
import threading
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from clew import (
    AuthoringTools,
    DriverError,
    Fact,
    ObservedState,
    PlanTools,
    ToolFailure,
    load_library,
)
from clew.config import RankingConfig
from clew.index import SearchIndex
from clew.model import Scenario, Screen, Step, Target
from clew.plan_tools import planning_guide
from clew.planning import Plan, PlannedStep, Planner, Rejection, StepKind, StepRole, banned_keys
from clew.plugins import Feedback, GapFillResult
from clew.ranking import Library, curated_fill
from clew.session import Session, Turn
from clew.tracking import PlanStatus, PlanTracker, TrackerState
from fakes import FakeDriver
from request_suite import UnexpectedAI

SCENARIOS = Path(__file__).parent / "fixtures" / "ranking" / "scenarios"
START = ObservedState(
    visible=frozenset({"project_picker", "shot_list", "chat"}),
    facts=frozenset({Fact.of("logged_in")}),
)
INTENTS = [
    "open the shot in the shot list",
    "open the versions tab of the shot",
    "play the latest version of the shot",
]


class Splitter:
    """An itemizer that is also guided: it records what it was told."""

    def __init__(self) -> None:
        """Start with no recorded feedback."""
        self.calls: list[tuple[str, tuple[str, ...], Feedback]] = []

    def itemize(self, request: str) -> list[str]:
        """Always split into the sample intents."""
        return INTENTS

    def itemize_guided(
        self, request: str, previous: Sequence[str], feedback: Feedback
    ) -> list[str]:
        """Record the feedback and drop all but the first two intents."""
        self.calls.append((request, tuple(previous), feedback))

        return list(previous[:2])


# ----------------------------------------------------------------------------- running plans


class Flaky(FakeDriver):
    """Fails on one step until told to stop, like a slow or broken control."""

    def __init__(self, state: ObservedState, bad: str) -> None:
        """Fail whenever the step with id ``bad`` runs."""
        super().__init__(state)
        self.bad = bad

    def execute(self, step: Step) -> None:
        """Run the step, or raise ``DriverError`` for the bad one."""
        if step.id == self.bad:

            raise DriverError("not ready")

        super().execute(step)


@pytest.fixture(scope="module")
def library() -> dict[str, Scenario]:
    """Load the test scenarios."""
    return load_library(SCENARIOS)


@pytest.fixture(scope="module")
def index(library: dict[str, Scenario]) -> SearchIndex:
    """Build the search index once."""
    return SearchIndex.build(library)


def make_planner(
    library: dict[str, Scenario],
    index: SearchIndex,
    *,
    itemizer: Itemizer | None = None,
    judge: Judge | None = None,
    ui_surfaces: dict[str, str] | None = None,
) -> Planner:
    """Build a planner with optional AI plugins and UI surfaces."""
    return Planner(
        library,
        index,
        RankingConfig(use_meaning=False),
        itemizer=itemizer,
        judge=judge,
        ui_surfaces=ui_surfaces,
    )


def _refs_for(plan: Plan, scenario: str) -> list[int]:
    return [i for i, s in enumerate(plan.steps) if s.scenario == scenario]


# ----------------------------------------------------------------------------- planner


def test_rejected_step_is_banned_and_accepted_parts_stay(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Replace only rejected work while retaining accepted steps."""
    planner = make_planner(library, index)
    first = planner.plan(INTENTS, START)
    versions = _refs_for(first, "review_version")
    assert versions and _refs_for(first, "open_shot")

    second = planner.replan(first, versions, START, note="not that workflow")

    assert [s.ref for s in second.steps if s.scenario == "open_shot"] == [
        s.ref for s in first.steps if s.scenario == "open_shot"
    ]
    assert not any(s.scenario == "review_version" for s in second.steps)
    assert {r.ref for r in second.rejections} >= {first.steps[i].ref for i in versions}


def test_rejections_add_up_over_retries_and_are_scoped_to_one_request(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Accumulate bans within one request and clear them for the next."""
    planner = make_planner(library, index)
    first = planner.plan(INTENTS, START)
    second = planner.replan(first, _refs_for(first, "review_version"), START)
    third = planner.replan(second, _refs_for(second, "compare_versions"), START)

    assert len(third.rejections) > len(second.rejections) > 0
    assert not any(s.scenario in ("review_version", "compare_versions") for s in third.steps)
    # Nothing is remembered by the planner: a new request starts clean.
    assert planner.plan(INTENTS, START).path == first.path


def test_rejecting_a_step_only_bans_it_for_the_intents_it_served(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Limit a rejected step's ban to the intents it originally served."""
    planner = make_planner(library, index)
    first = planner.plan(INTENTS, START)
    bad = first.steps[_refs_for(first, "review_version")[0]]
    second = planner.replan(first, [first.steps.index(bad)], START)
    ban = next(r for r in second.rejections if r.ref == bad.ref)
    assert ban.intents == tuple(dict.fromkeys(first.intents[k] for k in bad.intent_indices))
    # The same step can still serve an intent that was not rejected.
    other = planner.plan(["open the versions tab of a different thing"], START)
    assert () == other.rejections


def test_bad_index_is_an_error(library: dict[str, Scenario], index: SearchIndex) -> None:
    """Reject out-of-range step numbers before replanning."""
    planner = make_planner(library, index)
    plan = planner.plan(INTENTS, START)

    with pytest.raises(IndexError):
        planner.replan(plan, [len(plan.steps)], START)


def test_guided_itemizer_gets_the_feedback_and_may_change_the_intents(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Pass correction feedback to the guided itemizer so it can revise the intents."""
    splitter = Splitter()
    planner = make_planner(library, index, itemizer=splitter)
    first = planner.plan_request("open a shot, versions, then play", START)
    assert "open a shot, versions, then play" == first.request

    rejected = [i for i, step in enumerate(first.steps) if 2 in step.intent_indices]
    second = planner.replan(first, rejected, START, note="I only want to open the versions tab")

    request, previous, feedback = splitter.calls[0]
    assert request == first.request and previous == first.intents
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "I only want to open the versions tab" == feedback.note
    assert feedback.rejected[-1].startswith(first.steps[-1].ref)
    assert feedback.accepted[0].startswith(first.steps[0].ref)
    assert second.intents == tuple(INTENTS[:2])


def test_revising_one_intent_keeps_accepted_context_from_the_same_scenario(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Retain accepted context when another intent in the scenario changes."""
    planner = make_planner(library, index)
    first = planner.plan(INTENTS, START)
    assert [
        "review_version/pick-version",
        "review_version/read-status",
        "review_version/play-version",
    ] == first.path[-3:]

    updated = planner.replan(
        first,
        [len(first.path) - 1],
        START,
        revised_intents=[*INTENTS[:2], "open the task list"],
        require_guidance=True,
    )

    assert [*first.path[:-1], "update_task/open-tasks"] == updated.path


def test_itemizer_without_guided_support_keeps_the_intents(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Keep original intents when the itemizer lacks guided revision support."""
    planner = make_planner(library, index, itemizer=SimpleNamespace(itemize=lambda r: INTENTS))
    first = planner.plan_request("anything", START)
    second = planner.replan(first, [0], START, note="no")
    assert second.intents == first.intents


def test_guided_judge_is_used_for_ties_when_feedback_exists(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Use review feedback when a guided judge resolves a tie."""
    seen: list[Feedback] = []

    class Judge:
        def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
            return list(range(len(candidates)))

        def judge_guided(
            self, intent: str, candidates: Sequence[Sequence[Step]], feedback: Feedback
        ) -> list[int]:
            seen.append(feedback)

            return list(range(len(candidates)))

    planner = make_planner(library, index, judge=Judge())
    planner.config = RankingConfig(use_meaning=False, judge_margin=10.0)
    first = planner.plan(["play the version of the shot"], START)
    assert not seen  # a first plan has no feedback
    planner.replan(first, [0], START, note="wrong one")
    assert all(f.note == "wrong one" for f in seen)


# ----------------------------------------------------------------------------- session


def make_session(
    library: dict[str, Scenario],
    index: SearchIndex,
    driver: FakeDriver | None = None,
    *,
    defaults: bool = False,
) -> Session:
    """Build a session on a fake driver and gap filler."""
    planner = make_planner(library, index, itemizer=SimpleNamespace(itemize=lambda r: INTENTS))
    driver = driver or FakeDriver(START)
    filler = SimpleNamespace(fill=lambda facts, intent, pins: GapFillResult(True))

    return Session(
        planner, PlanTracker(driver, library=planner.lib), filler, use_example_defaults=defaults
    )


def test_propose_runs_nothing_until_approved(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Keep a proposal inert until the user grants approval."""
    driver = FakeDriver(START)
    session = make_session(library, index, driver)
    proposal = session.propose("open shot sh0040, then play it")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert proposal.plan.steps and not driver.executed
    assert session.state is None
    assert "shot" in proposal.unbound  # nobody has said which shot yet

    session.bind([("shot", "sh0040"), ("project", "ORBIT")])
    session.approve()
    assert driver.executed
    assert session.proposal is None


def test_revise_keeps_typed_values_and_example_defaults_are_marked(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Distinguish typed values from example defaults across revisions."""
    session = make_session(library, index, defaults=True)
    first = session.propose("go", {"shot": "sh0099"})
    assert first.bindings["shot"] == "sh0099" and "shot" not in first.defaults
    assert "project" in first.defaults  # only an example value, so the UI can ask for a real one

    second = session.revise([len(first.plan.steps) - 1], note="no")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 1 == second.revision
    assert "sh0099" == second.bindings["shot"]
    assert second.plan.rejections


def test_approve_or_revise_without_a_proposal_fails(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Reject approval or revision without a pending proposal."""
    session = make_session(library, index)

    with pytest.raises(ValueError):
        session.approve()

    with pytest.raises(ValueError):
        session.revise([0])


# ----------------------------------------------------------------------------- pauses


def facts_driver(facts: set[Fact]) -> tuple[SimpleNamespace, list[str]]:
    """Make a driver that adds each step's results to ``facts`` and logs ids."""
    ran: list[str] = []

    def execute(step: Step) -> None:
        ran.append(step.id)
        facts.update(step.results_in)

    observe = lambda: ObservedState(facts=frozenset(facts))  # noqa: E731

    return SimpleNamespace(execute=execute, observe=observe), ran


def _chained_steps(names: Sequence[str]) -> list[PlannedStep]:
    """Plan one step per name, each requiring the result of the one before."""
    steps = []

    for i, name in enumerate(names):
        requires = frozenset({Fact.of(names[i - 1])}) if i else frozenset()
        step = Step(f"s{name}", requires=requires, results_in=frozenset({Fact.of(name)}))
        steps.append(PlannedStep(StepKind.GUIDED, StepRole.MATCH, name, (i,), "chain", step))

    return steps


def chain_plan() -> Plan:
    """Build a four-step plan where each step requires the one before."""
    names = ["a", "b", "c", "d"]
    steps = _chained_steps(names)

    return Plan(tuple(names), tuple(steps), 0.0)


def test_stepwise_user_action_survives_pause_and_round_trip() -> None:
    """Preserve a pending personal action across a pause and serialization."""
    facts: set[Fact] = set()
    driver, ran = facts_driver(facts)
    session = Session(
        cast(Planner, SimpleNamespace()), PlanTracker(driver, stepwise=True), SimpleNamespace()
    )
    plan = chain_plan()
    first, second, *later = plan.steps
    assert second.step
    personal = replace(second, step=replace(second.step, user_input=True))
    session.start_plan(replace(plan, steps=(first, personal, *later)))
    assert not ran
    session.advance()
    assert ["sa"] == ran
    state = session.state
    assert state is not None
    session.state = state.from_dict(state.to_dict())
    session.tracker.pause(session.state, "pause")
    facts.add(Fact.of("unrelated"))
    session.turn(Turn.RESUME)
    assert 1 == session.state.current

    with pytest.raises(ValueError, match="required user action"):
        session.jump_to(2)

    session.advance()
    assert ["sa"] == ran
    facts.add(Fact.of("b"))
    session.advance()
    assert ran == ["sa"] and session.state.current == 2
    session.advance()
    assert ["sa", "sc"] == ran
    session.advance()
    assert ["sa", "sc", "sd"] == ran
    assert session.state.status is PlanStatus.DONE


def test_stepwise_rechecking_a_form_does_not_execute_the_dependent_action() -> None:
    """Recheck a form without dispatching the action that depends on it."""
    facts: set[Fact] = set()
    driver, ran = facts_driver(facts)
    filler = SimpleNamespace(fill=lambda *_: GapFillResult(False))
    session = Session(cast(Planner, SimpleNamespace()), PlanTracker(driver, stepwise=True), filler)
    plan = chain_plan()
    session.start_plan(replace(plan, steps=plan.steps[1:]))
    session.advance()
    assert session.state and session.state.question
    facts.add(Fact.of("a"))
    assert session.recheck_gap()
    assert session.state.current == 0 and not ran
    session.advance()
    assert ["sb"] == ran


def _waiting_on_job(
    driver: SimpleNamespace, finished: Fact
) -> tuple[Session, TrackerState]:
    """Start a stepwise plan that is waiting for an external job."""
    # wanna-split: ignore[WS213]  # already one named step
    gap = PlannedStep(StepKind.GAP, StepRole.REQUIREMENT, "wait", (), facts=frozenset({finished}))
    plan = chain_plan()
    session = Session(
        cast(Planner, SimpleNamespace()), PlanTracker(driver, stepwise=True), SimpleNamespace()
    )
    session.start_plan(replace(plan, steps=(gap, plan.steps[0])))
    session.advance()
    state = session.state
    assert state and state.status is PlanStatus.WAITING

    return session, state


def test_stepwise_explicit_job_gap_waits_and_offers_resume_after_pause() -> None:
    """Offer to resume after an external job completes during a pause."""
    facts: set[Fact] = set()
    driver, ran = facts_driver(facts)
    finished = Fact.of("finished", job="current")
    session, state = _waiting_on_job(driver, finished)
    session.tracker.pause(state, "pause")
    facts.add(finished)
    session.tracker.tick(state)
    assert state.status is PlanStatus.OFFERED
    assert not session.advance() and not ran
    session.answer(True)
    assert state.current == 1 and not ran
    session.advance()
    assert ["sa"] == ran


def test_stepwise_repair_stops_before_the_requested_action() -> None:
    """Stop after a stepwise repair before performing the requested action."""
    facts: set[Fact] = set()
    driver, ran = facts_driver(facts)
    plan = chain_plan()
    library = {"chain": Scenario("chain", tuple(s.step for s in plan.steps if s.step))}
    tracker = PlanTracker(driver, library=library, stepwise=True)
    session = Session(cast(Planner, SimpleNamespace()), tracker, SimpleNamespace())
    session.start_plan(plan)
    session.advance()
    facts.clear()
    session.turn(Turn.RESUME)
    assert ["sa"] == ran
    assert session.state and session.state.path[:2] == ["chain/sa", "chain/sa"]
    session.advance()
    assert ["sa", "sa"] == ran
    session.advance()
    assert ["sa", "sa", "sb"] == ran


def test_continue_at_step_after_a_pause_repairs_only_what_the_step_needs() -> None:
    """Repair only the requested destination's prerequisites after a pause."""
    facts: set[Fact] = set()
    driver, ran = facts_driver(facts)
    asked: list[frozenset[Fact]] = []

    def fill(wanted: frozenset[Fact], intent: str, pins: object) -> GapFillResult:
        asked.append(frozenset(wanted))
        facts.update(wanted)

        return GapFillResult(True)

    session = Session(
        cast(Planner, SimpleNamespace()), PlanTracker(driver), SimpleNamespace(fill=fill)
    )
    session.state = session.tracker.start(chain_plan())
    session.tracker.tick(session.state)  # step 1 and step 2 run
    session.tracker.tick(session.state)
    session.turn(Turn.PAUSE)  # the user wanders off to another screen
    assert session.state.status is PlanStatus.PAUSED
    facts.clear()  # the user cleared the previous selections
    asked.clear()

    events = session.jump_to(3)

    assert cast(PlanStatus, session.state.status) is PlanStatus.DONE, events
    assert "sd" == ran[-1]
    assert [frozenset({Fact.of("c")})] == asked  # only what step 4 needed, not a replay of 1-3
    progress = [s.progress.value for s in session.state.steps]
    assert progress[:2] == ["ran", "ran"] and progress[2] == "skipped"


def test_continue_at_step_rejects_a_bad_number() -> None:
    """Reject invalid continuation positions."""
    driver, _ = facts_driver(set())
    session = Session(cast(Planner, SimpleNamespace()), PlanTracker(driver), SimpleNamespace())

    with pytest.raises(ValueError):
        session.jump_to(0)  # no plan yet

    session.start_plan(chain_plan())

    with pytest.raises(IndexError):
        session.jump_to(9)


# ----------------------------------------------------------------------------- tools


def test_tools_round_trip_with_one_based_numbers(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Preserve one-based step numbering across planning tool calls."""
    session = make_session(library, index)
    tools = PlanTools(session, response_version=1)
    proposed = tools.propose_plan("open shot sh0040", {"project": "ORBIT", "shot": "sh0040"})
    steps = proposed["steps"]
    assert isinstance(steps, list) and steps[0]["number"] == 1

    assert session.proposal is not None
    rejected = [
        i for i, step in enumerate(session.proposal.plan.steps, 1) if 2 in step.intent_indices
    ]
    revised = tools.revise_plan(rejected, revised_intents=INTENTS[:2])
    assert revised["revision"] == 1 and revised["rejected"]

    done = tools.approve_plan()
    assert done["status"] in {s.value for s in PlanStatus}
    again = tools.continue_at_step(1)
    assert again["steps"]
    assert tools.plan_status()["steps"]


def test_pending_rejection_uses_original_numbers_until_corrected(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Keep the original step numbers until a pending correction is resolved."""
    session = make_session(library, index)
    tools = PlanTools(session, response_version=1)
    tools.propose_plan("open a shot, show versions, then play")
    original = session.proposal
    assert original is not None
    rejected = [i for i, step in enumerate(original.plan.steps, 1) if 2 in step.intent_indices]
    note = "Open the task list instead of playing the version."
    result = tools.revise_plan(rejected, note)
    assert session.proposal is original

    for reply in [
        result, tools.show_plan(), tools.plan_status(), tools.set_slots([("shot", "sh1")])
    ]:
        assert reply["revision_applied"] is False
        issue = records(reply["issues"])[0]
        # wanna-split: ignore[WS204]  # the assertions are the test
        assert issue["code"] == "step_rejected" and issue["next"] == "revise"
        assert issue["rejected_steps"] == rejected
        assert "revised_intents" in issue["guidance"]

    with pytest.raises(ValueError, match="pending correction"):
        session.approve()

    revised = tools.revise_plan(rejected, note, [*INTENTS[:2], "open the task list"])
    assert revised["revision_applied"] is True
    assert not any(i["code"] == "step_rejected" for i in records(tools.show_plan()["issues"]))


def test_failed_revision_of_denied_plan_stays_with_its_id(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Retain the denied plan's identity when revision fails."""
    tools = PlanTools(make_session(library, index), response_version=1)
    tools.propose_plan("open a shot, show versions, then play")
    tools.approve_plan()
    denied = tools.deny_plan()["denied_plan"]
    assert isinstance(denied, int)
    tools.propose_plan("another request")
    before = tools.show_plan()
    tools.session.planner.itemizer = SimpleNamespace(itemize=lambda text: [text])
    failed = tools.revise_plan([3], "Synchronize the quantum toaster.", denied_plan=denied)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert failed["revision_applied"] is False and failed["denied_plan"] == denied
    assert "step_rejected" == records(failed["issues"])[0]["code"]
    assert [] == failed["steps"]
    assert tools.show_plan() == before


def test_revision_reports_the_corrected_intent_when_no_scenario_covers_it(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Explain which corrected intent remains unsupported."""
    session = make_session(library, index)
    tools = PlanTools(session, response_version=1)
    tools.propose_plan("open a shot, show versions, then play")
    assert session.proposal is not None
    rejected = [
        i for i, step in enumerate(session.proposal.plan.steps, 1) if 2 in step.intent_indices
    ]

    replacement = "synchronize the quantum toaster"
    result = tools.revise_plan(rejected, replacement, [*INTENTS[:2], replacement])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "needs_guidance" == result["revision_status"]
    assert result["revision_applied"] is True
    assert 1 == result["revision"]
    assert [replacement] == result["uncovered_intents"]
    assert isinstance(result["guidance"], str) and replacement in str(result["guidance"])

    for reply in (result, tools.show_plan(), tools.plan_status()):
        assert reply["revision_applied"] is True
        issue = records(reply["issues"])[0]
        # wanna-split: ignore[WS204]  # the assertions are the test
        assert issue["code"] == "step_rejected" and "rejected_steps" not in issue
        assert issue["previous_rejected_steps"] == rejected
        assert [replacement] == issue["uncovered_intents"]

    tools.approve_plan()
    assert not any(i["code"] == "step_rejected" for i in records(tools.show_plan()["issues"]))


def test_tool_errors_are_tool_failures(library: dict[str, Scenario], index: SearchIndex) -> None:
    """Return planning errors through the tool failure contract."""
    tools = PlanTools(make_session(library, index), response_version=1)

    with pytest.raises(ToolFailure):
        tools.approve_plan()

    with pytest.raises(ToolFailure):
        tools.revise_plan([1])

    assert {d.name for d in tools.definitions()} >= {"propose_plan", "continue_at_step"}


def test_planning_guide_says_when_to_plan_and_lists_what_scenarios_cover() -> None:
    """Explain when to plan and which authored workflows are available."""
    def guide(count: int) -> str:
        scenarios = {
            f"s{i}": Scenario(
                name=f"Task {i}",
                steps=(
                    Step("silent", action="look around"),
                    *(
                        Step(f"p{n}", action="act", phrases=(f"do {i}.{n}", "other"))
                        for n in range(4)
                    ),
                ),
            )
            for i in range(count)
        }

        return planning_guide(make_planner(scenarios, SearchIndex.build(scenarios)))

    text = guide(2)
    assert "call propose_plan before any other tool" in text
    assert '- Task 0 (for example "do 0.0"; "do 0.1"; "do 0.2")' in text
    assert "- Task 1 (" in text and "other" not in text.split("these tasks.")[1]
    assert "more" not in text.splitlines()[-1]
    # A large library cannot flood the prompt.
    capped = guide(43).splitlines()
    assert 40 == sum(line.startswith("- Task") for line in capped)
    assert "- and 3 more" == capped[-1]


def test_set_slots_tool_accepts_an_object_and_rejects_pairs(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Keep the JSON object contract when the Python method takes pairs."""
    tools = PlanTools(make_session(library, index), response_version=1)
    tools.propose_plan("open a shot")

    with pytest.raises(ToolFailure, match="values must be object"):
        tools.call("set_slots", {"values": [["shot", "sh0050"]]})

    result = tools.call("set_slots", {"values": {"shot": "sh0050"}})
    assert "sh0050" == record(result["bindings"])["shot"]


def test_mcp_server_serves_the_plan_tools(library: dict[str, Scenario], index: SearchIndex) -> None:
    """Expose planning operations through a live MCP server."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from clew.mcp_server import build_server

    tools = PlanTools(make_session(library, index), response_version=1)
    server = build_server(AuthoringTools(), plan=tools)
    assert "call propose_plan before any other tool" in str(server.instructions)
    assert "propose_plan before" not in str(build_server(AuthoringTools()).instructions)

    async def run() -> tuple[set[str], object]:
        listed = {tool.name for tool in await server.list_tools()}
        await server.call_tool("propose_plan", {"request": "open a shot"})
        await server.call_tool("set_slots", {"values": {"shot": "sh0050"}})
        assert "sh0050" == record(tools.show_plan()["bindings"])["shot"]
        revised = await server.call_tool("revise_plan", {"rejected_steps": [1], "note": "no"})

        return listed, revised

    listed, revised = asyncio.run(run())
    assert listed >= {d.name for d in tools.definitions()}
    assert "revision" in str(revised)


def test_mcp_ui_preference_changes_route_without_rejecting_steps() -> None:
    """Switch the preferred UI over MCP without rejecting any work."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server.mcpserver import MCPServer

    from clew.mcp_server import register_planning

    scenarios = {
        widget: Scenario(
            name=widget,
            steps=(Step("open", action="open the shot", action_target=Target(widget)),),
        )
        for widget in ("chat", "shot_list")
    }
    planner = Planner(
        scenarios,
        SearchIndex.build(scenarios),
        RankingConfig(use_meaning=False, retrieve_top_k=1, min_keyword=0.01),
        itemizer=SimpleNamespace(itemize=lambda request: [request]),
        ui_surfaces={"shot_list": "standalone", "chat": "chat"},
    )
    driver = FakeDriver(START)
    session = Session(planner, PlanTracker(driver, library=planner.lib), UnexpectedAI())
    server: MCPServer[None] = MCPServer("test")
    register_planning(server, PlanTools(session, response_version=1))

    async def run() -> None:
        await server.call_tool(
            "propose_plan", {"request": "open the shot", "ui_preferences": ["standalone", "chat"]}
        )
        assert session.proposal is not None
        assert ["shot_list/open"] == session.proposal.plan.path
        assert 1.0 == session.proposal.plan.steps[0].scores["ui_preference"]
        await server.call_tool(
            "revise_plan", {"rejected_steps": [], "ui_preferences": ["chat", "standalone"]}
        )
        assert ["chat/open"] == session.proposal.plan.path
        assert () == session.proposal.plan.rejections
        await server.call_tool("revise_plan", {"rejected_steps": []})
        assert ("chat", "standalone") == session.proposal.plan.ui_preferences
        await server.call_tool(
            "revise_plan", {"rejected_steps": [], "ui_preferences": ["other", "standalone"]}
        )
        assert ["shot_list/open"] == session.proposal.plan.path
        assert 0.5 == session.proposal.plan.steps[0].scores["ui_preference"]
        await server.call_tool("revise_plan", {"rejected_steps": [], "ui_preferences": []})
        assert not session.proposal.plan.ui_preferences
        assert "ui_preference" not in session.proposal.plan.steps[0].scores

    asyncio.run(run())


def _running_session(library: dict[str, Scenario], index: SearchIndex) -> tuple[Session, Flaky]:
    planner = make_planner(
        library,
        index,
        ui_surfaces={"shot_detail": "details", "version_preview": "preview"},
        itemizer=SimpleNamespace(
            itemize=lambda r: [
                "open the versions tab of the shot",
                "play the latest version of the shot",
            ]
        ),
    )
    driver = Flaky(START, bad="read-status")
    filler = SimpleNamespace(fill=lambda facts, intent, pins: GapFillResult(True))
    session = Session(planner, PlanTracker(driver, library=planner.lib), filler)

    return session, driver


def test_a_running_plan_can_be_revised_and_continues_from_where_it_is(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Continue a revised running plan from its retained progress."""
    session, driver = _running_session(library, index)
    first = session.propose("x")
    assert "review_version/play-version" == first.plan.path[-1]
    session.approve()
    assert session.state is not None
    assert session.state.steps[0].done and not session.state.steps[1].done  # stuck mid-plan

    proposal = session.revise([2], "I don't want to play it")  # reject the last step

    # wanna-split: ignore[WS204]  # the assertions are the test
    assert session.state.status is PlanStatus.PAUSED  # under review
    assert proposal.done == frozenset({0}) and proposal.revision == 1
    assert "review_version/play-version" not in proposal.plan.path
    assert proposal.plan.steps[0].ref == first.plan.steps[0].ref  # finished step is still there
    driver.bad = ""
    session.approve()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert cast(PlanStatus, session.state.status) is PlanStatus.DONE
    assert session.state.steps[0].progress.value in {"ran", "adapted"}
    assert 1 == [s.id for s in driver.executed].count("pick-version")  # not run twice
    assert "play-version" not in [s.id for s in driver.executed]


def test_discarding_a_revision_leaves_the_plan_paused_and_resumable(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Restore a resumable paused plan when a revision is discarded."""
    session, driver = _running_session(library, index)
    session.propose("x")
    session.approve()
    session.revise([2])
    session.discard()
    assert session.proposal is None and session.state is not None
    assert session.state.status is PlanStatus.PAUSED
    driver.bad = ""
    session.turn(Turn.RESUME)
    assert cast(PlanStatus, session.state.status) is PlanStatus.DONE


def test_rejecting_a_finished_step_can_run_a_correction_from_another_screen(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Allow a correction to completed work after the user wanders away."""
    session, driver = _running_session(library, index)
    driver.bad = ""
    session.propose("x")
    session.approve()
    assert session.state is not None and session.state.status is PlanStatus.DONE
    ran = [step.id for step in driver.executed]
    assert ["pick-version", "read-status", "play-version"] == ran
    assert [] == session.turn(Turn.PAUSE)
    driver.state = replace(driver.state, visible=frozenset({"chat"}))
    tools = PlanTools(session, response_version=1)

    result = tools.revise_plan(
        [3], "Open the shot instead.", revised_intents=[INTENTS[1], INTENTS[0]]
    )

    assert result["revision_applied"] is True
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert session.state.status is PlanStatus.DONE
    assert session.proposal is not None and session.proposal.done == frozenset({0, 1})
    assert "review_version/play-version" not in session.proposal.plan.path
    assert [step.id for step in driver.executed] == ran
    tools.approve_plan()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert session.state.status is PlanStatus.DONE
    assert [step.id for step in driver.executed[: len(ran)]] == ran
    assert [
        "pick-project",
        "filter-shots",
        "open-shot",
    ] == [step.id for step in driver.executed[len(ran) :]]


def test_revising_a_running_plan_works_after_a_pause(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Revise a running plan against the post-pause UI."""
    session, driver = _running_session(library, index)
    session.propose("x")
    session.approve()
    session.turn(Turn.PAUSE)  # the user wanders off
    driver.state = ObservedState(visible=frozenset({"chat"}))  # and the screen changed
    proposal = session.revise([2], "wrong step")
    driver.bad = ""
    session.approve()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert session.state is not None and session.state.status is PlanStatus.DONE
    assert "review_version/play-version" not in session.state.path
    assert 1 == proposal.revision


def test_revising_ui_preference_after_pause_keeps_completed_work(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Preserve completed work when changing UI preferences after a pause."""
    session, driver = _running_session(library, index)
    first = session.propose("x")
    session.approve()
    session.turn(Turn.PAUSE)
    driver.state = replace(
        driver.state,
        visible=frozenset({"chat", "shot_detail"}),
        facts=driver.state.facts | {Fact.of("selected", shot="sh0040")},
    )

    proposal = session.revise([], ui_preferences=["details"])

    # wanna-split: ignore[WS204]  # the assertions are the test
    assert proposal.done == frozenset({0})
    assert proposal.plan.path[0] == first.plan.path[0]
    assert "quick_play/play-latest" in proposal.plan.path
    driver.bad = ""
    session.approve()
    assert session.state is not None and session.state.status is PlanStatus.DONE
    first_id = first.plan.steps[0].step_id
    assert first_id is not None
    assert 1 == [step.id for step in driver.executed].count(first_id)


# ----------------------------------------------------------------------------- repair-step bans


def _mini_library() -> tuple[dict[str, Scenario], Library]:
    ready = frozenset({Fact.of("ready")})
    scenarios = {
        "main": Scenario(
            name="main",
            steps=(Step("go", requires=ready, results_in=frozenset({Fact.of("went")})),),
        ),
        "a_helper": Scenario(name="a_helper", steps=(Step("prep-a", results_in=ready),)),
        "b_helper": Scenario(name="b_helper", steps=(Step("prep-b", results_in=ready),)),
    }

    return scenarios, Library(scenarios)


def test_rejected_steps_are_not_used_as_automatic_repair_steps() -> None:
    """Prevent automatic repairs from reintroducing rejected steps."""
    scenarios, lib = _mini_library()
    go = scenarios["main"].steps[0]
    planned = PlannedStep(StepKind.GUIDED, StepRole.MATCH, "do it", (0,), "main", go)

    def run(rejections: tuple[Rejection, ...]) -> list[str]:
        driver = FakeDriver(ObservedState())
        tracker = PlanTracker(driver, library=lib)
        state = tracker.start(Plan(("do it",), (planned,), 0.0, rejections=rejections))
        tracker.run(state)
        assert state.status is PlanStatus.DONE

        return [s.id for s in driver.executed]

    assert "prep-a" == run(())[0]  # the cheapest repair, by default
    assert "prep-b" == run((Rejection("a_helper/prep-a"),))[0]
    assert "prep-a" == run((Rejection("a_helper/prep-a", ("some other intent",)),))[0]


def test_rejections_survive_saving_the_tracker_state() -> None:
    """Retain rejection bans across tracker serialization."""
    plan = chain_plan()
    plan = Plan(plan.intents, plan.steps, 0.0, rejections=(Rejection("x/y", ("a",)),))
    state = TrackerState.from_plan(plan)
    assert TrackerState.from_dict(state.to_dict()).rejections == plan.rejections
    legacy = state.to_dict()
    del legacy["rejections"]  # saved by an older version
    assert () == TrackerState.from_dict(legacy).rejections


def test_the_planner_picks_another_repair_step_when_one_is_rejected() -> None:
    """Find a different prerequisite repair when the first option was rejected."""
    # wanna-split: ignore[WS201]  # short arrange step, verbose return type
    _, lib = _mini_library()
    need = frozenset({Fact.of("ready")})
    args = (lib, need, frozenset[Fact](), Screen(frozenset(), frozenset()), ())
    assert [("a_helper", "prep-a")] == curated_fill(*args, depth=2, content_facts=())
    gone = banned_keys((Rejection("a_helper/prep-a"),), "anything")
    assert [("b_helper", "prep-b")] == curated_fill(*args, depth=2, content_facts=(), exclude=gone)


# ----------------------------------------------------------------------------- uncovered requests


def test_an_uncovered_request_is_rejected_with_guidance_not_a_dead_end(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Offer a way forward when no scenario covers the request."""
    planner = make_planner(
        library, index, itemizer=SimpleNamespace(itemize=lambda r: ["reticulate the splines"])
    )
    filler = SimpleNamespace(fill=lambda facts, intent, pins: GapFillResult(True))
    tools = PlanTools(
        Session(planner, PlanTracker(FakeDriver(START), library=planner.lib), filler),
        response_version=1,
    )

    proposed = tools.propose_plan("reticulate the splines")

    assert proposed["covered"] is False
    assert ["reticulate the splines"] == proposed["uncovered_intents"]
    guidance = str(proposed["guidance"])
    assert "not a dead end" in guidance and "ask the user" in guidance

    with pytest.raises(ToolFailure, match="not a dead end"):
        tools.approve_plan()


def test_a_partly_covered_request_names_only_the_uncovered_part(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Identify only the missing portion of a partially covered request."""
    planner = make_planner(
        library,
        index,
        itemizer=SimpleNamespace(
            itemize=lambda r: ["open the versions tab of the shot", "reticulate the splines"]
        ),
    )
    filler = SimpleNamespace(fill=lambda facts, intent, pins: GapFillResult(True))
    tools = PlanTools(
        Session(planner, PlanTracker(FakeDriver(START), library=planner.lib), filler),
        response_version=1,
    )
    proposed = tools.propose_plan("x")
    assert proposed["covered"] is True
    assert ["reticulate the splines"] == proposed["uncovered_intents"]
    assert "only the other steps" in str(proposed["guidance"])
    steps = proposed["steps"]
    assert isinstance(steps, list)
    assert any(step["needs_host_help"] is False for step in steps)
    assert [
        "reticulate the splines"
    ] == [step["intent"] for step in steps if step["needs_host_help"]]


def test_show_plan_reads_the_proposal_and_then_the_running_plan(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Show the pending proposal before approval and live progress afterward."""
    session, _ = _running_session(library, index)
    tools = PlanTools(session, response_version=1)
    assert "none" == tools.show_plan()["phase"]
    tools.propose_plan("x")
    shown = tools.show_plan()
    assert shown["phase"] == "proposal" and records(shown["steps"])[0]["progress"] == "pending"
    assert session.state is None  # reading changes nothing
    tools.approve_plan()
    running = tools.show_plan()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "running" == running["phase"]
    assert records(running["steps"])[0]["progress"] in {"ran", "adapted"}
    assert "pending" == records(running["steps"])[1]["progress"]


def test_rejecting_one_step_of_a_matched_scenario_keeps_the_others(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Replace a rejected scenario step without losing its neighbors."""
    planner = make_planner(library, index)
    first = planner.plan(["open the shot in the shot list"], START)
    refs = first.path
    assert len(refs) >= 3 and {s.unit for s in first.steps} == {first.steps[0].unit}  # one unit
    last = len(refs) - 1

    second = planner.replan(first, [last], START)

    assert second.path[:last] == refs[:last]  # the accepted steps are all still there
    assert refs[last] not in second.path
    third = planner.replan(second, [0], START)
    assert refs[0] not in third.path  # several retries add up


def test_steps_read_with_the_real_values_not_placeholders(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Display resolved record values in place of template placeholders."""
    tools = PlanTools(make_session(library, index), response_version=1)
    before = tools.propose_plan("open sh0040", {"project": "ORBIT"})
    assert any("<shot>" in s["text"] for s in records(before["steps"]))  # no shot yet
    after = tools.set_slots([("shot", "sh0050")])
    texts = " ".join(s["text"] for s in records(after["steps"]))
    assert "sh0050" in texts and "<shot>" not in texts and "ORBIT" in texts
    assert all(
        s["text"] for s in records(after["steps"])
    )  # steps with only a look still have words


def test_a_step_that_already_ran_is_never_planned_to_run_again(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Prevent retained completed actions from being scheduled twice."""
    planner = make_planner(library, index)
    first = planner.plan(["open the shot in the shot list"], START)
    assert 3 == len(first.path)
    ran = [first.steps[0].ref]

    now = replace(START, facts=START.facts | {Fact.of("selected", project="ORBIT")})  # what it did

    second = planner.replan(first, [2], now, ran=ran)

    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ran[0] not in second.path  # it is done; the new plan does not do it again
    assert first.steps[1].ref in second.path  # the other accepted step is still there
    assert first.steps[2].ref not in second.path  # the rejected one is gone


def test_mcp_plan_tools_run_off_the_event_loop_and_tell_the_host(
    library: dict[str, Scenario], index: SearchIndex
) -> None:
    """Keep the MCP event loop responsive and notify the host of plan changes."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server.mcpserver import MCPServer

    from clew.mcp_server import register_planning

    seen: list[tuple[bool, object]] = []
    tools = PlanTools(make_session(library, index), response_version=1)
    server: MCPServer[None] = MCPServer(name="t")

    def changed() -> None:
        on_main = threading.current_thread() is threading.main_thread()
        seen.append((on_main, tools.show_plan()["phase"]))

    register_planning(server, tools, changed)

    async def run() -> None:
        await server.call_tool("propose_plan", {"request": "open a shot"})

    asyncio.run(run())
    assert [(False, "proposal")] == seen  # a worker thread, after the plan exists


@pytest.mark.parametrize("guided", [True, False])
def test_mcp_rejection_and_correction_replace_the_selected_steps(
    library: dict[str, Scenario], index: SearchIndex, guided: bool
) -> None:
    """Apply a correction and rejection together through MCP."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server.mcpserver import MCPServer

    from clew.mcp_server import register_planning

    replacement = [*INTENTS[:2], "open the task list"]
    note = "Open the task list instead of playing the version."

    class GuidedSplitter(Splitter):
        def itemize_guided(
            self, request: str, previous: Sequence[str], feedback: Feedback
        ) -> list[str]:
            assert feedback.note == note
            assert any("play-version" in step for step in feedback.rejected)
            assert any("open-shot" in step for step in feedback.accepted)

            return replacement

    driver = FakeDriver(START)
    itemizer = GuidedSplitter() if guided else SimpleNamespace(itemize=lambda r: INTENTS)
    planner = make_planner(library, index, itemizer=itemizer)
    session = Session(planner, PlanTracker(driver), SimpleNamespace())
    tools = PlanTools(session, response_version=1)
    server: MCPServer[None] = MCPServer(name="t")
    published = []
    register_planning(server, tools, lambda: published.append(tools.show_plan()))

    async def run() -> None:
        await server.call_tool("propose_plan", {"request": "open a shot, show versions, then play"})
        first = session.proposal
        assert first is not None
        rejected = [i for i, step in enumerate(first.plan.steps, 1) if 2 in step.intent_indices]
        accepted = [ref for i, ref in enumerate(first.plan.path, 1) if i not in rejected]
        args: dict[str, object] = {"rejected_steps": rejected, "note": note}

        async def revise(arguments: dict[str, object]) -> dict[str, object]:
            response = await server.call_tool("revise_plan", arguments)
            assert hasattr(response, "is_error")
            assert not response.is_error
            assert hasattr(response, "structured_content")
            assert response.structured_content is not None

            return cast("dict[str, object]", response.structured_content)

        result = await revise(args)

        if not guided:
            assert "needs_guidance" == result["revision_status"]
            assert result["revision_applied"] is False
            assert "revised_intents" in str(result["guidance"])
            assert session.proposal is first
            assert 1 == len(published)  # Only the original proposal was published.
            assert result["revision"] == published[0]["revision"]
            assert result["intents"] == published[0]["intents"] == INTENTS
            assert result["steps"] == published[0]["steps"]
            result = await revise({**args, "revised_intents": replacement[-1:]})
            assert "needs_guidance" == result["revision_status"]
            assert "accepted step" in str(result["guidance"])
            assert session.proposal is first
            assert 1 == len(published)
            result = await revise({**args, "revised_intents": replacement})

        assert "revised" == result["revision_status"]
        assert result["revision_applied"] is True
        assert result["intents"] == replacement
        assert len(published) == 2 and published[-1]["revision"] == 1
        assert published[-1]["intents"] == replacement
        assert [
            *accepted,
            "update_task/open-tasks",
        ] == [step["ref"] for step in records(result["steps"])]
        assert all(
            replacement[-1] in ban.intents for ban in present(session.proposal).plan.rejections
        )
        assert not driver.executed

    asyncio.run(run())


def _report_library() -> dict[str, Scenario]:
    """Build a scenario that opens an area, then its latest report, then reads it."""
    selected_area = Fact.of("selected", area="<area>")
    # wanna-split: ignore[WS201]  # already one named step
    selected_report = Fact.of("selected", report="*")
    scenario = Scenario(
        "reports",
        steps=(
            Step(
                "pick",
                action="open the <area> area",
                phrases=("open area <area>",),
                action_target=Target.parse("areas/row[<area>]"),
                results_in=frozenset({selected_area}),
            ),
            Step(
                "latest",
                action="open the latest report",
                action_target=Target("reports"),
                requires=frozenset({selected_area}),
                results_in=frozenset({selected_report}),
            ),
            Step(
                "read",
                look="the report summary",
                phrases=("read the summary",),
                explanation_target=Target("summary"),
                requires=frozenset({selected_report}),
            ),
        ),
        examples=({"area": "sample"},),
    )
    library = {scenario.name: scenario}

    return library


@pytest.mark.parametrize("rejected", [[], [1]], ids=["correction only", "reject and correct"])
def test_revising_an_uncovered_request_preserves_each_explicit_record(rejected: list[int]) -> None:
    """Preserve every named record when revising unsupported work."""
    library = _report_library()
    planner = make_planner(library, SearchIndex.build(library))
    # The user left a previously opened report visible. Each new area changes which
    # report the user will see, so the new route must open it before reading the summary.
    observed = ObservedState(selection={"area": "elsewhere", "report": "old"})
    driver = FakeDriver(observed)
    tools = PlanTools(
        Session(
            planner,
            PlanTracker(driver, library=planner.lib),
            UnexpectedAI(),
            use_example_defaults=True,
        ),
        response_version=1,
    )
    previous = tools.propose_plan("Give me the three summaries")
    assert previous["covered"] is False

    areas = ["redwood", "river", "redwood"]
    intents = [part for area in areas for part in (f"open area {area}", "read the summary")]
    result = tools.revise_plan(rejected, "I want one report per area, in this order", intents)
    assert result["revision_applied"] is True
    assert [] == result["example_defaults"]
    steps = records(result["steps"])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [s["ref"] for s in steps] == ["reports/pick", "reports/latest", "reports/read"] * 3
    assert [s["text"] for s in steps[::3]] == [f"open the {area} area" for area in areas]
    assert not driver.executed
