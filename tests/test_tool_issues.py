"""A failed call explains how to recover without mutating the plan."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import TYPE_CHECKING, cast

import pytest

if TYPE_CHECKING:
    from mcp.server import MCPServer

from checks import present, record, records
from clew import AuthoringTools, Fact, PlanTools, handoff
from clew.authoring import ToolFailure
from clew.model import Step, Target
from clew.plan_tools import _waiting_issues
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.tracking import PlanStatus, TrackerState
from test_reentry import Host, drive, make_session


@pytest.mark.parametrize("detour", [False, True])
def test_pending_wait_clears_on_arrival(detour: bool) -> None:
    """Clear a pending wait when its result arrives."""
    host = Host()
    session = make_session(host)
    ready = Fact.of("finished", job="42")
    step = Step(
        "wait",
        results_in=frozenset({ready}),
        wait_for_result=True,
        explanation_target=Target("jobs", "status", "qml:Jobs.qml#jobs"),
    )
    planned = PlannedStep(StepKind.GUIDED, StepRole.MATCH, "wait", (0,), "jobs", step)
    session.start_plan(Plan(("wait",), (planned,), 1.0))
    state = present(session.state)
    assert state.status == PlanStatus.WAITING
    updates: list[dict[str, object]] = []
    tools = PlanTools(session, on_status=updates.append)

    for _ in range(100):
        tools.external_update()

    assert not updates
    assert "jobs/wait" == record(tools.plan_status()["plan"])["step"]["ref"]
    (issue,) = records(tools.plan_status()["issues"])
    assert [issue] == tools.show_plan()["issues"]
    assert issue["code"] == "waiting" and issue["next"] == "wait"
    details = issue["details"]
    assert {
        "widget": "jobs",
        "element": "status",
        "source": "qml:Jobs.qml#jobs",
    } == details["target"]
    assert details["step"] == 1 and details["waiting_for"] == ["finished(job=42)"]

    if detour:
        session.tracker.pause(state)

    [waiting] = _waiting_issues(state)
    assert {**details, **{k: issue[k] for k in ("code", "next", "guidance")}} == waiting
    host.facts.add(ready)
    tools.external_update()
    assert present(state).status == PlanStatus.OFFERED
    assert not tools.plan_status()["issues"]
    tools.external_update()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [tools.plan_status()] == updates
    assert "resume_offer" == record(record(updates[0]["plan"])["question"])["kind"]
    assert "execute" not in host.calls


def _waiting_final_step() -> TrackerState:
    """Leave a one-step plan waiting, under an internal key unlike its position."""
    # wanna-split: ignore[WS201]  # already one named step
    session = make_session(Host())
    step = Step("submit", action="submit")
    planned = PlannedStep(StepKind.GUIDED, StepRole.MATCH, "submit", (0,), "jobs", step)
    state = session.tracker.start(Plan(("submit",), (planned,), 1.0))
    state.steps[0] = replace(state.steps[0], key=17)
    session.tracker.run(state)
    state.waiting_for = frozenset({Fact.of("finished", job="42")})
    state.status = PlanStatus.WAITING

    return state


def test_async_last_step_reports_position_instead_of_its_internal_key() -> None:
    """Report a waiting final step by position without leaking internal keys."""
    state = _waiting_final_step()
    assert 1 == _waiting_issues(state)[0]["step"]


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"step": True},
        {"step": "1"},
        {"step": -1},
        {"step": 1.9},
        {"step": 8},
        {"step": 1, "extra": True},
    ],
)
def test_invalid_calls_never_dispatch_or_change_progress(arguments: dict[str, object]) -> None:
    """Reject invalid calls before dispatch or changes to progress."""
    host = Host()
    session = make_session(host)
    drive(session, "execute")
    tools = PlanTools(session)
    before = present(session.state).to_dict()

    with pytest.raises(ToolFailure) as caught:
        tools.call("continue_at_step", arguments)

    (issue,) = caught.value.issues
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "invalid_input" == issue["code"]
    assert "correct_input" == issue["next"]
    assert "continue_at_step" == issue["tool"]

    if arguments.get("step") == 8:
        assert issue["received"] == 8 and issue["allowed_range"] == [1, 1]

    assert present(session.state).to_dict() == before
    assert 1 == host.calls.count("execute")


@pytest.mark.parametrize(("step", "shown"), [(8, "8"), ("private input", "<invalid>")])
def test_continue_logs_the_refusal_without_echoing_invalid_text(
    step: int | str, shown: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Log continuation failures without repeating invalid input."""
    session = make_session(Host())
    drive(session, "execute")

    with pytest.raises(ToolFailure) as caught:
        PlanTools(session).continue_at_step(cast(int, step))

    assert "invalid_input" == caught.value.issues[0]["code"]
    assert f'continue_at_step rejected step "{shown}" ("invalid_input")' in caplog.messages
    assert "private input" not in caplog.text


def test_busy_is_a_call_failure_and_the_same_tool_works_after_the_plugin_finishes() -> None:
    """Allow a busy tool to run again once its plugin returns."""
    host = Host("fill")
    session = make_session(host)
    tools = PlanTools(session)

    def recurse() -> None:
        with pytest.raises(ToolFailure) as refused:
            tools.call("propose_plan", {"request": "open the shot"})

        (issue,) = refused.value.issues
        assert issue["code"] == "planning_busy" and issue["operation"] == "gap_filler"
        assert "finish_plugin" == issue["next"]

    host.during = recurse
    drive(session, "fill")
    assert session.proposal is None
    assert record(tools.propose_plan("open the shot")["plan"])["steps"]


async def _tool_error(
    server: MCPServer[None], name: str, args: dict[str, object]
) -> dict[str, object]:
    """Call a tool that must fail and return its one issue, which hides the input."""
    # NOTE: needs the optional `mcp` extra, so the caller has already skipped.
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError) as rejected:
        await server.call_tool(name, args)

    assert "private-content" not in str(rejected.value)
    (issue,) = json.loads(str(rejected.value))["issues"]

    return cast(dict[str, object], issue)


def _assert_invalid_continue_errors(server: MCPServer[None]) -> None:
    """Require a JSON error naming the argument for each bad continue call."""
    invalid: tuple[dict[str, object], ...] = (
        {},
        {"step": True},
        {"step": "private-content"},
        {"step": 8},
    )

    for args in invalid:
        issue = asyncio.run(_tool_error(server, "continue_at_step", args))
        assert "invalid_input" == issue["code"]
        assert "step" == record(issue["details"])["argument"]


def test_mcp_errors_are_json_text_without_rejected_strings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Return parseable MCP errors without exposing rejected input."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.types import CallToolResult

    from clew.mcp_server import build_server

    monkeypatch.setattr(handoff, "_GRACE", 0.01)
    host = Host()
    session = make_session(host)
    drive(session, "execute")
    server = build_server(AuthoringTools(), plan=PlanTools(session))

    _assert_invalid_continue_errors(server)

    with session.lock, handoff.outside("clew.plugin.gap_filler"):
        issue = asyncio.run(_tool_error(server, "show_plan", {}))
        assert "planning_busy" == issue["code"]

    result = asyncio.run(server.call_tool("show_plan", {}))
    assert isinstance(result, CallToolResult) and not result.is_error
    assert 1 == host.calls.count("execute")
