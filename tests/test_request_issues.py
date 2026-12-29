"""Check refusal evidence before any intent can run or an example can enter a binding."""
from __future__ import annotations

from dataclasses import replace

import pytest

from checks import record, records
from clew import ObservedState, PhraseMatch, PhraseResolution, PlanTools, PlanTracker, Target
from clew._request_issues import request_issues
from clew.session import Session
from fakes import FakeDriver, FakeGapFiller
from test_delegation import REQUEST, Chooser, empty_session
from test_phrases import PICK, PLAY, SCREEN, planner, resolve


def test_keep_the_entire_conditional_request() -> None:
    """Preserve the condition when handing off a compound request."""
    text = "open song Ab3 then play the preview if approved"
    driver = FakeDriver(SCREEN)
    p = planner(PICK, PLAY, check=resolve)
    tools = PlanTools(Session(p, PlanTracker(driver, library=p.lib), FakeGapFiller(driver)))
    tools.configure_auto_run(10)
    proposal = tools.propose_plan(text)
    assert not driver.executed and not proposal["events"]
    assert tools.session.proposal
    [issue] = request_issues(tools.session.proposal.plan)
    assert issue["code"] == "unverified_request" and issue["request"] == text
    assert issue["next"] == "clarify" and "target" not in issue


@pytest.mark.parametrize(("song", "album"), [("Ab4", "collection-A"), ("Ab3", "wrong")])
def test_failed_child_keeps_only_the_relevant_context(song: str, album: str) -> None:
    """Limit failure details to the context needed to repair that child."""
    source = "qml:src/Songs.qml#music"
    pick = replace(PICK, action_target=Target("music", "song[<song>]", source))
    p = planner(pick, PLAY, check=resolve)
    screen = replace(SCREEN, selection={"album": album, "irrelevant": "private"})
    refused = p.plan_request(f"open song {song} then play the preview", screen)
    [issue] = request_issues(refused)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert not refused.bindings and refused.path == ["GAP"]
    assert issue["code"] == "unverified_target" and issue["next"] == "verify_target"
    assert {"album": album} == issue["parent"]
    assert issue["slot"] == "song" and issue["value"] == song
    assert {"widget": "music", "element": "song[<song>]", "source": source} == issue["target"]
    assert not request_issues(p.plan_request("open song Ab3", SCREEN))


def test_host_approved_duplicate_names_never_auto_select() -> None:
    """Ask which record to use when approved names collide."""
    def duplicate(match: PhraseMatch, state: ObservedState) -> PhraseResolution:
        if match.values.get("song") == "Echo":
            return PhraseResolution(
                match.values, display_choices={"song": ("Ab3", "Ab4", "Ab3")},
            )

        return PhraseResolution(match.values)

    driver = FakeDriver(SCREEN)
    p = planner(PICK, PLAY, check=duplicate)
    tools = PlanTools(Session(p, PlanTracker(driver, library=p.lib), FakeGapFiller(driver)))
    tools.configure_auto_run(10)
    refusal = tools.propose_plan("open song Echo then play the preview")
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert refusal["issues"] == tools.plan_status()["issues"] == tools.show_plan()["issues"]
    assert ["Ab3", "Ab4"] == records(refusal["issues"])[0]["details"]["choices"]
    assert not refusal["events"] and not record(refusal["plan"])["bindings"] and not driver.executed
    assert tools.session.proposal
    [issue] = request_issues(tools.session.proposal.plan)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert issue["code"] == "ambiguous_target" and issue["next"] == "supply_choice"
    assert issue["choices"] == ["Ab3", "Ab4"] and issue["value"] == "Echo"
    assert not request_issues(p.plan_request("open song Ab3 then play the preview", SCREEN))


def test_only_the_next_choice_is_actionable() -> None:
    """Allow only the first unresolved choice to change the plan."""
    driver = FakeDriver(ObservedState(visible=frozenset({"songs"})))
    session = empty_session(driver, Chooser(driver))
    [first] = request_issues(session.propose(REQUEST).plan)
    assert (first["step"], first["slot"]) == (1, "album")
    partial = session.bind([("album", "A")])
    assert partial
    [second] = request_issues(partial.plan)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert (second["step"], second["slot"]) == (2, "song")
    assert "choices" not in first and "choices" not in second
    assert "EXAMPLE" not in str(first) and "NEVER" not in str(second)
    ready = session.bind([("song", "B")])
    assert ready and not request_issues(ready.plan) and not driver.executed
