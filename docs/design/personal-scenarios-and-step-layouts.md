# Preferring a user's scenarios and saved step layouts

Status, 2026-12-23: [folder priority](#folder-priority) and
[step layouts](#step-layouts) are built and tested. The table under
[Starting behavior](#starting-behavior) was measured before either.

## The problem

The owner raised two related needs:

- Let some scenarios take priority over the built-in ones, possibly as a
  ranking factor.
- Let a user arrange the screen during a step and save that arrangement for
  the step. The owner described this as a step patcher.

For example, a user is on step 4 of a shipped walkthrough. They move the notes
panel beside the player, close the project picker and pin the shot list. They
prefer this screen and ask to keep it. The next time step 4 runs, it should
open that way.

A useful change would let the user's version win predictably, survive a restart
and an app update, and be easy to remove. It should not make unrelated requests
match the user's scenarios.

## Starting behavior

The owner expected the deployed index to take precedence. It does not. Shipped
and user scenarios are ranked neutrally, which was a decision in section R of
[PLAN.md](../../PLAN.md). When two copies score the same, the scenario key that
sorts first alphabetically wins.

The probe loaded `tests/fixtures/ranking/scenarios` and a second folder holding
a copy of `open_shot`, using `Planner.from_paths` without the meaning model. The
renamed copy has the key `<folder>/open_shot`.

| Second folder | Request | Result |
|---|---|---|
| `aaa`, identical copy | Text of the `open-shot` action | The user's copy |
| `zzz`, identical copy | Same | The shipped step |
| `aaa2`, different layout | Same, from two starting screens | The user's copy both times |
| `zzz2`, different layout | Same, from two starting screens | The shipped step both times |
| None | An `# example:` phrase on `open-shot` | The shipped step |
| Any copy with the same phrase | Same phrase | One gap and no guided step |

The last row used the default `classic` matching with no itemizer or judge. The
two matches are treated as ambiguous, so adding a copy also stops the shipped
scenario from matching. Scenarios saved by the recorder have no example phrases
and avoid this case. Copied files do not.

Saving a layout has these limits today:

- The tracker respects the user's screen while a plan runs. It drops authored
  `hide` and `collapse` changes after a screen change. Nothing carries over to the
  next run.
- `ObservedState` reports which widgets are visible, collapsed, pinned or kept
  open. It does not report where they are, so ClewKit cannot tell that a panel
  moved.
- [Saved views](plan-view-restore.md) include positions, but they belong to one
  plan in one live session. The test host also forgets hand placements when it
  closes.
- The [recorder](../../src/clew/recording.py) can save a new scenario from user
  actions. It cannot change one step of an existing scenario.
- Editing a shipped layout file makes `load_libraries` reject the prebuilt
  index, because the scenario fingerprint includes widget changes. In the probe
  the search text was identical before and after the edit.

## Folder priority

Decisions by the owner, 2026-12-23:

- Preferences are saved to the user's folder. That folder has a fixed priority
  in the code, and a user must not be able to change it.
- The user's folder wins by default. A systems engineer can raise shipped
  scenarios, or single steps, above it.
- Keep the alphabetical tie-break for equal priorities.

An earlier draft let hosts set a priority for every source and tune its ranking
weight. The first decision replaced that.

### What shipped

`user_folder` marks the user's scenarios, which get `USER_PRIORITY` (100).
Shipped scenarios have 0 unless the host passes `priorities` to the planner. The
[planning guide](../planning.md) shows both. Neither value is read from the
ranking config, a scenario file or an MCP tool. A host that loads `priorities`
from a file the user can edit would give that protection away.

[`clew.priority`](../../src/clew/priority.py) settles the copies once, when the
planner is built:

- Steps are copies when everything except the ID, layout, tips and example
  phrases is identical. The copy with the higher priority lends its layout and
  tips to the others. Each step keeps its own ID, so hosts that look up shipped
  names, as the test host does, need no change.
- The user's copies give their example phrases to the shipped step. This removes
  the gap in the last row above.
- If different steps share a phrase, only the higher priority keeps it.
- Rejecting a step also bans its copies for that request.
- A pin on a widget that the preferred layout would change brings back the
  step's own layout. This also applies to steps inserted after a screen change.

We considered picking the preferred copy after planning. It needed separate
handling for bound values, phrases, revisions and inserted steps, so we settled
the copies before planning instead.

### How much priority counts between different steps

The bonus is added to the ranking score after the relevance thresholds. To pick
a size, a probe treated each of the 11 scenarios in
`tests/fixtures/text_requests` as the user's in turn and ranked 258 distinct
requests against each, without the meaning model. That is 2,838 comparisons with
the same ranking without a bonus. "Newly wrong" means the expected last step
left the plan.

| Bonus | Plans that changed | Newly wrong | Newly right |
|---:|---:|---:|---:|
| 0.001 | 0 | 0 | 0 |
| 0.005 | 2 | 0 | 1 |
| 0.01 | 4 | 1 | 2 |
| 0.02 | 10 | 5 | 2 |
| 0.05 | 27 | 14 | 7 |
| 0.1 | 48 | 27 | 9 |

We use 0.005, the largest size tested that made no plan newly wrong. It settles
near ties and little else. Ranked search alone found the expected step for 134
of the 258 requests, because these requests normally use example phrases.

These numbers come from `feat/pytest-agentic-discovery` at `80a24c0`. The work
then moved to `feat/scenario-refinement`, where ranking had changed. At `e1428d7`
ranked search alone found 174 of the same 258, and the same probe gave:

| Bonus | Plans that changed | Newly wrong | Newly right |
|---:|---:|---:|---:|
| 0.001 | 0 | 0 | 0 |
| 0.005 | 1 | 0 | 0 |
| 0.01 | 3 | 1 | 1 |
| 0.02 | 8 | 5 | 1 |

The choice of 0.005 holds on both. The probe was a one-off script and is not in the repository. A library with many
similar user scenarios would be a reason to measure again.

### Checks

[`tests/test_priority.py`](../../tests/test_priority.py) runs without a model:

- The user's layout wins when their folder sorts before or after the shipped
  one, and the host can raise a scenario or one step above it.
- Every frozen success and refusal gives the same answer with each shipped
  scenario copied into the user's folder, whichever copy has priority.
- Setting a priority for a user's scenario fails. The ranking config and
  `configure_ranking` reject one, and a tag in the user's file has no effect.
- Pins, rejections and a step inserted after a screen change are covered.

Turning off the bonus fails the tie tests. Turning off the pin fallback fails
the pin and screen change tests.

The first version kept an inline function on the planner. That broke the parallel
evaluation matrix, which pickles planners to send them to other processes. Two of
the test host's `test_c9.py` cases caught it, and `test_priority.py` now covers it.

### Remaining limits

- A user's copy stops counting as a copy when an update changes the shipped
  action, targets or facts. The two then compete as different steps.
- The bonus cannot make a user's reworded scenario beat a closer shipped match.

## Step layouts

A step layout is a saved change to how the screen is arranged from one curated
step onward. It is stored outside the scenario. Each saved panel refers to the
scenario key and ID of the step where its range starts.

| Part | Purpose |
|---|---|
| Widget changes | Replace the step's `show`, `hide`, `collapse` and `expand` |
| `next_to` hints | Suggest a neighbor, using the existing sidecar format |
| Step fingerprint | Detect that an app update changed the original step |

Decision, 2026-12-23: save only what a layout sidecar can already express. The
sidecar is deliberately sparse, so panel sizes, order within an area, docks and
tabs are left to the host. An earlier draft stored them as host data. This means
a panel saved beside another may open on a different side of it, because
`next_to` does not name a side. A panel moved to an empty area has no neighbor to
save, so only its visibility is kept.

The action, targets, facts and wording stay with the shipped step. Search and
result checks therefore stay the same. A step layout cannot hide the widget the
user must act on or look at.

Saving works as follows:

1. The user arranges the screen and chooses "Prefer layout" at any point in
   the plan.
2. ClewKit compares what it saw before and after each step and works out the step
   where each change belongs.
3. The user reviews the differences and confirms. Nothing is saved
   automatically.
4. The host stores it. ClewKit supplies the format and the tools to save, list
   and remove step layouts, as it does for recorded scenarios.

The prebuilt search index stays valid, because the scenarios are not changed. When
sources disagree, use this order:

1. Current pins.
2. What the user has done on screen during this run.
3. The saved step layout.
4. The authored layout.
5. The host's default position.

If the fingerprint no longer matches, use the authored layout and tell the user
that their saved one is outdated.

### What shipped

- [`clew.step_layouts`](../../src/clew/step_layouts.py) holds the file format and
  the notes about who last changed each panel.
- [`clew.session_layouts`](../../src/clew/session_layouts.py) reviews, saves and
  removes layouts for the running plan.
- The [tracker](../../src/clew/tracking.py) adds a saved layout to a step just
  before it runs. The [planning guide](../progress.md#let-the-user-prefer-a-layout)
  shows the setup and the tools.

The first design patched the steps before planning, the way copies are settled
above. Applying the layout in the tracker replaced it before any code was
written. A saved layout then cannot change which steps are chosen, works in the run
where it was saved, and also reaches steps inserted or continued after a screen change.

Details that follow from the decisions below:

- Each saved layout is used once per run. If the user closes the panel afterwards,
  a later step or a jump does not open it again.
- Saved changes do not count toward `ask_threshold`, and saved `hide` and
  `collapse` changes survive a screen change.
- If a new panel has no room, a panel from a saved layout gives way without a
  question. If a panel the user placed is in the way, the step runs without its
  saved layout.
- A change made by a gap filler, a step preview or a restored view is not offered
  for saving.
- After a step fails or a gap is filled, ClewKit looks at the screen again. The first
  version did not, and it missed a panel the user opened next.
- A panel has one saved place per plan. Saving it again replaces the earlier one.
- A damaged file is ignored with a warning while planning, and saving over it is
  refused.

### Which steps a saved panel covers

Decision, 2026-12-23: the step on screen when the user saves is not necessarily
the step the change belongs to. A panel may open in step 3 and the user may
decide to keep it in step 5. The saved position should then apply from step 3
until another panel is meant to take its place.

- The range starts at the step during which the panel last appeared. This also
  holds if the user moved it later. For a panel that was open before the plan,
  start at the step during which the user changed it.
- The range ends when a later step closes or collapses the panel, when a later
  step needs its place, or when the plan ends.
- Save the starting step and the arrangement. Work out the end while the plan
  runs. Plans combine steps from several scenarios, so the steps that follow can
  differ next time and a saved end step could be wrong.
- Jumping into the middle of a range applies the saved position there. A plan
  without the starting step does not use it.

The tracker already keeps the screen as it was after its last action and observes
again before the next one. Comparing the two shows which panels the user opened
or closed during a step. The views saved after each step are not enough, because
a panel opened by hand after step 3 first appears in the view saved for step 4.

The test host already raises `NoRoom` when a new panel cannot fit without moving
one the user placed, and the tracker then asks. For a panel placed from saved
preferences, use that as the end of the range and give the new panel the space.
None of the test host's scenarios hides a panel, and only `open_shot` collapses
one, so lack of room would be the usual ending there.

## Reviewing the changes in the test host

The review opens inside the plan card, so the user can still see the panels it
describes. "Prefer layout" belongs to the card and not to a step's
menu, because the changes can start at different steps. The user can also ask for
it in chat. In code, call these step layouts. `ui_preferences` already means the
[surfaces a user prefers](ui-preferences.md).

- Each change is one line with a checkbox and its range, such as "Notes: beside
  Version preview, from step 3 until another panel needs the space". The user can
  change the starting step. Clearing a checkbox leaves that change out of the
  saved layout. It does not move the panel.
- A pin is listed as not saved, so the user knows what will be missing.
- Compare was meant to switch between the view saved after the last step and the
  user's screen. We left it out. The step menu already has View and Restore, and
  Compare would not work with a content pin set.
- After saving, every step in the range shows a "Preferred" badge. The step's
  menu offers to return to the original.

ClewKit can compare visible and collapsed panels itself. It does not observe
positions, so the host reports which panels the user moved and one neighbor for
each in `ObservedState.placed`. The test host uses its record of hand-placed
panels. Applying a saved layout needs no new host code, because drivers already
receive widget changes and `next_to` hints.

Limits found while tracing the current code:

- The tracker drops `hide` and `collapse` changes when the screen changed since
  the last step. In a probe, a step that shows one panel and hides another did
  both on a normal run and only the show after a screen change. A saved layout needs an
  exception, unless the user reopened that panel during the run.
- The host's record of hand-placed panels notices a panel that changed dock area
  or joined another tab group. It misses a reorder within one area and a resize.
  That is acceptable, since neither is saved.
- The host refuses to restore a view while any content pin is set. Compare would
  be unavailable in the owner's example, which pins the shot list. The list of
  changes must be enough by itself.
- Testing the restart in the real host showed that a closed panel ignored its
  `next_to` hint if it reopened in a tab group. The host took the new tab mates for
  a move by the user. It now compares tab mates only for panels that were open.

## Decisions about step layouts

The owner decided on 2026-12-23:

- Save only widget changes and `next_to` hints. Ignore sizes and order.
- Save a pinned panel's neighbor and do not restore the pin.
- Apply a saved position to a [range of steps](#which-steps-a-saved-panel-covers).
- Label the action "Prefer layout", with a tooltip that explains what is saved.
  The name should say that this is a preference, and "Save screen preferences"
  was too long.
- ClewKit may move panels into a saved layout without asking, as long as this
  needs no change to the Gherkin or `.layout.yaml` setup. We plan to skip this
  if the user has already arranged the screen during that run.
- Saved layouts go to the user's folder and follow the
  [folder priority](#folder-priority). A step that a systems engineer raised
  keeps its shipped layout.

## Checks for step layouts

These run without a language model in
[`tests/test_step_layouts.py`](../../tests/test_step_layouts.py). The test host
repeats the restart, screen change and pin cases with real clicks in its
`tests/test_prefer_layout.py`, and the restart with both of its drivers.

- Save at step 5 a panel that opened in step 3, then restart. It should appear
  in place at step 3 and stay until a later step needs the space. Repeat with a
  panel the user opened by hand between steps 3 and 4.
- Jump to step 4 of that plan from an unrelated screen. The saved
  position should apply there too.
- Run a different plan that contains step 3, and one that does not.
- Repeat with a conflicting pin, a changed shipped step and a removed layout.
- Load step layouts with a prebuilt index and confirm it is still accepted.
- Raise the shipped step above the user's folder. The saved layout should not
  apply to it.

### Remaining limits

- A panel dragged within one dock area is not reported by the test host unless it
  joins another tab group, so it is not offered. Reports of users missing this
  would justify tracking it.
- Rejecting a finished step and planning again can drop the step a change belonged
  to. The change then moves to the last step that was kept.
- Changes made before the first step finishes have no earlier step to belong to and
  are not offered.
