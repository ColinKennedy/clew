# Progress from ordinary host actions

Someone opens notes before selecting a shot, using the app directly. When
the host calls `PlanTools.external_update()`, the plan shows notes as
complete and still points to the shot. Selecting the shot finishes the
walkthrough without a click on Next. A later result alone cannot prove an
earlier action happened.

A tracker tick can dispatch work, restore a view or infer that a preceding
step is unnecessary. Passive verification needs direct evidence for each
occurrence and leaves the app alone.

## Evidence and ordering

`PlanTracker.reconcile` walks pending occurrences in plan order. It checks
the current snapshot, never the union of observations from different times.
An unverified step contributes its results to a set of pending prerequisites.
A later step that requires one of those facts stays pending and contributes
its own results. Tests cover a submission, collection and save chain with an
independent selection. Only the selection advances even when every result
is visible. Unresolved choices protect the rest of their route.

Checking only active plans misses work during a job. The same snapshot
verifies independent work while the waiting step retains its resume offer.
Tests cover early results, a running wait, automatic continuation and a
detour that still asks. The [telemetry test](../../tests/test_telemetry.py)
checks that two completions share one observation.

The [card tests](../../tests/test_qml_plan_card.py) distinguish **Verified**
from **Ran**.
The longer label uses the compact check mark at narrow widths and displays
the full text when space permits. Completing step 2 first saves views 0
and 2, leaves step 1 current and emits no card command.

## Durable plans

Screen state cannot identify which submission created a job. Non-repeatable
steps and steps producing output slots stay pending under passive checks,
even at the front of a plan. Recorded attempts retain their receipt and
repeat checks. `Session.reconcile` accepts a fresh snapshot after reconnect
or asks the driver for one. A changed observation commits progress or wait
changes together. A duplicate creates no history event and keeps the same
storage version. Stale writers must reopen the conversation.

The [offline tests](../../tests/test_observed_progress.py) cover all 75
ordered groupings of four distinct results for each of four dependency
patterns. A separate test pauses at either boundary of every ordering of
three actions. The [storage tests](../../tests/test_durable_plans.py) reopen
after each change on both SQLite and a host backend. The [MCP test](../../tests/test_mcp_plan_resources.py)
checks that a later completion changes the full card while compact status
still points to the same pending step.
