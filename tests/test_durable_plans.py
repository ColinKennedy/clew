"""Always create fresh sessions and drivers at persistence boundaries."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from checks import present, record, records
from clew.persistence import HostState, PlanStore
from clew.plugins import ViewProvider

if TYPE_CHECKING:
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.model import Step
    from clew.workflows import PlanBook


import asyncio
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import permutations
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest

from clew import ObservedState, PlanTools, PlanTracker, Step
from clew.persistence import Conversation, SavedConversation, SQLitePlanStore, StaleConversation
from clew.session import Session, Turn
from clew.workflows import PlanBook
from fakes import FakeDriver, FakeGapFiller
from test_external_waits import SAVED
from test_gap_issues import mixed_tools
from test_observed_progress import NOTES, RESULTS, SHOT, action, plan_for
from test_plan_views import Views
from test_repeat_guard import plan
from test_short_plan_auto_run import CONFIRM, CONFIRMED, OPEN, setup

CHAT = Conversation("alice", "review")
SUBMIT = replace(
    OPEN,
    id="submit",
    repeatable=False,
    results_in=frozenset(),
    repeat_message="Already submitted.",
    repeat_confirm="Submit again",
    repeat_confirm_tip="Create another job.",
)


class Backend:
    """Example of the independent host contract used in the same tests as SQLite."""

    def __init__(self) -> None:
        """Start with no saved conversations."""
        self.rows: dict[Conversation, SavedConversation] = {}

    def list_chats(self, owner: str) -> tuple[str, ...]:
        """List the owner's chats in order."""
        return tuple(sorted(k.chat for k in self.rows if k.owner == owner))

    def list_slots(self, key: Conversation, offset: int, limit: int) -> tuple[str, ...]:
        """List a page of the chat's named slots."""
        return tuple(
            k.slot for k in self.rows if k.owner == key.owner and k.chat == key.chat and k.slot
        )[offset : offset + limit]

    def load(self, key: Conversation) -> SavedConversation | None:
        """Return the saved conversation, or ``None``."""
        return self.rows.get(key)

    def save(self, key: Conversation, document: str, expected: str | None) -> str:
        """Save the document if ``expected`` still matches the stored token."""
        current = self.load(key)

        if (current.token if current else None) != expected:
            raise StaleConversation

        row = SavedConversation(uuid4().hex, document)
        self.rows[key] = row

        return row.token

    def delete(self, key: Conversation, expected: str) -> None:
        """Delete the conversation if ``expected`` still matches the stored token."""
        current = self.load(key)

        if not current or current.token != expected:
            raise StaleConversation

        del self.rows[key]


@pytest.fixture(params=["sqlite", "host"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> SQLitePlanStore | Backend:
    """Provide a host-supplied store and a SQLite store in turn."""
    if request.param == "host":
        return Backend()

    return SQLitePlanStore(tmp_path / "plans.db")


def fresh(
    store: PlanStore | None,
    driver: FakeDriver | None = None,
    *,
    key: Conversation | None = CHAT,
    steps: tuple[Step, ...] = (SUBMIT,),
    host_state: HostState | None = None,
    views: ViewProvider | None = None,
    preview: Callable[[Step], None] | None = None,
) -> PlanTools:
    """Build planning tools as a new process would, over an existing store."""
    driver = driver or FakeDriver()
    planner = setup(steps)[0].session.planner

    return PlanTools(
        Session(
            planner,
            PlanTracker(driver),
            FakeGapFiller(driver),
            store=store,
            conversation=key,
            host_state=host_state,
            views=views,
            preview=preview,
        )
    )


def _driver_of(tools: PlanTools) -> FakeDriver:
    """Inspect the fake driver installed by fresh."""
    result = tools.session.tracker.driver
    assert isinstance(result, FakeDriver)

    return result


def test_isolation_and_stale_delete(store: SQLitePlanStore | Backend) -> None:
    """Isolate owners and reject stale writes or deletes after a chat is recreated."""
    token = store.save(CHAT, "{}", None)
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ("review",) == store.list_chats("alice")
    assert not store.list_chats("bob")
    assert store.load(Conversation("bob", "review")) is None

    with pytest.raises(StaleConversation):
        store.save(CHAT, "{}", None)

    store.delete(CHAT, token)
    store.save(CHAT, "{}", None)

    with pytest.raises(StaleConversation):
        store.delete(CHAT, token)

    with pytest.raises(StaleConversation):
        store.save(CHAT, "{}", token)


@pytest.mark.parametrize("order", list(permutations(range(3))))
@pytest.mark.parametrize("supplied", [False, True], ids=["driver", "snapshot"])
def test_manual_progress_reopens_after_every_change(
    store: SQLitePlanStore | Backend, order: tuple[int, int, int], supplied: bool
) -> None:
    """Recover the same step IDs and cursor after each out-of-order manual action."""
    tools = fresh(store)
    tools.session.tracker.stepwise = True
    tools.session.start_plan(plan_for(*(action(f.name, f) for f in RESULTS)))
    initial = record(tools.show_plan()["plan"])
    remaining = {0, 1, 2}

    for index in order:
        remaining.remove(index)
        # Only the newly observed fact is still visible on the next worker.
        snapshot = ObservedState(facts=frozenset({RESULTS[index]}))
        driver = FakeDriver() if supplied else FakeDriver(snapshot)
        worker = fresh(store, driver)
        token = present(store.load(CHAT)).token
        update = worker.session.reconcile if supplied else worker.external_update
        args = (snapshot,) if supplied else ()
        assert update(*args)[0].step == index
        saved = present(store.load(CHAT)).token
        assert saved != token
        assert [] == update(*args)
        assert present(store.load(CHAT)).token == saved
        reopened = fresh(store)
        plan = record(reopened.show_plan()["plan"])
        assert plan["id"] == initial["id"] and plan["revision"] == initial["revision"]
        assert [s["id"] for s in plan["steps"]] == [s["id"] for s in initial["steps"]]
        assert [s["progress"] for s in plan["steps"]] == [
            "pending" if i in remaining else "verified" for i in range(3)
        ]
        compact = record(reopened.plan_status()["plan"])
        assert compact["current_step"] == (min(remaining) + 1 if remaining else None)
        assert compact["status"] == ("active" if remaining else "done")
        assert present(store.load(CHAT)).token == saved
        assert not driver.executed and not _driver_of(reopened).executed


def test_stale_manual_progress_cannot_replace_a_newer_step(
    store: SQLitePlanStore | Backend,
) -> None:
    """Prevent stale observations from overwriting another worker's progress."""
    first = fresh(store)
    first.session.tracker.stepwise = True
    first.session.start_plan(plan_for(action("select", SHOT), action("save", NOTES)))
    stale = fresh(store)
    _driver_of(first).user(add=[NOTES])
    _driver_of(stale).user(add=[SHOT])
    first.external_update()

    with pytest.raises(StaleConversation):
        stale.external_update()

    reopened = fresh(store)
    assert reopened.show_plan() == first.show_plan()
    _driver_of(reopened).user(add=[SHOT])
    reopened.external_update()
    assert "done" == record(fresh(store).plan_status()["plan"])["status"]


def _auto_run_then_reopen(
    store: SQLitePlanStore | Backend, driver: FakeDriver, tools: PlanTools
) -> None:
    """Auto-run a one-step plan and check that reopening it is quiet."""
    response = tools.propose_plan("open project")
    assert "auto_started" == records(response["events"])[0]["kind"]
    original = record(response["plan"])
    assert original["id"] and original["steps"][0]["id"]
    assert original["status"] == "done" and len(driver.executed) == 1
    reopened = fresh(store, driver)
    assert reopened.show_plan()["plan"] == original
    assert record(reopened.plan_status()["plan"])["id"] == original["id"]


def test_auto_run_quiet_reopen_repeat_and_stale_answer(store: SQLitePlanStore | Backend) -> None:
    """Reopen a quiet completion and reject stale consent to repeat it."""
    driver = FakeDriver()
    tools = fresh(store, driver)
    _auto_run_then_reopen(store, driver, tools)
    reopened = fresh(store, driver)
    question = record(reopened.continue_at_step(1)["plan"])["question"]
    assert "confirm_repeat" == question["kind"]
    first = fresh(store, driver)
    second = fresh(store, driver)
    assert record(first.show_plan()["plan"])["question"] == question
    assert 1 == len(driver.executed)
    first.answer_plan(True, question["id"])

    with pytest.raises(StaleConversation):
        second.answer_plan(True, question["id"])

    assert 2 == len(driver.executed)
    saved = present(store.load(CHAT)).read()
    attempts = [e["attempt_id"] for e in records(saved["events"]) if e["operation"] == "dispatch"]
    assert attempts == [s.attempt_id for s in driver.executed]


def test_manual_updates_preserve_the_saved_repeat_decision(
    store: SQLitePlanStore | Backend,
) -> None:
    """Preserve the outstanding repeat question while unrelated steps finish."""
    driver = FakeDriver()
    tools = fresh(store, driver)
    tools.session.tracker.stepwise = True
    tools.session.start_plan(plan_for(SUBMIT, action("select", SHOT), action("save", NOTES)))
    tools.session.advance()
    assert 1 == len(driver.executed)
    driver.user(add=[NOTES])
    assert [2] == [event.step for event in tools.external_update()]
    reopened = fresh(store, driver)
    assert [
        "ran",
        "pending",
        "verified",
    ] == [s["progress"] for s in record(reopened.show_plan()["plan"])["steps"]]
    question = record(reopened.continue_at_step(1)["plan"])["question"]
    assert "confirm_repeat" == question["kind"]
    saved = store.load(CHAT)
    driver.user(add=[SHOT])
    assert [] == fresh(store, driver).external_update()
    assert present(store.load(CHAT)).token == present(saved).token
    assert record(fresh(store).show_plan()["plan"])["question"] == question
    assert 1 == len(driver.executed)
    assert [driver.executed[0].attempt_id] == [
        e["attempt_id"]
        for e in records(present(saved).read()["events"])
        if e["operation"] == "dispatch"
    ]


def test_reapproval_preserves_saved_ids_after_the_source_step_disappears(
    store: SQLitePlanStore | Backend,
) -> None:
    """Reapprove a saved plan with its original IDs after its source step disappears."""
    tools = fresh(store)
    tools.configure_auto_run(0)
    before = record(tools.propose_plan("open project")["plan"])
    restored = fresh(store, steps=(CONFIRM,))
    assert restored.show_plan()["plan"] == before
    restored.approve_plan()
    denied = record(restored.deny_plan()["plan"])
    assert denied["id"] == before["id"] and denied["phase"] == "denied"
    history = fresh(store)
    assert history.show_plan()["plan"] == denied
    result = history.reapprove_plan(denied["denied_plan"])
    assert record(result["plan"])["id"] == before["id"]
    assert record(result["plan"])["steps"][0]["id"] == before["steps"][0]["id"]
    another = record(history.propose_plan("open project")["plan"])
    assert another["id"] != before["id"] and another["phase"] == "proposal"
    assert present(store.load(CHAT)).read()["archive"]


def test_bad_schema_and_cannot_write_before_dispatch(store: SQLitePlanStore | Backend) -> None:
    """Reject unknown schemas and stop before dispatch if a save conflicts."""
    token = store.save(CHAT, '{"schema":999}', None)

    with pytest.raises(ValueError, match="schema"):
        fresh(store)

    store.delete(CHAT, token)
    tools = fresh(store)
    tools.configure_auto_run(0)
    tools.propose_plan("open project")
    other = fresh(store)
    other.discard_plan()

    with pytest.raises(StaleConversation):
        tools.approve_plan()

    assert not _driver_of(tools).executed


def test_without_storage_is_ephemeral(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave no files or recoverable session when storage is disabled."""
    monkeypatch.chdir(tmp_path)
    tools, _ = setup([OPEN])
    tools.propose_plan("open project")
    assert not list(tmp_path.iterdir())
    assert setup([OPEN])[0].session.state is None


def test_retained_occurrence_survives_revision(store: SQLitePlanStore | Backend) -> None:
    """Keep the accepted step's identity when another step is revised."""
    tools = fresh(store, steps=(OPEN, CONFIRM))
    original = record(tools.propose_plan("open project then confirm project")["plan"])
    revised = record(
        tools.revise_plan([2], note="only open", revised_intents=["open project"])["plan"]
    )
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert revised["id"] == original["id"]
    assert 1 == len(revised["steps"])
    assert revised["steps"][0]["id"] == original["steps"][0]["id"]
    assert fresh(store).show_plan()["plan"] == revised


def test_shutdown_cannot_overwrite_interrupted_dispatch(store: SQLitePlanStore | Backend) -> None:
    """Protect an uncertain dispatch from a later shutdown checkpoint."""

    class Interrupted(FakeDriver):
        def execute(self, step: Step) -> None:
            raise KeyboardInterrupt

    tools = fresh(store, Interrupted())

    with pytest.raises(KeyboardInterrupt):
        tools.propose_plan("open project")

    with pytest.raises(StaleConversation):
        tools.session.checkpoint()

    assert "outcome_unknown" == records(fresh(store).show_plan()["issues"])[0]["code"]


def durable_book(store: SQLitePlanStore | Backend, driver: FakeDriver) -> PlanBook:
    """Build a plan book that saves each slot's session in ``store``."""
    def create(slot: str) -> PlanTools:
        return fresh(store, driver, key=replace(CHAT, slot=slot))

    return PlanBook(create, store=store, conversation=CHAT)


def test_new_worker_and_mixed_clients(store: SQLitePlanStore | Backend) -> None:
    """Share saved progress between fresh Python and MCP clients."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    driver = FakeDriver()
    before = durable_book(store, driver)
    one, two = [record(before.propose("open project")["plan"]) for _ in range(2)]
    assert 2 == len(driver.executed)

    async def reconnect() -> dict[str, object]:
        server = MCPServer("reopened")
        register_book(server, durable_book(store, driver))

        async with Client(server) as client:
            result = await client.call_tool("list_plans", {})
            assert [
                record(one)["id"],
                two["id"],
            ] == [p["id"] for p in result.structured_content["plans"]]
            result = await client.call_tool(
                "list_plans",
                {
                    "slots": [record(two)["id"], one["id"]],
                    "positions": [None, 0],
                },
            )
            assert [
                record(two)["id"],
                one["id"],
            ] == [p["id"] for p in result.structured_content["plans"]]
            result = await client.call_tool(
                "plan_command",
                {
                    "plan_id": record(one)["id"],
                    "revision": one["revision"],
                    "action": "continue_at_step",
                    "arguments": {"step": 1},
                },
            )

            return record(record(result.structured_content["plan"])["question"])

    question = asyncio.run(reconnect())
    after = durable_book(store, driver)
    reopened = after.open(record(one)["id"])
    assert record(reopened.show_plan()["plan"])["question"] == question
    assert isinstance(question["id"], str)
    reopened.answer_plan(False, question["id"])
    assert after.open(record(two)["id"]).show_plan()["plan"] == two
    assert 2 == len(driver.executed)


@pytest.mark.parametrize("dispatched", [True, False])
def test_process_loss_at_driver_boundary(tmp_path: Path, dispatched: bool) -> None:
    """Prevent duplicate submissions after a crash on either side of dispatch."""
    db = tmp_path / "store.db"
    marker = tmp_path / "external-job"
    code = """
import os, sys
from pathlib import Path
from test_durable_plans import fresh, SQLitePlanStore, FakeDriver

class Crash(FakeDriver):
    def execute(self, step):
        if sys.argv[3] == "True":
            Path(sys.argv[2]).write_text(step.attempt_id)
        os._exit(73)

fresh(SQLitePlanStore(sys.argv[1]), Crash()).propose_plan("open project")
"""
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(str(p.resolve()) for p in (Path("tests"), Path("src"))),
    )
    child = subprocess.run([sys.executable, "-c", code, db, marker, str(dispatched)], env=env)
    assert 73 == child.returncode
    tools = fresh(SQLitePlanStore(db))
    assert "outcome_unknown" == records(tools.show_plan()["issues"])[0]["code"]
    attempt = present(tools.session.state).attempts[0]
    assert bool(attempt["issue"])

    if dispatched:
        assert attempt["id"] == marker.read_text()
    else:
        assert not marker.exists()

    question = record(tools.recheck_plan()["plan"])["question"]
    assert "confirm_retry" == question["kind"]
    assert not _driver_of(tools).executed


def test_wait_while_away(store: SQLitePlanStore | Backend) -> None:
    """Offer to resume when the expected external result arrives during absence."""
    before = fresh(store)
    before.session.start_plan(plan(Step("inspect", requires=frozenset({SAVED}))))
    reopened = fresh(store)
    token = present(store.load(CHAT)).token
    assert not reopened.session.reconcile(ObservedState())
    assert present(store.load(CHAT)).token == token
    reopened.session.reconcile(ObservedState(facts=frozenset({SAVED})))
    question = record(fresh(store).show_plan()["plan"])["question"]
    assert "resume_offer" == question["kind"]
    assert not _driver_of(reopened).executed


def test_exit_after_receipt(tmp_path: Path) -> None:
    """Recover a committed receipt even when the worker exits immediately."""
    path = tmp_path / "store.sqlite"
    code = """
import os, sys
from test_durable_plans import SQLitePlanStore, fresh

class ExitAfterCommit(SQLitePlanStore):
    def save(self, key, document, expected):
        token = super().save(key, document, expected)
        if self.load(key).read()["events"][-1]["operation"] == "verified":
            os._exit(74)
        return token

fresh(ExitAfterCommit(sys.argv[1])).propose_plan("open project")
"""
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(str(p.resolve()) for p in (Path("tests"), Path("src"))),
    )
    child = subprocess.run([sys.executable, "-c", code, path], env=env)
    assert 74 == child.returncode
    reopened = fresh(SQLitePlanStore(path))
    assert present(reopened.session.state).steps[0].done
    reopened.session.advance()
    assert not _driver_of(reopened).executed


def test_read_cards_without_hydrating_a_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read visible summaries and history without opening full sessions."""
    store = SQLitePlanStore(tmp_path / "paged.db")
    book = durable_book(store, FakeDriver())
    plans = [book.propose("open project")["plan"] for _ in range(6)]
    monkeypatch.setattr(store, "load", lambda *_: pytest.fail("Loaded a plan"))
    cold = durable_book(store, FakeDriver())
    slots = tuple(record(p)["id"] for p in plans[:5])
    assert tuple(p["id"] for p in cold.summaries(slots=slots)) == slots
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert record(cold.history(slots[0], "steps")[0])["id"] == record(plans[0])["steps"][0]["id"]
    assert 1 == record(cold.history(slots[0], "revisions")[0])["completed_count"]
    assert 1 == len(cold.history(slots[0], "events", limit=1))


def test_sparse_update_keeps_unrelated_rows(tmp_path: Path) -> None:
    """Write the changed step without rewriting unrelated definitions or progress."""

    class CountingStore(SQLitePlanStore):
        changed: set[tuple[str, str]]

        def commit(
            self,
            key: Conversation,
            expected: str | None,
            changes: Iterable[tuple[tuple[str, str], bytes | None]],
        ) -> str:
            changes = tuple(changes)
            self.changed.update(row for row, _ in changes)

            return super().commit(key, expected, changes)

    store = CountingStore(tmp_path / "sparse.db")
    store.changed = set()
    tools = fresh(store)
    tools.session.tracker.stepwise = True
    tools.session.start_plan(plan(*([SUBMIT] * 50)))
    tools.session.checkpoint()
    store.changed.clear()
    tools.session.advance()
    assert not any(table == "plan_steps" for table, _ in store.changed)
    assert ["000000000000:000000000001"] == [
        key for table, key in store.changed if table == "revision_steps"
    ]
    assert fresh(store).show_plan() == tools.show_plan()


def test_lost_reply_and_versions(store: SQLitePlanStore | Backend) -> None:
    """Recover a lost reply by operation ID and reject stale decisions."""
    driver = FakeDriver()
    first = durable_book(store, driver)
    plan = record(first.propose("open project", "request-1")["plan"])
    slot = plan["id"]
    known = first.versions()[slot]
    second = durable_book(store, driver)
    assert second.propose("open project", "request-1")["plan"] == plan
    args = (slot, 0, "continue_at_step", {"step": 1}, known, "request-2")
    question = record(second.command(*args)["plan"])["question"]
    assert record(first.command(*args)["plan"])["question"] == question
    assert first.versions()[slot] != known
    stale = first.command(slot, 0, "answer_plan", {"yes": True}, known)
    assert "stale_state" == records(stale["issues"])[0]["code"]
    assert 1 == len(driver.executed)


def test_other_worker_publishes_version(tmp_path: Path) -> None:
    """Notify an MCP subscriber after another worker commits a plan."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book
    from mcp_resources import next_change, read

    db = tmp_path / "versions.db"
    first = durable_book(SQLitePlanStore(db), FakeDriver())
    second = durable_book(SQLitePlanStore(db), FakeDriver())
    uri = "clew://plans/versions"
    server = MCPServer("scoped")
    register_book(server, first)

    async def exercise() -> None:
        async with (
            Client(server) as client,
            client.listen(resource_subscriptions=[uri]) as updates,
        ):
            plan = record(second.propose("open project")["plan"])
            await next_change(updates, uri)
            assert (await read(client.read_resource, uri))[plan["id"]] == second.versions()[
                plan["id"]
            ]

    asyncio.run(exercise())


def test_fork_after_dispatch(tmp_path: Path) -> None:
    """Copy an existing receipt while giving each branch an independent decision."""
    driver = FakeDriver()
    store = SQLitePlanStore(tmp_path / "fork.db")
    book = durable_book(store, driver)
    original = record(record(book.propose("open project")["plan"]))
    pid = original["id"]
    question = record(book.open(pid).continue_at_step(1)["plan"])["question"]
    branch = book.fork("one", (pid,))[pid]
    assert book.fork("one", (pid,))[pid] == branch
    other = book.open(branch)
    assert record(other.show_plan()["plan"])["id"] == branch
    copied = record(other.show_plan()["plan"])["question"]
    assert copied["id"] != question["id"]
    assert present(other.session.state).attempts == present(book.open(pid).session.state).attempts
    other.answer_plan(False, copied["id"])
    assert record(book.open(pid).show_plan()["plan"])["question"] == question
    assert 1 == len(driver.executed)


def test_fork_before_submission(tmp_path: Path) -> None:
    """Prevent two pending branches from submitting the same work."""
    store = SQLitePlanStore(tmp_path / "fork.db")
    driver = FakeDriver()

    def factory(pid: str) -> PlanTools:
        tools = fresh(store, driver, key=replace(CHAT, slot=pid))

        if not tools.session.proposal and not tools.session.state:
            tools.configure_auto_run(0)

        return tools

    book = PlanBook(factory, store=store, conversation=CHAT)
    pid = record(book.propose("open project")["plan"])["id"]
    branch = book.fork("two", (pid,))[pid]
    book.open(pid).approve_plan(run_through=True)
    other = book.open(branch)
    other.approve_plan(run_through=True)
    assert 1 == len(driver.executed)
    assert present(other.session.state).attempts[0]["id"] == driver.executed[0].attempt_id
    assert "outcome_unknown" == records(other.show_plan()["issues"])[0]["code"]


def test_one_corrupt_step_is_local(tmp_path: Path) -> None:
    """Report a damaged step without disabling unrelated plans."""
    store = SQLitePlanStore(tmp_path / "damage.db")
    driver = FakeDriver()
    book = durable_book(store, driver)
    one, two = [book.propose("open project")["plan"] for _ in range(2)]

    with store.connection() as db:
        db.execute("UPDATE revision_steps SET payload=? WHERE slot=?", (b"bad", record(one)["id"]))

    cold = durable_book(store, driver)
    result = cold.command(record(one)["id"], 0, "show_plan")
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert "damaged_step" == records(result["issues"])[0]["code"]
    assert 1 == record(result["plan"])["damaged_step"]
    assert cold.open(record(two)["id"]).show_plan()["plan"] == two
    assert 2 == len(driver.executed)


def _saved_plan_key(store: SQLitePlanStore) -> tuple[Conversation, str]:
    """Save one plan and return its storage key and current token."""
    book = durable_book(store, FakeDriver())
    plan = record(book.propose("open project")["plan"])
    key = replace(CHAT, slot=plan["id"])
    token = present(store.load(key)).token

    return key, token


def test_migration_and_cleanup(tmp_path: Path) -> None:
    """Verify a migrated copy and keep cleanup previews read-only."""
    source, target = tmp_path / "source.db", tmp_path / "copy.db"
    store = SQLitePlanStore(source)
    key, token = _saved_plan_key(store)
    assert not store.cleanup(key, token)["previews"]
    assert present(store.load(key)).token == token
    assert 1 == SQLitePlanStore.migrate(source, target)

    with pytest.raises(FileExistsError):
        SQLitePlanStore.migrate(source, target)

    assert present(SQLitePlanStore(target).load(key)).read() == present(store.load(key)).read()


def test_saved_wait_lookup(tmp_path: Path) -> None:
    """Find saved waits by exact result within the correct owner's chat."""
    store = SQLitePlanStore(tmp_path / "offline.db")
    book = durable_book(store, FakeDriver())
    key = replace(CHAT, slot="waiting")
    tools = fresh(store, key=key)
    tools.session.start_plan(plan(Step("inspect", requires=frozenset({SAVED}))))
    assert ("waiting",) == book.waiting(SAVED)
    assert not store.waiting(Conversation("bob", CHAT.chat), SAVED)
    fresh(store, key=key).session.reconcile(ObservedState(facts=frozenset({SAVED})))
    assert not book.waiting(SAVED)


def test_lazy_view(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read one saved view without loading the entire workflow."""

    class Screen(Views):
        def capture(self) -> dict[str, object]:
            return {"views": self.saved.copy()}

        def reopen(self, data: object) -> None:
            self.saved = record(data)["views"]

    store = SQLitePlanStore(tmp_path / "views.db")
    key = replace(CHAT, slot="P")
    screen = Screen()
    tools = fresh(store, key=key, host_state=screen, views=screen)
    tools.propose_plan("open project")
    monkeypatch.setattr(store, "load", lambda *_: pytest.fail("Full document read"))
    assert "start" == durable_book(store, FakeDriver()).snapshot("P", 0, -1)


def test_python_mcp_race(tmp_path: Path) -> None:
    """Commit only one answer when Python and MCP clients race."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    path = tmp_path / "race.db"
    driver = FakeDriver()
    first = durable_book(SQLitePlanStore(path), driver)
    second = durable_book(SQLitePlanStore(path), driver)
    plan = record(first.propose("open project")["plan"])
    pid = plan["id"]
    question = record(first.open(pid).continue_at_step(1)["plan"])["question"]
    version = first.versions()[pid]
    second.open(pid)
    answer = {"yes": True, "question_id": question["id"]}
    server = MCPServer("server")
    register_book(server, second)

    async def exercise() -> None:
        async with Client(server) as client:
            response, local = await asyncio.gather(
                client.call_tool(
                    "plan_command",
                    {
                        "plan_id": pid,
                        "revision": 0,
                        "action": "answer_plan",
                        "arguments": answer,
                        "state_version": version,
                    },
                ),
                asyncio.to_thread(first.command, pid, 0, "answer_plan", answer, version),
            )
            assert "rejected" in (response.structured_content["outcome"], local["outcome"])

    asyncio.run(exercise())
    assert 2 == len(driver.executed)


def _fork_at_message(book: PlanBook, driver: FakeDriver, pid: str) -> str:
    """Check forks taken at and after a linked message, returning the earlier one."""
    linked = book.link(pid, "message-1")
    assert book.link(pid, "message-1") == linked
    question = record(book.open(pid).continue_at_step(1)["plan"])["question"]
    fork = book.fork("fork", (pid,), messages={pid: "message-1"})[pid]
    assert "done" == record(book.open(fork).show_plan()["plan"])["status"]
    latest = book.fork("with-history", (pid,))[pid]
    assert "done" == book.summaries(slots=(latest,), positions=(0,))[0]["status"]
    assert record(book.open(pid).show_plan()["plan"])["question"] == question
    assert 1 == len(driver.executed)

    return fork


def test_message_fork_and_revoked_access(tmp_path: Path) -> None:
    """Fork at the linked message and enforce revoked access on cached plans."""
    driver = FakeDriver()
    store = SQLitePlanStore(tmp_path / "message.db")
    book = durable_book(store, driver)
    pid = record(book.propose("open project")["plan"])["id"]
    fork = _fork_at_message(book, driver, pid)
    authorized = True
    other = PlanBook(book.factory, store=store, conversation=CHAT, authorize=lambda: authorized)
    other.open(fork)
    authorized = False
    assert "plan_unavailable" == records(other.command(fork, 0, "show_plan")["issues"])[0]["code"]

    with pytest.raises(PermissionError):
        other.history(fork, "steps")


@pytest.mark.parametrize("stepwise", [False, True])
def test_reopen_manual_step_after_pause(store: SQLitePlanStore | Backend, stepwise: bool) -> None:
    """Recover a manual step after a pause in either playback mode."""
    driver = FakeDriver()

    def restart() -> PlanTools:
        planner = setup([OPEN, CONFIRM])[0].session.planner

        return PlanTools(
            Session(
                planner,
                PlanTracker(driver, stepwise=stepwise),
                FakeGapFiller(driver),
                store=store,
                conversation=CHAT,
            )
        )

    tools = restart()
    tools.configure_auto_run(2)
    result = tools.propose_plan("open project then confirm project")
    assert record(result["plan"])["requires_user_input"]
    paused = restart()
    paused.session.turn(Turn.PAUSE)
    driver.user(add=[CONFIRMED], show=["another-view"])
    restored = restart()
    restored.session.turn(Turn.RESUME)
    assert "done" == record(restart().show_plan()["plan"])["status"]
    assert ["open"] == [step.id for step in driver.executed]


def test_pending_gap_round_trip(store: SQLitePlanStore | Backend) -> None:
    """Preserve a pending gap so the next worker can complete it."""
    template, driver = mixed_tools()

    def reopen() -> PlanTools:
        return PlanTools(
            Session(
                template.session.planner,
                PlanTracker(driver),
                template.session.filler,
                store=store,
                conversation=CHAT,
            )
        )

    proposal = reopen().propose_plan("open and export twice")
    again = reopen()
    assert again.show_plan()["plan"] == proposal["plan"]
    approved = again.approve_plan()
    after = reopen()
    assert after.show_plan()["plan"] == approved["plan"]
    assert after.show_plan()["issues"] == approved["issues"]
    assert 1 == len(driver.executed)


def test_independent_writers(tmp_path: Path) -> None:
    """Allow separate workers to update independent workflows."""
    path = tmp_path / "parallel.db"
    store = SQLitePlanStore(path)
    book = durable_book(store, FakeDriver())
    plans = [record(book.propose("open project")["plan"])["id"] for _ in range(3)]

    def review(slot: str) -> str:
        tools = durable_book(SQLitePlanStore(path), FakeDriver()).open(slot)
        identifier = record(tools.continue_at_step(1)["plan"])["question"]["id"]
        assert isinstance(identifier, str)

        return identifier

    with ThreadPoolExecutor(max_workers=3) as pool:
        answers = list(pool.map(review, plans))

    assert 3 == len(set(answers))
    assert all(summary["has_question"] for summary in book.summaries())


def test_sparse_history_matches_document_store(store: SQLitePlanStore | Backend) -> None:
    """Return consistent history pages across document and row storage."""
    book = durable_book(store, FakeDriver())
    plan = record(book.propose("open project")["plan"])
    pid = plan["id"]
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert record(book.history(pid, "steps")[0])["id"] == plan["steps"][0]["id"]
    assert book.history(pid, "attempts")
    assert book.summaries(slots=(pid,))[0]["has_question"] is False


def test_reopen_additive_and_required_changes(store: SQLitePlanStore | Backend) -> None:
    """Accept compatible additions but block execution on unknown required features."""
    driver = FakeDriver()
    book = durable_book(store, driver)
    pid = record(book.propose("open project")["plan"])["id"]
    key = replace(CHAT, slot=pid)
    saved = store.load(key)
    data = present(saved).read()
    record(data["formats"])["plan"] = "1.2.3"
    data["extra"] = "optional"
    token = store.save(key, json.dumps(data), present(saved).token)
    assert record(book.command(pid, 0, "show_plan")["plan"])["id"] == pid

    for change in (
        {"required_features": ["future"]},
        {"formats": {"plan": "2.0.0"}},
        {"format": "1.invalid"},
    ):
        token = store.save(key, json.dumps(data | change), token)
        result = book.command(pid, 0, "continue_at_step", {"step": 1})
        assert "incompatible_record" == records(result["issues"])[0]["code"]
        assert "unavailable" == record(result["plan"])["status"]

    assert 1 == len(driver.executed)


def test_parallel_branches_claim_one_submission(tmp_path: Path) -> None:
    """Give concurrent branches a single shared submission attempt."""
    path = tmp_path / "claims.db"
    store = SQLitePlanStore(path)
    driver = FakeDriver()

    def create(pid: str) -> PlanTools:
        tools = fresh(store, driver, key=replace(CHAT, slot=pid))
        tools.configure_auto_run(0)

        return tools

    book = PlanBook(create, store=store, conversation=CHAT)
    pid = record(book.propose("open project")["plan"])["id"]
    other = book.fork("parallel", (pid,))[pid]
    ready = Barrier(2)

    def run(slot: str) -> str:
        worker = durable_book(SQLitePlanStore(path), driver)
        tools = worker.open(slot)
        ready.wait(timeout=10)
        tools.approve_plan(run_through=True)

        return present(tools.session.state).attempts[0]["id"]

    with ThreadPoolExecutor(2) as pool:
        attempts = list(pool.map(run, (pid, other)))

    assert 1 == len(driver.executed)
    assert attempts == [driver.executed[0].attempt_id] * 2


def test_open_single_card_never_enumerates_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check one card's freshness without scanning every plan in the chat."""
    store = SQLitePlanStore(tmp_path / "single.db")
    driver = FakeDriver()
    book = durable_book(store, driver)
    pid = record(book.propose("open project")["plan"])["id"]
    version = book.versions()[pid]
    monkeypatch.setattr(store, "versions", lambda *_: pytest.fail("Scanned the chat"))
    second = durable_book(store, driver)

    for _ in range(2):
        assert (
            record(second.command(pid, 0, "show_plan", state_version=version)["plan"])["id"] == pid
        )

    [issue, *_] = records(second.command("missing", 0, "show_plan")["issues"])
    assert "plan_unavailable" == issue["code"]
    assert 1 == len(driver.executed)


@pytest.mark.parametrize(
    "table",
    [
        "plans",
        "plan_revisions",
        "execution_attempts",
        "events",
        "view_snapshots",
        "plan_steps",
    ],
)
def test_damaged_partition_cannot_dispatch(tmp_path: Path, table: str) -> None:
    """Block dispatch on damaged storage while keeping readable summaries available."""
    store = SQLitePlanStore(tmp_path / "damage.db")
    driver = FakeDriver()
    book = durable_book(store, driver)
    pid = record(book.propose("open project")["plan"])["id"]

    with store.connection() as db:
        assert db.execute(f"UPDATE {table} SET payload=? WHERE slot=?", (b"bad", pid)).rowcount

    cold = durable_book(store, driver)
    result = cold.command(pid, 0, "continue_at_step", {"step": 1})
    assert "damaged_plan" == records(result["issues"])[0]["code"]
    assert 1 == record(cold.history(pid, "steps")[0])["number"]
    assert 1 == len(driver.executed)


def test_mcp_lost_create_reply_then_python_resume(store: SQLitePlanStore | Backend) -> None:
    """Recover a lost MCP creation reply and continue once through Python."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    driver = FakeDriver()

    async def issue() -> dict[str, object]:
        server = MCPServer("worker")
        register_book(server, durable_book(store, driver))

        async with Client(server) as client:
            result = await client.call_tool(
                "create_plan",
                {
                    "request": "open project",
                    "operation_id": "same-request",
                },
            )

            return record(result.structured_content["plan"])

    asyncio.run(issue())
    restored = asyncio.run(issue())
    pid = restored["id"]
    assert isinstance(pid, str)
    tools = durable_book(store, driver).open(pid)
    assert tools.show_plan()["plan"] == restored
    assert record(tools.continue_at_step(1)["plan"])["question"]
    assert 1 == len(driver.executed)


def test_consistent_fork_and_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Abort a fork on concurrent changes and preserve receipts after source deletion."""
    store = SQLitePlanStore(tmp_path / "moving.db")
    driver = FakeDriver()
    book = durable_book(store, driver)
    ids = tuple(record(book.propose("open project")["plan"])["id"] for _ in range(2))
    original = store.fork_many

    def competing_update(
        source: Conversation,
        destination: Conversation,
        versions: Iterable[tuple[str, str]],
        documents: Iterable[tuple[str, str]],
    ) -> None:
        durable_book(store, driver).open(ids[1]).continue_at_step(1)
        original(source, destination, versions, documents)

    monkeypatch.setattr(store, "fork_many", competing_update)

    with pytest.raises(StaleConversation):
        book.fork("branch", ids)

    assert set(book.versions()) == set(ids)
    monkeypatch.setattr(store, "fork_many", original)
    mapping = book.fork("branch", ids)
    key = replace(CHAT, slot=ids[0])
    store.delete(key, present(store.version(key)))
    assert "plan_unavailable" == records(book.command(ids[0], 0, "show_plan")["issues"])[0]["code"]
    assert present(book.open(mapping[ids[0]]).session.state).attempts
    assert 2 == len(driver.executed)


def test_three_days_away_and_changed_membership(store: SQLitePlanStore | Backend) -> None:
    """Recheck expired access and recover the pending decision after a new login."""
    driver = FakeDriver()
    active = durable_book(store, driver)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    expires = now + timedelta(hours=12)
    member = True

    def login() -> PlanBook:
        return PlanBook(
            active.factory,
            store=store,
            conversation=CHAT,
            authorize=lambda: now < expires and member,
        )

    old = login()
    plan = record(old.propose("open project")["plan"])
    pid = plan["id"]
    decision = record(old.open(pid).continue_at_step(1)["plan"])["question"]
    now += timedelta(days=3)
    assert "plan_unavailable" == records(old.command(pid, 0, "show_plan")["issues"])[0]["code"]
    expires = now + timedelta(hours=12)
    member = False

    with pytest.raises(PermissionError):
        login().summaries()

    member = True
    assert record(login().open(pid).show_plan()["plan"])["question"] == decision
    assert 1 == len(driver.executed)


def test_mixed_card_page(store: SQLitePlanStore | Backend, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep mixed current, historical and unavailable cards in caller order."""
    driver = FakeDriver()
    book = durable_book(store, driver)
    pid, other = [record(book.propose("open project")["plan"])["id"] for _ in range(2)]
    book.link(pid, "first")
    book.open(pid).continue_at_step(1)

    if isinstance(store, SQLitePlanStore):
        monkeypatch.setattr(store, "load", lambda *_: pytest.fail("Read a whole plan"))

    cold = durable_book(store, driver)
    selections = (other, pid, pid, "missing", other)
    cards = cold.summaries(slots=selections, positions=(None, 0, None, None, 10))
    assert tuple(c["id"] for c in cards) == selections
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert not cards[1]["has_question"] and cards[2]["has_question"]
    assert ["unavailable", "unavailable"] == [c["status"] for c in cards[3:]]
    assert 2 == len(driver.executed)

    with pytest.raises(ValueError):
        cold.summaries(slots=selections, positions=(1,))


@pytest.mark.parametrize("mode", ["memory", "sqlite", "host"])
def test_two_mcp_clients_reconnect_in_reverse_order(tmp_path: Path, mode: str) -> None:
    """Restore the same repeat question across two reconnected MCP clients."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    backend = Backend() if mode == "host" else None
    service = FakeDriver()
    submit = replace(SUBMIT, action="Submit review", phrases=("submit review",))

    def server() -> MCPServer[None]:
        store = SQLitePlanStore(tmp_path / "clients.db") if mode == "sqlite" else backend

        def create(pid: str) -> PlanTools:
            key = replace(CHAT, slot=pid) if store else None
            tools = fresh(store, service, key=key, steps=(submit,))

            if not tools.session.proposal and not tools.session.state:
                tools.configure_auto_run(0)

            return tools

        endpoint: MCPServer[None] = MCPServer("review")
        register_book(endpoint, PlanBook(create, store=store, conversation=CHAT if store else None))

        return endpoint

    async def call(client: Client, name: str, **arguments: object) -> dict[str, object]:
        result = await client.call_tool(name, arguments)
        assert not result.is_error, result.content

        return record(result.structured_content)

    async def run() -> None:
        first = server()

        async with Client(first) as direct, Client(first) as assistant:
            created = await call(direct, "create_plan", request="submit review")
            plan = record(created["plan"])
            assert "proposal" == plan["phase"]
            ref = {"plan_id": plan["id"], "revision": plan["revision"]}
            shown = await call(assistant, "plan_command", **ref, action="show_plan")
            assert shown["plan"] == plan
            await call(
                direct,
                "plan_command",
                **ref,
                action="approve_plan",
                arguments={"run_through": True},
            )
            repeat = await call(
                assistant, "plan_command", **ref, action="continue_at_step", arguments={"step": 1}
            )
            assert 1 == len(service.executed)
            job_id = service.executed[0].attempt_id
            question = record(repeat["plan"])["question"]["id"]

        del first, direct, assistant
        second = server()

        async with Client(second) as assistant, Client(second) as direct:
            cards = records((await call(assistant, "list_plans"))["plans"])

            if mode == "memory":
                assert not cards

                return

            assert len(cards) == 1 and cards[0]["id"] == plan["id"]
            current = await call(direct, "plan_command", **ref, action="show_plan")
            assert current["plan"] == repeat["plan"]
            history = await call(assistant, "plan_history", plan_id=plan["id"], section="attempts")
            assert job_id and job_id in str(history)
            answer = dict(ref, action="answer_plan", state_version=cards[0]["state_version"])
            await call(
                assistant,
                "plan_command",
                **answer,
                arguments={"yes": False, "question_id": question},
            )
            stale = await call(
                direct, "plan_command", **answer, arguments={"yes": True, "question_id": question}
            )
            assert "stale_state" == records(stale["issues"])[0]["code"]
            assert 1 == len(service.executed)

    asyncio.run(run())
