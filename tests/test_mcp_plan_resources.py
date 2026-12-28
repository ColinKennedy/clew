"""Real SDK clients share one plan but subscribe and disconnect independently."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present, record

if TYPE_CHECKING:
    from pathlib import Path

    from mcp.client.subscriptions import Subscription


import asyncio
import json

import pytest

from clew import AuthoringTools, PlanTools
from test_external_waits import SAVED, waiting_session
from test_recovery_contract import Host, tools_for
from test_reentry import Host as WaitingHost

pytest.importorskip("mcp")
from mcp.client import Client
from mcp.server import MCPServer
from mcp.shared.subscriptions import ResourceUpdated
from mcp.types import TextResourceContents

from clew.mcp_server import build_server, register_planning

STATUS = "clew://plan/status"
CURRENT = "clew://plan/current"


async def read(client: Client, uri: str) -> dict[str, object]:  # colint: ignore[API-002]  # noqa: E501 - calling the object is this function's job
    (item,) = (await client.read_resource(uri)).contents
    assert item.uri == uri and item.mime_type == "application/json"
    assert isinstance(item, TextResourceContents)
    return record(json.loads(item.text))


async def next_change(stream: Subscription, uri: str) -> None:
    assert await asyncio.wait_for(anext(stream), 5) == ResourceUpdated(uri=uri)


def test_manual_progress_publishes_the_committed_card_before_the_cursor_moves(
    tmp_path: Path,
) -> None:
    """Notify readers of committed manual progress even when the cursor stays put."""
    from dataclasses import replace

    from clew.persistence import SQLitePlanStore
    from fakes import FakeDriver
    from test_durable_plans import CHAT, durable_book, fresh
    from test_short_plan_auto_run import CONFIRM, CONFIRMED, OPEN, OPENED

    path = tmp_path / "progress.db"
    driver = FakeDriver()
    key = replace(CHAT, slot="review-1")
    steps = (OPEN, replace(CONFIRM, requires=frozenset()))
    tools = fresh(SQLitePlanStore(path), driver, key=key, steps=steps)
    tools.session.tracker.stepwise = True
    tools.session.next_plan_id = key.slot
    tools.propose_plan("open project then confirm project")
    tools.approve_plan(run_through=False)
    server = build_server(AuthoringTools(), plan=tools)
    reader = durable_book(SQLitePlanStore(path), FakeDriver())

    async def exercise() -> None:
        async with (
            Client(server) as client,
            client.listen(resource_subscriptions=[CURRENT]) as changes,
        ):
            before = await read(client, STATUS)
            attempts = reader.history(key.slot, "attempts")
            driver.user(add=[CONFIRMED])
            tools.external_update()
            await next_change(changes, CURRENT)
            assert await read(client, STATUS) == before
            assert await read(client, CURRENT) == reader.open(key.slot).show_plan()
            assert 1 == reader.summaries()[0]["completed_count"]
            assert [
                "pending",
                "verified",
            ] == [record(s)["progress"] for s in reader.history(key.slot, "steps")]
            assert reader.history(key.slot, "attempts") == attempts
            driver.user(add=[OPENED])
            tools.external_update()
            await next_change(changes, CURRENT)
            assert "done" == record(reader.open(key.slot).plan_status()["plan"])["status"]
            assert 2 == reader.summaries()[0]["completed_count"]
            assert reader.history(key.slot, "attempts") == attempts
            assert not driver.executed

    asyncio.run(exercise())


async def disconnected(tools: PlanTools) -> None:
    async with asyncio.timeout(5):
        while tools._listeners:
            await asyncio.sleep(0.01)


def test_clients_subscribe_to_different_reads_and_disconnect() -> None:
    """Keep resource subscriptions independent across clients and disconnects."""
    host = Host()
    updates: list[dict[str, object]] = []
    tools = PlanTools(tools_for(host).session, on_status=updates.append)
    tools.configure_auto_run(0)
    server = build_server(AuthoringTools(), plan=tools)

    async def exercise() -> None:
        async with Client(server) as first, Client(server) as second:
            assert present(first.server_capabilities.resources).subscribe
            resources = (await first.list_resources()).resources
            assert {STATUS, CURRENT} == {r.uri for r in resources if r.description}
            async with (
                first.listen(resource_subscriptions=[STATUS]) as status,
                second.listen(resource_subscriptions=[CURRENT]) as current,
            ):
                assert await read(first, STATUS) == tools.plan_status()
                assert await read(second, CURRENT) == tools.show_plan()
                await first.call_tool("propose_plan", {"request": "send"})
                await next_change(status, STATUS)
                await next_change(current, CURRENT)
                assert await read(first, STATUS) == updates[-1]
                assert await read(second, CURRENT) == tools.show_plan()
                assert "steps" not in record(updates[-1]["plan"])

                # A preference only affects the full plan. A read changes neither resource.
                pending = asyncio.create_task(anext(status))
                await second.call_tool(
                    "configure_auto_continue",
                    {"auto_continue_after_wait": True},
                )
                await next_change(current, CURRENT)
                assert not pending.done()
                assert 1 == len(updates)
                await first.call_tool("approve_plan", {})
                assert await asyncio.wait_for(pending, 5) == ResourceUpdated(uri=STATUS)
                await next_change(current, CURRENT)
                assert "done" == record((await read(first, STATUS))["plan"])["status"]
                assert 1 == len(host.calls)
            await disconnected(tools)
            await second.call_tool("continue_at_step", {"step": 1})
            assert "confirm_repeat" == record(record(updates[-1]["plan"])["question"])["kind"]
            assert 1 == len(host.calls)

    asyncio.run(exercise())


def test_external_update_from_another_thread_and_resubscribe() -> None:
    """Deliver cross-thread updates and restore subscriptions after reconnecting."""
    host = WaitingHost()
    tools = PlanTools(waiting_session(host, "save"))
    server = MCPServer(name="embedded")
    register_planning(server, tools)

    async def exercise() -> None:
        async with Client(server) as client:
            async with client.listen(resource_subscriptions=[STATUS]) as stream:
                assert "waiting" == record((await read(client, STATUS))["plan"])["status"]
                pending = asyncio.create_task(anext(stream))
                await asyncio.to_thread(tools.external_update)
                await client.call_tool("plan_status", {})
                assert not pending.done()
                host.facts.add(SAVED)
                await asyncio.to_thread(tools.external_update)
                assert await asyncio.wait_for(pending, 5) == ResourceUpdated(uri=STATUS)
                question = record((await read(client, STATUS))["plan"])["question"]
                assert "resume_offer" == record(question)["kind"]
            await disconnected(tools)
            async with client.listen(resource_subscriptions=[STATUS, CURRENT]) as both:
                assert await read(client, STATUS) == tools.plan_status()
                await client.call_tool("answer_plan", {"yes": False})
                async with asyncio.timeout(5):
                    assert {await anext(both), await anext(both)} == {
                        ResourceUpdated(uri=STATUS),
                        ResourceUpdated(uri=CURRENT),
                    }
            await disconnected(tools)
            assert "execute" not in host.calls

    asyncio.run(exercise())


def test_plain_clients_keep_tools_and_authoring_has_no_plan_resources() -> None:
    """Keep tools available without subscriptions and omit plan resources for authors."""

    async def exercise() -> None:
        authoring = build_server(AuthoringTools())
        assert [] == await authoring.list_resources()
        legacy = tools_for(Host())
        assert [] == await build_server(AuthoringTools(), plan=legacy).list_resources()
        tools = PlanTools(legacy.session)
        server = build_server(AuthoringTools(), plan=tools)
        async with Client(server, mode="legacy") as client:
            assert not present(client.server_capabilities.resources).subscribe
            result = await client.call_tool("plan_status", {})
            assert result.structured_content == tools.plan_status()
            assert await read(client, STATUS) == tools.plan_status()
            assert not tools._listeners

    asyncio.run(exercise())
