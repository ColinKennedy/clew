"""Check the public host boundary, from authored target through a late receipt."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present, record, records

if TYPE_CHECKING:
    from fakes import FakeDriver


import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from clew import (
    AuthoringTools,
    DriverError,
    Fact,
    ObservedState,
    PlanTools,
    PlanTracker,
    Scenario,
    Step,
    StepReceipt,
    Target,
    ToolFailure,
)
from clew.loader import parse_scenario
from clew.planning import Plan, PlannedStep, Planner, StepKind, StepRole
from clew.session import Session
from clew.vocabulary import default_vocabulary
from fakes import FakeDriver


class Host:
    """Driver that can fail at chosen points and report a step receipt."""

    def __init__(self) -> None:
        """Start with no calls, receipt or fault."""
        self.calls: list[Step] = []
        self.receipt: StepReceipt | None = None
        self.fault: str | None = None

    def observe(self) -> ObservedState:
        """Report the screen, failing once if a read fault is set."""
        if self.fault == "before" or (self.fault == "after" and self.calls):
            self.fault = None

            raise DriverError("private diagnostic")

        return ObservedState(visible=frozenset({"render", "monitor"}))

    def execute(self, step: Step) -> None:
        """Record the step, failing once if an execute fault is set."""
        self.calls.append(step)

        if self.fault == "during":
            self.fault = None

            raise DriverError("private diagnostic")

    def lookup_result(self, attempt_id: str, step: Step, bindings: object) -> StepReceipt | None:
        """Return the preset receipt."""
        return self.receipt


def tools_for(
    driver: Host | FakeDriver,
    steps: tuple[Step, ...] | tuple[Step] | tuple[Step, Step] | None = None,
) -> PlanTools:
    """Build tools with a plan over ``steps`` (default one submit step)."""
    steps = steps or (
        Step(
            "submit",
            action="send",
            action_target=Target("render", "send", "app.Render"),
            repeatable=False,
        ),
    )
    scenario = Scenario("submit", steps)
    plan = Plan(
        ("send",),
        tuple(PlannedStep(StepKind.GUIDED, StepRole.MATCH, "send", (0,), "demo", s) for s in steps),
        1.0,
    )
    planner = Mock(
        spec=Planner,
        lib=SimpleNamespace(scenarios={"demo": scenario}),
        plan_request=lambda *a, **kw: plan,
    )
    tools = PlanTools(Session(planner, PlanTracker(driver), SimpleNamespace()), response_version=1)
    tools.configure_auto_run(0)

    return tools


def test_two_clients_cannot_approve_one_repeat_twice() -> None:
    """Allow only one client to approve a particular repeat."""
    driver = Host()
    tools = tools_for(driver)
    tools.propose_plan("send")
    assert "done" == tools.approve_plan()["status"]
    repeat = tools.continue_at_step(1)
    assert "confirm_repeat" == repeat["question_kind"]
    assert "app.Render" == records(repeat["issues"])[0]["target"]["source"]
    assert tools.show_plan()["question_id"] == repeat["question_id"]

    with pytest.raises(ToolFailure):
        tools.answer_plan(True)

    assert tools.recheck_plan()["question_id"] == repeat["question_id"]

    question_id = repeat["question_id"]
    assert isinstance(question_id, str)

    def answer(_: int) -> str:
        try:
            status = tools.answer_plan(True, question_id)["status"]
            assert isinstance(status, str)

            return status
        except ToolFailure:
            return "stale"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert ["done", "stale"] == sorted(pool.map(answer, range(2)))

    assert 2 == len(driver.calls)


@pytest.mark.parametrize("fault", ["before", "during", "after"])
def test_failures_survive_refresh_and_are_safe_to_read(fault: str) -> None:
    """Preserve failure evidence across refreshes without retrying the action."""
    driver = Host()
    tools = tools_for(driver)
    tools.propose_plan("send")
    driver.fault = fault
    result = tools.approve_plan()
    assert "private diagnostic" not in str(result)
    code = "observation_failed" if fault == "before" else "outcome_unknown"
    assert records(result["issues"])[0]["code"] == code
    assert result["issues"] == tools.plan_status()["issues"] == tools.show_plan()["issues"]
    tools.recheck_plan()
    assert len(driver.calls) == int(fault != "before")


def _generated_steps() -> tuple[Step, ...]:
    vocabulary = default_vocabulary()
    vocabulary.define('job "{job}" is created', "created(job={job})", outputs=("job",))

    return parse_scenario(
        """# __version__: 1.1.0
Feature: Queue
  Scenario Outline: Send
    # step: submit
    # repeatable: false
    When send "<shot>"
    Then job "<job>" is created
    # step: view
    Then the user looks at job "<job>"
    Examples:
      | shot   |
      | sample |
""",
        """__version__: "1.1.0"
widgets:
  render: qml:src/Render.qml#render
start: [render, monitor]
steps:
  submit: {action: "render/send[<shot>]"}
  view: {explanation: "monitor/row[<job>]"}
""",
        vocabulary=vocabulary,
    ).steps


def _approve_until_unverified(driver: Host) -> PlanTools:
    """Propose and approve a generated-ID plan, stopping at its unverified result."""
    tools = tools_for(driver, _generated_steps())
    proposal = tools.propose_plan("send", {"shot": "sh0030"})
    assert proposal["unbound"] == {} and proposal["gaps"] == []

    with pytest.raises(ToolFailure):
        tools.set_slots([("job", "42")])

    error = tools.approve_plan()
    # wanna-split: ignore[WS204]  # this is the assertion helper
    assert "result_unverified" == records(error["issues"])[0]["code"]
    assert {
        "widget": "render",
        "element": "send[sh0030]",
        "source": "qml:src/Render.qml#render",
    } == records(error["issues"])[0]["target"]
    assert 1 == len(driver.calls)

    return tools


def test_generated_id_is_verified_then_bound_without_redispatch() -> None:
    """Bind a verified generated ID without submitting the operation again."""
    driver = Host()
    tools = _approve_until_unverified(driver)
    receipt = StepReceipt(
        present(driver.calls[0].attempt_id),
        {"shot": "sh0030"},
        frozenset({Fact.of("created", job="42")}),
        {"job": "42"},
    )

    for bad in (
        replace(receipt, attempt_id="other"),
        replace(receipt, inputs={}),
        replace(receipt, inputs={"shot": "wrong"}),
        replace(receipt, outputs={"job": "43"}),
        replace(receipt, facts=frozenset()),
        replace(receipt, outputs={}),
    ):
        driver.receipt = bad
        assert tools.recheck_plan()["issues"]

    question = tools.plan_status()["question_id"]
    assert isinstance(question, str)
    driver.receipt = receipt
    result = tools.recheck_plan()
    assert result["issues"] == [] and record(result["bindings"])["job"] == "42"
    assert "result_reused" == records(result["events"])[0]["reason"]
    assert 1 == len(driver.calls)

    with pytest.raises(ToolFailure):
        tools.answer_plan(True, question)

    assert "monitor/row[42]" == records(tools.show_plan()["steps"])[1]["look_target"]
    tools.advance_plan()
    tools.continue_at_step(1)
    assert 1 == sum(s.id == "submit" for s in driver.calls)


def test_mcp_repeat_roundtrip() -> None:
    """Carry the protected repeat decision through an MCP exchange."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from clew.mcp_server import build_server

    driver = Host()
    tools = tools_for(driver)
    tools.propose_plan("send")
    tools.approve_plan()
    server = build_server(AuthoringTools(), plan=tools)

    async def exercise() -> None:
        result = await server.call_tool("continue_at_step", {"step": 1})
        assert "confirm_repeat" in str(result)
        decision = await server.call_tool("recheck_plan", {})
        question = tools.show_plan()["question_id"]
        assert isinstance(question, str) and question in str(decision)
        await server.call_tool("answer_plan", {"question_id": question, "yes": False})

    asyncio.run(exercise())
    assert 1 == len(driver.calls)


def test_manual_submission_waits_for_the_right_receipt_without_a_second_click() -> None:
    """Wait for the matching manual submission receipt without clicking again."""
    driver = Host()
    submit, inspect = _generated_steps()
    tools = tools_for(driver, (replace(submit, user_input=True), inspect))
    tools.propose_plan("send", {"shot": "sh0030"})
    result = tools.approve_plan(run_through=True)
    (issue,) = records(result["issues"])
    assert "waiting" == issue["code"]
    assert [issue] == tools.advance_plan()["issues"]
    assert not driver.calls
    driver.receipt = StepReceipt(
        issue["attempt_id"],
        {"shot": "sh0030"},
        frozenset({Fact.of("created", job="42")}),
        {"job": "42"},
    )
    assert "42" == record(tools.recheck_plan()["bindings"])["job"]
    assert not driver.calls
    tools.advance_plan()
    assert all(s.id != "submit" for s in driver.calls)


def test_manual_repeat_requires_a_new_result_transition_or_receipt() -> None:
    """Require fresh evidence before crediting a repeated manual action."""
    ready = Fact.of("saved", item="note")
    step = Step(
        "save",
        action="save note",
        results_in=frozenset({ready}),
        repeatable=False,
        user_input=True,
    )
    driver = FakeDriver()
    tools = tools_for(driver, (step,))
    tools.propose_plan("save")
    first = tools.approve_plan(run_through=True)
    assert "waiting" == records(first["issues"])[0]["code"]
    driver.user(add=[ready])
    assert "done" == tools.recheck_plan()["status"]
    warning = tools.continue_at_step(1)
    assert "confirm_repeat" == warning["question_kind"]
    question = warning["question_id"]
    assert isinstance(question, str)
    tools.answer_plan(True, question)
    assert "waiting" == records(tools.recheck_plan()["issues"])[0]["code"]
    assert not driver.executed
