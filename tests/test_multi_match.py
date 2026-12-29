"""Regression checks for extending a partial phrase match without a model."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from checks import present

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from clew.model import ObservedState
    from clew.phrases import PhraseMatch
    from clew.planning import Plan


from dataclasses import replace
from pathlib import Path

import pytest

from clew import Pin, Planner, PlanTracker, SearchIndex, Target, load_library
from clew.session import Session
from fakes import FakeDriver
from request_suite import FIXTURES, REFUSALS, REQUESTS, UnexpectedAI, initial, modifiers
from test_request_regressions import resolve

CASES = {r["case"]: r for r in REQUESTS if r["suite"] == "replay"}


class Matcher(Protocol):
    """Signature of the helper that plans a multi-request sentence."""

    def __call__(
        self,
        text: str,
        state: ObservedState,
        *,
        callback: Callable[[Planner, str, ObservedState], tuple[PhraseMatch, ...]] | None = ...,
    ) -> Plan | None:
        """Plan ``text``, or return ``None`` if it cannot be matched."""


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


@pytest.fixture(scope="module")
def match(planner: Planner) -> Iterator[Matcher]:
    """Wrap the benchmark's sequence matcher around ``planner``."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
        # NOTE: benchmark code is loaded only by the tests that exercise it.
        from benchmarks.splitter.generalization.meaning_match import recognize
        from benchmarks.splitter.generalization.multi_match import match_sequence

        def run(
            text: str,
            state: ObservedState,
            *,
            callback: Callable[[Planner, str, ObservedState], tuple[PhraseMatch, ...]]
            | None = recognize,
        ) -> Plan | None:
            return match_sequence(planner, text, state, trace=True, recognize=callback)

        yield run


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
@pytest.mark.parametrize("screen", ["screen-31", "screen-30"])
@pytest.mark.parametrize("article", ["any", "a"])
def test_delegated_follow_up_requires_review_and_defers_the_choice(
    match: Matcher, article: str, screen: str
) -> None:
    """Defer a delegated follow-up choice until review."""
    text = f"Open {article} shot and get its latest version"
    plan = present(match(text, initial(screen), callback=None))
    assert plan.request == text and plan.requires_review
    assert ["open_shot/pick-shot", "review_version/open-latest"] == plan.path[-2:]
    assert (f"Open {article} shot", "get its latest version") == plan.intents
    assert "shot" not in plan.bindings and not plan.batch_called
    assert 0 == present(plan.trace)["judge_calls"]


@pytest.mark.parametrize(
    "follow_up",
    [
        "delete its latest version",
        "get its latest version of sh0040",
        "open its latest version of sh0040",
        "show its latest version of sh0040",
        "get its latest version of sh0010",
        "get its latest version tomorrow",
        "get its latest version and delete it",
        "get its latest version unless I cancel",
        "get their latest version",
        "do not get its latest version",
        "get its previous version",
        "get its latest version and then",
    ],
)
def test_never_discard_unknown_modifiers_or_a_different_owner(
    match: Matcher, follow_up: str
) -> None:
    """Reject unknown modifiers and conflicting owners in compound requests."""
    state = initial("screen-31")
    assert match("Open any shot and " + follow_up, state) is None


def test_delegated_reference_still_respects_pins(match: Matcher) -> None:
    """Protect pinned targets when resolving a delegated reference."""
    state = initial("screen-30")
    pinned = replace(state, pins=frozenset({Pin(Target("version_list"))}))
    assert match("Open a shot and get its latest version", pinned) is None


def test_reviews_the_whole_note_route_preserving_quoted_text(match: Matcher) -> None:
    """Review the entire note workflow without altering quoted content."""
    case = CASES["archive-ph0_074"]
    state = initial(case["screen"])
    plan = present(match(case["request"], state))
    assert plan.requires_review
    assert ["read_notes/read-version-notes", "add_review_note/write-note"] == plan.path
    assert "the framing" == plan.bindings["body"]
    assert all(step.guard["version"] == state.selection["version"] for step in plan.steps)
    quoted = "the camera, and then   the lights"
    plan = present(match(case["request"].replace("the framing", f'"{quoted}"'), state))
    assert plan.requires_review and plan.bindings["body"] == quoted
    assert 2 == len(plan.steps)
    assert match(case["request"] + " then erase them", state) is None


def test_two_looks_keep_the_job_and_host_field(match: Matcher) -> None:
    """Preserve both job identity and the requested field across inspections."""
    case = CASES["archive-ph0_078"]
    state = initial(case["screen"])
    plan = present(match(case["request"], state))
    assert plan.requires_review
    assert ["check_job/check-review", "inspect_failed_job/inspect-failed-review"] == plan.path
    assert "job" == plan.steps[0].answer
    assert all(step.guard["job"] == state.selection["job"] for step in plan.steps)
    explicit = case["request"].replace("peek at the job monitor", "did the review job pass")
    assert match(explicit, state) is None


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_task_follow_up_needs_the_exact_named_task(match: Matcher) -> None:
    """Require an exact task identity for a dependent action."""
    case = CASES["archive-ph0_080"]
    state = initial(case["screen"])
    plan = present(match(case["request"], state))
    assert not plan.requires_review
    assert ["update_task/pick-task", "submit_task/send-task-for-review"] == plan.path
    assert plan.steps[-1].guard["task"] == plan.bindings["task"] == "ORBIT_sh0040_anim"
    assert match(case["request"].replace("_anim", "_layout"), state) is None


def _match_archive_case(match: Matcher, number: int) -> tuple[FakeDriver, Plan]:
    """Match one archived request and give a driver showing its starting screen."""
    case = CASES[f"archive-ph0_{number:03}"]
    state = initial(case["screen"])
    plan = present(match(case["request"], state))

    return FakeDriver(state), plan


@pytest.mark.parametrize("number", [74, 78])
def test_review_prevents_executing_even_a_recognized_prefix(
    planner: Planner, match: Matcher, number: int
) -> None:
    """Hold even a recognized prefix while the rest of the request needs review."""
    driver, plan = _match_archive_case(match, number)
    tracker = PlanTracker(driver, library=planner.lib)

    with pytest.raises(ValueError, match="Review"):
        tracker.start(plan)

    session = Session(planner, tracker, UnexpectedAI())
    assert [] == session.start_plan(plan)
    assert present(session.proposal).plan.requires_review and not driver.executed
    session.approve()
    assert [step.id for step in driver.executed] == [step.step_id for step in plan.steps]


@pytest.mark.parametrize(
    "number, before, after",
    [
        (74, "what people said", "what said people"),
        (74, "about this take", "about their take"),
        (78, "failed review job", "review failed job"),
        (80, "hand it over", "it hand over"),
    ],
)
def test_wrong_order_or_owner_is_not_a_paraphrase(
    match: Matcher, number: int, before: str, after: str
) -> None:
    """Reject paraphrases that change action order or ownership."""
    case = CASES[f"archive-ph0_{number:03}"]
    text = case["request"].replace(before, after)
    assert text != case["request"] and match(text, initial(case["screen"])) is None


@pytest.mark.parametrize("number", [74, 78, 80])
def test_changed_permission_or_timing_stops_the_entire_plan(match: Matcher, number: int) -> None:
    """Block the full request when timing or permission changes."""
    case = CASES[f"archive-ph0_{number:03}"]

    for text in modifiers(case["request"]):
        assert match(text, initial(case["screen"])) is None, text


@pytest.mark.parametrize("number", [69, 75, 76, 84])
def test_missing_record_or_future_job_cannot_authorize_a_prefix(
    match: Matcher, number: int
) -> None:
    """Prevent early execution when a required record or job is unavailable."""
    case = CASES[f"archive-ph0_{number:03}"]
    assert match(case["request"], initial(case["screen"])) is None


def test_frozen_refusals_cannot_be_retried_as_partial_sequences(match: Matcher) -> None:
    """Keep previously refused sequences from being retried as partial routes."""
    for case in REFUSALS:
        assert match(case["request"], initial(case["screen"])) is None, case["case"]
