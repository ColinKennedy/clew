"""Exercise optional child-chat publication through the MCP transport."""

import asyncio
import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from clew.workflows import SessionHooks
from test_session_hooks import Chats


def test_mcp_fork_tool_is_opt_in(tmp_path: Path) -> None:
    """An ordinary plan server exposes only the existing same-chat fork operation."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    server: MCPServer[None] = MCPServer("ordinary")
    register_book(server, Chats(tmp_path / "plans.db").book("parent"))
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "fork_plans" in names and "complete_session_fork" not in names


def test_mcp_child_is_host_verified_and_retryable(tmp_path: Path) -> None:
    """Complete a real child with stable IDs and reject unrelated conversations."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    host = Chats(tmp_path / "plans.db")
    pid = host.propose()
    host.hooks.on_message("parent", "m", [pid])
    host.copied = [(pid, "m")]
    server: MCPServer[None] = MCPServer("branch")
    register_book(server, host.book("parent"), session_hooks=host.hooks)
    name = "complete_session_fork"

    async def exercise() -> None:
        tool = next(t for t in await server.list_tools() if t.name == name)
        assert {"child_session_id"} == set(tool.input_schema["properties"])
        rejected = await server.call_tool(name, {"child_session_id": "unrelated"})
        assert hasattr(rejected, "structured_content")
        refusal = rejected.structured_content
        assert refusal and refusal["outcome"] == "rejected"
        assert "fork_unavailable" == refusal["issues"][0]["code"]
        assert host.cards is None

        async with Client(server) as client:
            for _ in range(2):
                result = await client.call_tool(name, {"child_session_id": "child"})
                assert hasattr(result, "structured_content")
                body = result.structured_content
                assert body and body["outcome"] == "applied"
                assert {"plans": host.cards} == body["result"]

    asyncio.run(exercise())
    [child] = host.book("child").versions()
    assert {pid: child} == host.cards
    assert not host.driver.executed


def test_mcp_storage_failure_keeps_provider_details_private(tmp_path: Path) -> None:
    """Tell the caller to retry the existing child without exposing storage errors."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.server import MCPServer

    from clew.mcp_server import register_book

    host = Chats(tmp_path / "plans.db")

    def offline(chat: str, mapping: Mapping[str, str]) -> None:
        raise ConnectionError("secret host configuration")

    hooks = SessionHooks(host.book, host.references, offline)
    server: MCPServer[None] = MCPServer("offline")
    register_book(server, host.book("parent"), session_hooks=hooks)
    result = asyncio.run(server.call_tool("complete_session_fork", {"child_session_id": "child"}))
    assert hasattr(result, "structured_content")
    body = result.structured_content
    assert body and "secret" not in json.dumps(body)
    assert "fork_pending" == body["issues"][0]["code"]
