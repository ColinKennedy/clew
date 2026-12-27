"""Always create fresh sessions and drivers at persistence boundaries."""

from dataclasses import replace
from uuid import uuid4

import pytest

from clew import PlanTools, PlanTracker
from clew.persistence import Conversation, SavedConversation, SQLitePlanStore, StaleConversation
from clew.session import Session
from fakes import FakeDriver, FakeGapFiller
from test_short_plan_auto_run import CONFIRM, OPEN, setup

CHAT = Conversation("alice", "review")
SUBMIT = replace(OPEN, id="submit", repeatable=False, results_in=frozenset(),
                 repeat_message="Already submitted.", repeat_confirm="Submit again",
                 repeat_confirm_tip="Create another job.")


class Backend:
    """Example of the independent host contract used in the same tests as SQLite."""

    def __init__(self):
        self.rows = {}

    def list_chats(self, owner):
        return tuple(sorted(k.chat for k in self.rows if k.owner == owner))

    def list_slots(self, key, offset, limit):
        return tuple(k.slot for k in self.rows if k.owner == key.owner and k.chat == key.chat
                     and k.slot)[offset:offset+limit]

    def load(self, key):
        return self.rows.get(key)

    def save(self, key, document, expected):
        current = self.load(key)
        if (current.token if current else None) != expected:
            raise StaleConversation
        row = SavedConversation(uuid4().hex, document)
        self.rows[key] = row
        return row.token

    def delete(self, key, expected):
        if not self.load(key) or self.load(key).token != expected:
            raise StaleConversation
        del self.rows[key]


@pytest.fixture(params=["sqlite", "host"])
def store(request, tmp_path):
    if request.param == "host":
        return Backend()
    return SQLitePlanStore(tmp_path / "plans.db")


def fresh(store, driver=None, *, key=CHAT, steps=(SUBMIT,), **kwargs):
    driver = driver or FakeDriver()
    planner = setup(steps)[0].session.planner
    return PlanTools(Session(
        planner, PlanTracker(driver), FakeGapFiller(driver), store=store, conversation=key,
        **kwargs,
    ))


def test_isolation_and_stale_delete(store):
    token = store.save(CHAT, "{}", None)
    assert store.list_chats("alice") == ("review",)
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


def test_auto_run_quiet_reopen_repeat_and_stale_answer(store):
    driver = FakeDriver()
    tools = fresh(store, driver)
    response = tools.propose_plan("open project")
    assert response["events"][0]["kind"] == "auto_started"
    original = response["plan"]
    assert original["id"] and original["steps"][0]["id"]
    assert original["status"] == "done" and len(driver.executed) == 1
    reopened = fresh(store, driver)
    assert reopened.show_plan()["plan"] == original
    assert reopened.plan_status()["plan"]["id"] == original["id"]
    question = reopened.continue_at_step(1)["plan"]["question"]
    assert question["kind"] == "confirm_repeat"
    first = fresh(store, driver)
    second = fresh(store, driver)
    assert first.show_plan()["plan"]["question"] == question
    assert len(driver.executed) == 1
    first.answer_plan(True, question["id"])
    with pytest.raises(StaleConversation):
        second.answer_plan(True, question["id"])
    assert len(driver.executed) == 2
    record = store.load(CHAT).read()
    attempts = [e["attempt_id"] for e in record["events"] if e["operation"] == "dispatch"]
    assert attempts == [s.attempt_id for s in driver.executed]


def test_proposal_denial_and_deleted_scenario(store):
    tools = fresh(store)
    tools.configure_auto_run(0)
    before = tools.propose_plan("open project")["plan"]
    restored = fresh(store, steps=(CONFIRM,))
    assert restored.show_plan()["plan"] == before
    restored.approve_plan()
    denied = restored.deny_plan()["plan"]
    assert denied["id"] == before["id"] and denied["phase"] == "denied"
    history = fresh(store)
    assert history.show_plan()["plan"] == denied
    result = history.reapprove_plan(denied["denied_plan"])
    assert result["plan"]["id"] == before["id"]
    assert result["plan"]["steps"][0]["id"] == before["steps"][0]["id"]
    another = history.propose_plan("open project")["plan"]
    assert another["id"] != before["id"] and another["phase"] == "proposal"
    assert store.load(CHAT).read()["archive"]


def test_bad_schema_and_cannot_write_before_dispatch(store):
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
    assert not tools.session.tracker.driver.executed


def test_without_storage_is_ephemeral(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tools, _ = setup([OPEN])
    tools.propose_plan("open project")
    assert not list(tmp_path.iterdir())
    assert setup([OPEN])[0].session.state is None


def test_retained_occurrence_survives_revision(store):
    tools = fresh(store, steps=(OPEN, CONFIRM))
    original = tools.propose_plan("open project then confirm project")["plan"]
    revised = tools.revise_plan([2], note="only open", revised_intents=["open project"])["plan"]
    assert revised["id"] == original["id"]
    assert len(revised["steps"]) == 1
    assert revised["steps"][0]["id"] == original["steps"][0]["id"]
    assert fresh(store).show_plan()["plan"] == revised


def test_shutdown_cannot_overwrite_interrupted_dispatch(store):
    class Interrupted(FakeDriver):
        def execute(self, step):
            raise KeyboardInterrupt

    tools = fresh(store, Interrupted())
    with pytest.raises(KeyboardInterrupt):
        tools.propose_plan("open project")
    with pytest.raises(StaleConversation):
        tools.session.checkpoint()
    assert fresh(store).show_plan()["issues"][0]["code"] == "outcome_unknown"


def durable_book(store, driver):
    from clew.workflows import PlanBook

    def create(slot):
        return fresh(store, driver, key=replace(CHAT, slot=slot))

    return PlanBook(create, store=store, conversation=CHAT)


def test_new_worker_and_mixed_clients(store):
    import asyncio

    pytest.importorskip("mcp")
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    driver = FakeDriver()
    before = durable_book(store, driver)
    one, two = [before.propose("open project")["plan"] for _ in range(2)]
    assert len(driver.executed) == 2

    async def reconnect():
        server = MCPServer("reopened")
        register_book(server, durable_book(store, driver))
        async with Client(server) as client:
            result = await client.call_tool("list_plans", {})
            assert [p["id"] for p in result.structured_content["plans"]] == [one["id"], two["id"]]
            result = await client.call_tool("plan_command", {
                "plan_id": one["id"], "revision": one["revision"],
                "action": "continue_at_step", "arguments": {"step": 1},
            })
            return result.structured_content["plan"]["question"]

    question = asyncio.run(reconnect())
    after = durable_book(store, driver)
    reopened = after.open(one["id"])
    assert reopened.show_plan()["plan"]["question"] == question
    reopened.answer_plan(False, question["id"])
    assert after.open(two["id"]).show_plan()["plan"] == two
    assert len(driver.executed) == 2
