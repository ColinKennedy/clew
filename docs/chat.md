# Connect chat and MCP

[Adopter guide](README.md) · [Host reference](README.md#host-reference)

Start with the [file picker](README.md). Add chat locally, then expose the same actions over MCP if your app uses it.

## Add chat

Save **`adopter.py`** next to `files.py`. The resolver checks that the file
exists before offering a route. The fallback refuses unsupported work.
In a real app, restrict the lookup to records this user can access.

```python adopter.py
"""Connect the file list to planning tools for a chat host."""

from collections.abc import Collection

from clew import (
    Fact,
    GapFillResult,
    ObservedState,
    PhraseMatch,
    PhraseResolution,
    Pin,
    Planner,
    PlanTools,
    PlanTracker,
    RankingConfig,
    SearchIndex,
)
from clew.session import Session
from files import FILE_IDS, FileList, library


def resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    """Accept the phrase only for a known file."""
    if match.ref == "open_file/pick-file" and match.values.get("file") in FILE_IDS:
        return PhraseResolution(bindings=match.values)
    return None


class Help:
    """Gap filler that only explains what to do."""

    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        """Refuse the gap with a hint for the user."""
        return GapFillResult(False, "Choose an available file.")


planner = Planner(
    library, SearchIndex.build(library), config=RankingConfig(min_keyword=0.01),
    resolve_phrase=resolve,
)


def connect(app: FileList) -> PlanTools:
    """Build stepwise planning tools for ``app``."""
    tracker = PlanTracker(app, library=planner.lib, stepwise=True)
    tools = PlanTools(Session(planner, tracker, Help()))
    tools.configure_auto_run(0)
    return tools


if __name__ == "__main__":
    app = FileList()
    tools = connect(app)
    proposal = tools.propose_plan("pull up doc050")
    assert proposal["outcome"] == "applied" and app.selected is None
    tools.approve_plan()
    assert app.selected is None
    tools.advance_plan()
    assert app.selected == "doc050"
    print(app.selected)
```

Run `uv run python adopter.py`. You should see `doc050`. The two assertions
before `advance_plan()` check that neither the request nor approval changed
the selection. Connect approval to **Accept** and advancement to **Next**.
Keep the tools instance alive between calls. Use `show_plan()` to redraw
the card and `plan_status()` for a smaller progress update.

This tiny library uses a low keyword threshold to demonstrate matching.
Start with the defaults for your own library. For larger libraries,
[build the index once and ship it with the scenarios](planning.md#build-the-index).

## Connect MCP

Add the optional dependency with `uv add --editable "../clewkit[mcp]"`.
In your host's server setup, pass the live app to `connect(app)` and call
`clew.mcp_server.register_planning(server, tools)` with those tools.
Your app checks who is signed in and runs screen changes on its UI thread.

The agent calls Clew’s planning tools over MCP. Your Python driver
still performs the steps and reads the screen. The standalone
`python -m clew.mcp_server` helps you write scenarios. To run plans,
register the planning tools in your app’s server as shown above.

| User action | MCP call | What the host does |
|---|---|---|
| “Pull up doc050” | `propose_plan` with `{"request":"pull up doc050"}` | Check `outcome`, `issues` and `events` before showing a proposal. |
| Accept | `approve_plan` | In this example, display the first step. |
| Next | `advance_plan` | Check the observed result. Show any question and wait for the user. |
| Reopen the card | `show_plan` | Replace the displayed plan without advancing. |

The example disables automatic execution. If you enable it, check for
`auto_started` before prompting for approval. MCP step numbers start at 1.
See [response fields](responses.md) and [planning settings](settings.md).

## Ask the user which file to open

If someone asks “Open a file” and the plan still needs a file ID, you
can show a list of files they’re allowed to open. Choosing a file fills
in the proposal. The user still gets to review it before anything runs.

Forms are optional. Without them, keep using `set_slots` for missing
values, `supply_gap_input` for a text reply and `answer_plan` for a decision.

### Offer a form over MCP

1. Import `PlanForms` from `clew.forms`. Write a function `choices(field)`
   that checks the current user’s access and returns a list of allowed
   strings. Return `None` to block a field. An empty list allows **any
   text**, so use `None` when the user has no permitted choices.
2. Create `forms = PlanForms(tools, choices)` once for each signed-in
   session. Pass it to `register_planning(server, tools, forms=forms)`.
   For a saved plan, get `tools` from `book.open(plan_id)` and pass
   `book=book` to `PlanForms` so Clew checks the saved version too.
3. Ask the agent to call `ask_plan_input` with the missing field’s name.
   For the file picker, use `{"field":"file"}`. If `choices("file")`
   returns `["doc040", "doc050"]`, the user can choose either ID.
   The MCP client sends their answer back to Clew.

Clew calls `choices` again when the answer arrives. Make it safe to call
from a worker thread. If the plan or choices changed, refresh the plan
and ask again. One form can stay open for up to five minutes. Cancelling
leaves the plan unchanged. Clients without forms or using MCP versions
before 2026-07-28 receive the current plan instead.

### Decide when answers can run steps

By default, `PlanForms` only fills missing values in a proposal. Setting
`allow_running=True` for that instance lets an answer **advance a running
plan**. Your `choices` function must also allow the specific field. Use the
slot name to choose between records, `gap` for a text reply or `resume` to
ask whether to continue. Keep explicit confirmation for repeating or
retrying actions. Never use these forms for passwords or payments.

### Ask from an ACP agent

If your editor uses the Agent Client Protocol (ACP), the agent can ask
the same question. Choose one place to ask so the user sees it once.
Pass the same `forms` object to
`await clew.acp.ask_plan_input(forms, session_id, field, elicitation, send)`.
Pass `capabilities.get("elicitation")` from the editor’s connection settings.
Only a `form` mapping enables the prompt. If support is missing, the plan
card stays open with its usual controls. The async function
`send(method, params)` uses that user’s connection and returns the
editor’s reply as a dictionary.

## Ship your integration

1. Replace the in-memory assignment with a real selection command. Read the
   actual selection back from the app, including after a manual change.
2. Map each target to a [widget in your catalog](widgets.md). Respect pins
   and the user's layout. Use the [scenario authoring rules](getting_started.md)
   to protect actions like sending a job or creating a record.
3. [Run every example row](testing.md). Test a missing ID, a pinned list
   and an unrelated request. All three should leave the selection alone.
4. Choose [request planning](planning.md) for multi-step tasks. Add
   [playback](playback.md) or [Qt and browser controls](overlays.md) if
   users need to follow along. [Offline setup](offline.md), [languages](languages.md)
   and [evaluation](evaluation.md) cover optional capabilities.

## Host integration checklist

Choose integrations according to the features the app offers. The core
planner works locally with no storage, protocol adapter or model.

| Feature | What the host supplies | If omitted |
|---|---|---|
| Sessions across logins | A durable store, stable owner and chat keys, and an access check on each book | A live session ends with its worker |
| Multiple chats and forks | Message references and session hooks on every fork path | Copied cards cannot safely control independent plans |
| Multiple devices | Shared storage, version subscriptions or polling, and stale-write checks | Reopen or refresh to see other workers' changes |
| Restore widgets | View capture and restore plus a compatible `host_state` adapter for restart | Plan progress can return without the previous screen |
| Repeat protection | Author `repeatable: false` for consequential actions and report attempt receipts | Ordinary steps are repeatable |
| Async work | Forward results or reconcile with the service after reconnecting | A saved wait remains pending until the host reports its outcome |
| Deletion and retention | Provider-specific policy for stored plans, references and backups | Removing a chat from a list leaves separately stored plans intact |
| Remote models and traces | Optional model plugins and an exporter configured by the host | No remote model or trace exporter is required |
