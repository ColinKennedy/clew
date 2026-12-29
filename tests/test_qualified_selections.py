"""Ordered selections must keep the user's restriction through approval."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from checks import present

if TYPE_CHECKING:
    from clew.phrases import Inspection, PhraseMatch, PhraseResolver
    from clew.planning import Plan


from dataclasses import replace

import pytest

from clew import (
    Fact,
    ObservedState,
    PhraseResolution,
    Pin,
    Planner,
    PlanTracker,
    Scenario,
    SearchIndex,
    Step,
    Target,
)
from clew.session import Session
from fakes import FakeDriver
from request_suite import UnexpectedAI
from test_batch_matching import Recorder

DRAFT = Step(
    "open",
    action="the user opens the latest draft",
    action_target=Target("drafts", "row[latest]"),
    action_tip="Pick the first row",
    requires=frozenset({Fact.of("selected", folder="*")}),
    results_in=frozenset({Fact.of("selected", draft="*")}),
    phrases=("open the latest draft", "open the newest draft", "open the most recent draft"),
)
FOLDER = ObservedState(
    visible=frozenset({"drafts"}),
    selection={"folder": "F1", "draft": "D9"},
)
REQUEST = "select the latest signed draft"
EXACT = Target("drafts", "row[D2]")


def _resolve(match: PhraseMatch | Inspection, state: ObservedState) -> PhraseResolution | None:
    if match.qualifier and match.qualifier.casefold() == "signed":
        return PhraseResolution(selections={"draft": "D2"}, qualifier=match.qualifier)

    if match.qualifier is None:
        return PhraseResolution(selections={"draft": "D9"})

    return None


def _planner(
    resolver: PhraseResolver | None = _resolve, *, step: Step = DRAFT, judge: Recorder | None = None
) -> Planner:
    library = {"files": Scenario("read", (step,))}

    return Planner(
        library,
        SearchIndex.build(library),
        resolve_phrase=resolver,
        batch_judge=judge,
        itemizer=UnexpectedAI(),
        judge=UnexpectedAI(),
    )


# wanna-split: ignore[WS204]  # these assertions are the contract every caller tests.
def _check(plan: Plan, wording: str = REQUEST) -> None:
    assert ["files/open"] == plan.path
    assert not plan.requires_review
    assert plan.steps[0].intent == wording
    assert {"folder": "F1"} == plan.steps[0].guard
    assert {Fact.of("selected", draft="D2")} == plan.steps[0].facts
    step = plan.steps[0].step
    assert (
        present(step).action == wording
        and present(step).action_target == EXACT
        and present(step).action_tip is None
    )
    assert present(step).results_in == plan.steps[0].facts
    assert {"draft": "D2"} == plan.bindings


@pytest.mark.parametrize("mode", ["classic", "batched", "ai"])
@pytest.mark.parametrize(
    "wording",
    [
        REQUEST,
        "open the newest signed draft",
        "open the most recent SIGNED draft",
        "open latest signed draft",
        "select latest signed draft",
    ],
)
@pytest.mark.parametrize("split", [True, False])
def test_verified_row_precedes_generic_relative_target(
    mode: Literal["classic", "batched", "ai"], wording: str, split: bool
) -> None:
    """Prefer a verified row over a generic relative selection."""
    judge = Recorder()
    p = _planner(judge=judge)

    if split:
        result = p.plan([wording], FOLDER, matching=mode)
    else:
        result = p.plan_request(wording, FOLDER, matching=mode, ui_preferences=("sidebar",))

    _check(result, wording)
    assert len(judge.batches) == int(mode == "ai")

    if mode == "ai":
        assert judge.batches[0].questions[0].intent == wording


@pytest.mark.parametrize("mode", ["classic", "batched", "ai"])
@pytest.mark.parametrize(
    "reply",
    [
        None,
        PhraseResolution(selections={"draft": "D9"}),
        PhraseResolution(qualifier="unsigned", selections={"draft": "D9"}),
        PhraseResolution(qualifier="signed"),
        PhraseResolution(qualifier="signed", selections={"other": "D2"}),
        PhraseResolution(qualifier="signed", selections={"draft": "D2"}, bindings={"draft": "D9"}),
        *(
            PhraseResolution(qualifier="signed", selections={"draft": row})
            for row in ("", "*", "latest", "<draft>", "D2]", "D3/D4", " D2", "D2\nD3")
        ),
    ],
)
def test_no_row_or_missing_confirmation_is_not_permission_to_drop_a_word(
    mode: Literal["classic", "batched", "ai"], reply: PhraseResolution | None
) -> None:
    """Keep selection qualifiers when a row or its confirmation is missing."""
    judge = Recorder()
    p = _planner(lambda match, state: reply, judge=judge)

    for plan in (
        p.plan_request(REQUEST, FOLDER, matching=mode),
        p.plan([REQUEST], FOLDER, matching=mode),
    ):
        assert plan.path == ["GAP"] and plan.intents == (REQUEST,)
        assert not plan.bindings

    assert not judge.batches


def test_old_host_and_missing_context_do_not_get_an_unrestricted_selection() -> None:
    """Block unrestricted selection when the host cannot verify the context."""
    assert ["GAP"] == _planner(None).plan_request(REQUEST, FOLDER).path
    assert ["GAP"] == _planner().plan_request(REQUEST, ObservedState()).path

    for text in ("open the newest unsigned draft", "open the newest signed draft and delete it"):
        assert ["GAP"] == _planner().plan_request(text, FOLDER).path


@pytest.mark.parametrize("element", [None, "row", "row[D2]"])
def test_exact_target_honors_pins(element: str | None) -> None:
    """Protect pinned targets even when the requested row is exact."""
    state = replace(FOLDER, pins=frozenset({Pin(Target("drafts", element))}))
    assert ["GAP"] == _planner().plan_request(REQUEST, state).path


def test_revision_keeps_owner_and_row_and_rejection_cannot_revert_to_first_row() -> None:
    """Preserve owner and row through revision without reverting to the first item."""
    p = _planner()
    session = Session(p, PlanTracker(FakeDriver(FOLDER), library=p.lib), UnexpectedAI())
    proposal = session.propose(REQUEST, bindings=FOLDER.selection)
    assert "D2" == proposal.bindings["draft"]
    revised = session.revise([], ui_preferences=("sidebar",))
    _check(revised.plan)
    assert ["GAP"] == session.revise([0]).plan.path


def test_detour_does_not_apply_the_row_to_another_folder() -> None:
    """Prevent a detour from applying a row selection to another folder."""
    p = _planner()
    driver = FakeDriver(FOLDER)
    session = Session(p, PlanTracker(driver, library=p.lib), UnexpectedAI())
    session.propose(REQUEST, bindings=FOLDER.selection)
    driver.state = replace(FOLDER, selection={"folder": "F2"})
    session.approve(auto_run=True)
    assert [] == driver.executed


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_matching_keeps_live_rows_and_authored_template_separate() -> None:
    """Keep live row identities separate from the reusable authored template."""
    p = _planner()
    _check(p.plan_request(REQUEST, FOLDER))
    generic = p.plan_request("open the latest draft", FOLDER)
    assert present(generic.steps[0].step).action_target == DRAFT.action_target
    assert present(generic.steps[0].step).action_tip == DRAFT.action_tip
    assert {Fact.of("selected", draft="D9")} == generic.steps[0].facts


def test_preserve_original_wording_when_a_host_has_already_dropped_the_restriction() -> None:
    """Recover the user's qualifier when a host rewrite omitted it."""
    shortened = ["Open the latest draft"]
    _check(_planner().plan(shortened, FOLDER, request=REQUEST))
    assert ["GAP"] == _planner(None).plan(shortened, FOLDER, request=REQUEST).path


@pytest.mark.parametrize("target", ["row[D9]", "row", "other/row[latest]"])
def test_never_rewrite_a_fixed_or_nested_authored_control(target: str) -> None:
    """Protect fixed and nested authored controls from rewriting."""
    p = _planner(step=replace(DRAFT, action_target=Target("drafts", target)))
    assert ["GAP"] == p.plan_request(REQUEST, FOLDER).path


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize(
    "wording",
    [
        "Open F1's newest signed draft",
        "Open F1 newest signed draft",
        "Open F1 then open the newest signed draft",
    ],
)
def test_named_parent_cannot_drop_the_restriction(wording: str) -> None:
    """Retain selection restrictions under an explicitly named parent."""
    folder = Step(
        "folder",
        action="open <folder>",
        action_target=Target("folders", "row[<folder>]"),
        results_in=frozenset({Fact.of("selected", folder="<folder>")}),
        phrases=("open <folder>",),
    )

    def records(match: PhraseMatch | Inspection, state: ObservedState) -> PhraseResolution | None:
        if match.values == {"folder": "F1"}:
            return PhraseResolution(bindings=match.values, selections=match.values)

        return _resolve(match, state) if state.selection.get("folder") == "F1" else None

    library = {"files": Scenario("read", (folder, DRAFT))}
    p = Planner(
        library,
        SearchIndex.build(library),
        resolve_phrase=records,
        itemizer=UnexpectedAI(),
    )
    result = p.plan_request(wording, ObservedState())
    assert ["files/folder", "files/open"] == result.path
    assert present(result.steps[-1].step).action_target == EXACT
    assert {"folder": "F1"} == result.steps[-1].guard
    assert {"folder": "F1", "draft": "D2"} == result.bindings
    assert ["GAP"] == p.plan_request(wording.replace("F1", "F2"), FOLDER).path
    assert ["GAP"] == p.plan_request(wording.replace("signed", "other"), FOLDER).path
