"""Optional wrappers for bound ACP client methods. No ACP SDK import is needed."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from functools import wraps
from typing import ParamSpec, Protocol, TypeVar

from clew.telemetry import span
from clew.workflows import SessionHooks

_P = ParamSpec("_P")
_R = TypeVar("_R")


class _ForkResponse(Protocol):
    @property
    def session_id(self) -> str: ...


_F = TypeVar("_F", bound=_ForkResponse)


class ForkPending(RuntimeError):
    """The provider created a child. Retry only hooks.on_fork(source, child)."""

    def __init__(self, source: str, child: str) -> None:
        super().__init__("Chat created. Retry linking its plans before enabling the cards.")
        self.source = source
        self.child = child


def _session(args: tuple[object, ...], kwargs: Mapping[str, object]) -> str:
    session = args[0] if args else kwargs.get("session_id")
    if not isinstance(session, str) or not session:
        raise ValueError("Supply the ACP session ID as the first argument or session_id.")
    return session


def wrap_fork(
    method: Callable[_P, Awaitable[_F]], hooks: SessionHooks
) -> Callable[_P, Awaitable[_F]]:
    """Complete the plan fork before handing the original ACP reply back to the host."""

    @wraps(method)
    async def fork(*args: _P.args, **kwargs: _P.kwargs) -> _F:
        with span("clew.acp.fork"):
            source = _session(args, kwargs)
            with span("clew.acp.fork_request"):
                response = await method(*args, **kwargs)
            child = response.session_id
            try:
                await asyncio.to_thread(hooks.on_fork, source, child)
            except Exception as error:
                raise ForkPending(source, child) from error
            return response

    return fork


def wrap_resume(
    method: Callable[_P, Awaitable[_R]],
    hooks: SessionHooks,
    visible: Callable[[str], Iterable[str]],
    display: Callable[[str, list[dict[str, object]]], None],
) -> Callable[_P, Awaitable[_R]]:
    """Refresh visible cards after ACP load or resume, without dispatching plan actions."""

    @wraps(method)
    async def resume(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with span("clew.acp.resume"):
            chat = _session(args, kwargs)
            with span("clew.acp.resume_request"):
                response = await method(*args, **kwargs)
            with span("clew.acp.visible"):
                slots = tuple(visible(chat))
            cards = await asyncio.to_thread(hooks.on_resume, chat, slots)
            with span("clew.acp.display", clew_plans=len(cards)):
                display(chat, cards)
            return response

    return resume
