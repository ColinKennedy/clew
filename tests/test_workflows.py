"""Tests for running several plans side by side in a plan book."""

from __future__ import annotations

import asyncio

import pytest

from checks import record
from clew import PlanTools
from clew.workflows import PlanBook
from test_recovery_contract import Host, tools_for


def make_book(host: Host) -> PlanBook:
    """Build a plan book whose tools never auto-run."""
    def factory(_: str) -> PlanTools:
        tools = PlanTools(tools_for(host).session)
        tools.configure_auto_run(0)

        return tools

    return PlanBook(factory)


# wanna-split: ignore[WS204]  # these assertions are what the test checks.
def test_independent_selection() -> None:
    """Address each plan independently and reject stale versions."""
    host = Host()
    book = make_book(host)
    assert [] == book.summaries()
    first, second = [record(book.propose("send")["plan"]) for _ in range(2)]
    assert record(first)["id"] != second["id"]
    assert record(first)["steps"][0]["id"] != second["steps"][0]["id"]
    assert "rejected" == book.command(record(first)["id"], 42, "approve_plan")["outcome"]
    book.command(record(first)["id"], first["revision"], "approve_plan")
    assert book.open(record(second)["id"]).show_plan()["plan"] == second
    assert book.summaries(1, 1)[0]["id"] == record(second)["id"]


def test_mcp_book() -> None:
    """Exercise plan selection through an in-process MCP client."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    book = make_book(Host())
    server = MCPServer("test")
    register_book(server, book)

    async def exercise() -> None:
        async with Client(server) as client:
            created = await client.call_tool("create_plan", {"request": "send"})
            plan = created.structured_content["plan"]
            assert plan == book.open(plan["id"]).show_plan()["plan"]
            listed = await client.call_tool("list_plans", {})
            assert listed.structured_content["plans"] == book.summaries()
            result = await client.call_tool(
                "plan_command",
                {
                    "plan_id": plan["id"],
                    "revision": plan["revision"],
                    "action": "show_plan",
                },
            )
            assert result.structured_content["plan"] == plan

    asyncio.run(exercise())
