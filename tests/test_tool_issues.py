"""A failed call explains how to recover without mutating the plan."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from clew import AuthoringTools, Fact, PlanTools, handoff
from clew.authoring import ToolFailure
from clew.model import Step, Target
from clew.plan_tools import _waiting_issues
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.tracking import PlanStatus
from test_reentry import Host, drive, make_session


@pytest.mark.parametrize("detour", [False, True])
def test_pending_wait_clears_on_arrival(detour):
    """Clear a pending wait when its result arrives."""
    host = Host()
    session = make_session(host)
    ready = Fact.of("finished", job="42")
    step = Step(
        "wait", results_in=frozenset({ready}), wait_for_result=True,
        explanation_target=Target("jobs", "status", "qml:Jobs.qml#jobs"),
    )
    planned = PlannedStep(StepKind.GUIDED, StepRole.MATCH, "wait", (0,), "jobs", step)
    session.start_plan(Plan(("wait",), (planned,), 1.0))
    state = session.state
    assert state.status == PlanStatus.WAITING
    updates = []
    tools = PlanTools(session, on_status=updates.append)
    for _ in range(100):
        tools.external_update()
    assert not updates
    assert tools.plan_status()["plan"]["step"]["ref"] == "jobs/wait"
    (issue,) = tools.plan_status()["issues"]
    assert tools.show_plan()["issues"] == [issue]
    assert issue["code"] == "waiting" and issue["next"] == "wait"
    details = issue["details"]
    assert details["target"] == {
        "widget": "jobs", "element": "status", "source": "qml:Jobs.qml#jobs",
    }
    assert details["step"] == 1 and details["waiting_for"] == ["finished(job=42)"]
    if detour:
        session.tracker.pause(state)
    [waiting] = _waiting_issues(state)
    assert waiting == {**details, **{k: issue[k] for k in ("code", "next", "guidance")}}
    host.facts.add(ready)
    tools.external_update()
    assert state.status == PlanStatus.OFFERED
    assert not tools.plan_status()["issues"]
    tools.external_update()
    assert updates == [tools.plan_status()]
    assert updates[0]["plan"]["question"]["kind"] == "resume_offer"
    assert "execute" not in host.calls


def test_async_last_step_reports_position_instead_of_its_internal_key():
    """Report a waiting final step by position without leaking internal keys."""
    session = make_session(Host())
    step = Step("submit", action="submit")
    planned = PlannedStep(StepKind.GUIDED, StepRole.MATCH, "submit", (0,), "jobs", step)
    state = session.tracker.start(Plan(("submit",), (planned,), 1.0))
    state.steps[0] = replace(state.steps[0], key=17)
    session.tracker.run(state)
    state.waiting_for = frozenset({Fact.of("finished", job="42")})
    state.status = PlanStatus.WAITING
    assert _waiting_issues(state)[0]["step"] == 1


@pytest.mark.parametrize("arguments", [
    {}, {"step": True}, {"step": "1"}, {"step": -1}, {"step": 1.9},
    {"step": 8}, {"step": 1, "extra": True},
])
def test_invalid_calls_never_dispatch_or_change_progress(arguments):
    """Reject invalid calls before dispatch or changes to progress."""
    host = Host()
    session = make_session(host)
    drive(session, "execute")
    tools = PlanTools(session)
    before = session.state.to_dict()
    with pytest.raises(ToolFailure) as caught:
        tools.call("continue_at_step", arguments)
    (issue,) = caught.value.issues
    assert issue["code"] == "invalid_input"
    assert issue["next"] == "correct_input"
    assert issue["tool"] == "continue_at_step"
    if arguments.get("step") == 8:
        assert issue["received"] == 8 and issue["allowed_range"] == [1, 1]
    assert session.state.to_dict() == before
    assert host.calls.count("execute") == 1


@pytest.mark.parametrize(("step", "shown"), [(8, "8"), ("private input", "<invalid>")])
def test_continue_logs_the_refusal_without_echoing_invalid_text(step, shown, caplog):
    """Log continuation failures without repeating invalid input."""
    session = make_session(Host())
    drive(session, "execute")
    with pytest.raises(ToolFailure) as caught:
        PlanTools(session).continue_at_step(step)
    assert caught.value.issues[0]["code"] == "invalid_input"
    assert f"continue_at_step rejected step {shown} (invalid_input)" in caplog.messages
    assert "private input" not in caplog.text


def test_busy_is_a_call_failure_and_the_same_tool_works_after_the_plugin_finishes():
    """Allow a busy tool to run again once its plugin returns."""
    host = Host("fill")
    session = make_session(host)
    tools = PlanTools(session)

    def recurse():
        with pytest.raises(ToolFailure) as refused:
            tools.call("propose_plan", {"request": "open the shot"})
        (issue,) = refused.value.issues
        assert issue["code"] == "planning_busy" and issue["operation"] == "gap_filler"
        assert issue["next"] == "finish_plugin"

    host.during = recurse
    drive(session, "fill")
    assert session.proposal is None
    assert tools.propose_plan("open the shot")["plan"]["steps"]


def test_mcp_errors_are_json_text_without_rejected_strings(monkeypatch):
    """Return parseable MCP errors without exposing rejected input."""
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError

    from clew.mcp_server import build_server

    monkeypatch.setattr(handoff, "_GRACE", 0.01)
    host = Host()
    session = make_session(host)
    drive(session, "execute")
    server = build_server(AuthoringTools(), plan=PlanTools(session))

    async def error(name, args):
        with pytest.raises(ToolError) as rejected:
            await server.call_tool(name, args)
        assert "private-content" not in str(rejected.value)
        (issue,) = json.loads(str(rejected.value))["issues"]
        return issue

    for args in ({}, {"step": True}, {"step": "private-content"}, {"step": 8}):
        issue = asyncio.run(error("continue_at_step", args))
        assert issue["code"] == "invalid_input" and issue["details"]["argument"] == "step"
    with session.lock, handoff.outside("clew.plugin.gap_filler"):
        issue = asyncio.run(error("show_plan", {}))
        assert issue["code"] == "planning_busy"
    assert not asyncio.run(server.call_tool("show_plan", {})).is_error
    assert host.calls.count("execute") == 1
