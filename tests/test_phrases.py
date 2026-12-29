"""Real planner, session and tracker tests for local request examples."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import pytest

from clew import (
    Fact,
    ObservedState,
    PhraseMatch,
    PhraseResolution,
    PhraseResolver,
    Pin,
    Planner,
    PlanStatus,
    PlanTracker,
    RankingConfig,
    Scenario,
    SearchIndex,
    Step,
    Target,
    suggest_phrases,
)
from clew.loader import ScenarioError, parse_library
from clew.planning import RevisionNeedsGuidance
from clew.session import Proposal, Session
from clew.tracking import TrackerState
from clew.writer import render_feature, write_scenario
from fakes import FakeDriver, FakeGapFiller

CONFIG = RankingConfig(use_meaning=False)
SCREEN = ObservedState(visible=frozenset({"music"}), selection={"album": "collection-A"})
PLAY = Step(
    "play",
    action="Play the selected song",
    action_target=Target("music", "play"),
    phrases=("play the selected song", "watch the selected song", "play the preview"),
)
PICK = Step(
    "pick",
    action="Open song <song>",
    action_target=Target("music", "song[<song>]"),
    requires=frozenset({Fact.of("selected", album="*")}),
    results_in=frozenset({Fact.of("selected", song="<song>")}),
    phrases=("open song <song>",),
)
READ = Step(
    "read",
    look="the title",
    explanation_target=Target("music", "title"),
    requires=frozenset({Fact.of("selected", song="*")}),
    phrases=("read the title", "show the title", "read the track name"),
)


# API-002: the planner sets this signature.
def resolve(  # colint: ignore[API-002]
    match: PhraseMatch, state: ObservedState
) -> PhraseResolution | None:
    """Answer title requests and validate song choices against the selected album."""
    if match.ref == "music/read":
        return PhraseResolution(answer="title")

    if match.ref == "music/pick" and (
        state.selection.get("album") != "collection-A" or match.values != {"song": "Ab3"}
    ):
        return None

    return PhraseResolution(match.values)


def planner(
    *steps: Step, check: PhraseResolver | None = None, text: tuple[str, ...] = ()
) -> Planner:
    """Build a planner over one song scenario made of ``steps``."""
    lib = {"music": Scenario("Songs", steps, start=SCREEN.visible)}

    return Planner(lib, SearchIndex.build(lib), CONFIG, resolve_phrase=check, text_slots=text)


def test_examples_load_from_saved_files_and_indexes(tmp_path: Path) -> None:
    """Retain authored phrase examples across file and index loading."""
    folder, index = tmp_path / "songs", tmp_path / "index"
    scenario = Scenario("Songs", (PICK, PLAY), start=SCREEN.visible, examples=({"song": "ZZ"},))
    write_scenario(scenario, folder, name="music")
    first = Planner.from_paths(folder, config=CONFIG, resolve_phrase=resolve)
    assert first.lib.steps["music", "play"].phrases == PLAY.phrases
    first.index.save(index)
    second = Planner.from_paths(folder, index, config=CONFIG, resolve_phrase=resolve)

    for p in (first, second):
        plan = p.plan_request("Could you navigate to song Ab3 please?", SCREEN)
        # wanna-split: ignore[WS204]  # the assertions are the test
        assert plan.path == ["music/pick"] and plan.bindings == {"song": "Ab3"}
        assert plan.steps[0].step and str(plan.steps[0].step.action_target) == "music/song[Ab3]"
        assert ["GAP"] == p.plan_request("open song ZZ", SCREEN).path


@pytest.mark.parametrize(
    ("comment", "error"),
    [
        ("", "empty request example"),
        ("open <bad>", "unknown slot"),
        ("open x<bad>", "separate <slot>"),
        ("open <song", "separate <slot>"),
    ],
)
def test_invalid_example_in_feature(comment: str, error: str) -> None:
    """Diagnose invalid phrase examples in feature files."""
    feature = f"""Feature: Listen
  Scenario: Songs
    # step: play
    # example: {comment}
    When the user plays
"""
    layout = "version: 1\nscenario: Songs\nsteps:\n  play:\n    action: music/play\n"

    with pytest.raises(ScenarioError, match=error):
        parse_library({"music": (feature, layout)})


def test_writing_cannot_inject_another_step() -> None:
    """Prevent phrase text from introducing another executable step."""
    bad = replace(PLAY, phrases=("play it\n    # step: other",))

    with pytest.raises(ValueError, match="one non-empty line"):
        render_feature(Scenario("Songs", (bad,)))


def test_three_examples_transfer_only_within_the_same_step() -> None:
    """Restrict three-example inference to one authored step."""
    p = planner(PLAY)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["music/play"] == p.plan_request("WATCH the preview, thanks!", SCREEN).path
    assert ["music/play"] == p.plan_request("roll the selected song", SCREEN).path
    assert ["GAP"] == p.plan_request("roll back the selected song", SCREEN).path
    assert ["GAP"] == p.plan_request("watch the newest song", SCREEN).path
    lone = replace(PLAY, phrases=("play the preview",))
    assert "watch the preview" in suggest_phrases(lone)
    assert ["GAP"] == planner(lone).plan_request("watch the preview", SCREEN).path
    other = replace(lone, id="other", phrases=("watch the preview",))
    assert ["music/other"] == planner(PLAY, other).plan_request("watch the preview", SCREEN).path
    assert ["GAP"] == planner(PLAY, replace(PLAY, id="other")).plan_request(
        "play the preview", SCREEN
    ).path


def test_do_not_infer_an_unscoped_action() -> None:
    """Reject inferred commands that drop a required scope."""
    step = replace(PLAY, phrases=("send a copy to me", "mail a copy to me", "send a copy"))
    assert ["GAP"] == planner(step).plan_request("mail a copy", SCREEN).path
    named = replace(PICK, phrases=("open song <song>", "select song <song>", "open <song>"))
    assert ["GAP"] == planner(named, check=resolve).plan_request("select Ab3", SCREEN).path


def test_same_operation_with_different_examples_does_not_duplicate_the_ranking() -> None:
    """Avoid counting equivalent examples as extra votes for one action."""
    alias = replace(PLAY, id="alias", phrases=("start the music",))
    p = planner(PLAY, alias)
    assert p.lib.template("music", ("play",)) is p.lib.template("music", ("alias",))
    assert ["music/alias"] == p.plan_request("start the music", SCREEN).path


def test_unrelated_prerequisite_is_never_executed() -> None:
    """Prevent a phrase match from triggering an unrelated prerequisite."""

    def unrelated(match: PhraseMatch, state: ObservedState) -> PhraseResolution:
        return PhraseResolution(before=("music/play",))

    p = planner(PLAY, READ, check=unrelated)
    selected = replace(SCREEN, selection={"song": "Ab3"})
    assert ["GAP"] == p.plan_request("read the title", selected).path


def test_facts_only_driver_cannot_change_the_owner_after_planning() -> None:
    """Keep ownership fixed when a driver can report only facts."""

    def selected(song: str) -> ObservedState:
        return ObservedState(facts=frozenset({Fact.of("selected", song=song)}))

    p = planner(READ, check=resolve)
    plan = p.plan_request("what is the title", selected("A"))
    assert {"song": "A"} == plan.steps[0].guard
    driver = FakeDriver(selected("B"))
    tracker = PlanTracker(driver, library=p.lib)
    state = TrackerState.from_dict(tracker.start(plan).to_dict())
    tracker.run(state)
    assert state.status is PlanStatus.PAUSED and not driver.executed
    assert "title" == state.steps[0].planned.answer


@pytest.mark.parametrize("join", [" then ", " and then ", ", and then ", ". Then ", "\n"])
def test_whole_compound_bypasses_itemizer_and_judge(join: str) -> None:
    """Match a complete compound request without model calls."""

    class NoCalls:
        def itemize(self, request: str) -> list[str]:
            raise AssertionError("unexpected model call")

        def judge(self, intent: str, candidates: object) -> list[int]:
            raise AssertionError("unexpected judge call")

    p = planner(PICK, READ, PLAY, check=resolve)
    p.itemizer = p.judge = NoCalls()
    result = p.plan_request("Open song Ab3" + join + "what is the title?", SCREEN, trace=True)
    assert ["music/pick", "music/read"] == result.path
    assert "title" == result.steps[1].answer
    assert {"song": "Ab3"} == result.steps[1].guard
    assert result.trace and result.trace["judge_calls"] == 0
    assert ["GAP"] == p.plan_request("Play the preview" + join + "delete it", SCREEN).path


def test_no_slot_guessing_name_changes_or_reading_via_writes() -> None:
    """Prevent guessed values, renamed records and writes disguised as reads."""
    assert ["GAP"] == planner(PICK).plan_request("open song Ab3", SCREEN).path
    p = planner(PICK, check=resolve)
    assert ["GAP"] == p.plan_request("open song ab3", SCREEN).path
    assert ["GAP"] == p.plan_request("open song Ab3", ObservedState()).path
    wrong = planner(PICK, check=lambda *_: PhraseResolution({"song": "ab3"}))
    assert ["GAP"] == wrong.plan_request("open song Ab3", SCREEN).path
    action = replace(PLAY, look="the title", phrases=("show the title",))
    assert ["GAP"] == planner(action).plan_request("what is the title?", SCREEN).path
    writing = planner(PLAY, check=lambda *_: PhraseResolution(answer="title"))
    assert ["GAP"] == writing.plan_request("play the preview", SCREEN).path


def test_live_lookup_can_decline_without_asking_the_itemizer_to_guess() -> None:
    """Honor a declined live lookup without asking a model to invent a value."""
    calls = []

    class Split:
        def itemize(self, request: str) -> list[str]:
            calls.append(request)

            return ["Play the selected song"]

    p = planner(PICK, PLAY, check=resolve)
    p.itemizer = Split()
    assert ["GAP"] == p.plan_request("open song Ab4", SCREEN).path
    assert ["GAP"] == p.plan_request("something unrelated", SCREEN).path
    assert not calls  # every step would still require a verified phrase
    mixed = planner(PICK, replace(PLAY, phrases=()), check=resolve)
    mixed.itemizer = Split()
    mixed.plan_request("something unrelated", SCREEN)
    assert ["something unrelated"] == calls
    ranked = p.plan(["Play the selected song"], SCREEN, trace=True)
    assert ranked.trace and ranked.trace["intents"]


def test_duplicate_id_and_pins_stop_the_entire_request() -> None:
    """Block the full request on duplicate identifiers or pin conflicts."""
    p = planner(PICK, PLAY, check=resolve)
    pinned = replace(SCREEN, pins=frozenset({Pin(Target("music", "play"))}))
    result = p.plan_request("Open song Ab3 then play the preview", pinned)
    assert result.path == ["GAP"] and not result.bindings
    assert ["GAP"] == p.plan_request("Open song Ab3 then open song Ab3", SCREEN).path


def _propose_on_screen(p: Planner, request: str) -> Proposal:
    """Propose ``request`` in a new session that starts on the default screen."""
    driver = FakeDriver(SCREEN)
    session = Session(p, PlanTracker(driver, library=p.lib), FakeGapFiller(driver))

    return session.propose(request)


def test_explicit_reselections_bind_each_step_to_its_own_record() -> None:
    """Bind each explicit reselection to its own record."""

    def resolve_song(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
        if (
            state.selection.get("album") == "collection-A"
            and match.values.get("song") in {"Ab3", "Cd4"}
        ):
            return PhraseResolution(match.values, selections=match.values)

        return None

    p = planner(PICK, check=resolve_song)
    proposed = _propose_on_screen(p, "open song Ab3 then open song Cd4 then open song Ab3")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert proposed.plan.path == ["music/pick"] * 3
    assert "song" not in proposed.bindings
    assert [
        "music/song[Ab3]",
        "music/song[Cd4]",
        "music/song[Ab3]",
    ] == [str(planned.step.action_target) for planned in proposed.plan.steps if planned.step]
    assert ["GAP"] == p.plan_request("open song Ab3 then open song unknown", SCREEN).path


def test_keep_quoted_text_exactly_and_require_explicit_free_text_slots() -> None:
    """Preserve quoted input exactly and require an authored free-text slot."""
    write = Step(
        "note",
        action="Save <text>",
        action_target=Target("music", "note[<text>]"),
        phrases=("save <text>",),
    )
    p = planner(write, PLAY, check=resolve)
    body = "Keep   THIS, then play the preview please!"
    result = p.plan_request(f'Please save "{body}". Then play the preview.', SCREEN)
    assert result.path == ["music/note", "music/play"] and result.bindings["text"] == body
    assert ["GAP"] == p.plan_request("save two words", SCREEN).path
    free = planner(write, PLAY, text=("text",), check=resolve)
    assert "Two Words" == free.plan_request("save Two Words", SCREEN).bindings["text"]

    for unsafe in (
        'save "unterminated',
        'save "text" then erase it',
        "save this and erase it",
        "save <text>",
        "save *",
        "save this then",
    ):
        assert ["GAP"] == free.plan_request(unsafe, SCREEN).path


def _newest_song_planner() -> Planner:
    """Plan "play the newest song", whose lookup resolves to the song ``Ab3``."""
    latest = replace(
        PICK,
        action_target=Target("music", "newest"),
        action="Choose newest song",
        results_in=frozenset({Fact.of("selected", song="*")}),
        phrases=(),
    )
    play = replace(PLAY, requires=READ.requires, phrases=("play the newest song",))

    def lookup(match: PhraseMatch, state: ObservedState) -> PhraseResolution:
        return PhraseResolution(before=("music/pick",), selections={"song": "Ab3"})

    return planner(latest, play, check=lookup)


def test_specific_prerequisite_and_owner_guard_survive_detour_and_restore() -> None:
    """Retain the precise prerequisite and owner guard after a detour and reload."""
    p = _newest_song_planner()
    result = p.plan_request(
        "play the newest song",
        replace(SCREEN, selection={"album": "collection-A", "song": "OTHER"}),
    )
    assert ["music/pick", "music/play"] == result.path
    assert result.steps[0].step and result.steps[0].step.results_in == {
        Fact.of("selected", song="Ab3")
    }
    driver = FakeDriver(SCREEN)
    tracker = PlanTracker(driver, library=p.lib)
    state = tracker.start(result)
    tracker.pause(state, "detour")
    state = TrackerState.from_dict(state.to_dict())
    driver.state = replace(SCREEN, selection={"song": "OTHER"})
    tracker.jump(state, 1)
    assert state.status.value == "paused" and not driver.executed
    driver.state = replace(SCREEN, selection={"song": "Ab3"})
    tracker.resume(state)
    tracker.run(state)
    assert state.status is PlanStatus.DONE and [s.id for s in driver.executed] == ["play"]


def test_rejecting_only_the_last_step_does_not_resplit_a_review() -> None:
    """Keep accepted clauses intact when correcting only the final action."""

    class KeepWording:
        def itemize_guided(self, request: object, previous: object, feedback: object) -> None:
            pytest.fail("No new wording to interpret")

        def itemize(self, request: str) -> list[str]:
            pytest.fail("The steps already exist")

    p = planner(PICK, READ, check=resolve)
    p.itemizer = KeepWording()
    original = p.plan_request("open song Ab3 and read the title", SCREEN)
    review = replace(original, requires_review=True)
    revised = p.replan(review, [1], SCREEN, require_guidance=True)
    assert ["music/pick", "GAP"] == revised.path
    assert revised.steps[0] == original.steps[0]
    assert revised.intents == original.intents and revised.requires_review
    assert "music/read" == revised.rejections[0].ref


def test_review_cannot_change_a_verified_id_or_replay_a_rejected_step() -> None:
    """Protect verified identities and rejection bans during review."""
    p = planner(PICK, READ, PLAY, check=resolve)
    driver = FakeDriver(SCREEN)
    session = Session(p, PlanTracker(driver, library=p.lib), FakeGapFiller(driver))
    proposal = session.propose("open song Ab3 then read the title", {"song": "OTHER"})
    assert proposal.bindings == {"song": "Ab3"} and not proposal.unbound

    with pytest.raises(ValueError, match="new request"):
        session.bind([("song", "OTHER")])

    revised = session.revise([1])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["music/pick", "GAP"] == revised.plan.path
    assert revised.plan.steps[0] == proposal.plan.steps[0]
    assert "music/read" == revised.plan.rejections[0].ref

    with pytest.raises(RevisionNeedsGuidance):
        session.revise([], revised_intents=["open song Ab3", "show the title"])

    changed = session.revise([], revised_intents=["open song Ab3", "play the preview"])
    assert ["music/pick", "music/play"] == changed.plan.path
    assert not driver.executed


@pytest.mark.parametrize("matching", ["classic", "batched"])
@pytest.mark.parametrize(
    ("delimiter", "snippet"),
    [
        ("`", 'call("and",  then); // please!'),
        ("``", "use `sh0060` and then `sh0040` here"),
        ("```", "if ready and ok: save('file.py')"),
    ],
)
def test_backtick_code_is_one_value(
    matching: Literal["classic", "batched"], delimiter: str, snippet: str
) -> None:
    """Treat a backtick-delimited code as one value."""
    note = Step(
        "note", action="Save <text>", action_target=Target("music"), phrases=("save <text>",)
    )
    p = planner(note, PLAY, text=("text",), check=resolve)
    p.batch_judge = SimpleNamespace(judge_batch=lambda batch: pytest.fail("unexpected judge"))
    request = f"Save {delimiter}{snippet}{delimiter}. Then play the preview."
    plan = p.plan_request(request, SCREEN, matching=matching)
    assert ["music/note", "music/play"] == plan.path
    assert {"text": snippet} == plan.bindings


@pytest.mark.parametrize("name", ["src/clew/typed.py", "user_id", "v1.2.3", "O'Neil", "北 风"])
def test_backtick_identifier_spelling(name: str) -> None:
    """Preserve the exact spelling of backtick-delimited identifiers."""
    p = planner(PICK, check=lambda match, state: PhraseResolution(match.values))
    plan = p.plan_request(f"Open song `{name}`!", SCREEN)
    assert {"song": name} == plan.bindings
