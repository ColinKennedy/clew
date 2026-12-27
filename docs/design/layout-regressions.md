# Layout and playback regression checklist

The original F1–F4 plan described a review where opening a shot could
move a panel the user had arranged, fold away a list they still needed,
or repeat a selection when they pressed Next during a scroll. Those
phases have shipped. Use this checklist when changing a driver or player.

ClewKit supplies targets and checks proposed changes. The host decides
where to place panels and how to reveal rows. The core tests below cover
that contract. Geometry, animation frames and manual preferences also
need checks in the host.

## F1. Panel placement and pins

Keep `Step.placements` separate from visibility changes. A `next_to`
hint should reach the host even when the panel is open. Changing only
the hint must leave route scores, required changes and prompts unchanged.
Check old scenarios, indexes and saved state when changing these fields.

Treat deliberate moves and explicit chat instructions as preferences.
Setup, automatic layout and restore must leave preferences alone.
If a move needs permission, exercise `NoRoom` and the retry with
`allow_moves`. A pin still takes precedence on retry.

Run each row with the same starting layout and the same request to open a shot.

| Starting condition | Expected result |
|---|---|
| App placed the panels, no pins | Follow the suggested layout once. Repeating the step causes no extra move. |
| User placed the panels, no pins | Preserve their positions through reopening and a screen change. Report no pins. |
| User moved unrelated notes | Placing versions leaves notes where the user put them. |
| Only a temporary move would make room | Test yes and no. Only yes permits the move. Both retain the preferred spot. |
| Layout pin on the list, details, or both | No move, resize, hide, collapse, tab or split changes a protected panel. Selection still works. |
| Full pin on the list | Block automated selection, filtering and scrolling. Manual changes still work. |
| Full pin on just the filter | Protect the panel layout and filter. Allow unrelated row selection. |
| Pin added after a move was proposed | Recheck before acting. Even a pending yes cannot override the pin. |
| User unpins after placing the panel | Restore the soft preference and allow an explicit new placement. |
| User unpins an app-placed panel | Let the scenario arrange it again. No preference was invented. |

**ClewKit** — Use a recording driver to verify both scopes, element targets,
and pin changes on resume. Check that an optional placement hint alone never
blocks a step. A required operation that violates a pin must never reach the driver.

**Host** — Exercise pin and unpin through the UI and chat, then check the
reported pins and saved layout after restart. Cover replay, both guided chat
drivers and scenario playback. Record move calls as well as final positions
so a temporary jump fails the test. Check that a blocked step leaves no
partial selection change.

## F2. Opening, closing and collapsing

- Exercise open, collapsed, closed and manually reopened panels. Compare
  observations before and after each action. Keep earlier snapshots intact.
- Check that a scenario can collapse a panel until the user reopens it.
  Exclude optional changes declined via `ObservedState.kept_open` from
  change counts and prompts. Keep required targets visible.
- Move a panel without changing its visibility. Repeat after a screen change in
  chat and playback. A blocked expansion must leave layout and selection intact.

## F3. Reveal only the hidden part of a row

- Check bound row addresses for action-only, look-only and combined steps.
  Keep pixel coordinates out of `ObservedState`.
- Find rows by key, label or latest version after filtering, including
  rows outside the rendered area. Reveal the action row before selection
  and locate the look row again after the data changes.
- Measure the viewport after tips appear. An entirely visible row stays
  still. If 15 pixels are hidden, scroll 15 pixels. Sample intermediate
  frames to catch jumps, reversals and overshoot. Cover both list ends
  and oversized rows, showing as much as fits with minimal movement.
- Check that a layout pin permits scrolling and a full list pin blocks it.

## F4. Finish a scroll with Next

- With a controllable clock, press Next midway through an animation. One
  press finishes the reveal, executes the action once and starts the next
  step. Count actions after repeated presses and late callbacks.
- Cancel with Previous. Jump forward during playback and verify that each
  intervening step runs once in order. Recheck pins before delayed actions.
- In a host, exercise the actual overlay on a long list. Coordinate typing
  and scrolling so a note is submitted exactly once. Restore scroll offsets
  after data and layout settle, respecting current pins. Chat must stay
  responsive while waiting for a reveal.

## Verification

Run `uv run pytest tests/test_c3.py tests/test_c8_player.py` for the
[tracker](../../tests/test_c3.py) and [player](../../tests/test_c8_player.py).
For host changes, repeat the review and resume checks through direct and MCP
drivers with a scripted agent. Watch both uninterrupted and interrupted
scrolls in the host's playback UI. Record the observed results separately
from the expected behavior above.

When retiring the plan, we compared all ten placement cases with the
original table and verified that the checklist and test links resolve.
The checklist keeps the expected host behavior available for future
changes without treating the completed phases as open work.
