"""Versioned plan responses distinguish the command from the current state."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from clew import AuthoringTools, PlanTools, load_library
from clew.authoring import ToolFailure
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
def tools():
    library = load_library(SCENARIOS)
    session = make_session(library, SearchIndex.build(library))
    return PlanTools(session)


def check_reads(tools, result):
    assert set(result) == KEYS
    assert json.loads(json.dumps(result)) == result
    for issue in result["issues"]:
        assert set(issue) == {"code", "next", "guidance", "details"}
    read = {**result, "outcome": "read", "events": [], "result": {}}
    assert tools.show_plan() == read
    status = tools.plan_status()
    assert {**status, "plan": read["plan"]} == read
    if read["plan"] is None:
        assert status["plan"] is None
        return
    summary = status["plan"]
    assert "steps" not in summary
    assert summary["step_count"] == len(read["plan"]["steps"])
    for key in ("question", "status", "coverage", "revision", "phase", "denied_plan"):
        assert summary[key] == read["plan"][key]
    number = summary["current_step"]
    assert summary["step"] == (read["plan"]["steps"][number - 1] if number else None)


def test_status_size_and_notifications_do_not_grow_with_completed_steps(monkeypatch):
    """Keep polling and notifications bounded as completed steps accumulate."""
    host = Host()
    steps = tuple(Step(str(i), action="Open panel") for i in range(50))
    updates = []
    tools = PlanTools(tools_for(host, steps).session, on_status=updates.append)
    tools.configure_auto_run(0)
    tools.propose_plan("send")
    tools.approve_plan()
    full = tools.show_plan()
    assert len(full["plan"]["steps"]) == len(host.calls) == 50
    assert [u["plan"]["phase"] for u in updates] == ["proposal", "running"]
    assert updates[-1]["plan"]["status"] == "done"
    assert updates[-1]["plan"]["step_count"] == 50
    assert updates[-1]["plan"]["step"] is None
    assert len(json.dumps(updates[-1])) < len(json.dumps(full)) / 10

    def unexpected(*args):
        pytest.fail("status formatted a completed step")

    monkeypatch.setattr("clew.plan_tools._step_json", unexpected)
    for _ in range(10):
        assert tools.plan_status() == updates[-1]
        tools.external_update()
    assert len(updates) == 2


def test_listener_failure_never_invites_a_second_dispatch(caplog):
    """Prevent notification failures from prompting a second dispatch."""
    host = Host()
    original = tools_for(host)
    original.propose_plan("send")

    def broken(status):
        raise RuntimeError("private message")

    tools = PlanTools(original.session, on_status=broken)
    assert tools.approve_plan()["plan"]["status"] == "done"
    assert len(host.calls) == 1
    assert "status listener failed" in caplog.text and "private message" not in caplog.text
    with pytest.raises(ValueError, match="on_status"):
        PlanTools(original.session, response_version=1, on_status=broken)


def test_mcp_status_listener_can_read_but_cannot_approve_for_the_user():
    """Allow status observers to read progress without granting approval."""
    pytest.importorskip("mcp")
    from clew.handoff import PlanningBusy
    from clew.mcp_server import MCPServer, register_planning

    host = Host()
    received = []
    refused = []

    def notify(status):
        received.append((status, tools.plan_status()))
        try:
            tools.approve_plan()
        except PlanningBusy as error:
            refused.append(error.issues[0]["code"])

    tools = PlanTools(tools_for(host).session, on_status=notify)
    tools.configure_auto_run(0)
    server = MCPServer(name="updates")
    register_planning(server, tools)

    async def exercise():
        await server.call_tool("propose_plan", {"request": "send"})
        await server.call_tool("show_plan", {})
        await server.call_tool("plan_status", {})

    asyncio.run(exercise())
    assert received == [(tools.plan_status(), tools.plan_status())]
    assert refused == ["planning_busy"]
    assert not host.calls


def test_default_and_version_validation(tools):
    """Default to response version two and reject unsupported version selectors."""
    assert tools.response_version == 2
    assert PlanTools(tools.session, response_version=1).show_plan()["phase"] == "none"
    for version in (True, 0, 3, "2"):
        with pytest.raises(ValueError):
            PlanTools(tools.session, response_version=version)
    assert tools.call("show_plan") == {
        "outcome": "read", "plan": None, "issues": [], "events": [], "result": {},
    }


def test_revision_numbers_and_mixed_coverage(tools):
    """Report revision identity and partial coverage consistently."""
    original = tools.propose_plan(REQUEST)
    check_reads(tools, original)
    plan = tools.session.proposal.plan
    numbers = [i for i, step in enumerate(plan.steps, 1) if 2 in step.intent_indices]
    refused = tools.revise_plan(numbers, "Open the task list instead of playing the version.")
    assert refused["outcome"] == "rejected"
    assert refused["plan"] == original["plan"]
    assert refused["issues"][0]["details"]["rejected_steps"] == numbers
    check_reads(tools, refused)
    replacement = "synchronize the quantum toaster"
    changed = tools.revise_plan(numbers, replacement, [*INTENTS[:2], replacement])
    assert changed["outcome"] == "applied"
    assert changed["plan"]["coverage"] == "partial"
    assert changed["plan"]["revision"] == 1
    assert [item["code"] for item in changed["issues"]] == ["partial_coverage"]
    check_reads(tools, changed)
    running = tools.approve_plan()
    assert running["plan"]["revision"] == 1
    assert running["plan"]["steps"][0]["text"]
    check_reads(tools, running)


def test_cancellation_is_a_decision_and_auto_start_is_an_event():
    """Separate a cancellation decision from automatic execution events."""
    original, driver = host_for(BY_ID["mixer-01"])
    tools = PlanTools(original.session, response_version=2)
    tools.configure_auto_run(0)
    tools.propose_plan("Mute the channel")
    cancelled = tools.propose_plan("Actually, never mind.")
    assert cancelled == {
        "outcome": "cancelled", "plan": None, "issues": [], "events": [], "result": {},
    }
    assert not driver.actions
    check_reads(tools, cancelled)
    tools.configure_auto_run(5)
    started = tools.propose_plan("Mute the channel")
    assert started["events"][0]["kind"] == "auto_started"
    check_reads(tools, started)


def test_denied_revision_is_isolated(tools):
    """Keep changes to a denied plan isolated from other revisions."""
    tools.propose_plan(REQUEST)
    tools.approve_plan()
    denied = tools.deny_plan()
    number = denied["result"]["denied_plan"]
    assert denied["plan"]["phase"] == "denied"
    assert denied["outcome"] == "denied" and not denied["issues"]
    check_reads(tools, denied)
    tools.propose_plan("another request")
    current = tools.show_plan()
    tools.session.planner.itemizer = SimpleNamespace(itemize=lambda text: [text])
    rejected = tools.revise_plan([3], "Synchronize the quantum toaster.", denied_plan=number)
    assert rejected["outcome"] == "rejected"
    assert rejected["plan"] == denied["plan"]
    assert tools.show_plan() == current


def test_same_snapshot_keys_across_lifecycle_and_archive_restore(tools):
    """Preserve the snapshot structure throughout review and archive recovery."""
    proposal = tools.propose_plan(REQUEST)
    expected = set(proposal["plan"])
    assert not {"cancelled", "auto_started", "revision_status", "covered"} & expected
    bound = tools.set_slots({"shot": "sh1"})
    check_reads(tools, bound)
    approved = tools.approve_plan()
    denied = tools.deny_plan()
    number = denied["result"]["denied_plan"]
    restored = tools.reapprove_plan(number)
    assert restored["result"] == {"reapproved_plan": number}
    for reply in (bound, approved, denied, restored):
        assert set(reply["plan"]) == expected
    check_reads(tools, restored)


def test_restore_view_has_a_result_without_dispatch():
    """Return a view restoration result without executing another step."""
    original, _, ran, _ = setup_plan(Views(), stepwise=False)
    tools = PlanTools(original.session, response_version=2)
    tools.propose_plan("chain")
    tools.approve_plan()
    actions = list(ran)
    result = tools.call("restore_plan_view", {"step": 2})
    assert result["result"] == {"restored": 2}
    assert ran == actions
    check_reads(tools, result)


def test_no_match_is_distinct_from_cancellation(tools):
    """Distinguish an unsupported request from an explicit cancellation."""
    tools.session.planner.itemizer = SimpleNamespace(itemize=lambda text: [text])
    proposal = tools.propose_plan("synchronize the quantum toaster")
    assert proposal["plan"]["coverage"] == "none"
    assert proposal["issues"][0]["code"] == "no_match"
    assert tools.discard_plan()["outcome"] == "discarded"
    assert tools.show_plan()["plan"] is None


@pytest.mark.parametrize("version", [1, 2])
def test_repeat_tooltip_reaches_host(version):
    """Expose the authored repeat tooltip in the host response."""
    step = Step(
        "submit", action="send", repeatable=False, repeat_message="Already sent.",
        repeat_confirm="Send again", repeat_confirm_tip="Send a second copy.",
    )
    tools = PlanTools(tools_for(Host(), (step,)).session, response_version=version)
    tools.propose_plan("send")
    tools.approve_plan()
    result = tools.continue_at_step(1)
    question = result if version == 1 else result["plan"]["question"]
    assert question["confirm_tip"] == "Send a second copy."


def test_repeat_question_and_rechecks_never_replay():
    """Read and recheck a repeat question without replaying its action."""
    host = Host()
    updates = []
    tools = PlanTools(tools_for(host).session, on_status=updates.append)
    tools.propose_plan("send")
    check_reads(tools, tools.approve_plan())
    repeat = tools.continue_at_step(1)
    check_reads(tools, repeat)
    question = repeat["plan"]["question"]
    assert question["kind"] == "confirm_repeat"
    assert updates[-1]["plan"]["question"] == question
    count = len(updates)
    assert repeat["issues"][0]["details"]["target"]["source"] == "app.Render"
    assert tools.recheck_plan()["outcome"] == "unchanged"
    assert len(updates) == count
    assert tools.answer_plan(False, question["id"])["plan"]["status"] == "paused"
    assert len(host.calls) == 1


def test_unknown_write_survives_reads():
    """Keep an uncertain write unresolved across status reads."""
    host = Host()
    updates = []
    tools = PlanTools(tools_for(host).session, on_status=updates.append)
    tools.propose_plan("send")
    host.fault = "during"
    failed = tools.approve_plan()
    assert failed["outcome"] == "failed"
    assert failed["issues"][0]["code"] == "outcome_unknown"
    assert updates[-1]["issues"] == failed["issues"]
    check_reads(tools, failed)
    assert len(host.calls) == 1


def test_invalid_python_call_preserves_snapshot(tools):
    """Retain the current snapshot when Python arguments are invalid."""
    tools.propose_plan(REQUEST)
    before = tools.show_plan()
    for action in (lambda: tools.call("continue_at_step", {}), lambda: tools.continue_at_step(0)):
        with pytest.raises(ToolFailure) as caught:
            action()
        response = caught.value.response
        assert set(response) == KEYS and response["outcome"] == "rejected"
        assert response["issues"][0]["code"] == "invalid_input"
        assert tools.show_plan() == before


def test_busy_error_has_no_snapshot_and_does_not_replace_the_outer_call():
    """Prevent a nested busy response from replacing the active call."""
    host = PluginHost("fill")
    session = plugin_session(host)
    tools = PlanTools(session, response_version=2)
    blocked = []

    def recurse():
        with pytest.raises(ToolFailure) as caught:
            tools.call("propose_plan", {"request": "open the shot"})
        blocked.append(caught.value.response)

    host.during = recurse
    drive(session, "fill")
    refusal, = blocked
    assert set(refusal) == KEYS and refusal["plan"] is None
    assert refusal["issues"][0]["details"]["operation"] == "gap_filler"
    assert tools.show_plan()["outcome"] == "read"


def test_mcp_uses_same_contract_for_reads_and_errors(tools):
    """Use the same response structure for MCP reads and failures."""
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError

    from clew.mcp_server import build_server

    server = build_server(AuthoringTools(), plan=tools)
    assert "response v2" in server.instructions

    async def exercise():
        tools.propose_plan(REQUEST)
        result = await server.call_tool("show_plan", {})
        assert result.structured_content == tools.show_plan()
        status = await server.call_tool("plan_status", {})
        assert status.structured_content == tools.plan_status()
        assert "steps" not in status.structured_content["plan"]
        for args in ({"step": 0}, {"step": "private-content"}):
            with pytest.raises(ToolError) as caught:
                await server.call_tool("continue_at_step", args)
            assert "private-content" not in str(caught.value)
            reply = json.loads(str(caught.value))
            assert set(reply) == KEYS and reply["outcome"] == "rejected"
            assert reply["issues"][0]["code"] == "invalid_input"

    asyncio.run(exercise())
