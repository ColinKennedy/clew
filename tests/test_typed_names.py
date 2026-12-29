"""Ranked search must never act on a record other than the one the user named."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from clew import Fact, ObservedState
from clew.config import RankingConfig
from clew.index import SearchIndex
from clew.model import Scenario, Step, Target
from clew.planning import Planner
from clew.session import Proposal, Session
from clew.tracking import PlanTracker
from clew.typed import contradicts, typed_names

STATE = ObservedState(visible=frozenset({"albums", "songs"}))


def _selected(**names: str) -> frozenset[Fact]:
    return frozenset({Fact.of("selected", **names)})


# Stays here because it needs selected at import.
LIBRARY = {  # colint: ignore[STY-004]
    # Written for one album and one song. Listed first, so ties favor it.
    "fixed": Scenario("fixed", (
        Step("album", action='choose the album "ROCK"', action_target=Target("albums"),
             results_in=_selected(album="ROCK")),
        Step("song", action='open song "tr0040"', action_target=Target("songs"),
             results_in=_selected(song="tr0040")),
    )),
    "open": Scenario("open", (
        Step("album", action='pick album "<album>"', action_target=Target("albums"),
             results_in=_selected(album="<album>"), slots=frozenset({"album"})),
        Step("song", action='open song "<song>"', action_target=Target("songs"),
             results_in=_selected(song="<song>"), slots=frozenset({"song"})),
    ), examples=({"album": "ROCK", "song": "tr0040"},)),
    "lyrics": Scenario("lyrics", (
        Step("read", look="the lyrics of the song", explanation_target=Target("lyrics"),
             requires=_selected(song="*")),
    )),
    "comment": Scenario("comment", (
        Step("write", action='write the comment "<body>"', action_target=Target("comments"),
             requires=_selected(song="*"), slots=frozenset({"body"})),
    ), examples=({"body": "Sample words"},)),
}


def _make_session(*, defaults: bool = True) -> Session:
    planner = Planner(
        LIBRARY, SearchIndex.build(LIBRARY), RankingConfig(use_meaning=False),
        itemizer=SimpleNamespace(itemize=lambda request: request.split(" then ")),
        text_slots=("body",),
    )
    driver = SimpleNamespace(observe=lambda: STATE, execute=lambda step: None)

    return Session(
        planner, PlanTracker(driver, library=planner.lib, stepwise=True), SimpleNamespace(),
        use_example_defaults=defaults,
    )


def _proposed_songs(proposal: Proposal) -> list[str]:
    """List the song that each proposed step selects, after slot bindings."""
    found = []

    for planned in proposal.plan.steps:
        for fact in planned.step.results_in if planned.step else ():
            for kind, value in fact.args:
                if kind == "song":
                    found.append(proposal.bindings.get("song", value) if "<" in value else value)

    return found


def _songs(session: Session, request: str) -> list[str]:
    """The song each step of the proposal would open."""
    return _proposed_songs(session.propose(request))


@pytest.mark.parametrize("request_text", [
    "open song tr0060",
    "read the lyrics of the song tr0060",  # selected by a step ClewKit adds
])
def test_the_named_record_is_used_not_the_sample(request_text: str) -> None:
    """Use the requested record in place of the example."""
    session = _make_session()
    assert ["tr0060"] == _songs(session, request_text)
    assert session.proposal is not None and "song" not in session.proposal.defaults


def test_each_step_keeps_its_own_record() -> None:
    """Keep record selections separate across steps."""
    session = _make_session()
    assert ["tr0060", "tr0150"] == _songs(session, "open song tr0060 then open song tr0150")


def test_a_record_named_later_is_not_replaced_by_a_sample_earlier() -> None:
    """Preserve later explicit names when earlier steps have examples."""
    request = "pick album ROCK then open song tr0060 then read the lyrics of the song"
    assert {"tr0060"} == set(_songs(_make_session(), request))


def test_a_code_is_matched_by_its_kind() -> None:
    """Match record identifiers only to the intended kind."""
    session = _make_session()
    proposal = session.propose("choose the album JAZZ")
    text = " ".join(str(s.step) for s in proposal.plan.steps)
    assert "ROCK" not in text and proposal.bindings.get("album", "JAZZ") == "JAZZ"


def test_the_person_can_still_change_a_value_read_from_the_request() -> None:
    """Allow edits to values extracted from the request."""
    session = _make_session()
    session.propose("open song tr0060")
    changed = session.bind([("song", "tr0070")])
    assert changed is not None and changed.bindings["song"] == "tr0070"


def test_a_revision_uses_the_newly_named_record() -> None:
    """Replace the original record with the one named in a revision."""
    session = _make_session()
    session.propose("open song tr0060", {"song": "tr0060"})
    revised = session.revise([], "the other one", revised_intents=["open song tr0070"])
    assert "tr0070" == revised.bindings["song"]


@pytest.mark.parametrize("defaults", [False, True])
def test_running_without_review_uses_the_named_record(defaults: bool) -> None:
    """Use explicit record names even when skipping review."""
    session = _make_session(defaults=defaults)
    session.start_plan(session.planner.plan(["open song tr0060"], STATE))
    assert session.state is not None and session.state.bindings["song"] == "tr0060"


def test_automatic_start_asks_before_choosing_between_records() -> None:
    """Ask about ambiguous records before starting automatically."""
    session = _make_session()
    plan = session.planner.plan(["open song tr0040 or tr0070"], STATE)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [] == session.start_plan(plan, auto_run=True)
    assert session.state is None
    assert session.proposal is not None and "song" in session.proposal.unbound


def test_sample_text_is_never_written_for_the_user() -> None:
    """Prevent example text from being entered on the user's behalf."""
    session = _make_session()
    proposal = session.propose("open song tr0060 then write the comment")
    assert "comment/write" in proposal.plan.path
    assert "body" in proposal.unbound and "body" not in proposal.bindings


@pytest.mark.parametrize("name", ["tr0040", "tr0060"])
def test_two_names_at_once_are_a_question(name: str) -> None:
    """Request clarification when two names compete."""
    proposal = _make_session().propose(f"open song {name} or tr0070")
    assert "song" not in proposal.bindings
    assert "song" in proposal.unbound


@pytest.mark.parametrize("name", ['"tr0060"', "tr060"])
def test_quoted_or_short_id_keeps_its_spelling(name: str) -> None:
    """Preserve spelling for short or quoted identifiers."""
    assert [name.strip('"')] == _songs(_make_session(), f"open song {name}")


def test_no_named_record_still_offers_a_marked_sample() -> None:
    """Label the fallback example when no record is named."""
    proposal = _make_session().propose("open song")

    if "open/song" in proposal.plan.path:
        assert proposal.defaults >= {"song"}


@pytest.mark.parametrize(("text", "sample", "kind", "expected"), [
    ("open tr0060 or tr0070", "tr0040", "song", ("tr0060", "tr0070")),
    ("open tr0060's lyrics", "tr0040", "song", ("tr0060",)),
    ("add a note saying 'compare tr0060'", "tr0040", "song", ()),
    ("open v003", "tr0040", "song", ()),
    ("the JAZZ album", "ROCK", "album", ("JAZZ",)),
    ("open tr0060 from JAZZ", "ROCK", "album", ("JAZZ",)),
    ("set the status to WIP", "ROCK", "album", ()),  # a code of another kind
])
def test_reading_names(text: str, sample: str, kind: str, expected: tuple[str, ...]) -> None:
    """Extract names according to the requested record kind."""
    assert typed_names([text], sample, kind) == expected


def test_a_longer_name_contradicts_through_its_parts() -> None:
    """Detect conflicts in individual parts of a longer record name."""
    assert contradicts("ROCK_tr0040_mix", "mix", ["mix down tr0060"])
    assert not contradicts("ROCK_tr0040_mix", "mix", ["mix down tr0040"])


@pytest.mark.parametrize("delimiter", ["`", "``"])
def test_backticks_distinguish_identifiers_from_messages(delimiter: str) -> None:
    """Use backticks to distinguish record names from message text."""
    text = f"choose album {delimiter}JAZZ{delimiter}"
    assert ("JAZZ",) == typed_names([text], "ROCK", "album")
    comment = f"write a comment {delimiter}compare tr0060{delimiter}"
    assert () == typed_names([comment], "tr0040", "song")


def test_backtick_alternatives_and_code() -> None:
    """Recognize backtick choices without interpreting code as a record."""
    proposal = _make_session().propose("open song `tr0040` or `tr0060`")
    assert "song" in proposal.unbound
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ("ROCK", "JAZZ") == typed_names(["album `ROCK` or `JAZZ`"], "ROCK", "album")
    assert ("JAZZ",) == typed_names(["open the `JAZZ` album"], "ROCK", "album")
    assert ("tr0060",) == typed_names(["open `tr0060`"], "tr0040", "song")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert () == typed_names(["save ``print(`tr0060`)``"], "tr0040", "song")
    assert ("tr0060",) == typed_names(["read the lyrics for `tr0060`"], "tr0040", "song")
    assert () == typed_names(["write a comment `tr0060`"], "tr0040", "song")


@pytest.mark.parametrize("choices", ["tr0040 or `tr0060`", '`tr0040` or "tr0060"'])
def test_mixed_backtick_choices_need_review(choices: str) -> None:
    """Request review for ambiguous backtick alternatives."""
    proposal = _make_session().propose(f"open song {choices}")
    assert "song" in proposal.unbound
