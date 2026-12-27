"""Exercise ACP method boundaries without starting an external agent."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from threading import get_ident

import pytest

from clew.acp import ForkPending, wrap_fork, wrap_resume
from clew.workflows import SessionHooks
from test_session_hooks import Chats


@dataclass
class Response:
    session_id: str


@pytest.mark.parametrize("keyword", [False, True])
def test_acp_fork_returns_original_reply_after_publication(tmp_path: Path, keyword: bool) -> None:
    """Keep provider options and reply intact while waiting for child cards to be ready."""
    host = Chats(tmp_path / "fork.db")
    pid = host.propose()
    host.hooks.on_message("parent", "m", [pid])
    host.copied = [(pid, "m")]
    reply = Response("child")
    calls: list[tuple[str, str, str]] = []

    async def request(session_id: str, cwd: str, *, cursor_id: str) -> Response:
        calls.append((session_id, cwd, cursor_id))
        assert host.cards is None
        return reply

    async def run() -> None:
        fork = wrap_fork(request, host.hooks)
        if keyword:
            result = await fork(session_id="parent", cwd="/studio", cursor_id="c")
        else:
            result = await fork("parent", "/studio", cursor_id="c")
        assert result is reply

    asyncio.run(run())
    assert calls == [("parent", "/studio", "c")]
    assert host.cards and host.cards[pid] != pid and not host.driver.executed


def test_cancelled_provider_never_copies_plans(tmp_path: Path) -> None:
    """Propagate a provider cancellation before the host has a child chat."""
    host = Chats(tmp_path / "cancel.db")

    async def cancel(session_id: str) -> Response:
        raise asyncio.CancelledError

    async def run() -> None:
        await wrap_fork(cancel, host.hooks)("parent")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run())
    assert host.cards is None and not host.book("child").versions()


def test_acp_retry_does_not_request_a_second_chat(tmp_path: Path) -> None:
    """Recover just the plan mapping when the chat service already created a child."""
    host = Chats(tmp_path / "retry.db")
    pid = host.propose()
    host.hooks.on_message("parent", "m", [pid])
    host.copied = [(pid, "m")]
    calls: list[str] = []

    async def request(session_id: str) -> Response:
        calls.append(session_id)
        return Response("child")

    def offline(chat: str, mapping: Mapping[str, str]) -> None:
        raise ConnectionError

    async def run() -> None:
        await wrap_fork(request, SessionHooks(host.book, host.references, offline))("parent")

    with pytest.raises(ForkPending) as error:
        asyncio.run(run())
    assert isinstance(error.value.__cause__, ConnectionError)
    [created] = host.book("child").versions()
    assert host.hooks.on_fork(error.value.source, error.value.child) == {pid: created}
    assert calls == ["parent"]


def test_resume_draws_visible_cards_on_calling_thread(tmp_path: Path) -> None:
    """Read the visible plan after replay and keep UI callbacks on the event loop."""
    host = Chats(tmp_path / "resume.db")
    host.propose()
    pid = host.propose()
    thread = get_ident()
    visible: list[str] = []
    shown: list[object] = []
    opens = host.opens

    async def load(session_id: str, cwd: str) -> str:
        visible.append(pid)
        return "loaded"

    def draw(chat: str, cards: list[dict[str, object]]) -> None:
        assert get_ident() == thread and chat == "parent"
        shown.extend(card["id"] for card in cards)

    async def run() -> None:
        resume = wrap_resume(load, host.hooks, lambda _: visible, draw)
        assert await resume("parent", "/studio") == "loaded"

    asyncio.run(run())
    assert shown == [pid] and not host.driver.executed and host.opens == opens


def test_load_binds_sdk_cwd_first(tmp_path: Path) -> None:
    """Never use the workspace path to look up cards shared by two chats."""
    host = Chats(tmp_path / "load.db")
    seen: list[str] = []

    async def load(cwd: str, session_id: str) -> str:
        assert cwd == "/studio"
        seen.append(session_id)
        return session_id

    def visible(chat: str) -> list[str]:
        seen.append(chat)
        return []

    async def run() -> None:
        wrapped = wrap_resume(load, host.hooks, visible, lambda chat, cards: seen.append(chat))
        assert await wrapped("/studio", "parent") == "parent"
        assert await wrapped("/studio", session_id="child") == "child"
        assert await wrapped(cwd="/studio", session_id="parent") == "parent"
        with pytest.raises(ValueError):
            await wrapped("/studio", "")

    asyncio.run(run())
    assert seen == ["parent"] * 3 + ["child"] * 3 + ["parent"] * 3
    assert not host.driver.executed


def test_load_with_optional_python_sdk(tmp_path: Path) -> None:
    """Compare the real SDK load request to the chat selected by the adapter."""
    from unittest.mock import Mock, patch

    connection = pytest.importorskip("acp.client.connection")
    client = object.__new__(connection.ClientSideConnection)
    setattr(client, "_conn", Mock())  # noqa: B010 - isolate only transport
    host = Chats(tmp_path / "sdk.db")
    seen: list[str] = []
    load = wrap_resume(
        getattr(client, "load_session"),  # noqa: B009 - optional SDK
        host.hooks,
        lambda _: [],
        lambda chat, cards: seen.append(chat),
    )
    with patch.object(connection, "request_model_from_dict") as request:

        async def run() -> None:
            await load("/studio", "parent")

        asyncio.run(run())
    assert seen == [request.call_args.args[2].session_id] == ["parent"]


def test_acp_forms_require_explicit_support_and_keep_review_open() -> None:
    """An empty ACP capability cannot ask a question or approve a proposal."""
    from clew import PlanTools, SearchIndex, load_library
    from clew.acp import ask_plan_input
    from clew.forms import PlanForms
    from test_plan_review import SCENARIOS, make_session

    library = load_library(SCENARIOS)
    tools = PlanTools(make_session(library, SearchIndex.build(library)))
    tools.configure_auto_run(0)
    tools.propose_plan("open shot sh0040, then play it")
    forms = PlanForms(tools, lambda _: ["sh0040"])
    requests: list[str] = []

    async def send(method: str, params: dict[str, object]) -> dict[str, object]:
        assert params["sessionId"] == "parent" and params["mode"] == "form"
        requests.append(method)
        return {"action": "accept", "content": {"value": "sh0040"}}

    async def run() -> None:
        await ask_plan_input(forms, "parent", "shot", {"elicitation": {}}, send)
        assert requests == []
        await ask_plan_input(forms, "parent", "shot", {"elicitation": {"form": {}}}, send)

    asyncio.run(run())
    assert requests == ["elicitation/create"]
    assert tools.session.proposal and tools.session.proposal.bindings["shot"] == "sh0040"
    assert tools.session.state is None


def test_keyword_only_and_opaque_session_methods(tmp_path: Path) -> None:
    """Reject ambiguous positional IDs and forward explicit IDs to either signature."""
    host = Chats(tmp_path / "opaque.db")
    calls: list[str] = []

    async def load(*, cwd: str, session_id: str) -> str:
        calls.append(session_id)
        return cwd

    async def opaque(*args: object, **kwargs: object) -> str:
        calls.append(str(kwargs["session_id"]))
        return str(args[0])

    async def run() -> None:
        keyword = wrap_resume(load, host.hooks, lambda _: [], lambda *_: None)
        forwarded = wrap_resume(opaque, host.hooks, lambda _: [], lambda *_: None)
        assert await keyword(cwd="/studio", session_id="parent") == "/studio"
        with pytest.raises(ValueError, match="session_id"):
            await forwarded("/studio", "child")
        assert await forwarded("/studio", session_id="child") == "/studio"

    asyncio.run(run())
    assert calls == ["parent", "child"]
