"""Versioned plan responses distinguish the command from the current state."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast

import pytest

from checks import present, record, records
from clew import AuthoringTools, PlanTools, load_library
from clew.authoring import ToolFailure
from clew.handoff import PlanningBusy
from clew.index import SearchIndex
from clew.model import Step
from test_conversation_handoff import BY_ID, host_for
from test_plan_review import INTENTS, SCENARIOS, make_session
from test_plan_views import Views, setup_plan
from test_recovery_contract import Host, tools_for
from test_reentry import Host as PluginHost
from test_reentry import drive
from test_reentry import make_session as plugin_session

KEYS = {"outcome", "plan", "issues", "events", "result"}
REQUEST = "open a shot, show versions, then play"


@pytest.fixture
def tools() -> PlanTools:
    """Build planning tools over the test scenarios."""
    library = load_library(SCENARIOS)
    session = make_session(library, SearchIndex.build(library))

    return PlanTools(session)


def _assert_issue_shapes(result: dict[str, object]) -> None:
    """Require every reported issue to carry exactly the public keys."""
    for issue in records(result["issues"]):
        assert {"code", "next", "guidance", "details"} == set(issue)


def _assert_summary_matches(summary: dict[str, object], plan: dict[str, object]) -> None:
    """Require a status summary to agree with the full plan it shortens."""
    # wanna-split: ignore[WS204]  # already one named step
    assert "steps" not in summary
    steps = records(plan["steps"])
    assert summary["step_count"] == len(steps)

    for key in ("question", "status", "coverage", "revision", "phase", "denied_plan"):
        assert summary[key] == plan[key]

    number = cast("int | None", summary["current_step"])
    assert summary["step"] == (steps[number - 1] if number else None)


def _check_reads(tools: PlanTools, result: dict[str, object]) -> None:
    assert set(result) == KEYS
    assert json.loads(json.dumps(result)) == result

    _assert_issue_shapes(result)
    read = {**result, "outcome": "read", "events": [], "result": {}}
    assert tools.show_plan() == read
    status = tools.plan_status()
    assert {**status, "plan": read["plan"]} == read

    if read["plan"] is None:
        assert status["plan"] is None

        return

    _assert_summary_matches(record(status["plan"]), record(read["plan"]))


def test_status_size_and_notifications_do_not_grow_with_completed_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep polling and notifications bounded as completed steps accumulate."""
    host = Host()
    steps = tuple(Step(str(i), action="Open panel") for i in range(50))
    updates: list[dict[str, object]] = []
    tools = PlanTools(tools_for(host, steps).session, on_status=updates.append)
    tools.configure_auto_run(0)
    tools.propose_plan("send")
    tools.approve_plan()
    full = tools.show_plan()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert len(record(full["plan"])["steps"]) == len(host.calls) == 50
    assert ["proposal", "running"] == [record(u["plan"])["phase"] for u in updates]
    assert "done" == record(updates[-1]["plan"])["status"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert 50 == record(updates[-1]["plan"])["step_count"]
    assert record(updates[-1]["plan"])["step"] is None
    assert len(json.dumps(updates[-1])) < len(json.dumps(full)) / 10

    def unexpected(*args: object) -> None:
        pytest.fail("status formatted a completed step")

    monkeypatch.setattr("clew.plan_tools._step_json", unexpected)

    for _ in range(10):
        assert tools.plan_status() == updates[-1]
        tools.external_update()

    assert 2 == len(updates)


def test_listener_failure_never_invites_a_second_dispatch(caplog: pytest.LogCaptureFixture) -> None:
    """Prevent notification failures from prompting a second dispatch."""
    host = Host()
    original = tools_for(host)
    original.propose_plan("send")

    def broken(status: dict[str, object]) -> None:
        raise RuntimeError("private message")

    tools = PlanTools(original.session, on_status=broken)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "done" == record(tools.approve_plan()["plan"])["status"]
    assert 1 == len(host.calls)
    assert "status listener failed" in caplog.text and "private message" not in caplog.text

    with pytest.raises(ValueError, match="on_status"):
        PlanTools(original.session, response_version=1, on_status=broken)


def test_mcp_status_listener_can_read_but_cannot_approve_for_the_user() -> None:
    """Allow status observers to read progress without granting approval."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server.mcpserver import MCPServer

    from clew.mcp_server import register_planning

    host = Host()
    received: list[tuple[dict[str, object], dict[str, object]]] = []
    refused: list[object] = []
    tools: PlanTools

    def notify(status: dict[str, object]) -> None:
        received.append((status, tools.plan_status()))

        try:
            tools.approve_plan()
        except PlanningBusy as error:
            refused.append(error.issues[0]["code"])

    tools = PlanTools(tools_for(host).session, on_status=notify)
    tools.configure_auto_run(0)
    server = MCPServer(name="updates")
    register_planning(server, tools)

    async def exercise() -> None:
        await server.call_tool("propose_plan", {"request": "send"})
        await server.call_tool("show_plan", {})
        await server.call_tool("plan_status", {})

    asyncio.run(exercise())
    assert [(tools.plan_status(), tools.plan_status())] == received
    assert ["planning_busy"] == refused
    assert not host.calls


def test_default_and_version_validation(tools: PlanTools) -> None:
    """Default to response version two and reject unsupported version selectors."""
    assert 2 == tools.response_version
    assert "none" == PlanTools(tools.session, response_version=1).show_plan()["phase"]

    for version in (True, 0, 3, "2"):
        with pytest.raises(ValueError):
            PlanTools(tools.session, response_version=cast(int, version))

    assert {
        "outcome": "read",
        "plan": None,
        "issues": [],
        "events": [],
        "result": {},
    } == tools.call("show_plan")


def _refuse_vague_revision(tools: PlanTools, original: dict[str, object]) -> list[int]:
    """Reject the playback steps without new intents and return their numbers."""
    plan = present(tools.session.proposal).plan
    numbers = [i for i, step in enumerate(plan.steps, 1) if 2 in step.intent_indices]
    refused = tools.revise_plan(numbers, "Open the task list instead of playing the version.")
    # wanna-split: ignore[WS204]  # already one named step
    assert "rejected" == refused["outcome"]
    assert refused["plan"] == original["plan"]
    assert records(refused["issues"])[0]["details"]["rejected_steps"] == numbers
    _check_reads(tools, refused)

    return numbers


def test_revision_numbers_and_mixed_coverage(tools: PlanTools) -> None:
    """Report revision identity and partial coverage consistently."""
    original = tools.propose_plan(REQUEST)
    _check_reads(tools, original)
    # wanna-split: ignore[WS201]  # the revision under test
    numbers = _refuse_vague_revision(tools, original)
    replacement = "synchronize the quantum toaster"
    changed = tools.revise_plan(numbers, replacement, [*INTENTS[:2], replacement])
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "applied" == changed["outcome"]
    assert "partial" == record(changed["plan"])["coverage"]
    assert 1 == record(changed["plan"])["revision"]
    assert ["partial_coverage"] == [item["code"] for item in records(changed["issues"])]
    _check_reads(tools, changed)
    running = tools.approve_plan()
    assert 1 == record(running["plan"])["revision"]
    assert record(running["plan"])["steps"][0]["text"]
    _check_reads(tools, running)


def test_cancellation_is_a_decision_and_auto_start_is_an_event() -> None:
    """Separate a cancellation decision from automatic execution events."""
    original, driver = host_for(BY_ID["mixer-01"])
    tools = PlanTools(original.session, response_version=2)
    tools.configure_auto_run(0)
    tools.propose_plan("Mute the channel")
    cancelled = tools.propose_plan("Actually, never mind.")
    assert {
        "outcome": "cancelled",
        "plan": None,
        "issues": [],
        "events": [],
        "result": {},
    } == cancelled
    assert not driver.actions
    _check_reads(tools, cancelled)
    tools.configure_auto_run(5)
    started = tools.propose_plan("Mute the channel")
    assert "auto_started" == records(started["events"])[0]["kind"]
    _check_reads(tools, started)


def test_denied_revision_is_isolated(tools: PlanTools) -> None:
    """Keep changes to a denied plan isolated from other revisions."""
    tools.propose_plan(REQUEST)
    tools.approve_plan()
    denied = tools.deny_plan()
    number = record(denied["result"])["denied_plan"]
    assert "denied" == record(denied["plan"])["phase"]
    assert denied["outcome"] == "denied" and not denied["issues"]
    _check_reads(tools, denied)
    tools.propose_plan("another request")
    current = tools.show_plan()
    tools.session.planner.itemizer = SimpleNamespace(itemize=lambda text: [text])
    rejected = tools.revise_plan([3], "Synchronize the quantum toaster.", denied_plan=number)
    assert "rejected" == rejected["outcome"]
    assert rejected["plan"] == denied["plan"]
    assert tools.show_plan() == current


def test_same_snapshot_keys_across_lifecycle_and_archive_restore(tools: PlanTools) -> None:
    """Preserve the snapshot structure throughout review and archive recovery."""
    proposal = tools.propose_plan(REQUEST)
    expected = set(record(proposal["plan"]))
    assert not {"cancelled", "auto_started", "revision_status", "covered"} & expected
    bound = tools.set_slots([("shot", "sh1")])
    _check_reads(tools, bound)
    approved = tools.approve_plan()
    denied = tools.deny_plan()
    number = record(denied["result"])["denied_plan"]
    restored = tools.reapprove_plan(number)
    assert {"reapproved_plan": number} == restored["result"]

    for reply in (bound, approved, denied, restored):
        assert set(record(reply["plan"])) == expected

    _check_reads(tools, restored)


def test_restore_view_has_a_result_without_dispatch() -> None:
    """Return a view restoration result without executing another step."""
    original, _, ran, _ = setup_plan(Views(), stepwise=False)
    tools = PlanTools(original.session, response_version=2)
    tools.propose_plan("chain")
    tools.approve_plan()
    actions = list(ran)
    result = tools.call("restore_plan_view", {"step": 2})
    assert {"restored": 2} == result["result"]
    assert ran == actions
    _check_reads(tools, result)


def test_no_match_is_distinct_from_cancellation(tools: PlanTools) -> None:
    """Distinguish an unsupported request from an explicit cancellation."""
    tools.session.planner.itemizer = SimpleNamespace(itemize=lambda text: [text])
    proposal = tools.propose_plan("synchronize the quantum toaster")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "none" == record(proposal["plan"])["coverage"]
    assert "no_match" == records(proposal["issues"])[0]["code"]
    assert "discarded" == tools.discard_plan()["outcome"]
    assert tools.show_plan()["plan"] is None


def _repeat_question(version: int) -> dict[str, object]:
    """Run a one-shot step, ask to run it again and return the question."""
    # wanna-split: ignore[WS201]  # already one named step
    step = Step(
        "submit",
        action="send",
        repeatable=False,
        repeat_message="Already sent.",
        repeat_confirm="Send again",
        repeat_confirm_tip="Send a second copy.",
    )
    tools = PlanTools(tools_for(Host(), (step,)).session, response_version=version)
    tools.propose_plan("send")
    tools.approve_plan()
    result = tools.continue_at_step(1)
    question = result if version == 1 else record(result["plan"])["question"]

    return record(question)


@pytest.mark.parametrize("version", [1, 2])
def test_repeat_tooltip_reaches_host(version: int) -> None:
    """Expose the authored repeat tooltip in the host response."""
    question = _repeat_question(version)
    assert "Send a second copy." == question["confirm_tip"]


def test_repeat_question_and_rechecks_never_replay() -> None:
    """Read and recheck a repeat question without replaying its action."""
    host = Host()
    updates: list[dict[str, object]] = []
    tools = PlanTools(tools_for(host).session, on_status=updates.append)
    tools.propose_plan("send")
    _check_reads(tools, tools.approve_plan())
    repeat = tools.continue_at_step(1)
    _check_reads(tools, repeat)
    question = record(repeat["plan"])["question"]
    assert "confirm_repeat" == question["kind"]
    assert record(updates[-1]["plan"])["question"] == question
    count = len(updates)
    assert "app.Render" == records(repeat["issues"])[0]["details"]["target"]["source"]
    assert "unchanged" == tools.recheck_plan()["outcome"]
    assert len(updates) == count
    assert "paused" == record(tools.answer_plan(False, question["id"])["plan"])["status"]
    assert 1 == len(host.calls)


def test_unknown_write_survives_reads() -> None:
    """Keep an uncertain write unresolved across status reads."""
    host = Host()
    updates: list[dict[str, object]] = []
    tools = PlanTools(tools_for(host).session, on_status=updates.append)
    tools.propose_plan("send")
    host.fault = "during"
    failed = tools.approve_plan()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "failed" == failed["outcome"]
    assert "outcome_unknown" == records(failed["issues"])[0]["code"]
    assert updates[-1]["issues"] == failed["issues"]
    _check_reads(tools, failed)
    assert 1 == len(host.calls)


def test_invalid_python_call_preserves_snapshot(tools: PlanTools) -> None:
    """Retain the current snapshot when Python arguments are invalid."""
    tools.propose_plan(REQUEST)
    before = tools.show_plan()
    actions: tuple[Callable[[], object], ...] = (
        lambda: tools.call("continue_at_step", {}),
        lambda: tools.continue_at_step(0),
    )

    for action in actions:
        with pytest.raises(ToolFailure) as caught:
            action()

        response = present(caught.value.response)
        assert set(response) == KEYS and record(response)["outcome"] == "rejected"
        assert "invalid_input" == records(response["issues"])[0]["code"]
        assert tools.show_plan() == before


def test_busy_error_has_no_snapshot_and_does_not_replace_the_outer_call() -> None:
    """Prevent a nested busy response from replacing the active call."""
    host = PluginHost("fill")
    session = plugin_session(host)
    tools = PlanTools(session, response_version=2)
    blocked: list[dict[str, object]] = []

    def recurse() -> None:
        with pytest.raises(ToolFailure) as caught:
            tools.call("propose_plan", {"request": "open the shot"})

        blocked.append(present(caught.value.response))

    host.during = recurse
    drive(session, "fill")
    (refusal,) = blocked
    assert set(refusal) == KEYS and record(refusal)["plan"] is None
    assert "gap_filler" == records(refusal["issues"])[0]["details"]["operation"]
    assert "read" == tools.show_plan()["outcome"]


def test_mcp_uses_same_contract_for_reads_and_errors(tools: PlanTools) -> None:
    """Use the same response structure for MCP reads and failures."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server.mcpserver.exceptions import ToolError

    from clew.mcp_server import build_server

    server = build_server(AuthoringTools(), plan=tools)
    assert "response v2" in (server.instructions or "")

    async def exercise() -> None:
        tools.propose_plan(REQUEST)
        result = await server.call_tool("show_plan", {})
        assert hasattr(result, "structured_content")
        assert result.structured_content == tools.show_plan()
        status = await server.call_tool("plan_status", {})
        assert hasattr(status, "structured_content")
        assert status.structured_content == tools.plan_status()
        assert "steps" not in record(record(status.structured_content)["plan"])

        for args in ({"step": 0}, {"step": "private-content"}):
            with pytest.raises(ToolError) as caught:
                await server.call_tool("continue_at_step", args)

            assert "private-content" not in str(caught.value)
            reply = json.loads(str(caught.value))
            assert set(reply) == KEYS and reply["outcome"] == "rejected"
            assert "invalid_input" == reply["issues"][0]["code"]

    asyncio.run(exercise())
