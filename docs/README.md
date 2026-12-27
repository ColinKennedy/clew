# Add Clew to your app

Build a file picker that you can call from a button or a chat. The button
opens a known file. The chat handler accepts “pull up doc050”, returns a proposed
action and waits for approval. Both use the same code to select a row and
check the result. The example runs in memory, so you can try it before
connecting your own widgets.

| Start here | What you will have |
|---|---|
| [Set up](#set-up) → [Describe the action](#describe-the-action) → [Connect the driver](#connect-the-driver) → [Run it](#run-it) | A tested action for your button that respects a user's lock |
| [Add chat](#add-chat) | A request, approval and verified result using the same driver |
| [Connect MCP](#connect-mcp) | The same session available to an assistant |
| [Ship your integration](#ship-your-integration) | A checklist for real controls, user data, testing and storage |

## Set up

Install Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). In an
existing uv project next to a Clew checkout, run
`uv add --editable ../clewkit`. For a new example project, start in the
directory containing the `clewkit` checkout and run

    uv init --bare file-picker
    cd file-picker
    uv add --editable ../clewkit
    mkdir scenarios

Run the remaining commands from `file-picker`. The four files below are
complete. You can stop after the first run for a fixed workflow. No UI
toolkit, model, database or MCP server is needed.

## Describe the action

Create **`scenarios/open_file.feature`**. The line beginning with `When`
describes the action for a person. The `Then` line gives Clew something
it can check. The two example rows let us try the same workflow twice.

The comments beginning with `# example:` are phrases for chat. The
`Examples:` rows are test values. Both use the same `<file>` placeholder.
At runtime, supply the actual record ID from your application.

```gherkin scenarios/open_file.feature
# __version__: 1.0.0
Feature: File browser
  Scenario Outline: Open a file
    # step: pick-file
    # example: open file <file>
    # example: pull up <file>
    # example: go to file <file>
    When the user opens file "<file>" in the file list
      """
      Click the row to select the file.
      """
    Then file "<file>" is selected

    Examples:
      | file   |
      | doc040 |
      | doc050 |
```

Create **`scenarios/open_file.layout.yaml`** beside it. The matching
`pick-file` ID connects the sentence to a control. Here the list is already
open. The `action` target tells the app where to act. If you add a separate
“Then the user looks at …” line, give it an `explanation` target to direct attention.

```yaml scenarios/open_file.layout.yaml
__version__: "1.0.0"
feature: open_file.feature
scenario: Open a file
start: [file_list]
steps:
  pick-file:
    action: file_list/row[<file>]
```

## Connect the driver

Save **`files.py`**. This small app stores the selected row in memory.
In a desktop app, replace the assignment with your selection command and
read back the actual selection from the UI. Keeping those two operations
independent lets Clew catch a click that had no effect.

```python files.py
from clew import DriverError, Fact, ObservedState, Pin, Step, load_library

library = load_library("scenarios")
FILE_IDS = ("doc040", "doc050")


class FileList:
    def __init__(self) -> None:
        self.selected: str | None = None
        self.pins: set[Pin] = set()

    def execute(self, step: Step) -> None:
        target = step.action_target
        if target is None or target.widget != "file_list" or step.changes:
            raise DriverError("This example only selects rows in the open file list")
        element, key = target.element_address
        if element != "row" or key not in FILE_IDS:
            raise DriverError(f"Unknown row: {target}")
        if any(pin.blocks_content(target) for pin in self.pins):
            raise DriverError("This row is pinned")
        self.selected = key

    def observe(self) -> ObservedState:
        selection = {"file": self.selected} if self.selected else {}
        return ObservedState(
            visible=frozenset({"file_list"}),
            selection=selection,
            facts=frozenset({Fact.of("selected", **selection)}) if selection else frozenset(),
            pins=frozenset(self.pins),
        )
```

`observe()` returns a fresh snapshot whenever Clew asks. A closed panel
is absent from `visible`. A folded panel belongs in both `visible` and
`collapsed`. Read pins from your app each time. A layout pin protects the
panel's position and visibility. An `all` pin also protects content such as
the selection. Your driver must enforce the pins even during direct replay.

For more controls, dispatch by widget and element. Apply supported visibility
changes in order, checking pins before making changes. Use `step.look_target`
to highlight what to inspect. Your app owns docking and scrolling. Before you
show more than one widget, map every ID in the layout to a real control
using [the widget catalog](widgets.md).
Direct calls and MCP calls can share one driver implementation.

## Run it

Save **`open_file.py`** and run `uv run python open_file.py`. The library
key comes from the feature filename. The value for `file` fills the slot
in both the control address and the fact that Clew checks.

```python open_file.py
from clew import Pin, Target, replay
from files import FileList, library

app = FileList()
scenario = library["open_file"]
report = replay(scenario, app, {"file": "doc040"})
assert report.ok, report.problems
assert app.selected == "doc040"

app.pins.add(Pin(Target("file_list")))
blocked = replay(scenario, app, {"file": "doc050"})
assert not blocked.ok
assert app.selected == "doc040"
print(app.selected)
```

You should see `doc040`. The second request deliberately tries to change
a pinned list. Inspect `blocked.problems` to see why it failed. In a real
app, show the problem to the user and let them decide whether to unpin.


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

## Host reference

Use these sections as needed. All the Python examples below use the files
on this page. Run each with `uv run python filename.py` from the same directory.

| Task | Jump to |
|---|---|
| Handle a reply | [Response fields](#choose-a-planning-response-version) · [Progress](#check-progress-or-receive-updates) · [Subscriptions](#subscribe-to-plan-changes-over-mcp) · [Refusals](#responding-to-waits-and-rejected-tool-calls) |
| Set defaults | [Navigation](#configure-step-navigation-over-mcp) · [Auto-run](#auto-run-short-plans-over-mcp) · [Approval](#run-through-on-approval) · [Matching](#choose-matching-over-mcp) · [Ranking](#configure-ranking-over-mcp) |
| Handle user changes | [Revise](#revising-a-proposal-over-mcp) · [Detours](#resume-after-a-detour) · [Manual progress](#follow-work-done-outside-the-plan) · [Restore views](#optional-host-setup-for-saved-views) · [Layouts](#let-the-user-prefer-a-layout) |
| Wait for data | [Choose a record](#let-the-host-choose-a-record-during-the-plan) · [Created records](#bind-records-that-will-be-created-during-the-plan) · [External results](#author-a-step-that-waits-for-external-results) · [Repeat protection](#recover-an-action-without-repeating-it) |
| Keep plans across sessions | [SQLite and plan IDs](#reopen-a-workflow) · [Fork a chat](#fork-a-chat-and-its-plans) · [Hooks](#register-host-session-hooks) · [ACP](#connect-an-acp-client) · [MCP](#finish-a-chat-fork-over-mcp) |

## Handle planning calls

### Choose a planning response version

Hosts select the response format when constructing `PlanTools`.
`PlanTools(session)` uses version 2 by default. Hosts that still read
flat fields can select `PlanTools(session, response_version=1)` for the
lifetime of that tools instance. The only accepted values are
the integers `1` and `2`. Pass that same instance to `register_planning`
or `build_server` to use the format over MCP. No client call changes
this setting.

For hosts upgrading from version 1, read `plan.status` instead of `status`,
look for `auto_started` in `events`, and check `outcome` for cancellation,
denial or rejection. Use `show_plan` wherever the host needs the step list.

Version 2 returns the same five fields for proposals, revisions,
approvals, execution, answers, navigation, denials and plan reads.

| Field | How to use it |
|---|---|
| `outcome` | Interpret this call only. A read returns `read`. A command can return `applied`, `unchanged`, `rejected`, `cancelled`, `denied`, `discarded` or `failed`. |
| `plan` | Read the phase, status, revision, coverage and open question. `plan_status` gives a progress summary. `show_plan` includes all steps and bindings. A normal response with no addressed plan has null here. |
| `issues` | Act on each `code`, `next` and `guidance`. Look in `details` for evidence such as the blocked target, step number and missing facts. |
| `events` | Inspect effects from this call, including automatic start. Reads return an empty array. |
| `result` | Read returned values such as `denied_plan`, `reapproved_plan` or the restored view number. Otherwise this is an empty object. |

For example, withdrawing a request returns
`{"outcome":"cancelled","plan":null,"issues":[],"events":[],"result":{}}`.
Stop processing that request. A later `show_plan` or `plan_status`
reports `read`. Both reads include current issues. An applied revision can
still leave `partial_coverage`. A rejected revision keeps the previous
numbering. Check `plan.coverage` for `full`, `partial` or `none` and
use the current issues for remaining work.

The card accepts the full version 2 response. For a custom UI, use
`plan.inputs` for unresolved slots, `plan.matching` for review and
handoff information, and `plan.views` for navigation capabilities.
Use the displayed `plan.question.id` as the `question_id` argument to
`answer_plan`. Check `plan.question.yes_effect` before asking. A failed
write may have taken effect. Use `recheck_plan` before another dispatch.

Python tool refusals still raise exceptions. Inspect `response` on
`ToolFailure` or `PlanningBusy`. The built-in server preserves MCP
error status and supplies the response as JSON error text. A null plan
on the error channel means no reliable snapshot was returned. Keep
the last good snapshot. A third-party MCP server controls how it reports
its own argument validation errors.

Configuration tools, layout preference utilities, recording tools and
the Python event callback retain their own return types.

### Check progress or receive updates

Use `plan_status` when a chatbot needs to know whether to wait, ask a
question or report completion. In version 2 the reply includes
`plan.step_count`, the one-based `plan.current_step` and that step in
`plan.step`. The latter two are null when no step is active. Issues and
the full question, including the ID needed for a repeat decision, remain
available. If no plan exists, `plan` is null.

Use `show_plan` to refresh a plan card, inspect bindings, or review all
steps after a change. Keep a progress summary separate from the card's
full plan. A summary cannot tell you which other steps were skipped.

A Python host can pass `on_status=queue.put` to `PlanTools(session)`
with a thread-safe queue. This optional callback lasts for that version 2
tools instance. Read `plan_status()` once for the initial state. A planning
command through the same instance, including over MCP, or a call to
`tools.external_update()` sends one status reply if the progress summary
or issues changed. Reads never trigger the callback. A command that
runs several steps sends the final progress once.

When a job or the user's work changes, update the driver's observation and call
`tools.external_update()` for the affected plan. The host owns the job
subscription and forwards relevant updates to the chatbot. Clew starts
no polling loop and sends no unsolicited MCP messages. Changes made
directly on `Session` bypass the callback. Use `plan_status()` to catch
up after a missed update.

The callback runs on the calling thread while the session is locked.
Queue the reply and return promptly. A callback can read the plan but
cannot advance it. A callback failure logs a warning and leaves the
command result intact. Use the command reply for its outcome and events.
The existing `register_planning(..., on_change=...)` callback is separate.

### Subscribe to plan changes over MCP

Both `register_planning(server, tools)` and `build_server(authoring, plan=tools)`
publish two read-only JSON resources with version 2. Authoring-only servers
and version 1 tools omit them. Each URI refers to the registered session.
Only share a planning server with clients allowed to read that session.

| Resource URI | Same response as | When to use it |
|---|---|---|
| `clew://plan/status` | `plan_status` | Follow progress, questions and issues. |
| `clew://plan/current` | `show_plan` | Refresh the entire plan card, including bindings and view settings. |

1. Check that the client and transport support MCP `subscriptions/listen`
   (2026-07-28) and that the server advertises `resources.subscribe`.
   Otherwise, keep using `plan_status` and `show_plan`.
2. Include one or both URIs in `notifications.resourceSubscriptions`.
   In the Python SDK use `client.listen(resource_subscriptions=[uri])`.
   After acknowledgment, read the resource once for its initial value.
3. On `notifications/resources/updated`, read the named URI again with
   `resources/read`. Multiple changes may share one notification. The
   host decides when to involve the chatbot. Reading never advances a step.
4. Close the listen stream to unsubscribe. After reconnecting, subscribe
   and read again. The server does not replay missed updates.

For example, when a review finishes the host calls `tools.external_update()`.
If Clew offers to resume, a status subscriber receives a notification for
`clew://plan/status` and reads the open question. No job ID or question text
travels in the notification itself. A view preference change can update
`clew://plan/current` without disturbing the status subscriber.

### Encouraging the AI to plan

An AI often skips a tool when nothing says when to use it. Call
`clew.plan_tools.planning_guide(planner)` and add the returned text to your
agent's prompt. It tells the AI to try `propose_plan` first and lists the tasks
your scenarios cover, with example requests. Build it again when scenarios change. It lists up
to 40 scenarios. `clew.mcp_server.build_server` includes the text in its server
instructions when given `plan`. With `register_planning`, add it yourself.

**Planning cannot call itself.** While the session waits for a plugin or driver
(a gap filler, itemizer, judge, classifier and so on), another call to
the same session is refused. Otherwise the AI doing that work would wait
for the plan while the plan waited for the AI. The caller sees a tool error
asking it to finish with its other tools. An unrelated call from another thread
waits up to a second for its turn first. Direct Python calls raise
`clew.handoff.PlanningBusy`. Tell your gap-filling AI not to plan, so it doesn't
waste a call finding out.

### Responding to waits and rejected tool calls

A pending result appears in the plan's `issues` with code `waiting`,
the observed facts still needed in `waiting_for` and a one-based step
number when known. Wait for the existing work. A detour may leave the
plan paused while those facts are outstanding. Once they arrive, respect
any offer to resume. When a target is known, `target` identifies the
widget and includes its authored source and element when available.

For a protected manual action or one producing a generated ID, use the
`attempt_id` on the waiting issue to associate the user's action with
its result. Call `recheck_plan` when the host has evidence. This checks
the result without clicking the button. With no generated ID, the tracker
can also accept all declared results becoming true if at least one was
missing when the wait began. A result already present at the start of
the wait cannot prove a new submission. For generated IDs, provide a
[verified receipt](#verify-a-previous-result).

A failed call leaves the plan unchanged when the session is busy or an
argument is rejected before execution. In Python, inspect `issues` on
`PlanningBusy` or `ToolFailure`. For example, a request to continue at
step 8 of a four-step plan gives `invalid_input` with `argument` set to
`step`, `received` set to 8 and `allowed_range` set to `[1, 4]`. Read
the latest plan before choosing a valid step. Step numbers must be
integers. A `planning_busy` issue names the current `operation`. Finish
that operation before issuing another planning call.

These errors belong to the failed call. They never become pending issues
on the plan. The server from `build_server` keeps the MCP error status
and carries the `issues` array in a JSON object in the error text.
If you register the tools on another server, its SDK controls argument
validation before dispatch and may prefix handler errors with tool names.
Keep a fallback for errors without structured details.

## Configure the planning tools

### Configure step navigation over MCP

Call `configure_navigation` with `{"previous_step_action": "view"}` to change
the plan card's Previous button for the current session. `show_plan` returns
the active value when there is a proposal or plan. The setting applies to the
current card and future plans in the same session until it changes or the
session ends.

| `previous_step_action` | What Previous does |
|---|---|
| `restore` (default) | Restore the earlier step's saved completed view. If unavailable, use its first preview, then an adaptive view. |
| `view` | Adapt the earlier step to the current screen. If the host has no preview callback, use a saved view when available. |

Previous can still retry a skipped step. Next uses the adaptive view when
revisiting steps and runs pending steps in order when following the plan.
Viewing or restoring a step preserves the plan's execution progress.

### Auto-run short plans over MCP

`propose_plan` automatically starts fully curated plans matched by a strong
scenario phrase when their step count is at or below the configured limit.
Approximate, ranked fallback and partially uncovered plans remain proposals.
The running plan stops at required user actions, unresolved values,
confirmations and other tracker blockers. Scenario example values are
treated as missing during auto-run.

Use `configure_auto_run` with `auto_run_max_steps` to set the inclusive limit
for subsequent proposals in the current planning session. It accepts
non-negative integers. The default is `1` and `0` requires review for every
plan. The setting lasts until changed or the planning session ends.

Look for an `auto_started` event in the `events` from `propose_plan`. If present,
use `plan.status`, `events` and `plan.question` to report the result or request
input. The plan remains inspectable and revisable. Otherwise, use the
proposal's review flow. Python hosts that need a draft can call
`Session.propose` directly.

### Run through on approval

Use `configure_run_on_approve` with the boolean `run_on_approve` to set
whether approval runs through the plan until completion or the first blocker.
The default is `false`, which keeps the host's normal approval behavior.
The setting applies to subsequent approvals in this planning session until
changed or the session ends. It has no step-count limit.

Pass `run_through` to `approve_plan` to override that setting for one
approval. `true` runs through, `false` uses normal approval behavior,
and omitting the argument uses the session default. Run-through stops for
required personal actions, missing values, confirmations and other blockers.

### Deny and re-approve a plan

Call `deny_plan` to stop the current approved plan and keep its applied UI
actions. The response contains `result.denied_plan`. Use `reapprove_plan` with
that positive integer only when the user explicitly re-approves the plan.
It restores saved progress and removes the ID from the denied list. A
stepwise host waits for the next action. Views are captured again from
the current workspace.

The optional `denied_plan` argument to `revise_plan` accepts the same
positive integer and applies only to that call. It creates a fresh
proposal without changing the denied plan or carrying its progress.
When omitted, revision targets the current proposal or approved plan.
If neither exists, it uses the most recently denied plan as a starting
point for a fresh proposal. Denied IDs are available for the planning
session and are cleared when the host clears the conversation.

### Choose matching over MCP

Use `configure_matching` with `{"default_matching":"batched"}` to change future
proposals and revisions in this session. Other sessions keep their own settings.
Changing the default leaves the current proposal and any running plan intact.
The setting lasts until you change it or the session ends.

| Value | How Clew handles a request |
|---|---|
| `classic` | The default. Check the full phrase and its declared result locally. An optional Itemizer can split unrelated requests and a Judge can break ties in ranked search. |
| `batched` | Keep confident phrase matches local. Split other requests locally and send all uncertain matches in one call to the batch judge. |
| `ai` | Also ask the batch judge to check confident matches, even if there is only one candidate. |

For “Please use AI for this. Open any file and get its latest version,” the
host can call `propose_plan` with
`{"request":"Open any file and get its latest version","matching":"ai"}`.
The next call uses the session default again. To retry an uncovered
one-step request with AI, call `revise_plan` with
`{"rejected_steps":[1],"matching":"ai"}`.
Use `"matching":"classic"` to select the default algorithm for one call.
Omit `matching` to use the session default. Only set a persistent preference
when the user requests it.

Both `batched` and `ai` use at most one AI request **for matching**. There is no
separate AI split, retry, or second round of tie-breaking. The host can still
resolve a missing record or fill a gap later. Clew can stop before asking
the judge when a requested record is invalid, no candidate exists, or a pin
blocks a known step. The proposal reports the effective `matching` mode and
whether `batch_called` is true.

The local splitter keeps quoted text together. It handles up to six parts
and requests of up to 1,024 characters. If it cannot handle the entire
request, it leaves it uncovered. A UI preference can choose between matching
examples on different surfaces. It cannot bypass the host's record checks.

For unfamiliar wording, Clew compares short groups of letters against the
existing examples and offers similar phrases to the judge. It skips a guess
that would simply add or drop words such as a condition. A similar phrase
can describe a different action. When `plan.matching.requires_review` is true, show the
suggested steps to the user and wait for approval before calling `approve_plan`.
In Python, `Session.start_plan` leaves such a plan in
`session.proposal` without running it. Call `Session.approve()` after review.
The host still checks record IDs and ownership. The judge cannot invent IDs,
edit note text or select a step outside the supplied choices.

**Host setup.** Pass a `BatchJudge` as `batch_judge=` to `Planner`
or `Planner.from_paths`. If your existing `judge` also implements `judge_batch`, Clew uses it automatically.
`clew.local_llm.LocalLLM` supports both jobs. A host that supplies only a
classic Judge gets a clear error when it requests either new mode.
Setting `max_judge_calls` or the judge weight to zero disables judging.

The plugin receives one `clew.JudgeBatch` with the full request, questions
and any revision feedback. With `batched`, a request can include three
actions yet need a decision on only the second. The answer array then has
one entry. With `ai`, all three choices go in the same batch. Each question
holds the intent and the candidate sequences of steps in order.
The optional `phrases` tuple gives the
particular wording for each run. `batch.prompt()` provides a ready-to-send
prompt. Return one zero-based index per question in order, for example
`[1, 0, 0]` for three questions. `-1` means none of the choices fit.
One rejection, malformed answer or failed call blocks the whole proposal.
A failed revision leaves the previous plan available for correction.

Python hosts can set `Session(..., default_matching="batched")`, call
`session.configure_matching("classic")`, or override `matching` on
`propose` and `revise`. The corresponding planner methods accept
the same override when used without a session.

### Configure ranking over MCP

Before proposing a plan, call `configure_ranking` on the planning server
with the full list of desired categories and any relative weight overrides.
For example, `{"categories":["keyword","meaning","ui","followed","selection_continuity"],"weights":{"selection_continuity":0.1}}`
adds one experimental signal to the defaults. The [category guide](evaluation.md#choose-ranking-categories)
describes the scores. To replace the ordinary UI score, try
`{"categories":["keyword","meaning","ui_disruption","followed"],"ui_costs":{"hide":3,"expand":0.5}}`.

The response lists the selected categories, resolved weights, any unavailable
meaning signal and any enabled operation costs. Omitted weights keep their
current values. The change affects this session until reconfigured or the
host replaces the planner. It does not write a config file. The host keeps
control of its plugins and thresholds.

Empty lists, duplicate or unknown names, weights for unselected categories,
invalid numbers and selections without a usable positive weight fail before
the planner changes. Pending proposals and running or paused plans keep
their settings. Call the tool while idle. Hosts can also call
`PlanTools.configure_ranking` directly.

### Prefer a UI route

Pass `ui_surfaces` to `Planner` or `Planner.from_paths`. Map the widget IDs
already used in your layouts to the surface names you expose to your agent.
For example, derive `{"chat": "chat", "file_list": "standalone"}` from your
app's widget registry. Both `chat` and `chat/input` use the widget ID
`chat`. You can reuse the same scenario files and bundled search index.

Advertise your supported surface names in your agent's instructions. For
“chat first, standalone panels if needed,” call `propose_plan` with
`{"request": "Inspect file doc040", "ui_preferences": ["chat", "standalone"]}`.
The first name is the strongest preference. The agent needs your surface
names and can leave widget resolution to the app.

A non-empty list adds the `ui_preference` ranking category for this request.
It uses ranked search even when an authored phrase matches the request, so
other relevant routes can compete.
Adjust its relative weight in the host's ranking config or through MCP.
For example, call `configure_ranking` while idle with
`{"categories": ["keyword", "meaning", "ui", "followed"], "weights": {"ui_preference": 0.5}}`.
The list activates the category and the weight determines its influence.
Set the weight to zero to remove its influence.

Clew uses the `action` and `explanation` targets to favor matching surfaces when
shortlisting relevant candidates and when scoring the proposed route.
Unlisted or unmapped surfaces earn zero in this category. Search relevance
thresholds and pin checks still apply. This is a soft preference, so a
proposal can include steps on other surfaces.

To switch to the panels, call `revise_plan` with
`{"rejected_steps": [], "ui_preferences": ["standalone"]}`. Clew scores
unfinished work again from the current UI and carries forward completed work
and explicit rejections. Omit the list to keep the current preference or
send `[]` to clear it. A new proposal gets its own list. The proposal returns
`ui_preferences` so the host can use it when deciding where to render any
generated UI. See the [design notes](design/ui-preferences.md) for scoring.

### Revising a proposal over MCP

Send the user's correction in the same `revise_plan` call as the rejected step numbers,
for example `{"rejected_steps": [3, 4], "note": "Show this file's tasks instead of its versions"}`.
Check `outcome` and read the `guidance` in any remaining `issues`.

- With `outcome` set to `rejected`, the existing plan is still current. The host can ask a
  follow-up or submit the same rejected step numbers and note with `revised_intents`,
  the full ordered list of intents including the accepted ones.
- With `outcome` set to `applied`, the proposal contains the parts Clew could plan and
  lists the remaining work in `plan.matching.uncovered_intents`. The host can handle those parts or
  ask for clarification and revise the new proposal.

An unresolved correction adds a `step_rejected` issue to the reply, `show_plan`
and `plan_status`. A failed revision keeps `details.rejected_steps` in the current
numbering and prevents approval of that proposal until corrected. After a
successful revision, read the new
steps before revising again. The covered work remains available for approval.

A `cancelled` outcome ends that request without delegating any work. A
`denied` outcome identifies a stopped plan by `result.denied_plan`. Resume it
only after explicit approval with `reapprove_plan` and that ID. Reapproval
consumes the ID, so a late retry cannot repeat the action.

When you revise a proposal with no covered steps, write each named selection as its own
intent. The same handling applies when you reject an uncovered intent in a mixed proposal
and keep the current UI preferences. If a selection matches an authored phrase, its value
carries forward until another intent selects a different value for that slot.

## Resume after a detour

Keep the same session while the user works. If they change screens, simply
advance. Fresh observation and repair do not depend on classifying chat
messages. Hosts that also want explicit pause and resume can route an unrelated message
through `session.turn(Turn.DETOUR, message)` and a return through
`session.turn(Turn.RESUME)`. A chat classifier can return `Turn.REVISE`
for a correction to the same task, including after a detour. Route it to
`revise_plan` with the correction and any rejected step numbers. If the
host interprets the correction, pass the full ordered `revised_intents`,
including unchanged intents. The user can review the revision before
approving it. For an unresolved gap, pass a text reply to
`session.supply_gap_input` or call `session.recheck_gap()` after a form
changes the app.

**Detours are expected.** `jump_to(index)` (0-based) continues at any step
from whatever the screen shows now, even after the user left the plan for
several turns. It skips earlier pending steps, re-observes the app, and fixes
only what that step needs, by a curated step, your gap filler or a question.
It never asks the user to return to an earlier screen.

For a user-led walkthrough, pass `PlanTracker(driver, library=library, stepwise=True)`
to `Session`. Approval makes the first step current. Call `session.advance()` once per
user request. It checks the actual screen, handles at most one step and returns.
An inserted repair can become the next step. Refresh the card after every call, even
when approval returns no events. The default tracker still runs until blocked or done.

To reserve a step for the person, add `perform: user` alongside its `action` target
in the layout sidecar. Include a `When` and a result the host can observe. In a stepwise
session the driver never performs that action. The user does it, then requests a check.
The tracker holds the step until the observed facts satisfy the result. A jump cannot
skip a pending personal action. Automated scenario replay can still exercise the driver.

A host can use **Revisit** to restore a completed step's view without running it. The
host keeps these snapshots in memory. Changing the view preserves edits, jobs and plan
progress.

### Follow work done outside the plan

After an ordinary user action changes the app's selections, facts or panels,
call `PlanTools.external_update()` or `Session.external_update()`. Queue the
call until the driver has returned and the changes are visible to
`observe()`. Refresh the card from `show_plan()` when events arrive.
Reading plan status alone leaves progress unchanged.

For example, a user can open notes before selecting a file. The notes step
shows `verified` while the file step remains current. Selecting the file can
then finish the plan. Each newly verified step emits a `skipped` event
because Clew has no action to execute. Repeated notifications are harmless.

The same observation must satisfy the step's selection guards, requirements
and all declared results. Include record IDs in facts so a save on another
file cannot count. A step with only layout changes needs every change to
hold. Personal actions need explicit results. A later result alone never
proves an earlier action. Verified steps retain their progress if the user
changes screens. Execution still checks the requirements of remaining steps.

Review, detours and open questions suspend this check. Independent steps can
finish during a native wait. A result observed before the wait begins can
complete that step. Once the wait starts, its resume behavior below applies.

If a step must follow another, declare the earlier result as a requirement.
For example, collecting a job's output requires the submission for that job.
While the submission is unverified, seeing an old output cannot complete the
collection step. Independent steps remain eligible.

Non-repeatable actions, steps with generated outputs and recorded attempts
keep their existing receipt and repeat checks. A matching screen alone
cannot complete these steps through a passive update.

After reconnecting, pass a fresh `ObservedState` to `Session.reconcile`.
It saves changed progress without dispatching work. Duplicate observations
leave the stored version unchanged. With MCP, subscribe to
`clew://plan/current` to see later steps complete when the compact
`clew://plan/status` still points to the same step.

### Continuing and restoring a view

Use `advance_plan()` to take the next step from the user's current screen.
Use `continue_at_step(step=4)` to change where execution continues. Both
work without saved views. Going backwards with `continue_at_step(step=3)`
can run step 3 again, so avoid it when the user only wants to see the old view.

**Saved views are opt-in.** With no provider, the server omits
`restore_plan_view` and `plan.views.saved_views` is empty. To revisit
a view, check the tool list and the numbers in `plan.views.saved_views`.
Call `restore_plan_view(step=3)` only on an explicit request. Use 0 for
the starting view when listed. The response includes `result.restored` and the plan
with its progress unchanged. A pin or a deleted selection can prevent
restoration. Tell the user why and leave the plan in place.

### Returning to export settings

Suppose steps 1 and 2 select doc030 and v004. Step 3 configures a PDF export,
step 4 submits it and step 5 opens another file. For "show me how I
configured that export", call `restore_plan_view(step=3)` if 3 is saved.
The host saves the selection, export format and page range, dock
positions and which panels are expanded or collapsed. It keeps the
submitted job and its current status outside the saved view. A job that
finished during the detour stays finished. The plan still shows step 5
as completed. Restoring again has the same effect.

If the user explicitly asks to run step 4 again, `continue_at_step`
uses the normal repeat checks. Restoring the screen grants no permission
to submit another job. Hosts validate live pins and saved record IDs
before changing the screen. If the old configuration cannot be restored
safely, report the problem and keep the current view.

### Optional host setup for saved views

Supply a `clew.plugins.ViewProvider` when creating the live session.
An object with the three methods below works without inheritance.
Keep the snapshot contents in the application. Return a unique handle
for each capture. Check current pins and selection validity on the UI
thread before applying a view. Raise `ValueError` with a user-safe reason
to refuse a restore. Leave data, jobs and the current pins intact.

Save **`views.py`** alongside the earlier examples.
This example reuses the planner from `adopter.py` and
creates a new file list. It exercises the handlers behind MCP locally
so the example also works without the optional MCP package.

```python views.py
from uuid import uuid4

from adopter import Help, planner
from clew import PlanTools, PlanTracker
from clew.session import Session
from files import FileList


class FileViews:
    def __init__(self, app: FileList) -> None:
        self.app = app
        self.saved: dict[str, str | None] = {}

    def capture_view(self) -> str:
        handle = uuid4().hex
        self.saved[handle] = self.app.selected
        return handle

    def restore_view(self, handle: str) -> None:
        if self.app.pins:
            raise ValueError("The file list is pinned.")
        if handle not in self.saved:
            raise ValueError("This view has expired.")
        self.app.selected = self.saved[handle]

    def release_view(self, handle: str) -> None:
        self.saved.pop(handle, None)


app = FileList()
tracker = PlanTracker(app, library=planner.lib, stepwise=True)
session = Session(planner, tracker, Help(), views=FileViews(app))
updates: list[dict[str, object]] = []
tools = PlanTools(session, on_status=updates.append)
tools.configure_auto_run(0)
tools.propose_plan("open file in the file list", {"file": "doc040"})
tools.approve_plan()
tools.advance_plan()
assert updates[-1] == tools.plan_status()
snapshot = tools.show_plan()["plan"]
assert isinstance(snapshot, dict)
assert snapshot["views"]["saved_views"] == [0, 1]
app.selected = "doc050"
before = tools.plan_status()
tools.restore_plan_view(1)
assert app.selected == "doc040" and tools.plan_status() == before
tools.restore_plan_view(0)
assert app.selected is None
session.views.clear()
```

Capture happens when execution starts and when steps complete, even
if no plan card is open. A jump can skip steps that have no view to save.
Clew releases obsolete handles when a plan is replaced or abandoned.
In Python, `session.views` has `saved` and `restore(number)` for these views,
and `show(number)`, `previewed` and `restore_preview(number)` for step previews.
At shutdown call `session.views.clear()`. A snapshot failure leaves
adaptive execution available.

### Let the user prefer a layout

A user can open, close or move panels while a plan runs and keep that layout for
later runs. Pass `layouts=` to `Session` to say where to store it. Save
**`prefer_layout.py`** to try it with a small workspace. Run it alongside `adopter.py`.

```python prefer_layout.py
from dataclasses import replace

from adopter import Help, planner
from clew import ObservedState, PlanTools, PlanTracker, Step, WidgetChangeKind
from clew.session import Session
from clew.step_layouts import StepLayoutFile
from files import FileList


class Workspace(FileList):
    """The file list and a notes panel."""

    def __init__(self) -> None:
        super().__init__()
        self.panels = {"file_list"}

    def execute(self, step: Step) -> None:
        for change in step.changes:
            if change.kind is WidgetChangeKind.SHOW:
                self.panels.add(change.widget)
        super().execute(replace(step, changes=()))

    def observe(self) -> ObservedState:
        return replace(super().observe(), visible=frozenset(self.panels))


def open_file() -> tuple[Workspace, PlanTools]:
    app = Workspace()
    tracker = PlanTracker(app, library=planner.lib, stepwise=True)
    session = Session(planner, tracker, Help(), layouts=StepLayoutFile("my-layouts"))
    tools = PlanTools(session)
    tools.configure_auto_run(0)
    tools.propose_plan("open file in the file list", {"file": "doc040"})
    tools.approve_plan()
    tools.advance_plan()
    return app, tools


app, tools = open_file()
app.panels.add("notes")  # The user opens the notes.
print(tools.review_layout()["changes"])
tools.prefer_layout()

app, tools = open_file()
assert "notes" in app.panels
tools.use_original_layout(1)
```

The review names the step where each change starts. That is the step during which
the panel appeared, so a user can decide to keep it several steps later. The
change then holds until a later step changes the same panel, needs it open, or
needs its space. A plan without the starting step does not use it.

`StepLayoutFile` writes `step-layouts.yaml` in the folder you give it. Use the
folder you pass as `user_folder`. It stores which panels to show, hide, collapse
or expand and an optional `next_to`. Scenario files stay as they are, and search
and planning give the same results. For other storage, supply an object with
`load()` and `save(layouts)`.

To save positions, report the panels the user moved by hand in
`ObservedState.placed`, each with one panel beside it. Without that, only
visibility is saved.

Pins and panels the user changed during the current run come before a saved
layout. A pin itself is never saved. If you change a step's targets or layout in an
update, Clew uses your new version and `show_plan` marks the step with
`layout_outdated`. A step you raise above `USER_PRIORITY` with
[`priorities`](planning.md#put-personal-scenarios-first) keeps its shipped layout.

With `layouts=`, the MCP server also offers these tools:

| Tool | Arguments | What it does |
|---|---|---|
| `review_layout` | None | Lists the user's changes and the step where each one starts. Saves nothing. |
| `prefer_layout` | `changes`: a list of `{"widget": "notes", "step": 3}`. `step` is optional. Omit `changes` to save everything reviewed, or pass `[]` to close the review. | Saves the changes for every later run, until they are removed. |
| `use_original_layout` | `step`: a step number | Removes the saved changes that cover the step. The screen stays as it is. |

A review closes when the plan moves to another step. Call `prefer_layout` and
`use_original_layout` only when the user asks. In `show_plan`, `preferred_panels`
lists the saved panels for each step.

## Let the host choose a record during the plan

For requests such as “pick any file and open its latest version,” author an
example phrase for the delegated choice. A phrase resolver can return a
`PhraseResolution` with known `bindings`, curated prerequisite steps in
`before`, and `deferred_slots=frozenset({"file"})`. Use `<file>` in every step that
refers to that record, including the facts and control addresses. Mark a slot
as deferred only when the user has delegated the choice.

- If the host already knows the value, it can supply `bindings` to
  `Session.propose` or the MCP `propose_plan` tool. Example rows do not supply
  deferred values.
- Otherwise implement `resolve_slots(request)` on the session's GapFiller.
  Clew calls it when the plan reaches a step that needs the value, after
  checking the step's known prerequisites. The request includes the names,
  existing bindings, current step, original intent and fresh observed state
  with pins. Query the host data and return a `SlotFillResult` with validated
  values. Leave UI actions to the curated steps.
- If the data is still unavailable, return concrete `defer_until` facts,
  such as a particular list finishing loading. Clew retries the lookup when
  those facts are observed. The host can drive this with `Session.advance`
  or MCP `advance_plan`. If the lookup cannot produce a value, supply one
  with `Session.bind` and `Session.recheck_gap`, or MCP `set_slots`.

The API exposes the pending choice through `proposal.plan.deferred_slots`.
MCP exposes unresolved delegated slots as `deferred_slots`, and `unbound`
shows the first step that needs each value. Once resolved, the plan keeps
the same value across downstream steps, waits, detours and jumps. The
tracker verifies the concrete step's results against the observed UI.

## Bind records that will be created during the plan

An angle-bracket slot such as `<asset>` or `<version>` can refer to an existing
record or to one that a step will create. Use a stable host reference in the
scenario's targets and facts. For an existing record, the phrase resolver can
check the reference against live data. For a new asset, the reference can come
from the requested name. For
“create a new version,” the host can bind the known parent and allocate a
request-scoped reference for the future version. Allocating that reference
requires no row or path for the version.

Carry the same reference through the creation result and the downstream
requirements and targets. When the create action succeeds, the host
associates the reference with the actual ID assigned by storage. The
driver's observation should report the reference only after the record
exists and should verify the parent for a version. Downstream actions
resolve the same reference to the ID even if another version appears while
the plan is paused. This pattern uses host-side ID resolution through
`PhraseResolver` and the driver.

### Author a step that waits for external results

Give the wait its own step anchor and describe the observable facts with
`Then` and `And` lines. Set `perform: wait` on that anchor's layout YAML
entry. For example, a modeling workflow can use a result that says the
current edit has a published model version. Define that phrase in the host
vocabulary and report the fact only when the driver observes the version.

A wait entry contains only observable results. Once all its facts are true,
Clew can offer to resume. Jumping to a later step skips the wait entry.
Keep any required facts on the later step so the ordinary gap handling can
recover them or ask the host for help.

The [external-save reference host](../examples/external_save/README.md) shows
polling, SSE, and a Refresh button. Hosts with several plans on one UI can use
[`ExternalWaits`](design/external-wait-routing.md) to show readiness for each
plan and continue only the focused plan. Automatic continuation is opt-in.

Use `configure_auto_continue` with the boolean `auto_continue_after_wait`
to set the session's preference. `false` (the default) offers to resume after
the host observes an external result. `true` automatically accepts that offer
for the approved waiting plan. A detoured plan still asks before resuming.
The setting applies to current and future plans until changed or the session
ends. The plan card shows the same setting as a checkbox.

### Defer a gap until its data exists

A gap filler may need a record that a later step is going to create. Return
`GapFillResult(ok=False, defer_until=frozenset({Fact.of("exists", ref=version_ref)}))`
to say when the filler can retry. The fact must use concrete values from
the plan, such as the bound host reference for the future version. The
driver should report the exact fact once it can observe the record.

Clew records the deferral and emits `gap_deferred`. It can bring forward
pending guided steps whose declared results supply those facts or their
prerequisites. The original step numbers stay the same. A producer runs
only when its own requirements are met, and normal pin and layout checks
apply. When no producer is ready, the plan waits. If the record arrives
from outside the plan, call `Session.advance()` when the host observes the
change. After a detour, resume the plan to recheck from the current view.

Once the readiness facts are observed, the session retries the gap filler
with current pins and verifies the gap's requested facts against fresh
observations. Dependent steps can proceed once their requirements are
observed. The same flow applies to a planned prerequisite gap and to a gap
found during execution.

## Recover an action without repeating it

Read `issues` on a proposal, a running tool result, `plan_status` or
`show_plan`. Branch on `code` and `next`, use `guidance` for the
explanation and inspect `details` for `step`, `ref` and `target` evidence. Step numbers start at one. Targets include
the widget, element and authored Python or QML source when known.
These references locate controls. They do not grant permission to act.

| Code | Host response |
|---|---|
| `observation_failed` | Reconnect and read the screen. No action was dispatched on this attempt. |
| `outcome_unknown` | Execution or the subsequent observation failed. Check for a result before trying again. |
| `result_unverified` | The driver returned but required facts or generated outputs are missing. Inspect the indicated result. |
| `repeat_confirmation_required` | Display the prior action and request a decision before repeating it. |

Call `recheck_plan` for a read-only check. If the issue clears, use the
updated progress. For `confirm_retry` or `confirm_repeat` questions,
send the user's decision with the current `question_id` in `answer_plan`.
A negative response pauses. A positive response authorizes at most one
dispatch after fresh checks. Refresh after a stale answer. Never turn a
blocked retry into an instruction for another tool to perform the write.
Ordinary questions still accept just `yes`.

For `confirm_repeat`, use `plan.question.confirm_tip` as the confirmation
button tooltip and accessible description (`confirm_tip` in version 1).
If absent or null, explain that the step can run once more. For `confirm_retry`,
warn that the previous attempt may already have succeeded.

### Verify a previous result

A driver can implement `clew.ResultProvider` alongside `Driver`. Record
`step.attempt_id` with the actual operation when executing the step.
Implement `lookup_result(attempt_id, step, bindings)` as a read-only
lookup. It runs immediately after execution and when rechecking a prior
attempt. Return `None` if there is no unique verified match, if access
changed, or if you cannot verify every effective input, including app
defaults. Only use a manual action or gap filler result if the host
can associate it with that exact operation.

Return `clew.StepReceipt(attempt_id, inputs, facts, outputs)` for a
verified match. Include the actual bound inputs, a frozenset of resulting
facts and the generated slot values. For example, when a definition
produces the slot `<ticket>`, the outputs might be `{"ticket": "4821"}`
and the corresponding fact `Fact.of("created", job="4821")`.
Clew checks the attempt ID, bindings, facts and output names before
binding the ID for later steps. It never extracts IDs from free text.
Keep the provider available for generated IDs. Without it a protected
action can still use confirmation, but an unverified output blocks
progress. No YAML reuse fields are needed. See the
[authoring guide](getting_started.md#ask-before-repeating-an-action).

## Recover a partially covered plan

Keep the ordered `uncovered_intents` on the proposal and on running status
reads. Each `partial_coverage` issue identifies the one-based intent and
the step that needs host help. Two identical requests can occupy different
positions. Do not repeat the guided prefix. After a gap is resolved or
explicitly skipped, refresh the list before doing more work.

When a gap is active, use its more specific issue. A `missing_requirement`
lists the slots or facts to supply. A `gap_unverified` means success could
not be established. Check `plan.question.yes_effect` before calling `answer_plan`.
`skip_if_still_unverified` can skip unfinished work, while `recheck_only`
requires the actual choice or user action. A pin question asks for a
fresh check and does not grant permission to remove the lock.

## Reopen a workflow

Use the planner and sample driver above to save a proposal. This example
creates two independent Python books with the same owner, chat and database
file. The second worker can show the first worker's plan without rerunning
the planner. The example also copies the plan to a [forked chat](#fork-a-chat-and-its-plans).
Use a persistent location in production. The temporary folder
only exists for the duration of this example.

```python reopen.py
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
| [`complete_session_fork`](#finish-a-chat-fork-over-mcp) | Optional. Supply the existing child ID to finish a host-confirmed branch. |
| `fork_plans` | Supply plan IDs and a unique operation ID. The optional messages map chooses a retained message per plan. Omit it for current versions. This tool forks within the current chat only. |
| `clew://plans/versions` | Read the current change tokens. Subscribe for this connection and read again after reconnecting. |

A client without subscriptions can call `list_plans` to refresh visible
cards. Host-only view data stays outside these responses. See the
[storage guide](design/durable-conversations.md) for recovery and maintenance.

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
   as in [reopen.py](#reopen-a-workflow). Both books need the same owner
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
[SQLite example](#reopen-a-workflow), `resolve` opens an authorized book for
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
or `client.resume_session`. Supply the session ID first or by
`session_id=`. The wrappers forward all options and return the original
response. The fork response must have a `session_id` attribute.

```python acp_chat.py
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
    session_id: str


async def fork_session(session_id: str, cwd: str) -> Reply:
    assert session_id == "parent"
    return Reply("child")


async def resume_session(session_id: str, cwd: str) -> None:
    assert session_id == "child"


def display(chat: str, cards: list[dict[str, object]]) -> None:
    assert chat == "child" and cards == []


async def run(store: SQLitePlanStore) -> None:
    # This chat has no plan cards. Reopening it never creates a workflow.
    def unused(slot: str) -> Never:
        raise AssertionError(slot)

    def book(chat: str) -> PlanBook:
        return PlanBook(unused, store=store, conversation=Conversation("artist", chat))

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
    result = await fork("parent", cwd="/studio")
    assert result.session_id in published
    await resume(result.session_id, cwd="/studio")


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
