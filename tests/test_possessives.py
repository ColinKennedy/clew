"""Named owners must survive planning or return intact to the host."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, TypedDict, Unpack

from checks import present, records

if TYPE_CHECKING:
    from clew.phrases import Inspection, PhraseMatch, PhraseResolver, ShortSelection
    from clew.plugins import JudgeBatch


from dataclasses import replace
from types import SimpleNamespace

import pytest

from clew import (
    Fact,
    ObservedState,
    PhraseResolution,
    Planner,
    PlanStatus,
    PlanTools,
    PlanTracker,
    Scenario,
    SearchIndex,
    Step,
    Target,
    ToolFailure,
)
from clew.loader import parse_library
from clew.session import Session
from fakes import FakeDriver
from request_suite import UnexpectedAI

BOB = "Open Bob's latest shot version"
EMPTY = ObservedState()
VERSION = Step(
    "latest",
    action="Open the latest shot version by <artist>",
    action_target=Target("work", "<artist>"),
    results_in=frozenset({Fact.of("selected", version="*")}),
    phrases=("open the latest shot version by <artist>",),
)

PODCASTS = "open POD11, show the newest episode then open POD13's transcript and then 15 and 18"


class ProposalOptions(TypedDict, total=False):
    matching: Literal["classic", "batched", "ai"]
    ui_preferences: list[str]


def _make_planner(
    *steps: Step,
    resolve: PhraseResolver | None = None,
    itemizer: SimpleNamespace | None = None,
    batch: SimpleNamespace | None = None,
) -> Planner:
    library = {"app": Scenario("app", steps)}

    return Planner(
        library,
        SearchIndex.build(library),
        itemizer=itemizer or UnexpectedAI(),
        judge=UnexpectedAI(),
        batch_judge=batch,
        resolve_phrase=resolve,
        text_slots=("body",),
    )


def _verify(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    assert not state.selection
    versions = {"Bob": "item-74", "Jo": "item-18", "O'Neil": "item-15"}
    artist = match.values.get("artist")

    if artist not in versions:
        return None

    return PhraseResolution(match.values, selections={"version": versions[artist]})


def _proposal_for(
    p: Planner, request: str, start: ObservedState = EMPTY, **kwargs: Unpack[ProposalOptions]
) -> tuple[PlanTools, FakeDriver, dict[str, object]]:
    driver = FakeDriver(start)
    tools = PlanTools(
        Session(p, PlanTracker(driver, library=p.lib), UnexpectedAI()),
        response_version=1,
    )
    tools.configure_auto_run(0)
    result = tools.propose_plan(request, **kwargs)
    assert result["request"] == request and not driver.executed

    return tools, driver, result


# wanna-split: ignore[WS204]  # these assertions are the handoff contract.
def _assert_handoff(
    p: Planner, request: str = BOB, start: ObservedState = EMPTY, **kwargs: Unpack[ProposalOptions]
) -> None:
    tools, driver, result = _proposal_for(p, request, start, **kwargs)
    assert not result["covered"]
    assert [request] == result["uncovered_intents"]
    assert ["GAP"] == [s["ref"] for s in records(result["steps"])]
    assert not result["bindings"] and not result["example_defaults"]
    (gap,) = records(result["gaps"])
    assert gap["needs_agent"] and "owner" in gap["detail"].lower()
    guidance = result["guidance"]
    assert isinstance(guidance, str)
    assert request in guidance and gap["detail"] in guidance
    assert "ask the user" in guidance

    with pytest.raises(ToolFailure):
        tools.approve_plan()

    assert not driver.executed


@pytest.mark.parametrize(
    "name,version",
    [("Bob", "item-74"), ("Jo", "item-18"), ("O'Neil", "item-15")],
)
@pytest.mark.parametrize("apostrophe", ["'", "\u2019"])
@pytest.mark.parametrize(
    "phrase",
    [
        "open the latest shot version by <artist>",
        "open the latest shot version for <artist>",
        "open <artist>'s latest shot version",
    ],
)
def test_first_and_only_step_captures_the_exact_owner(
    phrase: str, apostrophe: str, name: str, version: str
) -> None:
    """Bind a possessive owner exactly even on a single-step route."""
    p = _make_planner(replace(VERSION, phrases=(phrase,)), resolve=_verify)
    text = f"Open {name}{apostrophe}s latest shot version"
    tools, driver, result = _proposal_for(p, text)
    assert result["covered"] and not result["gaps"]
    assert {"artist": name} == result["bindings"]
    (step,) = present(tools.session.proposal).plan.steps
    assert {Fact.of("selected", version=version)} == step.facts
    tools.approve_plan()
    assert present(tools.session.state).status == PlanStatus.DONE
    assert ["work/" + name] == [str(s.action_target) for s in driver.executed]


def test_different_kind_of_owner_and_a_read_only_step() -> None:
    """Resolve a different owner type without changing a read into a write."""
    report = Step(
        "hours",
        look="Read the opening hours",
        explanation_target=Target("directory", "<branch>"),
        phrases=("show the opening hours of <branch>",),
    )
    p = _make_planner(report, resolve=lambda match, state: PhraseResolution(match.values))
    plan = p.plan_request("Show Dover's opening hours", EMPTY)
    assert {"branch": "Dover"} == plan.bindings
    assert ["directory/Dover"] == [str(present(s.step).explanation_target) for s in plan.steps]


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize("mode", ["classic", "batched", "ai"])
def test_verified_owners_preserve_the_full_request_in_each_matching_mode(
    mode: Literal["classic", "batched", "ai"],
) -> None:
    """Keep the complete request associated with its owner in every matching mode."""
    batches = []

    def judge(batch: JudgeBatch) -> list[int]:
        batches.append(batch)

        return [0]

    p = _make_planner(VERSION, resolve=_verify, batch=SimpleNamespace(judge_batch=judge))
    text = "Could you open Bob's latest shot version please?"
    plan = p.plan_request(text, EMPTY, matching=mode, ui_preferences=["work"])
    assert plan.path == ["app/latest"] and plan.bindings == {"artist": "Bob"}
    assert plan.intents == (text[:-1],) and plan.request == text
    assert ("work",) == plan.ui_preferences
    assert len(batches) == (1 if mode == "ai" else 0)

    if batches:
        assert batches[0].request == text
        assert batches[0].questions[0].intent == text[:-1]


def _latest_work_library(comment: str) -> dict[str, Scenario]:
    """Parse a one-step outline carrying `comment` above its action."""
    feature = f"""Feature: Work
  Scenario Outline: Work
    # step: latest
    {comment}
    When the user opens the latest shot version by "<artist>"
    Then a version is selected

    Examples:
      | artist |
      | Jo     |
"""
    layout = "version: 1\nscenario: Work\nsteps:\n  latest:\n    action: work/<artist>\n"

    return parse_library({"work": (feature, layout)})


@pytest.mark.parametrize(
    "comment",
    [
        "",
        "# example: open the latest shot version by <artist>",
        "# example: open <artist>'s latest shot version",
        "# example: open <artist>\u2019s latest shot version",
    ],
)
def test_gherkin_one_step_never_substitutes_the_example_owner(comment: str) -> None:
    """Prevent an example owner from replacing the requested Gherkin value."""
    library = _latest_work_library(comment)
    p = Planner(
        library, SearchIndex.build(library), resolve_phrase=_verify, itemizer=UnexpectedAI()
    )
    tools, driver, result = _proposal_for(p, BOB)
    assert result["bindings"] == {"artist": "Bob"} and not result["example_defaults"]
    tools.approve_plan()
    assert ["work/Bob"] == [str(s.action_target) for s in driver.executed]
    _assert_handoff(p, BOB.replace("Bob", "Unverified"))


@pytest.mark.parametrize("matching", ["classic", "batched", "ai"])
@pytest.mark.parametrize("preferences", [[], ["work"]])
def test_unverified_owner_never_falls_back_to_the_current_record(
    matching: Literal["classic", "batched", "ai"], preferences: list[str]
) -> None:
    """Never substitute the current record for an unverified owner."""
    current = replace(
        VERSION,
        action="Open the latest shot version",
        action_target=Target("work", "latest"),
        phrases=("open the latest shot version",),
    )
    # Both plugins would happily discard the owner. Neither can authorize that.
    p = _make_planner(
        current,
        resolve=lambda m, s: PhraseResolution(selections={"version": "wrong"}),
        itemizer=SimpleNamespace(itemize=lambda text: ["open the latest shot version"]),
        batch=SimpleNamespace(judge_batch=lambda batch: [0] * len(batch.questions)),
    )
    state = ObservedState(selection={"artist": "Jo", "version": "item-18"})
    _assert_handoff(p, start=state, matching=matching, ui_preferences=preferences)


@pytest.mark.parametrize(
    "text",
    [
        "Open Unknown's latest shot version",
        "Open Bob Smith's latest shot version",
        "Could you open Ana Gómez's latest shot version?",
        "Open Bob's older shot version",
        "Open Bob's latest shot version unless pending",
        "Open Bob's latest shot version and delete it",
        "Open Bob's latest shot version then open Jo's private notes",
        "Delete Bob's latest shot version",
    ],
)
def test_unmatched_words_or_unknown_records_return_the_whole_request(text: str) -> None:
    """Hand off the entire request when words or owners remain unresolved."""
    _assert_handoff(_make_planner(VERSION, resolve=_verify), text)


def test_multiple_distinct_relationships_require_the_host_to_decide() -> None:
    """Defer ambiguous relationships to the host."""
    assigned = replace(
        VERSION,
        id="assigned",
        phrases=("open the latest shot version for <assignee>",),
        action="Find work assigned to <assignee>",
        action_target=Target("assigned", "<assignee>"),
    )
    _assert_handoff(_make_planner(VERSION, assigned, resolve=_verify))


def test_no_automatic_owner_without_a_resolver_or_with_extra_side_effects() -> None:
    """Block implicit owner selection without verification or with extra effects."""
    _assert_handoff(_make_planner(VERSION))
    write = replace(VERSION, results_in=frozenset({Fact.of("published")}))
    _assert_handoff(_make_planner(write, resolve=_verify))


@pytest.mark.parametrize("phrases", [VERSION.phrases, ()])
def test_changing_surfaces_cannot_lose_an_owner_and_the_host_can_correct_it(
    phrases: tuple[str],
) -> None:
    """Retain ownership across UI changes and allow a host correction."""
    p = _make_planner(replace(VERSION, phrases=phrases), resolve=_verify)
    text = BOB.replace("Bob", "Unverified")
    tools, driver, result = _proposal_for(p, text)
    assert not result["covered"]
    changed = tools.revise_plan([], ui_preferences=["work"])
    assert not changed["covered"] and changed["uncovered_intents"] == [text]
    assert not changed["bindings"] and not driver.executed
    fixed = tools.revise_plan([1], revised_intents=[BOB])
    assert fixed["revision_applied"] and fixed["bindings"] == {"artist": "Bob"}
    tools.approve_plan()
    assert ["work/Bob"] == [str(step.action_target) for step in driver.executed]


def test_switching_surfaces_keeps_the_verified_record() -> None:
    """Keep the verified record selected after switching UI surfaces."""
    p = _make_planner(VERSION, resolve=_verify)
    tools, driver, _ = _proposal_for(p, BOB)
    updated = tools.revise_plan([], ui_preferences=["work"])
    assert updated["covered"] and updated["bindings"] == {"artist": "Bob"}
    assert not updated["gaps"] and not driver.executed
    tools.approve_plan()
    assert ["work/Bob"] == [str(step.action_target) for step in driver.executed]


def _podcast(phrase: str, *others: Step) -> Planner:
    station = Step(
        "station",
        action="Choose <station>",
        action_target=Target("stations", "<station>"),
        results_in=frozenset({Fact.of("selected", station="<station>")}),
        phrases=("open <station>",),
    )
    episode = Step(
        "episode",
        action="Select newest episode",
        action_target=Target("episodes", "newest"),
        requires=frozenset({Fact.of("selected", station="*")}),
        results_in=frozenset({Fact.of("selected", episode="*")}),
        phrases=("show the newest episode",),
    )
    view = Step(
        "transcript",
        look="View transcript",
        explanation_target=Target("text"),
        requires=frozenset({Fact.of("selected", episode="*")}),
        phrases=(phrase,),
    )
    episodes = {"POD11": "eu-657", "POD13": "uk-793", "POD15": "ca-165", "POD18": "us-215"}

    def verify_audio(  # colint: ignore[API-002] - the helper hides this lookup from callers
        match: PhraseMatch | Inspection | ShortSelection, state: ObservedState
    ) -> PhraseResolution | None:
        if match.ref == "app/station":
            if match.values["station"] not in episodes:
                return None

            return PhraseResolution(match.values, selections=match.values)

        if match.ref == "app/episode":
            return PhraseResolution(selections={"episode": episodes[state.selection["station"]]})

        return PhraseResolution()

    return _make_planner(station, episode, view, *others, resolve=verify_audio)


@pytest.mark.parametrize(
    "phrase",
    [
        "open the transcript for this episode",
        "open the transcript on this episode",
        "open this episode's transcript",
        "open its transcript",
        "open the transcript",
        "read the transcript for this episode",
    ],
)
def test_repeating_a_read_in_an_unrelated_app(phrase: str) -> None:
    """Apply repeated possessive reads outside the original application."""
    plan = _podcast(phrase).plan_request(PODCASTS, EMPTY)
    assert 11 == len(plan.steps)
    assert [
        "uk-793",
        "ca-165",
        "us-215",
    ] == [s.guard["episode"] for s in plan.steps if s.ref == "app/transcript"]


def test_one_possessive_can_also_select_a_record_and_then_its_child() -> None:
    """Resolve a parent and its child from a single possessive expression."""
    p = _podcast("open the transcript")
    plan = p.plan_request("Open POD11's newest episode", EMPTY)
    assert ["app/station", "app/episode"] == plan.path
    assert {Fact.of("selected", episode="eu-657")} == plan.steps[-1].facts
    # No earlier selection authorizes silently adding "newest" here.
    _assert_handoff(p, "Open POD11's transcript")


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_correction_uses_the_marked_record_and_preserves_the_other_record() -> None:
    """Correct only the marked record and preserve its neighbor."""
    planner = _podcast("open the transcript")
    request = "Show POD11's newest episode, then show POD13's newest episode"
    tools, driver, original = _proposal_for(planner, request)
    assert original["covered"] and len(records(original["steps"])) == 4

    ambiguous = tools.revise_plan([], "Actually I wanted POD15")
    assert not ambiguous["revision_applied"]
    revised = tools.revise_plan([3], "Actually I wanted POD15")
    assert revised["revision_applied"]
    assert records(revised["steps"])[:2] == records(original["steps"])[:2]
    assert "stations/POD15" == records(revised["steps"])[2]["action_target"]
    assert {
        Fact.of("selected", episode="ca-165")
    } == present(tools.session.proposal).plan.steps[-1].facts
    assert not driver.executed


def test_distinct_read_targets_cannot_be_resolved_by_word_order() -> None:
    """Reject competing read targets when wording alone cannot resolve them."""
    alt = Step(
        "alternative",
        look="View transcript",
        explanation_target=Target("alternate"),
        requires=frozenset({Fact.of("selected", episode="*")}),
        phrases=("open its transcript",),
    )
    p = _podcast("open the transcript for this episode", alt)
    _assert_handoff(p, PODCASTS)


def test_compact_latest_version_keeps_the_record_and_rejects_an_unknown_id() -> None:
    """Resolve compact latest-version wording against the named record only."""
    version = replace(VERSION, phrases=("show the latest version of <artist>",))

    def resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
        return (
            PhraseResolution(match.values, selections={"version": "item-74"})
            if match.values == {"artist": "artist42"}
            else None
        )

    p = _make_planner(version, resolve=resolve)
    tools, driver, result = _proposal_for(p, "show artist42 latest version")
    assert {"artist": "artist42"} == result["bindings"]
    tools.approve_plan()
    assert ["work/artist42"] == [str(s.action_target) for s in driver.executed]
    selected = ObservedState(selection={"artist": "artist42"})
    _assert_handoff(p, "show artist43 latest version", start=selected)


@pytest.mark.parametrize("apostrophe", ["'", "\u2019"])
def test_backtick_owner(apostrophe: str) -> None:
    """Preserve a backtick-delimited owner during possessive resolution."""
    p = _make_planner(VERSION, resolve=_verify)
    _, _, result = _proposal_for(p, f"Open `O'Neil`{apostrophe}s latest shot version")
    assert {"artist": "O'Neil"} == result["bindings"]
    _assert_handoff(p, f"Open `unknown`{apostrophe}s latest shot version")
