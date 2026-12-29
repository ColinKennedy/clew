# Optional · Give users Next and Previous

Start with [the file list](README.md). No index or reasoner is required.
The player runs a named scenario. Your application supplies the initial
screen and enough state to undo a step.

## Required for playback · Supply a host

Save **`walkthrough.py`**. Run `uv run python walkthrough.py`. Start should
select the first example file. Previous should clear that selection.

```python walkthrough.py
"""Player host for the open-file walkthrough."""

from collections.abc import Mapping

from clew import Scenario
from clew.playback import Player
from files import FileList, library


class Walkthrough:
    """Supply the player with the scenarios and the app."""

    animator = None

    def __init__(self) -> None:
        """Create the file list to drive."""
        self.driver = FileList()

    def scenarios(self) -> Mapping[str, Scenario]:
        """Return the scenario library."""
        return library

    def bindings(self, scenario: Scenario) -> Mapping[str, object]:
        """Fill slots from the first example row."""
        return scenario.examples[0]

    def setup(self, scenario: Scenario) -> None:
        """Clear the selection before playback."""
        self.driver.selected = None

    def capture(self) -> object:
        """Save the current selection."""
        return self.driver.selected

    def restore(self, token: object) -> None:
        """Restore a saved selection."""
        assert token is None or isinstance(token, str)
        self.driver.selected = token


if __name__ == "__main__":
    host = Walkthrough()
    player = Player(host)
    player.load("open_file")
    player.start()
    assert host.driver.selected == "doc040"
    player.previous()
    assert host.driver.selected is None
```

This example starts with a fresh, unpinned list. A real the host should restore
data, jobs, selections and layout together, respecting the user's current
pins.
Use `player.state()` to redraw controls and `player.jump(index)` to navigate.
Forward jumps execute intervening steps. Backward jumps restore a checkpoint.

The player lists scenarios visible to `picker`. If your host builds its own
scenario widget, import `visible_to` from `clew.visibility` and pass the complete
scenario mapping and `"picker"` to it before rendering the list. Keep the
complete mapping available for opening an explicitly named scenario.

## Optional · Animate an action

Return an animator from the host instead of `None`. Its `begin(step)`
starts the visual preview and returns a handle with progress from 0 to 1.
Return `None` to execute immediately. Drive `player.tick(elapsed_seconds)`
from your UI timer for autoplay and animation completion.

If Next arrives halfway through typing, `complete(handle)` should display
the finished text. The player then calls the driver once to submit it.
Submitting in both methods creates a duplicate note. On `cancel(handle)`,
stop the timer and discard the preview.

Continue to [the overlay examples](overlays.md) to display controls.
