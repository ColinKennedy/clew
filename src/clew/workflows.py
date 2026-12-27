"""Host-scoped plans. A client always addresses the plan it read."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from threading import RLock
from typing import cast
from uuid import uuid4

from clew.persistence import Conversation, PlanStore, StaleConversation
from clew.plan_tools import PlanTools
from clew.telemetry import span, state_change, traced


def _refusal(code: str, guidance: str) -> dict[str, object]:
    return {
        "outcome": "rejected",
        "plan": None,
        "events": [],
        "result": {},
        "issues": [{"code": code, "details": {}, "guidance": guidance, "next": "ask_user"}],
    }


class PlanBook:
    """Use one book per authorized conversation. Each factory call must create a fresh session."""

    def __init__(
        self,
        factory: Callable[[str], PlanTools],
        *,
        store: PlanStore | None = None,
        conversation: Conversation | None = None,
    ) -> None:
        if (store is None) != (conversation is None):
            raise ValueError("Supply a store and conversation together.")
        self.store = store
        self.conversation = conversation
        self.factory = factory
        self._plans: dict[str, PlanTools] = {}
        self._lock = RLock()

    @traced("clew.book.open")
    def open(self, plan_id: str) -> PlanTools:
        """Select by stable identity without changing any other client's selection."""
        with self._lock:
            if self.store and self.conversation and plan_id not in self._plans:
                if not plan_id:
                    raise KeyError(plan_id)
                with span("clew.book.factory"):
                    tools = self.factory(plan_id)
                plan = cast(dict[str, object] | None, tools.plan_status()["plan"])
                if not plan or plan.get("id") != plan_id:
                    raise KeyError(plan_id)
                self._plans[plan_id] = tools
            return self._plans[plan_id]

    @traced("clew.book.propose")
    def propose(self, request: str) -> dict[str, object]:
        plan_id = uuid4().hex
        with span("clew.book.factory"):
            tools = self.factory(plan_id)
        if tools.response_version != 2 or tools.session.state or tools.session.proposal:
            raise ValueError("Supply a fresh version 2 planning session.")
        tools.session.next_plan_id = plan_id
        result = tools.propose_plan(request)
        if result.get("plan"):
            with self._lock:
                self._plans[plan_id] = tools
                state_change("book.plan", None, plan_id)
        return result

    @traced("clew.book.list")
    def summaries(
        self, offset: int = 0, limit: int = 25, slots: tuple[str, ...] = ()
    ) -> list[dict[str, object]]:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Use a nonnegative offset and a limit from 1 to 100.")
        if self.store and self.conversation:
            sparse = getattr(self.store, "summaries", None)
            if sparse:
                with span("clew.book.page"):
                    return cast(
                        list[dict[str, object]], sparse(self.conversation, offset, limit, slots)
                    )
            with span("clew.book.page"):
                ids = (
                    slots[offset : offset + limit]
                    if slots
                    else self.store.list_slots(self.conversation, offset, limit)
                )
            return [cast(dict[str, object], self.open(pid).plan_status()["plan"]) for pid in ids]
        with self._lock:
            page = tuple(self._plans[i] for i in (slots or tuple(self._plans)) if i in self._plans)[
                offset : offset + limit
            ]
        return [cast(dict[str, object], t.plan_status()["plan"]) for t in page]

    @traced("clew.book.history")
    def history(
        self, plan_id: str, section: str, position: int = 0, offset: int = 0, limit: int = 25
    ) -> list[object]:
        """Page the selected revision by its stable history position, starting at zero."""
        if not plan_id or not self.store or not self.conversation or position < 0:
            raise ValueError("Select a saved plan.")
        page = getattr(self.store, "page", None)
        if not page:
            raise ValueError("This provider does not implement history pages.")
        key = replace(self.conversation, slot=plan_id)
        table, prefix = {
            "revisions": ("summaries", "revision:"),
            "steps": ("summaries", f"step:{position:012}:"),
            "details": ("revision_steps", f"{position:012}:"),
            "events": ("events", ""),
        }[section]
        with span("clew.book.page"):
            return cast(list[object], page(key, table, prefix, offset, limit))

    @traced("clew.book.command")
    def command(
        self,
        plan_id: str,
        revision: int,
        action: str,
        arguments: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        """Route an existing planning action. A new proposal always gets a separate session."""
        try:
            tools = self.open(plan_id)
        except KeyError:
            return _refusal("plan_unavailable", "Check your access and refresh the plan list.")
        with tools.session.lock:
            current = cast(dict[str, object] | None, tools.plan_status()["plan"])
            if not current or current.get("id") != plan_id or current.get("revision") != revision:
                return _refusal("stale_revision", "Refresh the plan before continuing.")
            if action == "propose_plan":
                return _refusal("new_plan", "Create a separate plan for a new request.")
            try:
                return tools.call(action, arguments)
            except StaleConversation:
                with self._lock:
                    self._plans.pop(plan_id, None)
                return _refusal("stale_revision", "Reopen the plan and review the latest decision.")
