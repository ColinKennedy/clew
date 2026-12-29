# Save and reopen plans

[Adopter guide](README.md) · [Host reference](README.md#host-reference)

Save **`reopen.py`** beside [`adopter.py`](chat.md#add-chat) and run `uv run python reopen.py`.

## Reopen a workflow

Use the planner and sample driver from the [file picker](README.md) to save a proposal. This example
creates two independent Python books with the same owner, chat and database
file. The second worker can show the first worker's plan without rerunning
the planner. The example also copies the plan to a [forked chat](forks.md#fork-a-chat-and-its-plans).
Use a persistent location in production. The temporary folder
only exists for the duration of this example.

```python reopen.py
"""Save plans so that they survive a restart and follow a fork."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from adopter import Help, planner
from clew import PlanTools, PlanTracker
from clew.persistence import Conversation, SQLitePlanStore
from clew.session import Session
from clew.workflows import PlanBook, SessionHooks
from files import FileList


def worker(store: SQLitePlanStore, chat_id: str) -> PlanBook:
    """Open the plan book for one chat over ``store``."""
    chat = Conversation("artist", chat_id)

    def open_workflow(slot: str) -> PlanTools:
        tracker = PlanTracker(FileList(), library=planner.lib, stepwise=True)
        session = Session(
            planner, tracker, Help(), store=store, conversation=replace(chat, slot=slot)
        )
        tools = PlanTools(session)
        if session.state is None and session.proposal is None:
            tools.configure_auto_run(0)
        return tools

    return PlanBook(open_workflow, store=store, conversation=chat)


with TemporaryDirectory() as folder:
    database = Path(folder) / "review.sqlite"
    first = worker(SQLitePlanStore(database), "daily-review")
    plan = first.propose("open file in the file list")["plan"]
    assert isinstance(plan, dict)
    shared = SQLitePlanStore(database)
    second = worker(shared, "daily-review")
    assert second.summaries()[0]["id"] == plan["id"]
    assert second.open(plan["id"]).show_plan()["plan"] == plan

    # Save the plan at a message the user can branch from.
    source_id = plan["id"]
    second.link(source_id, "message-5")

    # The chat service has created a child session with its own ID.
    child = worker(shared, "alternate-review")
    checkpoints = {source_id: "message-5"}
    copied = second.fork(
        "fork-42", tuple(checkpoints), destination=child, messages=checkpoints
    )
    child_id = copied[source_id]
    assert child_id != source_id
    assert child.summaries()[0]["id"] == child_id
    assert second.summaries()[0]["id"] == source_id
    assert second.fork(
        "fork-42", tuple(checkpoints), destination=child, messages=checkpoints
    ) == copied

    # A second fork, this time through the host's shared session handler.
    books = {"daily-review": second, "budget-review": worker(shared, "budget-review")}
    cards: dict[str, dict[str, str]] = {}

    def references(parent: str, branch: str) -> list[tuple[str, str]]:
        """List the plan cards that the fork copied."""
        if (parent, branch) != ("daily-review", "budget-review"):
            raise PermissionError("Unknown fork")
        return [(source_id, "message-6")]

    hooks = SessionHooks(
        books.__getitem__, references, lambda chat, ids: cards.update({chat: dict(ids)})
    )
    hooks.on_message("daily-review", "message-6", [source_id])
    hooks.on_fork("daily-review", "budget-review")
    visible = [cards["budget-review"][source_id]]
    assert hooks.on_resume("budget-review", visible)[0]["id"] == visible[0]
```

For MCP, call `register_book(server, book)` from `clew.mcp_server` on a
server scoped by the host to the authenticated conversation. A Python
client and an MCP client can open the same workflow. The host can supply
`authorize` to PlanBook to recheck access on each book operation. Revoke
old sessions when the account changes. Keep credentials in the host.

| MCP operation | Inputs and lifetime |
|---|---|
| `create_plan` | Supply a request and optionally a unique operation ID. Retry with the same ID after a lost reply. |
| `list_plans` | Set offset (default 0), limit (1–100, default 25) and optional visible plan IDs as slots for this read. |
| `plan_command` | Send plan ID, revision, planning tool name as action and optional arguments. Supply the card's state version to guard a decision and reuse an operation ID only for retries of the same action. |
| `plan_history` | Choose revisions, steps, details, events or attempts. Supply a history position (default 0) for steps and details. Offset and limit apply to this page. |
| `link_plan` | Retain a saved plan at a host message ID. Repeating the ID recovers that reference. |
| [`complete_session_fork`](forks.md#finish-a-chat-fork-over-mcp) | Optional. Supply the existing child ID to finish a host-confirmed branch. |
| `fork_plans` | Supply plan IDs and a unique operation ID. The optional messages map chooses a retained message per plan. Omit it for current versions. This tool forks within the current chat only. |
| `clew://plans/versions` | Read the current change tokens. Subscribe for this connection and read again after reconnecting. |

A client without subscriptions can call `list_plans` to refresh visible
cards. Host-only view data stays outside these responses. See the
[storage guide](design/durable-conversations.md) for recovery and maintenance.
