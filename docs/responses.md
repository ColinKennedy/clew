# Handle planning calls

[Adopter guide](README.md) · [Host reference](README.md#host-reference)

Keep the same tools instance between calls. Use `show_plan()` to redraw
a plan and `plan_status()` for a smaller progress update.

Save **`read_plan.py`** beside [`adopter.py`](chat.md#add-chat) and run
`uv run python read_plan.py`. Both reads leave the proposal untouched.

```python read_plan.py
"""Propose a plan and read it back."""

from adopter import connect
from files import FileList

app = FileList()
tools = connect(app)
proposal = tools.propose_plan("pull up doc050")
assert proposal["outcome"] == "applied"
for reply in (tools.show_plan(), tools.plan_status()):
    assert reply["outcome"] == "read"
    print(reply["plan"])
assert app.selected is None
```

[Progress updates](#check-progress-or-receive-updates) ·
[MCP subscriptions](#subscribe-to-plan-changes-over-mcp) ·
[Rejected calls](#responding-to-waits-and-rejected-tool-calls)

## Choose a planning response version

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

## Check progress or receive updates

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

## Subscribe to plan changes over MCP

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

## Encouraging the AI to plan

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

## Responding to waits and rejected tool calls

A pending result appears in the plan's `issues` with code `waiting`,
the observed facts still needed in `waiting_for` and a one-based step
number when known. Wait for the existing work. The plan can stay
paused while those facts are outstanding. Once they arrive, respect
any offer to resume. When a target is known, `target` identifies the
widget and includes its authored source and element when available.

For a protected manual action or one producing a generated ID, use the
`attempt_id` on the waiting issue to associate the user's action with
its result. Call `recheck_plan` when the host has evidence. This checks
the result without clicking the button. With no generated ID, the tracker
can also accept all declared results becoming true if at least one was
missing when the wait began. A result already present at the start of
the wait cannot prove a new submission. For generated IDs, provide a
[verified receipt](recovery.md#verify-a-previous-result).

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
