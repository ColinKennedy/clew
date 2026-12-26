# How pins affect route selection

When the user asks to open a shot, locking the shot list can block the
usual route. A different browser can still select that shot. Submitting
a render would change the goal, even if that route also selects a shot.

## Equivalent routes

When a pin blocks the strongest single-intent match, the planner checks
alternatives for that intent before combining scores or asking the judge.
An alternative needs the same declared final results. If the step has no
declared results, its authored action and explanation must match. Steps
that fill missing prerequisites do not establish equivalence. The optional
trace identifies discarded alternatives with `goal_mismatch`.

| Observed state | Response to “open the shot in the shot list” |
|---|---|
| No locks | Select the project, filter the list and open the shot. |
| The filter and row are locked, but another browser can make the same selection | Use the other browser. |
| The shot list is locked and no equivalent route exists | Report the filter and its blocking pin. |
| The project picker, shot list and detail are locked | Identify the first blocked action, selecting the project. |

## Evidence for the host

The [handoff](host-recovery-plan.md#blocked_by_pin) identifies the
conflicting pin separately from the full set of locks. It includes the
step and authored target when available. An unrelated pin, a rejected
step or a different record cannot establish a pin conflict.

The check depends on the retrieved goal and the accuracy of scenario
facts. Two routes with the same final fact can still have different
intermediate effects. The [route tests](../../tests/test_route_issues.py)
cover equivalent surfaces, unrelated locks and explicit render requests.
