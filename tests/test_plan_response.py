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
    assert tools.show_plan() == tools.plan_status() == read


def test_default_and_version_validation(tools):
    assert tools.response_version == 2
    assert PlanTools(tools.session, response_version=1).show_plan()["phase"] == "none"
    for version in (True, 0, 3, "2"):
        with pytest.raises(ValueError):
            PlanTools(tools.session, response_version=version)
    assert tools.call("show_plan") == {
        "outcome": "read", "plan": None, "issues": [], "events": [], "result": {},
    }


def test_revision_numbers_and_mixed_coverage(tools):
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
    tools.session.planner.itemizer = SimpleNamespace(itemize=lambda text: [text])
    proposal = tools.propose_plan("synchronize the quantum toaster")
    assert proposal["plan"]["coverage"] == "none"
    assert proposal["issues"][0]["code"] == "no_match"
    assert tools.discard_plan()["outcome"] == "discarded"
    assert tools.show_plan()["plan"] is None


@pytest.mark.parametrize("version", [1, 2])
def test_repeat_tooltip_reaches_host(version):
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
    host = Host()
    tools = PlanTools(tools_for(host).session, response_version=2)
    tools.propose_plan("send")
    check_reads(tools, tools.approve_plan())
    repeat = tools.continue_at_step(1)
    check_reads(tools, repeat)
    question = repeat["plan"]["question"]
    assert question["kind"] == "confirm_repeat"
    assert repeat["issues"][0]["details"]["target"]["source"] == "app.Render"
    assert tools.recheck_plan()["outcome"] == "unchanged"
    assert tools.answer_plan(False, question["id"])["plan"]["status"] == "paused"
    assert len(host.calls) == 1


def test_unknown_write_survives_reads():
    host = Host()
    tools = PlanTools(tools_for(host).session, response_version=2)
    tools.propose_plan("send")
    host.fault = "during"
    failed = tools.approve_plan()
    assert failed["outcome"] == "failed"
    assert failed["issues"][0]["code"] == "outcome_unknown"
    check_reads(tools, failed)
    assert len(host.calls) == 1


def test_invalid_python_call_preserves_snapshot(tools):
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
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError

    from clew.mcp_server import build_server

    server = build_server(AuthoringTools(), plan=tools)
    assert "response v2" in server.instructions

    async def exercise():
        tools.propose_plan(REQUEST)
        result = await server.call_tool("show_plan", {})
        assert result.structured_content == tools.show_plan()
        for args in ({"step": 0}, {"step": "private-content"}):
            with pytest.raises(ToolError) as caught:
                await server.call_tool("continue_at_step", args)
            assert "private-content" not in str(caught.value)
            reply = json.loads(str(caught.value))
            assert set(reply) == KEYS and reply["outcome"] == "rejected"
            assert reply["issues"][0]["code"] == "invalid_input"

    asyncio.run(exercise())
