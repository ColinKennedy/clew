"""Do action and owner transformations preserve what the user actually asked for?"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from clew.phrases import PhraseMatch
    from clew.planning import Plan


from pathlib import Path

import pytest

from clew import Fact, ObservedState, Planner, Scenario, SearchIndex, Step, Target, load_library
from request_suite import (
    FIXTURES,
    REFUSALS,
    REQUESTS,
    SUPPORTED,
    UnexpectedAI,
    initial,
    modifiers,
)
from test_request_regressions import resolve

CASES = {r["case"]: r for r in REQUESTS if r["suite"] == "replay"}


class MeaningMatcher(Protocol):
    """The parts of the benchmark's meaning matcher that these tests call."""

    def recognize(
        self, planner: Planner, text: str, state: ObservedState
    ) -> tuple[PhraseMatch, ...]:
        """Match ``text`` to scenario phrases by meaning."""

    def recognize_structural(
        self, planner: Planner, text: str, state: ObservedState
    ) -> tuple[PhraseMatch, ...]:
        """Match ``text`` to scenario phrases by sentence structure."""


@pytest.fixture(scope="module")
def matching() -> Iterator[MeaningMatcher]:
    """Import the benchmark's meaning matcher with its folder on the path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
        # NOTE: benchmark code is loaded only by the tests that exercise it.
        from benchmarks.splitter.generalization import meaning_match

        yield meaning_match


@pytest.fixture(scope="module")
def planner() -> Planner:
    """Build a planner that fails the test on any AI call."""
    library = load_library(FIXTURES / "scenarios")

    return Planner(
        library,
        SearchIndex.build(library),
        itemizer=UnexpectedAI(),
        judge=UnexpectedAI(),
        resolve_phrase=resolve,
        text_slots=("body",),
    )


def _proposal(
    match: Callable[[Planner, str, ObservedState], tuple[PhraseMatch, ...]],
    planner: Planner,
    state: ObservedState,
    text: str,
) -> Plan:
    options = match(planner, text, state)
    assert len(options) <= 1

    if options:
        assert options[0].text == text

    return planner._local(options, state, text, False)


@pytest.mark.parametrize(
    "key,expected,review",
    [
        ("prior-original-B11a", ["update_task/pick-task", "update_task/start-task"], False),
        ("archive-ph0_040", ["add_review_note/write-note"], True),
        ("archive-ph0_045", ["check_job/submit-review"], False),
        ("archive-ph0_056", ["inspect_failed_job/inspect-failed-review"], False),
    ],
)
def test_alternate_english_forms(
    matching: MeaningMatcher, planner: Planner, key: str, expected: list[str], review: bool
) -> None:
    """Recognize alternate English wording for the same action."""
    case = CASES[key]
    state = initial(case["screen"])
    text = case["request"]
    assert not matching.recognize_structural(planner, text, state)
    plan = _proposal(matching.recognize, planner, state, text)
    assert plan.path == expected and plan.requires_review is review

    if review:
        assert "the camera move" == plan.bindings["body"]

    if key == "prior-original-B11a":
        assert "ORBIT_sh0040_anim" == plan.bindings["task"]


@pytest.mark.parametrize(
    "text,expected,review",
    [
        ("set pending review", "submit_task/send-task-for-review", False),
        ("set in progress", "update_task/start-task", False),
        ("set in progress task status", "update_task/start-task", False),
        ("set in progress ORBIT_sh0040_anim", "update_task/start-task", False),
        ("read frame range of sh0040", "inspect_shot/read-shot-frames", False),
        ("read failed job", "inspect_failed_job/inspect-failed-review", True),
        ("read job result", "check_job/check-review", True),
        ("read job result job monitor", "check_job/check-review", True),
    ],
)
def test_owner_and_result_are_enough_without_extra_vocabulary(
    matching: MeaningMatcher, planner: Planner, text: str, expected: str, review: bool
) -> None:
    """Match an owner and intended result without application-specific synonyms."""
    state = initial("screen-35")
    plan = _proposal(matching.recognize_structural, planner, state, text)
    assert plan.path == [expected] and plan.requires_review is review


@pytest.mark.parametrize(
    "text",
    [
        "put ORBIT_sh0040_anim in the in-progress state so I can start playback",
        "put ORBIT_sh0040_anim in the in-progress state so I can start work tomorrow",
        "put ORBIT_sh0040_anim in the in-progress state and start work",
        "set in progress ORBIT_sh0040_anim ORBIT_sh0050_anim",
        "set in progress ORBIT_sh0050_anim",
        "set in progress task status for all shots",
        "set pending review on the previous task",
        "read frame range of SH0040",
        "read frame range of sh0010",
        "read job result unless I say otherwise",
        "dig into the failed review job and launch another one",
        "send every shot off for a review job",
        "drop the review note",
    ],
)
def test_do_not_change_target_scope_or_intent(
    matching: MeaningMatcher, planner: Planner, text: str
) -> None:
    """Preserve target identity, scope and action when rephrasing."""
    state = initial("screen-35")
    assert ["GAP"] == _proposal(matching.recognize, planner, state, text).path


def test_all_refusals_and_modified_commands_still_stop(
    matching: MeaningMatcher, planner: Planner
) -> None:
    """Keep unsupported and modified requests blocked after semantic matching."""
    for recognize in (matching.recognize_structural, matching.recognize):
        for case in REFUSALS:
            plan = _proposal(recognize, planner, initial(case["screen"]), case["request"])
            assert ["GAP"] == plan.path, case["request"]

        for case in SUPPORTED:
            for text in modifiers(case["request"]):
                plan = _proposal(recognize, planner, initial(case["screen"]), text)
                assert ["GAP"] == plan.path, text


def _card_steps(selected: Fact) -> tuple[Step, Step, Step]:
    """Build the freeze, balance and replace steps for the selected card."""
    freeze = Step(
        "freeze",
        requires=frozenset({selected}),
        results_in=frozenset({Fact.of("mode", card="C091", mode="temporarily_frozen")}),
        phrases=("set the card mode to temporarily frozen",),
        action="the user freezes the card",
        action_target=Target("freeze"),
    )
    balance = Step(
        "balance",
        requires=frozenset({selected}),
        look="the user looks at the credit summary",
        explanation_target=Target("credit"),
        phrases=("check the library card balance", "show the library card balance"),
    )
    replace = Step(
        "replace",
        requires=frozenset({selected}),
        phrases=("submit a replacement request for this card",),
        action="the user requests a replacement",
        action_target=Target("replace"),
    )

    return freeze, balance, replace


def _card_library(*, duplicate: bool = False) -> tuple[Planner, ObservedState]:
    selected = Fact.of("selected", card="C091")
    # wanna-split: ignore[WS201]  # one planner construction and its state
    freeze, balance, replace = _card_steps(selected)
    library = {"cards": Scenario("cards", (freeze, balance, replace))}

    if duplicate:
        library["other"] = Scenario("other", (freeze, balance))

    planner = Planner(
        library, SearchIndex.build(library), itemizer=UnexpectedAI(), judge=UnexpectedAI()
    )

    return planner, ObservedState(selection={"card": "C091"}, facts=frozenset({selected}))


def test_structural_rules_on_an_unrelated_library(matching: MeaningMatcher) -> None:
    """Apply structural matching rules to an unrelated scenario library."""
    planner, state = _card_library()
    match = matching.recognize_structural
    assert ["cards/freeze"] == _proposal(match, planner, state, "set temporarily frozen").path
    read = _proposal(match, planner, state, "read card balance")
    assert read.path == ["cards/balance"] and read.requires_review

    for text in ("set frozen", "set temporarily frozen next week", "read all card balances"):
        assert not match(planner, text, state)

    assert ["GAP"] == _proposal(match, planner, ObservedState(), "set temporarily frozen").path


def test_conflicting_owners_cannot_be_resolved_by_iteration_order(matching: MeaningMatcher) -> None:
    """Reject conflicting owners regardless of candidate order."""
    planner, state = _card_library(duplicate=True)

    for text in ("read card balance", "set temporarily frozen"):
        assert not matching.recognize(planner, text, state)


def test_alternate_english_on_an_unrelated_library(matching: MeaningMatcher) -> None:
    """Generalize English rephrasing beyond the original application."""
    planner, state = _card_library()

    for phrase, step in (
        ("send this card off for a replacement request", "cards/replace"),
        ("dig into the library card balance", "cards/balance"),
    ):
        assert not matching.recognize_structural(planner, phrase, state)
        assert [step] == _proposal(matching.recognize, planner, state, phrase).path

    for phrase in (
        "send every card off for a replacement request",
        "send this card off for a refund",
        "send this card off for a replacement request unless I object",
        "dig into the replacement request",
    ):
        assert not matching.recognize(planner, phrase, state)


def test_review_required_for_ambiguous_writing_with_a_literal_topic(
    matching: MeaningMatcher, planner: Planner
) -> None:
    """Require review when literal subject text makes a write ambiguous."""
    # wanna-split: ignore[WS201]  # the call under test belongs here
    state = initial(CASES["archive-ph0_040"]["screen"])
    text = 'Drop a review note about "Light IT, then turn it OFF"'
    plan = _proposal(matching.recognize, planner, state, text)
    assert plan.requires_review and plan.path == ["add_review_note/write-note"]
    assert "Light IT, then turn it OFF" == plan.bindings["body"]
