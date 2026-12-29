# Connect chat sessions and forks

[Adopter guide](README.md) · [Host reference](README.md#host-reference)

[Session hooks](#register-host-session-hooks) · [ACP client](#connect-an-acp-client) · [MCP fork completion](#finish-a-chat-fork-over-mcp)

## Fork a chat and its plans

**When a user forks a chat, the host must also fork the Clew plans
the new chat can continue.** Copying messages alone leaves their cards
pointing at the original plans. An approval could advance the original
chat, or the new chat could fail to find the plan. Reopening the same
chat after sign-in uses its existing IDs and needs no fork.

Wire this into one shared session handler so every entry point, including
keyboard shortcuts and agent requests, follows the same steps.

1. At each branchable message, save the relevant plan checkpoints with
   `book.link(plan_id, message_id)` or MCP `link_plan`. Keep the mapping with
   the chat history. A plan can appear in many messages.
2. When the chat service creates a branch, retain the source and child chat
   IDs, the fork point and a unique operation ID. Select each plan in the
   copied history once. For an earlier fork, use the last linked message
   for each plan at or before the boundary. Exclude later plans. If a
   checkpoint is missing, explain that the plan cannot be restored there.
   Substituting today's state could show an approval that happened later.
3. For a nonempty selection, call `source.fork(..., destination=child)`
   as in [reopen.py](storage.md#reopen-a-workflow). Both books need the same owner
   and the same fork-capable store instance. Supply one `messages` entry
   per plan for a historical fork. Omit it to copy the current states.
   MCP `fork_plans` always targets its own chat. An MCP host creating a
   separate chat needs a server-side handler that can access both books.
4. Use the returned old-to-new plan IDs to rewrite the child cards.
   Load each copied card before enabling actions so it uses the new
   question IDs. The parent keeps its own IDs and progress. A copied
   submission retains its receipt. Forking never runs a step.

SQLite publishes the selected plans together. The chat service saves its
own data separately. If copying plans or saving the new links fails,
keep the child cards inactive and offer a retry. Reuse the child chat,
operation ID, selection and checkpoints. Retrying the Clew call after
a lost reply recovers the same IDs. Creating another chat would produce
another branch.

### Connecting a session provider

For a client that supports [ACP session forks](https://agentclientprotocol.com/rfds/session-fork),
handle the successful `session/fork` response where the client knows the
source session and receives the child ID. Map the requested cursor to the
host's message boundary. If the agent chose the boundary, check the copied
history before selecting checkpoints. An ACP cursor and a Clew message
ID belong to different systems.

Clew does not receive an automatic fork notification over MCP. If
the host can also fork outside the ACP client, route its session events
through the same handler. For example, [Pi extensions](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md#session_before_fork)
can capture the source at `session_before_fork` and finish on
`session_start` with reason `fork`. Persist the pending fork across the
extension reload. Copy plans only after the host confirms the fork.

## Register host session hooks

Use `clew.workflows.SessionHooks` for every chat entry point that can
create a branch. Register the callbacks once in your host. In the
[SQLite example](storage.md#reopen-a-workflow), `resolve` opens an authorized book for
the requested chat. `references` verifies the source and child relationship
and yields the **source** plan and message IDs in the order they appeared
in the copied transcript. Keep this original list for retries. `publish`
stores the mapped IDs on the child cards. In production, commit that
update and the child's ready status together.

| Event | Call | Effect |
|---|---|---|
| A message becomes branchable | `hooks.on_message(chat, message, changed_plan_ids)` | Retains one checkpoint per distinct plan. Retry the same message if a write fails. |
| A chat appears or reconnects | `hooks.on_resume(chat, visible_plan_ids)` | Reads up to 100 distinct card summaries. An empty list reads no plans. |
| The chat provider confirms a fork | `hooks.on_fork(source, child)` | Copies the last included checkpoint for each plan, publishes the ID mapping and returns it. |

The source and child chat IDs identify one fork. If publication fails,
call `on_fork` again with those IDs. A fresh worker can recover the same
copies. The host callbacks must be safe to retry. Reject unrelated chats
in `references`, even for the same owner. Return an empty iterable only
when the copied history really contains no plans.

[ACP session history](https://agentclientprotocol.com/protocol/v2/session-setup)
can restore chat messages. Replaying text must never invoke a previous
action. [MCP Apps view state](https://apps.extensions.modelcontextprotocol.io/api/interfaces/app.McpUiSetViewStateRequest.html)
can remember a presentation choice such as an expanded card when the
host supports it. Read approvals and progress from the plan store.
An external [MCP Task](https://tasks.extensions.modelcontextprotocol.io/specification/2026-07-28/tasks)
can expire. Save its ID with the host's receipt and verify the outcome
before resuming. An expired handle alone cannot justify another submission.

## Connect an ACP client

Register the [session hooks](#register-host-session-hooks) at the point
where your app wires its Agent Client Protocol (ACP) commands. Check the
agent's advertised capabilities before offering a fork or resume command.
Pass the bound Python methods to `clew.acp.wrap_fork` and
`clew.acp.wrap_resume` once. Use the returned callables for every entry
point. Clew leaves the original client untouched and requires no ACP
dependency of its own.

The example uses a small stand-in for the client's two async methods.
In the host, pass `client.fork_session` and either `client.load_session`
or `client.resume_session`. Use `cwd="/work"` and `session_id="chat-42"`
so it’s clear which chat to open. The Python SDK puts the folder first
when loading a chat and the chat ID first when resuming or forking one.
If Clew can’t read the method’s parameter names, you must supply
`session_id=` by name.

Clew forwards your options and returns the original reply. A fork reply
must include the new chat’s `session_id`.

```python acp_chat.py
"""Carry plan cards into a forked ACP chat."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Never

from clew.acp import wrap_fork, wrap_resume
from clew.persistence import Conversation, SQLitePlanStore
from clew.workflows import PlanBook, SessionHooks


@dataclass
class Reply:
    """The reply that carries a new session id."""

    session_id: str


async def fork_session(session_id: str, cwd: str) -> Reply:
    """Stand in for the agent's session fork."""
    assert session_id == "parent"
    return Reply("child")


async def resume_session(session_id: str, cwd: str) -> None:
    """Stand in for the agent's session resume."""
    assert session_id == "child"


def display(chat: str, cards: list[dict[str, object]]) -> None:
    """Check what the forked chat would show."""
    assert chat == "child" and cards == []


async def run(store: SQLitePlanStore) -> None:
    """Fork a chat and reopen the new one."""
    # This chat has no plan cards. Reopening it never creates a workflow.
    def unused(slot: str) -> Never:
        raise AssertionError(slot)

    def book(chat: str) -> PlanBook:
        return PlanBook(unused, store=store, conversation=Conversation("user", chat))

    def references(parent: str, child: str) -> list[tuple[str, str]]:
        if (parent, child) != ("parent", "child"):
            raise PermissionError("Unknown branch")
        return []

    published: dict[str, dict[str, str]] = {}
    hooks = SessionHooks(
        book, references, lambda child, ids: published.update({child: dict(ids)})
    )
    fork = wrap_fork(fork_session, hooks)
    resume = wrap_resume(resume_session, hooks, lambda chat: [], display)
    result = await fork(session_id="parent", cwd="/work")
    assert result.session_id in published
    await resume(session_id=result.session_id, cwd="/work")


with TemporaryDirectory() as folder:
    asyncio.run(run(SQLitePlanStore(Path(folder) / "chat.db")))
```

Storage, reference selection and publication run in a worker thread.
Supply thread-safe callbacks. The visible-ID and display callbacks run
on the caller's event loop after the provider returns. If replay finishes
later, refresh again with `on_resume` when the transcript is ready.

A rejected or cancelled provider call leaves the plans alone. If the
provider returns a child and linking fails, catch `clew.acp.ForkPending`.
Keep its `source` and `child` IDs with the pending branch and retry
`hooks.on_fork(error.source, error.child)` on a worker. Sending another
ACP fork request could create a second chat. If the connection drops
before a reply arrives, reconcile the provider's history first.

These wrappers observe only calls made through them. Session switches,
provider-native commands and deletions outside this path still need host
events. See [the ACP fork specification](https://agentclientprotocol.com/rfds/session-fork)
for capability negotiation and cursor semantics.

## Finish a chat fork over MCP

By default, `register_book(server, book)` exposes only same-chat branching
through `fork_plans`. To let a trusted client finish a separate chat fork,
call `register_book(server, book, session_hooks=hooks)` with the
[host's SessionHooks](#register-host-session-hooks). The setting accepts
a `SessionHooks` instance or `None` (the default) and applies for that
server registration. Register once per authenticated source conversation.
An MCP connection alone carries no notification that a chat was copied.

After the chat provider confirms a child, call `complete_session_fork`
with its required nonempty string `child_session_id`. The host must
verify that the current user may access both chats and that the child
actually came from this source. The server takes the source from the
registered book. The host supplies the retained message references.
The caller cannot choose another owner or override the copied history.

| Request or reply | Example |
|---|---|
| Tool arguments | `{"child_session_id":"budget-review"}` |
| Success | `{"outcome":"applied","plan":null,"events":[],"result":{"plans":{"old-id":"new-id"}},"issues":[]}` |
| Missing access or checkpoint | `{"outcome":"rejected","plan":null,"events":[],"result":{},"issues":[{"code":"fork_unavailable","details":{},"next":"ask_user","guidance":"Check chat access, parentage and retained message checkpoints."}]}` |
| Publication failed | `{"outcome":"rejected","plan":null,"events":[],"result":{},"issues":[{"code":"fork_pending","details":{},"next":"retry","guidance":"Keep child cards inactive. Retry linking the same child chat."}]}` |

After success, reconnect to the child's server and read its visible cards
with `list_plans`. After a failed write or lost reply, keep controls
inactive and repeat the call with the same child ID. This operation
never creates a chat or runs a step. Use one integration path per fork.
A host already using `wrap_fork` does not need the extra MCP call.
