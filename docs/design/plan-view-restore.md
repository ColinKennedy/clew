# Optional plan view restoration over MCP

**Host contract.** The AI system is a consumer of ClewKit's MCP tools.
It discovers tools, sends requests and reads results. It needs no ClewKit
imports, callbacks, UI access or knowledge of the host's deployment.
The host and planning service manage the session and any saved views.
Adaptive execution already works without view history.

See the [build plan](../../PLAN.md#optional-saved-views-for-mcp-planning)
and the [runnable host example](../planning.md#optional-host-setup-for-saved-views).

## Continue execution or revisit a view

| User request | Agent call | Effect |
| --- | --- | --- |
| Continue after step 3 | `advance_plan()` | Observe the live UI and satisfy the next step's requirements. |
| Continue at step 4 | `continue_at_step(step=4)` | Move execution to step 4 subject to required user actions. |
| Show me the view after step 3 | `restore_plan_view(step=3)` | Ask the host to restore that saved view. Keep execution progress unchanged. |
| Show the starting view | `restore_plan_view(step=0)` | Restore the view captured before execution. |

After a restore, the next advance observes the screen again. Neither
advance nor jump reads a saved view. No detour notification is required.

## Where the implementation runs

The chatbot is an MCP client. It sends a step number and receives a result.
The application integrator connects the live UI to the planning server at
startup. A client never sends Python code, a class name or a snapshot.

For example, after the user asks to revisit step 3, the AI calls
`show_plan` and checks `saved_views`. If step 3 is available and the server
advertises `restore_plan_view`, it calls that tool with step 3. The service
resolves the handle, asks the host to restore the view and returns the
outcome. The AI never brokers calls between the service and the host.

## Why the host supplies a session plugin

The host registers `PlanTools(session)` on its existing MCP server. It can
pass `views=provider` when constructing the session. The provider can call
UI internals directly, just like the driver. No second MCP connection,
agent-side subclass or separate snapshot server is required. A host may
use RPC internally if its UI lives elsewhere. The stock authoring-only
stdio command has no live session.

The AI uses MCP for every planning operation. The host predates this
interface and mixes Python and MCP in its chat. It exercises the host
adapter, but an adopter does not need to reproduce that chat architecture.

The session owns the integration because the tracker can complete several
steps in one call. Capturing on a card refresh would lose intermediate views
and could save a screen the user visited later. Capturing on a read would
also make polling change history.

## Why observation stays mandatory

After step 3 the user might select another shot and open notes. On advance
the tracker calls `Driver.observe()`, checks step 4 against current facts,
visible and collapsed widgets and pins, then repairs missing prerequisites
or asks for help. It verifies changes with fresh observations. The host
gap filler can inspect its live UI when it needs additional context.
Saving a view never substitutes for observation. This also works if the
chatbot never classifies the interruption or sends a detour command.

## Provider responsibilities

Implement these methods on a host object passed to `Session(..., views=provider)`.
Bind each provider to one live session.

| Operation | Host behavior |
| --- | --- |
| `capture_view()` | Save the current presentation and return an opaque handle. |
| `restore_view(handle)` | Validate the handle, live selections and pins, then apply the view or explain why it is unavailable. |
| `release_view(handle)` | Free a saved view once the plan no longer references it. |

The host decides which presentation details it can restore, such as
layout, selection, filters and scroll offsets. It must respect current pins
and leave business data, jobs and completed actions alone. Handles stay
between ClewKit and the application. The chatbot sees only step numbers.

## ClewKit responsibilities

- Default to no provider. Only advertise `restore_plan_view` when a host
  opts in and supplies a usable provider. Use the same condition for
  Python tool definitions and MCP registration. Keep existing tools working
  when capture fails or the host disconnects.
- Capture the starting view on approval before execution. Capture the
  resulting view after a completed step while it is still on screen,
  regardless of whether the card or MCP initiated the action. Reading
  `show_plan` must never overwrite a snapshot with a later screen.
- Map handles to the active plan and stable step identities. Return available
  numbers as `saved_views` in `show_plan`. Preserve retained completed steps
  across revisions, omit skipped intermediate views and release obsolete
  handles when the plan is replaced, abandoned or closed.
- Serialize restore with execution for the session. For a missing view,
  stale selection, protected widget or unreachable provider, report the
  problem without replaying a step or changing progress. On success refresh
  the host view without moving the plan cursor.

## Implementation decisions

- Use a session-scoped `ViewProvider` protocol with unique string handles.
  The provider can raise `ValueError` with a safe explanation for a refusal.
  Unexpected restore failures get a generic tool error. Trace capture and
  release failures without failing a completed user action.
- Capture on tracker progress for executed, adapted and filled steps. Steps
  skipped by a jump have no corresponding presentation. A required user
  action is different. The tracker observes its result and skips execution
  because the user already did it. Save that observed view. Moving backwards
  invalidates snapshots of steps that become pending again.
- Keep the starting handle under an internal sentinel. Public `saved_views`
  includes 0 only when the original capture succeeded. The result of a
  restore includes `restored` and the current plan, so the agent can see that
  the next step stayed the same.
- Carry the original tracker key alongside progress during revision. This
  avoids guessing which snapshot belongs to a repeated step reference.
  Snapshot handles stay out of serialized tracker state and telemetry.
- Serialize session changes with a reentrant lock because a host action and
  an MCP request can arrive on different workers. Providers must finish UI
  work before returning. The host releases remaining views with
  `session.views.clear()` at shutdown.

## Acceptance checks

1. With no provider, verify the restore tool is absent and step 4 still
   adapts after the user leaves the step 3 screen.
2. With a provider, complete three steps, change screens and restore
   step 3 over MCP. Check the UI and unchanged plan progress. Move elsewhere
   again and verify the next advance uses that new screen.
3. Run the full workflow from an MCP client with no direct session access
   or chat card. Verify that a host with an optional card shares history
   with that client. Exercise step 0, revisions, skipped steps, pins, expired
   handles, disconnected hosts and two concurrent sessions. No session may
   restore another session's views.

## Verification map

- `tests/test_plan_views.py` calls the MCP server with and without a provider.
  It checks live gap repair after three steps, tool discovery, starting views,
  backward jumps, automatic execution, session isolation and provider failures.
- `tests/test_telemetry.py` checks spans for MCP, session and provider calls.
- `tests/test_docs.py` runs the host example and checks its types and formatting.
- In host, `tests/test_plan_review.py` checks shared card and MCP history,
  personal input, revisions, content pins and preservation of jobs and edits.
  The provider dispatches capture and restore to Qt. The session retains only
  handles. Closing the application releases them.
