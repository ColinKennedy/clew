# Follow the user and restore views

[Adopter guide](README.md) · [Host reference](README.md#host-reference)

Use [manual progress](#follow-work-done-outside-the-plan) when people act on their own. To restore a screen, run the [saved view example](#optional-host-setup-for-saved-views) beside [`adopter.py`](chat.md#add-chat). For panel preferences, see [layouts](#let-the-user-prefer-a-layout).

## Pause and resume

Keep the same session while the user works. If they change screens, simply
advance. Fresh observation and repair do not depend on classifying chat
messages. To suspend execution, call `session.turn(Turn.PAUSE)` before the
host handles an unrelated request. The host owns that request. ClewKit
keeps the plan and excludes panel changes made while paused from layout
suggestions. Call `session.turn(Turn.RESUME)` to continue from the live UI.
An awaited result can offer to resume but cannot restart a paused plan.

Pausing does not invoke `GapFiller`.
For an unclear message, `session.classify(message)` defaults to `Turn.PAUSE`.
For a correction to the same task, a classifier can return `Turn.REVISE`.
Route it to `revise_plan` with the correction and any rejected step numbers. If the
host interprets the correction, pass the full ordered `revised_intents`,
including unchanged intents. The user can review the revision before
approving it. For an unresolved gap, pass a text reply to
`session.supply_gap_input` or call `session.recheck_gap()` after a form
changes the app.

`jump_to(index)` (0-based) continues at any step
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

## Follow work done outside the plan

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

Review, pauses and open questions suspend this check. Independent steps can
finish during a native wait. A result observed before the wait begins can
complete that step. Once the wait starts, follow the
[external wait settings](recovery.md#author-a-step-that-waits-for-external-results).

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

## Continuing and restoring a view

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

## Returning to export settings

Suppose steps 1 and 2 select doc030 and v004. Step 3 configures a PDF export,
step 4 submits it and step 5 opens another file. For "show me how I
configured that export", call `restore_plan_view(step=3)` if 3 is saved.
The host saves the selection, export format and page range, dock
positions and which panels are expanded or collapsed. It keeps the
submitted job and its current status outside the saved view. A job that
finished while the user was away stays finished. The plan still shows step 5
as completed. Restoring again has the same effect.

If the user explicitly asks to run step 4 again, `continue_at_step`
uses the normal repeat checks. Restoring the screen grants no permission
to submit another job. Hosts validate live pins and saved record IDs
before changing the screen. If the old configuration cannot be restored
safely, report the problem and keep the current view.

## Optional host setup for saved views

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
"""Let the user return to the view a plan step showed."""

from uuid import uuid4

from adopter import Help, planner
from clew import PlanTools, PlanTracker
from clew.session import Session
from files import FileList


class FileViews:
    """Saved selections of the file list."""

    def __init__(self, app: FileList) -> None:
        """Save views of ``app``."""
        self.app = app
        self.saved: dict[str, str | None] = {}

    def capture_view(self) -> str:
        """Save the selection and return a handle for it."""
        handle = uuid4().hex
        self.saved[handle] = self.app.selected
        return handle

    def restore_view(self, handle: str) -> None:
        """Restore a saved selection, unless the list is pinned."""
        if self.app.pins:
            raise ValueError("The file list is pinned.")
        if handle not in self.saved:
            raise ValueError("This view has expired.")
        self.app.selected = self.saved[handle]

    def release_view(self, handle: str) -> None:
        """Forget a saved view."""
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

## Let the user prefer a layout

A user can open, close or move panels while a plan runs and keep that layout for
later runs. Pass `layouts=` to `Session` to say where to store it. Save
**`prefer_layout.py`** to try it with a small workspace. Run it alongside `adopter.py`.

```python prefer_layout.py
"""Save and reuse the user's preferred step layout."""

from dataclasses import replace

from adopter import Help, planner
from clew import ObservedState, PlanTools, PlanTracker, Step, WidgetChangeKind
from clew.session import Session
from clew.step_layouts import StepLayoutFile
from files import FileList


class Workspace(FileList):
    """The file list and a notes panel."""

    def __init__(self) -> None:
        """Start with only the file list open."""
        super().__init__()
        self.panels = {"file_list"}

    def execute(self, step: Step) -> None:
        """Show the step's panels, then run it on the file list."""
        for change in step.changes:
            if change.kind is WidgetChangeKind.SHOW:
                self.panels.add(change.widget)
        super().execute(replace(step, changes=()))

    def observe(self) -> ObservedState:
        """Report the open panels with the selection."""
        return replace(super().observe(), visible=frozenset(self.panels))


def open_file() -> tuple[Workspace, PlanTools]:
    """Open a stepwise plan that remembers step layouts."""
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
