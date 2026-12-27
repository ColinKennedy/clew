# Add ClewKit to your application

[Reopen a saved workflow](planning.md#reopen-a-workflow),
[fork a chat and its plans](planning.md#fork-a-chat-and-its-plans), or [compare storage options](design/durable-conversations.md#feature-support).

Use the [host integration checklist](planning.md#host-integration-checklist) to see which features need callbacks.

New here? Read [Getting started](getting_started.md) for the map of all the pieces.

Start with a button that opens a shot. When someone presses it, your app
selects a row. ClewKit checks that the intended shot became selected.
Once that works, you can use the same action from chat, a guided walkthrough
or a test.

**Required for this tutorial** — Python 3.11 or newer and the `clewkit`
package. In a uv project next to the ClewKit checkout, run
`uv add --editable ../clewkit`. Python imports it as `clew`.
Run the examples from your project root with `uv run python filename.py`.
Each code block gives the full contents of the named file. Create the
`scenarios` directory first. Keep the files for the optional lessons.

| What you want | Where to start |
|---|---|
| Run a known workflow | Complete the three required steps below |
| Recognize different ways to ask for the same action | [Write alternative phrases](planning.md#write-alternative-phrases) |
| Accept requests in Korean | [Korean requests](languages.md) |
| Run on a computer with no internet | [Run without internet](offline.md) |
| Handle “pick a shot, any shot” | [Let the app choose a record](planning.md#let-the-app-choose-a-record) |
| Map widget ids to your real controls (needed for any UI work) | [Widgets and the catalog](widgets.md) |
| Check widget names and every example row | [Scenario tests](testing.md) |
| Find a route from a request, fill gaps or resume | [Planning and chat](planning.md) |
| Ask AI about several uncertain matches in one call | [Matching over MCP](planning.md#choose-matching-over-mcp) |
| Respect a user's choice of chat or standalone widgets | [Prefer a UI route](planning.md#prefer-a-ui-route) |
| Let an MCP client revisit a view without replaying actions | [Optional host view provider](planning.md#optional-host-setup-for-saved-views) |
| Add Next, Previous and autoplay | [Playback](playback.md) |
| Display controls in Qt or a browser | [Qt and browser overlays](overlays.md) |
| Browse saved plan messages in QML | [Read-only history](overlays.md#browse-saved-plans) |
| Embed a plan card in a QML chat | [QML plan card](overlays.md#qml-plan-card) |
| Tune ranking thresholds or compare agentic runs | [Choose an evaluation report](evaluation.md#choose-an-evaluation-report) |

## Required 1. Describe what should happen

Create **`scenarios/open_shot.feature`**. The line beginning with `When`
describes the action for a person. The `Then` line gives ClewKit something
it can check. The two example rows let us try the same workflow twice.

**Write a few ways someone might ask for each action.** Start with the
button label, then try the words someone might use without seeing the
button. “Open shot sh0040”, “pull up sh0040” and “go to shot sh0040”
should all select the same row. Keep them beside the same step so you
can review them together. Use ordinary words and a placeholder like
`<shot>` for the value that changes. You don't need regular expressions.

An angle-bracket placeholder can refer to existing data or to something a
later action will create. Use the same placeholder wherever the scenario
refers to that thing. The host can bind a reference before a row or path
exists and associate it with the real record after creation. See
[binding records during a plan](planning.md#bind-records-that-will-be-created-during-the-plan).

```gherkin scenarios/open_shot.feature
# __version__: 1.0.0
Feature: Shot browser
  Scenario Outline: Open a shot
    # step: pick-shot
    # example: open shot <shot>
    # example: pull up <shot>
    # example: go to shot <shot>
    When the user opens shot "<shot>" in the shot list
      """
      Click the row to select the shot.
      """
    Then shot "<shot>" is selected

    Examples:
      | shot   |
      | sh0040 |
      | sh0050 |
```

ClewKit reads the `# example:` comments when it loads your scenarios.
Give common actions a few [alternative phrases](planning.md#write-alternative-phrases).
That was the biggest improvement in our first tests. The planner can match
those requests without asking an AI to split them. Your app checks that the
requested shot exists. The Gherkin `Examples:` table supplies test data for
`<shot>`. Add a row for a different shot and a phrase for a different way to ask.

The line `# example: open shot <shot>` also gives ClewKit enough information
to recognize “pick any shot”. Your app decides which real shot to use.
The [chat example](planning.md#let-the-app-choose-a-record) shows how to
let the user review the choice before anything changes.

Create **`scenarios/open_shot.layout.yaml`** beside it. The matching
`pick-shot` ID connects the sentence to a control. Here the list is already
open. The `action` target tells the app where to act. If you add a separate
“Then the user looks at …” line, give it an `explanation` target to direct attention.

```yaml scenarios/open_shot.layout.yaml
__version__: "1.0.0"
feature: open_shot.feature
scenario: Open a shot
start: [shot_list]
steps:
  pick-shot:
    action: shot_list/row[<shot>]
```

## Required 2. Connect two methods to your app

Save **`shots.py`**. This small app stores the selected row in memory.
In a desktop app, replace the assignment with your selection command and
read back the actual selection from the UI. Keeping those two operations
independent lets ClewKit catch a click that had no effect.

```python shots.py
from clew import DriverError, Fact, ObservedState, Pin, Step, load_library

library = load_library("scenarios")
SHOT_IDS = ("sh0040", "sh0050")


class ShotList:
    def __init__(self) -> None:
        self.selected: str | None = None
        self.pins: set[Pin] = set()

    def execute(self, step: Step) -> None:
        target = step.action_target
        if target is None or target.widget != "shot_list" or step.changes:
            raise DriverError("This example only selects rows in the open shot list")
        element, key = target.element_address
        if element != "row" or key not in SHOT_IDS:
            raise DriverError(f"Unknown row: {target}")
        if any(pin.blocks_content(target) for pin in self.pins):
            raise DriverError("This row is pinned")
        self.selected = key

    def observe(self) -> ObservedState:
        selection = {"shot": self.selected} if self.selected else {}
        return ObservedState(
            visible=frozenset({"shot_list"}),
            selection=selection,
            facts=frozenset({Fact.of("selected", **selection)}) if selection else frozenset(),
            pins=frozenset(self.pins),
        )
```

`observe()` returns a fresh snapshot whenever ClewKit asks. A closed panel
is absent from `visible`. A folded panel belongs in both `visible` and
`collapsed`. Read pins from your app each time. A layout pin protects the
panel's position and visibility. An `all` pin also protects content such as
the selection. Your driver must enforce the pins even during direct replay.

For more controls, dispatch by widget and element. Apply supported visibility
changes in order, checking pins before making changes. Use `step.look_target`
to highlight what to inspect. Your app owns docking and scrolling. Before you
show more than one widget, read [Widgets and the catalog](widgets.md): every
id in a layout file must map to a real control.
Direct calls and MCP calls can share one driver implementation.

## Required 3. Run it and check the result

Save **`open_shot.py`** and run `uv run python open_shot.py`. The library
key comes from the feature filename. The value for `shot` fills the slot
in both the control address and the fact that ClewKit checks.

```python open_shot.py
from clew import Pin, Target, replay
from shots import ShotList, library

app = ShotList()
scenario = library["open_shot"]
report = replay(scenario, app, {"shot": "sh0040"})
assert report.ok, report.problems
assert app.selected == "sh0040"

app.pins.add(Pin(Target("shot_list")))
blocked = replay(scenario, app, {"shot": "sh0050"})
assert not blocked.ok
assert app.selected == "sh0040"
print(app.selected)
```

You should see `sh0040`. The second request deliberately tries to change
a pinned list. Inspect `blocked.problems` to see why it failed. In a real
app, show the problem to the user and let them decide whether to unpin.

You can stop here for a fixed workflow. No search index, agent or UI toolkit
is required. The [glossary](../GLOSSARY.md) explains the terms used below.

## Check a scenario edit

Run `clew compare original/scenarios edited/scenarios` with two directories.
Use `--vocabulary MODULE:ATTR` if both versions need a custom fact vocabulary.
The JSON report lists added and removed scenarios and shows old and new
values for changed fields. For example, changing the play button can affect
the action target even if the words people search for stay the same.

Exit code 0 means the loaded inputs match, 1 means they differ and 2 means
the comparison failed. Ordinary comments are ignored. The command reads
the files without running the app or calling a model. Replay changed steps
to check what happens on screen.
