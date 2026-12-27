# Connect chat and MCP

[Adopter guide](README.md) · [Host reference](README.md#host-reference)

Start with the [file picker](README.md). Add chat locally, then expose the same actions over MCP if your app uses it.

## Add chat

Save **`adopter.py`** next to `files.py`. The resolver checks that the file
exists before offering a route. The fallback refuses unsupported work.
In a real app, restrict the lookup to records this user can access.

```python adopter.py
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
    if match.ref == "open_file/pick-file" and match.values.get("file") in FILE_IDS:
        return PhraseResolution(bindings=match.values)
    return None


class Help:
    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        return GapFillResult(False, "Choose an available file.")


planner = Planner(
    library, SearchIndex.build(library), config=RankingConfig(min_keyword=0.01),
    resolve_phrase=resolve,
)


def connect(app: FileList) -> PlanTools:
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
The standalone `python -m clew.mcp_server` serves authoring tools only.
The host supplies the authenticated session and runs UI work on the
appropriate thread.

| User action | MCP call | What the host does |
|---|---|---|
| “Pull up doc050” | `propose_plan` with `{"request":"pull up doc050"}` | Check `outcome`, `issues` and `events` before showing a proposal. |
| Accept | `approve_plan` | In this example, display the first step. |
| Next | `advance_plan` | Check the observed result. Show any question and wait for the user. |
| Reopen the card | `show_plan` | Replace the displayed plan without advancing. |

The example disables automatic execution. If you enable it, check for
`auto_started` before prompting for approval. MCP step numbers start at 1.
See [response fields](responses.md) and [planning settings](settings.md).

## Ask for one missing input

Forms are optional. By default `register_planning` exposes the usual
`set_slots`, `supply_gap_input` and `answer_plan` tools. To add
`ask_plan_input`, create `PlanForms(tools, choices)` from `clew.forms` and
pass `forms=forms` to `register_planning(server, tools, forms=forms)`.
Use one instance per authenticated session. For a card from a `PlanBook`,
supply `book=book` to `PlanForms` and use the tools from `book.open(plan_id)`.
The answer goes through the book's revision, state and operation checks.
The host's thread-safe
`choices(field)` rechecks access and supplies allowed strings each time.
Return `None` to refuse a field or an empty sequence to allow free text.
Never authorize a field that collects credentials or approves a transaction.

Call `ask_plan_input` with `{"field":"shot"}` for an unbound shot on a
proposal. The MCP client handles the input-required result and retries
with the returned state and answer. A client without form support receives
the current plan, as does a client using a protocol older than MCP 2026-07-28.
A cancelled form leaves the plan unchanged. Only one
form can be open for five minutes per instance. On expiry, restart or a
stale reply, refresh the card before asking again.

`allow_running` on `PlanForms` accepts a boolean, defaults to false and
lasts for the instance. True also permits the current ambiguous choice
by slot name, `gap` for gap text and `resume` for a resume question.
The host must explicitly allow those fields. Answers can advance work.
Repeat and retry decisions always use the explicit confirmation controls.

For an ACP v1 agent, await `clew.acp.ask_plan_input(forms, session_id,
field, capabilities, send)` with the same coordinator. Pass client
capabilities as a wire dictionary and an authenticated async
`send(method, params)` returning the reply dictionary. ACP requires
explicit `elicitation.form` support. Choose one presenter for each input.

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
