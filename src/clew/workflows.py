"""Host-scoped plans. A client always addresses the plan it read."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import replace
from threading import RLock
from typing import cast
from uuid import NAMESPACE_URL, uuid4, uuid5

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
        self._local_versions: dict[str, str] = {}
        self._seen: set[tuple[str, str]] = set()

    @traced("clew.book.versions")
    def versions(self) -> dict[str, str]:
        """Clients compare opaque versions for equality, never by sorting them."""
        if self.store and self.conversation:
            with span("clew.book.page"):
                lookup = getattr(self.store, "versions", None)
                if lookup:
                    return cast(dict[str, str], lookup(self.conversation))
                result: dict[str, str] = {}
                offset = 0
                while True:
                    ids = self.store.list_slots(self.conversation, offset, 100)
                    offset += len(ids)
                    for pid in ids:
                        saved = self.store.load(replace(self.conversation, slot=pid))
                        if saved:
                            result[pid] = saved.token
                    if len(ids) < 100:
                        return result
        with self._lock:
            return self._local_versions.copy()

    async def updates(
        self, known: dict[str, str], interval: float = 1.0
    ) -> AsyncIterator[dict[str, str]]:
        """Watch from a previously read version map. Cancelling the iterator stops polling."""
        if interval <= 0:
            raise ValueError("Choose a positive polling interval.")
        while True:
            latest = await asyncio.to_thread(self.versions)
            if latest != known:
                known = latest.copy()
                yield latest
            await asyncio.sleep(interval)

    def _cache(self, plan_id: str, tools: PlanTools) -> None:
        if self.store and len(self._plans) >= 8:
            self._plans.pop(next(iter(self._plans)))
        self._plans[plan_id] = tools

    @traced("clew.book.open")
    def open(self, plan_id: str) -> PlanTools:
        """Select by stable identity without changing any other client's selection."""
        with self._lock:
            existing = self._plans.get(plan_id)
            if existing and self.store and self.conversation:
                journal = existing.session._journal
                if journal and (journal.blocked or journal.token != self.versions().get(plan_id)):
                    self._plans.pop(plan_id, None)
            if self.store and self.conversation and plan_id not in self._plans:
                if not plan_id:
                    raise KeyError(plan_id)
                with span("clew.book.factory"):
                    tools = self.factory(plan_id)
                plan = cast(dict[str, object] | None, tools.plan_status()["plan"])
                if not plan or plan.get("id") != plan_id:
                    raise KeyError(plan_id)
                self._cache(plan_id, tools)
            return self._plans[plan_id]

    @traced("clew.book.propose")
    def propose(self, request: str, operation_id: str | None = None) -> dict[str, object]:
        plan_id = uuid5(NAMESPACE_URL, "clew:" + operation_id).hex if operation_id else uuid4().hex
        if operation_id and plan_id in self.versions():
            tools = self.open(plan_id)
            previous = tools.show_plan()
            if cast(dict[str, object], previous["plan"]).get("request") != request:
                return _refusal("operation_conflict", "Use a new operation ID for a new request.")
            return previous
        with span("clew.book.factory"):
            tools = self.factory(plan_id)
        if tools.response_version != 2 or tools.session.state or tools.session.proposal:
            raise ValueError("Supply a fresh version 2 planning session.")
        tools.session.next_plan_id = plan_id
        tools.session.operation_id = operation_id
        try:
            result = tools.propose_plan(request)
        except StaleConversation:
            return _refusal("stale_revision", "Refresh the plan list to check this request.")
        finally:
            tools.session.operation_id = None
        if result.get("plan"):
            with self._lock:
                self._cache(plan_id, tools)
                if not self.store:
                    self._local_versions[plan_id] = uuid4().hex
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
        state_version: str | None = None,
        operation_id: str | None = None,
    ) -> dict[str, object]:
        """Route an existing planning action. A new proposal always gets a separate session."""
        try:
            tools = self.open(plan_id)
        except KeyError:
            return _refusal("plan_unavailable", "Check your access and refresh the plan list.")
        with tools.session.lock:
            journal = tools.session._journal
            if operation_id and (
                (plan_id, operation_id) in self._seen
                or (
                    journal
                    and any(e.get("client_operation") == operation_id for e in journal.events)
                )
            ):
                return tools.show_plan()
            if state_version and state_version != self.versions().get(plan_id):
                return _refusal("stale_state", "Read the latest card and confirm the decision.")
            current = cast(dict[str, object] | None, tools.plan_status()["plan"])
            if not current or current.get("id") != plan_id or current.get("revision") != revision:
                return _refusal("stale_revision", "Refresh the plan before continuing.")
            if action == "propose_plan":
                return _refusal("new_plan", "Create a separate plan for a new request.")
            tools.session.operation_id = operation_id
            try:
                result = tools.call(action, arguments)
                if action not in ("show_plan", "plan_status"):
                    if not self.store:
                        self._local_versions[plan_id] = uuid4().hex
                    if operation_id:
                        self._seen.add((plan_id, operation_id))
                return result
            except StaleConversation:
                with self._lock:
                    self._plans.pop(plan_id, None)
                return _refusal("stale_revision", "Reopen the plan and review the latest decision.")
            finally:
                tools.session.operation_id = None
