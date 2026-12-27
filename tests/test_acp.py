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
