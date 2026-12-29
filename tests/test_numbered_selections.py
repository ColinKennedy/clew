"""A numbered list must resolve in order, entirely against the same parent's data."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from checks import present, record

if TYPE_CHECKING:
    from clew.phrases import Inspection, PhraseMatch, ShortSelection
    from clew.plugins import BatchJudge, JudgeBatch


from dataclasses import replace

import pytest

from clew import (
    Fact,
    ObservedState,
    PhraseResolution,
    Pin,
    Planner,
    PlanStatus,
    PlanTools,
    PlanTracker,
    Scenario,
    SearchIndex,
    Step,
    Target,
)
from clew.phrases import PhraseIndex
from clew.session import Session
from fakes import FakeDriver
from request_suite import UnexpectedAI

REQUEST = "Open sh0060 from ORBIT, show the latest version then open sh0150 and then 0130 and 0010"
NOTES_REQUEST = REQUEST.replace("sh0150", "sh0150's notes")
SHOTS = ("sh0060", "sh0150", "sh0130", "sh0010")
EMPTY = ObservedState(visible=frozenset({"projects", "shots", "versions"}))
PROJECT = Step(
    "project",
    action="Select project <project>",
    action_target=Target("projects", "<project>"),
    results_in=frozenset({Fact.of("selected", project="<project>")}),
    phrases=("select project <project>",),
)
SHOT = Step(
    "shot",
    action="Select shot <shot>",
    action_target=Target("shots", "<shot>"),
    requires=PROJECT.results_in,
    results_in=frozenset({Fact.of("selected", shot="<shot>")}),
    phrases=("open <shot> from <project>", "open <shot>"),
)
LATEST = Step(
    "latest",
    action="Show the latest version",
    action_target=Target("versions", "latest"),
    requires=frozenset({Fact.of("selected", shot="*")}),
    results_in=frozenset({Fact.of("selected", version="*")}),
    phrases=("show the latest version",),
)
NOTES = Step(
    "notes",
    look="Look at the notes for this version",
    explanation_target=Target("notes"),
    requires=frozenset({Fact.of("selected", version="*")}),
    phrases=("open the notes for this version",),
)


class Driver(FakeDriver):
    """Driver whose steps change the selected shot and version."""

    def execute(self, step: Step) -> None:
        """Run the step and update the selection to match it."""
        super().execute(step)
        selected = dict(self.state.selection)

        if step.id == "shot":
            selected.pop("version", None)

        for result in step.results_in:
            selected.update(result.kwargs)

        self.state = replace(self.state, facts=frozenset(), selection=selected)


def _planner(
    records: tuple[str, str, str, str]
    | tuple[str, str, str, str, str]
    | tuple[str, str, str] = SHOTS,
    shot: Step = SHOT,
    notes: Step = NOTES,
    latest: Step = LATEST,
    *,
    batch_judge: BatchJudge | None = None,
) -> Planner:
    def check(
        match: PhraseMatch | ShortSelection | Inspection, state: ObservedState
    ) -> PhraseResolution | None:
        if match.ref == "film/notes":
            return PhraseResolution()

        if match.ref == "film/latest":
            if (selected := state.selection.get("shot")) is None:
                return None

            return PhraseResolution(
                selections={"version": selected + "_latest"},
                guard={"project": state.selection["project"]},
            )

        parent = state.selection.get("project")
        project = match.values.get("project", parent)
        code = match.values.get("shot")

        if project != "ORBIT" or code is None or code not in records:
            return None

        return PhraseResolution(
            {"project": project, "shot": code},
            before=("film/project",) if parent != project else (),
            selections={"shot": code},
        )

    library = {"film": Scenario("film", (PROJECT, shot, latest, notes), start=EMPTY.visible)}

    return Planner(
        library,
        SearchIndex.build(library),
        itemizer=UnexpectedAI(),
        judge=UnexpectedAI(),
        batch_judge=batch_judge,
        resolve_phrase=check,
    )


def test_numbered_shots_have_distinct_targets_and_execute_in_order() -> None:
    """Preserve distinct shot targets and their requested order."""
    p = _planner()
    driver = Driver(EMPTY)
    session = Session(p, PlanTracker(driver, library=p.lib), UnexpectedAI())
    proposal = session.propose(REQUEST)
    assert not driver.executed and not proposal.unbound
    assert {"project": "ORBIT"} == proposal.bindings
    assert proposal.plan.request == REQUEST
    assert ("0130", "0010") == proposal.plan.intents[-2:]
    assert {Fact.of("selected", version="sh0060_latest")} == proposal.plan.steps[2].facts
    assert all(s.guard["project"] == "ORBIT" for s in proposal.plan.steps[1:])
    session.approve()
    assert present(session.state).status == PlanStatus.DONE
    assert [
        "projects/ORBIT",
        "shots/sh0060",
        "versions/latest",
        "shots/sh0150",
        "shots/sh0130",
        "shots/sh0010",
    ] == [str(s.action_target) for s in driver.executed]


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_mcp_plan_preserves_raw_request_and_displays_the_full_ids() -> None:
    """Keep the user's original wording alongside resolved IDs in MCP output."""
    p = _planner()
    driver = Driver(EMPTY)
    tools = PlanTools(Session(p, PlanTracker(driver, library=p.lib), UnexpectedAI()))
    reply = record(tools.propose_plan(REQUEST)["plan"])
    assert reply["coverage"] == "full" and not reply["gaps"]
    assert not reply["matching"]["requires_review"]
    assert reply["request"] == REQUEST
    assert {"project": "ORBIT"} == reply["bindings"]
    assert [s["action"] for s in reply["steps"] if s["ref"] == "film/shot"] == [
        "Select shot " + code for code in SHOTS
    ]
    assert not driver.executed


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize("apostrophe", ["'", "\u2019"])
def test_numbered_inspection_keeps_the_property_and_resolves_each_version(apostrophe: str) -> None:
    """Carry the property through a numbered list and resolve each version."""
    p = _planner()
    driver = Driver(EMPTY)
    session = Session(p, PlanTracker(driver, library=p.lib), UnexpectedAI())
    text = NOTES_REQUEST.replace("'", apostrophe)
    proposal = session.propose(text)
    assert (
        proposal.plan.path
        == ["film/project", "film/shot", "film/latest"]
        + [
            "film/shot",
            "film/latest",
            "film/notes",
        ]
        * 3
    )
    assert proposal.plan.request == text and not proposal.unbound
    assert ("0130", "0010") == proposal.plan.intents[-2:]
    assert not proposal.plan.requires_review and not driver.executed
    assert {"project": "ORBIT"} == proposal.bindings

    for i, code in enumerate(SHOTS[1:]):
        pick, latest, view = proposal.plan.steps[3 + i * 3 : 6 + i * 3]
        assert pick.intent_indices == latest.intent_indices == view.intent_indices == (i + 2,)
        assert "ORBIT" == pick.guard["project"]
        assert latest.guard["shot"] == code
        assert view.guard["version"] == code + "_latest"

    session.approve()
    assert present(session.state).status == PlanStatus.DONE
    assert [s.id for s in driver.executed] == ["project", "shot", "latest"] + [
        "shot",
        "latest",
        "notes",
    ] * 3


def test_explicit_step_after_possessive_ends_the_list_of_inspections() -> None:
    """End a possessive inspection list at the next explicit command."""
    text = NOTES_REQUEST.replace("and then 0130", "and then open sh0130")
    result = _planner().plan_request(text, EMPTY)
    assert [
        "film/project",
        "film/shot",
        "film/latest",
        "film/shot",
        "film/latest",
        "film/notes",
        "film/shot",
        "film/shot",
    ] == result.path


@pytest.mark.parametrize(
    "old,new",
    [
        ("0130", "9999"),
        ("0010", "9999"),
        ("0130", "130"),
        ("0130", "01300"),
        ("0130", "0150"),
        ("0130", "'0130'"),
        ("notes", "private notes"),
        ("notes", "notes tomorrow"),
        ("notes", "notes unless approved"),
        ("open sh0150", "delete sh0150"),
        ("sh0150", "sh9999"),
        ("0010", "0010 and delete them"),
    ],
)
def test_invalid_inspections_never_run_the_prefix(old: str, new: str) -> None:
    """Block the entire sequence when any numbered inspection is invalid."""
    result = _planner().plan_request(NOTES_REQUEST.replace(old, new), EMPTY)
    assert result.path == ["GAP"] and not result.bindings


def test_another_authored_property_and_id_family_work_without_new_examples() -> None:
    """Generalize numbered inspection to another authored property and ID format."""
    credits = replace(
        NOTES,
        look="View the credits",
        explanation_target=Target("credits"),
        phrases=("open the credits for this version",),
    )
    p = _planner(records=("AB11", "AB13", "AB15", "AB18"), notes=credits)
    text = "open AB11 from ORBIT, show the latest version then open AB13's credits, 15 and 18"
    result = p.plan_request(text, EMPTY)
    assert [
        "AB13_latest",
        "AB15_latest",
        "AB18_latest",
    ] == [s.guard["version"] for s in result.steps if s.ref == "film/notes"]
    assert ["GAP"] == p.plan_request(text.replace("credits", "notes"), EMPTY).path


@pytest.mark.parametrize(
    "notes",
    [
        replace(NOTES, action="Save notes", action_target=Target("save")),
        replace(NOTES, results_in=frozenset({Fact.of("changed")})),
        replace(NOTES, requires=frozenset({Fact.of("selected", task="*")})),
        replace(NOTES, phrases=("open the notes for another version",)),
    ],
)
def test_conflicting_owner_or_write_cannot_be_repeated_as_a_read(notes: Step) -> None:
    """Reject conflicting owners and prevent writes from becoming repeated reads."""
    assert ["GAP"] == _planner(notes=notes).plan_request(NOTES_REQUEST, EMPTY).path


def test_a_child_without_explicit_latest_context_is_not_invented() -> None:
    """Require explicit latest-version context before inferring a child."""
    text = NOTES_REQUEST.replace(", show the latest version", "")
    assert ["GAP"] == _planner().plan_request(text, EMPTY).path
    older = replace(LATEST, phrases=("show the previous version",))
    request = NOTES_REQUEST.replace("latest", "previous")
    assert ["GAP"] == _planner(latest=older).plan_request(request, EMPTY).path


def test_nested_inspections_reject_ambiguous_numbers_and_stale_versions() -> None:
    """Reject ambiguous numbers and stale versions in nested inspections."""
    assert ["GAP"] == _planner((*SHOTS, "0130")).plan_request(NOTES_REQUEST, EMPTY).path
    p = _planner()
    resolve = present(p.resolve_phrase)

    def stale(
        match: PhraseMatch | Inspection | ShortSelection, state: ObservedState
    ) -> PhraseResolution | None:
        result = resolve(match, state)

        if match.ref == "film/latest" and state.selection.get("shot") == "sh0130":
            return replace(present(result), selections={"version": "sh0150_latest"})

        return result

    p.resolve_phrase = stale
    assert ["GAP"] == p.plan_request(NOTES_REQUEST, EMPTY).path


def test_detour_cannot_show_notes_from_the_wrong_version() -> None:
    """Recheck version identity before showing notes after a detour."""
    p = _planner()
    driver = Driver(EMPTY)
    tracker = PlanTracker(driver, library=p.lib)
    run = tracker.start(p.plan_request(NOTES_REQUEST, EMPTY))
    tracker.pause(run, "detour")
    driver.state = replace(
        EMPTY,
        selection={"project": "ORBIT", "shot": "sh0150", "version": "sh0150_old"},
    )
    tracker.jump(run, 5)
    assert run.status == PlanStatus.PAUSED and not driver.executed


@pytest.mark.parametrize("mode", ["classic", "batched", "ai"])
def test_numbered_inspections_share_one_decision_per_clause(
    mode: Literal["classic", "batched", "ai"],
) -> None:
    """Make one decision per numbered inspection clause."""
    batches = []

    class Judge:
        def judge_batch(self, batch: JudgeBatch) -> list[int]:
            batches.append(batch)

            return [0] * len(batch.questions)

    p = _planner(batch_judge=Judge())
    invalid = NOTES_REQUEST.replace("0010", "9999")
    assert ["GAP"] == p.plan_request(invalid, EMPTY, matching=mode).path
    assert not batches
    plan = p.plan_request(NOTES_REQUEST, EMPTY, matching=mode)
    assert not plan.gaps and len(plan.steps) == 12

    if mode == "ai":
        assert len(batches) == 1 and len(batches[0].questions) == len(plan.intents) == 5

        for q in batches[0].questions[-3:]:
            assert [
                ["shot", "latest", "notes"]
            ] == [[s.id for s in route] for route in q.candidates]
    else:
        assert not batches


@pytest.mark.parametrize(
    "tail",
    [
        "9999",
        "0130 and 9999",
        "130",
        "01300",
        "0150",
        "0130 later",
        "0130 then delete it",
        "0130 unless approved",
        '"0130"',
    ],
)
def test_never_run_a_prefix_or_guess_digits(tail: str) -> None:
    """Reject ambiguous digits before executing any part of the list."""
    request = REQUEST.partition("0130")[0] + tail
    result = _planner().plan_request(request, EMPTY)
    assert result.path == ["GAP"] and not result.bindings


def test_ambiguous_number_pin_or_changed_parent_stops_the_list() -> None:
    """Stop the list on ambiguity, a pin or a changed parent record."""
    assert ["GAP"] == _planner((*SHOTS, "0130")).plan_request(REQUEST, EMPTY).path
    pinned = replace(EMPTY, pins=frozenset({Pin(Target("shots", "sh0130"))}))
    assert ["GAP"] == _planner().plan_request(REQUEST, pinned).path
    p = _planner()
    driver = Driver(EMPTY)
    tracker = PlanTracker(driver, library=p.lib)
    run = tracker.start(p.plan_request(REQUEST, EMPTY))
    tracker.pause(run, "detour")
    driver.state = replace(EMPTY, selection={"project": "EMBER"})
    tracker.jump(run, 4)
    assert run.status == PlanStatus.PAUSED and not driver.executed


def test_no_shorthand_after_a_different_step_or_for_actions_with_extra_effects() -> None:
    """Limit shorthand to compatible actions without extra effects."""
    assert ["GAP"] == _planner().plan_request(REQUEST.split(" then ")[0] + " and 0130", EMPTY).path
    change = replace(SHOT, results_in=SHOT.results_in | {Fact.of("edited")})
    assert ["GAP"] == _planner(shot=change).plan_request(REQUEST, EMPTY).path
    other = _planner(("AB11", "AB13", "AB15"))
    plan = other.plan_request("open AB11 from ORBIT then 13 and 15", EMPTY)
    assert [
        "projects/ORBIT",
        "shots/AB11",
        "shots/AB13",
        "shots/AB15",
    ] == [str(present(s.step).action_target) for s in plan.steps]


def test_literal_selection_keeps_priority_unless_one_template_can_handle_the_list() -> None:
    """Prefer literal selection unless one template covers the entire list."""
    fixed = Step(
        "featured",
        action="Select shot sh0150",
        action_target=Target("shots", "sh0150"),
        requires=frozenset({Fact.of("selected", project="ORBIT")}),
        results_in=frozenset({Fact.of("selected", shot="sh0150")}),
        phrases=("open sh0150",),
    )

    def index(literal: Step, *templates: Step) -> PhraseIndex:
        steps = {("test", s.id): s for s in (literal, SHOT, *templates)}

        return PhraseIndex(steps, frozenset())

    text = "open sh0150 and 0130"
    single = index(fixed).match("open sh0150")
    assert single and single[0].ref == "test/featured"
    matches = index(fixed).match(text)
    assert matches and [m.ref for m in matches] == ["test/shot", "test/shot"]
    assert [{"shot": "sh0150"}, {"shot": "sh0130"}] == [m.values for m in matches]

    for incompatible in (
        replace(fixed, action_target=Target("other", "sh0150")),
        replace(fixed, action_target=Target("shots", "another")),
        replace(fixed, requires=fixed.requires | {Fact.of("approved")}),
        replace(fixed, requires=frozenset({Fact.of("selected", folder="ORBIT")})),
        replace(fixed, results_in=fixed.results_in | {Fact.of("edited")}),
    ):
        assert () == index(incompatible).match(text)

    assert () == index(fixed, replace(SHOT, id="duplicate")).match(text)


def test_backtick_numbered_selections_preserve_leading_zeros() -> None:
    """Retain leading zeros in quoted numeric identifiers."""
    request = "Open `sh0060` from `ORBIT`, then open `sh0150` and `0130` and `0010`"
    plan = _planner().plan_request(request, EMPTY)
    assert [
        "projects/ORBIT",
        "shots/sh0060",
        "shots/sh0150",
        "shots/sh0130",
        "shots/sh0010",
    ] == [str(present(s.step).action_target) for s in plan.steps]
    assert _planner(records=(*SHOTS, "0130")).plan_request(request, EMPTY).gaps
