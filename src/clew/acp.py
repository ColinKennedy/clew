"""Optional wrappers for bound ACP client methods. No ACP SDK import is needed."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Iterable, Mapping
from functools import wraps
from typing import ParamSpec, Protocol, TypeVar

from clew.forms import PlanForms
from clew.telemetry import span
from clew.workflows import SessionHooks

_P = ParamSpec("_P")
_R = TypeVar("_R")


class _ForkResponse(Protocol):
    @property
    def session_id(self) -> str: ...


# Stays here because it needs _ForkResponse at import.
_F = TypeVar("_F", bound=_ForkResponse)  # colint: ignore[STY-004]


class ForkPending(RuntimeError):
    """The provider created a child. Retry only hooks.on_fork(source, child)."""

    def __init__(self, source: str, child: str) -> None:
        super().__init__("Chat created. Retry linking its plans before enabling the cards.")
        self.source = source
        self.child = child


def _session_reader(
    method: Callable[_P, Awaitable[_R]],
) -> Callable[[tuple[object, ...], Mapping[str, object]], str]:
    """The Python SDK places cwd before session_id only on load."""
    try:
        signature = inspect.signature(method)
    except (ValueError, TypeError):
        signature = None

    def read(args: tuple[object, ...], kwargs: Mapping[str, object]) -> str:
        session = kwargs.get("session_id")

        if signature is not None and "session_id" in signature.parameters:
            session = signature.bind(*args, **kwargs).arguments.get("session_id")

        if not isinstance(session, str) or not session.strip():
            raise ValueError("Supply session_id explicitly for an opaque ACP method.")

        return session

    return read


def wrap_fork(
    method: Callable[_P, Awaitable[_F]], hooks: SessionHooks
) -> Callable[_P, Awaitable[_F]]:
    """Complete the plan fork before handing the original ACP reply back to the host."""

    session_id = _session_reader(method)

    @wraps(method)
    async def fork(*args: _P.args, **kwargs: _P.kwargs) -> _F:
        with span("clew.acp.fork"):
            source = session_id(args, kwargs)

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

    session_id = _session_reader(method)

    @wraps(method)
    async def resume(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with span("clew.acp.resume"):
            chat = session_id(args, kwargs)

            with span("clew.acp.resume_request"):
                response = await method(*args, **kwargs)

            with span("clew.acp.visible"):
                slots = tuple(visible(chat))

            cards = await asyncio.to_thread(hooks.on_resume, chat, slots)

            with span("clew.acp.display", clew_plans=len(cards)):
                display(chat, cards)

            return response

    return resume


async def ask_plan_input(  # colint: ignore[API-002] - changing this signature would break callers
    forms: PlanForms, session_id: str, field: str, capabilities: Mapping[str, object],
    send: Callable[[str, dict[str, object]], Awaitable[Mapping[str, object]]],
) -> dict[str, object]:
    """Ask through an agent's authenticated ACP connection using raw wire fields.

    Pass the client's capabilities and a session-scoped request function.
    When form support is absent, keep the current card and its ordinary controls.
    """
    with span("clew.acp.input"):
        support = capabilities.get("elicitation")

        if not isinstance(support, Mapping) or not isinstance(support.get("form"), Mapping):
            return await asyncio.to_thread(forms.tools.show_plan)

        if not session_id.strip():
            raise ValueError("Supply the authorized ACP session ID.")

        pending = await asyncio.to_thread(forms.begin, field, "acp")

        try:
            with span("clew.acp.elicit"):
                reply = await send("elicitation/create", {
                    "sessionId": session_id, "mode": "form", "message": pending.request.message,
                    "requestedSchema": pending.request.schema(),
                })
        except BaseException:
            await asyncio.to_thread(forms.finish, field, "acp", pending.token, None)

            raise

        content = reply.get("content") if reply.get("action") == "accept" else None

        return await asyncio.to_thread(
            forms.finish, field, "acp", pending.token,
            content if isinstance(content, Mapping) else None,
        )
