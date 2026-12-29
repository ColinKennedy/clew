"""Delegated selections are intentional choices, never guesses at a named record."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import records

if TYPE_CHECKING:
    from numpy import float32
    from numpy.typing import NDArray


from collections.abc import Collection
from dataclasses import replace

import pytest

from clew import (
    Fact,
    ObservedState,
    Pin,
    Planner,
    PlanStatus,
    PlanTools,
    PlanTracker,
    RankingConfig,
    Scenario,
    SearchIndex,
    Step,
    Target,
)
from clew.phrases import PhraseIndex, PhraseMatch, PhraseResolution
from clew.plugins import GapFillResult
from clew.session import Session, Turn
from clew.tracking import TrackerState
from fakes import FakeDriver, FakeGapFiller, FakeReasoner

PICK = Step(
    "pick",
    action="Select a song",
    action_target=Target("songs", "row[<song>]"),
    requires=frozenset({Fact.of("selected", album="*")}),
    results_in=frozenset({Fact.of("selected", song="<song>")}),
    phrases=("select song <song>", "open song <song>"),
)
READ = Step(
    "title",
    look="the title",
    explanation_target=Target("songs", "title"),
    requires=frozenset({Fact.of("selected", song="*")}),
    phrases=("show the title",),
)

SCREEN = ObservedState(visible=frozenset({"songs"}), selection={"album": "A"})
REQUEST = "pick a song, any song, and show the title"


class Chooser(FakeGapFiller):
    """Gap filler that can also choose a value for a missing slot."""

    def __init__(self, driver: FakeDriver, value: str | None = "B") -> None:
        """Always choose ``value``; ``None`` declines."""
        super().__init__(driver)
        self.picks: list[tuple[str, str]] = []
        self.value = value

    def choose(self, slot: str, intent: str, state: ObservedState) -> dict[str, str] | None:
        """Record the request and return the chosen value."""
        self.picks.append((slot, intent))

        return {slot: self.value} if self.value else None


def _index(*steps: Step, text_slots: tuple[str, ...] = ()) -> PhraseIndex:
    return PhraseIndex({("library", s.id): s for s in steps}, frozenset(text_slots))


@pytest.mark.parametrize(
    "text",
    [
        "pick any song",
        "open a song",
        "select some song",
        "choose one of the songs",
        "I want you to pick a song, any song",
        "please choose a song, you pick",
    ],
)
def test_one_choice_from_existing_examples(text: str) -> None:
    """Derive a single delegated choice from existing scenario examples."""
    phrases = _index(PICK, READ)
    found = phrases.match(text + ", and show the title")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert found and [m.ref for m in found] == ["library/pick", "library/title"]
    assert found[0].choice == "song" and not found[0].values
    assert found[1].choice is None
    named = phrases.match("select song song-11")
    assert named and named[0].values == {"song": "song-11"} and not named[0].choice


@pytest.mark.parametrize(
    "text",
    [
        "pick all songs",
        "pick a song, any artist",
        "pick a song and any song",
        "pick a song, any song except Ruby",
        "pick the song",
        "pick a song then delete it",
        "pick any song after lunch",
        "pick one of my songs",
        "don't pick a song",
        "choose my next song",
    ],
)
def test_qualifiers_are_not_dropped(text: str) -> None:
    """Preserve qualifiers that restrict the eligible records."""
    assert not _index(PICK).match(text, state=ObservedState())


def test_only_a_unique_selection_may_offer_a_choice() -> None:
    """Offer delegation only for an unambiguous selection."""
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not _index(PICK, replace(PICK, id="other")).match("pick a song")
    assert not _index(PICK, text_slots=("song",)).match("pick a song")
    assert not _index(replace(PICK, user_input=True)).match("pick a song")
    modified = replace(PICK, results_in=PICK.results_in | {Fact.of("bought", song="<song>")})
    assert not _index(modified).match("pick a song")
    assert not _index(replace(PICK, phrases=("delete song <song>",))).match("pick a song")


def _resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    if match.ref == "library/pick":
        if state.selection.get("album") != "A" or match.values.get("song") not in {"B", "C"}:
            return None

        return PhraseResolution(match.values)

    return PhraseResolution(answer="title")


def session_for(driver: FakeDriver, filler: FakeGapFiller, *, stepwise: bool = False) -> Session:
    """Build a session over the two-step song scenario."""
    lib = {
        "library": Scenario(
            "Songs", (PICK, READ), start=SCREEN.visible, examples=({"song": "NEVER"},)
        )
    }
    p = Planner(
        lib,
        SearchIndex.build(lib),
        RankingConfig(use_meaning=False),
        itemizer=FakeReasoner(),
        judge=FakeReasoner(),
        resolve_phrase=_resolve,
    )

    return Session(
        p, PlanTracker(driver, library=p.lib, stepwise=stepwise), filler, use_example_defaults=True
    )


def test_choice_is_pending_until_approval_and_never_uses_an_example() -> None:
    """Keep the choice pending until approval without substituting example data."""
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver)
    session = session_for(driver, filler)
    proposal = session.propose(REQUEST, {"song": "OLD"})
    assert ["library/pick", "library/title"] == proposal.plan.path
    assert proposal.unbound == {"song": 0} and not proposal.defaults
    assert not proposal.bindings and not driver.executed and not filler.picks
    session.approve()
    assert [("song", "pick a song")] == filler.picks
    assert session.state and session.state.status is PlanStatus.DONE
    assert {"song": "B"} == session.state.bindings
    assert "songs/row[B]" == str(driver.executed[0].action_target)
    assert {"song": "B"} == session.state.steps[1].planned.guard
    assert "title" == session.state.steps[1].planned.answer
    assert not any(s.planned.pending for s in session.state.steps)


def test_review_accepts_only_verified_records_and_can_discard() -> None:
    """Allow review to discard a choice and accept only verified records."""
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver)
    session = session_for(driver, filler)
    p = session.propose(REQUEST)

    with pytest.raises(ValueError):
        session.bind([("song", "NEVER")])

    assert session.proposal is p
    session.discard()
    assert not filler.picks and not driver.executed
    session.propose(REQUEST)
    chosen = session.bind([("song", "C")])
    assert chosen and not chosen.unbound
    assert chosen.plan.bindings == {"song": "C"} and not driver.executed
    session.approve()
    assert session.state and session.state.status is PlanStatus.DONE
    assert not filler.picks and str(driver.executed[0].action_target) == "songs/row[C]"


def test_pending_choice_cannot_be_skipped_after_loading_or_jump() -> None:
    """Require pending decisions even after reloading or jumping ahead."""
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver)
    session = session_for(driver, filler, stepwise=True)
    session.turn(Turn.NEW, REQUEST)
    assert session.state
    session.state = TrackerState.from_dict(session.state.to_dict())

    with pytest.raises(ValueError):
        session.jump_to(1)

    assert not driver.executed and not filler.picks
    session.advance()
    assert ["pick"] == [s.id for s in driver.executed]
    driver.state = replace(SCREEN, selection={"album": "A", "song": "C"})
    session.jump_to(1)
    assert session.state.status is PlanStatus.PAUSED
    assert len(filler.picks) == len(driver.executed) == 1
    driver.state = replace(SCREEN, selection={"album": "A", "song": "B"})
    session.advance()
    assert ["pick", "title"] == [s.id for s in driver.executed]


def test_parent_change_before_approval_never_selects_elsewhere() -> None:
    """Block selection if its parent changes before approval."""
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver)
    session = session_for(driver, filler)
    session.propose(REQUEST)
    driver.state = replace(SCREEN, selection={"album": "another"})
    session.approve()
    assert session.state and session.state.status is PlanStatus.PAUSED
    assert not driver.executed and not filler.picks


@pytest.mark.parametrize("unavailable", [None, "UNKNOWN", "*"])
def test_missing_invalid_or_wildcard_choice_asks_then_checks_reply(unavailable: str | None) -> None:
    """Validate the answer when a choice is missing, invalid or a wildcard."""
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver, unavailable)
    session = session_for(driver, filler)
    session.turn(Turn.NEW, REQUEST)
    assert session.state and session.state.status is PlanStatus.ASKING
    session.answer(True)
    session.supply_gap_input("UNKNOWN")
    assert session.state.question and not driver.executed
    session.supply_gap_input("C")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert session.state.to_dict()["status"] == PlanStatus.DONE.value
    assert "songs/row[C]" == str(driver.executed[0].action_target)
    assert 1 == len(filler.picks)


def test_regular_gap_filler_must_really_select_the_requested_record() -> None:
    """Verify that the gap filler selected the requested record."""

    class Selector(FakeGapFiller):
        select: bool

        def fill(self, facts: Collection[Fact], intent: str, pins: object) -> GapFillResult:
            assert {Fact.of("selected", song="*")} == facts
            assert "pick a song" == intent

            if self.select:
                self.driver.user(add=[Fact.of("selected", song="B")])

            return GapFillResult(True)

    for select in (False, True):
        driver = FakeDriver(SCREEN)
        helper = Selector(driver)
        helper.select = select
        session = session_for(driver, helper)
        session.turn(Turn.NEW, REQUEST)
        assert session.state

        if select:
            assert session.state.status is PlanStatus.DONE
            assert ["title"] == [s.id for s in driver.executed]
        else:
            assert session.state.status is PlanStatus.ASKING and not driver.executed


def test_unknown_clause_and_pins_do_not_allow_partial_selection() -> None:
    """Prevent partial selection when another clause is unknown or blocked."""
    driver = FakeDriver(SCREEN)
    session = session_for(driver, Chooser(driver))

    for text in ("pick any song and delete it", "pick any song and select song B"):
        assert ["GAP"] == session.planner.plan_request(text, SCREEN).path

    pinned = replace(SCREEN, pins=frozenset({Pin(Target("songs"))}))
    assert ["GAP"] == session.planner.plan_request(REQUEST, pinned).path
    assert not driver.executed


@pytest.mark.parametrize("followup", ["show its title", "tell me its title"])
def test_its_means_the_record_chosen_by_this_request(followup: str) -> None:
    """Resolve possessive references to the record selected by this request."""
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver)
    session = session_for(driver, filler)
    proposal = session.propose("I want you to pick a song, any song, and " + followup)
    assert {"song": 0} == proposal.unbound
    assert proposal.plan.steps[1].intent == followup
    session.approve()
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert session.state and session.state.status is PlanStatus.DONE
    assert {"song": "B"} == session.state.steps[1].planned.guard
    assert "title" == session.state.steps[1].planned.answer
    assert ["pick", "title"] == [s.id for s in driver.executed]


def test_references_do_not_cross_record_types_or_enable_a_write() -> None:
    """Keep references within their record type and prevent implicit writes."""
    cover = replace(
        READ,
        id="cover",
        phrases=("show the cover",),
        requires=frozenset({Fact.of("selected", album="*")}),
    )
    edit = replace(
        READ,
        id="edit",
        action="Change title",
        action_target=Target("songs", "edit"),
        phrases=("change the title",),
    )
    phrases = _index(PICK, READ, cover, edit)

    for request in (
        "show its title",
        "open song B and change its title",
        "open song B and show its cover",
        "open song B and show its title tomorrow",
        "open song B and show its title and change it",
    ):
        assert not phrases.match(request)

    ambiguous = replace(PICK, requires=PICK.requires, results_in=PICK.results_in | PICK.requires)
    assert not _index(ambiguous, READ).match("open song B and show its title")


def test_reference_preserves_a_body_and_requires_the_same_selected_id_after_a_detour() -> None:
    """Preserve message text and recheck the selected record after a detour."""
    note = Step(
        "note", action="note", action_target=Target("songs", "note"), phrases=("write <body>",)
    )
    matches = _index(PICK, note, text_slots=("body",)).match(
        'open song B then write "it and its title"'
    )
    assert matches and matches[1].values == {"body": "it and its title"}
    driver = FakeDriver(SCREEN)
    session = session_for(driver, Chooser(driver), stepwise=True)
    session.turn(Turn.NEW, "open song B and show its title")
    session.advance()
    driver.state = replace(SCREEN, selection={"album": "A", "song": "C"})
    session.jump_to(1)
    assert session.state and session.state.status is PlanStatus.PAUSED
    assert ["pick"] == [s.id for s in driver.executed]


def test_examples_can_teach_a_selection_verb_across_scoped_record_types() -> None:
    """Learn a selection verb across record types while retaining their scopes."""
    album = replace(
        PICK,
        id="album",
        requires=frozenset(),
        action_target=Target("albums", "row[<album>]"),
        results_in=frozenset({Fact.of("selected", album="<album>")}),
        phrases=("pick album <album>", "select album <album>"),
    )
    assert not _index(PICK).match("pick song R1")
    phrases = _index(PICK, album)
    inferred = phrases.match("pick song R1")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert inferred and inferred[0].values == {"song": "R1"}
    assert not phrases.match("pick R1")
    assert not phrases.match("pick song R1 later")
    assert not _index(album, replace(PICK, user_input=True)).match("pick song R1")


def test_exchange_of_a_subject_requires_same_context_and_never_changes_which_record() -> None:
    """Require matching context and identity before exchanging subject wording."""
    base = replace(
        READ,
        phrases=(
            "read the lyrics for this song",
            "read the lyrics for the current song",
            "show the title for the current song",
            "show the artwork for the latest song",
        ),
    )
    phrases = _index(base)
    inferred = phrases.match("show the title for this song")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert inferred and inferred[0].phrase == "show the title for the current song"
    assert not phrases.match("show the title for the latest song")
    assert not phrases.match("show the artwork for this song")
    assert not _index(replace(base, phrases=base.phrases[1:])).match("show the title for this song")
    assert not phrases.match("show the title for this song tomorrow")


def test_second_search_needs_both_evidence_and_rank_and_exact_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Require evidence, ranking and exact lookup for a second search."""
    step = replace(PICK, action='the user clicks song "<song>" in the song list')
    lib = {"library": Scenario("Songs", (step, READ), start=SCREEN.visible)}
    real_index = SearchIndex.build(lib)
    reasoner = FakeReasoner()
    planner = Planner(
        lib,
        real_index,
        RankingConfig(use_meaning=False),
        itemizer=reasoner,
        judge=reasoner,
        resolve_phrase=_resolve,
    )
    queries = []
    score = real_index.keyword_scores

    def measure(text: str) -> NDArray[float32]:
        queries.append(text)

        return score(text)

    monkeypatch.setattr(real_index, "keyword_scores", measure)
    assert ["library/pick"] == planner.plan_request("select song B", SCREEN).path
    assert not queries
    phrase = "click song B in the song list"
    result = planner.plan_request(phrase + " and show its title", SCREEN)
    assert ["library/pick", "library/title"] == result.path
    assert {"song": "B"} == result.bindings
    assert ["click song in the song list"] == queries
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not reasoner.calls
    assert ["GAP"] == planner.plan_request("click song NONE in the song list", SCREEN).path
    assert not reasoner.calls
    planner.itemizer = None

    for unsafe in (
        "don't click song B in the song list",
        "click song B in the album list",
        "click song B in the song list at midnight",
        "click song B then erase it",
        "delete song B in the song list",
        "please click song B unless it is new",
    ):
        assert ["GAP"] == planner.plan_request(unsafe, SCREEN).path

    monkeypatch.setattr(real_index, "keyword_scores", lambda text: score(text) * 0)
    assert ["GAP"] == planner.plan_request(phrase, SCREEN).path


def test_ranker_cannot_override_conflicting_owners_or_use_unreviewed_actions() -> None:
    """Keep ownership and review checks authoritative over ranking."""
    song = replace(PICK, action='the user clicks song "<song>" in the song list')
    other = replace(song, id="also", phrases=("pick song <song>",))

    for steps in ((song, other), (replace(song, phrases=()), READ)):
        lib = {"library": Scenario("Songs", steps, start=SCREEN.visible)}
        p = Planner(lib, SearchIndex.build(lib), resolve_phrase=_resolve)
        assert ["GAP"] == p.plan_request("Click song B in the song list", SCREEN).path


def test_two_pairs_may_reuse_a_name_for_the_same_operation() -> None:
    """Allow the same operation name in two compatible example pairs."""
    examples = (
        "read the lyrics of the newest song",
        "read the lyrics of the newest track",
        "show the lyrics of the latest song",
        "show the lyrics of the latest track",
        "check the title of the latest song",
    )
    words = "check the title of the latest track"
    assert not _index(replace(READ, phrases=examples[1:])).match(words)
    phrases = _index(replace(READ, phrases=examples))
    inferred = phrases.match(words)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert inferred and inferred[0].phrase == examples[-1]
    assert not phrases.match("check the title of the selected track")
    assert not phrases.match("check the title of the latest track by Jan")
    assert not _index(replace(READ, action="edit the title", phrases=examples)).match(words)
    # An explicit owner always wins over an inference.
    direct = _index(replace(READ, phrases=examples), replace(READ, id="other", phrases=(words,)))
    owned = direct.match(words)
    assert owned and owned[0].ref == "library/other"


def test_shortened_commands_still_honor_the_selected_record_and_qualifiers() -> None:
    """Preserve qualifiers and selection when shortening a command."""
    read = replace(READ, phrases=("read the lyrics of this song",))
    play = replace(READ, id="play", action="the user plays the song", phrases=("play the song",))
    lib = {"music": Scenario("Song player", (play,), start=SCREEN.visible)}
    # The two documents in this tiny index both contain the same keywords.
    p = Planner(
        lib,
        SearchIndex.build(lib),
        RankingConfig(use_meaning=False, min_keyword=0.15),
        resolve_phrase=lambda match, state: PhraseResolution(),
    )
    selected = replace(SCREEN, selection={"album": "A", "song": "B"})
    assert ["music/play"] == p.plan_request("Play song", selected).path
    assert p.plan_request("Play song", SCREEN).gaps
    phrases = _index(read)

    for text in ("read song lyrics", "check this song's lyrics"):
        found = phrases.match(text, rank=lambda _: ["library/title"])
        assert found and found[0].phrase == read.phrases[0]

    for text in ("read other song lyrics", "check yesterday's lyrics", "play every song"):
        assert not phrases.match(text, rank=lambda _: ["library/title"])


def test_shorter_message_form_never_edits_a_suffix_inside_free_text() -> None:
    """Leave suffixes inside free-form message content untouched."""
    step = Step(
        "note",
        action="note",
        action_target=Target("songs", "notes"),
        phrases=("write a short note about <body>",),
    )
    phrases = _index(step, text_slots=("body",))

    def ranked(query: str) -> list[str]:
        assert "Ruby" not in query

        return ["library/note"]

    captured = phrases.match('write short note about "Ruby and Em  please" please', rank=ranked)
    assert captured and captured[0].values == {"body": "Ruby and Em  please"}
    assert not phrases.match("write short note about Ruby please", rank=ranked)
    assert not phrases.match("write short note about Ruby and delete it", rank=ranked)
    assert not phrases.match("write short note about ...", rank=ranked)


def _album_track_library() -> dict[str, Scenario]:
    """Build a scenario that selects an album, then a song in it, then reads the title."""
    album = Step(
        "album",
        action="Select the album",
        action_target=Target("songs", "album[<album>]"),
        results_in=frozenset({Fact.of("selected", album="<album>")}),
        phrases=("select album <album>",),
    )
    track = replace(PICK, requires=frozenset({Fact.of("selected", album="<album>")}))
    lib = {
        "library": Scenario(
            "Songs",
            (album, track, READ),
            start=SCREEN.visible,
            examples=({"album": "EXAMPLE", "song": "NEVER"},),
        )
    }

    return lib


def empty_session(driver: FakeDriver, filler: FakeGapFiller) -> Session:
    """Build a session whose phrases accept only album A and song B."""
    lib = _album_track_library()

    def check(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
        if match.ref == "library/album":
            return PhraseResolution(match.values) if match.values == {"album": "A"} else None

        if match.ref == "library/pick":
            if state.selection.get("album") != "A" or match.values.get("song") != "B":
                return None

            return PhraseResolution({"album": "A", **match.values})

        return PhraseResolution(answer="title")

    planner = Planner(lib, SearchIndex.build(lib), resolve_phrase=check)

    return Session(
        planner, PlanTracker(driver, library=planner.lib), filler, use_example_defaults=True
    )


def test_review_can_supply_the_parent_then_the_choice_without_acting() -> None:
    """Collect a parent and child during review without executing either action."""
    driver = FakeDriver(ObservedState(visible=SCREEN.visible))
    filler = Chooser(driver, None)
    session = empty_session(driver, filler)
    initial = session.propose(REQUEST)
    assert initial.unbound == {"album": 0, "song": 1} and not initial.defaults

    for invalid in ({"album": "EXAMPLE"}, {"song": "*"}, {"album": "A", "track": "C"}):
        with pytest.raises(ValueError):
            session.bind(invalid.items())

        assert session.proposal is initial

    partial = session.bind([("album", "A")])
    assert partial and partial.unbound == {"song": 1}
    assert partial.bindings == {"album": "A"} and not driver.executed

    with pytest.raises(ValueError):
        session.bind([("song", "C")])

    assert session.proposal is partial
    ready = session.bind([("song", "B")])
    assert ready and ready.unbound == {} and not driver.executed
    session.approve()
    assert session.state and session.state.status is PlanStatus.DONE
    assert not filler.picks and [s.id for s in driver.executed] == ["album", "pick", "title"]


def test_no_suggestion_asks_for_each_missing_value_once_and_checks_each_answer() -> None:
    """Ask once per missing value and validate each answer independently."""
    driver = FakeDriver(ObservedState(visible=SCREEN.visible))
    filler = Chooser(driver, None)
    session = empty_session(driver, filler)
    session.turn(Turn.NEW, REQUEST)
    assert session.state and session.state.question
    assert "Which album should I use?" == session.state.question.text
    session.supply_gap_input("EXAMPLE")
    assert not session.state.bindings
    session.supply_gap_input("A")
    assert "Which song should I use?" == session.state.question.text
    session.supply_gap_input("C")
    assert not driver.executed and session.state.bindings == {"album": "A"}
    session.supply_gap_input("B")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert session.state.status is PlanStatus.DONE
    assert 1 == len(filler.picks)
    assert ["album", "pick", "title"] == [s.id for s in driver.executed]


def test_plan_card_reports_only_the_record_needed_at_the_open_choice() -> None:
    """Display only the input needed for the current decision."""
    driver = FakeDriver(ObservedState(visible=SCREEN.visible))
    session = empty_session(driver, Chooser(driver, None))
    tools = PlanTools(session, response_version=1)
    session.turn(Turn.NEW, REQUEST)

    def input_needed(slot: str) -> None:
        shown = tools.show_plan()
        # wanna-split: ignore[WS204]  # these assertions are the test
        assert shown["pending_choice"] == slot
        assert records(shown["issues"])[0]["slot"] == slot
        assert "ambiguous_target" == records(shown["issues"])[0]["code"]
        [gap] = records(shown["gaps"])
        assert gap["step"] == 1 and gap["slots"] == [slot]
        assert gap["awaiting_reply"] and not gap["needs_agent"]

    input_needed("album")
    tools.set_slots([("album", "A")])
    input_needed("song")
    assert not driver.executed
    tools.set_slots([("song", "B")])
    assert [] == tools.show_plan()["gaps"]
    assert ["album", "pick", "title"] == [s.id for s in driver.executed]


def test_fill_can_supply_the_verified_parent_and_child_by_selecting_them() -> None:
    """Accept parent and child records verified through live selection."""

    class Selector(FakeGapFiller):
        def fill(self, facts: Collection[Fact], intent: str, pins: object) -> GapFillResult:
            self.driver.state = replace(SCREEN, selection={"album": "A", "song": "B"})

            return GapFillResult(True)

    driver = FakeDriver(ObservedState(visible=SCREEN.visible))
    session = empty_session(driver, Selector(driver))
    session.turn(Turn.NEW, REQUEST)
    assert session.state and session.state.status is PlanStatus.DONE
    assert ["title"] == [s.id for s in driver.executed]


def test_pin_added_during_review_blocks_choice_before_gap_filler_runs() -> None:
    """Recheck locks before sending a reviewed choice to the gap filler."""
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver)
    session = session_for(driver, filler)
    session.propose(REQUEST)
    driver.user(pins=[Pin(Target("songs"))])
    session.approve()
    assert session.state and session.state.status is PlanStatus.PAUSED
    assert not filler.picks and not driver.executed


def test_review_can_name_a_child_before_a_parent_but_never_substitute_either() -> None:
    """Preserve both supplied identities when the child is named first."""
    driver = FakeDriver(ObservedState(visible=SCREEN.visible))
    filler = Chooser(driver, "A")
    session = empty_session(driver, filler)
    session.propose(REQUEST)
    partial = session.bind([("song", "C")])
    assert partial and partial.unbound == {"album": 0}
    assert partial.bindings == {"song": "C"} and not partial.plan.bindings

    with pytest.raises(ValueError):
        session.bind([("album", "A")])

    assert session.proposal is partial
    session.bind([("song", "B")])
    assert not filler.picks and not driver.executed
    session.approve()
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert [("album", "select album")] == filler.picks
    assert session.state and session.state.status is PlanStatus.DONE
    assert {"album": "A", "song": "B"} == session.state.bindings
    assert "songs/row[B]" == str(driver.executed[1].action_target)


def test_second_search_only_adds_complete_requests() -> None:
    """Include only complete requests in the second search."""
    song = replace(PICK, action='the user clicks song "<song>" in the song list')
    phrases = _index(song, READ)
    text = "click song B then wait for playback"
    assert phrases.match(text) is None
    assert phrases.match(text, rank=lambda _: ["library/pick"]) is None
    # A previously recognized selection followed by a forbidden action still stops.
    assert () == phrases.match("open song B then delete it", rank=lambda _: ["library/pick"])


def test_verified_parent_scopes_the_suggestion_before_any_ui_action() -> None:
    """Scope the suggestion to the verified parent before touching the UI."""

    class Scoped(Chooser):
        def choose(self, slot: str, intent: str, state: ObservedState) -> dict[str, str] | None:
            self.context = state

            return super().choose(slot, intent, state)

    driver = FakeDriver(ObservedState(visible=SCREEN.visible))
    filler = Scoped(driver)
    session = empty_session(driver, filler)
    session.propose(REQUEST)
    session.bind([("album", "A")])
    assert not driver.state.selection and not driver.executed
    session.approve()
    assert {"album": "A"} == filler.context.selection
    assert Fact.of("selected", album="A") in filler.context.facts
    assert session.state and session.state.status is PlanStatus.DONE
    assert ["album", "pick", "title"] == [s.id for s in driver.executed]


@pytest.mark.parametrize("stepwise", [False, True])
def test_choice_waits_for_data_after_a_detour_then_rechecks_the_selected_parent(
    stepwise: bool,
) -> None:
    """Wait for data after a detour and recheck the selected parent."""
    ready = Fact.of("loaded", album="A")

    class Delayed(FakeGapFiller):
        attempts = 0

        def fill(self, facts: Collection[Fact], intent: str, pins: object) -> GapFillResult:
            self.attempts += 1

            if ready not in self.driver.state.facts:
                return GapFillResult(False, defer_until=frozenset({ready}))

            self.driver.user(add=[Fact.of("selected", song="B")])

            return GapFillResult(True)

    driver = FakeDriver(SCREEN)
    filler = Delayed(driver)
    session = session_for(driver, filler, stepwise=stepwise)
    session.turn(Turn.NEW, REQUEST)

    if stepwise:
        session.advance()
        session.advance()

    state = session.state
    assert state and state.status is PlanStatus.WAITING
    [gap] = records(PlanTools(session, response_version=1).show_plan()["gaps"])
    assert gap["step"] == 1 and gap["deferred_slots"] == ["song"]
    assert gap["waiting_for"] == [str(ready)] and not gap["slots"]
    session.advance()
    assert filler.attempts == 1 and not driver.executed
    session.tracker.pause(state, "look in another album")
    driver.state = replace(SCREEN, selection={"album": "other"}, facts=frozenset({ready}))
    session.jump_to(0)
    assert state.to_dict()["status"] == PlanStatus.PAUSED.value
    assert filler.attempts == 1 and not driver.executed
    driver.state = replace(SCREEN, facts=frozenset({ready}))
    session.jump_to(0)

    if stepwise:
        session.advance()

    assert state.to_dict()["status"] == PlanStatus.DONE.value and not state.deferred
    assert 2 == filler.attempts
    assert ["title"] == [s.id for s in driver.executed]


def test_short_reads_preserve_the_qualified_record() -> None:
    """Keep the qualified record when interpreting a short read request."""
    read = replace(READ, phrases=("read its title", "read the lyrics of the newest song"))
    phrases = _index(read)

    def ranked(text: str) -> list[str]:
        return ["library/title"]

    for text, source in (
        ("read song title", "read its title"),
        ("read newest song lyrics", "read the lyrics of the newest song"),
        ("read song lyrics newest", "read the lyrics of the newest song"),
    ):
        matches = phrases.match(text, rank=ranked)
        assert matches and matches[0].phrase == source

    for text in ("read song lyrics", "read song lyrics oldest", "read album title"):
        assert not phrases.match(text, rank=ranked)


def test_navigation_to_a_named_option_needs_the_complete_label_and_current_owner() -> None:
    """Require the complete option label and its current owner before navigation."""
    step = replace(
        PICK,
        action="the user selects the opening song",
        results_in=frozenset({Fact.of("selected", song="B")}),
        phrases=("select the opening song", "choose the opening song"),
    )

    def ranked(text: str) -> list[str]:
        return ["library/pick"]

    request = "Go to the opening song for this album"
    assert _index(step).match(request, rank=ranked)
    assert not _index(replace(step, phrases=step.phrases[:1])).match(request, rank=ranked)
    assert not _index(replace(step, user_input=True)).match(request, rank=ranked)

    for text in ("Go to the song", "Go to the opening song for another album"):
        assert not _index(step).match(text, rank=ranked)


@pytest.mark.parametrize(
    ("first", "other"),
    [({"album": "A"}, {"song": "B"}), ({"song": "B"}, {"album": "A"})],
)
def test_revision_keeps_a_partly_typed_choice_after_a_detour(
    first: dict[str, str], other: dict[str, str]
) -> None:
    """Retain a partially entered choice when revising after a detour."""
    driver = FakeDriver(ObservedState(visible=SCREEN.visible))
    filler = Chooser(driver, None)
    session = empty_session(driver, filler)
    session.propose("pick a song and show its title")
    entered = session.bind(first.items())
    assert entered and entered.bindings == first
    driver.user(show=["news"])
    revised = session.revise([2], revised_intents=["pick a song"])
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert ["library/album", "library/pick"] == revised.plan.path
    assert revised.bindings == first and revised.unbound == entered.unbound
    assert "library/title" == revised.plan.rejections[0].ref
    session.bind(other.items())
    assert not filler.picks and not driver.executed
    session.approve()
    assert session.state and session.state.status is PlanStatus.DONE
    assert ["album", "pick"] == [s.id for s in driver.executed]


def test_revision_can_reference_the_original_selection_in_a_new_clause() -> None:
    """Allow new revision clauses to refer to the original selection."""
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver)
    session = session_for(driver, filler)
    session.propose("pick a song")
    revised = session.revise([], revised_intents=["pick a song", "show its title"])
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert ["library/pick", "library/title"] == revised.plan.path
    assert {"song": 0} == revised.unbound
    assert not driver.executed and not filler.picks
    session.approve()
    assert session.state and session.state.status is PlanStatus.DONE
    assert {"song": "B"} == session.state.steps[1].planned.guard


def _artist_session(artist: Step, driver: FakeDriver, filler: FakeGapFiller) -> Session:
    """Plan over the pick, title and artist steps with verified phrase matching."""
    library = {"library": Scenario("Songs", (PICK, READ, artist), start=SCREEN.visible)}
    planner = Planner(library, SearchIndex.build(library), resolve_phrase=_resolve)
    session = Session(planner, PlanTracker(driver, library=planner.lib), filler)

    return session


def test_rejecting_a_completed_reference_keeps_the_verified_choice_after_a_detour() -> None:
    """Preserve the verified choice when correcting a completed reference."""
    artist = replace(
        READ,
        id="artist",
        look="the artist",
        explanation_target=Target("songs", "artist"),
        phrases=("show the artist",),
    )
    driver = FakeDriver(SCREEN)
    filler = Chooser(driver)
    session = _artist_session(artist, driver, filler)
    session.propose("pick a song and show its title")
    session.approve()
    assert session.state and session.state.status is PlanStatus.DONE
    driver.state = replace(driver.state, selection={"album": "A", "song": "C"})

    draft = session.revise([1], revised_intents=["pick a song", "show its artist"])

    # wanna-split: ignore[WS204]  # these assertions are the test
    assert ["library/pick", "library/artist"] == draft.plan.path
    assert {0} == draft.done
    assert {"song": "B"} == draft.plan.steps[1].guard
    assert ["pick", "title"] == [step.id for step in driver.executed]
    session.approve()
    assert session.state.to_dict()["status"] == PlanStatus.PAUSED.value
    driver.state = replace(driver.state, selection={"album": "A", "song": "B"})
    session.turn(Turn.RESUME)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert session.state.status is PlanStatus.DONE
    assert ["pick", "title", "artist"] == [step.id for step in driver.executed]
    assert 1 == len(filler.picks)
