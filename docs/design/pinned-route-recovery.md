# Keep the intended result when a route is pinned

The [initial probe](host-rejections.md#offline-probes) found that
“open the shot in the shot list” could propose submitting a render.
The useful change is to protect the intended result before rank fusion,
while keeping valid routes on other surfaces.

## Decision

When a pin removes the strongest single-intent retrieval in a beam
expansion, compare alternatives for that intent before fusion or judging.
Require the same terminal declared results. Without results, require the
same authored action and explanation. A multi-intent alternative must
match the corresponding intent. Fills do not establish equivalence.
Record discarded candidates in the optional trace as `goal_mismatch`.
No ranking thresholds or weights changed.

Retain evidence from the pin check on the winning gap. User rejections,
completed work and different records share an older trace field with
pin failures. They cannot establish a pin conflict. Use the same pin
check when verifying authored phrases. A whole-request handoff names
the conflicting pin separately from the full constraints, along with
the step and relevant target. Keep the original target source if present.

## Offline results

On the same ranking fixture and user request the new planner produced
these [test results](../../tests/test_route_issues.py).

| Locks | Original | After |
|---|---|---|
| None | Project, filter and shot | Same |
| Shot list | Selection gap then four render steps | Gap identifying the shot filter and its pin |
| Project picker, shot list and shot detail | Gap with `no_match` | Gap identifying the first blocked action, picking a project |

Explicitly rendering an already selected shot still reaches submit.
With element locks on the original filter and row, an alternative browser
can supply the same shot selection. An unrelated lock leaves an unknown
request at `no_match`. The first isolated test run exposed the original
binding helper dropping source paths. Repeating with the preceding
change to preserve those sources passed the Python and QML checks.
Run `uv run pytest tests/test_route_issues.py tests/test_c4.py tests/test_request_regressions.py`.

The guard depends on the retrieved goal and on accurate scenario facts.
It does not prove that a top retrieval is correct or that two workflows
sharing a final fact have identical intermediate effects. If an authored
alternative relies on different outcomes, test its request and actual
actions before relaxing the check.
