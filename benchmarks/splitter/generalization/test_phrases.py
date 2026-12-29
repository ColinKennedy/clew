"""Deterministic development checks. No Qt, cached model replies or held-out labels."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import SimpleNamespace

    from benchmarks.splitter.generalization.engine import Decision


from types import SimpleNamespace as NS

import pytest

from . import author
from .catalog import question_index, resolve
from .engine import ALL, ASK, COMBINE, IDS, REVIEW, TRIM, VOCAB, Matcher, sources
from .phrases import examples, infer, pad_trim


def test_three_examples_are_enough_without_annotations() -> None:
    """Infer a new phrase from three examples without extra labels."""
    pairs = list(
        examples("""
    # step: play
    # example: play the selected version
    # example: watch the selected version
    # example: play the latest take
    When the user plays something
    """)
    )
    assert not infer([pairs[0], pairs[2]], {"play"})
    (evidence,) = infer(pairs, {"play"})
    assert "watch the latest take" == evidence.result
    assert {evidence.source, evidence.first, evidence.second} == {text for _, text in pairs}


def test_the_same_process_works_without_any_demo_vocabulary() -> None:
    """Generalize to unfamiliar vocabulary while rejecting ambiguous phrases."""
    pairs = [
        ("read", "read the current chapter"),
        ("read", "narrate the current chapter"),
        ("read", "read chapter <number>"),
    ]
    (result,) = infer(pairs, {"read"})
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "narrate chapter <number>" == result.result
    assert not infer([*pairs, ("export", result.result)], {"read"})
    assert not infer([*pairs, ("export", pairs[1][1])], {"read"})
    assert not infer(pairs, {"export"})


@pytest.mark.parametrize(
    "a,b",
    [
        ("open the current item", "open the previous item"),
        ("selected account details", "latest account details"),
        ("show the current item", "do not show the current item"),
        ("see <owner> and the image", "see <guest> and the image"),
        ("show my book", "show every book"),
        ("show", "play"),
    ],
)
def test_never_learn_a_change_of_scope(a: str, b: str) -> None:
    """Reject inferred variants that change which records are affected."""
    pairs = [("one", p) for p in (a, b, a.split()[0] + " the first entry")]
    assert not infer(pairs, {"one"})


def catalog() -> SimpleNamespace:
    """A fake data catalog with two projects."""
    return NS(
        projects=lambda: [NS(id="A"), NS(id="B")],
        shots=lambda project_id: [
            NS(code="sh0080", id=project_id + "_sh0080", project_id=project_id)
        ],
        tasks=lambda shot_id: [NS(id=shot_id + "_sound", shot_id=shot_id)],
    )


def fake_library() -> SimpleNamespace:
    """A library with one look-only step."""
    reads = NS(
        id="read-status",
        look="status badge",
        action=None,
        explanation_target=NS(element="status_badge"),
    )

    return NS(steps={"read": reads})


def match(
    text: str, flags: frozenset[str] | set[str] = ALL, selected: dict[str, str] | None = None
) -> Decision:
    """Match the text against the fake library and catalog."""
    engine = Matcher(fake_library(), {}, flags, sources())

    return engine.match(text, catalog(), selected or {"project": "A"})


def test_lookup_reads_the_current_project_every_time() -> None:
    """Resolve records against the currently selected project on each lookup."""
    app = catalog()

    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    for project in (
        "A",
        "B",
        "A",
    ):
        found = resolve(app, {"project": project}, "shot", "sh0080")
        assert found is not None
        assert found.identifier == project + "_sh0080"

    assert resolve(app, {}, "shot", "sh0080") is None
    assert resolve(app, {"project": "A"}, "shot", "B_sh0080") is None
    assert resolve(app, {"project": "A"}, "project", "C") is None
    assert resolve(app, {"project": "A", "shot": "A_sh0080"}, "task", "B_sh0080_sound") is None
    previous = app.shots
    app.shots = lambda project_id: previous(project_id) * 2
    assert resolve(app, {"project": "A"}, "shot", "sh0080") is None


@pytest.mark.parametrize(
    "text",
    [
        "Roll back the selected version",
        "Roll over the selected version",
        "Please roll the selected version then delete it",
        "Do not roll the preview",
        "Launch a review job at noon",
        "Schedule a review job",
        "Log a note on this version",
        'Log a note "Keep this" and send it',
        'Log a note "Keep this" then never mind',
        "Open project X",
        "Open shot sh0070",
        "Select task A_sh0080_sound",
        "Open both shots",
        "Can you approve this take?",
        "Why did the job fail?",
        "Has the review failed? Then start over.",
        "Navigate to sh0080 then share it",
        "Go to sh0080 unless it is locked",
        "Fetch the shot list and then turn it into a spreadsheet",
    ],
)
def test_changed_action_or_destination_stops(text: str) -> None:
    """Stop when a proposed variation changes the action or destination."""
    assert not match(text).goals


def test_dont_use_generated_examples_as_training_data() -> None:
    """Exclude generated phrases from the examples used to infer more phrases."""
    original, review = sources()
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert set(review) <= set(author.suggestions(original))
    assert ("submit-review", "schedule a review job") not in review
    assert not match("Log a review note about red", frozenset()).goals
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "red" == match("Log a review note about red", {REVIEW}).goals[0].body
    assert ("Do NOT trim this, then move real quick") == match(
        'Log a note "Do NOT trim this, then move real quick"'
    ).goals[0].body
    assert "the sky real quick" == match("Log a note about the sky real quick").goals[0].body


def test_question_needs_a_readable_result_and_the_correct_value() -> None:
    """Require a readable answer with the expected value."""
    library = fake_library()
    assert ("read-status", "approved") == question_index(library.steps.values())[
        "is this take approved"
    ]
    library.steps["read"].action = "approve"
    assert not question_index(library.steps.values())
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "approved" == match("Is this take approved?", {ASK}).question
    assert "" == match("Is this take approved?", set()).question
    assert "approved" == match("Is this version approved?", {ASK}).question


def test_a_record_is_not_an_extra_demo_prerequisite() -> None:
    """Avoid requiring unrelated demo records before performing the action."""
    a = match("Jump into sh0080 real quick", {IDS, VOCAB, TRIM})
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "A_sh0080" == a.records[0].identifier
    assert len(a.goals) == 1 and not a.goals[0].specific
    assert not match("Jump into sh0080 real quick", {VOCAB, TRIM}).goals


def test_separate_changes_really_are_optional() -> None:
    """Allow independent changes without requiring every optional change."""
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert not match("Show the review result", set()).goals
    assert "check-review" == match("Show the review result", {COMBINE}).goals[0].name
    assert not match("Roll the selected version", set()).goals
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "play-preview" == match("Roll the selected version", {VOCAB}).goals[0].name
    assert not match("Play this version real quick", set()).goals
    assert "play-preview" == match("Play this version real quick", {TRIM}).goals[0].name
    # wanna-split: ignore[WS204]  # the assertions are the point of the test
    assert "Play this version at noon" == pad_trim("Play this version at noon")
    assert "Play the selected version" == pad_trim("Play the selected version, thanks")
    assert "Play It" == pad_trim("When you have a moment, Play It")
