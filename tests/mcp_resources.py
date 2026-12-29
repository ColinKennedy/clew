"""Shared checks for MCP plan resources."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

from mcp.shared.subscriptions import ResourceUpdated
from mcp.types import TextResourceContents

from checks import record

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from mcp.client.subscriptions import Subscription
    from mcp.types import ReadResourceResult

STATUS = "clew://plan/status"
CURRENT = "clew://plan/current"


async def read(
    read_resource: Callable[[str], Awaitable[ReadResourceResult]], uri: str
) -> dict[str, object]:
    """Read a JSON resource and return its contents."""
    (item,) = (await read_resource(uri)).contents
    assert item.uri == uri and item.mime_type == "application/json"
    assert isinstance(item, TextResourceContents)

    return record(json.loads(item.text))


async def next_change(stream: Subscription, uri: str) -> None:
    """Wait for the next event and check that it reports this resource."""
    assert await asyncio.wait_for(anext(stream), 5) == ResourceUpdated(uri=uri)
