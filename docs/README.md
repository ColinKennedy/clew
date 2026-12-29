# Add Clew to your app

Build a file picker that selects a row and checks the result. Then pin
the list and verify that a second request leaves the selection alone.
The example runs in memory with no UI toolkit, model or server.

[Set up](#set-up) → [Describe the action](#describe-the-action) →
[Connect the driver](#connect-the-driver) → [Run it](#run-it)

## How Clew runs a step

**Already have a Python driver? Keep it.** You can [give a chat agent
access to Clew’s planning tools over MCP](chat.md) and still use your
driver to run every step.

A driver tells your app what to do and reads back what happened.
This tutorial uses direct Python calls. Your driver can combine several
calls into a single step.

Suppose a walkthrough says to select **doc040** and then open its
properties. You write that sequence once. A chat agent can ask Clew
to run the approved plan without choosing each click itself.

Clew checks the current selection. If **doc040** is already selected,
Clew skips the click. If the user has pinned the list against selection
changes, Clew leaves it alone. If the app accepts the click but still
reports **doc050**, Clew keeps the step open. The app also enforces
pins when it acts, in case a lock changed since Clew checked.

In a [small chat test](../benchmarks/drivers/yaml-driver.md#what-happens-in-chat),
asking Clew to run and verify two selections in one call took two model
turns. Having the agent select and check each item took five. Your Python
driver can run fully specified steps without calling a model.

## Set up

Install Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). In an
existing uv project next to a Clew checkout, run
`uv add --editable ../clewkit`. For a new example project, start in the
directory containing the `clewkit` checkout and run

    uv init --bare file-picker
    cd file-picker
    uv add --editable ../clewkit
    mkdir scenarios

Create the four files below in `file-picker` and run the commands from there.

## Describe the action

Create **`scenarios/open_file.feature`**. The line beginning with `When`
describes the action for a person. The `Then` line gives Clew something
it can check. The two example rows let us try the same workflow twice.

The comments beginning with `# example:` are phrases for chat. The
`Examples:` rows are test values. Both use the same `<file>` placeholder.
At runtime, supply the actual record ID from your application.

```gherkin scenarios/open_file.feature
# __version__: 1.0.0
Feature: File browser
  Scenario Outline: Open a file
    # step: pick-file
    # example: open file <file>
    # example: pull up <file>
    # example: go to file <file>
    When the user opens file "<file>" in the file list
      """
      Click the row to select the file.
      """
    Then file "<file>" is selected

    Examples:
      | file   |
      | doc040 |
      | doc050 |
```

Create **`scenarios/open_file.layout.yaml`** beside it. The matching
`pick-file` ID connects the sentence to a control. Here the list is already
open. The `action` target tells the app where to act. If you add a separate
“Then the user looks at …” line, give it an `explanation` target to direct attention.

```yaml scenarios/open_file.layout.yaml
__version__: "1.0.0"
feature: open_file.feature
scenario: Open a file
start: [file_list]
steps:
  pick-file:
    action: file_list/row[<file>]
```

## Connect the driver

Save **`files.py`**. This small app stores the selected row in memory.
In a desktop app, replace the assignment with your selection command and
read back the actual selection from the UI. Keeping those two operations
independent lets Clew catch a click that had no effect.

```python files.py
"""A minimal app with a file list, driven by ClewKit."""

from clew import DriverError, Fact, ObservedState, Pin, Step, load_library

library = load_library("scenarios")
FILE_IDS = ("doc040", "doc050")


class FileList:
    """A file list that selects rows and reports the selection."""

    def __init__(self) -> None:
        """Start with nothing selected or pinned."""
        self.selected: str | None = None
        self.pins: set[Pin] = set()

    def execute(self, step: Step) -> None:
        """Select the targeted row, unless the list is pinned."""
        target = step.action_target
        if target is None or target.widget != "file_list" or step.changes:
            raise DriverError("This example only selects rows in the open file list")
        element, key = target.element_address
        if element != "row" or key not in FILE_IDS:
            raise DriverError(f"Unknown row: {target}")
        if any(pin.blocks_content(target) for pin in self.pins):
            raise DriverError("This row is pinned")
        self.selected = key

    def observe(self) -> ObservedState:
        """Report the visible list, the selection and the pins."""
        selection = {"file": self.selected} if self.selected else {}
        return ObservedState(
            visible=frozenset({"file_list"}),
            selection=selection,
            facts=frozenset({Fact.of("selected", **selection)}) if selection else frozenset(),
            pins=frozenset(self.pins),
        )
```

`observe()` returns a fresh snapshot whenever Clew asks. A closed panel
is absent from `visible`. A folded panel belongs in both `visible` and
`collapsed`. Read pins from your app each time. A layout pin protects the
panel's position and visibility. An `all` pin also protects content such as
the selection. Your driver must enforce the pins even during direct replay.

For more controls, dispatch by widget and element. Apply supported visibility
changes in order, checking pins before making changes. Use `step.look_target`
to highlight what to inspect. Your app owns docking and scrolling. Before you
show more than one widget, map every ID in the layout to a real control
using [the widget catalog](widgets.md).

## Run it

Save **`open_file.py`** and run `uv run python open_file.py`. The library
key comes from the feature filename. The value for `file` fills the slot
in both the control address and the fact that Clew checks.

```python open_file.py
"""Replay the scenario, then check that a pin blocks it."""

from clew import Pin, Target, replay
from files import FileList, library

app = FileList()
scenario = library["open_file"]
report = replay(scenario, app, {"file": "doc040"})
assert report.ok, report.problems
assert app.selected == "doc040"

app.pins.add(Pin(Target("file_list")))
blocked = replay(scenario, app, {"file": "doc050"})
assert not blocked.ok
assert app.selected == "doc040"
print(app.selected)
```

You should see `doc040`. The second request deliberately tries to change
a pinned list. Inspect `blocked.problems` to see why it failed. In a real
app, show the problem to the user and let them decide whether to unpin.

## Where to go next

- [Connect chat and MCP](chat.md) to let someone ask “Pull up doc050.”
- [Connect real widgets](widgets.md) and [test every example row](testing.md).
- [Combine scenarios into a plan](planning.md) or [play a walkthrough](playback.md).

## Host reference

| I want to… | Read |
|---|---|
| Ship an integration | [Checklist](chat.md#ship-your-integration) · [Optional features](chat.md#host-integration-checklist) |
| Display a plan | [Response fields](responses.md#choose-a-planning-response-version) · [Progress](responses.md#check-progress-or-receive-updates) · [MCP updates](responses.md#subscribe-to-plan-changes-over-mcp) |
| Change how plans run | [Navigation and approval](settings.md) · [Matching](settings.md#choose-matching-over-mcp) · [Ranking](settings.md#configure-ranking-over-mcp) |
| Follow the user | [Pause and resume](progress.md#pause-and-resume) · [Manual actions](progress.md#follow-work-done-outside-the-plan) · [Saved views](progress.md#optional-host-setup-for-saved-views) |
| Handle missing data or failed actions | [Wait for results](recovery.md#author-a-step-that-waits-for-external-results) · [Retry safely](recovery.md#recover-an-action-without-repeating-it) |
| Keep plans across sessions | [SQLite and plan IDs](storage.md) · [Fork a chat](forks.md) · [ACP](forks.md#connect-an-acp-client) · [MCP](forks.md#finish-a-chat-fork-over-mcp) |
