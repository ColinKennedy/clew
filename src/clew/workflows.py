"""Host-scoped plans. A client always addresses the plan it read."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from dataclasses import replace
from threading import RLock
from typing import cast
from uuid import NAMESPACE_URL, uuid4, uuid5

from clew import _records
from clew.model import Fact
from clew.persistence import Conversation, DamagedRecord, PlanStore, StaleConversation
from clew.plan_tools import PlanTools
from clew.telemetry import span, state_change, traced


class PlanBook:
    """Use one book per authorized conversation. Each factory call must create a fresh session."""

    def __init__(
        self,
        factory: Callable[[str], PlanTools],
        *,
        store: PlanStore | None = None,
        conversation: Conversation | None = None,
        authorize: Callable[[], bool] | None = None,
    ) -> None:
        """Set up an empty book. A store and a conversation must be given together."""
        # Kept explicit: a host store may define __len__ and be empty
        if (store is None) != (conversation is None):  # colint: ignore[API-006]
            raise ValueError("Supply a store and conversation together.")

        self._authorize = authorize
        self.store = store
        self.conversation = conversation
        self.factory = factory
        self._plans: dict[str, PlanTools] = {}
        self._lock = RLock()
        self._local_versions: dict[str, str] = {}
        self._seen: set[tuple[str, str]] = set()

    def _check_access(self) -> None:
        if self._authorize:
            with span("clew.book.authorize"):
                if not self._authorize():
                    raise PermissionError("Conversation access is unavailable.")

    def _stored_versions(self, store: PlanStore, conversation: Conversation) -> dict[str, str]:
        """Read every saved plan's version, a page at a time unless the store can look them up."""
        with span("clew.book.page"):
            lookup = getattr(store, "versions", None)

            if lookup:
                return cast(dict[str, str], lookup(conversation))

            result: dict[str, str] = {}
            offset = 0

            while True:
                ids = store.list_slots(conversation, offset, 100)
                offset += len(ids)

                for pid in ids:
                    saved = store.load(replace(conversation, slot=pid))

                    if saved:
                        result[pid] = saved.token

                if len(ids) < 100:
                    return result

    @traced("clew.book.versions")
    def versions(self) -> dict[str, str]:
        """Clients compare opaque versions for equality, never by sorting them."""
        self._check_access()

        if self.store and self.conversation:
            return self._stored_versions(self.store, self.conversation)

        with self._lock:
            return self._local_versions.copy()

    def _version(self, plan_id: str) -> str | None:
        if self.store and self.conversation:
            key = replace(self.conversation, slot=plan_id)

            with span("clew.book.page"):
                version = getattr(self.store, "version", None)

                if version:
                    return cast(str | None, version(key))

                record = self.store.load(key)

                return record.token if record else None

        return self._local_versions.get(plan_id)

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

    def _drop_stale(self, plan_id: str) -> None:
        """Forget a cached plan whose saved copy changed or whose journal failed."""
        existing = self._plans.get(plan_id)

        if existing and self.store and self.conversation:
            journal = existing.session._journal

            if journal and (journal.blocked or journal.token != self._version(plan_id)):
                self._plans.pop(plan_id, None)

    def _load_missing(self, plan_id: str) -> None:
        """Rebuild a saved plan that is not cached. Raises ``KeyError`` for an unknown ID."""
        if self.store and self.conversation and plan_id not in self._plans:
            if not plan_id or self._version(plan_id) is None:
                raise KeyError(plan_id)

            with span("clew.book.factory"):
                tools = self.factory(plan_id)

            plan = cast(dict[str, object] | None, tools.plan_status()["plan"])

            if not plan or plan.get("id") != plan_id:
                raise KeyError(plan_id)

            self._cache(plan_id, tools)

    @traced("clew.book.open")
    def open(self, plan_id: str) -> PlanTools:
        """Select by stable identity without changing any other client's selection."""
        self._check_access()

        with self._lock:
            self._drop_stale(plan_id)
            self._load_missing(plan_id)

            return self._plans[plan_id]

    @traced("clew.book.propose")
    def propose(self, request: str, operation_id: str | None = None) -> dict[str, object]:
        """Propose a plan in its own session. Repeating an ``operation_id`` returns that plan."""
        self._check_access()
        plan_id = uuid5(NAMESPACE_URL, "clew:" + operation_id).hex if operation_id else uuid4().hex

        if operation_id and self._version(plan_id) is not None:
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
        self, offset: int = 0, limit: int = 25, slots: tuple[str, ...] = (),
        positions: tuple[int | None, ...] | None = None,
    ) -> list[dict[str, object]]:
        """Return one page of plan summaries."""
        self._check_access()

        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Use a nonnegative offset and a limit from 1 to 100.")

        if len(slots) > 100 or any(not slot for slot in slots):
            raise ValueError("Choose up to 100 plan IDs.")

        if positions is not None:  # colint: ignore[API-006] - empty is not None
            if len(positions) != len(slots) or any(p is not None and p < 0 for p in positions):
                raise ValueError("Supply one nonnegative position or null for each plan ID.")

            if not self.store or not self.conversation:
                raise ValueError("History requires a durable store.")

            selections = tuple(zip(slots, positions, strict=True))[offset : offset + limit]

            return _history_cards(self.store, self.conversation, selections)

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
                results = []

                for pid in ids:
                    if not pid:
                        continue

                    record = self.store.load(replace(self.conversation, slot=pid))

                    if record:
                        row = _records.split(record.document)["summaries", "current"]
                        results.append(dict(json.loads(row), state_version=record.token))

                return results

        with self._lock:
            page = tuple(self._plans[i] for i in (slots or tuple(self._plans)) if i in self._plans)[
                offset : offset + limit
            ]

        return [cast(dict[str, object], t.plan_status()["plan"]) for t in page]

    @traced("clew.book.link")
    def link(self, plan_id: str, message_id: str) -> dict[str, object]:
        """Retain an exact fork point for a host message. Retrying the link never runs a step."""
        self._check_access()

        if not self.store or not self.conversation or not plan_id or not message_id:
            raise ValueError("Choose a durable workflow and a stable message ID.")

        key = replace(self.conversation, slot=plan_id)

        with span("clew.history.load"):
            saved = self.store.load(key)

        if not saved:
            raise KeyError("Plan is unavailable.")

        data = json.loads(saved.document)

        if data["current"]["plan_id"] != plan_id:
            raise ValueError("Unexpected plan identity.")

        links = data.setdefault("links", {})

        if message_id not in links:
            links[message_id] = {
                "plan_id": plan_id,
                "revision": data["current"]["revision"],
                "position": len(data["archive"]),
                "events": len(data["events"]),
                "state_version": saved.token,
            }
            data["archive"].append(data["current"])

            with span("clew.history.commit"):
                self.store.save(key, json.dumps(data, separators=(",", ":")), saved.token)

            state_change("plan.message", None, message_id)

        return cast(dict[str, object], links[message_id])

    @traced("clew.book.fork")
    def fork(
        self,
        operation_id: str,
        plans: tuple[str, ...],
        *,
        destination: PlanBook | None = None,
        messages: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Copy the selected current workflows into an authorized book, retaining job evidence."""
        target = destination or self
        self._check_access()
        target._check_access()
        source, dest = self.conversation, target.conversation
        publish = getattr(self.store, "fork_many", None)

        if (
            not source
            or not dest
            or not publish
            or not self.store
            or not operation_id
            or self.store is not target.store
            or source.owner != dest.owner
        ):
            raise ValueError(
                "Use the same authorized fork-capable store and a unique operation ID."
            )

        if messages and set(messages) != set(plans):
            raise ValueError("Supply one retained message for every included plan.")

        if not plans or not all(plans) or len(set(plans)) != len(plans):
            raise ValueError("Select distinct saved plans.")

        mapping = {
            pid: uuid5(NAMESPACE_URL, json.dumps([source.chat, dest.chat, pid, operation_id])).hex
            for pid in plans
        }
        versions = target.versions()

        if all(new in versions for new in mapping.values()):
            return mapping

        documents = {}
        expected = {}

        for pid, new in mapping.items():
            with span("clew.history.load"):
                record = self.store.load(replace(source, slot=pid))

            if record is None:
                raise ValueError("The original plan is unavailable.")

            data = json.loads(record.document)
            version = record.token

            if messages:
                mark = data.get("links", {}).get(messages[pid])

                if not mark:
                    raise ValueError("This message has no retained checkpoint.")

                position = mark["position"]
                data["current"] = data["archive"][position]
                data["archive"] = data["archive"][:position]
                data["events"] = data["events"][: mark["events"]]
                version = mark["state_version"]

            data["links"] = {}
            revision = data["current"]

            if revision["plan_id"] != pid:
                raise ValueError("Unexpected source identity.")

            expected[pid] = record.token
            data.update(
                chat=dest.chat,
                slot=new,
                origin={
                    "chat": source.chat,
                    "plan_id": pid,
                    "revision": revision["revision"],
                    "state_version": version,
                    "events": len(data["events"]),
                },
            )

            for event in data["events"]:
                event.pop("client_operation", None)

            for entry in [*data["archive"], revision]:
                entry["plan_id"] = new

                for _, (denied, progress) in entry["denied"]["entries"]:
                    denied["fields"]["plan_id"] = new
                    paused = progress["tracker"]
                    paused["approved"] = None

                    if paused["question"]:
                        paused["question"]["question_id"] = uuid4().hex

                proposal = (entry.get("proposal") or {}).get("fields", {})

                for template in (entry.get("running"), proposal.get("plan")):
                    if template:
                        template["fields"]["plan_id"] = new

            if revision["state"]:
                state = revision["state"]["tracker"]
                state["approved"] = None

                if state["question"]:
                    state["question"]["question_id"] = uuid4().hex

            documents[new] = json.dumps(data, separators=(",", ":"))

        with span("clew.book.publish"):
            publish(source, dest, expected.items(), documents.items())

        return mapping

    @traced("clew.book.waiting")
    def waiting(self, fact: Fact) -> tuple[str, ...]:  # noqa: DC04
        """Return matching IDs only. The host must still authorize and verify each result."""
        self._check_access()
        lookup = getattr(self.store, "waiting", None)

        if lookup and self.conversation:
            with span("clew.book.page"):
                return cast(tuple[str, ...], lookup(self.conversation, fact))

        if self.store:
            raise ValueError("The configured store must support waiting lookups.")

        with self._lock:
            return tuple(
                pid
                for pid, tools in self._plans.items()
                if tools.session.state and fact in tools.session.state.waiting_for
            )

    @traced("clew.book.snapshot")
    def snapshot(self, plan_id: str, position: int, step_key: int) -> object:  # noqa: DC04
        """Return a host snapshot for an authorized renderer. No UI or driver call is made."""
        self._check_access()
        lookup = getattr(self.store, "snapshot", None)

        if not lookup or not plan_id or not self.conversation:
            raise ValueError("Choose a saved plan and a provider supporting view lookup.")

        with span("clew.book.page"):
            return lookup(replace(self.conversation, slot=plan_id), position, step_key)

    @traced("clew.book.history")
    def history(
        self, plan_id: str, section: str, position: int = 0, offset: int = 0, limit: int = 25
    ) -> list[object]:
        """Page the selected revision by its stable history position, starting at zero."""
        self._check_access()

        if not plan_id or not self.store or not self.conversation or position < 0:
            raise ValueError("Select a saved plan.")

        page = getattr(self.store, "page", None)

        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid history page.")

        key = replace(self.conversation, slot=plan_id)
        sections = {
            "revisions": ("summaries", "revision:"),
            "steps": ("summaries", f"step:{position:012}:"),
            "details": ("revision_steps", f"{position:012}:"),
            "events": ("events", ""),
            "attempts": ("execution_attempts", ""),
        }

        if section not in sections:
            raise ValueError("Choose revisions, steps, details, events or attempts.")

        table, prefix = sections[section]

        with span("clew.book.page"):
            if page:
                return cast(list[object], page(key, table, prefix, offset, limit))

            record = self.store.load(key)

            if not record:
                raise KeyError("Plan is unavailable.")

            records = _records.split(record.document)

            return [
                json.loads(records[t, name])
                for t, name in sorted(records)
                if t == table and name.startswith(prefix)
            ][offset : offset + limit]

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
        except DamagedRecord as error:
            result = _refusal("damaged_step" if error.step else "damaged_plan", str(error))
            result["plan"] = {
                "id": plan_id,
                "revision": revision,
                "status": "unavailable",
                "phase": "unavailable",
                "damaged_step": error.step,
                "steps": [],
            }

            return result
        except (ValueError, TypeError, AttributeError, IndexError):
            result = _refusal(
                "incompatible_record", "Check the saved format and host adapter before reopening."
            )
            result["plan"] = {
                "id": plan_id, "revision": revision, "phase": "unavailable",
                "status": "unavailable", "steps": [],
            }

            return result
        except PermissionError:
            return _refusal("plan_unavailable", "Check your access to this conversation.")
        except (OSError, sqlite3.OperationalError):
            return _refusal("storage_offline", "Cannot reach plan storage. Retry when connected.")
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

            if state_version and state_version != self._version(plan_id):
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
            except (OSError, sqlite3.OperationalError):
                with self._lock:
                    self._plans.pop(plan_id, None)

                return _refusal(
                    "storage_offline", "Reopen and check the last attempt before retrying."
                )
            finally:
                tools.session.operation_id = None


class SessionHooks:
    """Register once per host scope. Callbacks must be safe to retry on a fresh worker.

    resolve returns an authorized book for an existing chat. references validates
    the actual parent-child relationship and yields (source plan, source message)
    pairs from the copied transcript in chronological order. publish replaces
    the child's card references with the supplied ID mapping in one host update.
    """

    def __init__(
        self,
        resolve: Callable[[str], PlanBook],
        references: Callable[[str, str], Iterable[tuple[str, str]]],
        publish: Callable[[str, Mapping[str, str]], None],
    ) -> None:
        """Keep the host callbacks. The class docstring describes them."""
        self._resolve = resolve
        self._references = references
        self._publish = publish

    def _book(self, chat: str) -> PlanBook:
        with span("clew.hooks.resolve"):
            if not chat:
                raise ValueError("Supply a chat ID.")

            book = self._resolve(chat)

            if not book.conversation or book.conversation.chat != chat:
                raise ValueError("The resolver must return the requested durable conversation.")

            book._check_access()

            return book

    @traced("clew.hooks.message")
    def on_message(  # noqa: DC04 - host callback
        self, chat: str, message: str, plan_ids: Iterable[str]
    ) -> dict[str, dict[str, object]]:
        """Retain a checkpoint for each changed plan at a branchable message."""
        book = self._book(chat)

        return {pid: book.link(pid, message) for pid in dict.fromkeys(plan_ids)}

    @traced("clew.hooks.resume")
    def on_resume(  # noqa: DC04 - host callback
        self, chat: str, visible: Iterable[str]
    ) -> list[dict[str, object]]:
        """Read up to 100 distinct visible cards without opening or advancing any plan."""
        book = self._book(chat)
        slots = tuple(dict.fromkeys(visible))

        return book.summaries(limit=100, slots=slots) if slots else []

    def _fork_checkpoints(self, origin: Conversation, child: str) -> dict[str, str]:
        """Map each plan that the child chat copied to its source message."""
        checkpoints: dict[str, str] = {}

        with span("clew.hooks.references"):
            for plan, message in self._references(origin.chat, child):
                if not plan or not message:
                    raise ValueError("Every copied plan needs a retained source message.")

                checkpoints[plan] = message

        return checkpoints

    @traced("clew.hooks.fork")
    def on_fork(  # noqa: DC04 - host callback
        self, source: str | PlanBook, child: str
    ) -> dict[str, str]:
        """Finish a confirmed chat fork. Retry with the same pair after a partial failure."""
        parent = self._book(source) if isinstance(source, str) else source
        parent._check_access()
        origin = parent.conversation

        if not origin or child == origin.chat:
            raise ValueError("Choose a distinct child of a durable chat.")

        target = self._book(child)

        if (
            not target.conversation
            or target.conversation.owner != origin.owner
            or target.store is not parent.store
        ):
            raise PermissionError("Both conversations must use the same owner and store.")

        checkpoints = self._fork_checkpoints(origin, child)

        copies = (
            parent.fork(
                f"session-fork:{child}", tuple(checkpoints),
                destination=target, messages=checkpoints,
            )
            if checkpoints else {}
        )
        parent._check_access()
        target._check_access()

        with span("clew.hooks.publish", clew_plans=len(copies)):
            self._publish(child, copies.copy())
            state_change("chat.fork_published", False, True, clew_plans=len(copies))

        return copies


def _history_cards(
    store: PlanStore, conversation: Conversation,
    selections: tuple[tuple[str, int | None], ...],
) -> list[dict[str, object]]:
    """Read one summary card for each chosen plan and revision."""
    with span("clew.book.page"):
        cards = getattr(store, "cards", None)

        if cards:
            return cast(list[dict[str, object]], cards(conversation, selections))

        selected: list[dict[str, object]] = []

        for pid, position in selections:
            saved = store.load(replace(conversation, slot=pid))
            name = "current" if position is None else f"revision:{position:012}"
            raw = _records.split(saved.document).get(("summaries", name)) if saved else None

            if raw and saved:
                selected.append(dict(json.loads(raw), state_version=saved.token))
            else:
                selected.append({"id": pid, "status": "unavailable"})

        return selected


def _refusal(code: str, guidance: str) -> dict[str, object]:
    return {
        "outcome": "rejected",
        "plan": None,
        "events": [],
        "result": {},
        "issues": [{"code": code, "details": {}, "guidance": guidance, "next": "ask_user"}],
    }
