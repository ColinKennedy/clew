"""Whole-request fallback at the host boundary, with no live model or Qt."""

from __future__ import annotations

import csv
import json
from copy import copy
from dataclasses import replace
from unittest.mock import Mock

import pytest

from clew import Pin, PlanStatus, PlanTools, PlanTracker, Step, Target
from clew.authoring import ToolFailure
from clew.session import Session
from fakes import FakeDriver
from request_suite import UnexpectedAI
from test_outcome_projects import AUTOMATIC, CASES, ROOT, Driver
from test_phrases import PICK, PLAY, SCREEN, planner, resolve

BY_ID = {c.case: c for c in CASES}
with (ROOT / "conversation.tsv").open(encoding="utf-8", newline="") as f:
    PAIRS = list(csv.DictReader(f, delimiter="\t"))
PARAGRAPHS = json.loads((ROOT / "paragraphs.json").read_text(encoding="utf-8"))

UNCERTAIN = [
    (row["case"], style, row[style])
    for row in PAIRS for style in ("uncertain", "verbose")
] + [(key, "paragraph", text) for key, text in PARAGRAPHS.items()]


class NoModel(UnexpectedAI):
    def judge_batch(self, batch):
        pytest.fail("An incomplete request is not a choice between verified alternatives")


def host_for(case):
    driver = Driver(case.project, case.start)
    p = copy(case.project.planner)
    p.itemizer = p.judge = p.batch_judge = NoModel()
    tools = PlanTools(Session(p, PlanTracker(driver, library=p.lib), NoModel()))
    # Give even a partial route ample opportunity to run. It must not start.
    tools.configure_auto_run(10)
    return tools, driver


def test_inventory():
    assert len(PAIRS) == len({row["case"] for row in PAIRS}) == 24
    assert all(row["case"] in AUTOMATIC for row in PAIRS)
    assert len(UNCERTAIN) == len({text for _, _, text in UNCERTAIN}) == 56
    assert all(len(row["rambling"].split()) >= 30 for row in PAIRS)
    assert all(len(row["verbose"].split()) >= 50 for row in PAIRS)
    assert len(PARAGRAPHS) == 8
    assert all(len(t.split()) >= 120 and "\n\n" in t for t in PARAGRAPHS.values())


def assert_handoff(tools, driver, text, mode="classic"):
    before = driver.observe()
    result = tools.call("propose_plan", {"request": text, "matching": mode})
    assert not result["auto_started"] and not result["covered"]
    assert not result["cancelled"] and not result["batch_called"]
    assert result["request"] == text and result["uncovered_intents"] == [text]
    assert [s["ref"] for s in result["steps"]] == ["GAP"]
    gap, = result["gaps"]
    assert gap["needs_agent"] and not gap["awaiting_reply"]
    assert not result["bindings"] and not result["unbound"] and not result["example_defaults"]
    packet = result["handoff"]
    assert packet["request"] == text and packet["reason"] and packet["detail"]
    assert packet["detail"] in result["guidance"]
    assert tools.show_plan()["handoff"] == packet
    with pytest.raises(ToolFailure):
        tools.call("approve_plan", {})
    assert not driver.actions and driver.observe() == before and tools.session.state is None
    return packet


@pytest.mark.parametrize("mode", ["classic", "batched", "ai"])
@pytest.mark.parametrize(
    "key,style,text", UNCERTAIN, ids=[f"{k}-{s}" for k, s, _ in UNCERTAIN],
)
def test_no_prefix_runs_before_host_interpretation(key, style, text, mode):
    tools, driver = host_for(BY_ID[key])
    packet = assert_handoff(tools, driver, text, mode)
    assert packet["reason"] == "unverified_request"


@pytest.mark.parametrize("mode", ["classic", "batched"])
@pytest.mark.parametrize("row", PAIRS, ids=lambda r: r["case"])
@pytest.mark.parametrize("style", ["plain", "casual"])
def test_use_the_local_route_first(row, mode, style):
    case = BY_ID[row["case"]]
    tools, driver = host_for(case)
    result = tools.propose_plan(row.get(style, case.request), matching=mode)
    assert result["auto_started"] and result["status"] == PlanStatus.DONE
    assert not result["handoff"] and not result["cancelled"] and not result["batch_called"]
    case.check_result(driver)


@pytest.mark.parametrize("row", PAIRS, ids=lambda r: r["case"])
def test_host_can_clarify_a_ramble_and_retry_once(row):
    """The host supplies a known-good interpretation. This does not test an AI's accuracy."""
    case = BY_ID[row["case"]]
    tools, driver = host_for(case)
    text = row["rambling"]
    before = driver.observe()
    result = tools.propose_plan(text)
    cleanup = Mock(return_value=case.request)
    if not result["covered"]:
        packet = result["handoff"]
        assert not result["auto_started"] and not driver.actions and driver.observe() == before
        assert packet["request"] == text and packet["reason"] == "unverified_request"
        tools.discard_plan()
        result = tools.propose_plan(cleanup(packet))
        cleanup.assert_called_once_with(packet)
    else:
        cleanup.assert_not_called()
    assert result["auto_started"] and result["status"] == PlanStatus.DONE
    assert not result["handoff"]
    case.check_result(driver)

@pytest.mark.parametrize("row", PAIRS, ids=lambda r: r["case"])
def test_long_text_inside_a_quoted_value_stays_local(row):
    """The same uncertain paragraph is harmless as data for a literal note."""
    write = Step(
        "note", action="Save <text>", blue=Target("music", "note[<text>]"),
        phrases=("save <text>",),
    )
    p = planner(write, PLAY, check=resolve, text=("text",))
    p.itemizer = p.judge = NoModel()
    text = row["verbose"]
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
        "Please open channel C8 and mute it. Actually stop.",
        "Open channel C8, no, never mind.",
        "Mute the channel. Don't do that.",
        "Set the channel to solo. Actually, don\u2019t do that.",
        'Save "mute the channel". Then never mind.',
        *(f"{text}\n\nActually, never mind." for text in PARAGRAPHS.values()),
    ],
    ids=lambda text: text[:38],
)
def test_explicit_withdrawal_has_no_work_for_anyone(mode, request_text):
    tools, driver = host_for(BY_ID["mixer-01"])
    out = tools.propose_plan(request_text, matching=mode)
    assert out["cancelled"] and not out["covered"] and not out["handoff"]
    assert not out["steps"] and not out["gaps"] and not out["uncovered_intents"]
    assert not out["auto_started"] and not out["batch_called"]
    assert tools.session.proposal.plan.cancelled
    with pytest.raises(ToolFailure, match="cancelled"):
        tools.approve_plan()
    with pytest.raises(ValueError, match="cancelled"):
        tools.session.approve()
    assert not tools.session.start_plan(tools.session.proposal.plan)
    assert not driver.actions and tools.session.state is None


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
def test_mentioning_a_stop_is_not_itself_a_cancellation(text):
    tools, driver = host_for(BY_ID["mixer-01"])
    p = tools.session.planner
    p.itemizer = None
    result = tools.propose_plan(text)
    assert not result["cancelled"] and result["handoff"] and not driver.actions


def test_host_retry_still_has_to_resolve_the_exact_record_and_respect_a_pin():
    p = planner(PICK, PLAY, check=resolve)
    driver = FakeDriver(SCREEN)
    tools = PlanTools(Session(p, PlanTracker(driver, library=p.lib), NoModel()))
    tools.configure_auto_run(10)
    original = "I think the song was Ab3 or Ab4, play the preview for the newer one"
    first = tools.propose_plan(original)
    assert first["handoff"]["request"] == original
    missing = tools.propose_plan("open song Ab4 then play the preview")
    assert missing["handoff"]["reason"] == "unverified_target"
    assert not missing["auto_started"] and not missing["bindings"]
    driver.state = replace(SCREEN, pins=frozenset({Pin(Target("music", "play"))}))
    blocked = tools.propose_plan("open song Ab3 then play the preview")
    assert blocked["handoff"]["reason"] == "blocked_by_pin"
    assert blocked["handoff"]["pins"] == [{"target": "music/play", "scope": "all"}]
    assert not blocked["auto_started"] and not driver.executed
