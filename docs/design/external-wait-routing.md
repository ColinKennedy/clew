# Route an external update to one plan on a shared UI

Two plans can wait for the same texture save. Once the host sees the save,
both should show readiness, and only the focused plan should be able to change
the shared UI. A refresh started before an approved revision must also lose
its ability to drive the older plan.

Originally a host could advance each session, and the tracker checked facts
for the session it advanced. There was no ownership check across sessions.
An advance is unsuitable for readiness-only updates because it can run steps.

`clew.external_waits.ExternalWaits` gives a host one coordinator per UI surface.
Call it from the serialized UI dispatcher. Register each approved session with
its plan ID and revision and use `focus()` to change execution ownership. When
starting a refresh, take a `refresh_ticket()`. Pass its ticket and the fresh
`ObservedState` to `refresh()`. Readiness checks the outstanding facts for each
registered plan. The host renders readiness and calls `continue_plan()` after
an explicit Continue. After changing focus, publish a fresh observation.

Automatic continuation defaults to off. A host can call `set_auto_continue()`
to enable it for a plan and its later revisions. It applies when the approved
owner is waiting and all awaited facts are visible. A detoured plan stays
paused until the user continues it. The session re-observes the live UI and
applies its normal requirements, layout, and pin checks before executing.

During review the session's pending proposal prevents automatic continuation.
On approval register the newer revision before publishing or processing the
next refresh. Registration and focus changes invalidate queued refresh tickets
and readiness. A newer request supersedes older refresh callbacks. Replacing
the session's tracker state also invalidates work captured for its prior state.
The host must use the same execution ownership for UI-driving commands outside
this API. A native tracker tick can consume part of a wait, so the coordinator
also checks the current step's async prerequisites against the observation.

The nine offline tests passed. They exercise one update satisfying two plans,
manual continuation after a fact vanishes, stale callbacks after revision,
out-of-order and duplicate callbacks, a replaced session state, partial native
ticks, a plan under revision review, and a deferred gap. The deferred gap
retries only when its external prerequisite arrives, even when the tracker's
ordinary async wait set is empty. A review test uses `Session.revise()` and
`Session.approve()` with a fixed replanner to isolate routing. The first attempt
used ranked replanning for a synthetic one-step plan and got an intent gap.
The fixed replanner keeps the plan's fact and route constant so the test checks
approval, re-registration, and one execution from the current refresh. Run
`uv run python -m unittest discover -s tests -p test_external_waits.py -v`.
Actual transport and UI presentation belong to the host adapter.
