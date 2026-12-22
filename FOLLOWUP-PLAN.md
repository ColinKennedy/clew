# Reviewing shots without losing your place

Two people ask the host to open a shot and review its latest version.
One expects the familiar arrangement from the walkthrough. The other has
carefully arranged a workspace and expects the walkthrough to fit into it.
Both want to follow the review without losing track of what they’re looking at.

All four phases are proposed work. ClewKit identifies the next step and what
the user needs to see. The application decides how to present it. host
will show how the same scenario can work for both people.

## F1. When should a scenario move a panel?

**Keep the existing pinning API and controls.** You can still pin and unpin
a panel or part of it by hand or through chat. F1 adds a way for host
to remember where you like things. Moving a panel never creates, changes
or removes a pin.

The “Open a shot” scenario puts the shot details beside the shot list.
Today, the host can move the details there every time you pick a shot.
Whether that helps depends on how you got to your current layout.

### “I want the review to look familiar each time.”

You don’t care which side of the screen the details occupy. You care that
you can follow the same sequence every time you review a shot. When you
pick a shot, you expect its details beside the list and its versions beside
the details. That’s how the walkthrough taught you to find them.

The host should be able to reproduce that arrangement, even if the panels
happen to be open elsewhere. Once they’re in place, picking the next shot
should just update the contents. There’s no reason to rebuild the layout
or make your eyes follow the same movement twice.

### “I put those panels there for a reason.”

You drag the details to the far right so you can compare them with a
preview. You also move your notes to the bottom, even though the review
doesn’t mention notes. You still want the walkthrough to open the versions
and guide you through them.

The host should leave the details on the right and your notes at the bottom.
It can place the versions near the details if there’s room. If that would
push your notes somewhere else, it should find another spot for the versions.
You can follow the very same steps with a different arrangement.

### How the host can tell the difference

We propose making the choice **one panel at a time**. You can be happy with
the walkthrough’s layout for most panels and particular about just one.

| What you’ve done | What the host should do |
|---|---|
| Left placement to the app | Follow the scenario’s arrangement. Skip moves that would change nothing. |
| Moved a panel by hand or asked chat to put it somewhere | Remember that spot, including when you close and reopen the panel. Fit later steps around it. |
| Pinned the layout (`layout`) | Keep the panel in place and in its current open or folded state. Allow selection and scrolling. |
| Pinned the whole panel (`all`, the default) | Protect the layout and also prevent automated changes to selection, filters and scrolling. |

A manual move is a strong preference. A suggestion to put two panels side
by side is too weak to override it. If the window becomes too small to show
a required control anywhere else, we propose asking before moving a panel
you placed. You can agree to a temporary move and keep your preferred spot
for later. A pin always takes priority. If a step would break a pin, the
app must find another way or pause. Agreeing to a temporary move cannot
override a pin.

### “I want to lock this panel for a while.”

You move the shot list to the left and pin its layout. The walkthrough can
still select shots. If you also want to keep the same shot and scroll
position while you compare versions, choose the full pin. You can still
use the list by hand in either case.

When you unpin the list, the host should remember that you put it on the
left. If you never chose a position, unpinning lets the walkthrough arrange
it again. Pinning and unpinning alone express no preference about where
the panel should go next.

**How we’ll check it** — Run the same review twice, starting with the same
two panels on opposite sides. In one run the app placed them there. In the
other you dragged them there. The first run should bring the panels together
once. The second should keep them apart through the next shot, a switch to
another task and a return to the review. Both runs should end on the same version.

## F2. When should a panel fold away?

The walkthrough folds up the project picker after you choose a shot. That
gives the review more space and makes the next control easier to find.
If you’re following the walkthrough as written, you may welcome that change.

Now imagine you’re comparing two projects. You reopen the picker to keep
both project names in view. Folding it away again on the next shot would
make you fight the walkthrough.

**We propose respecting each choice separately.** If you reopen the picker,
leave it open during the review. If you move it to the right, remember where
it belongs. Moving it alone doesn’t tell the app whether you want it folded.

When a step needs a folded panel, expand it where it is. If a pin prevents
that, pause and explain what’s needed before changing anything. Starting
a scenario can arrange panels you’ve left to the app. It should respect
choices you’ve already made, just as Next does.

**How we’ll check it** — Follow the walkthrough once and check that the picker
folds away as described. Reopen it, pick another shot and check that it stays
open. Close and reopen it several times between steps. Continue the review
and check that the app uses your latest choice.

## F3. Scroll only as far as needed

Suppose you can see shots 40 through 48. You’re reviewing shot 45.

| Next shot | What you should see |
|---|---|
| 46, already fully visible | The highlight changes. The list stays still. |
| 49, half visible at the bottom | The list slides up just enough to show the rest of 49. |
| 39, just above the top | The list slides down until 39 is fully visible at the top. |
| A shot excluded by the filter | host tells you it can’t find the row and keeps your place. |

Each example starts from the same view. The movement should be slow enough
to follow. The list should never jump to the top and scroll all the way back
down. If you scroll by hand, the automatic movement should stop. The next
step should start from wherever you left it.

The shot list and version list each remember their own position. A step
that simply asks you to look at a row should bring it into view without
selecting it.

**How we’ll check it** — Watch the entire movement, including the moment the
selection changes and the list refreshes. A test that checks only the final
position would miss a jump to the top and back. Repeat after resizing the
panel and after switching between the two lists.

## F4. Let Next finish a scroll immediately

You press Next while the host is scrolling toward shot 49. You’ve already
seen where it’s going and want to move on.

**One press should finish the scroll, perform the current action once and
start the following step.** This is how Next already works while host
is typing a note. You shouldn’t need a second click to advance.

| What you do during a scroll | What should happen |
|---|---|
| Wait or use autoplay | The row comes into view before the action runs. |
| Press Stop | Scrolling stops. Any action still pending is cancelled. |
| Press Previous | The earlier step returns with its list position restored. |
| Jump forward | Each intervening action runs once, in order. |
| Pin the list against content changes | Movement stops and the pending selection is blocked. |

**How we’ll check it** — Press the actual Next button halfway through a
scroll. Check which row came into view, which shot was selected and which
step started next. Wait long enough for the original animation to have
finished and check that nothing runs a second time.

---

## Implementation and regression tests

The sections above describe what to review in the app. The notes below
identify where to make each change and what to cover in automated tests.

### F1 · Panel placement

- **ClewKit (C1–C4)** — In `tracking.py`, pass the driver the visibility
  changes that were actually checked and counted. Keep `next_to` available
  as separate, optional host information even when a panel is already open.
  Remove placement decisions from the tracker. Test that changing only the
  hint leaves route scores, required changes and ClewKit prompts unchanged.
  Cover existing YAML, lint, index compatibility and saved tracker state.
- **host (Q3–Q4, Q7)** — Replace the unconditional move in
  `integration/drivers.py` with a shared placement decision in the host.
  Record which panels the user deliberately placed, including panels outside
  the current scenario. Distinguish explicit chat commands from moves the
  agent chose itself. Automatic layout, setup and restore must never count
  as user choices. Check neighboring panels before splitting or moving docks.
- **API compatibility** — Keep ClewKit’s `Pin`, `PinScope` and `ObservedState.pins`,
  the host’s pin controls and the MCP `pin` and `unpin` tools. Preserve existing
  saved pins, target addresses, scopes and the default `all`. Store placement
  preferences separately in the host. Existing hosts need no new pin scope.

#### F1 regression tests

Run each row with the same starting layout and the same request to open a shot.

| Starting condition | Expected result |
|---|---|
| App placed the panels, no pins | Follow the suggested layout once. Repeating the step causes no extra move. |
| User placed the panels, no pins | Preserve their positions through reopening and a detour. Report no pins. |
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

**host** — Exercise pin and unpin through the UI and chat, then check the
reported pins and saved layout after restart. Cover replay, both guided chat
drivers and scenario playback. Record move calls as well as final positions
so a temporary jump fails the test. Check that a blocked step leaves no
partial selection change.

### F2 · Opening, closing and collapsing

- **ClewKit (C0, C3, C6)** — Let the host decline optional hide or collapse
  changes before counting them or asking about them. Keep required targets
  visible. Test fresh observations before and after actions, including open,
  collapsed, closed and reopened states. Earlier snapshots must stay unchanged.
- **host (Q3, Q6–Q7)** — Track manual visibility choices independently of
  placement. Test the authored collapse, a manual reopen, and a position-only
  move in chat and playback. Repeat after a detour. Verify that a blocked
  expansion leaves selection and layout intact.

### F3 · Row visibility

- **ClewKit (C0, C2, C8)** — Use a test driver to check the exact row address
  delivered after filling in scenario values. Cover action-only, look-only
  and combined steps. Keep pixel positions out of `ObservedState`.
- **host (Q4, Q7)** — Share the scrolling code between chat and playback.
  In `WorkflowPanel.qml`, resolve the row by key, label or latest version
  after filtering. Measure the space left after tips appear. Support rows
  that QML hasn’t drawn yet. Reveal the action row before selection, then
  find the look row after the data updates.
- **Measure the journey** — Sample the list’s vertical offset (`contentY`)
  throughout the animation. If 15 pixels are hidden, move 15 pixels in one
  direction. Check for intermediate frames and no overshoot. For a row taller
  than the panel, show as much as fits with the smallest movement. Test both
  ends of the list. A layout pin allows scrolling. A content pin covering
  the list prevents it.

### F4 · Playback and interruption

- **ClewKit (C5–C8)** — Test `Player` and `ActionAnimator` with a controllable
  clock. Count actions during normal completion, repeated Next presses,
  cancellation, jumps and late animation callbacks. Recheck pins before
  applying a delayed action.
- **host (Q4–Q7)** — Coordinate typing and scrolling in `playback/animator.py`.
  Save each list position in `playback/checkpoint.py` and restore it after
  data and layout settle, respecting current pins. Test the real overlay
  with a long list and keep the existing test that adds a note exactly once.
  In guided chat, wait for each reveal without blocking the UI thread.

### Before marking a phase complete

1. Reproduce the problem with a regression test, then run it again after the fix.
2. Run `uv run pytest` in each checkout. Keep ClewKit’s core tests independent
   of host. Use real QML controls for checks that depend on screen geometry.
3. In host, repeat the review through both direct and MCP chat drivers
   using the fake ACP agent. Use the direct driver for the Scenarios window.
   Run the scenario and detour checks below.
4. Watch one normal scroll and one interrupted scroll. Record the results
   in the relevant [ClewKit](PLAN.md) and host phases.
   Update the [glossary](GLOSSARY.md) if the public terms change.

```powershell
uv run --project ../clewkit --isolated --no-default-groups python -m unittest discover -s scenario_tests -v
uv run host-check --output .local/checks
```
