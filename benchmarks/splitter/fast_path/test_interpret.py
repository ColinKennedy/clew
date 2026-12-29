"""Exercise the experimental grammar without a UI, an index or a model."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from benchmarks.splitter.fast_path.routes import Goal


import pytest

from .accuracy import RunResult, paired, respond
from .interpret import frame_answer, interpret
from .routes import FRAMES, NOTES


def one(text: str) -> Goal:
    """Interpret the text and return its only goal."""
    choices, stage = interpret(text, {})
    assert stage == "matched" and len(choices) == 1

    return choices[0][0]


@pytest.mark.parametrize(
    "text",
    [
        "Can I read the most recent version's comments?",
        "What have the reviewers said about the newest take?",
        "Show me feedback left on this shot's latest version.",
        "What feedback does the latest version have?",
    ],
)
def test_notes_with_an_owner(text: str) -> None:
    """Resolve whose notes the user wants to inspect."""
    goal = one(text)
    assert goal.name == NOTES and goal.latest and not goal.body


@pytest.mark.parametrize(
    "text",
    [
        "Please leave a note on this version saying “Keep A AND B, then fade.”",
        'Write a comment "Keep A AND B, then fade." for the selected take.',
        "Post a review note: 'Keep A AND B, then fade.'",
    ],
)
def test_note_payload(text: str) -> None:
    """Preserve the requested note content when extracting the action."""
    goal = one(text)
    assert goal.name == "write-note" and not goal.latest
    assert "Keep A AND B, then fade." == goal.body


def test_quoted_text_does_not_choose_the_target_or_cancel_the_action() -> None:
    """Keep quoted instructions from changing the destination or cancelling a write."""
    goal = one('Add a comment to the selected take saying "No, use latest sh0040."')
    assert "No, use latest sh0040." == goal.body
    assert not goal.specific and not goal.latest


@pytest.mark.parametrize(
    "request_text,kind",
    [
        ("What is the frame range for the selected shot?", "range"),
        ("How many frames are in this shot?", "count"),
        ("Which frame does this shot begin on?", "first"),
        ("What's the final frame of this shot?", "last"),
        ("Show me the first and last frames of this shot.", "range"),
    ],
)
def test_frame_kind(request_text: str, kind: str) -> None:
    """Distinguish requests for frame bounds, ranges and counts."""
    goal = one(request_text)
    assert goal.name == FRAMES and goal.answer == kind


# wanna-split: ignore[WS204] # these asserts are what the test checks
def test_frame_numbering() -> None:
    """Count both endpoint frames and reject inverted ranges."""
    assert 1001 == frame_answer("first", 1001, 1008)
    assert 1008 == frame_answer("last", 1001, 1008)
    assert 8 == frame_answer("count", 1001, 1008)
    assert 1 == frame_answer("count", 1001, 1001)
    assert [1001, 1008] == frame_answer("range", 1001, 1008)

    with pytest.raises(ValueError):
        frame_answer("count", 1001, 1000)


@pytest.mark.parametrize(
    "text",
    [
        "Do not post a comment about timing",
        "Leave a note on the selected take",
        "Write a note about the shadows on the other version",
        "Write a comment about lighting for Alex",
        'Post a comment "hello" then archive the project',
        'Post "a" and "b" as comments',
        "Look at the latest take's soundtrack",
        "Show the frame rate of the shot",
        "What's the last frame on sh9999?",
        "Open the latest version of sh9999",
        "Read both versions' notes",
        "Move task ORBIT_sh0090_anim to in progress",
        "Delete feedback on this version",
        "Add a comment to each version",
        'Write a note saying "unclosed',
        "Show the notes then do not play this version",
        "Read the newest version's notes; send them to me",
        "Open the latest version and put it into pending review",
        "Play this version then change its status to in progress",
        'Write a note on the current latest version saying "Keep it."',
    ],
)
def test_no_partial_requests(text: str) -> None:
    """Avoid acting on only the supported part of a request."""
    assert not interpret(text, {})[0]


def test_newlines_preserve_order() -> None:
    """Respect the order of commands separated by newlines."""
    choices, _ = interpret("Open the latest version\nPlay it. Then check its status.", {})
    assert [
        "open-latest",
        "play-preview",
        "read-status",
    ] == [options[0].name for options in choices]


def test_answer_depends_only_on_the_shown_values() -> None:
    """Base the answer solely on values visible to the user."""
    run: RunResult = {"done": True, "observed": {"shown": [9, 17], "source": {"count": 0}}}
    assert 9 == respond(run, "count")["reply"]
    stopped = run.copy()
    stopped["done"] = False
    assert "reply" not in respond(stopped, "count")
    assert "reply" not in respond({"done": True, "observed": {}}, "count")


def test_both_gains_and_losses_count() -> None:
    """Report lost successes alongside newly correct answers."""
    assert {"gained": 1, "lost": 1, "sign_test": 1} == paired([True, False], [False, True])
    assert paired([False] * 6, [True] * 6)["sign_test"] == 2 / 64
