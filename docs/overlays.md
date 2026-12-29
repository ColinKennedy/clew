# Optional · Display playback controls

Both examples import [the playback host](playback.md). Pick the interface
your app uses. Neither example needs an agent or an index.

## Qt desktop and QML

Install `clewkit[qtpy]` and a Qt binding such as `PySide6`. In an existing
application reuse its QApplication, keep a reference to the overlay and
parent it to the main window. Use a driver that can run on the GUI thread.
Waiting there for a server that needs the GUI thread would stall playback.

Save **`qt_review.py`**. This short check opens the overlay, chooses a
scenario and closes it. For interactive use, keep the window open and
run your application’s normal event loop instead of the last two lines.

```python qt_review.py
"""Show the Qt player overlay and load a scenario."""

from clew.overlay.qt import PlayerOverlay
from clew.playback import Player
from PySide6.QtWidgets import QApplication
from walkthrough import Walkthrough

app = QApplication([])
overlay = PlayerOverlay(Player(Walkthrough()))
overlay.show()
assert overlay.controller.load_match("open_file")
app.processEvents()
assert overlay.isVisible()
overlay.close()
```

The overlay provides its own timer. You can open it from a button next to the workspace.
The **Show explanations** checkbox controls the cue text. Hosts can connect
`cues_changed` to refresh the matching outlines and tips during playback.

## QML plan card

Install `clewkit[qt,mcp]`. Add `str(clew.qt.QML_IMPORT_DIR)` to your QML engine
with `addImportPath` before loading your chat. Import `ClewKit 1.0` in QML
and create `PlanCard` in your chat message delegate. Give it the object returned
by `show_plan` and refresh that object after a tool returns or the plan changes.
The card starts collapsed with its request, status and any outstanding gaps.
Start runs the first step. Next runs each pending step in order when following
the plan. When revisiting steps, Next views the following step from the live
screen. Previous restores the earlier step's saved screen when available and
otherwise views it. Use `configure_navigation` to set the Previous default for
the current session. Expand the card to see step details and the Explanation
mode toggle. [MCP navigation settings](settings.md#configure-step-navigation-over-mcp)
Expanded steps show whether each one is pending, ran, was verified, or was skipped.
You can reject and revise a step after it ran, including from a completed plan.

Save **`qml_plan_card.py`** to verify that Qt can load the card from your installation.

```python qml_plan_card.py
"""Load the QML plan card."""

from clew.qt import QML_IMPORT_DIR
from PySide6.QtCore import QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtWidgets import QApplication

app = QApplication([])
engine = QQmlEngine()
engine.addImportPath(str(QML_IMPORT_DIR))
component = QQmlComponent(engine)
component.setData(
    b"""
import QtQuick
import ClewKit 1.0

PlanCard {
    width: 300
    plan: ({ phase: "proposal", request: "Open a file",
             steps: [{ number: 1, text: "Select the file" }],
             gaps: [{ step: 1, slots: ["file"] }] })
}
""",
    QUrl(),
)
card = component.create()
assert card is not None, component.errorString()
assert card.property("expanded") is False
assert card.property("summary") == "Open a file"
assert card.property("needsInput") is True
```

Connect `toolRequested(name, arguments)` to the corresponding MCP tool.
Set `controlClickRunsPlan` to `true` to enable Ctrl-click on Approve. It
sends `approve_plan` with `run_through: true` for that approval.
An approved card sends `deny_plan` from its bottom Deny button. Hosts can
keep its last display with `phase: "denied"` and the returned `denied_plan`
ID to expose Re-Approve and New Plan. Set `allowDeniedActions`
to `false` for a read-only archive.
If the session has [`layouts=`](progress.md#let-the-user-prefer-a-layout), the card
shows Prefer layout. It lists the panels the user changed, with a checkbox and a
starting step for each, before anything is saved. Steps that use a saved layout
have a Preferred badge, and their menu can return to the original layout.
Set `busy` while a request is in flight. Track local rejection choices in
`rejected`, a list of 1-based step numbers, and update that list on
`rejectionRequested(step)`. The card sends those choices with the correction
when the user revises. Set `live` to `false` on old transcript cards to allow
reading while disabling actions.

### Browse saved plans

For a read-only list, import `ClewKit 1.0` and embed `PlanHistory`.
Give it the number of plan messages as `total` and a different `scopeKey`
for each conversation. Connect `summariesRequested` and `stepsRequested`
to the host's storage worker. Return each page with `receive(ticket, rows)`.
The component requests summaries around the visible rows. Opening a card
reads its saved steps in pages of 25. Back returns to the list without
resuming execution or restoring a workspace. See the
[host callbacks and paging contract](design/durable-conversations.md#read-only-qml-history).

### When a plan might repeat an action

The live card shows an outstanding repeat decision above the steps, even
when collapsed. **Keep paused** declines the repeat. **Review step**
expands the card and scrolls to the row without running the action. For
an uncertain result, **Check again** requests `recheck_plan` to observe
the result without repeating the action. The confirmation button uses the
step's label when available. Both answers send `answer_plan` with the
displayed `question_id`. Refresh from `show_plan` if another client has
already answered or the question changed.

An offscreen card exposes `pendingDecisionStep` (one-based, zero when
clear). A host can bring the card into view and call `reviewDecision()`
to show the latest version's affected step. Reading an earlier version
does not answer the question.

### Filling gaps

Fill values in either place. The card sends `set_slots` for named values and
`supply_gap_input` for a reply to an open gap. Route values and replies from
your chat composer through the same tools. Each missing slot appears at its
first consumer. A deferred gap shows the slot and any readiness facts reported
by the filler. If a record choice is blocking execution, the card asks for
the next ID needed to verify that choice. `show_plan.gaps` is also available
to hosts with their own UI.

Pass `preview=` to `Session` to enable `view_plan_step`. The callback receives
a bound `Step` with the visibility changes needed on the current screen.
Use the callback to show and reveal the targets. After a completed selection
step, Clew can use the driver to bring its result back into view when the
current selection context and pins allow it. A session with both `preview=`
and a `ViewProvider` saves the first successful preview for `restore_step_view`.
The card's **Restore** action uses the screen saved when the step completed,
falling back to the first preview before completion. `restore_plan_view` also
supports the starting view.

Pass `explain=` to `Session` to enable `set_explanation_mode`. The callback
receives a boolean. Use it to toggle action and explanation outlines
and tips in your host while continuing to execute the same steps. The card
also shows the available tips when that mode is enabled.

`PlanStep` and `GapFiller` are available as individual QML components. They
take a step or gap from `show_plan` and emit the same tool signals as the card.

## Browser

The Python bridge runs on localhost. Save **`browser_review.py`** and run it
to check that a client can read the list of scenarios over HTTP.

```python browser_review.py
"""Serve the player to a browser over the local bridge."""

import json
from urllib.request import urlopen

from clew.bridge import BridgeServer
from clew.playback import Player
from walkthrough import Walkthrough

with (
    BridgeServer(Player(Walkthrough()), tick_interval=0.1) as server,
    urlopen(f"{server.url}/state?token={server.token}", timeout=5) as response,
):
    assert json.load(response)["scenarios"] == ["open_file"]
```

Keep the server context open while the browser is connected. For a working
page, follow [the demo server](../web/demo/serve.py) and [the HTML entry point](../web/demo/index.html).
Pass the server URL and token to the client, then mount the overlay.
The bridge timer handles autoplay. The browser renders controls while the
Python host executes actions.
