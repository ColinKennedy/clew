"""Whole-request fallback at the host boundary, with no live model or Qt."""

from __future__ import annotations

import csv
import json
from copy import copy
from dataclasses import replace
from typing import Literal
from unittest.mock import Mock

import pytest

from checks import present, record, records
from clew import Pin, PlanStatus, PlanTools, PlanTracker, Step, Target
from clew.authoring import ToolFailure
from clew.phrases import split_clauses
from clew.session import Session, Turn
from fakes import FakeDriver
from request_suite import UnexpectedAI
from test_outcome_projects import AUTOMATIC, CASES, ROOT, Case, Driver
from test_phrases import PICK, PLAY, SCREEN, planner, resolve

BY_ID = {c.case: c for c in CASES}

with (ROOT / "conversation.tsv").open(encoding="utf-8", newline="") as f:
    PAIRS = list(csv.DictReader(f, delimiter="\t"))

with (ROOT / "compound.tsv").open(encoding="utf-8", newline="") as f:
    SEQUENCES = list(csv.DictReader(f, delimiter="\t"))

with (ROOT / "positions.tsv").open(encoding="utf-8", newline="") as f:
    POSITIONS = list(csv.DictReader(f, delimiter="\t"))

PARAGRAPHS = json.loads((ROOT / "paragraphs.json").read_text(encoding="utf-8"))

UNCERTAIN = [
    (row["case"], style, row[style]) for row in PAIRS for style in ("uncertain", "verbose")
] + [(key, "paragraph", text) for key, text in PARAGRAPHS.items()]


class NoModel(UnexpectedAI):
    """Judge that fails the test if asked about an incomplete request."""

    def judge_batch(self, batch: object) -> list[int]:
        """Fail the test."""
        pytest.fail("An incomplete request is not a choice between verified alternatives")


def host_for(case: Case) -> tuple[PlanTools, Driver]:
    """Build planning tools and a driver for one project case, with auto-run on."""
    driver = Driver(case.project, case.start)
    p = copy(case.project.planner)
    p.itemizer = p.judge = p.batch_judge = NoModel()
    tools = PlanTools(Session(p, PlanTracker(driver, library=p.lib), NoModel()), response_version=1)
    # Give even a partial route ample opportunity to run. It must not start.
    tools.configure_auto_run(10)

    return tools, driver


def test_inventory() -> None:
    """Account for each expected handoff case in the fixture inventory."""
    assert len(PAIRS) == len({row["case"] for row in PAIRS}) == 24
    assert all(row["case"] in AUTOMATIC for row in PAIRS)
    assert len(UNCERTAIN) == len({text for _, _, text in UNCERTAIN}) == 56
    assert all(len(row["rambling"].split()) >= 30 for row in PAIRS)
    assert all(len(row["verbose"].split()) >= 50 for row in PAIRS)
    assert 8 == len(PARAGRAPHS)
    assert all(len(t.split()) >= 120 and "\n\n" in t for t in PARAGRAPHS.values())
    assert len(SEQUENCES) == len({row["case"] for row in SEQUENCES}) == 16
    assert all(row["case"] in AUTOMATIC for row in SEQUENCES)
    assert len(POSITIONS) == len({BY_ID[r["case"]].project.name for r in POSITIONS}) == 4


def _assert_handoff(
    tools: PlanTools,
    driver: Driver,
    text: str,
    mode: Literal["classic", "batched", "ai"] = "classic",
) -> dict[str, object]:
    before = driver.observe()
    result = tools.call("propose_plan", {"request": text, "matching": mode})
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not result["auto_started"] and not result["covered"]
    assert not result["cancelled"] and not result["batch_called"]
    assert result["request"] == text and result["uncovered_intents"] == [text]
    assert ["GAP"] == [s["ref"] for s in records(result["steps"])]
    (gap,) = records(result["gaps"])
    assert gap["needs_agent"] and not gap["awaiting_reply"]
    assert not result["bindings"] and not result["unbound"] and not result["example_defaults"]
    packet = record(result["handoff"])
    assert present(tools.session.proposal).plan.handoff == packet
    assert record(packet)["request"] == text and packet["reason"] and packet["detail"]
    assert str(packet["detail"]) in str(result["guidance"])
    assert tools.show_plan()["handoff"] == packet

    with pytest.raises(ToolFailure):
        tools.call("approve_plan", {})

    assert not driver.actions and driver.observe() == before and tools.session.state is None

    return packet


@pytest.mark.parametrize("mode", ["classic", "batched", "ai"])
@pytest.mark.parametrize(
    "key,style,text",
    UNCERTAIN,
    ids=[f"{k}-{s}" for k, s, _ in UNCERTAIN],
)
def test_no_prefix_runs_before_host_interpretation(
    key: str, style: str, text: str, mode: Literal["classic", "batched", "ai"]
) -> None:
    """Wait for host interpretation before executing any recognized prefix."""
    tools, driver = host_for(BY_ID[key])
    packet = _assert_handoff(tools, driver, text, mode)
    assert "unverified_request" == packet["reason"]


@pytest.mark.parametrize("mode", ["classic", "batched"])
@pytest.mark.parametrize("row", PAIRS, ids=lambda r: r["case"])
@pytest.mark.parametrize("style", ["plain", "casual"])
def test_use_the_local_route_first(
    row: dict[str, str], mode: Literal["classic", "batched", "ai"], style: str
) -> None:
    """Prefer an available local route before handing work to the host."""
    case = BY_ID[row["case"]]
    tools, driver = host_for(case)
    result = tools.propose_plan(row.get(style) or case.request, matching=mode)
    assert result["auto_started"] and result["status"] == PlanStatus.DONE
    assert not result["handoff"] and not result["cancelled"] and not result["batch_called"]
    case.check_result(driver)


@pytest.mark.parametrize("mode", ["classic", "batched"])
@pytest.mark.parametrize("row", SEQUENCES, ids=lambda r: r["case"])
def test_a_courtesy_can_surround_two_actions_but_a_condition_still_matters(
    row: dict[str, str], mode: Literal["classic", "batched", "ai"]
) -> None:
    """Ignore surrounding courtesy while preserving conditions on both actions."""
    case = BY_ID[row["case"]]
    tools, driver = host_for(case)
    _assert_handoff(tools, driver, row["uncertain"], mode)
    tools.discard_plan()
    result = tools.propose_plan(row["clear"], matching=mode)
    assert result["auto_started"] and not result["handoff"] and not result["batch_called"]
    assert result["status"] == PlanStatus.DONE
    case.check_result(driver)


@pytest.mark.parametrize("mode", ["classic", "batched", "ai"])
@pytest.mark.parametrize("row", POSITIONS, ids=lambda r: r["case"])
@pytest.mark.parametrize("position", [0, 1, 2], ids=["before", "between", "after"])
def test_keep_a_restriction_even_when_every_sentence_fits(
    row: dict[str, str], position: int, mode: Literal["classic", "batched", "ai"]
) -> None:
    """Keep user restrictions even when every sentence matches a scenario."""
    case = BY_ID[row["case"]]
    tools, driver = host_for(case)
    actions = [row["first"], row["second"]]
    parts = actions.copy()
    parts.insert(position, row["condition"])
    text = " ".join(parts)
    assert len(text.split()) >= 75 and len(split_clauses(text)) == 4
    _assert_handoff(tools, driver, text, mode)
    tools.discard_plan()
    # A positive control catches a matcher that declines every paragraph.
    result = tools.propose_plan(" ".join(actions))
    assert result["auto_started"] and result["status"] == PlanStatus.DONE
    case.check_result(driver)


@pytest.mark.parametrize("key,text", PARAGRAPHS.items(), ids=PARAGRAPHS)
def test_never_clip_a_long_request_to_a_recognized_first_sentence(key: str, text: str) -> None:
    """Preserve the full request when only its first sentence is recognized."""
    case = BY_ID[key]
    tools, driver = host_for(case)
    request = (
        f"{case.request}.\n\n{text}\n\n"
        "I know that's a lot of context for what sounded like a very simple thing when I "
        "started talking. I'm reading these messages off two screens and the dates don't "
        "line up, so the instruction at the beginning might refer to a different record. "
        "Please check the dates in both conversations before you touch anything, and leave "
        "everything as it is until you can tell which one is current."
    )
    assert len(request) > 1024
    _assert_handoff(tools, driver, request)


@pytest.mark.parametrize("row", PAIRS, ids=lambda r: r["case"])
def test_host_can_clarify_a_ramble_and_retry_once(row: dict[str, str]) -> None:
    """The host supplies a known-good interpretation. This does not test an AI's accuracy."""
    case = BY_ID[row["case"]]
    tools, driver = host_for(case)
    text = row["rambling"]
    before = driver.observe()
    result = tools.propose_plan(text)
    cleanup = Mock(return_value=case.request)

    if not result["covered"]:
        packet = record(result["handoff"])
        assert not result["auto_started"] and not driver.actions and driver.observe() == before
        assert record(packet)["request"] == text and packet["reason"] == "unverified_request"
        tools.discard_plan()
        result = tools.propose_plan(cleanup(packet))
        cleanup.assert_called_once_with(packet)
    else:
        cleanup.assert_not_called()

    assert result["auto_started"] and result["status"] == PlanStatus.DONE
    assert not result["handoff"]
    case.check_result(driver)


@pytest.mark.parametrize(
    "text",
    [pytest.param(r["verbose"], id=r["case"]) for r in PAIRS]
    + [pytest.param(t, id=f"{key}-paragraph") for key, t in PARAGRAPHS.items()],
)
def test_long_text_inside_a_quoted_value_stays_local(text: str) -> None:
    """A quoted line is data. Line breaks must survive a handoff unchanged."""
    write = Step(
        "note",
        action="Save <text>",
        action_target=Target("music", "note[<text>]"),
        phrases=("save <text>",),
    )
    p = planner(write, PLAY, check=resolve, text=("text",))
    p.itemizer = p.judge = NoModel()

    if "\n" in text:
        request = f'Please save "{text}"'
        declined = p.plan_request(request, SCREEN)
        assert declined.path == ["GAP"] and record(declined.handoff)["request"] == request
        # A separate one-line input of exactly the same length.
        text = text.replace("\n", " ")

    plan = p.plan_request(f'Please save "{text}"', SCREEN)
    assert plan.path == ["music/note"] and plan.bindings["text"] == text
    assert not plan.requires_review and not plan.cancelled


@pytest.mark.parametrize("mode", ["classic", "batched", "ai"])
@pytest.mark.parametrize(
    "request_text",
    [
        "Stop!",
        "Cancel.",
        "Never mind.",
        "Mute C8. Actually, never mind.",
        "Mute C8. Actually, stop.",
        "Open channel C8. Stop.",
        "Mute C8. Cancel.",
        "Please open channel C8 and mute it. Actually stop.",
        "Open channel C8, no, never mind.",
        "Mute the channel. Don't do that.",
        "Set the channel to solo. Actually, don\u2019t do that.",
        'Save "mute the channel". Then never mind.',
        *(f"{text}\n\nActually, never mind." for text in PARAGRAPHS.values()),
    ],
    ids=lambda text: text[:38],
)
def test_explicit_withdrawal_has_no_work_for_anyone(
    mode: Literal["classic", "batched", "ai"], request_text: str
) -> None:
    """Stop all work after the user withdraws the request."""
    tools, driver = host_for(BY_ID["mixer-01"])
    out = tools.propose_plan(request_text, matching=mode)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert out["cancelled"] and not out["covered"] and not out["handoff"]
    assert not out["steps"] and not out["gaps"] and not out["uncovered_intents"]
    assert not out["auto_started"] and not out["batch_called"]
    assert out["phase"] == "none" and tools.session.proposal is None

    with pytest.raises(ToolFailure, match="no proposed plan"):
        tools.approve_plan()

    with pytest.raises(ValueError, match="no proposed plan"):
        tools.session.approve()

    plan = tools.session.planner.plan_request(request_text, driver.observe(), matching=mode)
    assert plan.cancelled and not tools.session.start_plan(plan)
    assert not driver.actions and tools.session.state is None


def test_withdrawal_clears_a_pending_review_without_asking_the_classifier() -> None:
    """Clear pending review immediately on explicit withdrawal."""
    tools, driver = host_for(BY_ID["mixer-01"])
    tools.configure_auto_run(0)
    pending = tools.propose_plan("Mute the channel")
    assert pending["covered"] and tools.session.proposal
    classifier = Mock()
    tools.session.classifier = classifier
    assert tools.session.classify("Actually, never mind.") is Turn.ABANDON
    classifier.classify.assert_not_called()
    withdrawn = tools.propose_plan("Actually, never mind.", bindings={"channel": "C8"})
    assert withdrawn["cancelled"] and not withdrawn["bindings"]
    (issue,) = records(withdrawn["issues"])
    assert issue["code"] == "cancelled" and issue["next"] == "stop"
    assert tools.show_plan()["phase"] == "none" and tools.session.proposal is None

    with pytest.raises(ToolFailure):
        tools.approve_plan()

    with pytest.raises(ToolFailure):
        tools.advance_plan()

    assert not tools.plan_status()["issues"]
    assert not driver.actions


@pytest.mark.parametrize(
    "text",
    [
        "Cancel the recording",
        "Don't stop",
        "Mute C8 unless I cancel",
        'Did they say "stop"?',
        "Open channel C8 and stop recording",
        "Mute C7. Never mind, make it solo instead.",
        "Stop if you see a warning",
        "Can you explain what it means to stop?",
        "When you say stop, do you mean the whole session?",
        'Save "Actually, never mind."',
    ],
)
def test_mentioning_a_stop_is_not_itself_a_cancellation(text: str) -> None:
    """Distinguish a reference to stopping from an instruction to cancel."""
    tools, driver = host_for(BY_ID["mixer-01"])
    p = tools.session.planner
    p.itemizer = None
    result = tools.propose_plan(text)
    assert not result["cancelled"] and result["handoff"] and not driver.actions


def test_authored_action_or_quoted_content_takes_priority_over_politeness() -> None:
    """Preserve authored actions and quoted content when removing courtesy words."""
    thanks = Step(
        "thank",
        action="Send a thank you",
        action_target=Target("music", "thank"),
        phrases=("thank you",),
    )
    p = planner(PICK, PLAY, thanks, check=resolve)
    command = "Open song Ab3 and play the preview. Thank you."
    assert ["music/pick", "music/play", "music/thank"] == p.plan_request(command, SCREEN).path

    for extra in ("only when ready", "please delete the original", "unless I cancel"):
        text = f"Hey there, open song Ab3, {extra}, then play the preview."
        assert ["GAP"] == p.plan_request(text, SCREEN).path

    write = Step(
        "note",
        action="Save <text>",
        action_target=Target("music", "note[<text>]"),
        phrases=("save <text>",),
    )
    p = planner(PICK, write, check=resolve, text=("text",))
    text = 'Open song Ab3 and save "Thanks, and never mind."'
    plan = p.plan_request(text, SCREEN)
    assert ["music/pick", "music/note"] == plan.path
    assert "Thanks, and never mind." == plan.bindings["text"]


@pytest.mark.parametrize("command", ["Stop playback", "Cancel the recording"])
def test_named_stop_actions_are_ordinary_commands(command: str) -> None:
    """Treat named stop actions as ordinary commands."""
    step = Step(
        "transport",
        action=command,
        action_target=Target("music", "button"),
        phrases=(command,),
    )
    plan = planner(step).plan_request(command, SCREEN)
    assert not plan.cancelled and plan.path == ["music/transport"]


def test_host_retry_still_has_to_resolve_the_exact_record_and_respect_a_pin() -> None:
    """Recheck record identity and live pins when the host retries."""
    p = planner(PICK, PLAY, check=resolve)
    driver = FakeDriver(SCREEN)
    tools = PlanTools(Session(p, PlanTracker(driver, library=p.lib), NoModel()), response_version=1)
    tools.configure_auto_run(10)
    original = "I think the song was Ab3 or Ab4, play the preview for the newer one"
    first = tools.propose_plan(original)
    assert record(first["handoff"])["request"] == original
    missing = tools.propose_plan("open song Ab4 then play the preview")
    assert "unverified_target" == record(missing["handoff"])["reason"]
    assert not missing["auto_started"] and not missing["bindings"]
    driver.state = replace(SCREEN, pins=frozenset({Pin(Target("music", "play"))}))
    blocked = tools.propose_plan("open song Ab3 then play the preview")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "blocked_by_pin" == record(blocked["handoff"])["reason"]
    assert [{"target": "music/play", "scope": "all"}] == record(blocked["handoff"])["pins"]
    assert not blocked["auto_started"] and not driver.executed
