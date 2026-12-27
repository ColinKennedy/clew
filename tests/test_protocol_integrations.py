"""Offline protocol contracts using the SDK's real client and local app."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest

from checks import present, record
from clew import AuthoringTools, PlanTools, SearchIndex, load_library
from clew.authoring import ToolFailure
from clew.forms import PlanForms
from clew.refinement import Refinement
from test_plan_review import SCENARIOS, make_session
from test_refinement import make_study
from test_session_hooks import Chats

pytest.importorskip("mcp")
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
from mcp.server import MCPServer
from mcp.types import ElicitResult

from clew.mcp_driver import mapped_session
from clew.mcp_server import build_server, register_book, register_planning

DEMO = Path(__file__).parents[1] / "examples" / "mapped"
REQUEST = "open shot in the shot list"


def copy_demo(path: Path) -> None:
    shutil.copytree(
        DEMO,
        path,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("selected.txt", "pinned", "__pycache__"),
    )


def proposal_forms() -> PlanForms:
    library = load_library(SCENARIOS)
    tools = PlanTools(make_session(library, SearchIndex.build(library)))
    tools.configure_auto_run(0)
    tools.propose_plan("open shot sh0040, then play it")
    return PlanForms(tools, lambda field: ["sh0040"] if field == "shot" else None)


def test_discovery_and_form_round_trip(tmp_path: Path) -> None:
    """Check negotiated forms, actual replies and durable command discovery."""
    forms = proposal_forms()
    server: MCPServer[None] = MCPServer("plans")
    register_planning(server, forms.tools, forms=forms)
    register_book(server, Chats(tmp_path / "plans.db").book("parent"))
    calls = []

    async def accept(context: object, params: object) -> ElicitResult:
        calls.append(params)
        return ElicitResult(action="accept", content={"value": "sh0040"})

    async def exercise() -> None:
        async with Client(server) as plain:
            reply = await plain.call_tool("ask_plan_input", {"field": "shot"})
            assert not reply.is_error and not calls
            assert "shot" in present(forms.tools.session.proposal).unbound
        async with Client(server, elicitation_callback=accept) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert all(t.annotations for t in tools.values())
            assert present(tools["show_plan"].annotations).read_only_hint
            assert not present(tools["plan_command"].annotations).read_only_hint
            check = Draft202012Validator(tools["plan_command"].input_schema)
            command = {"plan_id": "p", "revision": 0, "action": "answer_plan"}
            assert not check.is_valid(command)
            assert check.is_valid({**command, "arguments": {"yes": True}})
            assert not check.is_valid({**command, "action": "propose_plan"})
            for name in ("plan_status", "show_plan"):
                schema = present(tools[name].output_schema)
                validator = Draft202012Validator(schema)
                data = (await client.call_tool(name, {})).structured_content
                validator.validate(data)
                assert not validator.is_valid({})
                assert not validator.is_valid({**data, "plan": {"question": {"id": 3}}})
            result = await client.call_tool("ask_plan_input", {"field": "shot"})
            assert not result.is_error, result
            assert len(calls) == 1
            assert present(forms.tools.session.proposal).bindings["shot"] == "sh0040"
            assert forms.tools.session.state is None

    asyncio.run(exercise())


def test_forms_consume_once_and_check_choices() -> None:
    """A concurrent presenter or stale answer cannot replace the selected shot."""
    forms = proposal_forms()
    pending = forms.begin("shot", "acp")
    with pytest.raises(ToolFailure):
        forms.begin("shot", "mcp")
    with pytest.raises(ToolFailure):
        forms.finish("shot", "mcp", pending.token, {"value": "sh0040"})
    forms.choices = lambda _: ["sh0050"]
    with pytest.raises(ToolFailure):
        forms.finish("shot", "acp", pending.token, {"value": "sh0040"})
    with pytest.raises(ToolFailure):
        forms.finish("shot", "acp", pending.token, {"value": "sh0050"})
    assert "shot" in present(forms.tools.session.proposal).unbound


def test_mapped_stdio(tmp_path: Path) -> None:
    """A real client starts a planning server and a separate local shot app."""
    copy_demo(tmp_path)
    selected = tmp_path / "selected.txt"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "clew.mcp_server", "--driver", str(tmp_path / "driver.yaml")],
    )

    async def exercise() -> None:
        async with Client(params) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert "advance_plan" in names and "save_scenario" not in names
            proposal = await client.call_tool(
                "propose_plan", {"request": REQUEST, "bindings": {"shot": "sh0040"}}
            )
            assert not proposal.is_error and not selected.exists(), proposal
            reply = await client.call_tool("approve_plan", {"run_through": True})
            assert not reply.is_error, reply
            assert record(reply.structured_content["plan"])["status"] == "done"
            assert selected.read_text() == "sh0040"

    asyncio.run(exercise())


def test_mapped_driver_rechecks_live_state(tmp_path: Path) -> None:
    """External selection skips execution and pins prevent a different selection."""
    copy_demo(tmp_path)
    with mapped_session(tmp_path / "driver.yaml") as tools:
        selected = tmp_path / "selected.txt"
        tools.propose_plan(REQUEST, {"shot": "sh0040"})
        selected.write_text("sh0040")
        stamp = selected.stat().st_mtime_ns
        assert record(tools.approve_plan(True)["plan"])["status"] == "done"
        assert selected.stat().st_mtime_ns == stamp
        tools.propose_plan(REQUEST, {"shot": "sh0050"})
        (tmp_path / "pinned").touch()
        tools.approve_plan(True)
        assert selected.read_text() == "sh0040"


def test_refinement_request_progress(tmp_path: Path) -> None:
    """Baseline progress reaches only the requesting client before an early stop."""
    _, _, path = make_study(tmp_path)
    settings = json.loads(path.read_text())
    settings["agent"] = [sys.executable, "-c", "import json;print(json.dumps(dict(edits=dict())))"]
    path.write_text(json.dumps(settings))
    server = build_server(AuthoringTools(), refinement=Refinement.from_config(path))
    events: list[float] = []

    async def report(progress: float, total: float | None, message: str | None) -> None:
        events.append(progress)

    async def exercise() -> None:
        async with Client(server) as client:
            reply = await client.call_tool(
                "run_refinement", {"iterations": 3}, progress_callback=report
            )
            assert not reply.is_error, reply
            assert events == [1]

    asyncio.run(exercise())


def test_discovery_preserves_default_inventory() -> None:
    """All default tool hints are available without enabling forms."""
    from test_recovery_contract import Host, tools_for

    async def exercise() -> None:
        async with Client(build_server(AuthoringTools(), plan=tools_for(Host()))) as client:
            tools = (await client.list_tools()).tools
            assert len(tools) == 31
            assert all(tool.annotations is not None for tool in tools)
            assert "ask_plan_input" not in {tool.name for tool in tools}

    asyncio.run(exercise())


def test_mapped_app_cannot_confirm_its_own_write(tmp_path: Path) -> None:
    """An accepted write with the wrong selection cannot satisfy the result."""
    copy_demo(tmp_path)
    app = tmp_path / "browser.py"
    app.write_text(
        app.read_text().replace("selected.write_text(shot_id)", 'selected.write_text("sh0050")')
    )
    with mapped_session(tmp_path / "driver.yaml") as tools:
        tools.propose_plan(REQUEST, {"shot": "sh0040"})
        result = tools.approve_plan(True)
        assert (tmp_path / "selected.txt").read_text() == "sh0050"
        assert record(result["plan"])["status"] != "done"


def test_mapping_refuses_incomplete_state_and_actions(tmp_path: Path) -> None:
    """Reject a missing read field and unsupported actions before dispatch."""
    from clew import DriverError

    copy_demo(tmp_path)
    path = tmp_path / "driver.yaml"
    original = path.read_text()
    for old, new, error in (
        ("shot_list/row", "shot_list/other", "no matching action"),
        ("selection: {shot: selectedShot}", "selection: {}", "pick-shot.*selected.*shot"),
        ("pins: pins", "pins: missing", "Missing observation"),
        ("key: shot_id", "key: unknown", "invalid arguments"),
    ):
        path.write_text(original.replace(old, new))
        with pytest.raises(DriverError, match=error), mapped_session(path):
            pytest.fail("Invalid mapping")
    assert not (tmp_path / "selected.txt").exists()


def test_form_rejects_old_proposal_and_expired_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replacing a card or exceeding the timeout invalidates the outstanding input."""
    forms = proposal_forms()
    first = forms.begin("shot", "mcp")
    forms.tools.propose_plan("open shot sh0040, then play it")
    with pytest.raises(ToolFailure):
        forms.finish("shot", "mcp", first.token, {"value": "sh0040"})
    second = forms.begin("shot", "mcp")
    monkeypatch.setattr("clew.forms.monotonic", lambda: second.expires)
    with pytest.raises(ToolFailure):
        forms.finish("shot", "mcp", second.token, {"value": "sh0040"})
    assert "shot" in present(forms.tools.session.proposal).unbound


def test_form_uses_book_version_and_operation() -> None:
    """Only one answer commits against the card's version, even after a lost reply."""
    from clew.workflows import PlanBook

    library = load_library(SCENARIOS)

    def create(slot: str) -> PlanTools:
        tools = PlanTools(make_session(library, SearchIndex.build(library)))
        tools.configure_auto_run(0)
        return tools

    book = PlanBook(create)
    plan = record(book.propose("open shot sh0040, then play it")["plan"])
    pid = str(plan["id"])
    tools = book.open(pid)
    forms = PlanForms(tools, lambda _: ["sh0040"], book=book)
    pending = forms.begin("shot", "mcp")
    forms.finish("shot", "mcp", pending.token, {"value": "sh0040"})
    latest = book.versions()[pid]
    assert latest != pending.request.version
    retry = book.command(
        pid,
        0,
        "set_slots",
        {"values": {"shot": "sh0040"}},
        pending.request.version,
        pending.operation,
    )
    assert retry["outcome"] == "read" and book.versions()[pid] == latest
    assert tools.session.state is None


def test_driver_lost_reply_and_isolated_workspaces(tmp_path: Path) -> None:
    """A timeout after selection never dispatches again, including across restarts."""
    from clew import DriverError

    other = tmp_path / "other"
    copy_demo(other)
    copy_demo(tmp_path)
    app = tmp_path / "browser.py"
    app.write_text(
        app.read_text().replace(
            "selected.write_text(shot_id)",
            """
    import time
    with Path('calls.txt').open('a') as log:
        log.write(shot_id)
    selected.write_text(shot_id)
    time.sleep(3)
    """,
        )
    )
    path = tmp_path / "driver.yaml"
    path.write_text(path.read_text() + "\ntimeout: 1\n")
    step = load_library(tmp_path / "scenarios")["open_shot"].steps[0]
    from dataclasses import replace

    from clew import Fact, Target

    bound = replace(
        step,
        action_target=Target.parse("shot_list/row[sh0040]"),
        results_in=frozenset({Fact.of("selected", shot="sh0040")}),
    )
    with mapped_session(path) as tools, pytest.raises(DriverError, match="check the live"):
        tools.session.tracker.driver.execute(bound)
    with mapped_session(path) as resumed, mapped_session(other / "driver.yaml") as separate:
        resumed.propose_plan(REQUEST, {"shot": "sh0040"})
        assert record(resumed.approve_plan(True)["plan"])["status"] == "done"
        separate.propose_plan(REQUEST, {"shot": "sh0050"})
        separate.approve_plan(True)
        assert (other / "selected.txt").read_text() == "sh0050"
        assert (tmp_path / "selected.txt").read_text() == "sh0040"
        assert (tmp_path / "calls.txt").read_text() == "sh0040"


def test_direct_and_mapped_driver_agree(tmp_path: Path) -> None:
    """Compare the observed result and reject a lock added after the final read."""
    from dataclasses import replace

    from clew import Fact, ObservedState, Target
    from clew.model import Step
    from clew.plugins import DriverError
    from fakes import FakeDriver

    copy_demo(tmp_path)
    app = tmp_path / "browser.py"
    app.write_text(
        app.read_text().replace(
            "if pins.exists() or", 'if Path("race").exists(): pins.touch()\n    if pins.exists() or'
        )
    )
    step: Step = load_library(tmp_path / "scenarios")["open_shot"].steps[0]
    bound = replace(
        step,
        action_target=Target.parse("shot_list/row[sh0040]"),
        results_in=frozenset({Fact.of("selected", shot="sh0040")}),
    )
    direct = FakeDriver(ObservedState(visible=frozenset({"shot_list"})))
    direct.execute(bound)
    with mapped_session(tmp_path / "driver.yaml") as tools:
        driver = tools.session.tracker.driver
        driver.execute(bound)
        assert driver.observe().facts == direct.observe().facts
        (tmp_path / "selected.txt").unlink()
        (tmp_path / "race").touch()
        with pytest.raises(DriverError):
            driver.execute(bound)
        assert not (tmp_path / "selected.txt").exists()


@pytest.mark.parametrize("version", [1, 2])
def test_reply_lifecycle_and_request_progress(version: int) -> None:
    """Keep flat and nested replies valid while isolating each progress stream."""
    forms = proposal_forms()
    tools = PlanTools(forms.tools.session, response_version=version)
    tools.configure_auto_run(0)
    server = build_server(AuthoringTools(), plan=tools)
    events: list[float] = []

    async def report(progress: float, total: float | None, message: str | None) -> None:
        events.append(progress)

    async def exercise() -> None:
        async with Client(server) as client, Client(server) as other:
            schemas = {
                t.name: present(t.output_schema)
                for t in (await client.list_tools()).tools
                if t.name
                in {"propose_plan", "show_plan", "approve_plan", "plan_status", "discard_plan"}
            }
            calls: list[tuple[str, dict[str, object]]] = [
                ("discard_plan", {}),
                ("show_plan", {}),
                (
                    "propose_plan",
                    {
                        "request": "open shot sh0040, then play it",
                        "bindings": {"shot": "sh0040", "project": "ORBIT"},
                    },
                ),
                ("approve_plan", {"run_through": True}),
                ("plan_status", {}),
                ("show_plan", {}),
            ]
            for name, arguments in calls:
                result = await client.call_tool(name, arguments, progress_callback=report)
                assert not result.is_error, result
                Draft202012Validator(schemas[name]).validate(result.structured_content)
            await other.call_tool("propose_plan", {"request": "open shot sh0040, then play it"})
            assert events == [0]

    asyncio.run(exercise())


def test_form_choice_keeps_host_verification() -> None:
    """Only a host-approved song choice resolves the pending step."""
    from clew.session import Turn
    from fakes import FakeDriver
    from test_delegation import REQUEST as song_request
    from test_delegation import SCREEN, Chooser, session_for

    driver = FakeDriver(SCREEN)
    session = session_for(driver, Chooser(driver, None))
    session.turn(Turn.NEW, song_request)
    session.answer(True)
    field = present(session.pending_choice)
    forms = PlanForms(PlanTools(session), lambda _: ["C"], allow_running=True)
    request = forms.begin(field, "mcp")
    forms.finish(field, "mcp", request.token, {"value": "C"})
    assert str(driver.executed[0].action_target) == "songs/row[C]"


def test_declined_form_and_concurrent_answers() -> None:
    """Cancellation leaves the slot open and competing replies bind it once."""
    from concurrent.futures import ThreadPoolExecutor

    forms = proposal_forms()
    first = forms.begin("shot", "acp")
    assert forms.finish("shot", "acp", first.token, None) == {"outcome": "cancelled"}
    pending = forms.begin("shot", "mcp")

    def submit() -> str:
        try:
            forms.finish("shot", "mcp", pending.token, {"value": "sh0040"})
        except ToolFailure:
            return "refused"
        return "bound"

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        assert sorted(f.result() for f in futures) == ["bound", "refused"]


def test_cancelled_request_does_not_publish_late_progress() -> None:
    """Stop progress when a call ends even if its evaluation worker finishes later."""
    from collections.abc import Callable
    from threading import Event
    from unittest.mock import Mock

    sent = Event()
    finish = Event()
    completed = Event()
    study = Mock(spec=Refinement)

    def evaluate(
        iterations: int, *, tag_prefix: str | None, progress: Callable[[int, str], None]
    ) -> dict[str, object]:
        progress(1, "Baseline")
        sent.set()
        finish.wait(10)
        progress(2, "Late result")
        completed.set()
        return {}

    study.run_loop.side_effect = evaluate
    server = build_server(AuthoringTools(), refinement=study)
    events: list[float] = []

    async def report(progress: float, total: float | None, message: str | None) -> None:
        events.append(progress)

    async def exercise() -> None:
        try:
            async with Client(server) as client:
                call = asyncio.create_task(
                    client.call_tool("run_refinement", {"iterations": 1}, progress_callback=report)
                )
                assert await asyncio.to_thread(sent.wait, 5)
                call.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await call
        finally:
            finish.set()
        assert await asyncio.to_thread(completed.wait, 5)
        assert events == [1]

    asyncio.run(exercise())
